"""Package a built Intel game as a relocatable Finder app with embedded Match Lab."""
import hashlib
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RUNTIME = ("https://github.com/astral-sh/python-build-standalone/releases/download/"
           "20261215/cpython-3.11.18%2B20261215-x86_64-apple-darwin-install_only.tar.gz")
DIGEST = "7131faaefc67e6ac91fe6358c332997b1978e8bffc4d7f876f6c4cc9405b9be3"
LIB = "libpython3.11.dylib"


def run(*args):
    subprocess.run(args, check=True)


def runtime(work):
    archive = work / "runtime.tar.gz"
    urllib.request.urlretrieve(RUNTIME, archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != DIGEST:
        raise RuntimeError("Wrong Python runtime digest")
    run("tar", "-xzf", archive, "-C", work)
    return work / "python"


def sign(binary):
    run("lipo", binary, "-verify_arch", "x86_64")
    versions = subprocess.check_output(["otool", "-arch", "x86_64", "-l", binary], text=True)
    for major, minor in re.findall(r"(?:\bminos|LC_VERSION_MIN_MACOSX\s+cmdsize \d+\s+version) (\d+)\.(\d+)", versions):
        if (int(major), int(minor)) > (11, 0):
            raise RuntimeError(f"{binary.name} needs macOS {major}.{minor}")
    run("codesign", "--force", "--sign", "-", binary)


def package(game, work, destination):
    python = runtime(work)
    app = work / "Strikers Launcher.app"
    contents = app / "Contents"
    resources = contents / "Resources"
    frameworks = contents / "Frameworks"
    helpers = contents / "Helpers"
    mac = contents / "MacOS"
    packages = resources / "packages"
    lab = resources / "lab"
    for directory in (frameworks, mac, lab, helpers):
        directory.mkdir(parents=True)
    info = dict(CFBundleIdentifier="org.smstrikers.port.launcher", CFBundleName="Strikers Launcher",
                CFBundleExecutable="Strikers Launcher", CFBundlePackageType="APPL", CFBundleVersion="2",
                CFBundleShortVersionString="1.1", CFBundleIconFile="strikers.icns",
                LSMinimumSystemVersion="11.0", NSHighResolutionCapable=True,
                NSDesktopFolderUsageDescription="Strikers reads the game disc you select.",
                NSDownloadsFolderUsageDescription="Strikers reads the game disc you select.",
                NSDocumentsFolderUsageDescription="Strikers reads the game disc you select.")
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    shutil.copy2(ROOT / "assets/icon/strikers.icns", resources)
    shutil.copy2(game / "strikers", helpers)
    shutil.copytree(game / "licenses", resources / "licenses")
    shutil.copytree(game / "input-prompts", resources / "input-prompts")
    (helpers / "input-prompts").symlink_to("../Resources/input-prompts")
    shutil.copy2(python / "lib" / LIB, frameworks)
    shutil.copytree(python / "lib/python3.11", resources / "lib/python3.11",
                    ignore=shutil.ignore_patterns("site-packages", "test", "tests", "ensurepip",
                        "config-3.11-darwin", "tkinter", "_tkinter*", "turtledemo", "idlelib", "__pycache__"))
    run(python / "bin/python3", "-I", "-m", "pip", "install", "--no-compile", "--only-binary=:all:",
        "--platform", "macosx_11_0_x86_64", "--target", packages,
        "qrcode==8.2", "imageio-ffmpeg==0.6.0", "cryptography", "certifi")
    (packages / "certifi/cacert.pem").rename(lab / "roots.crt")
    shutil.rmtree(packages / "bin", ignore_errors=True)
    encoder, = (packages / "imageio_ffmpeg/binaries").glob("ffmpeg-*")
    encoder.rename(helpers / "ffmpeg")
    (helpers / "ffmpeg").chmod(0o755)
    for name in ("match_link", "match_stats", "match_history", "match_video"):
        shutil.copy2(HERE.parent / (name + ".py"), lab)
    shutil.copy2(HERE / "mac_session.py", lab)
    run("clang", "-arch", "x86_64", "-mmacosx-version-min=11.0", "-fobjc-arc",
        "-I", python / "include/python3.11", HERE / "runtime.m", "-dynamiclib",
        "-framework", "Foundation", "-L", frameworks, "-lpython3.11",
        "-Wl,-rpath,@loader_path", "-Wl,-install_name,@rpath/MatchRuntime.dylib",
        "-o", frameworks / "MatchRuntime.dylib")
    run("clang", "-arch", "x86_64", "-mmacosx-version-min=11.0", "-fobjc-arc",
        HERE / "launcher.m", "-framework", "Cocoa", "-Wl,-export_dynamic", "-o", mac / "Strikers Launcher")
    for code in [*resources.rglob("*.so"), *frameworks.glob("*.dylib"), helpers / "strikers", helpers / "ffmpeg"]:
        sign(code)
    run("codesign", "--force", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)
    destination.parent.mkdir(parents=True, exist_ok=True)
    run("ditto", "-c", "-k", "--norsrc", "--keepParent", app, destination)
    print("Packaged", destination.name, flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="Intel Mac build ") as temp:
        package(Path(sys.argv[1]).resolve(), Path(temp), Path(sys.argv[2]).resolve())
