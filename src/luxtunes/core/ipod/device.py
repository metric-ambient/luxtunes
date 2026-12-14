"""Finding plugged-in iPods and reading what they say about themselves.

The system mounts an iPod like a USB stick (e.g. /media/you/IPOD on Linux,
/Volumes/IPOD on a Mac, E:\\ on Windows). We spot it by its iPod_Control folder. Everything here only *reads* the iPod:

  * iPod_Control/Device/SysInfo (and SysInfoExtended, if present): model
    number, serial number, FireWire GUID, software version.
  * iPod_Control/iTunes/iTunesDB: just enough to get the iPod's name (the
    title of its main playlist) and how many songs it holds.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import struct
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from luxtunes.core.ipod import models
from luxtunes.core.paths import MAC, WINDOWS

log = logging.getLogger(__name__)

CONTROL = "iPod_Control"

@dataclass
class IPod:
    mountpoint: str
    device: str = ""                 # e.g. /dev/sdb2 (used to eject)
    filesystem: str = ""             # vfat = "Windows" format, hfsplus = "Mac"
    name: str = ""                   # what you named the iPod
    model_number: str = ""
    model_name: str = ""
    color: str = ""
    serial: str = ""
    firewire_guid: str = ""
    software_version: str = ""
    usb_product: str = ""            # 1261 = iPod classic, 1209 = iPod 5G/5.5G
    song_count: int | None = None
    sysinfo: dict = field(default_factory=dict)
    other_firmware: list = field(default_factory=list)   # "Rockbox", "RepriseOS" beside Apple's
    identity: models.Identity = field(default_factory=lambda: models.identify())

    # What this model can do (see models.py).
    @property
    def supports_video(self) -> bool:
        return self.identity.family.video

    @property
    def supports_photos(self) -> bool:
        return self.identity.family.photos

    @property
    def supports_alac(self) -> bool:
        """Plays Apple Lossless (all but the 1st/2nd generation iPod and shuffle)."""
        return self.identity.family.alac

    @property
    def supports_artwork(self) -> bool:
        return self.identity.family.artwork

    @property
    def unsupported(self) -> str:
        """Why LuxTunes can't sync this iPod ("" if it can)."""
        return self.identity.family.unsupported

    @property
    def key(self) -> str:
        """What LuxTunes remembers this iPod by (its settings are kept under it)."""
        return (self.firewire_guid or self.serial or os.path.basename(self.mountpoint)).upper()

    @property
    def format_name(self) -> str:
        if self.filesystem in ("vfat", "fat", "msdos", "exfat"):
            return "Windows"
        if self.filesystem.startswith("hfs"):
            return "Mac"
        return self.filesystem or "Unknown"

    @property
    def control(self) -> Path:
        return Path(self.mountpoint) / CONTROL

    @property
    def needs_hash(self) -> bool:
        """Classics, nano 3rd–6th generation check a signature on their song list."""
        return self.identity.family.signature in (models.HASH58, models.HASH72, models.HASH_AB)


# ---- Finding iPods ----------------------------------------------------------------

def looks_like_guid(text: str) -> bool:
    """A FireWire GUID: 16 hexadecimal digits (with or without 0x)."""
    text = (text or "").strip()
    text = text[2:] if text[:2].lower() == "0x" else text
    return len(text) == 16 and all(c in "0123456789abcdefABCDEF" for c in text)


def usb_details(device_node: str) -> tuple[str, str]:
    """(USB product id, USB serial) of the iPod behind e.g. /dev/sdb2. While
    Apple's software runs, an iPod's USB serial number is its FireWire GUID.
    While Rockbox runs it is the disk's own serial number instead, so the
    serial is given only when it is a GUID ("" otherwise)."""
    product, serial = _usb_details(device_node)
    return product, serial if looks_like_guid(serial) else ""


def running_rockbox(device_node: str) -> bool:
    """The iPod is connected while Rockbox runs: its USB manufacturer is
    "Rockbox.org" (Linux; elsewhere False)."""
    folder = _usb_folder(device_node)
    try:
        return folder is not None and "rockbox" in (folder / "manufacturer").read_text().lower()
    except OSError:
        return False


def _usb_folder(device_node: str) -> Path | None:
    """The /sys folder of the Apple USB device behind e.g. /dev/sdb2 (Linux)."""
    if WINDOWS or MAC:
        return None
    name = os.path.basename(device_node or "")
    if not name:
        return None
    try:
        path = Path(os.path.realpath(f"/sys/class/block/{name}"))
    except OSError:
        return None
    for folder in [path, *path.parents]:
        vendor = folder / "idVendor"
        if vendor.exists():
            try:
                return folder if vendor.read_text().strip() == "05ac" else None
            except OSError:
                return None
    return None


def _usb_details(device_node: str) -> tuple[str, str]:
    if WINDOWS:
        if not device_node:
            return "", ""
        from luxtunes.core import windows_devices
        return windows_devices.ipod_usb_details()
    if MAC:
        from luxtunes.core import mac_devices
        return mac_devices.ipod_usb_details()
    folder = _usb_folder(device_node)
    if folder is None:
        return "", ""
    try:
        product = (folder / "idProduct").read_text().strip()
        serial = (folder / "serial").read_text().strip() if (folder / "serial").exists() else ""
    except OSError:
        return "", ""
    return product, serial


GUID_KEYS = ("FirewireGuid", "FireWireGUID")


def remember_guid(ipod: "IPod") -> bool:
    """Write the iPod's FireWire GUID into its SysInfo file when the file does
    not hold it yet, so it is known later also while Rockbox runs (which does
    not give it over USB). Only the files on the iPod count: what the iPod
    details helper read while Apple's software ran is not there under Rockbox.
    A value there that is not a GUID is replaced. True if it was written."""
    guid = ipod.firewire_guid
    if not looks_like_guid(guid):
        return False
    folder = Path(ipod.mountpoint) / "iPod_Control" / "Device"
    on_disk = read_sysinfo(folder)
    if any(looks_like_guid(on_disk.get(key, "")) for key in GUID_KEYS):
        return False
    path = folder / "SysInfo"
    try:
        text = path.read_text(errors="replace") if path.exists() else ""
        lines = [line for line in text.splitlines()
                 if line.partition(":")[0].strip() not in GUID_KEYS]
        lines.append(f"FirewireGuid: 0x{guid.upper()}")
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n")
    except OSError as error:
        log.warning("couldn't save the FireWire ID in SysInfo: %s", error)
        return False
    log.info("saved the iPod's FireWire ID in its SysInfo (for syncs while Rockbox runs)")
    ipod.sysinfo["FirewireGuid"] = f"0x{guid.upper()}"
    return True


def _unescape(path: str) -> str:
    """/proc/mounts writes spaces as \\040 etc."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), path)


def mounted_filesystems(mounts_file: str = "/proc/mounts") -> list[tuple[str, str, str]]:
    """(device, mountpoint, filesystem) for everything mounted (on Windows, each drive)."""
    if WINDOWS:
        from luxtunes.core import windows_devices
        try:
            return windows_devices.drives()
        except OSError:
            return []
    if MAC and mounts_file == "/proc/mounts":
        from luxtunes.core import mac_devices
        return mac_devices.mounts()
    try:
        with open(mounts_file, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 3:
            found.append((_unescape(parts[0]), _unescape(parts[1]), parts[2]))
    return found


def is_ipod(mountpoint: str) -> bool:
    return os.path.isdir(os.path.join(mountpoint, CONTROL, "iTunes"))


def find_ipods(mounts_file: str = "/proc/mounts") -> list[IPod]:
    """Every iPod that's plugged in and mounted."""
    ipods = []
    for device, mountpoint, filesystem in mounted_filesystems(mounts_file):
        if mountpoint.startswith(("/proc", "/sys", "/dev")):
            continue
        if is_ipod(mountpoint):
            ipods.append(read_ipod(mountpoint, device, filesystem))
    return ipods


def read_ipod(mountpoint: str, device: str = "", filesystem: str = "") -> IPod:
    ipod = IPod(mountpoint=mountpoint, device=device, filesystem=filesystem)
    info = read_sysinfo(ipod.control / "Device")
    ipod.usb_product, usb_serial = usb_details(device)
    ipod.model_number = info.get("ModelNumStr", "")
    try:
        disk = shutil.disk_usage(mountpoint).total
    except OSError:
        disk = 0
    if is_stand_in(info, disk) and models.USB_PRODUCTS.get(ipod.usb_product.lower()) == "classic":
        # Not this iPod's model: say only what is known (a classic, and its
        # size). Without the USB product (it isn't always readable), the
        # stand-in still says "a classic", which is enough to sync it.
        ipod.model_number = ""
        info.pop("ModelNumStr", None)
    # What the iPod said about itself when plugged in (ipod_info's helper), for
    # what its SysInfo doesn't say.
    guid = info.get("FirewireGuid") or info.get("FireWireGUID", "") or usb_serial
    from luxtunes.core.ipod import ipod_info
    for key, value in ipod_info.published(guid[2:] if guid.lower().startswith("0x")
                                          else guid).items():
        if isinstance(value, int) and key.lower().endswith("buildid"):
            info.setdefault(key, f"0x{value:08X}")
        elif isinstance(value, (str, int)):
            info.setdefault(key, str(value))
    ipod.sysinfo = info
    ipod.model_number = ipod.model_number or info.get("ModelNumStr", "")
    ipod.identity = models.identify_device(ipod.model_number, ipod.usb_product)
    exact = models.family_from_updater(ipod.identity.family_key, info.get("UpdaterFamilyID"))
    if exact:
        ipod.identity = models.Identity(exact, models.FAMILIES[exact])
    if ipod.identity.capacity_gb is None:
        # It doesn't say which model it is: name its size from its disk.
        size = models.size_from_disk(ipod.identity.family_key, disk)
        if size:
            import dataclasses
            ipod.identity = dataclasses.replace(ipod.identity, capacity_gb=size)
    ipod.model_name = ipod.identity.name
    ipod.color = ipod.identity.color
    ipod.serial = info.get("pszSerialNumber") or info.get("SerialNumber", "")
    guid = next((info[key] for key in GUID_KEYS if looks_like_guid(info.get(key, ""))), "")
    if not guid and usb_serial:
        guid = usb_serial            # an iPod's USB serial number is its FireWire GUID
    ipod.firewire_guid = (guid[2:] if guid.lower().startswith("0x") else guid).upper()
    ipod.software_version = _software_version(info)
    name, songs = read_database_summary(ipod.control / "iTunes" / "iTunesDB")
    ipod.name = name or os.path.basename(mountpoint.rstrip("/")) or "iPod"
    ipod.song_count = songs
    from luxtunes.core.ipod import rockbox
    ipod.other_firmware = rockbox.other_firmware(mountpoint)
    return ipod


STAND_IN_MODEL = "xB147"     # what LuxTunes' first versions wrote for any classic


def is_stand_in(info: dict, disk_bytes: int) -> bool:
    """SysInfo holding only the stand-in model number LuxTunes' first versions
    wrote (for libgpod) on a classic whose own SysInfo was empty: a 6th
    generation 80 GB, whatever the iPod really is. Told by the file having
    nothing else Apple writes (serial number, software version) and the disk
    not being 80 GB."""
    if info.get("ModelNumStr", "") != STAND_IN_MODEL:
        return False
    if any(info.get(key) for key in ("pszSerialNumber", "SerialNumber", "visibleBuildID",
                                     "VisibleBuildID", "buildID", "BuildID")):
        return False
    return bool(disk_bytes) and abs(disk_bytes / 80e9 - 1) > 0.2


def read_sysinfo(device_folder: Path) -> dict:
    """SysInfo ("Key: value" lines) plus SysInfoExtended (an XML plist), merged."""
    info: dict = {}
    try:
        for line in (device_folder / "SysInfo").read_text(errors="replace").splitlines():
            key, sep, value = line.partition(":")
            if sep:
                info[key.strip()] = value.strip()
    except OSError:
        pass
    try:
        import plistlib
        extended = plistlib.loads((device_folder / "SysInfoExtended").read_bytes())
        for key, value in extended.items():
            if isinstance(value, (str, int)):
                info.setdefault(key, str(value))
    except Exception:       # missing or not a valid plist: SysInfo is enough
        pass
    return info


def _software_version(info: dict) -> str:
    """'visibleBuildID: 0x02048000 (2.0.4)' -> '2.0.4' (an iPod's own
    description says just '2.0.4')."""
    for key in ("visibleBuildID", "VisibleBuildID", "buildID", "BuildID"):
        value = info.get(key, "")
        match = re.search(r"\(([\d.]+)\)", value) or re.fullmatch(r"\s*(\d+(?:\.\d+)+)\s*", value)
        if match:
            return match.group(1)
        if value.lower().startswith("0x") and len(value) >= 8:
            raw = int(value, 16)
            major, minor, patch = (raw >> 24) & 0xFF, (raw >> 20) & 0xF, (raw >> 16) & 0xF
            if major:
                return f"{major:x}.{minor}.{patch}"
    return ""


# ---- A quick look inside iTunesDB ----------------------------------------------------

def read_database_summary(path: Path) -> tuple[str | None, int | None]:
    """(the iPod's name, number of songs) from iTunesDB, or (None, None).

    Only reads the outline of the file: the database is a tree of chunks
    ("mhbd" > "mhsd" > "mhlt"/"mhlp" > "mhit"/"mhyp" > "mhod"), each starting
    with a 4-letter tag and its sizes, so we can hop between them."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None, None
    if data[:4] != b"mhbd":
        return None, None
    try:
        header_len, = struct.unpack_from("<I", data, 4)
        datasets, = struct.unpack_from("<I", data, 0x14)
        offset = header_len
        name = songs = None
        for _ in range(datasets):
            if data[offset:offset + 4] != b"mhsd":
                break
            mhsd_header, mhsd_total, kind = struct.unpack_from("<III", data, offset + 4)
            child = offset + mhsd_header
            if kind == 1 and data[child:child + 4] == b"mhlt":
                songs, = struct.unpack_from("<I", data, child + 8)
            elif kind in (2, 3) and name is None and data[child:child + 4] == b"mhlp":
                name = _master_playlist_name(data, child)
            offset += mhsd_total
        return name, songs
    except struct.error:
        return None, None


def _master_playlist_name(data: bytes, mhlp: int) -> str | None:
    header_len, count = struct.unpack_from("<II", data, mhlp + 4)
    offset = mhlp + header_len
    for _ in range(count):
        if data[offset:offset + 4] != b"mhyp":
            return None
        header_len, total, mhods = struct.unpack_from("<III", data, offset + 4)
        is_master = data[offset + 0x14] == 1
        if is_master:
            child = offset + header_len
            for _ in range(mhods):
                if data[child:child + 4] != b"mhod":
                    break
                _, mhod_total, kind = struct.unpack_from("<III", data, child + 4)
                if kind == 1:
                    encoding, length = struct.unpack_from("<II", data, child + 0x18)
                    raw = data[child + 0x28:child + 0x28 + length]
                    return raw.decode("utf-8" if encoding == 2 else "utf-16-le", errors="replace")
                child += mhod_total
            return None
        offset += total
    return None


# ---- Mounting iPods automatically -----------------------------------------------------
#
# Some desktops don't mount an iPod until you click it in the file manager.
# LuxTunes looks for an unmounted iPod and asks udisks (the same service the
# file manager uses) to mount it. No password is needed for removable drives.

APPLE_USB_VENDOR = "05ac"
IPOD_FILESYSTEMS = {"vfat", "hfsplus", "exfat"}


def apple_usb_connected(sys_usb: str = "/sys/bus/usb/devices") -> bool:
    """Quick check (no programs run): is any Apple USB device plugged in?
    (A Mac mounts iPods by itself, so there is nothing to look for there.)"""
    if MAC:
        return False
    if WINDOWS:
        from luxtunes.core import windows_devices
        try:
            return bool(windows_devices.apple_devices())
        except OSError:
            return False
    try:
        for entry in os.scandir(sys_usb):
            try:
                with open(os.path.join(entry.path, "idVendor")) as handle:
                    if handle.read().strip() == APPLE_USB_VENDOR:
                        return True
            except OSError:
                continue
    except OSError:
        pass
    return False


def unmounted_ipod_partitions(lsblk_output: str | None = None) -> list[str]:
    """Device paths (e.g. /dev/sdb2) of iPod music partitions that aren't mounted."""
    import json
    if lsblk_output is None and (WINDOWS or MAC):     # these open drives themselves
        return []
    if lsblk_output is None:
        if not shutil.which("lsblk"):
            return []
        result = subprocess.run(["lsblk", "-J", "-o", "PATH,FSTYPE,MOUNTPOINT,VENDOR,MODEL,TYPE"],
                                capture_output=True, text=True, timeout=10)
        lsblk_output = result.stdout
    try:
        devices = json.loads(lsblk_output or "{}").get("blockdevices", [])
    except ValueError:
        return []
    found = []
    for disk in devices:
        vendor = (disk.get("vendor") or "").strip().lower()
        model = (disk.get("model") or "").strip().lower()
        if vendor != "apple" or "ipod" not in model:
            continue
        for part in disk.get("children") or []:
            if part.get("fstype") in IPOD_FILESYSTEMS and not part.get("mountpoint"):
                found.append(part["path"])
    return found


def mount(device: str) -> tuple[str | None, str | None]:
    """Mount a partition like the file manager would. Returns (mountpoint, error)."""
    if not shutil.which("udisksctl"):
        return None, "udisksctl is not installed"
    result = subprocess.run(["udisksctl", "mount", "--no-user-interaction", "-b", device],
                            capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        return None, (result.stderr or result.stdout).strip() or "could not mount the iPod"
    match = re.search(r" at (.+?)\.?$", result.stdout.strip())
    return (match.group(1) if match else None), None


# ---- Space ------------------------------------------------------------------------

@dataclass
class Space:
    capacity: int          # bytes the iPod can hold
    free: int
    media: int             # songs and videos synced onto it (iPod_Control/Music)
    photos: int            # iPod's photo thumbnails (Photos folder)

    @property
    def other(self) -> int:
        return max(0, self.capacity - self.free - self.media - self.photos)


def _folder_size(folder: Path) -> int:
    total = 0
    for root, _, files in os.walk(folder):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def space(ipod: IPod) -> Space:
    usage = shutil.disk_usage(ipod.mountpoint)
    return Space(capacity=usage.total, free=usage.free,
                 media=_folder_size(ipod.control / "Music"),
                 photos=_folder_size(Path(ipod.mountpoint) / "Photos"))


def format_gb(size: int) -> str:
    """Sizes as the device page shows them: '148.79 GB'
    (it divides by 1024³, so a 160 GB iPod shows as 148.79)."""
    return f"{size / 1024 ** 3:.2f} GB" if size >= 1024 ** 3 / 10 else f"{size / 1024 ** 2:.1f} MB"


# ---- Ejecting ----------------------------------------------------------------------

def is_busy_error(message: str | None) -> bool:
    """udisks/umount's way of saying a program still has files open on it."""
    text = (message or "").lower()
    return "busy" in text or "dissented" in text or "in use" in text      # (diskutil's words)


def users_of(mountpoint: str, proc: str = "/proc") -> list[tuple[int, str, str]]:
    """The programs (pid, name, a path they use) that keep a mounted drive busy:
    open files, memory-mapped files, or a folder they're in. Only your own
    programs are visible, which are the ones that matter here."""
    if MAC and proc == "/proc":
        return _mac_users_of(mountpoint)
    root = os.path.realpath(mountpoint).rstrip("/") + "/"

    def inside(path: str) -> bool:
        return (path.rstrip("/") + "/").startswith(root)

    found = []
    try:
        pids = [int(n) for n in os.listdir(proc) if n.isdigit()]
    except OSError:
        return found
    for pid in pids:
        base = os.path.join(proc, str(pid))
        hit = None
        links = [os.path.join(base, n) for n in ("cwd", "root", "exe")]
        try:
            links += [os.path.join(base, "fd", n) for n in os.listdir(os.path.join(base, "fd"))]
        except OSError:
            pass
        for link in links:
            try:
                target = os.readlink(link)
            except OSError:
                continue
            if inside(target):
                hit = target
                break
        if hit is None:
            try:
                with open(os.path.join(base, "maps"), encoding="utf-8", errors="replace") as maps:
                    for line in maps:
                        path = line.rstrip("\n").split(None, 5)[-1] if line.count(" ") >= 5 else ""
                        if path.startswith("/") and inside(path):
                            hit = path
                            break
            except OSError:
                pass
        if hit is not None:
            try:
                with open(os.path.join(base, "comm"), encoding="utf-8", errors="replace") as f:
                    name = f.read().strip()
            except OSError:
                name = "?"
            found.append((pid, name, hit))
    return found


def parse_lsof(output: str) -> list[tuple[int, str, str]]:
    """(pid, name, a path it uses) from `lsof -F pcn` output: lines starting
    with p (the program's id), c (its name) and n (a file it has open)."""
    found: dict[int, tuple[int, str, str]] = {}
    pid, name = 0, "?"
    for line in output.splitlines():
        kind, value = line[:1], line[1:]
        if kind == "p":
            pid, name = int(value) if value.isdigit() else 0, "?"
        elif kind == "c":
            name = value
        elif kind == "n" and pid and pid not in found:
            found[pid] = (pid, name, value)
    return list(found.values())


def _mac_users_of(mountpoint: str) -> list[tuple[int, str, str]]:
    """The programs with files open on a Mac's drive (lsof, given the drive's folder,
    lists every file open on that drive)."""
    try:
        done = subprocess.run(["/usr/sbin/lsof", "-F", "pcn", mountpoint], capture_output=True,
                              text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_lsof(done.stdout)


def eject(ipod: IPod) -> str | None:
    """Unmount the iPod and power it off so it shows "OK to disconnect".
    Returns None, or what went wrong."""
    if WINDOWS:
        from luxtunes.core import windows_devices
        return windows_devices.eject(ipod.mountpoint)
    if MAC:
        from luxtunes.core import mac_devices
        return mac_devices.eject(ipod.device, ipod.mountpoint)
    commands = []
    if ipod.device and shutil.which("udisksctl"):
        commands.append(["udisksctl", "unmount", "-b", ipod.device])
    elif shutil.which("gio"):
        commands.append(["gio", "mount", "-e", ipod.mountpoint])
    else:
        commands.append(["umount", ipod.mountpoint])
    for command in commands:
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            return (result.stderr or result.stdout).strip() or "could not eject the iPod"
    if ipod.device and shutil.which("udisksctl"):
        # Best effort: the iPod's screen changes from "Do not disconnect".
        subprocess.run(["udisksctl", "power-off", "-b", ipod.device],
                       capture_output=True, text=True, timeout=60)
    return None
