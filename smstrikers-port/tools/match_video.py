"""Silent game camera. Only selected scenes leave the capture buffer."""
import base64
from bisect import bisect_left, bisect_right
import mmap
import os
import queue
import re
import shutil
import struct
import subprocess
import threading
import time

STRIDE = 64 + 1280*720*3
FPS = 25
LIMIT = 720  # one independent keyframe group per second of active play
MAX_BYTES = 6000000
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MP4 = ["-pix_fmt","yuv420p","-g",str(FPS),"-sc_threshold","0","-bf","0",
       "-video_track_timescale","1000","-movflags","+frag_keyframe+empty_moov+default_base_moof+skip_trailer",
       "-f","mp4","pipe:1"]


def encoder():
    if os.environ.get("STRIKERS_MATCH_VIDEO") == "0":
        return None
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return shutil.which("ffmpeg")


class Buffer:
    """Drain the encoder concurrently so its output pipe cannot block capture."""
    def __init__(self, exe):
        self.times, self.groups, self.header = [], {}, b""
        self.process = subprocess.Popen([exe, "-loglevel", "error", "-nostdin",
            "-f","rawvideo","-pix_fmt","rgb24","-s","1280x720","-r",str(FPS),"-i","pipe:0",
            "-an","-c:v","libx264","-threads","2","-preset","veryfast","-crf","18",
            "-maxrate","3200k","-bufsize","3200k",*MP4], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=FLAGS)
        self.reader = threading.Thread(target=self.drain, daemon=True)
        self.reader.start()

    def drain(self):
        with self.process.stdout as stream:
            while True:
                prefix = stream.read(8)
                if len(prefix)!=8:
                    return
                size, tag = struct.unpack(">I4s",prefix)
                if not 8<=size<=1000000:
                    return
                box = prefix + stream.read(size-8)
                if len(box)!=size:
                    return
                if tag in (b"ftyp",b"moov"):
                    self.header += box
                elif tag==b"moof":
                    fragment = box
                elif tag==b"mdat":
                    self.groups[len(self.groups)] = fragment + box

    def finish(self):
        try:
            self.process.stdin.close()
            self.process.wait(timeout=8)
        except (OSError,subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()
        self.reader.join()
        self.expires = time.monotonic()+60
        return (self.process.returncode==0 and self.header and self.times and
                len(self.groups)==(len(self.times)+FPS-1)//FPS)

    def bounds(self, cut):
        return bisect_left(self.times,cut["start"]),bisect_right(self.times,cut["end"])

    def keep(self, cuts):
        wanted = set()
        for cut in cuts:
            a,b = self.bounds(cut)
            wanted.update(range(a//FPS,(b+FPS-1)//FPS))
        self.groups = {i:part for i,part in self.groups.items() if i in wanted}


    def edit(self, exe, cuts):
        # Group overlapping lead-ins before cutting. Keep one chapter per action
        # even when a pass, shot and goal are part of the same possession.
        scenes = []
        partial = False
        for cut in sorted(cuts,key=lambda c:c["start"]):
            a,b = self.bounds(cut)
            t = cut["t"]
            if a>=b:
                partial = True
                continue
            at = min(range(a,b),key=lambda i:abs(self.times[i]-t))
            if abs(self.times[at]-t)>20 or b-a<3:
                partial = True
                continue
            if any(y-x>60 for x,y in zip(self.times[a:b],self.times[a+1:b])):
                partial = True
            if scenes and a<=scenes[-1][1]:
                scenes[-1][1] = max(scenes[-1][1],b)
            else:
                scenes.append([a,b,[]])
            scenes[-1][2].append((at,t))
        if not scenes:
            return None

        # Feed just the needed independent GOPs to FFmpeg, rebasing their
        # sample clocks. Never include preceding gameplay in the finished file.
        source = bytearray(self.header)
        offsets = {}
        for a,b,_ in scenes:
            for i in range(a//FPS,(b+FPS-1)//FPS):
                if i in offsets:
                    continue
                offsets[i] = len(offsets)*FPS
                part = bytearray(self.groups[i])
                tfdt = part.index(b"tfdt")
                if part[tfdt+4]!=1:
                    raise ValueError("unexpected fragment clock")
                struct.pack_into(">Q",part,tfdt+8,offsets[i]*1000//FPS)
                struct.pack_into(">I",part,part.index(b"mfhd")+8,len(offsets))
                source.extend(part)

        graph = ["[0:v]split="+str(len(scenes))+"".join(f"[s{i}]" for i in range(len(scenes)))]
        length, previous, markers = 0, 0, []
        for j,(a,b,actions) in enumerate(scenes):
            start = offsets[a//FPS]+a%FPS
            # Restore the pace of play even if GPU readback skipped frames.
            # Keep the chapter on the same action after resampling.
            n = min(2*(b-a),max(b-a,round((self.times[b-1]-self.times[a])*FPS/100)+1))
            def position(frame):
                return round((frame-a)*(n-1)/(b-a-1))
            # A short dissolve in the handles. Do not blend over a scoring
            # frame when a scene ends at the whistle or starts at kickoff.
            overlap = min(6,previous,min(position(at) for at,_ in actions),n//3)
            length -= overlap
            graph.append(f"[s{j}]trim=start_frame={start}:end_frame={start+b-a},"
                         f"settb=AVTB,setpts=N*40000*{n}/{b-a},fps={FPS},"
                         f"tpad=stop_mode=clone:stop={n},trim=end_frame={n},settb=AVTB[shot{j}]")
            if j:
                join = (f"xfade=transition=fade:duration={overlap/FPS}:offset={length/FPS}"
                        if overlap else "concat=n=2:v=1:a=0")
                graph.append(f"[{last}][shot{j}]{join}[mix{j}]")
            last = f"mix{j}" if j else "shot0"
            for frame,t in actions:
                markers.append(dict(t=t,at=length+position(frame),start=length+overlap))
            length += n
            previous = min(n//3,n-1-max(position(at) for at,_ in actions))
        # Ease in, then hold the last frame briefly before the fade out.
        fade_in = min(4,markers[0]["at"])
        lead = f"fade=in:s=0:n={fade_in}," if fade_in else ""
        graph.append(f"[{last}]tpad=stop_mode=clone:stop=10,settb=1/{FPS},setpts=N,{lead}"
                     f"fade=out:s={length+1}:n=8,format=yuv420p[out]")
        for budget in (42000,32000):
            rate = min(3600,budget*FPS//(length+10))
            result = subprocess.run([exe,"-loglevel","error","-nostdin","-threads","2","-i","pipe:0",
                "-filter_complex_threads","1","-filter_complex",";".join(graph),"-map","[out]",
                "-an","-c:v","libx264","-threads","2","-preset","veryfast","-crf","18",
                "-maxrate",f"{rate}k","-bufsize",f"{rate}k","-r",str(FPS),*MP4],
                input=source,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=100,creationflags=FLAGS)
            if result.returncode or not result.stdout:
                raise ValueError(result.stderr[:500])
            if len(result.stdout)<=MAX_BYTES:
                return dict(video=base64.b64encode(result.stdout).decode("ascii"),
                            markers=sorted(markers,key=lambda m:m["t"]),partial=partial)
        return None


class Recorder:
    def __init__(self, ipc, history, send):
        self.ipc, self.history, self.send = ipc, history, send
        self.pending = queue.Queue()
        self.stop = threading.Event()
        self.exe = encoder()
        self.threads = []
        self.buffers = {}
        self.active = None
        self.lock = threading.Lock()

    def available(self, mid):
        with self.lock:
            return self.active==mid or mid in self.buffers

    def __enter__(self):
        if self.exe:
            for target in (self.capture, self.upload):
                thread = threading.Thread(target=target, daemon=True)
                self.threads.append(thread)
                thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        for thread in self.threads:
            thread.join(timeout=12)
        with self.lock:
            self.buffers.clear()
        try:
            (self.ipc/"film.bin").unlink(missing_ok=True)
        except PermissionError:
            pass

    def capture(self):
        with (self.ipc/"film.bin").open("x+b") as f:
            f.truncate(8*STRIDE)
            with mmap.mmap(f.fileno(), 8*STRIDE) as shared:
                self.consume(shared)

    def consume(self, shared):
        pos, mid, film = 0, None, None
        reap = 0
        while True:
            # Expire old footage even while the uploader is busy or offline.
            now = time.monotonic()
            if now >= reap:
                with self.lock:
                    self.buffers = {k:v for k,v in self.buffers.items() if now<v.expires}
                reap = now+1
            packet = None
            if shared[pos]:
                data = shared[pos+1:pos+64].split(b"\0",1)[0]
                if re.fullmatch(rb"[0-9]{9,11}-[0-9]{1,22} [0-9]{1,6}",data):
                    name, tick = data.decode("ascii").split()
                    packet = name, int(tick), shared[pos+64:pos+STRIDE]
                shared[pos] = 0
                pos = (pos+STRIDE) % (8*STRIDE)
            if mid and ((packet and packet[0]!=mid) or (not packet and
                    (self.stop.is_set() or not (self.history/(mid+".part")).exists()))):
                if film and film.finish() and (self.history/(mid+".txt")).exists():
                    with self.lock:
                        self.buffers[mid] = film
                with self.lock:
                    self.active = None
                film, mid = None, None
            if not packet:
                if self.stop.wait(.005) and not mid:
                    return
                continue
            name, tick, pixels = packet
            if not mid:
                mid = name
                try:
                    film = Buffer(self.exe)
                    with self.lock:
                        self.active = name
                except OSError:
                    continue
            if film and len(film.times)<FPS*LIMIT and (not film.times or tick>film.times[-1]):
                try:
                    film.process.stdin.write(pixels)
                    film.times.append(tick)
                except OSError:
                    film.finish()
                    film = None

    def upload(self):
        while not self.stop.is_set() or not self.pending.empty():
            try:
                mid,ref,jobs,saves = self.pending.get(timeout=.25)
            except queue.Empty:
                continue
            self.publish(mid,ref,jobs,saves)

    def publish(self,mid,ref,jobs,saves):
        for _ in range(100):
            with self.lock:
                film = self.buffers.get(mid)
                if not film and self.active!=mid:
                    return
            if film:
                break
            time.sleep(.1)
        if not film:
            return
        if saves is not None:
            # Only short goal/save windows remain eligible for postgame Y.
            film.keep(saves+[cut for _,job in jobs for cut in job["cuts"]])
            film.expires = time.monotonic()+300
        for grant,job in jobs:
            try:
                movie = film.edit(self.exe,job["cuts"])
                if movie:
                    for attempt in range(3):
                        try:
                            self.send("film",id=ref,key=grant,clip=job["clip"],**movie)
                            break
                        except OSError:
                            if attempt==2:
                                raise
                            time.sleep(2+attempt*3)
            except (OSError,ValueError,RuntimeError,struct.error,KeyError,subprocess.TimeoutExpired):
                pass  # Video failure never invalidates a score.
        if saves is not None:
            film.keep(saves)
