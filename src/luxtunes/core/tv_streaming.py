"""TV streaming: the LuxTunes TV app plays this computer's library over the
home network. The protocol is described in docs/tv-streaming-protocol.md.

Only TVs can stream. A TV pairs once with a one-time code (PairingServer);
then the streaming server (StreamServer) answers that TV alone, over TLS 1.3
with a certificate on each side, each side pinning the other's. Phones are
never accepted here: paired TVs are kept apart from the phones paired for
Wi-Fi sync, a certificate that belongs to a paired phone cannot be paired as
a TV, and the phone app has no streaming code at all.

Pairing (PairingServer, open only while Pair a TV… is, and at most until its
code expires or is used):
  1. The computer shows its address and a one-time code: 10 characters of
     Crockford's Base32 alphabet (50 bits), valid for CODE_TIME seconds.
  2. The TV connects over TLS 1.3 (without a certificate of its own on this
     port), sends its certificate and a random nonce (start), and gets the
     computer's nonce, a salt and the number of PBKDF2 rounds. Nothing about
     the computer is sent before the TV has proved it has the code: its name
     comes with the computer's own proof (finish).
  3. Both sides derive K = PBKDF2-HMAC-SHA256(code, salt, ROUNDS) and HMAC
     the transcript T (a label, both certificates' fingerprints, both nonces).
     The TV sends its proof first (finish); only if it is right does the
     computer answer with its own. Someone in between cannot pass the
     pairing on: the fingerprints of the certificates actually used are in T.
  4. Wrong tries count against the code, wherever they come from: after
     MAX_TRIES the code is cancelled. One pairing is in progress at a time.

Streaming (StreamServer, while TV Streaming is on and a TV is paired, only on
the network where a TV was paired): plain HTTP/1.1 requests inside the TLS
connection, for the library (JSON), artwork, media files (by item id, with
Range), and the TV's plays, skips, places, and ratings (events), which the
window applies on its own thread.

Limits on everything that comes in: the address must be on a local network,
a TV must show a paired certificate, request bodies have a size limit, idle
connections are closed, and only so many connections are served at once.
Files are found by item id in the library, never by a path the TV sends.
No Qt in here.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import socket
import socketserver
import sqlite3
import ssl
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler

from luxtunes.core.db import get_setting, set_setting

log = logging.getLogger(__name__)

PROTOCOL = 1
PORT = 52790                       # streaming; pairing is on the port after it
PORT_SETTING = "tv.port"
TVS_SETTING = "tv.devices"         # {tv id: {"name", "fingerprint", "cert", "network", "paired"}}
SEEN_SETTING = "tv.seen_events"    # event ids already applied (the newest MAX_SEEN)
MAX_SEEN = 4000
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"     # Crockford's Base32
CODE_LENGTH = 10
CODE_TIME = 5 * 60                 # seconds a code lasts
MAX_TRIES = 5                      # wrong proofs before a code is cancelled
ROUNDS = 100_000                   # PBKDF2 rounds
LABEL = b"luxtunes-tv-pair-1"
IDLE = 60                          # seconds a connection may sit unused
HANDSHAKE_TIME = 15
MAX_CONNECTIONS = 16               # served at once (more are closed)
MAX_PAIRING_BODY = 16 * 1024
MAX_EVENTS_BODY = 1024 * 1024
MAX_EVENTS = 500
MAX_LOG_BODY = 2 * 1024 * 1024
MAX_LOG_CHARACTERS = 1_000_000      # a TV's log: kept as "TV log - <name>.txt" (Report a Problem)
ART_SIZES = (64, 2048)
CHUNK = 256 * 1024
# A TV's player closes a download whenever it seeks, skips, or has read enough
# ahead; writing to it then fails with one of these, which is not a fault.
HUNG_UP = (ConnectionError, ssl.SSLEOFError, ssl.SSLZeroReturnError, TimeoutError)
_TV_ID = re.compile(r"^[0-9a-f]{32}$")
_PLAYLIST_ID = re.compile(r"^[0-9A-Fa-f]{16}$")

MEDIA_TYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".m4b": "audio/mp4",
               ".m4p": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac",
               ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
               ".wav": "audio/wav", ".aif": "audio/aiff", ".aiff": "audio/aiff",
               ".wma": "audio/x-ms-wma", ".mp4": "video/mp4", ".m4v": "video/mp4",
               ".mov": "video/quicktime", ".mkv": "video/x-matroska", ".webm": "video/webm",
               ".avi": "video/x-msvideo"}


class TvError(OSError):
    """Why TV streaming cannot start, in words for the person using LuxTunes."""


# ---- Paired TVs (kept in the library's settings) -------------------------------------------

def tvs(conn: sqlite3.Connection) -> dict:
    try:
        data = json.loads(get_setting(conn, TVS_SETTING) or "{}")
    except ValueError:
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("fingerprint")} \
        if isinstance(data, dict) else {}


def add_tv(conn: sqlite3.Connection, tv: dict) -> None:
    data = tvs(conn)
    data[tv["id"]] = {k: tv[k] for k in ("name", "fingerprint", "cert", "network", "paired")}
    set_setting(conn, TVS_SETTING, json.dumps(data))


def forget_tv(conn: sqlite3.Connection, tv_id: str) -> None:
    data = tvs(conn)
    data.pop(tv_id, None)
    set_setting(conn, TVS_SETTING, json.dumps(data) if data else None)


def networks(conn: sqlite3.Connection) -> set[str]:
    return {tv["network"] for tv in tvs(conn).values() if tv.get("network")}


def port(conn: sqlite3.Connection) -> int:
    try:
        value = int(get_setting(conn, PORT_SETTING) or PORT)
    except ValueError:
        value = PORT
    return value if 1024 <= value <= 65534 else PORT


def seen_events(conn: sqlite3.Connection) -> list[str]:
    try:
        data = json.loads(get_setting(conn, SEEN_SETTING) or "[]")
    except ValueError:
        return []
    return [e for e in data if isinstance(e, str)] if isinstance(data, list) else []


def computer_name() -> str:
    """The name the TV shows for this computer."""
    return (socket.gethostname() or "Computer").split(".")[0][:60]


# ---- The one-time code and the proofs -------------------------------------------------------

def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def show_code(code: str) -> str:
    """"7K3QDXM92A" -> "7K3QD-XM92A"."""
    return f"{code[:5]}-{code[5:]}"


def normalize_code(text: str) -> str | None:
    """What was typed, as the code: upper case, without spaces and dashes, O as
    0, I and L as 1. None if that is not CODE_LENGTH characters of ALPHABET."""
    code = re.sub(r"[\s-]", "", text or "").upper().replace("O", "0").replace("I", "1") \
        .replace("L", "1")
    return code if len(code) == CODE_LENGTH and all(c in ALPHABET for c in code) else None


def pairing_key(code: str, salt: bytes, rounds: int = ROUNDS) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", code.encode("ascii"), salt, rounds, 32)


def transcript(fp_computer: str, fp_tv: str, nonce_tv: bytes, nonce_computer: bytes,
               label: bytes = LABEL) -> bytes:
    return label + fp_computer.encode("ascii") + fp_tv.encode("ascii") + nonce_tv + \
        nonce_computer


def proof(key: bytes, side: str, text: bytes) -> bytes:
    """side: "tv" or "computer" (for the Home Library: "client" or "home")."""
    return hmac.new(key, side.encode("ascii") + text, hashlib.sha256).digest()


def fingerprint_der(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text, length: int) -> bytes | None:
    if not isinstance(text, str) or len(text) > 4 * length:
        return None
    try:
        data = base64.b64decode(text, validate=True)
    except ValueError:
        return None
    return data if len(data) == length else None


def clean_name(name, default: str = "TV") -> str:
    """A TV's name as it may be shown: no control characters, at most 60 characters."""
    text = "".join(c for c in str(name or "") if c.isprintable()).strip()
    return text[:60] or default


# ---- HTTP over TLS: the parts both servers share ---------------------------------------------

class _TlsServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    """A threaded TCP server whose connections become TLS 1.3 in their own
    thread (a slow client never holds up the others), local addresses only,
    and only so many at once."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 16

    def __init__(self, address: tuple[str, int], handler, context_maker,
                 name: str = "TV streaming"):
        self.context_maker = context_maker
        self.name = name
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        try:
            super().__init__(address, handler)
        except OSError as error:
            raise TvError(f"LuxTunes could not listen on {address[0]}, port {address[1]} "
                          f"({error.strerror or error}). Another program may be using that "
                          "port.") from None

    def verify_request(self, request, client_address) -> bool:
        from luxtunes.core.android.wifi import is_local
        if not is_local(client_address[0]):
            return False
        return self.slots.acquire(blocking=False)

    def process_request(self, request, client_address):
        thread = threading.Thread(target=self._serve, args=(request, client_address),
                                  daemon=True, name=self.name)
        thread.start()

    def _serve(self, request, client_address):
        try:
            request.settimeout(HANDSHAKE_TIME)
            secure = self.context_maker().wrap_socket(request, server_side=True)
        except (OSError, ssl.SSLError) as error:
            log.info("%s: turned away %s (%s)", self.name, client_address[0], error)
            self._close(request)
            self.slots.release()
            return
        try:
            secure.settimeout(IDLE)
            self.RequestHandlerClass(secure, client_address, self)
        except HUNG_UP as error:
            log.debug("%s: %s closed the connection (%s)", self.name, client_address[0],
                      type(error).__name__)
        except Exception:
            log.exception("%s: a connection from %s failed", self.name, client_address[0])
        finally:
            self._close(secure)
            self.slots.release()

    @staticmethod
    def _close(sock):
        try:
            sock.close()
        except OSError:
            pass


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LuxTunes"
    sys_version = ""

    def log_message(self, format, *args):            # (requests are not logged one by one)
        pass

    def send_json(self, status: int, body: dict) -> None:
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
        if len(data) > 4096 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            data = gzip.compress(data, 6)
            encoding = "gzip"
        else:
            encoding = None
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if encoding:
            self.send_header("Content-Encoding", encoding)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def read_json(self, limit: int) -> dict | None:
        """The request's JSON body, or None (after answering) if it is unusable."""
        try:
            length = int(self.headers.get("Content-Length") or "-1")
        except ValueError:
            length = -1
        if length < 0 or length > limit:
            self.send_json(413, {"error": "too large"})
            self.close_connection = True
            return None
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            body = None
        if not isinstance(body, dict):
            self.send_json(400, {"error": "unreadable"})
            return None
        return body


# ---- Pairing ------------------------------------------------------------------------------

class PairingSession:
    """One code, from Pair a TV… until it is used, cancelled, or expires.
    phone_fingerprints: the certificates of phones paired for Wi-Fi sync (never
    accepted as a TV). on_paired(tv) is called on the server's thread.
    The Home Library pairs computers the same way, with its own label and
    names for the two sides (peer: the one pairing, own: this computer)."""

    def __init__(self, fp_computer: str, phone_fingerprints=(), on_paired=None,
                 code: str | None = None, rounds: int = ROUNDS, now: float | None = None,
                 label: bytes = LABEL, peer: str = "tv", own: str = "computer",
                 default_name: str = "TV", refusal: str = "not a tv"):
        self.label, self.peer, self.own = label, peer, own
        self.default_name, self.refusal = default_name, refusal
        self.code = code or new_code()
        self.salt = os.urandom(16)
        self.rounds = rounds
        self.fp_computer = fp_computer
        self.phone_fingerprints = set(phone_fingerprints)
        self.on_paired = on_paired
        self.expires = (time.time() if now is None else now) + CODE_TIME
        self.tries_left = MAX_TRIES
        self.done = False                    # used, or cancelled
        self.paired: dict | None = None
        self.pending: dict | None = None     # the one pairing in progress
        self.lock = threading.Lock()
        self._key = None

    def open(self, now: float | None = None) -> bool:
        return not self.done and (time.time() if now is None else now) < self.expires

    def key(self) -> bytes:
        if self._key is None:
            self._key = pairing_key(self.code, self.salt, self.rounds)
        return self._key

    def start(self, body: dict, now: float | None = None) -> tuple[int, dict]:
        """The TV's first request: (HTTP status, answer)."""
        from luxtunes.core.android import wifi
        with self.lock:
            if not self.open(now):
                return 409, {"error": "not pairing"}
            if body.get("protocol") != PROTOCOL:
                return 400, {"error": "protocol", "protocol": PROTOCOL}
            tv = body.get(self.peer) if isinstance(body.get(self.peer), dict) else {}
            tv_id = tv.get("id")
            nonce = _unb64(body.get("nonce"), 16)
            pem = body.get("certificate")
            if not isinstance(tv_id, str) or not _TV_ID.match(tv_id) or nonce is None \
                    or not isinstance(pem, str) or len(pem) > 8192:
                return 400, {"error": "unreadable"}
            try:
                fp_tv = wifi.fingerprint(pem)
            except (ValueError, TypeError, wifi.WifiError):
                return 400, {"error": "certificate"}
            if fp_tv in self.phone_fingerprints or fp_tv == self.fp_computer:
                return 403, {"error": self.refusal}
            pairing = os.urandom(16)
            nonce_computer = os.urandom(16)
            self.pending = {"pairing": pairing, "id": tv_id,
                            "name": clean_name(tv.get("name"), self.default_name),
                            "cert": pem, "fingerprint": fp_tv, "nonce_tv": nonce,
                            "nonce_computer": nonce_computer}
            return 200, {"pairing": _b64(pairing),
                         "nonce": _b64(nonce_computer), "salt": _b64(self.salt),
                         "iterations": self.rounds}

    def finish(self, body: dict, now: float | None = None) -> tuple[int, dict]:
        """The TV's proof: (HTTP status, answer)."""
        with self.lock:
            pending = self.pending
            pairing = _unb64(body.get("pairing"), 16)
            if not self.open(now) or pending is None or pairing is None or \
                    not hmac.compare_digest(pairing, pending["pairing"]):
                if self.done and self.tries_left == 0:
                    return 403, {"error": "cancelled"}
                return 410, {"error": "expired"}
            given = _unb64(body.get("proof"), 32)
            text = transcript(self.fp_computer, pending["fingerprint"], pending["nonce_tv"],
                              pending["nonce_computer"], self.label)
            if given is None or not hmac.compare_digest(given,
                                                        proof(self.key(), self.peer, text)):
                self.tries_left -= 1
                if self.tries_left <= 0:
                    self.done = True
                    self.pending = None
                    log.info("Pairing: the code was cancelled after %d wrong tries", MAX_TRIES)
                    return 403, {"error": "cancelled"}
                return 403, {"error": "code", "tries_left": self.tries_left}
            self.done = True
            self.pending = None
            self.paired = {"id": pending["id"], "name": pending["name"],
                           "cert": pending["cert"], "fingerprint": pending["fingerprint"]}
            answer = {"proof": _b64(proof(self.key(), self.own, text)),
                      "computer": computer_name()}
        log.info("Pairing: paired “%s”", self.paired["name"])
        if self.on_paired is not None:
            self.on_paired(dict(self.paired))
        return 200, answer


class _PairingHandler(_Handler):
    def do_POST(self):
        session: PairingSession = self.server.session
        path = self.path.split("?", 1)[0]
        prefix = self.server.prefix
        if path not in (f"{prefix}/pair/start", f"{prefix}/pair/finish"):
            self.send_json(404, {"error": "unknown"})
            return
        body = self.read_json(MAX_PAIRING_BODY)
        if body is None:
            return
        if path.endswith("/start"):
            status, answer = session.start(body)
        else:
            status, answer = session.finish(body)
            if status == 200:
                answer["port"] = self.server.stream_port
        self.send_json(status, answer)
        if session.done:
            self.close_connection = True
            threading.Thread(target=self.server.stop_soon, daemon=True).start()


class PairingServer:
    """Listens for one TV to pair, until the code is used, cancelled, or
    expires, or stop() (Pair a TV… closed). prefix and name: the paths and
    the name (in the log) of what is paired ("/home/v1" for the Home Library)."""

    def __init__(self, session: PairingSession, address: str, stream_port: int,
                 identity_files=None, prefix: str = "/tv/v1", name: str = "TV pairing"):
        from luxtunes.core.android import wifi
        self.session = session
        cert_file, key_file, _ = identity_files or wifi.identity()
        self.address, self.port = address, stream_port + 1

        def context():
            made = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            made.minimum_version = ssl.TLSVersion.TLSv1_3
            made.load_cert_chain(cert_file, key_file)
            made.verify_mode = ssl.CERT_NONE          # (the proofs check who is who)
            return made
        self.name = name
        self.server = _TlsServer((address, self.port), _PairingHandler, context, name)
        self.server.prefix = prefix
        self.server.session = session
        self.server.stream_port = stream_port
        self.server.stop_soon = self._stop_soon
        self._stopped = threading.Event()
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.5},
                         daemon=True, name=name).start()
        threading.Thread(target=self._expire, daemon=True, name=f"{name} timer").start()
        log.info("%s: listening on %s port %d", name, address, self.port)

    def _expire(self):
        while not self._stopped.wait(1.0):
            if not self.session.open():
                self.stop()

    def _stop_soon(self):
        time.sleep(0.5)                       # (the answer goes out first)
        self.stop()

    def stop(self):
        if self._stopped.is_set():
            return
        self._stopped.set()
        self.server.shutdown()
        self.server.server_close()
        log.info("%s: stopped listening", self.name)


# ---- What the TV is sent -------------------------------------------------------------------

def _read_only(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def library_snapshot(conn: sqlite3.Connection) -> dict:
    """The library as the TV is sent it (without the version): items (no file
    paths; a podcast episode with sponsor segments also has "sponsor_segments",
    [[start ms, end ms], ...], from core/podcast_skips.py), playlists with their
    items in order, and playlist folders. The
    hidden Library list and the library sections of an imported library
    (distinguished_kind below 200: Music, Movies, TV Shows...) are left out;
    imported default smart playlists (200 and up) are ordinary playlists."""
    from luxtunes.core.android.sync import TRACK_COLUMNS
    existing = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
    columns = [c for c in TRACK_COLUMNS if c in existing]
    has_art = "artwork_count" in existing
    segments: dict[int, list] = {}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' "
                    "AND name = 'podcast_skips'").fetchone():
        for track_id, start, end in conn.execute(
                "SELECT track_id, start_ms, end_ms FROM podcast_skips ORDER BY track_id, start_ms"):
            segments.setdefault(track_id, []).append([start, end])
    items = []
    for row in conn.execute("SELECT * FROM tracks ORDER BY id"):
        item = {"id": row["persistent_id"]}
        item.update({c: row[c] for c in columns})
        item["artwork"] = (row["artwork_count"] != 0) if has_art else True
        if row["id"] in segments and row["media_kind"] == "podcast":
            item["sponsor_segments"] = segments[row["id"]]
        items.append(item)
    rows = conn.execute("SELECT id, persistent_id, name, is_smart, is_folder, "
                        "parent_persistent_id FROM playlists WHERE is_master = 0 "
                        "AND (distinguished_kind IS NULL OR distinguished_kind >= 200) "
                        "ORDER BY name COLLATE NOCASE").fetchall()
    folder_ids = {r["persistent_id"] for r in rows if r["is_folder"]}
    folders = [{"id": r["persistent_id"], "name": r["name"],
                "parent": r["parent_persistent_id"] if r["parent_persistent_id"] in folder_ids
                else None} for r in rows if r["is_folder"]]
    persistent = {r[0]: r[1] for r in conn.execute("SELECT id, persistent_id FROM tracks")}
    playlists = []
    for r in rows:
        if r["is_folder"]:
            continue
        members = [persistent[t[0]] for t in conn.execute(
            "SELECT track_id FROM playlist_items WHERE playlist_id = ? ORDER BY position",
            (r["id"],)) if t[0] in persistent]
        playlists.append({"id": r["persistent_id"], "name": r["name"],
                          "smart": bool(r["is_smart"]),
                          "folder": r["parent_persistent_id"]
                          if r["parent_persistent_id"] in folder_ids else None,
                          "items": members})
    return {"items": items, "playlists": playlists, "folders": folders}


def snapshot_version(snapshot: dict) -> str:
    data = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:24]


def parse_range(header: str | None, size: int) -> tuple[int, int] | None | bool:
    """The byte range asked for, as (first, last) inclusive; None for the whole
    file (no Range); False if it cannot be served (answer 416)."""
    if not header:
        return None
    match = re.fullmatch(r"\s*bytes=(\d*)-(\d*)\s*", header)
    if not match or (not match.group(1) and not match.group(2)):
        return False if header.strip().startswith("bytes=") else None
    if not match.group(1):                         # the last n bytes
        count = int(match.group(2))
        if count == 0 or size == 0:
            return False
        return max(0, size - count), size - 1
    first = int(match.group(1))
    last = int(match.group(2)) if match.group(2) else size - 1
    if first >= size or last < first:
        return False
    return first, min(last, size - 1)


def default_art(path: str, size: int) -> tuple[bytes, str] | None:
    """The file's own artwork, as it is (size is only a hint here)."""
    from luxtunes.core.artwork import read_embedded_artwork
    data = read_embedded_artwork(path)
    if not data:
        return None
    return data, "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"


EVENT_TYPES = ("play", "skip", "position", "rating")
PLAYLIST_EVENTS = ("playlist_create", "playlist_add", "playlist_rename", "playlist_delete",
                   "playlist_remove")
FEATURES = ("playlists", "playlist_edits", "log")   # listed by hello: what the TV may send
MAX_PLAYLIST_NAME = 100
MAX_PLAYLIST_ITEMS = 20_000


def parse_time(text) -> str | None:
    """An event's time as stored ("2026-12-05T20:15:00Z"); None if unusable.
    A time in the future counts as now."""
    if not isinstance(text, str) or len(text) > 40:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    return min(when, now).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _item_id(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 64


def playlist_name(value) -> str | None:
    """A playlist name from the TV: no control characters, 1 to 100
    characters once trimmed; None if unusable."""
    if not isinstance(value, str):
        return None
    text = "".join(c for c in value if c.isprintable()).strip()
    return text if 0 < len(text) <= MAX_PLAYLIST_NAME else None


def _check_playlist_event(event: dict, kind: str) -> dict | None:
    """The parts of a playlist event that can be checked without the library:
    the playlist id (16 hex digits), a name, items, or a place."""
    playlist = event.get("playlist")
    if not isinstance(playlist, str) or not _PLAYLIST_ID.match(playlist):
        return None
    checked = {"playlist": playlist.upper()}
    if kind in ("playlist_create", "playlist_rename"):
        name = playlist_name(event.get("name"))
        if name is None:
            return None
        checked["name"] = name
    if kind in ("playlist_create", "playlist_add"):
        items = event.get("items", [] if kind == "playlist_create" else None)
        if not isinstance(items, list) or len(items) > MAX_PLAYLIST_ITEMS \
                or not all(_item_id(i) for i in items):
            return None
        checked["items"] = list(items)
    if kind == "playlist_remove":
        position, item = event.get("position"), event.get("item")
        if not isinstance(position, int) or isinstance(position, bool) or position < 0 \
                or not _item_id(item):
            return None
        checked.update(position=position, item=item)
    return checked


def check_event(event) -> dict | None:
    """One event from the TV, checked; None if it cannot be used. A playlist
    event is checked here for its form only; whether its playlist can be
    changed is decided when it is applied (apply_events)."""
    if not isinstance(event, dict):
        return None
    kind, item, key = event.get("type"), event.get("id"), event.get("event")
    when = parse_time(event.get("at"))
    if _unb64(key, 16) is None or when is None:
        return None
    if kind in PLAYLIST_EVENTS:
        checked = _check_playlist_event(event, kind)
        if checked is not None:
            checked.update(type=kind, event=key, at=when)
        return checked
    if kind not in EVENT_TYPES or not _item_id(item):
        return None
    checked = {"type": kind, "id": item, "event": key, "at": when}
    if kind == "position":
        ms = event.get("ms")
        if not isinstance(ms, int) or isinstance(ms, bool) or not 0 <= ms <= 7 * 24 * 3600_000:
            return None
        checked["ms"] = ms
    elif kind == "rating":
        rating = event.get("rating")
        if not isinstance(rating, int) or isinstance(rating, bool) or not 0 <= rating <= 100:
            return None
        checked["rating"] = rating
    return checked


def apply_events(conn: sqlite3.Connection, events: list[dict]) -> dict[int, dict]:
    """Apply checked events to the library (on the window's thread), in order.
    Returns {track id: the changed fields}, for the song list. Events already
    applied (by their event id) are skipped."""
    seen = seen_events(conn)
    already = set(seen)
    changed: dict[int, dict] = {}
    new_ids: dict[str, str] = {}             # a TV's playlist id that was taken -> the one used
    for event in events:
        if event["event"] in already:
            continue
        already.add(event["event"])
        seen.append(event["event"])
        if event["type"] in PLAYLIST_EVENTS:
            try:
                apply_playlist_event(conn, event, new_ids)
            except sqlite3.Error:
                log.exception("TV streaming: a playlist change from a TV failed")
            continue
        row = conn.execute("SELECT id, total_time, bookmarkable FROM tracks "
                           "WHERE persistent_id = ?", (event["id"],)).fetchone()
        if row is None:
            continue
        track_id = row[0]
        with conn:
            if event["type"] == "play":
                conn.execute("UPDATE tracks SET play_count = COALESCE(play_count, 0) + 1, "
                             "play_date = MAX(COALESCE(play_date, ''), ?) WHERE id = ?",
                             (event["at"], track_id))
            elif event["type"] == "skip":
                conn.execute("UPDATE tracks SET skip_count = COALESCE(skip_count, 0) + 1, "
                             "skip_date = MAX(COALESCE(skip_date, ''), ?) WHERE id = ?",
                             (event["at"], track_id))
            elif event["type"] == "position":
                if not row[2]:
                    continue
                ms = min(event["ms"], int(row[1] or event["ms"]))
                conn.execute("UPDATE tracks SET bookmark_time = ? WHERE id = ?", (ms, track_id))
            elif event["type"] == "rating":
                conn.execute("UPDATE tracks SET rating = ?, rating_computed = 0 WHERE id = ?",
                             (event["rating"], track_id))
        fields = conn.execute("SELECT play_count, play_date, skip_count, skip_date, "
                              "bookmark_time, rating, rating_computed FROM tracks WHERE id = ?",
                              (track_id,)).fetchone()
        changed[track_id] = dict(fields)
    set_setting(conn, SEEN_SETTING, json.dumps(seen[-MAX_SEEN:]))
    return changed


def _track_ids(conn: sqlite3.Connection, items: list[str]) -> list[int]:
    """The library ids of these item ids, in order (repeats kept); item ids the
    library does not have are left out."""
    known = {}
    for pid in {i.upper() for i in items}:
        row = conn.execute("SELECT id FROM tracks WHERE upper(persistent_id) = ?",
                           (pid,)).fetchone()
        if row is not None:
            known[pid] = row[0]
    return [known[i.upper()] for i in items if i.upper() in known]


def _playlist_row(conn: sqlite3.Connection, pid: str):
    return conn.execute("SELECT * FROM playlists WHERE upper(persistent_id) = ?",
                        (pid,)).fetchone()


def apply_playlist_event(conn: sqlite3.Connection, event: dict,
                         new_ids: dict[str, str] | None = None) -> bool:
    """Apply one checked playlist event. Returns False when it cannot be used:
    no such playlist, a folder or a library section, or a smart playlist for
    playlist_add and playlist_remove (a smart playlist may only be renamed or
    deleted). new_ids: TV ids that were taken by another playlist when created,
    and the id used instead, so later events for that playlist find it."""
    from luxtunes.core import library
    from luxtunes.core.android.changes import editable
    from luxtunes.core.db import new_persistent_id

    new_ids = new_ids if new_ids is not None else {}
    kind = event["type"]
    pid = new_ids.get(event["playlist"], event["playlist"])
    row = _playlist_row(conn, pid)
    if kind == "playlist_create":
        if row is not None:                  # the id is taken: another one (the TV copes)
            while _playlist_row(conn, pid) is not None:
                pid = new_persistent_id()
            new_ids[event["playlist"]] = pid
        with conn:
            cursor = conn.execute(
                "INSERT INTO playlists (persistent_id, name, position) VALUES (?, ?, "
                "(SELECT COALESCE(MAX(position) + 1, 0) FROM playlists))", (pid, event["name"]))
        library.add_to_playlist(conn, cursor.lastrowid, _track_ids(conn, event["items"]))
        return True
    if row is None or not editable(row):
        return False
    if kind == "playlist_rename":
        library.rename_playlist(conn, row["id"], event["name"])
        return True
    if kind == "playlist_delete":
        library.delete_playlist(conn, row["id"])
        return True
    if row["is_smart"]:
        return False
    if kind == "playlist_add":
        library.add_to_playlist(conn, row["id"], _track_ids(conn, event["items"]))
        return True
    # playlist_remove: the entry at that place if it holds the item, else the
    # first entry with the item.
    wanted = _track_ids(conn, [event["item"]])
    if not wanted:
        return False
    entries = conn.execute("SELECT position, track_id FROM playlist_items WHERE "
                           "playlist_id = ? ORDER BY position", (row["id"],)).fetchall()
    at = event["position"]
    if not (at < len(entries) and entries[at][1] == wanted[0]):
        at = next((i for i, entry in enumerate(entries) if entry[1] == wanted[0]), None)
        if at is None:
            return False
    library.remove_from_playlist(conn, row["id"], [entries[at][0]])
    return True


class _StreamHandler(_Handler):
    def setup(self):
        super().setup()
        self.tv = self.server.tv_of(self.connection)

    def handle(self):
        if self.tv is None:                       # (not a paired TV's certificate)
            return
        super().handle()

    def _not_paired(self) -> bool:
        if self.server.tv_of(self.connection) is None:      # forgotten meanwhile
            self.send_json(403, {"error": "not paired"})
            self.close_connection = True
            return True
        return False

    def do_GET(self):
        self._get()

    def do_HEAD(self):
        self._get()

    def _get(self):
        if self._not_paired():
            return
        path, _, query = self.path.partition("?")
        parts = [p for p in path.split("/") if p]
        params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        server: StreamServer = self.server.owner
        if parts == ["tv", "v1", "hello"]:
            self.send_json(200, server.hello())
        elif parts == ["tv", "v1", "library"]:
            self.send_json(200, server.library(params.get("since", "")))
        elif len(parts) == 4 and parts[:3] == ["tv", "v1", "art"]:
            self._art(parts[3], params.get("size", ""))
        elif len(parts) == 4 and parts[:3] == ["tv", "v1", "media"]:
            self._media(parts[3])
        else:
            self.send_json(404, {"error": "unknown"})

    def do_POST(self):
        if self._not_paired():
            return
        if self.path.split("?", 1)[0] == "/tv/v1/log":
            body = self.read_json(MAX_LOG_BODY)
            if body is None:
                return
            text = body.get("text")
            if not isinstance(text, str) or len(text) > MAX_LOG_CHARACTERS:
                self.send_json(400, {"error": "unreadable"})
                return
            saved = self.server.owner.receive_log(self.tv, text)
            self.send_json(200 if saved else 500, {"saved": saved})
            return
        if self.path.split("?", 1)[0] != "/tv/v1/events":
            self.send_json(404, {"error": "unknown"})
            return
        body = self.read_json(MAX_EVENTS_BODY)
        if body is None:
            return
        events = body.get("events")
        if not isinstance(events, list) or len(events) > MAX_EVENTS:
            self.send_json(400, {"error": "unreadable"})
            return
        accepted = self.server.owner.receive_events(self.tv, events)
        self.send_json(200, {"accepted": accepted})

    def _art(self, item: str, size: str):
        server: StreamServer = self.server.owner
        path = server.file_of(item)
        if path is None:
            self.send_json(404, {"error": "unknown"})
            return
        try:
            wanted = max(ART_SIZES[0], min(ART_SIZES[1], int(size or 512)))
        except ValueError:
            wanted = 512
        found = server.art(path, wanted)
        if not found:
            self.send_json(404, {"error": "no artwork"})
            return
        data, kind = found
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=86400")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _media(self, item: str):
        server: StreamServer = self.server.owner
        path = server.file_of(item)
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
            wanted = parse_range(self.headers.get("Range"), size)
            if wanted is False:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            first, last = wanted if wanted else (0, size - 1)
            length = max(0, last - first + 1)
            self.send_response(206 if wanted else 200)
            kind = MEDIA_TYPES.get(os.path.splitext(path)[1].lower()) or \
                mimetypes.guess_type(path)[0] or "application/octet-stream"
            self.send_header("Content-Type", kind)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if wanted:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            self.end_headers()
            if self.command == "HEAD":
                return
            server.playing(self.tv, item)
            handle.seek(first)
            left = length
            while left > 0:
                block = handle.read(min(CHUNK, left))
                if not block:
                    break
                self.wfile.write(block)
                left -= len(block)


class StreamServer:
    """Serves the paired TVs, until stop(). tvs(): the paired TVs now ({id: {...,
    "cert", "fingerprint"}}), so a TV forgotten meanwhile is turned away at once.
    on_events(tv_id, events) and on_activity(tv_id, what) are called on the
    server's threads; art(path, size) -> (bytes, type) | None makes artwork."""

    def __init__(self, db_path: str, tvs_now, address: str, port_number: int,
                 on_events=None, on_activity=None, art=default_art, seen=(),
                 library_name=lambda: "", identity_files=None):
        from luxtunes.core.android import wifi
        self.db_path, self.tvs, self.address, self.port = db_path, tvs_now, address, port_number
        self.on_events, self.on_activity, self.art = on_events, on_activity, art
        self.library_name = library_name
        self.cert_file, self.key_file, _ = identity_files or wifi.identity()
        self._seen = set(seen)
        self._seen_lock = threading.Lock()
        self._cache: tuple | None = None
        self._cache_lock = threading.Lock()
        self.server = _TlsServer((address, port_number), _StreamHandler, self._context)
        self.server.owner = self
        self.server.tv_of = self._tv_of
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.5},
                         daemon=True, name="TV streaming").start()
        log.info("TV streaming: listening on %s port %d", address, port_number)

    def _context(self):
        paired = self.tvs()
        if not paired:
            raise ssl.SSLError("no TV is paired")
        made = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        made.minimum_version = ssl.TLSVersion.TLSv1_3
        made.load_cert_chain(self.cert_file, self.key_file)
        made.verify_mode = ssl.CERT_REQUIRED               # a TV must show its certificate
        made.load_verify_locations(cadata="\n".join(tv["cert"] for tv in paired.values()))
        return made

    def _tv_of(self, secure) -> str | None:
        """The paired TV whose certificate this connection shows, or None."""
        try:
            der = secure.getpeercert(binary_form=True)
        except (OSError, ValueError, AttributeError):
            return None
        if not der:
            return None
        seen = fingerprint_der(der)
        for tv_id, tv in self.tvs().items():
            if hmac.compare_digest(tv.get("fingerprint", ""), seen):
                return tv_id
        return None

    # -- answers --
    def hello(self) -> dict:
        from luxtunes import __version__
        return {"protocol": PROTOCOL, "computer": computer_name(),
                "library": self.library_name(), "app": f"LuxTunes {__version__}",
                "features": list(FEATURES)}

    def _snapshot(self) -> tuple[str, dict]:
        stamp = []
        for suffix in ("", "-wal"):
            try:
                st = os.stat(self.db_path + suffix)
                stamp.append((st.st_mtime_ns, st.st_size))
            except OSError:
                stamp.append(None)
        with self._cache_lock:
            if self._cache is not None and self._cache[0] == stamp:
                return self._cache[1], self._cache[2]
            conn = _read_only(self.db_path)
            try:
                snapshot = library_snapshot(conn)
            finally:
                conn.close()
            version = snapshot_version(snapshot)
            self._cache = (stamp, version, snapshot)
            return version, snapshot

    def library(self, since: str) -> dict:
        version, snapshot = self._snapshot()
        if since and hmac.compare_digest(since, version):
            return {"version": version, "unchanged": True}
        return {"version": version, "unchanged": False, **snapshot}

    def file_of(self, item: str) -> str | None:
        """The file of a library item, found by its id; None if there is none."""
        if not 0 < len(item) <= 64:
            return None
        from luxtunes.core.paths import find_file
        conn = _read_only(self.db_path)
        try:
            row = conn.execute("SELECT location FROM tracks WHERE persistent_id = ?",
                               (item,)).fetchone()
        finally:
            conn.close()
        path = find_file(row[0]) if row is not None else None
        return path if path and os.path.isfile(path) else None

    def receive_events(self, tv_id: str, events: list) -> int:
        """Check the events and hand the new ones on. Returns how many are
        accepted (repeats count: the TV may then forget them)."""
        fresh, accepted = [], 0
        with self._seen_lock:
            for event in events:
                checked = check_event(event)
                if checked is None:
                    continue
                accepted += 1
                if checked["event"] in self._seen:
                    continue
                self._seen.add(checked["event"])
                fresh.append(checked)
        if fresh and self.on_events is not None:
            self.on_events(tv_id, fresh)
        return accepted

    def receive_log(self, tv_id: str, text: str) -> bool:
        """A TV's own log (sent when its viewer chooses to): kept, replacing the
        one it sent before, beside the sync logs, for Help → Report a Problem…"""
        from luxtunes.core import sync_log
        from luxtunes.core.paths import make_private
        folder = sync_log.folder_for(self.db_path)
        if folder is None:
            return False
        name = clean_name(self.tvs().get(tv_id, {}).get("name")) or "TV"
        safe = "".join(c if c.isalnum() or c in " -_." else "_" for c in name).strip()[:60]
        path = folder / f"TV log - {safe or 'TV'}.txt"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(".part")
            partial.write_text(text, encoding="utf-8")
            make_private(partial)
            os.replace(partial, path)
        except OSError as error:
            log.warning("couldn't keep the TV's log: %s", error)
            return False
        log.info("TV streaming: a log from %s kept (%d characters)", name, len(text))
        return True

    def playing(self, tv_id: str, item: str) -> None:
        if self.on_activity is not None:
            self.on_activity(tv_id, item)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        log.info("TV streaming: stopped listening")
