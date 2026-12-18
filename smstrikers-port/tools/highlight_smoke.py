"""Exercise the native post-match reel in an isolated, offline Grudge Match."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


def verify(exe, data, folder):
    ipc = folder / "ipc"
    ipc.mkdir()
    # Simulate a linked controller locally. No companion, credentials or network calls.
    (ipc / "state.txt").write_bytes(b"rtest\nOffline fixture\nTester\nGuest\nGuest\nGuest\n0 0\n")
    ctl, log = folder / "control.txt", folder / "log.txt"
    ctl.touch()
    (folder / "user").mkdir()
    env = {k:v for k,v in os.environ.items() if not k.startswith("STRIKERS_")}
    opts = dict(DATA=data, LAB_DIR=ipc, LOG=log, USER_DIR=folder/"user", CONTROL=ctl,
                NO_MOVIES=1, AUDIO=0, DISCORD=0, NO_MESSAGEBOX=1, KEYBOARD=0, FULLSCREEN=0,
                LOG_SCENES=1, LOG_NIS=1, WINDOW_SIZE="640x360", FPS_LIMIT=0,
                FIXED_DT=16.6833, SEED=12345, BACKEND="null")
    env.update(SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software")
    env.update({"STRIKERS_"+key:str(value) for key,value in opts.items()})
    proc = subprocess.Popen([exe], cwd=exe.parent, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)

    def send(*commands):
        with ctl.open("a", newline="\n") as stream:
            stream.write("\n".join(commands)+"\n")

    def wait(pattern, timeout=15, start=0):
        end = time.monotonic()+timeout
        while time.monotonic()<end and proc.poll() is None:
            text = log.read_text(errors="replace") if log.exists() else ""
            found = re.compile(pattern).search(text, start)
            if found:
                return found
            time.sleep(.025)
        raise RuntimeError("Did not observe "+pattern)

    try:
        for scene,command in [(51,"press A"),(2,"press START"),(1,"cmd 25,3,2,1,0,1,0"),
                              (43,"cmd 3,0,0,0,90\ncmd 9")]:
            wait(f"enter scene {scene}\\b")
            time.sleep(.45)
            send(command)
        wait("fn='PlayHighlight'",90)
        for button,step in [("DOWN",0),("B",-1),("A",1),("A",1)]:
            text = log.read_text(errors="replace")
            send("press "+button+" 2")
            event = wait(r"\[reel\] manual "+str(step)+r" at .*?\n\[reel\] play (\d+)/(\d+)",
                         start=len(text))
            previous = re.findall(r"\[reel\] play (\d+)/",event.string[:event.start()])
            number,count = map(int,event.groups())
            if count<2 or number != (int(previous[-1])-1+step)%count+1:
                raise RuntimeError("Unexpected reel order")
            print(button,number,"of",count)
            time.sleep(.06)
        send("press Y 2")
        deadline = time.monotonic()+4
        while not (ipc/"favorite.txt").is_file() and time.monotonic()<deadline:
            time.sleep(.05)
        _,mid,pad,clock,kind = (ipc/"favorite.txt").read_text().split()
        if pad!="1" or kind not in ("6","8") or int(clock)<0 or not re.fullmatch(r"\d+-\d+",mid):
            raise RuntimeError("Invalid favorite")
        report = folder/"user"/"match-history"/(mid+".txt")
        play = "save" if kind=="6" else "goal"
        times = re.findall(r"\[play\] t=([\d.]+) e=([\d.]+) k="+play+" ",report.read_text())
        if not any(abs((float(t)+float(extra))*100-int(clock))<=200 for t,extra in times):
            raise RuntimeError("The selected play was not in the recording")
        # A single Start must reach the summary without opening the pause menu (57).
        send("press START")
        if "enter scene 57" in wait("enter scene 70").string:
            raise RuntimeError("Start opened pause during highlights")
        print("Favorite and return to match summary passed.")
    finally:
        send("quit")
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    if proc.returncode:
        raise RuntimeError(f"Client exited with {proc.returncode}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="strikers-reel-") as temp:
        verify(args.exe.resolve(), args.data.resolve(), Path(temp))
