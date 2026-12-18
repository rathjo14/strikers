"""Offline tests. No controller grants, network, desktop or microphone."""
from pathlib import Path
import base64
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import match_video as video


class FilmTests(unittest.TestCase):
    def test_video_disabled(self):
        with patch.dict(os.environ, STRIKERS_MATCH_VIDEO="0"):
            self.assertIsNone(video.encoder())

    @unittest.skipUnless(video.encoder(), "FFmpeg unavailable")
    def test_capture_only_publishes_completed_game(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            calls = []
            def send(op,**kwargs):
                calls.append((op,kwargs))
                return {"complete":True}
            recorder=video.Recorder(root,root,send)
            shared=bytearray(8*video.STRIDE)
            cursor=0
            def wait(test):
                until=time.monotonic()+8
                while not test() and time.monotonic()<until:
                    time.sleep(.01)
                self.assertTrue(test())
            def game(name,count,complete):
                nonlocal cursor
                part=root/(name+".part")
                part.touch()
                for frame in range(count):
                    offset=(cursor%8)*video.STRIDE
                    wait(lambda: not shared[offset])
                    header=f"{name} {4*frame}\0".encode()
                    shared[offset+1:offset+1+len(header)] = header
                    shared[offset]=1
                    cursor+=1
                wait(lambda:not shared[offset])
                if complete:
                    part.rename(part.with_suffix(".txt"))
                else:
                    part.unlink()
            worker=threading.Thread(target=recorder.consume,args=(shared,),daemon=True)
            worker.start()
            try:
                game("1797600000-1",4,False)
                game("1797600001-2",150,True)
                wait(lambda: "1797600001-2" in recorder.buffers)
                self.assertNotIn("1797600000-1", recorder.buffers)
                self.assertFalse(list(root.glob("film-*")))
                self.assertFalse(calls)
                cuts = [dict(t=t,start=t-40,end=t+40) for t in (52,60,540)]
                recorder.pending.put(("1797600001-2","a"*64,[("fake",dict(clip="evil",cuts=cuts))],[]))
            finally:
                recorder.stop.set()
                worker.join(8)
            recorder.upload()
            self.assertEqual(len(calls),1)
            op, data = calls[0]
            self.assertEqual((op,data["clip"]),("film","evil"))
            # 23 frames in the first merged scene, 7 safe frames of overlap.
            self.assertEqual([m["at"] for m in data["markers"]],[10,12,26])
            self.assertFalse(recorder.buffers["1797600001-2"].groups)
            self.assertFalse(list(root.glob("film-*")))

    @unittest.skipUnless(video.encoder(), "FFmpeg unavailable")
    def test_dissolve_preserves_chapter_frames(self):
        exe = video.encoder()
        film = video.Buffer(exe)
        for i in range(90):
            # Black -> white with a grey action frame in each scene.
            level = 120 if i in (20,65) else (0 if i<45 else 255)
            film.process.stdin.write(bytes([level])*(video.STRIDE-64))
            film.times.append(i*4)
        self.assertTrue(film.finish())
        cuts = [dict(start=0,t=80,end=156),dict(start=200,t=260,end=356)]
        film.keep(cuts)
        edit = film.edit(exe,cuts)
        pixels = subprocess.run([exe,"-loglevel","error","-i","pipe:0","-vf","scale=1:1",
                                 "-f","rawvideo","-pix_fmt","gray","pipe:1"],
                                input=base64.b64decode(edit["video"]),stdout=subprocess.PIPE,
                                timeout=15,check=True,creationflags=video.FLAGS).stdout
        for marker in edit["markers"]:
            self.assertAlmostEqual(pixels[marker["at"]],120,delta=7)
        self.assertEqual(list(pixels[32:41]),sorted(pixels[32:41]))
        self.assertLess(pixels[33],22)
        self.assertGreater(pixels[39],233)
