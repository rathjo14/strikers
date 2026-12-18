"""Create the loose Intel Mac package using the verified retail-free game archive."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
COMMAND = "Play Strikers.command"


def fingerprint(game):
    (game.parent / "support/game.sha256").write_text(hashlib.sha256(game.read_bytes()).hexdigest())


def build(game, archive):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "Strikers Big Sur"
        support = root / "support"
        support.mkdir(parents=True)
        for folder in ["input-prompts", "licenses"]:
            shutil.copytree(game / folder, root / folder)
        shutil.copy2(game / "strikers", root)
        fingerprint(root / "strikers")
        shutil.copy2(HERE / COMMAND, root)
        (root / COMMAND).chmod(0o755)
        shutil.copy2(HERE / "play.py", support)
        for module in ["match_history", "match_stats", "match_video", "match_link"]:
            shutil.copy2(HERE.parent / (module + ".py"), support)
        internal = game / "MatchLab/_internal"
        shutil.copy2(internal / "roots.crt", support)
        ffmpeg, = (internal / "imageio_ffmpeg/binaries").glob("ffmpeg-*")
        shutil.copy2(ffmpeg, support / "ffmpeg")
        (support / "ffmpeg").chmod(0o755)
        for name in ["certifi-0.txt", "imageio-ffmpeg-0.txt"]:
            shutil.copy2(game / "MatchLab/licenses" / name, root / "licenses")
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-compile", "--only-binary=:all:",
                        "--target", support, "--python-version", "3.7", "qrcode==7.4.2",
                        "typing-extensions==4.7.1", "pypng==0.20220715.0"], check=True)
        if (support / "bin").exists():
            shutil.rmtree(support / "bin")
        archive.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ditto", "-c", "-k", "--norsrc", "--keepParent", root, archive], check=True)


def test(archive):
    from test_package import PROBE
    import os
    with tempfile.TemporaryDirectory(prefix="Install (3) ") as tmp:
        subprocess.run(["ditto", "-x", "-k", archive, tmp], check=True)
        root = Path(tmp) / "Strikers Big Sur"
        command = root / COMMAND
        user = Path(tmp) / "Player"
        vault = user / "match-history/controllers.bin"
        vault.parent.mkdir(parents=True)
        vault.write_bytes(b"existing private data must not be touched")
        (root / "files").mkdir()
        env = dict(PATH=os.environ["PATH"], HOME=tmp, STRIKERS_USER_DIR=str(user),
                   STRIKERS_NO_MESSAGEBOX="1", PYTHONPATH="/unused")
        game = root / "strikers"
        encoder = root / "support/ffmpeg"
        for binary in (game, encoder):
            subprocess.run(["lipo", binary, "-verify_arch", "x86_64"], check=True)
        subprocess.run([encoder, "-version"], check=True, timeout=10, stdout=subprocess.DEVNULL)
        result = subprocess.run([command], cwd=tmp, env=env, timeout=20, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        print(result.stdout, flush=True)
        assert "Python 3.7." in result.stdout
        assert "Match Lab ready" in result.stdout
        assert result.returncode == 1 and "game data not found" in result.stdout
        # Substitute an offline client in the disposable copy only.
        game.write_text(PROBE)
        fingerprint(game)
        subprocess.run([command], cwd=tmp, env=env, timeout=20, check=True)
        assert not Path((user / "verified").read_text()).exists()
        assert vault.read_bytes() == b"existing private data must not be touched"
        print("Python 3.7, Intel game, FFmpeg, offline QR, session cleanup and saved vault checks passed.")


if __name__ == "__main__":
    if sys.argv[1] == "--test":
        test(Path(sys.argv[2]).resolve())
    else:
        build(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
