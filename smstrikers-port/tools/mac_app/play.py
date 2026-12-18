"""Intel Mac compatibility launcher. Only execute the fixed, packaged game."""
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

SUPPORT = Path(__file__).resolve().parent
ROOT = SUPPORT.parent
SUFFIXES = {".iso", ".gcm", ".gcz", ".ciso"}


def choose_disc():
    # Use the original loose game layout when a player already has their disc
    # beside the game. Otherwise a picker avoids ever having to type its path.
    if (ROOT / "files").is_dir():
        return ROOT / "files"
    images = [p for p in ROOT.iterdir() if p.suffix.lower() in SUFFIXES and p.is_file()]
    if len(images) == 1:
        return images[0]
    print("Choose your existing Strikers disc image in the file picker.")
    result = subprocess.run(["/usr/bin/osascript", "-e", "activate", "-e",
        'POSIX path of (choose file with prompt "Select your Strikers disc image (.iso, .gcm, .ciso or .gcz)")'],
        stdout=subprocess.PIPE, text=True)
    if result.returncode:
        return None
    path = Path(result.stdout.rstrip("\n"))
    if path.suffix.lower() not in SUFFIXES or not path.is_file():
        print("Choose the game disc image inside your old Strikers folder.")
        return None
    return path


def main():
    if sys.version_info < (3, 7):
        print("This edition needs Python 3.7 or later.")
        return 1
    print("Python %s is ready." % sys.version.split()[0])
    sys.path.insert(0, str(SUPPORT))
    os.environ.update(SSL_CERT_FILE=str(SUPPORT / "roots.crt"), PATH=str(SUPPORT) + ":/usr/bin:/bin")
    import match_link

    exe = ROOT / "strikers"
    expected = (SUPPORT / "game.sha256").read_text("ascii").strip()
    if hashlib.sha256(exe.read_bytes()).hexdigest() != expected:
        print("The game file doesn't match this package. Extract a fresh copy of the ZIP.")
        return 1
    disc = choose_disc()
    if disc is None:
        return 1
    os.environ["STRIKERS_DATA"] = str(disc)
    folder = match_link.history_folder()
    folder.mkdir(parents=True, exist_ok=True)
    user = folder.parent
    config = user / "strikers.ini"
    if not config.exists():
        config.touch(mode=0o600, exist_ok=False)
    os.environ.update(STRIKERS_USER_DIR=str(user), STRIKERS_CONFIG=str(config))
    with (folder / "link.lock").open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another copy of Match Lab is running. Close it before playing.")
            return 1
        print("Starting Match Lab for this session…")
        match_link.mac_https()
        with tempfile.TemporaryDirectory(prefix="strikers-lab-") as session:
            client = match_link.Companion(folder, Path(session), session_only=True)
            client.note = "Session only. Sign in each time you open the game."
            client.publish()
            print("Match Lab ready. Opening the game now.")
            print("In Online Play, sign in by browser or QR code. Leave Remember unchecked.")
            print("Wait for uploads to finish before quitting.")
            status = client.run(exe)
            if status:
                print("Strikers closed with status %d." % status)
            return status


if __name__ == "__main__":
    sys.exit(main())
