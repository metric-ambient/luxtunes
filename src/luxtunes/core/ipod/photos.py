"""Photos on the iPod: copied one way, from a folder on this computer.

The Photos tab picks a folder (e.g. ~/Pictures) and either all of it or some
of its folders. Each folder becomes a photo album on the iPod (photos right
in the chosen folder only go into the Photo Library). LuxTunes makes the
small versions the iPod shows and writes its Photo Database itself
(itdb/photodb.py).

Nothing ever comes back from the iPod: it can't take photos, so the folder
on this computer is the only source. The iPod's photos are rebuilt from it
whenever the chosen photos change. "Include full-resolution photos" also
copies the originals into the iPod's Photos/Full Resolution folder (see them
with disk use on).

Turning photo syncing off removes the photos LuxTunes put there.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from luxtunes.core.ipod.errors import IPodDatabaseError
from luxtunes.core.ipod.itdb import photodb

PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".jfif", ".png", ".bmp", ".gif", ".tif", ".tiff",
                    ".heic", ".heif", ".webp", ".tga"}
# Read directly; the others (phone HEIC photos, WebP) are first turned into a
# temporary JPEG with heif-convert or FFmpeg.
DIRECT = {".jpg", ".jpeg", ".jfif", ".png", ".bmp", ".gif", ".tif", ".tiff"}
FULL_RESOLUTION = Path("Photos") / "Full Resolution"
MARKER_NAME = ".luxtunes-photos"        # next to the Photo Database: what LuxTunes put there


def _images_in(folder: str, recursive: bool) -> list[str]:
    found = []
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name.casefold())
    except OSError:
        return found
    for entry in entries:
        if entry.name.startswith("."):
            continue
        if entry.is_file() and Path(entry.name).suffix.lower() in PHOTO_EXTENSIONS:
            found.append(entry.path)
        elif recursive and entry.is_dir(follow_symlinks=False):
            found.extend(_images_in(entry.path, True))
    return found


def chosen_albums(folder: str, mode: str, selected: list[str]) -> list[tuple[str | None, list[str]]]:
    """[(album name or None for "Photo Library only", [photo paths])].
    "all": photos in the folder itself, then one album per folder inside it.
    "selected": only the ticked folders."""
    albums = []
    if mode != "selected":
        loose = _images_in(folder, recursive=False)
        if loose:
            albums.append((None, loose))
    try:
        subfolders = sorted((e.name for e in os.scandir(folder)
                             if e.is_dir() and not e.name.startswith(".")), key=str.casefold)
    except OSError:
        subfolders = []
    wanted = set(selected)
    for name in subfolders:
        if mode == "selected" and name not in wanted:
            continue
        photos = _images_in(os.path.join(folder, name), recursive=True)
        if photos:
            albums.append((name, photos))
    return albums


def thumbnail_bytes(family_key: str) -> int:
    """About how much one photo takes on this kind of iPod (0: unknown): every
    size it shows, added up."""
    return sum(f.frame_size for f in photodb.formats_for(family_key))


def files_size(albums) -> int:
    total = 0
    for _, paths in albums:
        for path in paths:
            try:
                total += os.path.getsize(path)
            except OSError:
                pass
    return total


def ours_on(mountpoint: str) -> bool:
    """The iPod has photos LuxTunes put there."""
    return _read_marker(mountpoint) is not None


def as_jpeg(path: str, folder: str) -> str | None:
    """A temporary JPEG copy of a photo that can't be read directly (HEIC,
    WebP...), or None if no installed tool could make one (heif-convert,
    a Mac's sips, or FFmpeg)."""
    from luxtunes.core.paths import find_program
    target = os.path.join(folder, f"{len(os.listdir(folder))}.jpg")
    commands = []
    if Path(path).suffix.lower() in (".heic", ".heif") and shutil.which("heif-convert"):
        commands.append(["heif-convert", "-q", "92", path, target])
    if os.path.exists("/usr/bin/sips"):                  # (a Mac's own picture converter)
        commands.append(["/usr/bin/sips", "-s", "format", "jpeg", "-s", "formatOptions", "92",
                         path, "--out", target])
    ffmpeg = find_program("ffmpeg")
    if ffmpeg:
        commands.append([ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-i", path,
                         "-frames:v", "1", "-q:v", "2", target])
    for command in commands:
        try:
            result = subprocess.run(command, capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0 and os.path.exists(target) and os.path.getsize(target):
            return target
    return None


def count(albums) -> int:
    return sum(len(paths) for _, paths in albums)


def signature(albums, full_resolution: bool) -> str:
    """Changes whenever the chosen photos (or the full-resolution choice) do."""
    digest = hashlib.sha1(b"full" if full_resolution else b"small")
    for name, paths in albums:
        digest.update(f"\0{name}\0".encode("utf-8", "surrogateescape"))
        for path in paths:
            try:
                st = os.stat(path)
                digest.update(f"{path}\0{st.st_size}\0{st.st_mtime_ns}\0"
                              .encode("utf-8", "surrogateescape"))
            except OSError:
                pass
    return digest.hexdigest()


# ---- Photo orientation (phones and cameras store "turn me" in EXIF) --------------------------

def rotation_of(path: str) -> int:
    """Degrees counterclockwise to turn a JPEG so it shows upright (0, 90, 180, 270)."""
    try:
        with open(path, "rb") as f:
            data = f.read(128 * 1024)
    except OSError:
        return 0
    if data[:2] != b"\xff\xd8":
        return 0
    offset = 2
    while offset + 4 <= len(data) and data[offset] == 0xFF:
        marker = data[offset + 1]
        length = struct.unpack(">H", data[offset + 2:offset + 4])[0]
        if marker == 0xE1 and data[offset + 4:offset + 10] == b"Exif\0\0":
            orientation = _exif_orientation(data[offset + 10:offset + 2 + length])
            return {3: 180, 6: 270, 8: 90}.get(orientation, 0)
        if marker == 0xDA:          # the picture itself starts: no EXIF before it
            break
        offset += 2 + length
    return 0


def _exif_orientation(tiff: bytes) -> int:
    try:
        endian = {b"II": "<", b"MM": ">"}[tiff[:2]]
        first = struct.unpack(endian + "I", tiff[4:8])[0]
        entries = struct.unpack(endian + "H", tiff[first:first + 2])[0]
        for i in range(entries):
            at = first + 2 + i * 12
            tag, _, _ = struct.unpack(endian + "HHI", tiff[at:at + 8])
            if tag == 0x0112:
                return struct.unpack(endian + "H", tiff[at + 8:at + 10])[0]
    except (KeyError, struct.error):
        pass
    return 0


# ---- On the iPod -----------------------------------------------------------------------------

def database_path(mountpoint: str) -> Path | None:
    """Where this iPod keeps its Photo Database (None if it has none yet)."""
    return photodb.database_path(mountpoint)


def _marker(mountpoint: str) -> Path:
    return photodb.photos_folder(mountpoint) / MARKER_NAME


def _read_marker(mountpoint: str) -> dict | None:
    try:
        return json.loads(_marker(mountpoint).read_text())
    except (OSError, ValueError):
        return None


def _write_marker(mountpoint: str, data: dict | None) -> None:
    path = _marker(mountpoint)
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def remove_all(mountpoint: str) -> bool:
    """Take off the photos LuxTunes put on the iPod. False if there were none."""
    marker = _read_marker(mountpoint)
    if marker is None:
        return False
    photodb.remove_all(mountpoint)
    if marker.get("full_resolution"):
        shutil.rmtree(Path(mountpoint) / FULL_RESOLUTION, ignore_errors=True)
    _write_marker(mountpoint, None)
    return True


def _read_photo(path: str, scratch: str):
    """The photo as an RGB array, turned upright; or (None, why not)."""
    from luxtunes.core.ipod.itdb import artwork
    import numpy as np
    source = path
    if Path(path).suffix.lower() not in DIRECT:
        source = as_jpeg(path, scratch)
        if source is None:
            return None, ("LuxTunes cannot read this kind of photo here (for HEIC photos on "
                          "Linux: sudo apt install libheif-examples)")
    try:
        with open(source, "rb") as f:
            rgb = artwork.decode(f.read())
    except OSError as error:
        return None, error.strerror or str(error)
    if rgb is None or rgb.size == 0:
        return None, "cannot be read"
    turn = rotation_of(source) // 90
    return (np.ascontiguousarray(np.rot90(rgb, turn)) if turn else rgb), ""


def sync(mountpoint: str, albums, full_resolution: bool, progress=None,
         family_key: str = "unknown") -> tuple[int, list[str]]:
    """Put these photos on the iPod (replacing what LuxTunes put there before).
    progress(done, total) may return False to stop (nothing is changed then).
    Returns (photos added, problems). Unchanged photos are left as they are."""
    formats = photodb.formats_for(family_key)
    if not formats:
        raise IPodDatabaseError("this iPod cannot show photos")
    wanted = signature(albums, full_resolution) + "-" + hashlib.sha1(
        repr(formats).encode()).hexdigest()[:12]
    marker = _read_marker(mountpoint) or {}
    if marker.get("signature") == wanted and database_path(mountpoint) is not None:
        return count(albums), []
    problems: list[str] = []
    added, done, total = 0, 0, count(albums)
    database = photodb.PhotoDatabase(mountpoint, formats)
    with tempfile.TemporaryDirectory(prefix="luxtunes-photos-") as scratch:
        try:
            for name, paths in albums:
                for path in paths:
                    if progress is not None and progress(done, total) is False:
                        database.discard()
                        return added, problems      # stopped: the iPod keeps its old photos
                    done += 1
                    rgb, why = _read_photo(path, scratch)
                    if rgb is None:
                        problems.append(f"{os.path.basename(path)}: {why}")
                        continue
                    try:
                        st = os.stat(path)
                        size, taken = st.st_size, int(st.st_mtime)
                    except OSError:
                        size, taken = 0, 0
                    database.add(rgb, size, taken, name)
                    added += 1
            database.save()
        except BaseException:
            database.discard()
            raise

    full = Path(mountpoint) / FULL_RESOLUTION
    if marker.get("full_resolution"):
        shutil.rmtree(full, ignore_errors=True)        # LuxTunes' own earlier copies only
    if full_resolution:
        for name, paths in albums:
            target = full / (name or "")
            target.mkdir(parents=True, exist_ok=True)
            for path in paths:
                destination = target / os.path.basename(path)
                n = 2
                while destination.exists():           # same name in two folders
                    destination = target / f"{Path(path).stem} {n}{Path(path).suffix}"
                    n += 1
                try:
                    shutil.copyfile(path, destination)
                except OSError as error:
                    problems.append(f"{os.path.basename(path)}: {error.strerror or error}")
    _write_marker(mountpoint, {"signature": wanted, "full_resolution": full_resolution})
    return added, problems
