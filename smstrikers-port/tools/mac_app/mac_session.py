"""Embedded Match Lab entry point. Never accepts a game path from command-line arguments."""
import ctypes
import fcntl
import os
import subprocess
from pathlib import Path
import sys
import tempfile


def start(test):
    lab = Path(__file__).resolve().parent
    contents = lab.parents[1]
    # Use the same trusted CA list and encoder check as the frozen desktop build.
    sys.frozen = True
    sys._MEIPASS = str(contents)
    os.environ["IMAGEIO_FFMPEG_EXE"] = str(contents / "Helpers/ffmpeg")
    import match_link
    if test:
        return match_link.self_test()

    history = match_link.history_folder()
    history.mkdir(parents=True, exist_ok=True)
    user = history.parent
    config = user / "strikers.ini"
    if not config.exists():
        config.touch(mode=0o600, exist_ok=False)
    os.environ.update(STRIKERS_CONFIG=str(config), STRIKERS_USER_DIR=str(user))
    with (history / "link.lock").open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 2
        with tempfile.TemporaryDirectory(prefix="strikers-lab-") as session:
            ipc = Path(session)
            try:
                client = match_link.Companion(history, ipc)
            except Exception:
                if (history / "controllers.bin").exists():
                    return 3
                raise
            if not (ipc / "state.txt").is_file():
                raise RuntimeError("Match Lab did not start")
            ready = ctypes.CDLL(None).StrikersGameStarted
            ready.argtypes = [ctypes.c_int]
            ready.restype = None
            game = contents / "Helpers/strikers"
            with subprocess.Popen([game], cwd=game.parent,
                                  env=dict(os.environ, STRIKERS_LAB_DIR=session)) as child:
                ready(child.pid)
                client.monitor(lambda: child.poll() is None)
                return 4 if child.returncode else 0
