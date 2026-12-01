"""A phone for the Wi-Fi sync tests: the phone app's side of
docs/wifi-sync-protocol.md, in Python, over an ordinary folder that holds
one folder per storage (as the phone's storages look over USB).

As the app does, it has its own certificate, puts it in its LuxTunes folder
for a USB sync to pick up (set_up), reads the computer's certificate, address
and secret that the USB sync left there, sends the opening message, connects
with its certificate, checks the computer's, answers LuxTunes' requests
(with "start": "sync", also its choices, progress and questions), and keeps
to the same rules: only the LuxTunes folder of each storage."""

from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import shutil
import socket
import ssl
import threading
from pathlib import Path

from luxtunes.core.android import pairing, wifi

FOLDER = "LuxTunes"


class Refused(Exception):
    pass


def make_certificate(folder: Path, name: str = "LuxTunes phone") -> tuple[Path, Path, str]:
    """A certificate and key, as the app makes them once and then keeps:
    (cert file, key file, PEM)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    if (folder / "phone.pem").is_file() and (folder / "phone.key").is_file():
        return folder / "phone.pem", folder / "phone.key", (folder / "phone.pem").read_text()
    folder.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(days=1))
                   .not_valid_after(now + datetime.timedelta(days=3650))
                   .sign(key, hashes.SHA256()))
    pem = certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")
    (folder / "phone.pem").write_text(pem)
    (folder / "phone.key").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    return folder / "phone.pem", folder / "phone.key", pem


class FakePhone:
    def __init__(self, folder, keys_folder=None, install_id: str = "0123456789abcdef0123",
                 storages=("Internal shared storage",), maker="Example", model="Phone 1"):
        self.folder = Path(folder)
        self.storages = list(storages)
        self.install_id, self.maker, self.model = install_id, maker, model
        # The app's own key (in the phone's protected storage, never in LuxTunes' folder).
        self.cert_file, self.key_file, self.cert = make_certificate(
            Path(keys_folder or self.folder.parent / (self.folder.name + "-keys")))
        self.requests: list[dict] = []
        self.answer = None                        # LuxTunes' answer to hello
        self.thread = None
        # With "start": "sync": what the person does on the phone.
        self.on_choices = lambda request: {"action": "close"}
        self.on_ask = lambda request: request.get("default")
        self.cancel = False                       # Cancel Sync tapped
        self.done = []                            # the "done" messages

    def luxtunes_folder(self) -> Path:
        return self.folder / self.storages[0] / FOLDER

    def set_up(self, forgotten=()):
        """What the app does by itself: its certificate, for the next USB sync
        (and the computers forgotten in the app, by fingerprint)."""
        self.luxtunes_folder().mkdir(parents=True, exist_ok=True)
        (self.luxtunes_folder() / pairing.PHONE_FILE).write_text(json.dumps(
            {"version": 2, "id": self.install_id, "cert": self.cert,
             "forgotten": list(forgotten)}))
        return self

    def computer(self) -> dict:
        """What the last USB sync left about the computer."""
        return json.loads((self.luxtunes_folder() / pairing.COMPUTER_FILE).read_text())

    # -- connecting, as the app does --
    def connect(self, host=None, port=None, fingerprint=None, secret=None, start="connect",
                opening=None):
        computer = self.computer() if None in (host, port, fingerprint, secret) else {}
        host = host or computer["address"]
        port = port or computer["port"]
        fingerprint = fingerprint or computer["fingerprint"]
        secret = secret or base64.b64decode(computer["secret"])
        raw = socket.create_connection((host, port), timeout=10)
        try:
            raw.sendall(opening if opening is not None else wifi.opening_message(secret))
        except OSError as error:
            raw.close()
            raise Refused(f"the computer turned this phone away ({error})") from None
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE        # checked by fingerprint, just below
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.load_cert_chain(self.cert_file, self.key_file)
        try:
            self.sock = context.wrap_socket(raw)
            seen = hashlib.sha256(self.sock.getpeercert(binary_form=True)).hexdigest()
        except (ssl.SSLError, OSError) as error:
            raw.close()
            raise Refused(f"the computer turned this phone away ({error})") from None
        if seen != fingerprint:
            self.sock.close()
            raise Refused("not the computer this phone was paired with")
        storages = []
        for name in self.storages:
            (self.folder / name).mkdir(parents=True, exist_ok=True)
            usage = shutil.disk_usage(self.folder / name)
            storages.append({"name": name, "capacity": usage.total, "free": usage.free})
        try:
            wifi.send_json(self.sock, {"type": "hello", "protocol": wifi.PROTOCOL,
                                       "id": self.install_id, "maker": self.maker,
                                       "model": self.model, "app": "LuxTunes test phone",
                                       "storages": storages, "start": start})
            self.answer = wifi.receive_json(self.sock)
        except (OSError, ConnectionError) as error:
            self.sock.close()
            raise Refused(f"the computer turned this phone away ({error})") from None
        if self.answer.get("type") != "welcome":
            self.sock.close()
            raise Refused(self.answer.get("reason"))
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        return self

    # -- answering --
    def _serve(self):
        try:
            while True:
                request = wifi.receive_json(self.sock)
                self.requests.append(request)
                if request.get("op") == "bye":
                    return
                self._handle(request)
        except (OSError, ConnectionError):
            pass
        finally:
            try:
                self.sock.close()
            except OSError:
                pass

    def _path(self, parts, whole_storage_ok=False) -> Path:
        if not isinstance(parts, list) or not parts or not all(wifi.good_name(p) for p in parts):
            raise PermissionError("not a path")
        if parts[0] not in self.storages:
            raise FileNotFoundError("no such storage")
        if len(parts) == 1 and whole_storage_ok:
            return self.folder / parts[0]
        if len(parts) < 2 or parts[1] != FOLDER:
            raise PermissionError("outside the LuxTunes folder")
        return self.folder.joinpath(*parts)

    def _reply(self, request, **fields):
        wifi.send_json(self.sock, {"id": request.get("id"), **fields})

    def _fail(self, request, error: Exception):
        kind = ("missing" if isinstance(error, FileNotFoundError) else
                "exists" if isinstance(error, FileExistsError) else
                "outside" if isinstance(error, PermissionError) else
                "notempty" if getattr(error, "errno", None) == 39 else "io")
        self._reply(request, ok=False, error=kind, message=str(error))

    def _handle(self, request):
        op = request.get("op")
        try:
            if op == "list":
                parts = request.get("path")
                target = self._path(parts, whole_storage_ok=True)
                if not target.is_dir():
                    raise FileNotFoundError("no such folder")
                children = sorted(target.iterdir())
                if len(parts) == 1:                    # a storage: only its LuxTunes folder
                    children = [c for c in children if c.name == FOLDER]
                entries = [[c.name, c.is_dir(), c.stat().st_size, int(c.stat().st_mtime)]
                           for c in children]
                self._reply(request, ok=True, entries=entries)
            elif op == "info":
                target = self._path(request.get("path"))
                st = target.stat()
                self._reply(request, ok=True, folder=target.is_dir(), size=st.st_size,
                            modified=int(st.st_mtime))
            elif op == "read":
                target = self._path(request.get("path"))
                data = target.read_bytes()
                self._reply(request, ok=True, size=len(data))
                for at in range(0, len(data), 64 * 1024):
                    wifi.send_frame(self.sock, wifi.DATA, data[at:at + 64 * 1024])
            elif op == "write":
                self._write(request)
            elif op == "mkdir":
                target = self._path(request.get("path"))
                if not target.parent.is_dir():
                    raise FileNotFoundError("no such folder")
                target.mkdir()
                self._reply(request, ok=True)
            elif op == "remove":
                failed = {}
                for index, parts in enumerate(request.get("paths") or []):
                    try:
                        target = self._path(parts)
                        if target.is_dir():
                            target.rmdir()
                        else:
                            target.unlink()
                    except OSError as error:
                        failed[str(index)] = {"error": "missing" if isinstance(
                            error, FileNotFoundError) else "notempty" if error.errno == 39
                            else "outside" if isinstance(error, PermissionError) else "io",
                            "message": str(error)}
                self._reply(request, ok=True, failed=failed)
            elif op == "choices":
                self._reply(request, ok=True, **self.on_choices(request))
            elif op == "progress":
                self._reply(request, ok=True, **({"cancel": True} if self.cancel else {}))
            elif op == "ask":
                self._reply(request, ok=True, choice=self.on_ask(request))
            elif op == "done":
                self.done.append(request)
                self._reply(request, ok=True)
            elif op == "usage":
                name = request.get("storage")
                if name not in self.storages:
                    raise FileNotFoundError("no such storage")
                usage = shutil.disk_usage(self.folder / name)
                self._reply(request, ok=True, capacity=usage.total, free=usage.free)
            else:
                self._reply(request, ok=False, error="unknown", message=f"no such request {op}")
        except OSError as error:
            self._fail(request, error)

    def _write(self, request):
        size = request.get("size")
        problem = None
        try:
            target = self._path(request.get("path"))
            if not target.parent.is_dir():
                raise FileNotFoundError("no such folder")
            if target.exists():
                raise FileExistsError("already there")
        except OSError as error:
            problem, target = error, None
        part = None if target is None else target.with_name(f".{target.name}.luxtunes-part")
        out = open(part, "wb") if part is not None else None
        got = 0
        try:
            while got < size:                    # every piece is read, even when refusing
                kind, piece = wifi.receive_frame(self.sock)
                got += len(piece)
                if out is not None:
                    out.write(piece)
        finally:
            if out is not None:
                out.close()
        if problem is not None:
            self._fail(request, problem)
            return
        os.replace(part, target)
        self._reply(request, ok=True)
