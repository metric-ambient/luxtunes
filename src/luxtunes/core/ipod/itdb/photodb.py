"""The iPod's photos (Photos/Photo Database and Photos/Thumbs/F<size>_<n>.ithmb),
written by LuxTunes itself. Ported from ZenPod (ipod-core/src/ipod/photos.rs
and artwork.rs), which follows libgpod 0.8.3's photo database.

The Photo Database has ArtworkDB's layout (artwork.py), plus photo albums
(mhla / mhba / mhia). The first album ("Photo Library", type 1) holds every
photo. Each photo is shrunk to every size this iPod shows, its shape kept and
the rest filled with black (the small square ones the iPod lists them by are
cut from the middle instead).

LuxTunes rebuilds the photos whenever the chosen ones change (photos.py), so
this writes a whole new database: new .ithmb files beside the old ones, then
the database, and only then are the old .ithmb files removed, so the iPod
never points at pictures that aren't there.

No Qt in here (pictures are decoded and scaled by artwork.py).
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from luxtunes.core.ipod.itdb import artwork
from luxtunes.core.ipod.itdb.binary import wr32

PHOTO_DB = "Photo Database"
FIRST_PHOTO_ID = 0x40
FIRST_ALBUM_ID = 0x64
MASTER_NAME = "Photo Library"            # (as libgpod names it; the iPod doesn't show it)
RGB565, RGB565_BE, UYVY, I420 = "rgb565", "rgb565be", "uyvy", "i420"


@dataclass(frozen=True)
class PhotoFormat:
    id: int
    width: int
    height: int
    pixels: str = RGB565
    row_align: int = 0
    crop: bool = False                    # cut from the middle to fill (small thumbnails)

    @property
    def row_bytes(self) -> int:
        b = self.width * 2
        return -(-b // self.row_align) * self.row_align if self.row_align > 1 else b

    @property
    def frame_size(self) -> int:          # (I420 too is written as 2 bytes a pixel, as libgpod)
        return self.row_bytes * self.height


P = PhotoFormat
# The photo sizes of each family, from libgpod 0.8.3's itdb_device.c (*_photo_info).
FAMILY_PHOTOS = {
    "photo": (P(1009, 42, 30), P(1015, 130, 88), P(1013, 220, 176, RGB565_BE),
              P(1019, 720, 480, UYVY)),
    "nano": (P(1032, 42, 37), P(1023, 176, 132, RGB565_BE)),
    "video": (P(1036, 50, 41), P(1015, 130, 88), P(1024, 320, 240), P(1019, 720, 480, UYVY)),
    "classic": (P(1067, 720, 480, I420), P(1024, 320, 240), P(1066, 64, 64)),
    "nano_4": (P(1024, 320, 240), P(1066, 64, 64), P(1079, 80, 80), P(1083, 240, 320)),
    "nano_5": (P(1087, 384, 384), P(1079, 80, 80), P(1066, 64, 64)),
}
_FAMILY_KEYS = {
    "photo": "photo", "nano_1": "nano", "nano_2": "nano",
    "video": "video", "video_1": "video", "video_2": "video",
    "classic": "classic", "classic_1": "classic", "classic_2": "classic",
    "classic_3": "classic", "nano_3": "classic", "nano_4": "nano_4", "nano_5": "nano_5",
}


def formats_for(family_key: str) -> tuple[PhotoFormat, ...]:
    """The photo sizes this iPod shows (empty: it doesn't show photos). The nano
    6th/7th generation's come from what those nanos say about themselves
    (hash_ab_nanos.py: their SysInfoExtended)."""
    if family_key in ("nano_6", "nano_7"):
        from luxtunes.core.ipod import hash_ab_nanos
        return tuple(P(spec["FormatId"], spec["RenderWidth"], spec["RenderHeight"],
                       row_align=4 if spec.get("AlignRowBytes") else 0,
                       crop=bool(spec.get("Crop")))
                     for spec in hash_ab_nanos.NANOS[family_key].photos)
    return FAMILY_PHOTOS.get(_FAMILY_KEYS.get(family_key, ""), ())


def photos_folder(mountpoint: str) -> Path:
    """Photos at the top of the iPod, or in iPod_Control where an iPod keeps them there."""
    root = Path(mountpoint)
    inside = root / "iPod_Control" / "Photos"
    if inside.is_dir() and not (root / "Photos").is_dir():
        return inside
    return root / "Photos"


def database_path(mountpoint: str) -> Path | None:
    path = photos_folder(mountpoint) / PHOTO_DB
    return path if path.exists() else None


# ---- Pixels ---------------------------------------------------------------------------------

def _yuv(rgb):
    r, g, b = (rgb[..., i].astype(np.int32) for i in range(3))
    y = ((66 * r + 129 * g + 25 * b + 128) >> 8) + 16
    u = ((-38 * r - 74 * g + 112 * b + 128) >> 8) + 128
    v = ((112 * r - 94 * g - 18 * b + 128) >> 8) + 128
    return (np.clip(y, 0, 255).astype(np.uint8), np.clip(u, 0, 255).astype(np.uint8),
            np.clip(v, 0, 255).astype(np.uint8))


def _pack_rgb565(canvas, fmt: PhotoFormat, big_endian: bool) -> bytes:
    c = canvas.astype(np.uint16)
    value = ((c[..., 0] >> 3) << 11) | ((c[..., 1] >> 2) << 5) | (c[..., 2] >> 3)
    rows = value.astype(">u2" if big_endian else "<u2").tobytes()
    line = fmt.width * 2
    if fmt.row_bytes == line:
        return rows
    pad = bytes(fmt.row_bytes - line)
    return b"".join(rows[i * line:(i + 1) * line] + pad for i in range(fmt.height))


def _pack_uyvy(canvas) -> bytes:
    """As libgpod's pack_UYVY: even rows in the first half, odd rows in the second;
    each pair of pixels shares the left one's color."""
    y, u, v = _yuv(canvas)
    h, w = y.shape
    right = np.minimum(np.arange(0, w, 2) + 1, w - 1)
    rows = np.stack([u[:, 0::2], y[:, 0::2], v[:, 0::2], y[:, right]], axis=-1).reshape(h, -1)
    return rows[0::2].tobytes() + rows[1::2].tobytes()


def _pack_i420(canvas) -> bytes:
    """Planes of Y, then U and V at half size; 2 bytes a pixel in all (the rest zeros)."""
    y, u, v = _yuv(canvas)
    h, w = y.shape
    out = bytearray(w * h * 2)
    out[:w * h] = y.tobytes()
    out[w * h:w * h + (w // 2) * (h // 2)] = u[0::2, 0::2][:h // 2, :w // 2].tobytes()
    start = w * h + w * h // 4
    out[start:start + (w // 2) * (h // 2)] = v[0::2, 0::2][:h // 2, :w // 2].tobytes()
    return bytes(out)


def pack_photo(rgb, fmt: PhotoFormat) -> tuple[bytes, int, int, int, int]:
    """(pixels, width, height, hpad, vpad) for one size: the photo shrunk to fit,
    centered on black (width and height include the padding, as libgpod writes)."""
    h, w = rgb.shape[:2]
    if fmt.crop:
        ratio = fmt.width / fmt.height
        if w / h > ratio:
            cw, ch = max(1, round(h * ratio)), h
        else:
            cw, ch = w, max(1, round(w / ratio))
        x, y = (w - cw) // 2, (h - ch) // 2
        sw, sh = fmt.width, fmt.height
        scaled = artwork._scale(rgb[y:y + ch, x:x + cw], sw, sh)
    else:
        scale = min(fmt.width / w, fmt.height / h)
        sw = max(1, min(fmt.width, math.ceil(w * scale - 1e-9)))
        sh = max(1, min(fmt.height, math.ceil(h * scale - 1e-9)))
        scaled = artwork._scale(rgb, sw, sh)
    hpad, vpad = (fmt.width - sw) // 2, (fmt.height - sh) // 2
    canvas = np.zeros((fmt.height, fmt.width, 3), dtype=np.uint8)
    canvas[vpad:vpad + sh, hpad:hpad + sw] = scaled[:sh, :sw]
    if fmt.pixels == UYVY:
        data = _pack_uyvy(canvas)
    elif fmt.pixels == I420:
        data = _pack_i420(canvas)
    else:
        data = _pack_rgb565(canvas, fmt, fmt.pixels == RGB565_BE)
    return data, hpad + sw, vpad + sh, hpad, vpad


# ---- The database -----------------------------------------------------------------------------

def _mhba(album_id: int, name: str, items: list[int], master: bool, previous: int) -> bytes:
    hdr = bytearray(0x94)
    hdr[0:4] = b"mhba"
    wr32(hdr, 4, 0x94)
    wr32(hdr, 0x0C, 1)                              # one mhod: the name
    wr32(hdr, 0x10, len(items))
    wr32(hdr, 0x14, album_id)
    hdr[0x1E] = 1 if master else 2
    wr32(hdr, 0x3C, previous)
    out = hdr + artwork._string_mhod(1, name, 1)
    for item in items:
        ia = bytearray(0x28)
        ia[0:4] = b"mhia"
        wr32(ia, 4, 0x28)
        wr32(ia, 8, 0x28)
        wr32(ia, 0x10, item)
        out += ia
    wr32(out, 8, len(out))
    return bytes(out)


_ITHMB = re.compile(r"^F(\d+)_(\d+)\.ithmb$", re.IGNORECASE)


class PhotoDatabase:
    """A new Photo Database for this iPod: add() each photo, then save()."""

    def __init__(self, mountpoint: str, formats: tuple[PhotoFormat, ...]):
        self.folder = photos_folder(mountpoint)
        self.thumbs = self.folder / "Thumbs"
        self.formats = formats
        self.images: list[artwork.Image] = []
        self.albums: dict[str, list[int]] = {}          # name -> photo ids, in order
        self._old = [p for p in self.thumbs.glob("*") if _ITHMB.match(p.name)] \
            if self.thumbs.is_dir() else []
        start = max([int(_ITHMB.match(p.name).group(2)) for p in self._old] + [0]) + 1
        self._files: dict[int, tuple[int, int]] = {f.id: (start, 0) for f in formats}
        self._written: list[Path] = []
        self._saved = False

    def _append(self, format_id: int, pixels: bytes) -> tuple[str, int]:
        index, size = self._files[format_id]
        if size and size + len(pixels) > artwork.ITHMB_MAX:
            index, size = index + 1, 0
        name = f"F{format_id}_{index}.ithmb"
        path = self.thumbs / name
        self.thumbs.mkdir(parents=True, exist_ok=True)
        with open(path, "ab") as f:
            f.write(pixels)
        if path not in self._written:
            self._written.append(path)
        self._files[format_id] = (index, size + len(pixels))
        return f":Thumbs:{name}", size

    def add(self, rgb, original_size: int, taken: int, album: str | None) -> int:
        """Add a photo (an RGB array), in album too if one is named. Returns its id.
        taken: when it was taken or last changed (Unix time)."""
        from luxtunes.core.ipod.itdb.itunesdb import unix_to_mac
        if max(rgb.shape[:2]) > 1440:                   # big photos: shrink once first
            h, w = rgb.shape[:2]
            scale = 1440 / max(h, w)
            rgb = artwork._scale(rgb, max(1, round(w * scale)), max(1, round(h * scale)))
        image_id = FIRST_PHOTO_ID + len(self.images)
        thumbs = []
        for fmt in self.formats:
            pixels, width, height, hpad, vpad = pack_photo(rgb, fmt)
            name, offset = self._append(fmt.id, pixels)
            thumbs.append(artwork.Thumb(fmt.id, name, offset, len(pixels), vpad, hpad,
                                        height, width))
        hdr = artwork._new_mhii_header()
        when = unix_to_mac(int(taken)) if taken else 0
        wr32(hdr, 0x28, when)
        wr32(hdr, 0x2C, when)
        self.images.append(artwork.Image(hdr, image_id, image_id + 2,
                                         min(int(original_size), 0xFFFFFFFF), thumbs))
        if album:
            self.albums.setdefault(album, []).append(image_id)
        return image_id

    def serialize(self) -> bytes:
        db = artwork.ArtworkDB()
        db.images = self.images
        named = list(self.albums.items())
        first_album = FIRST_ALBUM_ID + len(self.images)
        previous = FIRST_ALBUM_ID
        records = []
        for i, (name, items, master) in enumerate(
                [(MASTER_NAME, [image.id for image in self.images], True)]
                + [(n, ids, False) for n, ids in named]):
            records.append(_mhba(first_album + i, name, items, master, previous))
            previous += 1 + (len(items) if i > 0 else 0)
        db.albums = records
        db.files = [(f.id, f.frame_size) for f in self.formats]
        data = bytearray(db.serialize())
        highest = max([image.id for image in self.images] + [first_album + len(records) - 1])
        wr32(data, 0x1C, highest + 1)                   # the Photo Database: the next free id
        return bytes(data)

    def save(self) -> None:
        """Write the database, then remove the .ithmb files it no longer uses."""
        data = self.serialize()
        artwork.ArtworkDB.parse(data)                   # reads back before it's saved
        for path in self._written:
            with open(path, "rb+") as f:
                os.fsync(f.fileno())
        self.folder.mkdir(parents=True, exist_ok=True)
        from luxtunes.core.ipod.itdb.database import write_atomic
        write_atomic(self.folder / PHOTO_DB, data)
        self._saved = True
        for path in self._old:
            path.unlink(missing_ok=True)

    def discard(self) -> None:
        """Stopped before saving: take away the new .ithmb files (the old photos stay)."""
        if self._saved:
            return
        for path in self._written:
            path.unlink(missing_ok=True)


def remove_all(mountpoint: str) -> None:
    """No photos: the database and every .ithmb file go."""
    folder = photos_folder(mountpoint)
    (folder / PHOTO_DB).unlink(missing_ok=True)
    thumbs = folder / "Thumbs"
    if thumbs.is_dir():
        for path in thumbs.iterdir():
            if _ITHMB.match(path.name):
                path.unlink(missing_ok=True)
