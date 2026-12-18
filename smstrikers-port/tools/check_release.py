"""Inspect player archives before any CI upload. Never extract to inspect paths."""
import hashlib
from pathlib import Path, PurePosixPath
import sys
import tarfile
import zipfile


def required(platform):
    if platform == "macos-big-sur":
        return {"Strikers Big Sur/" + name for name in (
            "Play Strikers.command", "strikers", "input-prompts/LICENSE-Kenney.txt",
            "licenses/LICENSE-BSD.TXT", "support/ffmpeg", "support/roots.crt",
            "support/play.py", "support/game.sha256", "support/qrcode/__init__.py",
            "support/match_link.py", "support/match_history.py", "support/match_stats.py",
            "support/match_video.py")}
    if platform == "macos-intel-app":
        base = "Strikers Launcher.app/Contents/"
        return {base + name for name in (
            "MacOS/Strikers Launcher", "Info.plist", "Helpers/strikers", "Helpers/ffmpeg",
            "Frameworks/MatchRuntime.dylib",
            "Frameworks/libpython3.11.dylib", "Resources/lab/roots.crt",
            "Resources/lab/mac_session.py", "Resources/lab/match_link.py",
            "Resources/input-prompts/LICENSE-Kenney.txt", "Resources/licenses/LICENSE-BSD.TXT")}
    if platform == "switch":
        return {"switch/strikers/" + name for name in
                ("strikers.nro", "strikers.ini.example", "licenses/NOTICE-NVK.md")}
    common = {"strikers.ini.example", "input-prompts/LICENSE-Kenney.txt", "licenses/LICENSE-BSD.TXT"}
    if platform == "windows-x86_64":
        return common | {"strikers.exe", "strikers-settings.exe", "SDL3.dll", "Qt6Core.dll",
                         "platforms/qwindows.dll", "MatchLab/MatchLab.exe", "MatchLab.txt",
                         "Hosting Setup.cmd", "HostingSetup.ps1", "MatchLab/_internal/python311.dll"}
    if platform in ("macos-arm64", "macos-x86_64"):
        return common | {"strikers", "MatchLab/MatchLab", "MatchLab.txt", "MatchLab/_internal/roots.crt"}
    if platform in ("linux-arm64", "linux-x86_64"):
        return common | {"strikers", "strikers-settings", "MatchLab/MatchLab", "MatchLab/match_link.py",
                         "MatchLab/match_history.py", "MatchLab/match_stats.py", "MatchLab/match_video.py", "MatchLab.txt"}
    raise ValueError("Unknown platform " + platform)


def inspect(platform, entries):
    missing = required(platform)
    seen = set()
    for name, size in entries:
        path = PurePosixPath(name.replace("\\", "/"))
        parts = path.as_posix().lower().split("/")
        if path.is_absolute() or ".." in parts or ":" in name or path in seen:
            raise ValueError("Invalid or duplicate archive path " + name)
        seen.add(path)
        private = {"controllers.bin", "match-history", "match-stats", "profiles.sqlite3",
                   "strikers.ini", ".git", "strikers.log", "state.txt", "boot.dol"}
        if (private.intersection(parts) or parts[-1].startswith(".env") or
                (platform in ("macos-intel-app", "macos-big-sur") and "matchlab" in parts) or
                path.suffix.lower() in {".iso", ".gcm", ".gcz", ".ciso", ".rvz", ".wbfs",
                                        ".sqlite3", ".pem", ".p12", ".key", ".pass"}):
            raise ValueError("Private file in archive " + name)
        if size > 0:
            missing.discard(path.as_posix())
    if missing:
        raise ValueError("Missing or empty files: " + ", ".join(sorted(missing)))


def check(platform, archive):
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            inspect(platform, ((i.filename, i.file_size) for i in z.infolist() if not i.is_dir()))
            if z.testzip():
                raise ValueError("Corrupt ZIP")
    else:
        with tarfile.open(archive, "r:gz") as t:
            inspect(platform, ((i.name, i.size if i.isfile() else 0) for i in t if not i.isdir()))
    digest = hashlib.sha256()
    with archive.open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""):
            digest.update(block)
    print(digest.hexdigest(), archive.name)


if __name__ == "__main__":
    check(sys.argv[1], Path(sys.argv[2]))
