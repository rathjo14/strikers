"""Build and verify a self-contained Windows Match Lab helper, without any player files."""
import importlib.metadata
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "dist/lab-bundle"
HELPER = OUTPUT / "MatchLab/MatchLab.exe"


def check(exe):
    with tempfile.TemporaryDirectory(prefix="strikers lab test ") as temp:
        folder = Path(temp)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "STRIKERS_"))}
        env.update(STRIKERS_USER_DIR=temp, PATH=os.path.join(os.environ["SystemRoot"], "System32"))
        subprocess.run([exe, "--self-test"], env=env, cwd=temp, timeout=25, check=True)
        ipc = folder / "session"
        parent = subprocess.Popen([sys.executable, "-I", "-c", "input()"], stdin=subprocess.PIPE)
        try:
            child = subprocess.Popen([exe, "--attach", str(parent.pid), ipc], env=env, cwd=temp)
            try:
                for _ in range(160):
                    if (ipc / "state.txt").is_file() or child.poll() is not None:
                        break
                    time.sleep(.1)
                lines = (ipc / "state.txt").read_text().splitlines()
                if lines[0] != "off" or lines[2:6] != ["Guest"] * 4:
                    raise RuntimeError("Expected four unlinked guest slots")
            finally:
                parent.communicate(b"\n", timeout=5)
                if child.wait(timeout=15):
                    raise RuntimeError("Match Lab did not shut down normally")
        finally:
            if parent.poll() is None:
                parent.communicate(b"\n", timeout=5)
        if ipc.exists() or not (folder/"match-history/controllers.bin").is_file():
            raise RuntimeError("Session cleanup or local storage failed")
        print("Match Lab passed offline QR, controller storage and process tests.")


def build():
    work = ROOT / "dist/lab-work"
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
                    "--name", "MatchLab", "--noupx", "--distpath", OUTPUT, "--specpath", work,
                    "--workpath", work, ROOT / "tools/match_link.py"], cwd=ROOT, check=True)
    notices = HELPER.parent / "licenses"
    notices.mkdir(exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix)/"LICENSE.txt", notices/"Python.txt")
    for package in ("qrcode", "colorama", "pyinstaller"):
        dist = importlib.metadata.distribution(package)
        license_file = next(p for p in dist.files if p.name.lower() in ("license", "license.txt", "license.rst", "copying.txt"))
        shutil.copyfile(dist.locate_file(license_file), notices/(package+".txt"))
    check(HELPER)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        check(Path(sys.argv[1]).resolve())
    else:
        build()
