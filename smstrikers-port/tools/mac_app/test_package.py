"""Test the distributed ZIP, then exercise its normal startup with a disposable client."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time

# No disc or network. Read the initial roster immediately, just as the game can,
# then ask for a QR code through the same request file Online Play uses.
PROBE = r"""#!/bin/sh
set -eu
cd "$STRIKERS_LAB_DIR"
test -f "$STRIKERS_CONFIG"
test "$(sed -n '1p' state.txt)" = off
test "$(grep -cx Guest state.txt)" = 4
printf '1 pair\n' > command.tmp
mv command.tmp command.txt
for i in $(seq 1 60); do
    if awk 'NR==7 {w=$2; pad=$1} NR==8 {ok=pad==1 && w>0 && length($0)==w*w} END {exit !ok}' state.txt; then
        printf '1 cancel\n' > command.txt
        printf '%s' "$PWD" > "$STRIKERS_USER_DIR/verified"
        exit 0
    fi
    sleep 0.05
done
exit 1
"""


def test_real_game(binary, root, env):
    # No game data belongs in CI. The real executable must reach its own DVD
    # check through the signed app and report the missing data, not a loader
    # error. Wait for the launcher to finish cleanup before closing its alert.
    log = root / "startup.log"
    empty = Path(env["STRIKERS_DATA"])
    empty.mkdir()
    with log.open("wb") as output:
        process = subprocess.Popen([binary], cwd=root, stderr=output,
                                   env=dict(env, STRIKERS_NO_MESSAGEBOX="1", TMPDIR=str(root)))
        try:
            for _ in range(200):
                if (b"Super Mario Strikers: game data not found" in log.read_bytes()
                        and (root / "match-history/link.lock").exists()
                        and not list(root.glob("strikers-lab-*"))):
                    print("Signed app launched the actual Intel game through its disc check.")
                    return
                if process.poll() is not None:
                    break
                time.sleep(.1)
            raise RuntimeError("Real game failed to reach the disc check: " + log.read_text()[-1500:])
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=5)


def test(archive):
    with tempfile.TemporaryDirectory(prefix="Strikers (3) ") as tmp:
        root = Path(tmp)
        subprocess.run(["ditto", "-x", "-k", archive, root], check=True)
        app = root / "Strikers Launcher.app"
        binary = app / "Contents/MacOS/Strikers Launcher"
        game = app / "Contents/Helpers/strikers"
        for exe in (binary, game):
            subprocess.run(["lipo", exe, "-verify_arch", "x86_64"], check=True)
            subprocess.run(["xcrun", "vtool", "-show-build", exe], check=True)
        assert (game.parent / "input-prompts/LICENSE-Kenney.txt").is_file()
        subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
        deps = subprocess.check_output(["otool", "-L", binary], text=True)
        assert "libpython" not in deps and "MatchRuntime" not in deps
        # Launch the bundle through Launch Services just as Finder does.
        # No game data, command-line arguments, or saved defaults.
        probe = root / "window-check"
        subprocess.run(["clang", "-fobjc-arc", Path(__file__).with_name("test_window.m"),
                        "-framework", "Cocoa", "-framework", "CoreGraphics", "-o", probe], check=True)
        launch_log = root / "finder.log"
        launch_log.touch()
        subprocess.run(["open", "-n", "--stderr", launch_log, app], check=True, timeout=30)
        try:
            subprocess.run([probe, app], check=True, timeout=55)
        except Exception:
            sample = subprocess.run(["sample", "Strikers Launcher", "1", "20"],
                                    capture_output=True, text=True, timeout=15)
            print(sample.stdout.split("Thread_", 2)[1][:14000] if "Thread_" in sample.stdout
                  else sample.stdout[:400], sample.stderr[:300])
            raise
        finally:
            if launch_log.exists():
                print(launch_log.read_text()[-1600:])
        env = dict(PATH="/usr/bin:/bin", HOME=str(Path.home()), STRIKERS_USER_DIR=tmp,
                   STRIKERS_DATA=str(root / "test data"), PYTHONHOME="/missing", PYTHONPATH="/missing")
        subprocess.run([binary, "--self-test"], cwd=root, env=env, timeout=45, check=True)
        test_real_game(binary, root, env)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
        # Replace only the extracted test copy after the signed app passed above.
        game.unlink()
        game.write_text(PROBE)
        game.chmod(0o755)
        subprocess.run([binary], cwd=root, env=env, timeout=25, check=True)
        session = Path((root / "verified").read_text())
        assert not session.exists()
        assert not (root / "match-history/controllers.bin").exists()
        print("Match Lab started before the client, supplied four slots and a QR code, then cleaned up.")


if __name__ == "__main__":
    test(Path(sys.argv[1]).resolve())
