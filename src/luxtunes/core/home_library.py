"""Home Library: one computer at home keeps every song (its library is
shared as the Home Library), and other computers keep the songs they want.
What a connected computer adds is sent to the Home Library, the details
edited on any of them go to the Home Library and from there to the others,
and the Home Library's songs can be copied to a connected computer. The
protocol is described in docs/home-library-protocol.md.

Sharing (Preferences → Network → Home Library: Share This Library):
  Computers pair once with a one-time code, the way TVs do
  (tv_streaming.PairingSession, with this protocol's own label). Then
  HomeServer answers those computers alone, over TLS 1.3 with a certificate
  on each side, each side pinning the other's, and only on the network where
  they were paired. Every change to a song's details is noted, in order
  (home_changes), so connected computers can catch up. Timed lyrics are also
  written beside each song as a .lrc file, for other players.

Connected (Preferences → Network → Home Library: Connect to a Home Library):
  Client makes the requests. Linking finds the songs that are on both sides
  (by their sound: audio_key, or by name, artist, album, and length). After
  that, each song here knows its item on the Home Library (home_id); songs
  added here wait to be sent (home_send), and details edited here wait to be
  sent too (home_pending). The window does the sending and the catching up
  on another thread (ui/home_ui.py); the functions here that change the
  library run on the window's thread.

What is kept in step: the details that live in the files' tags, the lyrics,
the timed lyrics, the media kind, and the artwork (SYNC_FIELDS). A connected
computer's playlists, smart playlists (their rules), and saved Radio Mixes
are sent to the Home Library too, and follow that computer there: changed or
deleted when they are changed or deleted on it (lists_payload, apply_lists).
Plays and ratings stay on each computer. Podcasts are left out. No Qt in
here.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import logging
import os
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import struct
import threading
import time
from pathlib import Path

from luxtunes.core import network_prefs, tv_streaming
from luxtunes.core.db import get_setting, set_setting
from luxtunes.core.tags import TAG_FIELDS

log = logging.getLogger(__name__)

PROTOCOL = 1
PORT = 52760                         # the Home Library; pairing is on the port after it
PREFIX = "/home/v1"
LABEL = b"luxtunes-home-pair-1"
PORT_SETTING = "home.port"
COMPUTERS_SETTING = "home.computers"  # sharing: {id: {"name", "fingerprint", "cert", "network", "paired"}}
SERVER_SETTING = "home.server"        # connected: {"name", "address", "port", "cert", "fingerprint", "network", "paired"}
CLIENT_ID_SETTING = "home.client_id"  # connected: this computer's id when pairing
SINCE_SETTING = "home.since"          # connected: the newest change caught up on
LINKED_SETTING = "home.linked"        # connected: when the songs here were linked
SEEN_ID_SETTING = "home.seen_id"      # connected: the newest song id looked at for new songs
FULL_SETTING = "home.full"            # connected: "1" to take every linked song's details once
TRIMMED_SETTING = "home.trimmed"      # sharing: changes up to here are no longer kept
LRC_SETTING = "home.lrc_written"      # sharing: the .lrc files were written once for every song
LISTS_SETTING = "home.lists"          # sharing: {"p:<id>" or "m:<id>": the computer that sent it}
LISTS_SENT_SETTING = "home.lists_sent"  # connected: a hash of the playlists and mixes last sent

SYNC_FIELDS = tuple(TAG_FIELDS) + ("lyrics", "synced_lyrics", "media_kind")
ARTWORK = "artwork"
DELETED = "deleted"
LEFT_OUT = ("podcast",)              # media kinds that are never sent or linked
INCOMING = ".luxtunes-incoming"      # sharing: songs being received, inside the media folder

KEEP_CHANGES = 200_000
MAX_CHANGES = 5_000                  # per answer
MAX_BODY = 64 * 1024 * 1024          # a request with artwork
MAX_MATCH = 1_000                    # songs per match request
MAX_DETAILS = 200                    # songs per details request
MAX_UPLOAD = 64 * 1024 ** 3
SPARE_SPACE = 512 * 1024 * 1024      # kept free on the Home Library's drive
UPLOAD_TIME = 60 * 60                # seconds an offered upload may take to start
SAME_LENGTH_MS = 2000
CHUNK = 256 * 1024
MIN_ROUNDS, MAX_ROUNDS = 100_000, 2_000_000
_ITEM = re.compile(r"^[0-9A-Fa-f]{16}$")
_TOKEN = re.compile(r"^[0-9a-f]{32}$")
_HASH = re.compile(r"^[0-9a-f]{64}$")
_EXTENSION = re.compile(r"^\.[a-z0-9]{1,5}$")


class HomeError(OSError):
    """Why the Home Library cannot be reached or used, in words for the person
    using LuxTunes."""


# ---- Which side this library is on ------------------------------------------------------

def sharing(conn: sqlite3.Connection) -> bool:
    return network_prefs.allowed(conn, "home_share")


def connected(conn: sqlite3.Connection) -> bool:
    return network_prefs.allowed(conn, "home_connect")


def _load(conn: sqlite3.Connection, key: str) -> dict:
    try:
        data = json.loads(get_setting(conn, key) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


# Sharing: the paired computers.
def computers(conn: sqlite3.Connection) -> dict:
    return {k: v for k, v in _load(conn, COMPUTERS_SETTING).items()
            if isinstance(v, dict) and v.get("fingerprint")}


def add_computer(conn: sqlite3.Connection, computer: dict) -> None:
    data = computers(conn)
    data[computer["id"]] = {k: computer[k] for k in ("name", "fingerprint", "cert", "network",
                                                     "paired")}
    set_setting(conn, COMPUTERS_SETTING, json.dumps(data))


def forget_computer(conn: sqlite3.Connection, computer_id: str) -> None:
    data = computers(conn)
    data.pop(computer_id, None)
    set_setting(conn, COMPUTERS_SETTING, json.dumps(data) if data else None)


def networks(conn: sqlite3.Connection) -> set[str]:
    return {c["network"] for c in computers(conn).values() if c.get("network")}


def port(conn: sqlite3.Connection) -> int:
    try:
        value = int(get_setting(conn, PORT_SETTING) or PORT)
    except ValueError:
        value = PORT
    return value if 1024 <= value <= 65534 else PORT


# Connected: the Home Library this library is connected to.
def server(conn: sqlite3.Connection) -> dict | None:
    data = _load(conn, SERVER_SETTING)
    return data if data.get("fingerprint") and data.get("address") else None


def set_server(conn: sqlite3.Connection, found: dict | None) -> None:
    set_setting(conn, SERVER_SETTING, json.dumps(found) if found else None)


def forget_server(conn: sqlite3.Connection) -> None:
    """Forget the Home Library: the pairing, and which songs here are on it."""
    for key in (SERVER_SETTING, SINCE_SETTING, LINKED_SETTING, SEEN_ID_SETTING, FULL_SETTING,
                LISTS_SENT_SETTING):
        set_setting(conn, key, None)
    with conn:
        conn.execute("UPDATE tracks SET home_id = NULL, home_send = 0, home_pending = NULL "
                     "WHERE home_id IS NOT NULL OR home_send != 0 OR home_pending IS NOT NULL")


def client_id(conn: sqlite3.Connection) -> str:
    known = get_setting(conn, CLIENT_ID_SETTING)
    if known and re.fullmatch(r"[0-9a-f]{32}", known):
        return known
    made = secrets.token_hex(16)
    set_setting(conn, CLIENT_ID_SETTING, made)
    return made


def linked(conn: sqlite3.Connection) -> bool:
    return bool(get_setting(conn, LINKED_SETTING))


def since(conn: sqlite3.Connection) -> int:
    try:
        return max(0, int(get_setting(conn, SINCE_SETTING) or 0))
    except ValueError:
        return 0


def status(track: dict) -> str:
    """"home": the song is on the Home Library; "sending": waiting to be sent
    there; "here": only on this computer."""
    if track.get("home_id"):
        return "home"
    return "sending" if track.get("home_send") else "here"


# ---- Noting edits (called by core/library.py) --------------------------------------------

def edited(conn: sqlite3.Connection, track_id: int, keys, from_home: bool = False) -> None:
    """A song's details were saved. Sharing: the change is noted for the
    connected computers (and timed lyrics are written beside the file).
    Connected: the edited details wait to be sent, unless they came from the
    Home Library (from_home)."""
    keys = {k for k in keys if k in SYNC_FIELDS or k == ARTWORK}
    if not keys:
        return
    try:
        if sharing(conn):
            row = conn.execute("SELECT persistent_id, location, synced_lyrics FROM tracks "
                               "WHERE id = ?", (track_id,)).fetchone()
            if row is None:
                return
            record_change(conn, row[0], keys)
            if "synced_lyrics" in keys:
                write_lrc(row[1], row[2])
        elif connected(conn) and not from_home:
            row = conn.execute("SELECT home_id, home_pending, media_kind FROM tracks WHERE id = ?",
                               (track_id,)).fetchone()
            if row is None or not row[0] or row[2] in LEFT_OUT:
                return
            pending = set(_fields(row[1])) | keys
            with conn:
                conn.execute("UPDATE tracks SET home_pending = ? WHERE id = ?",
                             (json.dumps(sorted(pending)), track_id))
    except sqlite3.Error:
        log.exception("Home Library: noting an edit failed")


def deleted(conn: sqlite3.Connection, track_ids) -> None:
    """Songs are about to leave the library. Sharing: noted, so connected
    computers know their songs are no longer on the Home Library."""
    ids = list(track_ids)
    if not ids or not sharing(conn):
        return
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for (pid,) in conn.execute(f"SELECT persistent_id FROM tracks WHERE id IN "
                                   f"({','.join('?' * len(chunk))})", chunk).fetchall():
            record_change(conn, pid, {DELETED})


def _fields(text) -> list[str]:
    try:
        found = json.loads(text) if text else []
    except ValueError:
        return []
    return [f for f in found if isinstance(f, str)] if isinstance(found, list) else []


# ---- The changes, in order (sharing) --------------------------------------------------------

def record_change(conn: sqlite3.Connection, persistent_id: str, keys) -> int:
    from luxtunes.core.library import now_utc
    with conn:
        cursor = conn.execute("INSERT INTO home_changes (persistent_id, fields, at) "
                              "VALUES (?, ?, ?)",
                              (persistent_id, json.dumps(sorted(keys)), now_utc()))
    seq = cursor.lastrowid
    if seq % 1000 == 0 and seq > KEEP_CHANGES:
        with conn:
            conn.execute("DELETE FROM home_changes WHERE seq <= ?", (seq - KEEP_CHANGES,))
        set_setting(conn, TRIMMED_SETTING, str(seq - KEEP_CHANGES))
    return seq


def latest_change(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COALESCE(MAX(seq), 0) FROM home_changes").fetchone()[0]


def changes_since(conn: sqlite3.Connection, after: int, limit: int = MAX_CHANGES) -> dict:
    """{"seq": the newest given, "more": more after it, "full": too old to
    catch up change by change (take every song's details), "changes":
    {item: [fields]}}."""
    try:
        trimmed = int(get_setting(conn, TRIMMED_SETTING) or 0)
    except ValueError:
        trimmed = 0
    newest = latest_change(conn)
    if after > newest:                       # (the Home Library's changes were reset)
        after = 0
    if after < trimmed:
        return {"seq": newest, "more": False, "full": True, "changes": {}}
    rows = conn.execute("SELECT seq, persistent_id, fields FROM home_changes WHERE seq > ? "
                        "ORDER BY seq LIMIT ?", (after, limit)).fetchall()
    merged: dict[str, set] = {}
    for _seq, pid, fields in rows:
        merged.setdefault(pid, set()).update(_fields(fields))
    last = rows[-1][0] if rows else max(after, 0)
    return {"seq": last, "more": len(rows) == limit, "full": False,
            "changes": {pid: sorted(f) for pid, f in merged.items()}}


# ---- Timed lyrics beside the file (sharing) --------------------------------------------------

LRC_MARK = "[re:LuxTunes]"


def lrc_path(location: str | None) -> Path | None:
    return Path(location).with_suffix(".lrc") if location else None


def _ours(path: Path) -> bool:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.readline().strip() == LRC_MARK
    except OSError:
        return False


def write_lrc(location: str | None, timed: str | None) -> bool:
    """Write the timed lyrics beside the song as a .lrc file (or remove the
    one LuxTunes wrote, when there are none). A .lrc file written by someone
    else is left alone. True if the file was written or removed."""
    from luxtunes.core import lrc
    path = lrc_path(location)
    if path is None or not os.path.isfile(location):
        return False
    try:
        if timed and lrc.is_timed(timed):
            if path.exists() and not _ours(path):
                return False
            text = f"{LRC_MARK}\n{timed.strip()}\n"
            if path.exists() and path.read_text(encoding="utf-8", errors="replace") == text:
                return False
            partial = path.with_name(path.name + ".part")
            partial.write_text(text, encoding="utf-8")
            os.replace(partial, path)
            return True
        if path.exists() and _ours(path):
            path.unlink()
            return True
    except OSError as error:
        log.warning("couldn't write the timed lyrics beside %s: %s", location, error)
    return False


def write_all_lrc(db_path: str, stop: threading.Event | None = None) -> int:
    """Write a .lrc file beside every song with timed lyrics (once, when
    sharing starts). Runs on its own thread, reading the library only."""
    conn = tv_streaming._read_only(db_path)
    written = 0
    try:
        rows = conn.execute("SELECT location, synced_lyrics FROM tracks "
                            "WHERE synced_lyrics IS NOT NULL").fetchall()
    finally:
        conn.close()
    for location, timed in rows:
        if stop is not None and stop.is_set():
            break
        written += write_lrc(location, timed)
    return written


# ---- What a song sounds like, to find it on both sides -----------------------------------

def audio_key(path: str) -> str | None:
    """What identifies the sound in a file, whatever its tags say: the length
    of its audio and a hash of the audio's start and end (a FLAC file's own
    MD5 of its audio, when it has one). None for a file it cannot be worked
    out for (Ogg, for one); those are found by their details instead."""
    extension = Path(path).suffix.lower()
    try:
        with open(path, "rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            if extension in (".mp3", ".aac"):
                family, region = "mpeg", _mpeg_region(handle, size)
            elif extension in (".m4a", ".m4b", ".m4p", ".mp4", ".m4v", ".mov"):
                family, region = "mp4", _mp4_region(handle, size)
            elif extension == ".flac":
                family, region = "flac", _flac_region(handle, size)
                if isinstance(region, str):
                    return region
            elif extension == ".wav":
                family, region = "wav", _chunk_region(handle, size, b"RIFF", b"data", "<")
            elif extension in (".aif", ".aiff"):
                family, region = "aiff", _chunk_region(handle, size, b"FORM", b"SSND", ">")
            else:
                return None
            if region is None:
                return None
            start, end = region
            length = end - start
            if length <= 0:
                return None
            handle.seek(start)
            head = handle.read(min(65536, length))
            handle.seek(max(start, end - 65536))
            tail = handle.read(min(65536, length))
    except OSError:
        return None
    return f"{family}:{length}:{hashlib.sha256(head + tail).hexdigest()[:24]}"


def _mpeg_region(handle, size: int) -> tuple[int, int] | None:
    start, end = 0, size
    head = handle.read(10)
    if len(head) == 10 and head[:3] == b"ID3":
        length = (head[6] & 0x7F) << 21 | (head[7] & 0x7F) << 14 | (head[8] & 0x7F) << 7 | \
            (head[9] & 0x7F)
        start = 10 + length + (10 if head[5] & 0x10 else 0)
    if end - 128 > start:
        handle.seek(end - 128)
        if handle.read(3) == b"TAG":
            end -= 128
    if end - 32 > start:
        handle.seek(end - 32)
        footer = handle.read(32)
        if footer[:8] == b"APETAGEX":
            length = struct.unpack("<I", footer[12:16])[0]
            flags = struct.unpack("<I", footer[20:24])[0]
            end -= length + (32 if flags & 0x80000000 else 0)
    return (start, end) if end > start else None


def _mp4_region(handle, size: int) -> tuple[int, int] | None:
    offset = 0
    while offset + 8 <= size:
        handle.seek(offset)
        header = handle.read(8)
        if len(header) < 8:
            return None
        length, kind = struct.unpack(">I4s", header)
        skip = 8
        if length == 1:
            length = struct.unpack(">Q", handle.read(8))[0]
            skip = 16
        elif length == 0:
            length = size - offset
        if length < skip:
            return None
        if kind == b"mdat":
            return offset + skip, min(size, offset + length)
        offset += length
    return None


def _flac_region(handle, size: int):
    if handle.read(4) != b"fLaC":
        return None
    offset = 4
    while offset + 4 <= size:
        handle.seek(offset)
        header = handle.read(4)
        if len(header) < 4:
            return None
        last, kind = header[0] & 0x80, header[0] & 0x7F
        length = int.from_bytes(header[1:4], "big")
        if kind == 0 and length >= 34:
            info = handle.read(34)
            md5 = info[18:34]
            if any(md5):
                return f"flac:{md5.hex()}"
        offset += 4 + length
        if last:
            return offset, size
    return None


def _chunk_region(handle, size: int, form: bytes, wanted: bytes, order: str):
    if handle.read(4) != form:
        return None
    offset = 12
    while offset + 8 <= size:
        handle.seek(offset)
        header = handle.read(8)
        if len(header) < 8:
            return None
        kind, length = header[:4], struct.unpack(order + "I", header[4:])[0]
        if kind == wanted:
            return offset + 8, min(size, offset + 8 + length)
        offset += 8 + length + (length & 1)
    return None


def details_key(details: dict) -> tuple:
    """A song by its details, to find it when its sound cannot be compared
    (another rip, another format): its name, artist, and album."""
    def text(value) -> str:
        return " ".join(str(value or "").split()).casefold()
    return (text(details.get("name")),
            text(details.get("album_artist") or details.get("artist")),
            text(details.get("album")))


DAMAGED = "damaged"                 # audio_key of a file that holds no usable sound
ZERO_CHECK = 65536                  # bytes read at each end of a file to see if it is empty


def file_damaged(path: str) -> bool:
    """A file that cannot be the song it is meant to be: empty, nothing but
    zero bytes at its start (what a copy that failed part-way can leave:
    every audio format starts with its header), an MP3 with no run of MPEG
    frames near its start, or an audio file the tag reader cannot open."""
    from luxtunes.core.add_files import AUDIO_EXTENSIONS
    from luxtunes.core.tags import TagError, _open
    try:
        size = os.path.getsize(path)
        if size == 0:
            return True
        with open(path, "rb") as handle:
            head = handle.read(ZERO_CHECK)
    except OSError:
        return False                    # (a file that cannot be opened now: not judged)
    if not any(head):
        return True
    if Path(path).suffix.lower() not in AUDIO_EXTENSIONS:
        return False
    if Path(path).suffix.lower() == ".mp3" and not _has_mpeg_frames(path, size):
        return True
    try:
        _open(path)
    except TagError:
        return True
    except Exception:                   # (the tag reader can fail in other ways too)
        return True
    return False


_BIT_RATES = {  # kbps by (MPEG 1?, layer) and index 1-14
    (True, 1): (32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (True, 2): (32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (True, 3): (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (False, 1): (32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (False, 2): (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    (False, 3): (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_SAMPLE_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
MPEG_SCAN = 262144                  # bytes looked through for the first frames of an MP3


def _mpeg_frame(data: bytes, at: int):
    """(header, length) of an MPEG audio frame starting at data[at], or None."""
    if at + 4 > len(data) or data[at] != 0xFF or data[at + 1] & 0xE0 != 0xE0:
        return None
    version, layer_bits = (data[at + 1] >> 3) & 3, (data[at + 1] >> 1) & 3
    rate_index, sample_index = data[at + 2] >> 4, (data[at + 2] >> 2) & 3
    if version == 1 or layer_bits == 0 or rate_index in (0, 15) or sample_index == 3:
        return None
    layer = 4 - layer_bits
    bit_rate = _BIT_RATES[(version == 3, layer)][rate_index - 1] * 1000
    sample_rate = _SAMPLE_RATES[version][sample_index]
    padding = (data[at + 2] >> 1) & 1
    if layer == 1:
        length = (12 * bit_rate // sample_rate + padding) * 4
    elif layer == 3 and version != 3:
        length = 72 * bit_rate // sample_rate + padding
    else:
        length = 144 * bit_rate // sample_rate + padding
    return (version, layer, sample_index), length


def _has_mpeg_frames(path: str, size: int) -> bool:
    """An MP3 has sound: two MPEG frames in a row, one right after the other,
    near its start (after its ID3 tag). Bytes that only happen to look like a
    frame now and then (a file that is not audio) do not."""
    try:
        with open(path, "rb") as handle:
            region = _mpeg_region(handle, size)
            if region is None:
                return False
            handle.seek(region[0])
            data = handle.read(MPEG_SCAN)
    except OSError:
        return True                     # (a file that cannot be read now: not judged)
    for at in range(len(data) - 4):
        first = _mpeg_frame(data, at)
        if first is None:
            continue
        after = at + first[1]
        second = _mpeg_frame(data, after)
        if second is not None and second[0] == first[0]:
            third = _mpeg_frame(data, after + second[1])
            if third is not None and third[0] == first[0]:
                return True
    return False


def sound_key(path: str) -> str | None:
    """audio_key, or DAMAGED for a damaged file."""
    return DAMAGED if file_damaged(path) else audio_key(path)


KEY_VERSION = "4"                   # keys worked out with the damage check (sound_key)


def _stamp(path: str) -> str | None:
    """What a file's sound key was worked out from: its size and time, and how
    keys were worked out then (an older key is worked out again)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return f"{KEY_VERSION}:{st.st_size}:{st.st_mtime_ns}"


def known_keys(conn: sqlite3.Connection, rows=None) -> tuple[dict[int, str], dict[int, tuple]]:
    """Every song's audio key: (keys {track id: key}, new ones worked out now
    {track id: (key, stamp)}, for save_keys on the window's thread)."""
    from luxtunes.core.paths import find_file
    rows = rows if rows is not None else conn.execute(
        "SELECT id, location, audio_key, audio_key_stamp, media_kind FROM tracks").fetchall()
    keys, new = {}, {}
    for track_id, location, key, stamp, kind in rows:
        if kind in LEFT_OUT:
            continue
        path = find_file(location)
        now = _stamp(path) if path else None
        if now is None:
            continue
        if key is None or stamp != now:
            key = sound_key(path)
            if _stamp(path) == now:          # (not changed while it was read)
                new[track_id] = (key, now, location)
        if key and key != DAMAGED:
            keys[track_id] = key
    return keys, new


def check_files(db_path: str, save, stop=None, batch: int = 200) -> int:
    """The Home Library's files, each checked once (again when it changes):
    its sound key, or DAMAGED (file_damaged). A file that is not there counts
    as damaged too (stamp MISSING), but only while the media folder is there:
    a drive that is not plugged in is not a damaged library. save(new) keeps
    each batch, as save_keys (on the window's thread). Returns how many were
    checked."""
    from luxtunes.core import organize
    from luxtunes.core.paths import find_file
    conn = tv_streaming._read_only(db_path)
    try:
        rows = conn.execute("SELECT id, location, audio_key, audio_key_stamp, media_kind "
                            "FROM tracks").fetchall()
        root = organize.media_folder(conn)
    finally:
        conn.close()
    mounted = Path(root).is_dir()
    new, count = {}, 0
    for track_id, location, key, stamp, kind in rows:
        if stop is not None and stop.is_set():
            break
        if kind in LEFT_OUT:
            continue
        path = find_file(location)
        now = _stamp(path) if path else None
        if now is None:
            if not mounted or (key == DAMAGED and stamp == MISSING):
                continue
            new[track_id] = (DAMAGED, MISSING, location)
        elif key is not None and stamp == now:
            continue
        else:
            found = sound_key(path)
            if _stamp(path) != now:
                continue                     # changed while it was read: checked next time
            new[track_id] = (found, now, location)
        count += 1
        if len(new) >= batch:
            save(new)
            new = {}
    if new:
        save(new)
    return count


MISSING = "missing"                 # audio_key_stamp of a song whose file is not there
MERGED = "merged:"                  # a change: this item became another one ("merged:<item>")
SAME_TIME_MS = 1000                 # a duplicate's length differs by at most this


def _plain(text) -> str:
    return " ".join(str(text or "").split()).casefold()


def find_duplicates(conn: sqlite3.Connection) -> list[tuple[int, int]]:
    """(damaged song, its working twin) pairs: a song whose file is damaged,
    and the one song added after it with the same name and length (to a
    second, on the same album if one is) whose file is not. When several
    damaged songs could be the one twin, the one with its album and kind is. The twin is what a computer sent when its own
    copy, retagged, could not be matched to the damaged one."""
    rows = conn.execute("SELECT id, name, total_time, date_added, audio_key, media_kind, album "
                        "FROM tracks").fetchall()
    by_name: dict[str, list] = {}
    for row in rows:
        if row[4] != DAMAGED and row[5] not in LEFT_OUT and row[2]:
            by_name.setdefault(_plain(row[1]), []).append(row)
    pairs, claimed = [], {}
    for old in rows:
        if old[4] != DAMAGED or not old[2] or not _plain(old[1]):
            continue
        twins = [r for r in by_name.get(_plain(old[1]), ())
                 if abs(r[2] - old[2]) <= SAME_TIME_MS and (r[3] or "") > (old[3] or "")]
        same_album = [r for r in twins if _plain(r[6]) == _plain(old[6])]
        twins = same_album or twins                 # (the same album first, if one is)
        if len(twins) == 1:
            twin = twins[0]
            fit = (_plain(twin[6]) == _plain(old[6]),
                   (twin[5] or "music") == (old[5] or "music"))
            pairs.append((old[0], twin[0], fit))
            claimed.setdefault(twin[0], []).append(fit)
    # A twin several damaged songs could be: the one that fits it best (its
    # album, then its kind: an audiobook's chapter, not a copy of it in Music),
    # if only one does.
    return [(old, new) for old, new, fit in pairs
            if claimed[new].count(max(claimed[new])) == 1 and fit == max(claimed[new])]


def merge_duplicate(conn: sqlite3.Connection, old_id: int, new_id: int) -> bool:
    """The damaged song takes its twin's file and details, and keeps its own
    id, plays, rating, and date added; the twin goes (its playlists and
    mixes have the damaged song instead), and connected computers are told
    which item it became (MERGED). False if either no longer fits."""
    from luxtunes.core import library, trash
    from luxtunes.core.paths import find_file
    old = conn.execute("SELECT * FROM tracks WHERE id = ?", (old_id,)).fetchone()
    new = conn.execute("SELECT * FROM tracks WHERE id = ?", (new_id,)).fetchone()
    if old is None or new is None:
        return False
    old_path, new_path = find_file(old["location"]), find_file(new["location"])
    if new_path is None or file_damaged(new_path) or (old_path and not file_damaged(old_path)):
        return False
    if old_path:
        failure = trash.move_to_trash(old_path)
        if failure is not None and failure[0] != trash.MISSING:
            log.warning("Home Library: the damaged file of %r stays (%s)", old["name"], failure)
    values = {k: new[k] for k in SYNC_FIELDS if k in new.keys() and new[k] != old[k]}
    if values:
        library.update_track_fields(conn, old_id, values)
    existing = set(new.keys())
    copied = [k for k in ("location", "audio_key", "audio_key_stamp", "tags_dirty",
                          "dirty_fields", *TECHNICAL_FIELDS) if k in existing]
    with conn:
        conn.execute(f"UPDATE tracks SET {', '.join(f'{k} = ?' for k in copied)} WHERE id = ?",
                     [*(new[k] for k in copied), old_id])
        conn.execute("UPDATE playlist_items SET track_id = ? WHERE track_id = ?",
                     (old_id, new_id))
        conn.execute("UPDATE radio_mixes SET seed_persistent_id = ? WHERE "
                     "upper(seed_persistent_id) = ?", (old["persistent_id"],
                                                     new["persistent_id"].upper()))
        for mix_id, state in conn.execute("SELECT id, state FROM radio_mixes "
                                          "WHERE state IS NOT NULL").fetchall():
            try:
                data = json.loads(state)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            changed = False
            if data.get("seed") == new_id:
                data["seed"], changed = old_id, True
            tracks = data.get("tracks")
            if isinstance(tracks, list) and new_id in tracks:
                data["tracks"] = [old_id if t == new_id else t for t in tracks]
                changed = True
            if changed:
                conn.execute("UPDATE radio_mixes SET state = ? WHERE id = ?",
                             (json.dumps(data), mix_id))
    record_change(conn, new["persistent_id"], {DELETED, MERGED + old["persistent_id"]})
    library.delete_tracks(conn, [new_id])
    log.info("Home Library: merged the duplicate of %r into the older copy", old["name"])
    return True


def merge_pair(conn: sqlite3.Connection, old_pid: str, new_pid: str) -> bool:
    """A connected computer's word that its song is both items: the damaged
    one (its own id there, from a library both were made from) and the one it
    is linked to (sent when the two could not be matched). Merged as
    merge_duplicate; False if the first is not damaged or the second is."""
    old, new = _track_of(conn, old_pid), _track_of(conn, new_pid)
    if old is None or new is None or old["id"] == new["id"] or new["audio_key"] == DAMAGED \
            or not _still_damaged(conn, old_pid):
        return False
    return merge_duplicate(conn, old["id"], new["id"])


def merge_duplicates(conn: sqlite3.Connection) -> int:
    """Every damaged song with a working twin (find_duplicates), merged.
    Returns how many."""
    return sum(1 for old, new in find_duplicates(conn) if merge_duplicate(conn, old, new))


def merged_into(fields) -> str | None:
    """The item a change says this one became, or None."""
    for field in fields:
        if isinstance(field, str) and field.startswith(MERGED):
            item = field[len(MERGED):].upper()
            if _ITEM.match(item):
                return item
    return None


def send_details(conn: sqlite3.Connection, track_ids) -> None:
    """All these linked songs' details and artwork wait to be sent, so the
    Home Library has them as they are here."""
    everything = json.dumps(sorted(set(SYNC_FIELDS) | {ARTWORK}))
    with conn:
        conn.executemany("UPDATE tracks SET home_pending = ? WHERE id = ? AND home_id IS NOT NULL",
                         [(everything, i) for i in track_ids])


def not_sent(conn: sqlite3.Connection, track_id: int) -> None:
    """A song that could not be sent: it no longer waits (Send to Home Library
    sends it again)."""
    with conn:
        conn.execute("UPDATE tracks SET home_send = 0 WHERE id = ?", (track_id,))


def send_again(conn: sqlite3.Connection, track_ids: list[int]) -> None:
    """Songs linked by mistake: no longer linked, and waiting to be sent."""
    with conn:
        conn.executemany("UPDATE tracks SET home_id = NULL, home_send = 1, home_pending = NULL "
                         "WHERE id = ?", [(i,) for i in track_ids])


def relink(conn: sqlite3.Connection, pairs: list[tuple[int, str]]) -> None:
    """(song here, the item it now is) pairs: linked to those items."""
    with conn:
        conn.executemany("UPDATE tracks SET home_id = ? WHERE id = ?",
                         [(item, track_id) for track_id, item in pairs])


def damaged_items(conn: sqlite3.Connection) -> list[str]:
    """The Home Library's items whose files are damaged (check_files)."""
    return [r[0] for r in conn.execute("SELECT persistent_id FROM tracks WHERE audio_key = ?",
                                       (DAMAGED,))]


def save_keys(conn: sqlite3.Connection, new: dict[int, tuple]) -> None:
    """Keep sound keys worked out on another thread: {track id: (key, stamp)}, or
    (key, stamp, location) to keep one only if the song's file is still at that
    location (a song moved meanwhile, by an edit that filed it under its new
    album, say, is checked again where it is now)."""
    with conn:
        conn.executemany("UPDATE tracks SET audio_key = ?, audio_key_stamp = ? WHERE id = ?",
                         [(key, stamp, track_id) for track_id, (key, stamp, *_) in new.items()
                          if len(_) == 0])
        conn.executemany("UPDATE tracks SET audio_key = ?, audio_key_stamp = ? "
                         "WHERE id = ? AND location IS ?",
                         [(key, stamp, track_id, where[0])
                          for track_id, (key, stamp, *where) in new.items() if where])


class Finder:
    """The Home Library's songs, to find a connected computer's songs among
    them: by sound first, then by details and length."""

    def __init__(self, rows: list, keys: dict[int, str]):
        self.by_key: dict[str, str] = {}
        self.by_details: dict[tuple, list] = {}
        for row in rows:
            track_id, pid = row["id"], row["persistent_id"]
            if row["media_kind"] in LEFT_OUT:
                continue
            key = keys.get(track_id)
            if key:
                self.by_key.setdefault(key, pid)
            found = details_key(dict(row))
            if found[0]:
                self.by_details.setdefault(found, []).append(
                    (pid, row["total_time"], _plain(row["artist"])))

    def find(self, song: dict) -> str | None:
        key = song.get("key")
        if isinstance(key, str) and key in self.by_key:
            return self.by_key[key]
        found = details_key(song)
        if not found[0] or not (found[1] or found[2]):
            return None
        length = song.get("time")
        artist = _plain(song.get("artist"))
        for pid, known, their_artist in self.by_details.get(found, ()):
            if artist and their_artist and artist != their_artist:
                continue                    # (two songs of one name on a compilation)
            if not isinstance(length, int) or not known or abs(known - length) <= SAME_LENGTH_MS:
                return pid
        return None


# ---- Changes made on the Home Library's computer (sharing, window's thread) ----------------

def _track_of(conn: sqlite3.Connection, pid: str):
    return conn.execute("SELECT * FROM tracks WHERE upper(persistent_id) = ?",
                        (pid.upper(),)).fetchone()


def clean_details(values: dict) -> dict:
    """The details a computer sent: only SYNC_FIELDS, each one as the library
    would store it (unusable ones are left out)."""
    from luxtunes.core.library import clean_field_value
    clean = {}
    for key, value in values.items():
        if key not in SYNC_FIELDS:
            continue
        if key == "compilation":
            clean[key] = int(bool(value))
            continue
        try:
            clean_field_value(key, value)
        except (ValueError, KeyError, TypeError):
            continue
        clean[key] = value
    return clean


def default_write_file(conn: sqlite3.Connection, track_id: int, artworks) -> None:
    """Write a song's edited details into its file, then file it where it now
    belongs (the window does the same, waiting while the song plays)."""
    from luxtunes.core import library, organize, tag_sync
    from luxtunes.core.tags import UNCHANGED
    tag_sync.write_pending(conn, track_id, artworks)
    if artworks is not UNCHANGED:
        library.set_artwork_count(conn, track_id, len(artworks))
    organize.organize_track(conn, track_id)


def apply_edit(conn: sqlite3.Connection, pid: str, values: dict, artworks=None,
               write_file=default_write_file) -> int | None:
    """A connected computer's edit of a song on the Home Library: saved (and
    noted for the other computers), then written into the file. Returns the
    song's track id, or None if the Home Library does not have it."""
    from luxtunes.core import library
    from luxtunes.core.tags import UNCHANGED
    row = _track_of(conn, pid)
    if row is None:
        return None
    track_id = row["id"]
    fields = clean_details(values)
    log.info("Home Library: a computer changed %r (%s)", row["name"],
             ", ".join(sorted(fields) + (["artwork"] if artworks is not None else [])) or "nothing")
    if fields:
        library.update_track_fields(conn, track_id, fields)
    if artworks is not None:
        edited(conn, track_id, {ARTWORK})
    if fields or artworks is not None:
        write_file(conn, track_id, UNCHANGED if artworks is None else artworks)
    return track_id


def _still_damaged(conn: sqlite3.Connection, pid: str) -> bool:
    """The item's file is damaged, looked at again now (it may have been
    replaced since it was last checked)."""
    from luxtunes.core.paths import find_file
    row = _track_of(conn, pid)
    if row is None or row["audio_key"] != DAMAGED:
        return False
    path = find_file(row["location"])
    return path is None or file_damaged(path)


TECHNICAL_FIELDS = ("total_time", "bit_rate", "sample_rate", "size", "kind", "artwork_count")


def replace_upload(conn: sqlite3.Connection, path: str, info: dict) -> int:
    """A good copy of an item whose file is damaged (received at path, inside
    the media folder): it takes the damaged file's place (that one goes to the
    Trash), and the item's details are written into it. Returns the track id."""
    from luxtunes.core import library, organize, tag_sync, trash
    from luxtunes.core.tags import read_fields
    row = _track_of(conn, info["replace"])
    if row is None:
        raise HomeError("The Home Library no longer has that item.")
    if file_damaged(path):
        raise HomeError("The copy sent is damaged too.")
    fields = read_fields(path)
    track_id = row["id"]
    old = row["location"]
    failure = trash.move_to_trash(old)
    if failure is not None and failure[0] != trash.MISSING:
        log.warning("Home Library: the damaged file of %r stays (%s)", row["name"], failure)
    root = organize.media_folder(conn)
    target = organize.target_path(root, library.load_track(conn, track_id), path)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(path, target)
    library.set_location(conn, track_id, str(target))
    existing = {r[1] for r in conn.execute("PRAGMA table_info(tracks)")}
    values = {k: fields[k] for k in TECHNICAL_FIELDS if k in fields and k in existing}
    tag_fields = [f for f in SYNC_FIELDS if f in TAG_FIELDS or f == "lyrics"]
    with conn:
        if values:
            conn.execute(f"UPDATE tracks SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                         [*values.values(), track_id])
        conn.execute("UPDATE tracks SET tags_dirty = 1, dirty_fields = ?, audio_key = NULL, "
                     "audio_key_stamp = NULL WHERE id = ?", (json.dumps(tag_fields), track_id))
    error = tag_sync.write_pending(conn, track_id)
    if error:
        log.warning("Home Library: the details of %r were not written into its new file: %s",
                    row["name"], error)
    log.info("Home Library: replaced the damaged file of %r", row["name"])
    return track_id


def import_upload(conn: sqlite3.Connection, path: str, info: dict) -> tuple[str, int | None]:
    """A song a connected computer sent (received at path, inside the media
    folder): added to the library and filed in the media folder, keeping the
    computer's item id when it is free. Returns (its item id, the new track
    id; None when the library had the song already)."""
    from luxtunes.core import add_files, library, organize
    root = organize.media_folder(conn)
    wanted = info.get("id") if isinstance(info.get("id"), str) and _ITEM.match(info["id"]) else None
    if wanted and _track_of(conn, wanted) is not None:
        wanted = None
    try:
        track_id = add_files.add_file(conn, path, False, root, file_it=False,
                                      persistent_id=wanted.upper() if wanted else None,
                                      songs=None if info.get("new") else add_files._known_songs(conn))
    except add_files.AlreadyAdded as already:
        try:
            os.remove(path)
        except OSError:
            pass
        row = conn.execute("SELECT persistent_id FROM tracks WHERE id = ?",
                           (already.track_id,)).fetchone()
        return row[0], None
    track = library.load_track(conn, track_id)
    target = organize.target_path(root, track, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(path, target)
    library.set_location(conn, track_id, str(target))
    extra = {}
    for key in ("synced_lyrics", "lyrics"):
        value = info.get(key)
        if isinstance(value, str) and value.strip() and not track.get(key):
            extra[key] = value
    if extra.get("synced_lyrics"):
        with conn:
            conn.execute("UPDATE tracks SET synced_lyrics = ? WHERE id = ?",
                         (extra["synced_lyrics"].replace("\r\n", "\n").strip(), track_id))
        write_lrc(str(target), extra["synced_lyrics"])
    if extra.get("lyrics"):
        with conn:
            conn.execute("UPDATE tracks SET lyrics = ? WHERE id = ?", (extra["lyrics"], track_id))
    log.info("Home Library: received %r", track.get("name"))
    return track["persistent_id"], track_id


def default_remove(conn: sqlite3.Connection, track_id: int) -> None:
    from luxtunes.core import library, trash
    row = conn.execute("SELECT location FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if row is not None and row[0]:
        problem = trash.move_to_trash(row[0])
        if problem is not None and problem[0] != trash.MISSING:
            raise HomeError(trash.explain(row[0], *problem))
    library.delete_tracks(conn, [track_id])


def apply_delete(conn: sqlite3.Connection, pid: str, remove=default_remove) -> bool:
    row = _track_of(conn, pid)
    if row is None:
        return False
    log.info("Home Library: a computer deleted %r", row["name"])
    remove(conn, row["id"])
    return True


def apply_delete_list(conn: sqlite3.Connection, kind: str, pid: str) -> bool:
    """A playlist ("playlist") or saved mix ("mix") deleted from a connected
    computer. Returns False if the Home Library does not have it."""
    from luxtunes.core import library, radio
    table = "playlists" if kind == "playlist" else "radio_mixes"
    row = conn.execute(f"SELECT id FROM {table} WHERE upper(persistent_id) = ?",
                       (pid.upper(),)).fetchone()
    if row is None:
        return False
    if kind == "playlist":
        library.delete_playlist(conn, row[0])
    else:
        radio.delete_mix(conn, row[0])
    owners = _load(conn, LISTS_SETTING)
    owners.pop(f"{'p' if kind == 'playlist' else 'm'}:{pid.upper()}", None)
    set_setting(conn, LISTS_SETTING, json.dumps(owners) if owners else None)
    return True


# ---- The Home Library's server (sharing) -------------------------------------------------------

BROWSE_COLUMNS = ("media_kind", "name", "artist", "album_artist", "album", "genre", "year",
                  "track_number", "track_count", "disc_number", "disc_count", "total_time",
                  "size", "date_added", "kind", "compilation", "show", "season",
                  "episode_number", "sort_name", "sort_artist", "sort_album",
                  "sort_album_artist", "bit_rate", "artwork_count")


def browse_snapshot(conn: sqlite3.Connection) -> dict:
    """What a connected computer is shown: every item (no file paths, no
    lyrics; "damaged" on one whose file is damaged), the playlists, flat (folders left out; a smart playlist with
    its rules too), and the saved Radio Mixes (their songs by item id)."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
    columns = [c for c in BROWSE_COLUMNS if c in existing]
    items = []
    damaged = set(damaged_items(conn)) if "audio_key" in existing else set()
    for row in conn.execute(f"SELECT persistent_id, {', '.join(columns)} FROM tracks "
                            "ORDER BY id"):
        item = {"id": row[0]}
        item.update({c: row[i + 1] for i, c in enumerate(columns) if row[i + 1] is not None})
        if row[0] in damaged:
            item["damaged"] = True
        items.append(item)
    persistent = {r[0]: r[1] for r in conn.execute("SELECT id, persistent_id FROM tracks")}
    playlists = []
    for pl_id, pid, name, smart, info, criteria in conn.execute(
            "SELECT id, persistent_id, name, is_smart, smart_info, smart_criteria FROM playlists "
            "WHERE is_master = 0 AND is_folder = 0 "
            "AND (distinguished_kind IS NULL OR distinguished_kind >= 200) "
            "ORDER BY name COLLATE NOCASE").fetchall():
        members = [persistent[t[0]] for t in conn.execute(
            "SELECT track_id FROM playlist_items WHERE playlist_id = ? ORDER BY position",
            (pl_id,)) if t[0] in persistent]
        entry = {"id": pid, "name": name, "smart": bool(smart), "items": members}
        if smart:
            entry["info"], entry["criteria"] = _b64(info or b""), _b64(criteria or b"")
        playlists.append(entry)
    mixes = []
    for row in conn.execute("SELECT * FROM radio_mixes ORDER BY name COLLATE NOCASE").fetchall():
        entry = {"id": row["persistent_id"], "name": row["name"], "kind": row["kind"],
                 "seed": row["seed_persistent_id"], "discover": bool(row["discover"])}
        try:
            state = json.loads(row["state"]) if row["state"] else None
        except ValueError:
            state = None
        if isinstance(state, dict):
            entry["title"] = state.get("title")
            entry["genres"] = state.get("genres") or []
            entry["tracks"] = [persistent[t] for t in state.get("tracks") or []
                               if isinstance(t, int) and t in persistent]
        mixes.append(entry)
    return {"items": items, "playlists": playlists, "mixes": mixes}


def song_details(conn: sqlite3.Connection, pids: list[str]) -> dict:
    """{item: {SYNC_FIELDS..., "artwork_count", "total_time"}} for the items the
    library has."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
    columns = [c for c in SYNC_FIELDS if c in existing] + ["artwork_count", "total_time"]
    found = {}
    for pid in pids:
        row = conn.execute(f"SELECT persistent_id, {', '.join(columns)} FROM tracks "
                           "WHERE upper(persistent_id) = ?", (pid.upper(),)).fetchone()
        if row is not None:
            found[pid] = {c: row[i + 1] for i, c in enumerate(columns)}
    return found


def _artworks_of(path: str) -> list[bytes]:
    from luxtunes.core.tags import TagError, read_details
    try:
        return list(read_details(path).get("artworks") or [])
    except (TagError, OSError, ValueError):
        return []


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text) -> bytes | None:
    if not isinstance(text, str):
        return None
    try:
        return base64.b64decode(text, validate=True)
    except ValueError:
        return None


def _upload_info(body: dict) -> dict | None:
    """An offered song, checked: its item id, extension, size, and SHA-256,
    and the details it is found by (and its timed lyrics)."""
    pid, extension, size, digest = (body.get("id"), body.get("extension"), body.get("size"),
                                    body.get("sha256"))
    if not isinstance(pid, str) or not _ITEM.match(pid) or not isinstance(extension, str) \
            or not _EXTENSION.match(extension.lower()) or not isinstance(size, int) \
            or isinstance(size, bool) or not 0 < size <= MAX_UPLOAD \
            or not isinstance(digest, str) or not _HASH.match(digest):
        return None
    from luxtunes.core.add_files import SUPPORTED
    if extension.lower() not in SUPPORTED:
        return None
    info = {"id": pid.upper(), "extension": extension.lower(), "size": size, "sha256": digest}
    for key in ("name", "artist", "album_artist", "album", "key"):
        if isinstance(body.get(key), str) and len(body[key]) <= 1000:
            info[key] = body[key]
    if isinstance(body.get("time"), int) and not isinstance(body.get("time"), bool):
        info["time"] = body["time"]
    for key in ("synced_lyrics", "lyrics"):
        if isinstance(body.get(key), str) and len(body[key]) <= 200_000:
            info[key] = body[key]
    if body.get("new") is True:
        info["new"] = True
    replace = body.get("replace")
    if replace is not None:
        if not isinstance(replace, str) or not _ITEM.match(replace):
            return None
        info["replace"] = replace.upper()
    return info


class _HomeHandler(tv_streaming._Handler):
    def setup(self):
        super().setup()
        self.computer = self.server.owner.computer_of(self.connection)

    def handle(self):
        if self.computer is None:                 # (not a paired computer's certificate)
            return
        super().handle()

    def _not_paired(self) -> bool:
        if self.server.owner.computer_of(self.connection) is None:     # forgotten meanwhile
            self.send_json(403, {"error": "not paired"})
            self.close_connection = True
            return True
        return False

    def _parts(self) -> tuple[list[str], dict]:
        path, _, query = self.path.partition("?")
        parts = [p for p in path.split("/") if p]
        if parts[:2] != ["home", "v1"]:
            return [], {}
        params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        return parts[2:], params

    def do_GET(self):
        if self._not_paired():
            return
        parts, params = self._parts()
        home: HomeServer = self.server.owner
        try:
            if parts == ["hello"]:
                self.send_json(200, home.hello())
            elif parts == ["library"]:
                self.send_json(200, home.library(params.get("since", "")))
            elif parts == ["changes"]:
                self.send_json(200, home.changes(_number(params.get("since"))))
            elif parts == ["damaged"]:
                self.send_json(200, {"items": home._read(damaged_items)})
            elif len(parts) == 2 and parts[0] == "artwork" and _ITEM.match(parts[1]):
                found = home.artwork(parts[1])
                if found is None:
                    self.send_json(404, {"error": "unknown"})
                else:
                    self.send_json(200, {"images": [_b64(i) for i in found]})
            elif len(parts) == 2 and parts[0] == "media" and _ITEM.match(parts[1]):
                self._media(parts[1])
            else:
                self.send_json(404, {"error": "unknown"})
        except HomeError as error:
            self.send_json(503, {"error": "busy", "message": str(error)})

    def do_POST(self):
        if self._not_paired():
            return
        parts, _ = self._parts()
        home: HomeServer = self.server.owner
        if parts not in (["details"], ["match"], ["songs"], ["edit"], ["delete"], ["lists"],
                         ["merge"]):
            self.send_json(404, {"error": "unknown"})
            return
        body = self.read_json(MAX_BODY)
        if body is None:
            return
        try:
            status, answer = getattr(home, f"post_{parts[0]}")(body, self.computer)
        except HomeError as error:
            status, answer = 503, {"error": "busy", "message": str(error)}
        self.send_json(status, answer)

    def do_PUT(self):
        if self._not_paired():
            return
        parts, _ = self._parts()
        if len(parts) != 2 or parts[0] != "upload" or not _TOKEN.match(parts[1]):
            self.send_json(404, {"error": "unknown"})
            self.close_connection = True
            return
        home: HomeServer = self.server.owner
        try:
            length = int(self.headers.get("Content-Length") or "-1")
        except ValueError:
            length = -1
        try:
            status, answer = home.receive(parts[1], length, self.rfile, self.computer)
        except HomeError as error:
            status, answer = 503, {"error": "busy", "message": str(error)}
        if status != 200:
            self.close_connection = True
        self.send_json(status, answer)

    def _media(self, item: str):
        path = self.server.owner.file_of(item)
        if path is None:
            self.send_json(404, {"error": "unknown"})
            return
        try:
            handle = open(path, "rb")
        except OSError:
            self.send_json(404, {"error": "missing"})
            return
        with handle:
            size = os.fstat(handle.fileno()).st_size
            wanted = tv_streaming.parse_range(self.headers.get("Range"), size)
            if wanted is False:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            first, last = wanted if wanted else (0, size - 1)
            length = max(0, last - first + 1)
            self.send_response(206 if wanted else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.send_header("X-Extension", Path(path).suffix.lower())
            if wanted:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            self.end_headers()
            handle.seek(first)
            left = length
            while left > 0:
                block = handle.read(min(CHUNK, left))
                if not block:
                    break
                self.wfile.write(block)
                left -= len(block)


def _number(value) -> int:
    try:
        return max(0, int(value or 0))
    except ValueError:
        return 0


class HomeServer:
    """Serves the paired computers, until stop().

    computers_now(): the paired computers now ({id: {..., "cert",
    "fingerprint"}}), so one forgotten meanwhile is turned away at once.
    call(function, *args): runs function(conn, *args) on the window's
    thread and returns what it returns (raising what it raises); everything
    that changes the library goes through it. media_root(): the LuxTunes
    Media folder, where songs being received are kept until they are added
    (None: read from the library)."""

    def __init__(self, db_path: str, computers_now, address: str, port_number: int, call,
                 media_root=None, library_name=lambda: "", identity_files=None,
                 on_activity=None):
        from luxtunes.core.android import wifi
        self.db_path, self.computers, self._call = db_path, computers_now, call
        self._writes = 0                    # changes made through call (see library)
        self.library_name = library_name
        if media_root is None:
            from luxtunes.core import organize

            def media_root():
                return str(self._read(organize.media_folder))
        self.media_root = media_root
        self.on_activity = on_activity
        self.address, self.port = address, port_number
        self.cert_file, self.key_file, _ = identity_files or wifi.identity()
        self._cache: tuple | None = None
        self._cache_lock = threading.Lock()
        self._finder: tuple[float, Finder] | None = None
        self._finder_lock = threading.Lock()
        self._uploads: dict[str, dict] = {}
        self._uploads_lock = threading.Lock()
        self.server = tv_streaming._TlsServer((address, port_number), _HomeHandler,
                                              self._context, "Home Library")
        self.server.owner = self
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.5},
                         daemon=True, name="Home Library").start()
        log.info("Home Library: listening on %s port %d", address, port_number)

    def _context(self):
        paired = self.computers()
        if not paired:
            raise ssl.SSLError("no computer is paired")
        made = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        made.minimum_version = ssl.TLSVersion.TLSv1_3
        made.load_cert_chain(self.cert_file, self.key_file)
        made.verify_mode = ssl.CERT_REQUIRED
        made.load_verify_locations(cadata="\n".join(c["cert"] for c in paired.values()))
        return made

    def computer_of(self, secure) -> str | None:
        try:
            der = secure.getpeercert(binary_form=True)
        except (OSError, ValueError, AttributeError):
            return None
        if not der:
            return None
        seen = tv_streaming.fingerprint_der(der)
        for computer_id, computer in self.computers().items():
            if hmac.compare_digest(computer.get("fingerprint", ""), seen):
                return computer_id
        return None

    def call(self, function, *args):
        """Run function(conn, *args) where the library is changed (the window's
        thread), and note that it may have changed."""
        try:
            return self._call(function, *args)
        finally:
            self._writes += 1

    def _read(self, function, *args):
        conn = tv_streaming._read_only(self.db_path)
        try:
            return function(conn, *args)
        finally:
            conn.close()

    def _busy(self, computer: str, what: str):
        if self.on_activity is not None:
            self.on_activity(computer, what)

    # -- answers --
    def hello(self) -> dict:
        from luxtunes import __version__
        seq, count = self._read(lambda c: (latest_change(c), c.execute(
            "SELECT COUNT(*) FROM tracks").fetchone()[0]))
        return {"protocol": PROTOCOL, "computer": tv_streaming.computer_name(),
                "library": self.library_name(), "app": f"LuxTunes {__version__}",
                "seq": seq, "items": count}

    def library(self, since_version: str) -> dict:
        # The list is read again when the database files change, or when a
        # change was noted (file times alone can miss one on some drives).
        stamp = [self._read(latest_change), self._writes]
        for suffix in ("", "-wal"):
            try:
                st = os.stat(self.db_path + suffix)
                stamp.append((st.st_mtime_ns, st.st_size))
            except OSError:
                stamp.append(None)
        with self._cache_lock:
            if self._cache is None or self._cache[0] != stamp:
                snapshot = self._read(browse_snapshot)
                self._cache = (stamp, tv_streaming.snapshot_version(snapshot), snapshot)
            _, version, snapshot = self._cache
        if since_version and hmac.compare_digest(since_version, version):
            return {"version": version, "unchanged": True}
        return {"version": version, "unchanged": False, **snapshot}

    def changes(self, after: int) -> dict:
        return self._read(changes_since, after)

    def file_of(self, item: str) -> str | None:
        from luxtunes.core.paths import find_file
        row = self._read(lambda c: c.execute("SELECT location FROM tracks WHERE "
                                             "upper(persistent_id) = ?",
                                             (item.upper(),)).fetchone())
        path = find_file(row[0]) if row is not None else None
        return path if path and os.path.isfile(path) else None

    def artwork(self, item: str) -> list[bytes] | None:
        path = self.file_of(item)
        return None if path is None else _artworks_of(path)

    def post_details(self, body: dict, computer: str):
        items = body.get("items")
        if not isinstance(items, list) or len(items) > MAX_DETAILS or \
                not all(isinstance(i, str) and _ITEM.match(i) for i in items):
            return 400, {"error": "unreadable"}
        return 200, {"items": self._read(song_details, items)}

    def finder(self) -> Finder:
        """The songs here, by sound and by details (worked out again at most
        once a minute; working out the sound of many songs takes a while the
        first time, and is kept in the library after that)."""
        with self._finder_lock:
            if self._finder is not None and time.monotonic() - self._finder[0] < 60:
                return self._finder[1]
            rows = self._read(lambda c: c.execute(
                "SELECT id, persistent_id, location, audio_key, audio_key_stamp, media_kind, "
                "name, artist, album_artist, album, total_time FROM tracks").fetchall())
            keys, new = known_keys(None, [(r["id"], r["location"], r["audio_key"],
                                           r["audio_key_stamp"], r["media_kind"]) for r in rows])
            if new:
                try:
                    self.call(save_keys, new)
                except Exception:
                    log.exception("Home Library: keeping the songs' sound keys failed")
            found = Finder(rows, keys)
            self._finder = (time.monotonic(), found)
            return found

    def post_match(self, body: dict, computer: str):
        songs = body.get("songs")
        if not isinstance(songs, list) or len(songs) > MAX_MATCH or \
                not all(isinstance(s, dict) and isinstance(s.get("ref"), str)
                        and len(s["ref"]) <= 64 for s in songs):
            return 400, {"error": "unreadable"}
        self._busy(computer, "match")
        finder = self.finder()
        found = {}
        for song in songs:
            pid = finder.find(song)
            if pid is not None:
                found[song["ref"]] = pid
        return 200, {"found": found}

    def post_songs(self, body: dict, computer: str):
        """A song offered: the item it already is here, or where to send it."""
        info = _upload_info(body)
        if info is None:
            return 400, {"error": "unreadable"}
        if info.get("replace"):                 # a good copy of an item whose file is damaged
            if not self._read(_still_damaged, info["replace"]):
                return 409, {"error": "not damaged"}
        elif not info.get("new"):              # ("new": it is not any item here)
            song = {"key": info.get("key"), "time": info.get("time")}
            song.update({k: info.get(k) for k in ("name", "artist", "album_artist", "album")})
            pid = self.finder().find(song)
            if pid is not None:
                return 200, {"exists": pid}
        root = Path(self.media_root())
        try:
            folder = root / INCOMING
            folder.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(folder).free
        except OSError as error:
            return 507, {"error": "no room", "message": str(error)}
        if free < info["size"] + SPARE_SPACE:
            return 507, {"error": "no room"}
        token = secrets.token_hex(16)
        with self._uploads_lock:
            now = time.monotonic()
            for old in [t for t, u in self._uploads.items() if u["expires"] < now]:
                self._uploads.pop(old, None)
            self._uploads[token] = {"info": info, "computer": computer,
                                    "expires": now + UPLOAD_TIME}
        return 200, {"upload": token}

    def receive(self, token: str, length: int, stream, computer: str):
        with self._uploads_lock:
            upload = self._uploads.pop(token, None)
        if upload is None or upload["computer"] != computer:
            return 410, {"error": "expired"}
        info = upload["info"]
        if length != info["size"]:
            return 400, {"error": "size"}
        self._busy(computer, "receive")
        folder = Path(self.media_root()) / INCOMING
        partial = folder / f"{token}{info['extension']}"
        digest = hashlib.sha256()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with open(partial, "wb") as out:
                left = length
                while left > 0:
                    block = stream.read(min(CHUNK, left))
                    if not block:
                        raise ConnectionError("the computer stopped sending")
                    digest.update(block)
                    out.write(block)
                    left -= len(block)
        except (OSError, ConnectionError) as error:
            _remove(partial)
            log.info("Home Library: receiving a song stopped (%s)", error)
            return 400, {"error": "incomplete"}
        if not hmac.compare_digest(digest.hexdigest(), info["sha256"]):
            _remove(partial)
            return 400, {"error": "damaged"}
        try:
            if info.get("replace"):
                pid = info["replace"]
                self.call(replace_upload, str(partial), info)
            else:
                pid, _track_id = self.call(import_upload, str(partial), info)
        except Exception as error:
            _remove(partial)
            log.warning("Home Library: adding a received song failed: %s", error)
            return 422, {"error": "unusable", "message": str(error)[:300]}
        with self._finder_lock:
            self._finder = None
        return 200, {"id": pid}

    def post_edit(self, body: dict, computer: str):
        pid, values, images = body.get("id"), body.get("fields", {}), body.get("artwork")
        if not isinstance(pid, str) or not _ITEM.match(pid) or not isinstance(values, dict):
            return 400, {"error": "unreadable"}
        artworks = None
        if images is not None:
            if not isinstance(images, list) or len(images) > 20:
                return 400, {"error": "unreadable"}
            artworks = [_unb64(i) for i in images]
            if any(a is None for a in artworks):
                return 400, {"error": "unreadable"}
        self._busy(computer, "edit")
        track_id = self.call(apply_edit, pid, values, artworks)
        if track_id is None:
            return 404, {"error": "unknown"}
        return 200, {"saved": True}

    def post_lists(self, body: dict, computer: str):
        """A computer's playlists, smart playlists, and saved Radio Mixes: all of
        them, each time (what it no longer has goes here too)."""
        if not isinstance(body.get("playlists"), list) or not isinstance(body.get("mixes"), list):
            return 400, {"error": "unreadable"}
        self._busy(computer, "lists")
        return 200, self.call(apply_lists, computer, body)

    def post_merge(self, body: dict, computer: str):
        """{"old": a damaged item, "new": the item the computer's song is}."""
        old, new = body.get("old"), body.get("new")
        if not all(isinstance(i, str) and _ITEM.match(i) for i in (old, new)):
            return 400, {"error": "unreadable"}
        self._busy(computer, "edit")
        if not self.call(merge_pair, old.upper(), new.upper()):
            return 409, {"error": "not merged"}
        with self._finder_lock:
            self._finder = None
        return 200, {"merged": True}

    def post_delete(self, body: dict, computer: str):
        """An item ({"id"}), a playlist ({"playlist"}), or a saved mix ({"mix"})."""
        for kind in ("playlist", "mix"):
            if kind in body:
                pid = body[kind]
                if not isinstance(pid, str) or not _ITEM.match(pid):
                    return 400, {"error": "unreadable"}
                gone = self.call(apply_delete_list, kind, pid)
                return (200, {"deleted": True}) if gone else (404, {"error": "unknown"})
        pid = body.get("id")
        if not isinstance(pid, str) or not _ITEM.match(pid):
            return 400, {"error": "unreadable"}
        try:
            gone = self.call(apply_delete, pid)
        except HomeError as error:
            return 409, {"error": "not deleted", "message": str(error)}
        return (200, {"deleted": True}) if gone else (404, {"error": "unknown"})

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        log.info("Home Library: stopped listening")


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def pairing_session(fp_computer: str, refused=(), on_paired=None, rounds: int = tv_streaming.ROUNDS):
    """A one-time code for Pair a Computer… refused: the certificates of
    phones and TVs (never paired as a computer)."""
    return tv_streaming.PairingSession(fp_computer, refused, on_paired=on_paired, rounds=rounds,
                                       label=LABEL, peer="client", own="home",
                                       default_name="Computer", refusal="not a computer")


def pairing_server(session, address: str, port_number: int, identity_files=None):
    return tv_streaming.PairingServer(session, address, port_number, identity_files,
                                      prefix=PREFIX, name="Home Library pairing")


# ---- Connecting to a Home Library (connected) ---------------------------------------------------

def parse_address(text: str) -> tuple[str, int | None] | None:
    """"192.168.1.20" or "192.168.1.20:52760" -> (address, port or None)."""
    text = (text or "").strip()
    found = re.fullmatch(r"\[?([0-9A-Fa-f:.]+?)\]?(?::(\d{1,5}))?", text)
    if not found:
        return None
    address, number = found.group(1), found.group(2)
    try:
        import ipaddress
        ipaddress.ip_address(address)
    except ValueError:
        return None
    if number is not None and not 1024 <= int(number) <= 65534:
        return None
    return address, int(number) if number else None


def identity(folder: Path | None = None) -> tuple[Path, Path, str]:
    """This computer's certificate and private key for connecting to a Home
    Library (made the first time, then kept): (certificate file, key file,
    certificate PEM). Each computer's has a name of its own (random) and its
    key's identifier, so the Home Library tells the certificates of the
    computers paired with it apart."""
    from luxtunes.core.android import wifi
    folder = Path(folder or wifi.identity_folder())
    cert_file, key_file = folder / "home-1.pem", folder / "home-1.key"
    if cert_file.is_file() and key_file.is_file():
        return cert_file, key_file, cert_file.read_text(encoding="ascii")
    x509, hashes, serialization, ec, NameOID = wifi._crypto()
    import datetime
    folder.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,
                                         f"Local Library {secrets.token_hex(8)}")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder()
                   .subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(days=1))
                   .not_valid_after(now + datetime.timedelta(days=3650))
                   .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                                  critical=False)
                   .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                       key.public_key()), critical=False)
                   .sign(key, hashes.SHA256()))
    descriptor = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as out:
        out.write(key.private_bytes(serialization.Encoding.PEM,
                                    serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    pem = certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")
    cert_file.write_text(pem, encoding="ascii")
    return cert_file, key_file, pem


def _client_context(identity_files=None, server_pem: str | None = None) -> ssl.SSLContext:
    cert_file, key_file, _ = identity_files or identity()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.check_hostname = False
    context.load_cert_chain(str(cert_file), str(key_file))
    if server_pem:
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(cadata=server_pem)
    else:
        context.verify_mode = ssl.CERT_NONE           # (pairing: the proofs check who is who)
    return context


NOT_KNOWN = ("The Home Library no longer knows this computer. Pair it again in "
             "Edit → Preferences… → Network.")


def _unreachable(error) -> HomeError:
    text = str(error).lower()
    if "unknown ca" in text or "certificate required" in text or "bad certificate" in text:
        return HomeError(NOT_KNOWN)
    return HomeError("LuxTunes could not reach the Home Library. Check that the computer "
                     "with the Home Library is on, that LuxTunes is open on it, and that "
                     f"Share This Library is chosen there in Preferences → Network ({error}).")


def pair(address: str, port_number: int, code: str, computer_id: str, name: str,
         identity_files=None, min_rounds: int = MIN_ROUNDS) -> dict:
    """Pair with the Home Library at address (its pairing port is the one
    after port_number) using the code shown there. Returns the Home Library
    to keep ({"name", "address", "port", "cert", "fingerprint"}); raises
    HomeError with what went wrong."""
    from luxtunes.core.android import wifi
    code = tv_streaming.normalize_code(code)
    if code is None:
        raise HomeError("The code should be 10 letters and numbers, like 7K3QD-XM92A.")
    identity_files = identity_files or identity()
    pem = identity_files[2]
    fp_mine = wifi.fingerprint(pem)
    nonce = os.urandom(16)
    connection = http.client.HTTPSConnection(address, port_number + 1,
                                             context=_client_context(identity_files), timeout=30)
    try:
        def post(path: str, body: dict) -> tuple[int, dict, str]:
            connection.request("POST", f"{PREFIX}/pair/{path}", body=json.dumps(body),
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            data = response.read()
            seen = tv_streaming.fingerprint_der(connection.sock.getpeercert(binary_form=True))
            try:
                answer = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                answer = {}
            return response.status, answer if isinstance(answer, dict) else {}, seen

        try:
            status, answer, fp_home = post("start", {
                "protocol": PROTOCOL, "client": {"id": computer_id, "name": name},
                "certificate": pem, "nonce": _b64(nonce)})
        except (OSError, ssl.SSLError, http.client.HTTPException) as error:
            raise HomeError("LuxTunes could not reach that computer. Check the address, and that "
                            "Pair a Computer… is open in LuxTunes on it "
                            f"({getattr(error, 'strerror', None) or error}).") from None
        if status == 409:
            raise HomeError("That computer is not pairing right now. Open Pair a Computer… in "
                            "LuxTunes on it, and type the code it shows.")
        if status != 200:
            raise HomeError(f"That computer refused to pair ({answer.get('error', status)}).")
        salt, nonce_home = _unb64(answer.get("salt")), _unb64(answer.get("nonce"))
        rounds, pairing = answer.get("iterations"), answer.get("pairing")
        if salt is None or nonce_home is None or len(nonce_home) != 16 or \
                not isinstance(rounds, int) or not min_rounds <= rounds <= MAX_ROUNDS:
            raise HomeError("That computer answered in a way LuxTunes does not understand.")
        key = tv_streaming.pairing_key(code, salt, rounds)
        text = tv_streaming.transcript(fp_home, fp_mine, nonce, nonce_home, LABEL)
        try:
            status, answer, seen = post("finish", {"pairing": pairing,
                                                   "proof": _b64(tv_streaming.proof(key, "client",
                                                                                    text))})
        except (OSError, ssl.SSLError, http.client.HTTPException) as error:
            raise _unreachable(error) from None
        if seen != fp_home:
            raise HomeError("The computer that answered changed during pairing. Try again.")
        if status == 403 and answer.get("error") == "code":
            left = answer.get("tries_left")
            raise HomeError("That code is not right. Check it and try again"
                            + (f" ({left} tries left)." if isinstance(left, int) else "."))
        if status == 403 and answer.get("error") == "cancelled":
            raise HomeError("The code was cancelled after too many wrong tries. Click New Code "
                            "on the other computer for another one.")
        if status == 410:
            raise HomeError("The code has expired. Click New Code on the other computer for "
                            "another one.")
        if status != 200:
            raise HomeError(f"That computer refused to pair ({answer.get('error', status)}).")
        given = _unb64(answer.get("proof"))
        if given is None or not hmac.compare_digest(given, tv_streaming.proof(key, "home", text)):
            raise HomeError("That computer could not prove it showed this code. Nothing was "
                            "paired.")
        der = connection.sock.getpeercert(binary_form=True)
        number = answer.get("port")
        if not isinstance(number, int) or not 1024 <= number <= 65534:
            number = port_number
        return {"name": tv_streaming.clean_name(answer.get("computer"), "Home Library"),
                "address": address, "port": number, "cert": ssl.DER_cert_to_PEM_cert(der),
                "fingerprint": fp_home}
    finally:
        connection.close()


class _Counting:
    """A file read in blocks for upload, telling how far it got (and
    stopping when asked)."""

    def __init__(self, handle, progress=None, stop=None):
        self.handle, self.progress, self.stop, self.done = handle, progress, stop, 0

    def read(self, size: int = -1) -> bytes:
        if self.stop is not None and self.stop.is_set():
            raise HomeError("Stopped.")
        block = self.handle.read(CHUNK if size is None or size < 0 else min(size, CHUNK))
        self.done += len(block)
        if self.progress is not None and block:
            self.progress(self.done)
        return block


class Client:
    """Requests to the Home Library this library is connected to (server:
    what pair() returned, kept in the settings)."""

    def __init__(self, found: dict, identity_files=None, timeout: float = 30):
        self.found, self.identity_files, self.timeout = found, identity_files, timeout
        self._context = None

    def _connect(self, timeout: float | None = None) -> http.client.HTTPSConnection:
        if self._context is None:
            self._context = _client_context(self.identity_files, self.found["cert"])
        connection = http.client.HTTPSConnection(self.found["address"], self.found["port"],
                                                 context=self._context,
                                                 timeout=timeout or self.timeout)
        try:
            connection.connect()
        except (OSError, ssl.SSLError) as error:
            connection.close()
            raise _unreachable(error) from None
        seen = tv_streaming.fingerprint_der(connection.sock.getpeercert(binary_form=True))
        if not hmac.compare_digest(seen, self.found["fingerprint"]):
            connection.close()
            raise HomeError("The computer at the Home Library's address is not the one this "
                            "library was paired with.")
        return connection

    def _json(self, method: str, path: str, body=None, timeout: float | None = None) -> dict:
        connection = self._connect(timeout)
        try:
            data = json.dumps(body).encode("utf-8") if body is not None else None
            headers = {"Accept-Encoding": "gzip"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            connection.request(method, f"{PREFIX}/{path}", body=data, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            if response.getheader("Content-Encoding") == "gzip":
                import gzip
                raw = gzip.decompress(raw)
            status = response.status
        except (OSError, ssl.SSLError, http.client.HTTPException) as error:
            raise _unreachable(error) from None
        finally:
            connection.close()
        try:
            answer = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            answer = {}
        if not isinstance(answer, dict):
            answer = {}
        if status == 403:
            raise HomeError(NOT_KNOWN)
        if status >= 400:
            answer.setdefault("error", str(status))
            answer["status"] = status
            raise RequestError(answer)
        return answer

    def hello(self) -> dict:
        answer = self._json("GET", "hello")
        if answer.get("protocol") != PROTOCOL:
            raise HomeError("The Home Library's LuxTunes is a different version. Update "
                            "LuxTunes on both computers.")
        return answer

    def library(self, since_version: str = "") -> dict:
        return self._json("GET", f"library?since={since_version}", timeout=120)

    def changes(self, after: int) -> dict:
        return self._json("GET", f"changes?since={int(after)}")

    def details(self, items: list[str]) -> dict:
        found = {}
        for start in range(0, len(items), MAX_DETAILS):
            found.update(self._json("POST", "details",
                                    {"items": items[start:start + MAX_DETAILS]}).get("items", {}))
        return found

    def artwork(self, item: str) -> list[bytes]:
        images = self._json("GET", f"artwork/{item}", timeout=120).get("images") or []
        return [i for i in (_unb64(x) for x in images) if i is not None]

    def match(self, songs: list[dict]) -> dict:
        return self._json("POST", "match", {"songs": songs}, timeout=3600).get("found", {})

    def edit(self, item: str, values: dict, artworks: list[bytes] | None = None) -> None:
        body = {"id": item, "fields": values}
        if artworks is not None:
            body["artwork"] = [_b64(a) for a in artworks]
        self._json("POST", "edit", body, timeout=120)

    def delete(self, item: str) -> None:
        self._json("POST", "delete", {"id": item}, timeout=120)

    def merge(self, old: str, new: str) -> None:
        """Ask the Home Library to merge a damaged item into the one this
        computer's song is linked to (merge_pair)."""
        self._json("POST", "merge", {"old": old, "new": new}, timeout=300)

    def delete_list(self, kind: str, pid: str) -> None:
        """kind: "playlist" or "mix"."""
        self._json("POST", "delete", {kind: pid}, timeout=120)

    def send_lists(self, payload: dict) -> dict:
        return self._json("POST", "lists", payload, timeout=300)

    def damaged(self) -> list[str]:
        """The Home Library's items whose files are damaged ([] from a Home
        Library that does not say)."""
        try:
            items = self._json("GET", "damaged").get("items") or []
        except RequestError as error:
            if error.answer.get("status") == 404:
                return []
            raise
        return [i.upper() for i in items if isinstance(i, str) and _ITEM.match(i)]

    def send_song(self, path: str, info: dict, progress=None, stop=None,
                  replace: str | None = None, new: bool = False) -> str:
        """Send a song's file (info: its item id and details). Returns its
        item id on the Home Library (another one, if it had the song already).
        replace: an item whose file is damaged, which this file takes the
        place of. new: it is not any item there (sent even if one looks like it)."""
        size = os.path.getsize(path)
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                if stop is not None and stop.is_set():
                    raise HomeError("Stopped.")
                digest.update(block)
        offer = dict(info, extension=Path(path).suffix.lower(), size=size,
                     sha256=digest.hexdigest())
        if replace:
            offer["replace"] = replace
        if new:
            offer["new"] = True
        answer = self._json("POST", "songs", offer, timeout=1800)
        if answer.get("exists"):
            return answer["exists"]
        token = answer.get("upload")
        if not isinstance(token, str) or not _TOKEN.match(token):
            raise HomeError("The Home Library answered in a way LuxTunes does not understand.")
        connection = self._connect(timeout=300)
        try:
            with open(path, "rb") as handle:
                connection.request("PUT", f"{PREFIX}/upload/{token}",
                                   body=_Counting(handle, progress, stop),
                                   headers={"Content-Length": str(size),
                                            "Content-Type": "application/octet-stream"})
            response = connection.getresponse()
            raw = response.read()
            status = response.status
        except (OSError, ssl.SSLError, http.client.HTTPException) as error:
            if isinstance(error, HomeError):
                raise
            raise _unreachable(error) from None
        finally:
            connection.close()
        try:
            answer = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            answer = {}
        if status != 200 or not isinstance(answer, dict) or not answer.get("id"):
            answer = answer if isinstance(answer, dict) else {}
            answer.setdefault("error", str(status))
            answer["status"] = status
            raise RequestError(answer)
        return answer["id"]

    def download(self, item: str, folder: Path, progress=None, stop=None) -> Path:
        """Copy an item's file into folder (as "<item><extension>"). Returns
        where it is."""
        connection = self._connect(timeout=120)
        partial = None
        try:
            connection.request("GET", f"{PREFIX}/media/{item}")
            response = connection.getresponse()
            if response.status != 200:
                response.read()
                raise RequestError({"error": "missing" if response.status == 404 else
                                    str(response.status), "status": response.status})
            extension = (response.getheader("X-Extension") or "").lower()
            if not _EXTENSION.match(extension):
                extension = ".bin"
            length = int(response.getheader("Content-Length") or 0)
            folder.mkdir(parents=True, exist_ok=True)
            partial = folder / f"{item}{extension}.part"
            done = 0
            with open(partial, "wb") as out:
                while True:
                    if stop is not None and stop.is_set():
                        raise HomeError("Stopped.")
                    block = response.read(CHUNK)
                    if not block:
                        break
                    out.write(block)
                    done += len(block)
                    if progress is not None:
                        progress(done, length)
            if length and done != length:
                raise HomeError("The copy stopped before the end. Try again.")
            final = folder / f"{item}{extension}"
            os.replace(partial, final)
            partial = None
            return final
        except (OSError, ssl.SSLError, http.client.HTTPException) as error:
            if isinstance(error, HomeError):
                raise
            raise _unreachable(error) from None
        finally:
            connection.close()
            if partial is not None:
                _remove(partial)


class RequestError(HomeError):
    """The Home Library answered, but could not do what was asked."""

    def __init__(self, answer: dict):
        self.answer = answer
        status = answer.get("status")
        if status == 507:
            text = "The Home Library's drive does not have room for it."
        elif answer.get("error") == "missing":
            text = "The Home Library could not find that item's file."
        elif status == 404:
            text = "The Home Library does not have that item."
        elif answer.get("message"):
            text = f"The Home Library could not do it: {answer['message']}"
        else:
            text = f"The Home Library could not do it ({answer.get('error')})."
        super().__init__(text)


# ---- Linking, sending, and catching up (connected, window's thread) ---------------------------

def candidates(conn: sqlite3.Connection, only_unlinked: bool = True) -> list[dict]:
    """The songs here to look for on the Home Library (for linking)."""
    rows = conn.execute("SELECT id, persistent_id, location, name, artist, album_artist, album, "
                        "total_time, media_kind, audio_key, audio_key_stamp FROM tracks "
                        + ("WHERE home_id IS NULL" if only_unlinked else "")).fetchall()
    return [dict(r) for r in rows if r["media_kind"] not in LEFT_OUT]


def match_requests(songs: list[dict], keys: dict[int, str]) -> list[dict]:
    """What is sent to find these songs (by their track ids, as text)."""
    return [{"ref": str(s["id"]), "key": keys.get(s["id"]), "name": s.get("name"),
             "artist": s.get("artist"), "album_artist": s.get("album_artist"),
             "album": s.get("album"), "time": s.get("total_time")} for s in songs]


def link(conn: sqlite3.Connection, found: dict[int, str], unmatched: list[int], send: bool,
         keep: str, newest: int) -> None:
    """Link the songs found on the Home Library. keep: whose details count
    for the songs on both sides: "here" (sent there), "home" (taken from
    there), or "" (each keeps its own until they are edited). send: the
    songs not found are sent. newest: the Home Library's newest change (only
    changes after it are caught up on)."""
    from luxtunes.core.library import now_utc
    # One item for one song: a second song found to be the same item is sent
    # as a song of its own instead.
    seen, unique = set(), {}
    for track_id, pid in found.items():
        if pid.upper() in seen:
            unmatched = [*unmatched, track_id]
        else:
            seen.add(pid.upper())
            unique[track_id] = pid
    found = unique
    with conn:
        conn.executemany("UPDATE tracks SET home_id = ?, home_send = 0 WHERE id = ?",
                         [(pid, track_id) for track_id, pid in found.items()])
        if keep == "here":
            everything = json.dumps(sorted(set(SYNC_FIELDS) | {ARTWORK}))
            conn.executemany("UPDATE tracks SET home_pending = ? WHERE id = ?",
                             [(everything, track_id) for track_id in found])
        if send:
            conn.executemany("UPDATE tracks SET home_send = 1 WHERE id = ? AND home_id IS NULL",
                             [(track_id,) for track_id in unmatched])
    set_setting(conn, SINCE_SETTING, str(max(0, int(newest))))
    set_setting(conn, FULL_SETTING, "1" if keep == "home" else None)
    set_setting(conn, SEEN_ID_SETTING, str(conn.execute(
        "SELECT COALESCE(MAX(id), 0) FROM tracks").fetchone()[0]))
    set_setting(conn, LINKED_SETTING, now_utc())


def mark_new_songs(conn: sqlite3.Connection) -> int:
    """Songs added since the last look (and not from the Home Library) wait
    to be sent. Returns how many."""
    if not linked(conn):
        return 0
    try:
        seen = int(get_setting(conn, SEEN_ID_SETTING) or 0)
    except ValueError:
        seen = 0
    newest = conn.execute("SELECT COALESCE(MAX(id), 0) FROM tracks").fetchone()[0]
    if newest <= seen:
        return 0
    with conn:
        cursor = conn.execute(
            "UPDATE tracks SET home_send = 1 WHERE id > ? AND home_id IS NULL AND home_send = 0 "
            f"AND media_kind NOT IN ({','.join('?' * len(LEFT_OUT))})", (seen, *LEFT_OUT))
    set_setting(conn, SEEN_ID_SETTING, str(newest))
    return cursor.rowcount


def has_work(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM tracks WHERE home_send != 0 OR "
                        "(home_pending IS NOT NULL AND home_id IS NOT NULL) LIMIT 1"
                        ).fetchone() is not None


def plan(conn: sqlite3.Connection) -> dict:
    """What one sync does, read now (the sending happens on another thread):
    the edits to send, the songs to send, which song here each Home Library
    item is, and where to catch up from."""
    from luxtunes.core.paths import find_file
    edits, songs = [], []
    for row in conn.execute("SELECT * FROM tracks WHERE home_pending IS NOT NULL "
                            "AND home_id IS NOT NULL"):
        fields = set(_fields(row["home_pending"]))
        values = {f: row[f] for f in fields if f in SYNC_FIELDS and f in row.keys()}
        edits.append({"track_id": row["id"], "home_id": row["home_id"], "values": values,
                      "artwork": find_file(row["location"]) if ARTWORK in fields else None,
                      "name": row["name"]})
    for row in conn.execute("SELECT * FROM tracks WHERE home_send != 0 AND home_id IS NULL "
                            "ORDER BY id"):
        songs.append({"track_id": row["id"], "path": find_file(row["location"]),
                      "name": row["name"], "after": row["home_send"], "info": _offer(row)})
    linked_ids, here, own, links = {}, {}, {}, {}
    for row in conn.execute("SELECT * FROM tracks WHERE home_id IS NOT NULL"):
        item = row["home_id"].upper()
        links[item] = links.get(item, 0) + 1
        linked_ids[row["home_id"]] = row["id"]
        song = {"track_id": row["id"], "location": row["location"], "name": row["name"],
                "info": _offer(row), "linked_to": item}
        here[item] = song
        if row["persistent_id"].upper() != item:
            own[row["persistent_id"].upper()] = song
    # An item two songs here are linked to (a wrong match): neither is sent in
    # its place; one whose own id is a damaged item is linked to that instead.
    shared = {item for item, count in links.items() if count > 1}
    for item in shared:
        here.pop(item, None)
    # The song whose own id is a shared item: its details went there mixed with
    # the other song's (sent again in full once the other is unlinked).
    keepers = [r[0] for r in conn.execute("SELECT id, persistent_id, home_id FROM tracks "
                                          "WHERE home_id IS NOT NULL")
               if r[2].upper() in shared and r[1].upper() == r[2].upper()]
    return {"edits": edits, "songs": songs, "linked": linked_ids, "here": here, "own": own,
            "shared": shared, "keepers": keepers,
            "since": since(conn), "full": get_setting(conn, FULL_SETTING) == "1"}


def _offer(row) -> dict:
    """What a song is offered to the Home Library with (Client.send_song)."""
    return {"id": row["persistent_id"], "name": row["name"], "artist": row["artist"],
            "album_artist": row["album_artist"], "album": row["album"],
            "time": row["total_time"], "key": row["audio_key"] if row["audio_key"] != DAMAGED
            else None, "synced_lyrics": row["synced_lyrics"], "lyrics": row["lyrics"]}


def edit_sent(conn: sqlite3.Connection, track_id: int, values: dict, artwork: bool) -> None:
    """These details reached the Home Library: they no longer wait (unless
    edited again meanwhile)."""
    row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if row is None:
        return
    pending = set(_fields(row["home_pending"]))
    for key, value in values.items():
        if key in row.keys() and row[key] == value:
            pending.discard(key)
    if artwork:
        pending.discard(ARTWORK)
    with conn:
        conn.execute("UPDATE tracks SET home_pending = ? WHERE id = ?",
                     (json.dumps(sorted(pending)) if pending else None, track_id))


def song_sent(conn: sqlite3.Connection, track_id: int, home_id: str) -> int:
    """A song reached the Home Library. Returns what was asked of it once sent
    (2: delete it here)."""
    row = conn.execute("SELECT home_send FROM tracks WHERE id = ?", (track_id,)).fetchone()
    with conn:
        conn.execute("UPDATE tracks SET home_id = ?, home_send = 0, home_pending = NULL "
                     "WHERE id = ?", (home_id, track_id))
    return row[0] if row is not None else 0


def caught_up(conn: sqlite3.Connection, seq: int, full_done: bool) -> None:
    set_setting(conn, SINCE_SETTING, str(max(0, int(seq))))
    if full_done:
        set_setting(conn, FULL_SETTING, None)


def apply_pulled(conn: sqlite3.Connection, track_id: int, values: dict) -> dict:
    """Details from the Home Library for a song here: saved, except the ones
    edited here and not yet sent (those win: they are on their way). Returns
    the fields that changed (to write into the file and show)."""
    from luxtunes.core import library
    row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if row is None:
        return {}
    pending = set(_fields(row["home_pending"]))
    changes = _differences(row, {k: v for k, v in values.items() if k not in pending})
    if changes:
        changes = library.update_track_fields(conn, track_id, changes, from_home=True)
    _fill_length(conn, row, values)
    return changes


def _differences(row, values: dict) -> dict:
    """The details that differ from the library's (as the library would store them)."""
    changes = {}
    for key, value in clean_details(values).items():
        if key not in row.keys():
            continue
        current = row[key]
        if key == "compilation":
            current = int(bool(current))
        if (current or None) != (value or None) and current != value:
            changes[key] = value
    return changes


def _fill_length(conn: sqlite3.Connection, row, values: dict) -> None:
    """A song whose file gave no length here (some WAV files) takes the Home Library's."""
    length = values.get("total_time")
    if not row["total_time"] and isinstance(length, int) and length > 0:
        with conn:
            conn.execute("UPDATE tracks SET total_time = ? WHERE id = ?", (length, row["id"]))


def needs_details(conn: sqlite3.Connection) -> list[str]:
    """Songs copied from the Home Library before its details were saved with them
    (their name is still the item's id): their items, to read again."""
    return [r[0] for r in conn.execute(
        "SELECT home_id FROM tracks WHERE home_id IS NOT NULL AND "
        "(name IS NULL OR upper(name) = upper(home_id))")]


def unlink(conn: sqlite3.Connection, track_ids) -> None:
    """These songs are no longer on the Home Library: only here now."""
    with conn:
        conn.executemany("UPDATE tracks SET home_id = NULL, home_pending = NULL WHERE id = ?",
                         [(i,) for i in track_ids])


def copy_here(conn: sqlite3.Connection, path: Path, item: str, values: dict) -> int:
    """A file copied from the Home Library (at path): added to the library,
    filed in the media folder, and linked to its item. Returns the track id."""
    from luxtunes.core import add_files, library, organize
    root = organize.media_folder(conn)
    pid = item.upper() if conn.execute("SELECT 1 FROM tracks WHERE upper(persistent_id) = ?",
                                       (item.upper(),)).fetchone() is None else None
    from luxtunes.core import tag_sync
    track_id = add_files.add_file(conn, str(path), False, root, file_it=False,
                                  persistent_id=pid, details={"home_id": item})
    # The Home Library's details win over what the file says: its file may have
    # no tags at all (the details then only lived in its library). They go into
    # the copy's tags too, before it is filed under its name.
    row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    changes = _differences(row, values)
    if changes:
        library.update_track_fields(conn, track_id, changes, from_home=True)
        tag_sync.write_pending(conn, track_id)
    _fill_length(conn, row, values)
    track = library.load_track(conn, track_id)
    target = organize.target_path(root, track, str(path))
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), target)
    library.set_location(conn, track_id, str(target))
    return track_id


def computer_name() -> str:
    return (socket.gethostname() or "Computer").split(".")[0][:60]


# ---- Playlists, smart playlists, and saved Radio Mixes ------------------------------------------

def lists_payload(conn: sqlite3.Connection) -> dict:
    """This computer's playlists and saved mixes as the Home Library is sent
    them: songs by their Home Library items (songs not on it are left out),
    smart playlists by their rules, folders left out (their playlists are
    sent on their own)."""
    to_home = {r[0]: r[1] for r in conn.execute("SELECT id, home_id FROM tracks "
                                                "WHERE home_id IS NOT NULL")}
    playlists = []
    for row in conn.execute("SELECT id, persistent_id, name, is_smart, smart_info, "
                            "smart_criteria FROM playlists WHERE is_master = 0 AND is_folder = 0 "
                            "AND (distinguished_kind IS NULL OR distinguished_kind >= 200) "
                            "ORDER BY id").fetchall():
        entry = {"id": row["persistent_id"].upper(), "name": row["name"],
                 "smart": bool(row["is_smart"])}
        if row["is_smart"]:
            entry["info"] = _b64(row["smart_info"] or b"")
            entry["criteria"] = _b64(row["smart_criteria"] or b"")
        else:
            entry["items"] = [to_home[t[0]] for t in conn.execute(
                "SELECT track_id FROM playlist_items WHERE playlist_id = ? ORDER BY position",
                (row["id"],)) if t[0] in to_home]
        playlists.append(entry)
    pid_to_home = {r[0].upper(): r[1] for r in conn.execute(
        "SELECT persistent_id, home_id FROM tracks WHERE home_id IS NOT NULL")}
    mixes = []
    for row in conn.execute("SELECT * FROM radio_mixes ORDER BY id").fetchall():
        seed = pid_to_home.get((row["seed_persistent_id"] or "").upper())
        if seed is None:
            continue                                # its song is not on the Home Library
        entry = {"id": row["persistent_id"].upper(), "name": row["name"], "kind": row["kind"],
                 "seed": seed, "discover": bool(row["discover"])}
        try:
            state = json.loads(row["state"]) if row["state"] else None
        except ValueError:
            state = None
        if isinstance(state, dict):
            entry["title"] = state.get("title")
            entry["genres"] = state.get("genres") or []
            entry["tracks"] = [to_home[t] for t in state.get("tracks") or []
                               if isinstance(t, int) and t in to_home]
        mixes.append(entry)
    return {"playlists": playlists, "mixes": mixes}


def lists_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def lists_waiting(conn: sqlite3.Connection) -> dict | None:
    """The playlists and mixes to send, when they changed since they were last
    sent; else None."""
    if not linked(conn):
        return None
    payload = lists_payload(conn)
    return payload if lists_hash(payload) != get_setting(conn, LISTS_SENT_SETTING) else None


def lists_sent(conn: sqlite3.Connection, payload: dict) -> None:
    set_setting(conn, LISTS_SENT_SETTING, lists_hash(payload))


def _list_name(value) -> str | None:
    if not isinstance(value, str):
        return None
    text = "".join(c for c in value if c.isprintable()).strip()
    return text[:200] or None


def apply_lists(conn: sqlite3.Connection, computer: str, body: dict) -> dict:
    """A connected computer's playlists and mixes, on the Home Library: each is
    made or brought up to date (a playlist the Home Library already has with
    the same id is the same playlist), and the ones that computer sent before
    and no longer has are deleted. Returns {"playlists", "mixes", "deleted"}."""
    from luxtunes.core import library, radio, smart
    owners = _load(conn, LISTS_SETTING)
    track_of = {r[0].upper(): r[1] for r in conn.execute("SELECT persistent_id, id FROM tracks")}
    seen, made, deleted = set(), 0, 0
    for entry in body.get("playlists") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) \
                or not _ITEM.match(entry["id"]):
            continue
        name = _list_name(entry.get("name"))
        if name is None:
            continue
        pid = entry["id"].upper()
        smart_list = bool(entry.get("smart"))
        info = _unb64(entry.get("info")) if smart_list else None
        criteria = _unb64(entry.get("criteria")) if smart_list else None
        if smart_list and (info is None or criteria is None):
            continue
        row = conn.execute("SELECT id, is_folder, is_master, distinguished_kind FROM playlists "
                           "WHERE upper(persistent_id) = ?", (pid,)).fetchone()
        if row is not None and (row["is_folder"] or row["is_master"] or
                                (row["distinguished_kind"] or 200) < 200):
            continue                                 # (never a folder or a library section)
        with conn:
            if row is None:
                cursor = conn.execute(
                    "INSERT INTO playlists (persistent_id, name, is_smart, smart_info, "
                    "smart_criteria, position) VALUES (?, ?, ?, ?, ?, "
                    "(SELECT COALESCE(MAX(position) + 1, 0) FROM playlists))",
                    (pid, name, int(smart_list), info, criteria))
                playlist_id = cursor.lastrowid
            else:
                playlist_id = row["id"]
                conn.execute("UPDATE playlists SET name = ?, is_smart = ?, smart_info = ?, "
                             "smart_criteria = ? WHERE id = ?",
                             (name, int(smart_list), info, criteria, playlist_id))
            if not smart_list:
                items = [track_of[i.upper()] for i in entry.get("items") or []
                         if isinstance(i, str) and i.upper() in track_of]
                conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (playlist_id,))
                conn.executemany("INSERT INTO playlist_items (playlist_id, position, track_id) "
                                 "VALUES (?, ?, ?)",
                                 [(playlist_id, n, t) for n, t in enumerate(items)])
        if smart_list:
            try:
                smart.refresh(conn, playlist_id, force=True)
            except Exception:
                log.exception("Home Library: filling a smart playlist failed")
        owners[f"p:{pid}"] = computer
        seen.add(f"p:{pid}")
        made += 1
    mixes = 0
    for entry in body.get("mixes") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) \
                or not _ITEM.match(entry["id"]) or entry.get("kind") not in radio.KINDS:
            continue
        name = _list_name(entry.get("name"))
        seed = track_of.get(str(entry.get("seed") or "").upper())
        if name is None or seed is None:
            continue
        pid = entry["id"].upper()
        tracks = [track_of[i.upper()] for i in entry.get("tracks") or []
                  if isinstance(i, str) and i.upper() in track_of]
        state = json.dumps({"kind": entry["kind"], "seed": seed,
                            "title": str(entry.get("title") or name),
                            "genres": [g for g in entry.get("genres") or [] if isinstance(g, str)],
                            "tracks": tracks, "discover": bool(entry.get("discover")),
                            "mix": pid})
        seed_pid = conn.execute("SELECT persistent_id FROM tracks WHERE id = ?",
                                (seed,)).fetchone()[0]
        row = conn.execute("SELECT id FROM radio_mixes WHERE upper(persistent_id) = ?",
                           (pid,)).fetchone()
        if row is None:
            radio.add_mix(conn, entry["kind"], seed_pid, name, bool(entry.get("discover")),
                          persistent_id=pid, state=state)
        else:
            with conn:
                conn.execute("UPDATE radio_mixes SET name = ?, kind = ?, seed_persistent_id = ?, "
                             "discover = ?, state = ?, date_modified = ? WHERE id = ?",
                             (name, entry["kind"], seed_pid, int(bool(entry.get("discover"))),
                              state, library.now_utc(), row[0]))
        owners[f"m:{pid}"] = computer
        seen.add(f"m:{pid}")
        mixes += 1
    for key in [k for k, owner in owners.items() if owner == computer and k not in seen]:
        kind, pid = key.split(":", 1)
        if kind == "p":
            row = conn.execute("SELECT id FROM playlists WHERE upper(persistent_id) = ?",
                               (pid,)).fetchone()
            if row is not None:
                library.delete_playlist(conn, row[0])
        else:
            row = conn.execute("SELECT id FROM radio_mixes WHERE upper(persistent_id) = ?",
                               (pid,)).fetchone()
            if row is not None:
                radio.delete_mix(conn, row[0])
        owners.pop(key, None)
        deleted += 1
    set_setting(conn, LISTS_SETTING, json.dumps(owners) if owners else None)
    return {"playlists": made, "mixes": mixes, "deleted": deleted}


def artworks_here(conn: sqlite3.Connection, track_id: int) -> list[bytes] | None:
    """The pictures in a song's file here (None when its file cannot be read)."""
    from luxtunes.core.paths import find_file
    row = conn.execute("SELECT location FROM tracks WHERE id = ?", (track_id,)).fetchone()
    path = find_file(row[0]) if row is not None else None
    return _artworks_of(path) if path else None


# ---- Copying a playlist or mix from the Home Library (connected, window's thread) ------------

def local_tracks_for(conn: sqlite3.Connection, items: list[str]) -> list[int]:
    """The songs here that are these Home Library items, in order (items not
    here are left out). Only a song linked to an item is that item: a song
    here can have the same id as another item there (both libraries were
    made from one, say)."""
    found = {}
    for track_id, home_id in conn.execute("SELECT id, home_id FROM tracks "
                                          "WHERE home_id IS NOT NULL"):
        found.setdefault(home_id.upper(), track_id)
    return [found[i.upper()] for i in items if isinstance(i, str) and i.upper() in found]


def copy_playlist_here(conn: sqlite3.Connection, entry: dict) -> int:
    """A Home Library playlist (as browse_snapshot gives it) made here, with the
    same id when it is free: its songs here, or a smart playlist's rules (it
    fills itself from the songs here). Returns its id here."""
    from luxtunes.core import library, smart
    from luxtunes.core.db import new_persistent_id
    pid = str(entry.get("id") or "").upper()
    if not _ITEM.match(pid) or conn.execute("SELECT 1 FROM playlists WHERE upper(persistent_id) "
                                            "= ?", (pid,)).fetchone():
        pid = new_persistent_id()
    is_smart = bool(entry.get("smart"))
    info = _unb64(entry.get("info")) if is_smart else None
    criteria = _unb64(entry.get("criteria")) if is_smart else None
    with conn:
        cursor = conn.execute(
            "INSERT INTO playlists (persistent_id, name, is_smart, smart_info, smart_criteria, "
            "position) VALUES (?, ?, ?, ?, ?, (SELECT COALESCE(MAX(position) + 1, 0) FROM playlists))",
            (pid, _list_name(entry.get("name")) or "Playlist", int(is_smart and info is not None),
             info, criteria))
    playlist_id = cursor.lastrowid
    if is_smart and info is not None:
        smart.refresh(conn, playlist_id, force=True)
    else:
        library.add_to_playlist(conn, playlist_id, local_tracks_for(conn, entry.get("items") or []))
    return playlist_id


def copy_mix_here(conn: sqlite3.Connection, entry: dict) -> int | None:
    """A Home Library saved mix made here (its song must be here). Returns its
    id here, or None."""
    from luxtunes.core import radio
    seed = local_tracks_for(conn, [entry.get("seed")])
    if not seed or entry.get("kind") not in radio.KINDS:
        return None
    pid = str(entry.get("id") or "").upper()
    state = json.dumps({"kind": entry["kind"], "seed": seed[0],
                        "title": str(entry.get("title") or entry.get("name") or ""),
                        "genres": [g for g in entry.get("genres") or [] if isinstance(g, str)],
                        "tracks": local_tracks_for(conn, entry.get("tracks") or []),
                        "discover": bool(entry.get("discover")), "mix": pid or None})
    seed_pid = conn.execute("SELECT persistent_id FROM tracks WHERE id = ?", (seed[0],)).fetchone()[0]
    return radio.add_mix(conn, entry["kind"], seed_pid, _list_name(entry.get("name")) or "Radio Mix",
                         bool(entry.get("discover")), persistent_id=pid or None, state=state)
