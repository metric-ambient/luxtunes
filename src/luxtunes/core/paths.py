"""Finding music files on disk."""

from __future__ import annotations

import os
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"

# Where Homebrew and MacPorts install programs. A Mac app opened from the
# Finder gets a short PATH without these, so programs installed there (ffmpeg)
# would not be found.
MAC_TOOL_FOLDERS = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin")


def _local_app_data() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def data_home() -> Path:
    """~/.local/share, or $XDG_DATA_HOME: where LuxTunes keeps its own files.
    On Windows, AppData\\Local (settings, logs and backups stay on this computer);
    on a Mac, ~/Library/Application Support."""
    if os.environ.get("XDG_DATA_HOME"):
        return Path(os.environ["XDG_DATA_HOME"])
    if WINDOWS:
        return _local_app_data()
    if MAC:
        return Path.home() / "Library" / "Application Support"
    return Path.home() / ".local" / "share"


def cache_home() -> Path:
    """~/.cache, or $XDG_CACHE_HOME: files LuxTunes can always make again
    (on a Mac, ~/Library/Caches)."""
    if os.environ.get("XDG_CACHE_HOME"):
        return Path(os.environ["XDG_CACHE_HOME"])
    if WINDOWS:
        return _local_app_data() / "cache"
    if MAC:
        return Path.home() / "Library" / "Caches"
    return Path.home() / ".cache"


def add_mac_tool_folders() -> None:
    """On a Mac, put the folders Homebrew and MacPorts install programs in on
    PATH (after what is already there), so the programs LuxTunes runs are
    found when it is opened from the Finder."""
    if not MAC:
        return
    folders = os.environ.get("PATH", "").split(os.pathsep)
    for folder in MAC_TOOL_FOLDERS:
        if folder not in folders and os.path.isdir(folder):
            folders.append(folder)
    os.environ["PATH"] = os.pathsep.join(f for f in folders if f)


def find_program(name: str) -> str | None:
    """A program LuxTunes runs (ffmpeg, ffprobe): the one installed, else the
    one that comes with LuxTunes: inside the AppImage (usr/lib/ffmpeg, from
    packaging/appimage/build_ffmpeg.sh), on Windows in ffmpeg\\ beside
    LuxTunes.exe, and on a Mac in LuxTunes.app/Contents/Resources/ffmpeg."""
    import shutil
    found = shutil.which(name)
    if found:
        return found
    if MAC:
        if not getattr(sys, "frozen", False):
            return None
        contents = Path(sys.executable).resolve().parents[1]      # LuxTunes.app/Contents
        for candidate in (contents / "Resources" / "ffmpeg" / name,
                          contents / "MacOS" / "ffmpeg" / name):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        return None
    if not WINDOWS:
        appdir = os.environ.get("APPDIR")            # set while running as an AppImage
        if appdir:
            bundled = Path(appdir) / "usr" / "lib" / "ffmpeg" / name
            if bundled.is_file() and os.access(bundled, os.X_OK):
                return str(bundled)
        return None
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) else \
        Path(__file__).resolve().parents[3]
    for candidate in (base / "ffmpeg" / f"{name}.exe", base / f"{name}.exe"):
        if candidate.is_file():
            return str(candidate)
    return None


def make_private(path: Path) -> None:
    """Only you can read it: folders 700, files 600 (as far as the disk allows)."""
    try:
        path.chmod(0o700 if path.is_dir() else 0o600)
    except OSError:
        pass                    # e.g. a FAT drive, which has no permissions


def trim_log(path: Path, most: int = 1024 * 1024, keep: int = 256 * 1024) -> None:
    """A log over `most` bytes is cut back to its newest `keep` bytes."""
    try:
        if path.stat().st_size <= most:
            return
        with open(path, "rb") as handle:
            handle.seek(-keep, os.SEEK_END)
            tail = handle.read()
    except OSError:
        return
    tail = tail[tail.find(b"\n") + 1:]          # start at a whole line
    try:
        path.write_bytes(b"(older entries removed)\n" + tail)
    except OSError:
        pass


def resolve_case_insensitive(path: Path) -> Path:
    """Find `path` on disk even if folder/file capitalization differs.

    Windows ignores case, so a library imported from Windows can contain
    "What Keeps Me Up At Night" in the XML while the folder on disk is
    "What Keeps Me Up at Night". Linux treats those as different names.
    Returns the real on-disk path if a match is found, otherwise `path` unchanged.
    """
    path = Path(path)
    if path.exists():
        return path
    current = Path(path.anchor) if path.is_absolute() else Path(".")
    for part in path.parts[1:] if path.is_absolute() else path.parts:
        candidate = current / part
        if not candidate.exists():
            try:
                match = next(
                    (p for p in current.iterdir() if p.name.lower() == part.lower()), None
                )
            except OSError:
                return path
            if match is None:
                return path
            candidate = match
        current = candidate
    return current


def find_file(location: str | None) -> str | None:
    """The real path of a track's file, or None if it can't be found."""
    if not location:
        return None
    if os.path.exists(location):
        return location
    resolved = resolve_case_insensitive(Path(location))
    return str(resolved) if resolved.exists() else None


def file_uri(path: str) -> str:
    """file:///… with every special character encoded. dbus-send splits its
    array arguments at commas, so a comma left as it is ("The Lion, the
    Witch…") would hand the file manager two broken paths."""
    return Path(os.path.abspath(path)).as_uri()


def nearest_existing_folder(location: str | None) -> str:
    """The closest folder that exists on the way to `location` (for file dialogs)."""
    folder = Path(location).parent if location else Path.home()
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return str(folder if folder.exists() else Path.home())
