"""Finding Android phones plugged in over USB.

On Windows the phones come from Windows Portable Devices instead (wpd.py),
and on a Mac from libmtp (mtp.py); there their storages are PhonePaths
(phonepath.py), and the functions below that deal with the desktop's phone
folders (gvfs) have versions for both.

A phone set to "File transfer" in its USB notification appears in the file
manager. The desktop (gvfs) also makes it available as an ordinary folder,
/run/user/<your user id>/gvfs/mtp:host=<Maker>_<Model>_<serial>, with one
folder per storage inside ("Internal shared storage", an SD card...). LuxTunes
syncs through that folder, so it needs no extra software and no developer
settings on the phone. No Qt in here.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

PREFIX = "mtp:host="
WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"


_logged: set[str] = set()


def _log_once(what: str) -> None:
    """Log the error being handled, with where it happened, once per kind (phones
    are looked for every few seconds)."""
    import traceback
    text = traceback.format_exc()
    if text not in _logged:
        _logged.add(text)
        logging.getLogger(__name__).error("%s:\n%s", what, text)


def gvfs_folder() -> Path:
    """Where GNOME's file manager mounts phones (none on Windows: not supported there yet)."""
    if not hasattr(os, "getuid"):
        return Path(os.devnull) / "gvfs"
    return Path(f"/run/user/{os.getuid()}/gvfs")


@dataclass
class Phone:
    folder: str                       # the gvfs folder for the whole phone
    maker: str = ""
    model: str = ""
    serial: str = ""
    storages: dict = field(default_factory=dict)   # name -> folder ("Internal shared storage")

    @property
    def key(self) -> str:
        """What LuxTunes remembers this phone by (its settings are kept under it)."""
        return f"android:{self.serial or os.path.basename(self.folder)}"

    @property
    def name(self) -> str:
        return self.model or self.maker or "Android device"

    @property
    def model_name(self) -> str:
        return " ".join(part for part in (self.maker, self.model) if part) or "Android device"

    @property
    def uri(self) -> str:
        return "mtp://" + os.path.basename(self.folder)[len(PREFIX):] + "/"

    def storage(self, wanted: str = "", kind: str = "") -> str | None:
        """The folder of the chosen storage: by name, else the same kind
        ("internal" or "removable"), else the phone's own storage."""
        name = self.storage_name(wanted, kind)
        return self.storages[name] if name else None

    def storage_name(self, wanted: str = "", kind: str = "") -> str | None:
        if wanted in self.storages:
            return wanted
        internal = sorted(n for n in self.storages if storage_kind(n) == "internal")
        removable = sorted(n for n in self.storages if storage_kind(n) == "removable")
        if kind == "removable" and removable:
            return removable[0]
        names = internal or removable
        return names[0] if names else None


def storage_kind(name: str) -> str:
    """ "internal" for the phone's own storage, "removable" for an SD card or USB drive."""
    lowered = name.lower()
    return "internal" if "internal" in lowered or "phone" in lowered else "removable"


def parse_host(name: str) -> tuple[str, str, str]:
    """"mtp:host=Google_Pixel_7_28141FDH2000XY" -> ("Google", "Pixel 7", "28141FDH2000XY")."""
    host = name[len(PREFIX):] if name.startswith(PREFIX) else name
    parts = host.split("_")
    if len(parts) < 2:
        return host, "", ""
    serial = parts[-1]
    maker = parts[0]
    model = " ".join(parts[1:-1])
    # Some phones repeat the maker in the model ("SAMSUNG_SAMSUNG_Android_...").
    if model.upper().startswith(maker.upper() + " "):
        model = model[len(maker) + 1:]
    return maker.title() if maker.isupper() else maker, model, serial


def find_phones(folder: Path | None = None) -> list[Phone]:
    """Every Android device the desktop shows right now (unlocked, in File
    transfer mode), and those connected over Wi-Fi (wifi.py). A phone whose
    storage can't be seen yet has no storages."""
    if folder is None:
        return _usb_phones() + _wifi_phones()
    return _usb_phones(folder)


def _wifi_phones() -> list[Phone]:
    from luxtunes.core.android import wifi
    return wifi.connected_phones()


def _usb_phones(folder: Path | None = None) -> list[Phone]:
    if WINDOWS and folder is None:
        try:
            from luxtunes.core.android import wpd
            return wpd.find_phones()
        except Exception:                     # (no comtypes, WPD not there...)
            _log_once("could not look for phones")
            return []
    if MAC and folder is None:
        try:
            from luxtunes.core.android import mtp
            return mtp.find_phones()
        except Exception:
            _log_once("could not look for phones")
            return []
    folder = folder or gvfs_folder()
    phones = []
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except OSError:
        return phones
    for entry in entries:
        if not entry.name.startswith(PREFIX):
            continue
        maker, model, serial = parse_host(entry.name)
        phone = Phone(entry.path, maker, model, serial)
        try:
            for storage in os.scandir(entry.path):
                if storage.is_dir():
                    phone.storages[storage.name] = storage.path
        except OSError:
            pass
        phones.append(phone)
    return phones


def mounted_names(folder: Path | None = None) -> set[str]:
    """The phones' folder names only (cheap: no question to the phones)."""
    if folder is None:
        from luxtunes.core.android import wifi
        return _usb_names() | wifi.names()
    return _usb_names(folder)


def _usb_names(folder: Path | None = None) -> set[str]:
    if WINDOWS and folder is None:
        try:
            from luxtunes.core.android import wpd
            return wpd.phone_ids()
        except Exception:
            _log_once("could not list the phones")
            return set()
    if MAC and folder is None:
        try:
            from luxtunes.core.android import mtp
            return mtp.phone_ids()
        except Exception:
            _log_once("could not list the phones")
            return set()
    try:
        return {n for n in os.listdir(folder or gvfs_folder()) if n.startswith(PREFIX)}
    except OSError:
        return set()


@dataclass
class Space:
    capacity: int
    free: int
    media: int             # what LuxTunes put on it
    photos: int = 0

    @property
    def other(self) -> int:
        return max(0, self.capacity - self.free - self.media)


def space(storage: str | None, media_bytes: int = 0) -> Space:
    if not storage:
        return Space(0, 0, 0)
    from luxtunes.core.android import phonepath
    try:
        total, free = phonepath.disk_usage(storage)
    except OSError:
        return Space(0, 0, media_bytes)
    return Space(total, free, media_bytes)


def eject(phone: Phone) -> str | None:
    """Let go of the phone (it can then be unplugged). Returns an error or None."""
    from luxtunes.core.android import phonepath, wifi
    if wifi.is_wifi(phone):
        wifi.disconnect(phone)
        return None
    if phonepath.is_phone(phone.folder):
        if MAC:
            from luxtunes.core.android import mtp
            mtp.eject(phone)
        else:
            from luxtunes.core.android import wpd
            wpd.eject(phone)
        return None
    if not shutil.which("gio"):
        return "the gio program is missing"
    result = subprocess.run(["gio", "mount", "-u", phone.uri], capture_output=True, text=True,
                            timeout=60)
    if result.returncode != 0:
        return (result.stderr or result.stdout).strip() or "could not let go of the phone"
    return None


def mtp_usb_connected(usb: str = "/sys/bus/usb/devices") -> bool:
    """Is anything plugged in that offers file transfer (MTP)? Cheap: reads
    the USB device list only, so it can be asked every few seconds."""
    try:
        entries = os.listdir(usb)
    except OSError:
        return False
    for name in entries:
        if ":" not in name:                      # interfaces look like 1-2:1.0
            continue
        folder = os.path.join(usb, name)
        try:
            with open(os.path.join(folder, "interface")) as f:
                if "MTP" in f.read():
                    return True
        except OSError:
            pass
        try:
            with open(os.path.join(folder, "bInterfaceClass")) as f:
                if f.read().strip() == "06":     # still image / file transfer
                    return True
        except OSError:
            pass
    return False


def unmounted_phones() -> list[str]:
    """mtp:// addresses of phones the desktop knows about but hasn't opened
    yet (as when it isn't set to open devices by itself)."""
    if WINDOWS or MAC:
        return []                     # (phones are opened by LuxTunes itself there)
    if not mtp_usb_connected() or not shutil.which("gio"):
        return []
    try:
        result = subprocess.run(["gio", "mount", "-li"], capture_output=True, text=True,
                                timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    mounted = {name[len(PREFIX):] for name in _usb_names()}
    found = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith("activation_root=mtp://"):
            uri = line.split("=", 1)[1]
            host = uri[len("mtp://"):].strip("/")
            if host and host not in mounted and uri not in found:
                found.append(uri)
    return found


def problems() -> list[str]:
    """Phones that are plugged in but could not be opened, and why (a Mac only:
    another app may be holding the phone)."""
    if not MAC:
        return []
    try:
        from luxtunes.core.android import mtp
        return mtp.problems()
    except Exception:
        return []


def mount(uri: str) -> str | None:
    """Open a phone (like clicking it in the file manager). Returns an error or None."""
    try:
        result = subprocess.run(["gio", "mount", uri], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        return str(error)
    if result.returncode != 0:
        return (result.stderr or result.stdout).strip() or "could not open the phone"
    return None
