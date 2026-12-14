"""Builds dist/LuxTunes-macOS-<processor>.zip, the Mac app (LuxTunes.app, zipped).

Used by the Mac jobs in .github/workflows; it can also be run by hand on a
Mac with Python 3.12, the Xcode command line tools and Homebrew (or, on an
Intel Mac, MacPorts: sudo port install libmtp nasm pkgconfig gnupg2), from
the project folder:
    brew install libmtp nasm pkg-config gnupg
    bash packaging/appimage/build_ffmpeg.sh build/ffmpeg-mac
    python3.12 -m venv build/venv && source build/venv/bin/activate
    pip install -c packaging/build-constraints.txt . pyinstaller
    python packaging/macos/build.py build/ffmpeg-mac

  FFmpeg (ffmpeg and ffprobe, for converting songs and importing CDs) comes
  from the folder given, made on this Mac by packaging/appimage/build_ffmpeg.sh.
  libmtp (Android phones over USB, core/android/mtp.py) comes from Homebrew,
  or from MacPorts (/opt/local) where Homebrew does not have it.
  Both are tried first, and the build stops if either does not work.

  1. PyInstaller bundles LuxTunes, Python and libmtp into LuxTunes.app.
  2. FFmpeg goes into LuxTunes.app/Contents/Resources/ffmpeg, Info.plist gets
     what macOS shows when LuxTunes asks for access, and the app is signed
     (ad hoc: it runs, but macOS asks the first time whether to open it).
  3. The app is zipped with ditto, which keeps what a Mac app needs.
The app is built for the processor of the Mac that builds it, and runs on
the macOS version of that Mac's Homebrew (or MacPorts) libraries, or later.
Everything it makes goes into build/macos and dist.
"""

from __future__ import annotations

import ast
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "packaging" / "macos"
WORK = ROOT / "build" / "macos"
DIST = ROOT / "dist"
BUNDLE_ID = "io.github.metric-ambient.luxtunes"       # (core/updater.py checks it)
LOWEST_MACOS = "12.0"

USAGE = {
    "NSRemovableVolumesUsageDescription":
        "LuxTunes syncs iPods and imports audio CDs.",
    "NSNetworkVolumesUsageDescription":
        "LuxTunes plays music kept on network drives.",
    "NSDocumentsFolderUsageDescription":
        "LuxTunes adds music you keep in your Documents folder.",
    "NSDownloadsFolderUsageDescription":
        "LuxTunes adds music you keep in your Downloads folder.",
    "NSDesktopFolderUsageDescription":
        "LuxTunes adds music you keep on your desktop.",
    "NSLocalNetworkUsageDescription":
        "LuxTunes syncs your paired Android phone over Wi-Fi, when Wi-Fi sync is on.",
    "NSAppleEventsUsageDescription":
        "LuxTunes asks the Finder to move deleted songs to the Trash.",
}


def version() -> str:
    text = (ROOT / "src" / "luxtunes" / "__init__.py").read_text("utf-8")
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "__version__":
            return node.value.value
    raise SystemExit("no __version__ in src/luxtunes/__init__.py")


def processor() -> str:
    return "arm64" if platform.machine() == "arm64" else "x86_64"


def run(*command, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in command], check=True, **kwargs)


def make_icon(target: Path) -> Path:
    """LuxTunes.icns from the icon's PNG sizes."""
    resources = ROOT / "src" / "luxtunes" / "resources"
    iconset = WORK / "LuxTunes.iconset"
    iconset.mkdir()
    for size in (16, 32, 128, 256, 512):
        shutil.copy(resources / f"luxtunes-{size}.png", iconset / f"icon_{size}x{size}.png")
        if (resources / f"luxtunes-{size * 2}.png").is_file():
            shutil.copy(resources / f"luxtunes-{size * 2}.png",
                        iconset / f"icon_{size}x{size}@2x.png")
    run("iconutil", "-c", "icns", iconset, "-o", target)
    return target


MACPORTS_LIBMTP = Path("/opt/local/lib/libmtp.9.dylib")


def libmtp() -> Path:
    """Homebrew's libmtp (or MacPorts'), loaded once to be sure it works."""
    try:
        prefix = subprocess.run(["brew", "--prefix", "libmtp"], capture_output=True,
                                text=True).stdout.strip()
    except OSError:                              # no Homebrew
        prefix = ""
    library = Path(prefix) / "lib" / "libmtp.9.dylib" if prefix else MACPORTS_LIBMTP
    if not library.is_file():
        library = MACPORTS_LIBMTP
    if not library.is_file():
        raise SystemExit("libmtp isn't installed (brew install libmtp, or on an Intel Mac "
                         "sudo port install libmtp).")
    import ctypes
    try:
        ctypes.CDLL(str(library)).LIBMTP_Init()
    except (OSError, AttributeError) as error:
        raise SystemExit(f"libmtp doesn't load: {error}")
    return library.resolve()


def lowest_macos(binary: Path) -> str:
    """The oldest macOS a library was built for (its LC_BUILD_VERSION minos)."""
    out = subprocess.run(["otool", "-l", str(binary)], capture_output=True, text=True).stdout
    found = re.findall(r"minos (\d+(?:\.\d+)*)", out) or re.findall(r"version (\d+\.\d+)", out)
    return found[0] if found else LOWEST_MACOS


def newest(*versions: str) -> str:
    return max(versions, key=lambda v: tuple(int(p) for p in v.split(".")))


def ffmpeg(folder: Path) -> Path:
    print("Checking FFmpeg", flush=True)
    for name in ("ffmpeg", "ffprobe", "LICENSE", "SOURCES.txt"):
        if not (folder / name).is_file():
            raise SystemExit(f"{name} isn't in {folder}: make it with "
                             "packaging/appimage/build_ffmpeg.sh <folder>")
    encoders = subprocess.run([str(folder / "ffmpeg"), "-hide_banner", "-encoders"],
                              capture_output=True, text=True).stdout
    if "libmp3lame" not in encoders:
        raise SystemExit("That ffmpeg doesn't run (or can't make MP3s): not using it.")
    return folder


def bundle(icon: Path, mtp: Path) -> Path:
    print("1/3  Bundling LuxTunes with PyInstaller", flush=True)
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
        "--name", "LuxTunes", "--icon", icon, "--osx-bundle-identifier", BUNDLE_ID,
        "--distpath", WORK / "dist", "--workpath", WORK / "pyinstaller", "--specpath", WORK,
        "--collect-submodules", "luxtunes", "--collect-data", "luxtunes",
        "--hidden-import", "Foundation", "--hidden-import", "MediaPlayer",
        "--hidden-import", "truststore",
        "--add-binary", f"{mtp}:.",
        HERE / "launcher.py")
    app = WORK / "dist" / "LuxTunes.app"
    frameworks = app / "Contents" / "Frameworks"
    # The packages with compiled parts must be in the bundle.
    for pattern in ("cryptography/hazmat/bindings/_rust*.so", "numpy", "PySide6",
                    "libmtp*.dylib", "libusb*.dylib"):
        if not list(frameworks.glob(pattern)) and not list(
                (app / "Contents" / "Resources").glob(pattern)):
            raise SystemExit(f"{pattern} isn't in the bundle: is it installed for this build?")
    import importlib.util
    for module in ("Foundation", "MediaPlayer", "truststore"):
        if importlib.util.find_spec(module) is None:
            raise SystemExit(f"{module} isn't installed for this build (pip install .)")
    return app


def finish(app: Path, tools: Path, lowest: str) -> None:
    print("2/3  FFmpeg, Info.plist, and signing", flush=True)
    resources = app / "Contents" / "Resources" / "ffmpeg"
    resources.mkdir()
    for name in ("ffmpeg", "ffprobe", "LICENSE", "SOURCES.txt"):
        shutil.copy2(tools / name, resources / name)
    plist = app / "Contents" / "Info.plist"
    with open(plist, "rb") as handle:
        info = plistlib.load(handle)
    info.update(USAGE)
    info.update({"CFBundleName": "LuxTunes", "CFBundleDisplayName": "LuxTunes",
                 "CFBundleShortVersionString": version(), "CFBundleVersion": version(),
                 "LSMinimumSystemVersion": lowest,
                 "LSApplicationCategoryType": "public.app-category.music",
                 "NSHighResolutionCapable": True,
                 "NSHumanReadableCopyright": "Copyright © 2026 metric-ambient. GPL-3.0-or-later."})
    with open(plist, "wb") as handle:
        plistlib.dump(info, handle)
    for name in ("ffmpeg", "ffprobe"):
        run("codesign", "--force", "--sign", "-", resources / name)
    run("codesign", "--force", "--deep", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)
    print(f"     runs on macOS {lowest} and later ({processor()})", flush=True)


def main() -> None:
    if sys.platform != "darwin":
        raise SystemExit("Build the Mac app on a Mac.")
    if len(sys.argv) != 2:
        raise SystemExit("usage: python packaging/macos/build.py <FFmpeg folder>")
    tools = ffmpeg(Path(sys.argv[1]).resolve())
    mtp = libmtp()
    if WORK.exists():
        shutil.rmtree(WORK)                         # only this script's own build folder
    WORK.mkdir(parents=True)
    DIST.mkdir(exist_ok=True)
    app = bundle(make_icon(WORK / "LuxTunes.icns"), mtp)
    lowest = newest(LOWEST_MACOS, lowest_macos(mtp), lowest_macos(tools / "ffmpeg"))
    finish(app, tools, lowest)
    print("3/3  Zipping", flush=True)
    target = DIST / f"LuxTunes-macOS-{processor()}.zip"
    target.unlink(missing_ok=True)
    run("ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", app, target)
    print(f"Built {target}")


if __name__ == "__main__":
    main()
