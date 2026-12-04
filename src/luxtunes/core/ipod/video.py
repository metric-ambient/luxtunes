"""Whether an iPod can play a video file (.m4v, .mp4, or .mov).

Every iPod that plays video (the 5th generation, the classics, and the nanos
from the 3rd generation on) plays H.264 Baseline or MPEG-4 video of at most
640×480. A file the iPod cannot play is still copied by a sync, so the device
page warns when one is ticked, and points to Create iPod Version.

The size and format are read from the file's own boxes (no FFmpeg needed):
moov → trak → mdia → hdlr says which track is video, and its
minf → stbl → stsd sample entry has the coded width, height, and format.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from luxtunes.core.convert import IPOD_VIDEO

MAX_WIDTH, MAX_HEIGHT = IPOD_VIDEO["width"], IPOD_VIDEO["height"]
BASELINE = 66                      # the H.264 profile number for Baseline
PLAYABLE_FORMATS = ("avc1", "mp4v")
CONTAINERS = (b"moov", b"trak", b"mdia", b"minf", b"stbl")


@dataclass
class VideoInfo:
    width: int
    height: int
    format: str                    # "avc1" (H.264), "mp4v", "hvc1" (HEVC)...
    profile: int | None = None     # the H.264 profile, when it is H.264


def _boxes(data: bytes, start: int = 0, end: int | None = None):
    """(type, body start, body end) for each box from start to end."""
    end = len(data) if end is None else end
    at = start
    while at + 8 <= end:
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        header = 8
        if size == 1:                                  # a 64-bit size follows
            if at + 16 > end:
                return
            size = struct.unpack(">Q", data[at + 8:at + 16])[0]
            header = 16
        elif size == 0:                                # runs to the end
            size = end - at
        if size < header or at + size > end:
            return
        yield kind, at + header, at + size
        at += size


def _read_moov(path: str) -> bytes | None:
    """The moov box (wherever it is in the file), without reading the video."""
    with open(path, "rb") as f:
        f.seek(0, 2)
        length = f.tell()
        at = 0
        while at + 8 <= length:
            f.seek(at)
            head = f.read(16)
            if len(head) < 8:
                return None
            size, kind = struct.unpack(">I4s", head[:8])
            if size == 1 and len(head) == 16:
                size = struct.unpack(">Q", head[8:16])[0]
            elif size == 0:
                size = length - at
            if size < 8:
                return None
            if kind == b"moov":
                f.seek(at)
                return f.read(min(size, 64 * 1024 * 1024))
            at += size
    return None


def _find(data: bytes, start: int, end: int, kind: bytes):
    for box, body, stop in _boxes(data, start, end):
        if box == kind:
            return body, stop
    return None


def video_info(path: str) -> VideoInfo | None:
    """The first video track's size and format, or None when it cannot be read."""
    try:
        data = _read_moov(path)
    except OSError:
        return None
    if not data:
        return None
    moov = _find(data, 0, len(data), b"moov")
    if moov is None:
        return None
    for kind, body, stop in _boxes(data, *moov):
        if kind != b"trak":
            continue
        mdia = _find(data, body, stop, b"mdia")
        if mdia is None:
            continue
        hdlr = _find(data, *mdia, b"hdlr")
        # hdlr: version/flags (4), pre-defined (4), then the handler type.
        if hdlr is None or data[hdlr[0] + 8:hdlr[0] + 12] != b"vide":
            continue
        place = mdia
        for step in (b"minf", b"stbl", b"stsd"):
            place = _find(data, *place, step) if place else None
        if place is None:
            return None
        # stsd: version/flags (4), entry count (4), then the first sample entry.
        entries = place[0] + 8
        first = next(_boxes(data, entries, place[1]), None)
        if first is None:
            return None
        entry_kind, entry, entry_end = first
        # A visual sample entry: 6 reserved, data reference (2), 16 more, then
        # the width and height (2 each); its child boxes start 78 bytes in.
        if entry + 28 > entry_end:
            return None
        width, height = struct.unpack(">HH", data[entry + 24:entry + 28])
        name = entry_kind.decode("latin-1")
        profile = None
        if name == "avc1":
            avcc = _find(data, entry + 78, entry_end, b"avcC")
            if avcc is not None and avcc[0] + 2 <= avcc[1]:
                profile = data[avcc[0] + 1]
        return VideoInfo(width, height, name, profile)
    return None


def ipod_problem(info: VideoInfo | None) -> str | None:
    """Why an iPod cannot play this video: "size" (larger than 640×480),
    "format" (not H.264 Baseline or MPEG-4, at a size it could play), or None
    when it can, or when the file could not be read (info None: no warning is
    better than a wrong one)."""
    if info is None:
        return None
    # Either way round: a video shot upright is taller than it is wide.
    if max(info.width, info.height) > MAX_WIDTH or min(info.width, info.height) > MAX_HEIGHT:
        return "size"
    if info.format not in PLAYABLE_FORMATS or (
            info.format == "avc1" and info.profile is not None and info.profile != BASELINE):
        return "format"
    return None
