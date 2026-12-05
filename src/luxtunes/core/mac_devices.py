"""Drives and USB devices on a Mac (used by ipod/device.py, cd_mac.py, trash.py).

- What is mounted comes from the `mount` command: each line names the device
  (/dev/disk4s2), the folder it is mounted on (/Volumes/IPOD) and its file
  system (msdos, hfs, exfat, cddafs for an audio CD).
- USB devices come from the I/O Registry (`ioreg -a`, a property list): an
  iPod's USB product id, and its USB serial number, which is its FireWire GUID.
- Ejecting goes through `diskutil eject` on the whole disk, which also tells
  an iPod it may be unplugged ("OK to disconnect").
- The Trash is the Finder's (NSFileManager.trashItemAtURL), so a file on
  another drive goes to that drive's own Trash, as when it is deleted in the
  Finder.

Only used on a Mac. No Qt in here.
"""

from __future__ import annotations

import hashlib
import logging
import os
import plistlib
import re
import subprocess

log = logging.getLogger(__name__)

APPLE_VENDOR = 0x05AC
MOUNT_LINE = re.compile(r"^(?P<device>.+?) on (?P<folder>.+) \((?P<options>[^()]*)\)$")


def _run(command: list[str], timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, timeout=timeout)


# ---- What is mounted ---------------------------------------------------------------------

def parse_mount(output: str) -> list[tuple[str, str, str]]:
    """(device, folder, file system) for each line of the `mount` command's output:
    "/dev/disk4s2 on /Volumes/IPOD (msdos, local, nodev, nosuid, noowners)"."""
    found = []
    for line in output.splitlines():
        match = MOUNT_LINE.match(line.strip())
        if not match:
            continue
        filesystem = match.group("options").split(",")[0].strip()
        found.append((match.group("device"), match.group("folder"), filesystem))
    return found


def mounts() -> list[tuple[str, str, str]]:
    """(device, folder, file system) for everything mounted."""
    try:
        done = _run(["/sbin/mount"])
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_mount(done.stdout.decode("utf-8", "replace"))


def whole_disk(device: str) -> str:
    """/dev/disk4s2 -> /dev/disk4 (the disk a partition is on)."""
    return re.sub(r"(disk\d+)s\d+$", r"\1", device)


# ---- USB devices -------------------------------------------------------------------------

def _usb_devices() -> list[dict]:
    """Every USB device in the I/O Registry, as dictionaries of its properties."""
    found = []
    for kind in ("IOUSBHostDevice", "IOUSBDevice"):          # (newer, then older macOS)
        try:
            done = _run(["/usr/sbin/ioreg", "-a", "-r", "-c", kind, "-d", "1"])
            devices = plistlib.loads(done.stdout) if done.stdout.strip() else []
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            log.info("could not list the USB devices (%s): %s", kind, error)
            continue
        if isinstance(devices, dict):
            devices = [devices]
        found += [d for d in devices if isinstance(d, dict)]
        if found:
            break
    return found


def apple_devices(devices: list[dict] | None = None) -> list[tuple[str, str, str]]:
    """(USB product id as 4 hex digits, serial number, product name) of each
    Apple device plugged in: ("1261", "000A27001A2B3C4D", "iPod")."""
    devices = _usb_devices() if devices is None else devices
    found = []
    for device in devices:
        if device.get("idVendor") != APPLE_VENDOR:
            continue
        product = device.get("idProduct")
        serial = (device.get("USB Serial Number") or device.get("kUSBSerialNumberString")
                  or "")
        name = device.get("USB Product Name") or device.get("kUSBProductString") or ""
        found.append((f"{product:04x}" if isinstance(product, int) else "", str(serial),
                      str(name)))
    return found


def ipod_usb_details(devices: list[dict] | None = None) -> tuple[str, str]:
    """(USB product id, serial) of the plugged-in iPod, if there is one Apple
    device that is a disk-mode iPod; ("", "") otherwise."""
    ipods = [(product, serial) for product, serial, name in apple_devices(devices)
             if "ipod" in name.lower() or product.startswith("12")]
    return ipods[0] if len(ipods) == 1 else ("", "")


def usb_fingerprint() -> str:
    """Changes whenever a USB device is plugged in or unplugged (cheap enough to
    ask every few seconds: one short ioreg listing)."""
    try:
        done = _run(["/usr/sbin/ioreg", "-p", "IOUSB", "-w", "0"])
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = [re.sub(r"\s*<class .*$", "", line) for line in
             done.stdout.decode("utf-8", "replace").splitlines()]
    return hashlib.sha1("\n".join(lines).encode()).hexdigest()


# ---- Ejecting ----------------------------------------------------------------------------

def eject(device: str, folder: str = "") -> str | None:
    """Eject a drive (the whole disk, so an iPod shows "OK to disconnect").
    Returns None, or what went wrong."""
    target = whole_disk(device) if device.startswith("/dev/") else (folder or device)
    try:
        done = _run(["/usr/sbin/diskutil", "eject", target], timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        return str(error)
    if done.returncode == 0:
        return None
    message = (done.stderr or done.stdout).decode("utf-8", "replace").strip()
    return message or "the drive could not be ejected"


# ---- The Trash ---------------------------------------------------------------------------

def move_to_trash(path: str) -> str | None:
    """Move a file to the Trash, as the Finder does. None, or what went wrong."""
    try:
        from Foundation import NSFileManager, NSURL
    except ImportError:
        return _trash_with_finder(path)
    url = NSURL.fileURLWithPath_(os.path.abspath(path))
    ok, _, error = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
        url, None, None)
    if ok:
        return None
    return str(error.localizedDescription()) if error is not None else "unknown error"


def _trash_with_finder(path: str) -> str | None:
    """The Finder moves it (macOS may ask once whether LuxTunes may control the Finder)."""
    quoted = os.path.abspath(path).replace("\\", "\\\\").replace('"', '\\"')
    script = f'tell application "Finder" to delete (POSIX file "{quoted}")'
    try:
        done = _run(["/usr/bin/osascript", "-e", script], timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        return str(error)
    if done.returncode == 0:
        return None
    return done.stderr.decode("utf-8", "replace").strip() or "the Finder could not move it"


def reveal(path: str) -> bool:
    """Show the file selected in a Finder window. True if the Finder was asked."""
    try:
        return _run(["/usr/bin/open", "-R", path]).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
