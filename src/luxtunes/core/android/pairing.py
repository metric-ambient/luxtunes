"""Pairing a phone for Wi-Fi sync (wifi.py), over the USB cable.

A phone is paired only if "Sync this phone over Wi-Fi" is ticked on its
Summary (set_on). Then, at each sync by cable (exchange, called by sync.py):
  - the LuxTunes app keeps its certificate in its LuxTunes folder
    (PHONE_FILE) by itself; LuxTunes reads it and remembers it for that phone;
  - LuxTunes writes its own certificate, its address and network, its port,
    and a secret made for that phone into the phone's LuxTunes folder
    (COMPUTER_FILE), for the app.
Only certificates (public) cross over; each side's private key stays on it.
The secret only proves, in the phone's first message, that a connection
comes from a paired phone (wifi.Openings). The cable is the trusted channel:
nobody on the Wi-Fi can take part.

Forgetting:
  - Unticked on its Summary, or Forget on Network Device: LuxTunes forgets
    the phone's certificate and secret at once; its file on the phone is
    removed at the next sync by cable.
  - Forgotten in the app: the app lists this computer's fingerprint under
    "forgotten" in PHONE_FILE, and the next sync by cable unticks the phone.
  - A phone whose app no longer has a certificate there (uninstalled) is
    forgotten at the next sync by cable too.
No Qt in here.
"""

from __future__ import annotations

import base64
import json
import logging
import secrets
import socket
import sqlite3

from luxtunes.core.db import get_setting, set_setting

log = logging.getLogger(__name__)

# {device key: {"name", "on", "cert", "fingerprint", "secret" (base64), "network"}}
SETTING = "wifi.phones"
PORT_SETTING = "wifi.port"
COMPUTER_FILE = ".luxtunes-wifi-computer.json"
PHONE_FILE = ".luxtunes-wifi-phone.json"
VERSION = 2
PORT = 52740                             # the port, unless another program has it
PORTS = (49152, 65535)                   # ...then one is picked from these once, and kept


def _load(conn: sqlite3.Connection) -> dict:
    try:
        data = json.loads(get_setting(conn, SETTING) or "{}")
    except ValueError:
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) \
        else {}


def _save(conn: sqlite3.Connection, data: dict) -> None:
    set_setting(conn, SETTING, json.dumps(data) if data else None)


def is_on(conn: sqlite3.Connection, device_key: str) -> bool:
    """Is "Sync this phone over Wi-Fi" ticked for this phone?"""
    return bool(_load(conn).get(device_key, {}).get("on"))


def set_on(conn: sqlite3.Connection, device_key: str, on: bool, name: str = "") -> None:
    """Tick or untick "Sync this phone over Wi-Fi". Ticked: the phone pairs at
    its next sync by cable. Unticked: it is forgotten at once (its file on the
    phone goes at the next sync by cable)."""
    data = _load(conn)
    entry = data.get(device_key, {})
    if on:
        entry.update(on=True, name=name or entry.get("name", ""))
    else:
        entry = {"on": False, "name": entry.get("name") or name}
    data[device_key] = entry
    _save(conn, data)


def forget(conn: sqlite3.Connection, device_key: str) -> None:
    """Network Device → Forget: the same as unticking the box."""
    set_on(conn, device_key, False)


def paired(conn: sqlite3.Connection) -> dict:
    """{device key: {"name", "cert", "fingerprint", "secret" (bytes), "network"}}
    for the phones that can sync over Wi-Fi now (wifi.Server lets in only these)."""
    found = {}
    for key, entry in _load(conn).items():
        if not (entry.get("on") and entry.get("cert") and entry.get("fingerprint")):
            continue
        try:
            secret = base64.b64decode(entry.get("secret") or "", validate=True)
        except ValueError:
            continue
        if len(secret) == 32:
            found[key] = {"name": entry.get("name") or "", "cert": entry["cert"],
                          "fingerprint": entry["fingerprint"], "secret": secret,
                          "network": entry.get("network")}
    return found


def fingerprints(conn: sqlite3.Connection) -> set[str]:
    """The certificate fingerprints of every phone LuxTunes knows for Wi-Fi sync."""
    return {entry["fingerprint"] for entry in _load(conn).values()
            if isinstance(entry.get("fingerprint"), str)}


def phones(conn: sqlite3.Connection) -> list[tuple[str, str, bool]]:
    """(device key, name, paired yet) of every phone with the box ticked."""
    return sorted(((key, entry.get("name") or key, bool(entry.get("cert")))
                   for key, entry in _load(conn).items() if entry.get("on")),
                  key=lambda item: item[1].lower())


def networks(conn: sqlite3.Connection) -> set[str]:
    """The networks the paired phones were paired on (LuxTunes listens only on these)."""
    return {entry["network"] for entry in paired(conn).values() if entry.get("network")}


def port(conn: sqlite3.Connection) -> int:
    """The port LuxTunes listens on: PORT, or (if another program has it) one
    picked once; then kept, since phones are told it over USB."""
    saved = get_setting(conn, PORT_SETTING)
    if saved and saved.isdigit() and PORTS[0] <= int(saved) <= PORTS[1]:
        return int(saved)
    tries = [PORT] + [PORTS[0] + secrets.randbelow(PORTS[1] - PORTS[0] + 1) for _ in range(50)]
    for number in tries:
        try:
            with socket.create_server(("", number)):
                pass
        except OSError:
            continue
        set_setting(conn, PORT_SETTING, str(number))
        return number
    raise OSError("no free port found for Wi-Fi sync")


def _read_phone_file(root):
    """The app's file: (certificate, its fingerprint, the computers it forgot), or None."""
    from luxtunes.core.android import wifi
    found = json.loads((root / PHONE_FILE).read_text(encoding="utf-8"))
    if not isinstance(found, dict) or not isinstance(found.get("cert"), str):
        return None
    forgotten = found.get("forgotten")
    forgotten = {f for f in forgotten if isinstance(f, str)} if isinstance(forgotten, list) \
        else set()
    return found["cert"], wifi.fingerprint(found["cert"]), forgotten


def exchange(conn: sqlite3.Connection, root, phone, problems: list) -> None:
    """During a sync by cable: swap certificates with the phone (see the
    module's docstring). root: the phone's LuxTunes folder. Nothing here
    stops the sync: a problem is logged."""
    from luxtunes.core.android import sync, wifi
    if wifi.is_wifi(phone):
        return                                   # (only over the cable)
    data = _load(conn)
    entry = data.get(phone.key) or {}
    if not entry.get("on"):
        if (root / COMPUTER_FILE).exists():
            sync._delete(root, COMPUTER_FILE)    # not (or no longer) paired: the app forgets too
            log.info("Wi-Fi sync: %s is not paired here; removed this computer's file from it",
                     phone.name)
        return
    try:
        theirs = _read_phone_file(root)
        _, _, own = wifi.identity()
        own_fingerprint = wifi.fingerprint(own)
    except FileNotFoundError:
        theirs = None
    except wifi.WifiError as error:              # (no cryptography package here)
        log.info("Wi-Fi sync: not pairing %s: %s", phone.name, error)
        return
    except (OSError, ValueError) as error:
        log.warning("Wi-Fi sync: the phone's certificate could not be read: %s", error)
        theirs = None
    if theirs is None:
        if entry.get("cert"):                    # (the app is gone, or has a new install)
            data[phone.key] = {"on": True, "name": entry.get("name") or phone.name}
            _save(conn, data)
            log.info("Wi-Fi sync: %s has no certificate any more", phone.name)
        else:
            log.info("Wi-Fi sync: %s has no certificate from the app yet", phone.name)
        problems.append("Wi-Fi sync is not paired yet: the LuxTunes app has not put its key "
                        "on the phone. Open the LuxTunes app on the phone, then sync by cable "
                        "again.")
        return
    cert, fingerprint, forgotten = theirs
    if own_fingerprint in forgotten:             # forgotten in the app: untick it here
        set_on(conn, phone.key, False, phone.name)
        if (root / COMPUTER_FILE).exists():
            sync._delete(root, COMPUTER_FILE)
        log.info("Wi-Fi sync: %s forgot this computer; it is no longer paired", phone.name)
        return
    address = wifi.local_address()
    try:
        number = port(conn)
    except OSError as error:
        log.info("Wi-Fi sync: not pairing %s: %s", phone.name, error)
        return
    secret = entry.get("secret") if entry.get("fingerprint") == fingerprint else None
    secret = secret or base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    network = wifi.local_network(address) if address else None
    info = {"version": VERSION, "computer": socket.gethostname()[:100], "certificate": own,
            "fingerprint": own_fingerprint, "address": address, "port": number,
            "network": network, "secret": secret}
    if entry.get("fingerprint") != fingerprint:
        log.info("Wi-Fi sync: paired %s", phone.name)
    data[phone.key] = {"on": True, "name": phone.name, "cert": cert, "fingerprint": fingerprint,
                       "secret": secret,
                       "network": network or entry.get("network")}
    _save(conn, data)
    sync._write(root, COMPUTER_FILE, json.dumps(info, indent=1).encode("utf-8"))
    log.info("Wi-Fi sync: wrote this computer's details for the app on %s (%s, port %s)",
             phone.name, address, number)
