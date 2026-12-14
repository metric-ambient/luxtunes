"""Wi-Fi sync: a phone on the same network syncs as it does over USB.

Pairing happens over the cable (pairing.py), for phones with "Sync this
phone over Wi-Fi" ticked: during a USB sync, LuxTunes and the LuxTunes app
swap the public halves of their long-term certificates through the phone's
LuxTunes folder, and LuxTunes gives the phone a secret of its own.

Connecting:
  1. While Wi-Fi sync is on (Preferences → Network), LuxTunes is open, and
     this computer is on the network where its phones were paired, Server
     listens on this computer's local network address and its own port.
  2. On the phone, the person taps Sync Now (or Connect Only) in the app's
     Wi-Fi Sync screen; the app connects to the address and port it was given.
  3. The phone first sends an opening message proving it knows its secret
     (OPEN_SIZE bytes: a random number, its clock, and an HMAC). Anything
     else is closed without a reply, so a device that is not paired learns
     nothing about this computer. The secret itself never crosses the network,
     and an opening message cannot be used twice.
  4. Then TLS 1.3 with a certificate on each side: LuxTunes accepts only the
     certificate of the phone whose secret matched, and the phone only
     accepts the computer whose certificate it was given.
  5. The phone shows up under DEVICES like a phone plugged in by USB, and
     syncs the same way: the sync (sync.py) reaches it through a
     phonepath.Backend (Connection), exactly as on Windows. A phone that
     started with "sync" is also sent its sync choices, the sync's progress
     and its questions (remote.py).

The phone only ever connects; it never listens. The computer asks, the
phone answers, and only about the LuxTunes folder of each storage (the phone
refuses anything else). The messages are described in
docs/wifi-sync-protocol.md, for the phone app's side.

Limits kept on everything that comes in: the address must be on a local
network, only a few connections may be getting started at once, messages
have a size limit, names are checked before they become paths, and a
connection nobody uses for IDLE seconds is closed.
No Qt in here.
"""

from __future__ import annotations

import errno
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

from luxtunes.core.android import phonepath

log = logging.getLogger(__name__)

PROTOCOL = 2
IDLE = 30 * 60                  # a connection unused this long is closed
HANDSHAKE_TIME = 20             # seconds a connecting phone has to say who it is
ANSWER_TIME = 120               # seconds the phone has to answer (writing a big file)
PERSON_TIME = 30 * 60           # ...or a person has to answer on the phone (choices, questions)
OPEN_SIZE = 56                  # the opening message: 16 random bytes, 8 of clock, 32 of HMAC
OPEN_TIME = 5                   # seconds a connecting device has to send it
OPEN_LABEL = b"luxtunes-wifi-2"
CLOCK_SLACK = 5 * 60            # the phone's clock may be this far from this computer's
REUSE_TIME = 10 * 60            # an opening message's random bytes are remembered this long
MAX_STARTING = 4                # connections being checked at once (more are closed)
MAX_JSON = 8 * 1024 * 1024      # one message (a long folder listing fits)
MAX_DATA = 1024 * 1024          # one piece of a file
CHUNK = 256 * 1024              # pieces sent when writing a file
MAX_READ = 4 * 1024 ** 3        # a file read from the phone (a long video at most)
DEVICE_PREFIX = "wifi-"
_ID = re.compile(r"^[0-9a-f]{16,64}$")


class WifiError(OSError):
    """Why Wi-Fi sync cannot start, in words for the person using LuxTunes."""


# ---- The local network address ------------------------------------------------------

# Home and office networks, as the LuxTunes app accepts them: the private IPv4
# ranges and link-local. (Python's is_private also counts test and benchmark
# ranges such as 198.18.0.0/15, which a phone cannot use.)
LOCAL_V4 = tuple(ipaddress.ip_network(n) for n in
                 ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"))
LOCAL_V6 = tuple(ipaddress.ip_network(n) for n in ("fc00::/7", "fe80::/10"))


def _local_range(ip):
    return next((n for n in (LOCAL_V4 if ip.version == 4 else LOCAL_V6) if ip in n), None)


def is_local(address: str) -> bool:
    """A private (home or office) network address, or a link-local one."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return _local_range(ip) is not None


def local_address() -> str | None:
    """This computer's address on its local network, or None. (Connecting a
    UDP socket only looks up the route: nothing is sent.)"""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))           # a documentation address: never used
        address = probe.getsockname()[0]
    except OSError:
        return None
    finally:
        probe.close()
    return address if is_local(address) else None


def local_network(address: str) -> str:
    """The local network (CIDR) this computer's address is on, as its network
    settings say; a /24 around the address if they cannot be read."""
    prefix = None
    try:
        if sys.platform.startswith("linux"):
            out = subprocess.run(["ip", "-o", "-4", "addr", "show"], capture_output=True,
                                 text=True, timeout=5).stdout
            found = re.search(rf"inet {re.escape(address)}/(\d+)", out)
            prefix = int(found.group(1)) if found else None
        elif sys.platform == "darwin":
            out = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=5).stdout
            found = re.search(rf"inet {re.escape(address)} netmask 0x([0-9a-f]{{8}})", out)
            prefix = bin(int(found.group(1), 16)).count("1") if found else None
        elif sys.platform == "win32":
            out = subprocess.run(["ipconfig"], capture_output=True, text=True, timeout=5,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            # (the labels depend on the language: the address's line, then the mask's)
            after = out.split(address, 1)[1] if address in out else ""
            found = re.search(r"(255\.\d+\.\d+\.\d+)", after)
            if found:
                prefix = ipaddress.ip_network(f"0.0.0.0/{found.group(1)}").prefixlen
    except (OSError, subprocess.SubprocessError, ValueError):
        prefix = None
    if prefix is None or not 8 <= prefix <= 30:
        prefix = 24
    # Never wider than the private range the address is in (a 172.16.x.x
    # address with a /8 mask would name 172.0.0.0/8, which is not all private).
    found = _local_range(ipaddress.ip_address(address))
    if found is not None:
        prefix = max(prefix, found.prefixlen)
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False))


def on_network(address: str | None, network: str | None) -> bool:
    try:
        return bool(address and network) and \
            ipaddress.ip_address(address) in ipaddress.ip_network(network)
    except ValueError:
        return False


def ask_firewall(port: int) -> None:
    """Windows and Mac: listen on the port for a moment, so the system asks
    right away whether LuxTunes may accept connections (its firewall asks the
    first time a program listens), while the person is turning Wi-Fi sync on,
    instead of later, when a phone is first paired. Nothing comes in: it closes
    again after a few seconds. On Linux, nothing happens."""
    if sys.platform not in ("win32", "darwin"):
        return
    address = local_address()
    if not address:
        return
    try:
        probe = socket.create_server((address, port))
    except OSError:
        return                            # (already listening, or the port is taken)
    threading.Timer(5, probe.close).start()


# ---- This computer's certificate ----------------------------------------------------

def identity_folder() -> Path:
    from luxtunes.core.paths import data_home
    return data_home() / "luxtunes" / "wifi"


def _crypto():
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
    except ImportError as error:
        # (The log gets Python's own words too: "missing" can also mean a part
        # of the package, or something it needs, could not be loaded.)
        log.warning("Wi-Fi sync: cryptography could not be loaded: %s: %s",
                    type(error).__name__, error)
        raise WifiError("Wi-Fi sync needs the “cryptography” package, which is missing from "
                        "this copy of LuxTunes. If you run LuxTunes from its source code, "
                        "install it with: pip install cryptography") from None
    return x509, hashes, serialization, ec, NameOID


def identity(folder: Path | None = None) -> tuple[Path, Path, str]:
    """This computer's certificate and private key for Wi-Fi sync (made the
    first time, then kept): (certificate file, key file, certificate PEM).
    The key file is readable by you alone and never leaves this computer;
    phones are only given the certificate."""
    folder = Path(folder or identity_folder())
    # (version 2: a certificate with a name that says nothing about this computer)
    cert_file, key_file = folder / "computer-2.pem", folder / "computer-2.key"
    if cert_file.is_file() and key_file.is_file():
        return cert_file, key_file, cert_file.read_text(encoding="ascii")
    x509, hashes, serialization, ec, NameOID = _crypto()
    import datetime
    folder.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Local Sync")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder()
                   .subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(days=1))
                   .not_valid_after(now + datetime.timedelta(days=3650))
                   .sign(key, hashes.SHA256()))
    descriptor = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as out:
        out.write(key.private_bytes(serialization.Encoding.PEM,
                                    serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    pem = certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")
    cert_file.write_text(pem, encoding="ascii")
    return cert_file, key_file, pem


def fingerprint(pem: str) -> str:
    """The SHA-256 of a certificate's DER bytes, in hex; raises ValueError for
    anything that is not one certificate."""
    x509, _, serialization, *_ = _crypto()
    certificate = x509.load_pem_x509_certificate(pem.encode("ascii"))
    return hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest()


# ---- Messages -------------------------------------------------------------------------
#
# Each message is a frame: one byte saying what it holds, four bytes (big
# endian) with its length, then that many bytes. "J": a JSON object (UTF-8).
# "D": a piece of a file's contents.

JSON, DATA = b"J", b"D"


def _receive_exactly(sock, length: int) -> bytes:
    parts, wanted = [], length
    while wanted:
        piece = sock.recv(min(wanted, 1024 * 1024))
        if not piece:
            raise ConnectionError("the phone closed the connection")
        parts.append(piece)
        wanted -= len(piece)
    return b"".join(parts)


def send_frame(sock, kind: bytes, payload: bytes) -> None:
    sock.sendall(kind + struct.pack(">I", len(payload)) + payload)


def receive_frame(sock) -> tuple[bytes, bytes]:
    head = _receive_exactly(sock, 5)
    kind, length = head[:1], struct.unpack(">I", head[1:])[0]
    if kind == JSON:
        limit = MAX_JSON
    elif kind == DATA:
        limit = MAX_DATA
    else:
        raise ConnectionError("the phone sent something LuxTunes does not understand")
    if length > limit:
        raise ConnectionError("the phone sent a message larger than allowed")
    return kind, _receive_exactly(sock, length)


def send_json(sock, message: dict) -> None:
    send_frame(sock, JSON, json.dumps(message, separators=(",", ":")).encode("utf-8"))


def receive_json(sock) -> dict:
    kind, payload = receive_frame(sock)
    if kind != JSON:
        raise ConnectionError("the phone sent file contents where a message belongs")
    try:
        message = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ConnectionError("the phone sent a message LuxTunes could not read") from None
    if not isinstance(message, dict):
        raise ConnectionError("the phone sent a message LuxTunes could not read")
    return message


def good_name(name) -> bool:
    """A file or folder name that can only mean itself (no path in it)."""
    return isinstance(name, str) and 0 < len(name) <= 255 and name not in (".", "..") \
        and not any(c in name for c in "/\\\0")


# ---- The connected phone --------------------------------------------------------------

_connected: dict[str, "Connection"] = {}          # device name -> its connection
_lock = threading.Lock()


# ---- The opening message ----------------------------------------------------------------

def opening_message(secret: bytes, clock: int | None = None, nonce: bytes | None = None) -> bytes:
    """What the phone sends first (OPEN_SIZE bytes): see the module's docstring."""
    nonce = nonce if nonce is not None else os.urandom(16)
    head = nonce + int(time.time() if clock is None else clock).to_bytes(8, "big")
    return head + hmac.new(secret, OPEN_LABEL + head, hashlib.sha256).digest()


class Openings:
    """Checks opening messages, and remembers the random bytes of the ones
    accepted so none can be used twice."""

    def __init__(self):
        self.lock = threading.Lock()
        self.seen: dict[bytes, float] = {}

    def check(self, message: bytes, phones: dict, now: float | None = None) -> str | None:
        """The device key of the paired phone that sent it, or None.
        phones: {device key: {"secret": bytes, ...}}."""
        if len(message) != OPEN_SIZE:
            return None
        now = time.time() if now is None else now
        nonce, clock, mac = message[:16], int.from_bytes(message[16:24], "big"), message[24:]
        if abs(now - clock) > CLOCK_SLACK:
            return None
        with self.lock:
            for old in [n for n, when in self.seen.items() if now - when > REUSE_TIME]:
                del self.seen[old]
            if nonce in self.seen:
                return None
            for key, entry in phones.items():
                secret = entry.get("secret")
                if isinstance(secret, bytes) and len(secret) == 32 and hmac.compare_digest(
                        mac, hmac.new(secret, OPEN_LABEL + message[:24], hashlib.sha256).digest()):
                    self.seen[nonce] = now
                    return key
        return None


class Connection(phonepath.Backend):
    """One phone connected over Wi-Fi, as a phonepath.Backend: each method is
    one request to the phone and its answer. One request at a time."""

    def __init__(self, sock, hello: dict, device_key: str, start: str = "connect"):
        self.sock = sock
        self.start = start                               # "sync": the phone drives (remote.py)
        self.lock = threading.RLock()
        self.next_id = 1
        self.closed = False
        self.asking = False                              # a request is under way
        self.used = time.monotonic()
        self.install_id = hello["id"]
        self.device_key = device_key                     # as its USB syncs know it
        self.device = DEVICE_PREFIX + hashlib.sha1(device_key.encode()).hexdigest()[:16]
        self.maker = _text(hello.get("maker"))
        self.model = _text(hello.get("model"))
        self.storage_names = [s["name"] for s in hello.get("storages", [])
                              if isinstance(s, dict) and good_name(s.get("name"))][:8]
        # Phone.key is "android:" + serial: the same device, settings and name as by USB.
        self.serial = device_key.split(":", 1)[1] if device_key.startswith("android:") \
            else self.device

    # -- requests --
    def _ask(self, op: str, data_from=None, progress=None, receive_into=None, wait=None,
             **fields) -> dict:
        """One request and its answer. With data_from, fields["size"] bytes of
        it follow the request; with receive_into, the file the phone sends
        after its answer is collected there."""
        size = fields.get("size", 0)
        with self.lock:
            if self.closed:
                raise OSError(errno.ENOTCONN, "The phone is no longer connected over Wi-Fi")
            if self.asking:              # (only this thread can be here: the lock is ours)
                raise RuntimeError(f"a {op} request in the middle of another request")
            request_id = self.next_id
            self.next_id += 1
            self.used = time.monotonic()
            self.asking = True
            try:
                send_json(self.sock, {"id": request_id, "op": op, **fields})
                if data_from is not None:
                    sent = 0
                    while sent < size:
                        piece = data_from.read(min(CHUNK, size - sent))
                        if not piece:
                            raise OSError(errno.EIO, "the file being sent ended early")
                        send_frame(self.sock, DATA, piece)
                        sent += len(piece)
                        if progress is not None:
                            progress(sent, size, False)
                    if progress is not None:
                        progress(sent, size, True)          # the phone finishes the file now
                if wait is not None:
                    self.sock.settimeout(wait)
                try:
                    answer = receive_json(self.sock)
                finally:
                    if wait is not None:
                        self.sock.settimeout(ANSWER_TIME)
                if answer.get("id") != request_id:
                    raise ConnectionError("the phone answered a different request")
                if answer.get("ok") and receive_into is not None:
                    total = answer.get("size")
                    if not isinstance(total, int) or not 0 <= total <= MAX_READ:
                        raise ConnectionError("the phone did not give a usable file size")
                    got = 0
                    while got < total:
                        kind, piece = receive_frame(self.sock)
                        if kind != DATA or got + len(piece) > total:
                            raise ConnectionError("the phone sent a file that does not match")
                        receive_into.append(piece)
                        got += len(piece)
            except (OSError, ConnectionError, ValueError) as error:
                self.close(f"{type(error).__name__}: {error}")
                raise OSError(errno.EIO, f"The Wi-Fi connection to the phone was lost ({error})") \
                    from error
            finally:
                self.asking = False
            self.used = time.monotonic()
        if not answer.get("ok"):
            raise _error_of(answer, fields.get("path"))
        return answer

    def request(self, op: str, wait: float = ANSWER_TIME, **fields) -> dict:
        """A request for a phone that started the sync (choices, progress, ask,
        done: remote.py). The answer, or OSError."""
        return self._ask(op, wait=wait, **fields)

    # -- phonepath.Backend --
    def entries(self, parts):
        answer = self._ask("list", path=list(parts))
        found = []
        for entry in answer.get("entries", []):
            if isinstance(entry, list) and len(entry) == 4 and good_name(entry[0]):
                name, folder, size, modified = entry
                found.append((name, bool(folder), _number(size), float(_number(modified))))
        return found

    def info(self, parts):
        if len(parts) == 1:
            if parts[0] not in self.storage_names:
                raise FileNotFoundError(2, "no such storage on the phone", parts[0])
            return True, 0, 0.0
        answer = self._ask("info", path=list(parts))
        return bool(answer.get("folder")), _number(answer.get("size")), \
            float(_number(answer.get("modified")))

    def read(self, parts):
        pieces: list[bytes] = []
        self._ask("read", path=list(parts), receive_into=pieces)
        return b"".join(pieces)

    def write(self, parts, source, size, stop=None, progress=None):
        # Stop is not acted on in the middle of a file, as with a phone over
        # USB: the file is finished, and the sync stops after it.
        self._ask("write", path=list(parts), size=size, data_from=source,
                  progress=progress)

    def make_folder(self, parts):
        self._ask("mkdir", path=list(parts))

    def remove(self, parts):
        failed = self.remove_many([parts])
        if parts in failed:
            raise failed[parts]

    def remove_many(self, many):
        many = list(many)
        answer = self._ask("remove", paths=[list(p) for p in many])
        errors = {}
        for index, problem in (answer.get("failed") or {}).items():
            try:
                parts = many[int(index)]
            except (ValueError, IndexError):
                continue
            if isinstance(problem, dict) and problem.get("error") == "missing":
                continue                                    # gone already: removed
            errors[parts] = _error_of(problem if isinstance(problem, dict) else {}, parts)
        return errors

    def usage(self, storage):
        answer = self._ask("usage", storage=storage)
        return _number(answer.get("capacity")), _number(answer.get("free"))

    # -- the phone as LuxTunes sees it --
    def phone(self):
        from luxtunes.core.android.device import Phone
        root = phonepath.PREFIX + self.device
        return Phone(root, self.maker, self.model, self.serial,
                     {name: f"{root}/{name}" for name in self.storage_names})

    def close(self, why: str = "") -> None:
        with _lock:
            if _connected.get(self.device) is self:
                del _connected[self.device]
        if self.closed:
            return
        self.closed = True
        log.info("Wi-Fi connection to %s %s closed%s", self.maker, self.model,
                 f" ({why})" if why else "")
        phonepath.unregister(self.device)
        try:
            if not why:                                   # (said goodbye: not lost)
                send_json(self.sock, {"id": 0, "op": "bye"})
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def _text(value, limit: int = 100) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _number(value) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _error_of(answer: dict, path=None) -> OSError:
    kind = answer.get("error")
    message = _text(answer.get("message"), 300) or "the phone could not do it"
    where = "/".join(path) if isinstance(path, (list, tuple)) else None
    if kind == "missing":
        return FileNotFoundError(errno.ENOENT, message, where)
    if kind == "exists":
        return FileExistsError(errno.EEXIST, message, where)
    if kind == "notempty":
        return OSError(errno.ENOTEMPTY, message, where)
    if kind == "full":
        return OSError(errno.ENOSPC, message, where)
    return OSError(errno.EIO, message, where)


def _live() -> list[Connection]:
    """The connections still open. One nobody has used for IDLE seconds is
    closed here (the window asks about phones every few seconds)."""
    now = time.monotonic()
    with _lock:
        connections = list(_connected.values())
    for connection in connections:
        if now - connection.used > IDLE and not connection.asking:
            connection.close()
    return [c for c in connections if not c.closed]


def connected_phones() -> list:
    """The phones connected over Wi-Fi now (as device.Phone)."""
    return [connection.phone() for connection in _live()]


def names() -> set[str]:
    """The connected phones' device names (cheap: no question to the phones)."""
    return {connection.device for connection in _live()}


def is_wifi(phone) -> bool:
    return str(getattr(phone, "folder", "")).startswith(phonepath.PREFIX + DEVICE_PREFIX)


def disconnect(phone) -> None:
    """Eject: say goodbye to the phone and forget the connection."""
    device = str(phone.folder).rstrip("/").rsplit("/", 1)[-1]
    with _lock:
        connection = _connected.get(device)
    if connection is not None:
        with connection.lock:
            connection.close()


def disconnect_device(device_key: str) -> None:
    """Say goodbye to this phone's Wi-Fi connection, if it has one (unpaired)."""
    with _lock:
        connections = [c for c in _connected.values() if c.device_key == device_key]
    for connection in connections:
        with connection.lock:
            connection.close()


def disconnect_all() -> None:
    with _lock:
        connections = list(_connected.values())
    for connection in connections:
        connection.close()


# ---- Listening for paired phones ------------------------------------------------------

class Server:
    """Listens, until stop(), for the paired phones. phones() gives them now
    (so a phone forgotten meanwhile is turned away): {device key: {"name",
    "cert", "fingerprint", "secret" (bytes)}}. on_connected(connection) is
    called, on the server's thread, for each phone that gets in.
    library(): the library's name, for the phone's screens."""

    def __init__(self, phones, port: int, address: str, on_connected, library=lambda: "",
                 identity_files=None):
        self.phones, self.on_connected, self.library = phones, on_connected, library
        self.cert_file, self.key_file, _ = identity_files or identity()
        self.address, self.port = address, port
        try:
            self.listener = socket.create_server((address, port))
        except OSError as error:
            raise WifiError(f"LuxTunes could not listen on {address}, port {port} "
                            f"({error.strerror or error}). Another program may be using that "
                            "port.") from None
        self.listener.settimeout(1.0)
        self.openings = Openings()
        self.starting = threading.BoundedSemaphore(MAX_STARTING)
        self._stop = threading.Event()
        log.info("Wi-Fi sync: listening on %s port %d", address, port)
        self._thread = threading.Thread(target=self._listen, name="Wi-Fi sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        self._thread.join(timeout=3)
        log.info("Wi-Fi sync: stopped listening")

    def _listen(self):
        try:
            while not self._stop.is_set():
                try:
                    sock, (peer, *_) = self.listener.accept()
                except TimeoutError:
                    continue
                except OSError:
                    if self._stop.is_set():
                        return
                    raise
                if not is_local(peer) or not self.starting.acquire(blocking=False):
                    sock.close()                    # (not a local network, or too many at once)
                    continue
                threading.Thread(target=self._check, args=(sock, peer), daemon=True,
                                 name="Wi-Fi sync check").start()
        except Exception:
            log.exception("Wi-Fi sync: listening failed")
        finally:
            try:
                self.listener.close()
            except OSError:
                pass

    def _check(self, sock, peer: str):
        try:
            self._welcome(sock, peer)
        except Exception:
            log.exception("Wi-Fi sync: checking a connection from %s failed", peer)
            try:
                sock.close()
            except OSError:
                pass
        finally:
            self.starting.release()

    def _welcome(self, sock, peer: str) -> bool:
        """Check a connecting device; True if it is a paired phone and it is in."""
        phones = self.phones()
        try:
            sock.settimeout(OPEN_TIME)
            key = self.openings.check(_receive_exactly(sock, OPEN_SIZE), phones)
        except (OSError, ConnectionError):
            key = None
        if key is None:
            log.info("Wi-Fi sync: closed a connection from %s (not a paired phone)", peer)
            sock.close()
            return False
        entry = phones[key]
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.load_cert_chain(self.cert_file, self.key_file)
        context.verify_mode = ssl.CERT_REQUIRED            # the phone must show its certificate
        context.load_verify_locations(cadata=entry["cert"])  # ...and only this phone's
        try:
            sock.settimeout(HANDSHAKE_TIME)
            secure = context.wrap_socket(sock, server_side=True)
        except (OSError, ssl.SSLError) as error:
            log.info("Wi-Fi sync: turned away a connection from %s (%s)", peer, error)
            sock.close()
            return False
        try:
            seen = hashlib.sha256(secure.getpeercert(binary_form=True)).hexdigest()
            if seen != entry.get("fingerprint"):           # (the handshake already checked)
                raise ConnectionError("not the phone whose secret was used")
            hello = receive_json(secure)
            if hello.get("type") != "hello":
                raise ConnectionError("no hello")
            if hello.get("protocol") != PROTOCOL:
                send_json(secure, {"type": "refused", "reason": "protocol",
                                   "protocol": PROTOCOL})
                raise ConnectionError(f"protocol {hello.get('protocol')!r}, not {PROTOCOL}")
            if not isinstance(hello.get("id"), str) or not _ID.match(hello["id"]):
                send_json(secure, {"type": "refused", "reason": "id"})
                raise ConnectionError("no usable phone id")
            start = "sync" if hello.get("start") == "sync" else "connect"
            from luxtunes import __version__
            send_json(secure, {"type": "welcome", "protocol": PROTOCOL,
                               "name": f"LuxTunes {__version__}",
                               "library": _text(self.library(), 200)})
        except (OSError, ConnectionError, ValueError) as error:
            log.info("Wi-Fi sync: turned away a connection from %s (%s)", peer, error)
            try:
                secure.close()
            except OSError:
                pass
            return False
        secure.settimeout(ANSWER_TIME)
        connection = Connection(secure, hello, key, start)
        with _lock:
            old = _connected.pop(connection.device, None)
        if old is not None:
            old.close("connected again")
        with _lock:
            _connected[connection.device] = connection
        phonepath.register(connection.device, connection)
        log.info("Wi-Fi sync: %s %s connected from %s (%s)", connection.maker, connection.model,
                 peer, start)
        self.on_connected(connection)
        return True
