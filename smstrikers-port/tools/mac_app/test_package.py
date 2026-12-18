"""Test the distributed ZIP, then exercise its normal startup with a disposable client."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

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


def test(archive):
    with tempfile.TemporaryDirectory(prefix="Strikers (3) ") as tmp:
        root = Path(tmp)
        subprocess.run(["ditto", "-x", "-k", archive, root], check=True)
        app = root / "Strikers.app"
        binary = app / "Contents/MacOS/Strikers"
        game = app / "Contents/Helpers/strikers"
        for exe in (binary, game):
            subprocess.run(["lipo", exe, "-verify_arch", "x86_64"], check=True)
            subprocess.run(["xcrun", "vtool", "-show-build", exe], check=True)
        assert (game.parent / "input-prompts/LICENSE-Kenney.txt").is_file()
        subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
        env = dict(PATH="/usr/bin:/bin", HOME=str(Path.home()), STRIKERS_USER_DIR=tmp,
                   STRIKERS_DATA=str(root / "test data"), PYTHONHOME="/missing", PYTHONPATH="/missing")
        subprocess.run([binary, "--self-test"], cwd=root, env=env, timeout=45, check=True)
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
