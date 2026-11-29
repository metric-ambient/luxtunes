"""The iPod shuffle's own song list (iPod_Control/iTunes/iTunesSD) and the
plays it counts (iTunesStats). Ported from ZenPod (ipod-core/src/ipod/shuffle.rs).

A shuffle plays from iTunesSD, not iTunesDB (iTunesDB is written too, as other
programs read it). Neither is signed. Two layouts:
  - 1st/2nd generation (V1): an 18-byte header, then 558 bytes per song.
    Numbers are 24-bit big-endian; places are UTF-16LE with "/".
  - 3rd/4th generation (V2): bdhs (the whole), hths (the songs' index), rths
    (each song), hphs (the playlists' index), lphs (each playlist).
    Numbers are little-endian; places are UTF-8.

The layout follows libgpod 0.8.3's itdb_itunesdb.c (itdb_shuffle_write_file,
write_bdhs...). One exception, as ZenPod found: V1's "include in shuffle" byte
is 1 for yes; libgpod writes iTunesDB's "skip when shuffling" there as it is,
the wrong way round.

The shuffle writes iTunesStats in iTunesSD's order, which can change at every
sync, so its plays are matched to songs by the place the old iTunesSD gave.

No Qt in here.
"""

from __future__ import annotations

import logging

from luxtunes.core.ipod.itdb.itunesdb import ITunesDB, Track

log = logging.getLogger(__name__)

V1, V2 = "v1", "v2"
V1_HEADER = 0x12
V1_ENTRY = 0x22E
V1_PATH_CHARS = 261
RTHS_LEN = 0x174
BDHS_LEN = 64
V2_PATH_BYTES = 256               # with its closing zero

# Which layout each shuffle reads (models.py's families).
FORMATS = {"shuffle_1": V1, "shuffle_2": V1, "shuffle_3": V2, "shuffle_4": V2}


def sd_path(t: Track) -> str:
    """':iPod_Control:Music:F00:ABCD.mp3' -> '/iPod_Control/Music/F00/ABCD.mp3'."""
    return (t.ipod_path or "").replace(":", "/")


def file_type(t: Track) -> int:
    """1 = MP3, 2 = AAC or Apple Lossless (m4a), 4 = WAV, by the file's extension
    (an Apple Lossless file's kind text would make it an MP3, as in libgpod)."""
    extension = sd_path(t).lower().rsplit(".", 1)[-1]
    if extension in ("m4a", "m4b", "m4p", "mp4", "aac"):
        return 2
    if extension == "wav":
        return 4
    return 1


def _special(t: Track) -> bool:
    return t.kind in ("podcast", "audiobook")


def write_itunes_sd(db: ITunesDB, layout: str) -> bytes:
    """The iTunesSD for this song list. db must have been serialized first (that
    numbers its albums and artists)."""
    return _write_v1(db) if layout == V1 else _write_v2(db)


def _be24(value: int) -> bytes:
    return max(0, min(int(value), 0xFFFFFF)).to_bytes(3, "big")


def _le32(value: int) -> bytes:
    return (int(value) & 0xFFFFFFFF).to_bytes(4, "little")


def _le16(value: int) -> bytes:
    return max(0, min(int(value), 0xFFFF)).to_bytes(2, "little")


def _write_v1(db: ITunesDB) -> bytes:
    out = bytearray()
    out += _be24(len(db.tracks)) + _be24(0x010600) + _be24(V1_HEADER)
    out += bytes(V1_HEADER - len(out))
    for t in db.tracks:
        start = len(out)
        out += _be24(V1_ENTRY) + _be24(0x5AA501)
        out += _be24(t.starttime // 256) + _be24(0) + _be24(0)     # in 256 ms steps
        out += _be24(t.stoptime // 256) + _be24(0) + _be24(0)
        volume = max(-255, min(255, t.volume))
        out += _be24((volume + 255) * 201 // 511)                    # 0-200, 100 = as it is
        out += _be24(file_type(t)) + _be24(0x200)
        out += sd_path(t).encode("utf-16-le")[:V1_PATH_CHARS * 2]
        out += bytes(start + 0x21 + V1_PATH_CHARS * 2 - len(out))
        out.append(0 if t.skip_when_shuffling else 1)                # 1 = include in shuffle
        out.append(1 if t.remember_playback_position else 0)
        out.append(0)
        assert len(out) - start == V1_ENTRY
    return bytes(out)


def _v2_path(t: Track) -> bytes:
    data = sd_path(t).encode("utf-8")[:V2_PATH_BYTES - 1]
    return data.decode("utf-8", "ignore").encode("utf-8")           # never half a letter


def _rths(t: Track) -> bytes:
    out = bytearray(b"rths")
    out += _le32(RTHS_LEN) + _le32(t.starttime) + _le32(t.stoptime)
    out += _le32(max(-255, min(255, t.volume))) + _le32(file_type(t))
    out += _v2_path(t)
    out += bytes(24 + V2_PATH_BYTES - len(out))
    out += _le32(t.bookmark_time)
    out.append(0 if t.skip_when_shuffling else 1)                    # 1 = include in shuffle
    out.append(1 if t.remember_playback_position else 0)
    out += bytes(2)                                                  # gapless album, unknown
    out += _le32(t.pregap) + _le32(t.postgap) + _le32(t.samplecount & 0xFFFFFFFF)
    out += _le32(0) + _le32(t.gapless_data) + _le32(0) + _le32(t.album_id)
    out += _le16(t.track_nr) + _le16(t.cd_nr) + bytes(8)
    out += (t.dbid & 0xFFFFFFFFFFFFFFFF).to_bytes(8, "little")      # (VoiceOver's file name too)
    out += _le32(t.artist_id)
    out += bytes(RTHS_LEN - len(out))
    return bytes(out)


def _write_v2(db: ITunesDB) -> bytes:
    index = {id(t): i for i, t in enumerate(db.tracks)}
    # Empty playlists aren't written; the main list comes first.
    lists = []
    for playlist in db.playlists:
        items = [(index[id(t)], _special(t)) for t in playlist.items if id(t) in index]
        if items:
            lists.append((playlist, items))
    n = len(db.tracks)
    out = bytearray(b"bdhs")
    out += _le32(0x02000003) + _le32(BDHS_LEN) + _le32(n) + _le32(len(lists)) + bytes(8)
    out += bytes([0, 1]) + _le16(0)           # no volume limit, VoiceOver on (as libgpod)
    out += _le32(sum(1 for t in db.tracks if not _special(t)))
    out += _le32(0) + _le32(0)                # where hths and hphs start (filled in below)
    out += bytes(BDHS_LEN - len(out))

    hths = len(out)
    out[36:40] = _le32(hths)
    out += b"hths" + _le32(20 + 4 * n) + _le32(n) + bytes(8)
    table = len(out)
    out += bytes(4 * n)
    for i, t in enumerate(db.tracks):
        out[table + 4 * i:table + 4 * i + 4] = _le32(len(out))
        out += _rths(t)

    hphs = len(out)
    out[40:44] = _le32(hphs)
    podcasts = sum(1 for p, _ in lists if not p.is_master and p.is_podcasts)
    masters = sum(1 for p, _ in lists if p.is_master)
    out += b"hphs" + _le32(20 + 4 * len(lists)) + _le16(len(lists)) + _le16(0)
    out += _le16(len(lists) - podcasts) + _le16(masters) + _le16(len(lists)) + _le16(0)
    table = len(out)
    out += bytes(4 * len(lists))
    for k, (playlist, items) in enumerate(lists):
        out[table + 4 * k:table + 4 * k + 4] = _le32(len(out))
        kind = 1 if playlist.is_master else 3 if playlist.is_podcasts else 2
        out += b"lphs" + _le32(44 + 4 * len(items)) + _le32(len(items))
        out += _le32(sum(1 for _, special in items if not special))
        out += (0 if playlist.is_master else playlist.id).to_bytes(8, "little")
        out += _le32(kind) + bytes(16)
        for i, _ in items:
            out += _le32(i)
    return bytes(out)


# ---- Reading back: the places, and the plays the shuffle counted ----------------------------

def layout_of(data: bytes) -> str | None:
    if data[:4] == b"bdhs":
        return V2
    if len(data) >= V1_HEADER and int.from_bytes(data[6:9], "big") == V1_HEADER:
        return V1
    return None


def _rd_le(data: bytes, at: int, size: int) -> int | None:
    if at < 0 or at + size > len(data):
        return None
    return int.from_bytes(data[at:at + size], "little")


def sd_paths(data: bytes) -> tuple[str, list[str]] | None:
    """The places iTunesSD lists, in its order (None if it can't be read)."""
    layout = layout_of(data)
    if layout is None:
        return None
    paths = []
    if layout == V1:
        for i in range(int.from_bytes(data[0:3], "big")):
            at = V1_HEADER + i * V1_ENTRY + 0x21
            raw = data[at:at + V1_PATH_CHARS * 2]
            if len(raw) < V1_PATH_CHARS * 2:
                return None
            text = raw.decode("utf-16-le", "replace")
            paths.append(text.split("\0", 1)[0])
        return layout, paths
    hths = _rd_le(data, 36, 4)
    if hths is None or data[hths:hths + 4] != b"hths":
        return None
    for i in range(_rd_le(data, hths + 8, 4) or 0):
        at = _rd_le(data, hths + 20 + 4 * i, 4)
        if at is None or data[at:at + 4] != b"rths":
            return None
        raw = data[at + 24:at + 24 + V2_PATH_BYTES]
        paths.append(raw.split(b"\0", 1)[0].decode("utf-8", "replace"))
    return layout, paths


def _stats(layout: str, data: bytes) -> list[dict] | None:
    out = []
    if layout == V1:
        # A count (24 bits), then from byte 6: length (18 or more), bookmark, ?, ?,
        # plays, skips (24 bits each).
        count, at = _rd_le(data, 0, 3) or 0, 6
        for _ in range(count):
            length = _rd_le(data, at, 3)
            if length is None or length < 18 or at + 18 > len(data):
                return None
            out.append({"bookmark": _rd_le(data, at + 3, 3), "plays": _rd_le(data, at + 12, 3),
                        "skips": _rd_le(data, at + 15, 3), "played": 0, "skipped": 0})
            at += length
        return out
    # A count (32 bits), then from byte 8: length (32 or more), bookmark, plays,
    # last played, skips, last skipped (Mac time).
    count, at = _rd_le(data, 0, 4), 8
    if count is None:
        return None
    for _ in range(count):
        length = _rd_le(data, at, 4)
        if length is None or length < 32 or at + 24 > len(data):
            return None
        out.append({"bookmark": _rd_le(data, at + 4, 4), "plays": _rd_le(data, at + 8, 4),
                    "played": _rd_le(data, at + 12, 4), "skips": _rd_le(data, at + 16, 4),
                    "skipped": _rd_le(data, at + 20, 4)})
        at += length
    return out


def merge_stats(db: ITunesDB, itunes_sd: bytes, stats: bytes) -> int:
    """Add the plays, skips, and bookmarks the shuffle counted (iTunesStats) to
    the song list's songs, matched by the old iTunesSD's places. Nothing is
    added if they don't agree. Returns how many songs changed."""
    found = sd_paths(itunes_sd)
    if found is None:
        return 0
    layout, paths = found
    entries = _stats(layout, stats)
    if entries is None:
        return 0
    if len(entries) != len(paths):
        log.warning("iTunesStats has %d songs but iTunesSD %d: not added", len(entries), len(paths))
        return 0
    by_path = {sd_path(t).lower(): t for t in db.tracks}
    merged = 0
    for path, entry in zip(paths, entries):
        t = by_path.get(path.lower())
        if t is None:
            continue
        changed = False
        if entry["plays"]:
            t.playcount = t.playcount + entry["plays"]
            t.recent_playcount = entry["plays"]
            t.mark_unplayed = 1
            if entry["played"]:
                t.hdr[0x58:0x5C] = entry["played"].to_bytes(4, "little")
            changed = True
        if entry["skips"]:
            t.skipcount = t.skipcount + entry["skips"]
            t.recent_skipcount = entry["skips"]
            if entry["skipped"]:
                t.hdr[0xA0:0xA4] = entry["skipped"].to_bytes(4, "little")
            changed = True
        if entry["bookmark"] and t.remember_playback_position:
            t.bookmark_time = entry["bookmark"]
            changed = True
        merged += changed
    return merged
