"""iPod details on Linux: serial number, software version, and exact model.

An iPod classic or nano writes none of these into a file LuxTunes can read.
It gives them when asked over USB, as an XML description of itself (what
iTunes saved as SysInfoExtended). Asking needs the administrator: the raw
SCSI inquiry on the iPod's disk, or a USB control request to the device.

So LuxTunes can set up, once and with the administrator's password, a small
helper and a udev rule:
  /usr/local/libexec/luxtunes/luxtunes-ipod-info   (HELPER, standard-library Python)
  /etc/udev/rules.d/90-luxtunes-ipod.rules         (RULE)
When an Apple disk is plugged in, udev runs the helper. It only reads: Apple's
inquiry pages (0xC0 lists the pages, 0xC2 and on hold the XML), or for an
iPod nano 6th or 7th generation the USB request 0x40 that returns the same
XML. It saves the XML, readable by everyone, as
/run/luxtunes-ipods/<FireWire GUID>.xml (/run is emptied at each start).
device.read_ipod reads it from there. Nothing on the iPod is written.
"""

from __future__ import annotations

import logging
import plistlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

LINUX = sys.platform.startswith("linux")
PUBLISHED = Path("/run/luxtunes-ipods")
HELPER_PATH = Path("/usr/local/libexec/luxtunes/luxtunes-ipod-info")
RULE_PATH = Path("/etc/udev/rules.d/90-luxtunes-ipod.rules")

RULE = f"""\
# LuxTunes: when an iPod is plugged in, read its own description of itself
# (serial number, software version, model) for LuxTunes to show. Read only.
ACTION=="add", SUBSYSTEM=="block", ENV{{DEVTYPE}}=="disk", ENV{{ID_VENDOR_ID}}=="05ac", \\
  ENV{{ID_SERIAL_SHORT}}=="?*", RUN+="{HELPER_PATH} %N $env{{ID_SERIAL_SHORT}}"
"""

HELPER = r'''#!/usr/bin/python3 -I
"""LuxTunes: read a plugged-in iPod's description of itself (an XML property
list with its serial number, software version, and model) and save it in
/run/luxtunes-ipods/<FireWire GUID>.xml for LuxTunes. Run by udev as
root: <disk device> <USB serial>. Only reads from the iPod."""

import ctypes
import fcntl
import os
import re
import struct
import sys
import time

OUT = "/run/luxtunes-ipods"
SG_IO = 0x2285
USBDEVFS_CONTROL = 0xC0185500
MOST = 256 * 1024


class SgIoHdr(ctypes.Structure):
    _fields_ = [("interface_id", ctypes.c_int), ("dxfer_direction", ctypes.c_int),
                ("cmd_len", ctypes.c_ubyte), ("mx_sb_len", ctypes.c_ubyte),
                ("iovec_count", ctypes.c_ushort), ("dxfer_len", ctypes.c_uint),
                ("dxferp", ctypes.c_void_p), ("cmdp", ctypes.c_void_p), ("sbp", ctypes.c_void_p),
                ("timeout", ctypes.c_uint), ("flags", ctypes.c_uint), ("pack_id", ctypes.c_int),
                ("usr_ptr", ctypes.c_void_p), ("status", ctypes.c_ubyte),
                ("masked_status", ctypes.c_ubyte), ("msg_status", ctypes.c_ubyte),
                ("sb_len_wr", ctypes.c_ubyte), ("host_status", ctypes.c_ushort),
                ("driver_status", ctypes.c_ushort), ("resid", ctypes.c_int),
                ("duration", ctypes.c_uint), ("info", ctypes.c_uint)]


def inquiry(fd, page):
    """One vital product data page (EVPD inquiry): its bytes after the header."""
    size = 255
    data = ctypes.create_string_buffer(size)
    cdb = ctypes.create_string_buffer(bytes([0x12, 0x01, page, 0, size, 0]), 6)
    sense = ctypes.create_string_buffer(32)
    hdr = SgIoHdr(interface_id=ord("S"), dxfer_direction=-3, cmd_len=6, mx_sb_len=32,
                  dxfer_len=size, dxferp=ctypes.addressof(data), cmdp=ctypes.addressof(cdb),
                  sbp=ctypes.addressof(sense), timeout=5000)
    fcntl.ioctl(fd, SG_IO, hdr)
    if hdr.status or hdr.host_status or hdr.driver_status:
        return b""
    raw = data.raw[:size - hdr.resid]
    return raw[4:4 + raw[3]] if len(raw) >= 4 else b""


def by_inquiry(node):
    fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
    try:
        pages = [p for p in inquiry(fd, 0xC0) if p >= 0xC2]
        return b"".join(inquiry(fd, page) for page in pages)
    finally:
        os.close(fd)


def usb_device(node):
    """The USB device (bus, number) above this disk, if it is Apple's."""
    path = os.path.realpath("/sys/class/block/" + os.path.basename(node))
    while path != "/":
        try:
            with open(os.path.join(path, "idVendor")) as f:
                if f.read().strip() != "05ac":
                    return None
            with open(os.path.join(path, "busnum")) as f:
                bus = int(f.read())
            with open(os.path.join(path, "devnum")) as f:
                number = int(f.read())
            return bus, number
        except OSError:
            path = os.path.dirname(path)
    return None


def by_usb(node):
    """The same XML over USB (the iPod nano 6th and 7th generation answer this)."""
    found = usb_device(node)
    if found is None:
        return b""
    fd = os.open("/dev/bus/usb/%03d/%03d" % found, os.O_RDWR)
    chunk = 0x1000
    data = ctypes.create_string_buffer(chunk)
    out = b""
    try:
        for index in range(64):
            request = bytearray(struct.pack("BBHHHIxxxxQ", 0xC0, 0x40, 0x02, index, chunk,
                                            5000, ctypes.addressof(data)))
            got = fcntl.ioctl(fd, USBDEVFS_CONTROL, request)
            out += data.raw[:got]
            if got != chunk:
                break
    finally:
        os.close(fd)
    return out


def plist_in(data):
    start, end = data.find(b"<?xml"), data.rfind(b"</plist>")
    if start < 0 or end < start:
        return None
    return data[start:end + len(b"</plist>")]


def main():
    if len(sys.argv) != 3:
        return 2
    node, serial = sys.argv[1], sys.argv[2]
    if not re.fullmatch(r"/dev/sd[a-z]{1,3}", node) or not re.fullmatch(r"[0-9A-Fa-f]{16}", serial):
        return 2
    xml = None
    for attempt in range(3):
        for read in (by_inquiry, by_usb):
            try:
                xml = plist_in(read(node))
            except OSError:
                xml = None
            if xml:
                break
        if xml:
            break
        time.sleep(1)
    if not xml or len(xml) > MOST:
        return 1
    os.makedirs(OUT, mode=0o755, exist_ok=True)
    os.chmod(OUT, 0o755)
    target = os.path.join(OUT, serial.upper() + ".xml")
    part = target + ".part"
    with open(part, "wb") as f:
        f.write(xml)
    os.chmod(part, 0o644)
    os.replace(part, target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

INSTALL = f"""\
set -e
install -d -m 0755 -o root -g root {HELPER_PATH.parent}
install -m 0755 -o root -g root "$1/luxtunes-ipod-info" {HELPER_PATH}
install -m 0644 -o root -g root "$1/90-luxtunes-ipod.rules" {RULE_PATH}
udevadm control --reload
udevadm trigger --action=add --subsystem-match=block --property-match=ID_VENDOR_ID=05ac || true
"""

REMOVE = f"""\
rm -f {RULE_PATH} {HELPER_PATH}
rmdir {HELPER_PATH.parent} 2>/dev/null || true
rm -rf {PUBLISHED}
udevadm control --reload || true
"""


def supported() -> bool:
    return LINUX


def installed() -> bool:
    return LINUX and RULE_PATH.exists() and HELPER_PATH.exists()


def published(guid: str) -> dict:
    """What the helper saved for this iPod (its FireWire GUID), or {}."""
    if not LINUX or not re.fullmatch(r"[0-9A-Fa-f]{16}", guid or ""):
        return {}
    path = PUBLISHED / f"{guid.upper()}.xml"
    try:
        data = path.read_bytes()
    except OSError:
        return {}
    try:
        details = plistlib.loads(data)
    except Exception:            # not a strict property list (see top_level)
        details = top_level(data)
    return details if isinstance(details, dict) else {}


def top_level(data: bytes) -> dict:
    """The plain values (text, numbers, yes/no) at the top of an iPod's
    description, read as XML. An iPod classic's own description is not a
    strict property list (some of its arrays hold <key> elements, which
    plistlib refuses), but the details LuxTunes needs are plain values in its
    top-level dictionary."""
    import xml.etree.ElementTree as ElementTree
    start = data.find(b"<plist")
    if start < 0:
        return {}
    try:
        root = ElementTree.fromstring(data[start:])
    except ElementTree.ParseError:
        return {}
    top = root.find("dict")
    if top is None:
        return {}
    details: dict = {}
    children = list(top)
    for key, value in zip(children, children[1:]):
        if key.tag != "key" or value.tag == "key":
            continue
        name = (key.text or "").strip()
        if value.tag == "string":
            details[name] = value.text or ""
        elif value.tag == "integer":
            try:
                details[name] = int((value.text or "").strip())
            except ValueError:
                pass
        elif value.tag in ("true", "false"):
            details[name] = value.tag == "true"
    return details


class SetupError(Exception):
    pass


def _as_administrator(script: str, folder: str | None = None) -> bool:
    """Run a shell script as the administrator (pkexec asks for the password).
    False if the permission was not given."""
    with tempfile.TemporaryDirectory(prefix="luxtunes-") as temp:
        script_path = Path(temp) / "run.sh"
        script_path.write_text(script, encoding="utf-8")
        try:
            done = subprocess.run(["pkexec", "/bin/sh", str(script_path), folder or temp],
                                  capture_output=True, text=True, timeout=300)
        except FileNotFoundError:
            raise SetupError("LuxTunes asks for the administrator's permission with pkexec, "
                             "which is not installed on this computer.") from None
        except subprocess.TimeoutExpired:
            raise SetupError("The password prompt was not answered in time.") from None
    if done.returncode in (126, 127):
        return False
    if done.returncode != 0:
        detail = (done.stderr or "").strip().splitlines()[-1:] or ["unknown error"]
        raise SetupError(f"The helper could not be set up. ({detail[0]})")
    return True


def install() -> bool:
    """Set up the helper and its rule, and run it for iPods already plugged in.
    False if the password was not given. Raises SetupError."""
    with tempfile.TemporaryDirectory(prefix="luxtunes-") as folder:
        (Path(folder) / "luxtunes-ipod-info").write_text(HELPER, encoding="utf-8")
        (Path(folder) / "90-luxtunes-ipod.rules").write_text(RULE, encoding="utf-8")
        return _as_administrator(INSTALL, folder)


def remove() -> bool:
    """Take the helper and its rule away again. False if the password was not given."""
    return _as_administrator(REMOVE)
