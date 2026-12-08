"""Drives and USB devices on Windows, for finding iPods: which drive letters
there are (and their file system), which Apple USB devices are plugged in
(their product id and serial number, which on an iPod is its FireWire GUID),
and ejecting a drive. Uses Windows' own libraries through ctypes; nothing to
install. Only imported on Windows."""

from __future__ import annotations

import ctypes
import logging
import re
import string
import subprocess
import time
from ctypes import wintypes

log = logging.getLogger(__name__)

DRIVE_REMOVABLE, DRIVE_FIXED = 2, 3
DIGCF_PRESENT, DIGCF_ALLCLASSES = 0x02, 0x04
APPLE = "05AC"


def drives() -> list[tuple[str, str, str]]:
    """(device, mountpoint, file system) for each drive letter in use: ("E:", "E:\\\\", "vfat")."""
    kernel32 = ctypes.windll.kernel32
    mask = kernel32.GetLogicalDrives()
    found = []
    for i, letter in enumerate(string.ascii_uppercase):
        if not mask & (1 << i):
            continue
        root = f"{letter}:\\"
        if kernel32.GetDriveTypeW(root) not in (DRIVE_REMOVABLE, DRIVE_FIXED):
            continue
        name = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        old_mode = kernel32.SetErrorMode(1)        # no "insert a disk" box for empty readers
        try:
            ok = kernel32.GetVolumeInformationW(root, name, 261, None, None, None, fs, 261)
        finally:
            kernel32.SetErrorMode(old_mode)
        if not ok:
            continue
        kind = {"FAT32": "vfat", "FAT": "vfat", "EXFAT": "exfat", "NTFS": "ntfs"}.get(
            fs.value.upper(), fs.value.lower())
        found.append((f"{letter}:", root, kind))
    return found


class _DevInfoData(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("ClassGuid", ctypes.c_byte * 16),
                ("DevInst", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]


def present_usb_devices() -> list[str]:
    """Instance ids of the USB devices plugged in now ("USB\\\\VID_05AC&PID_1261\\\\000A27…")."""
    setupapi = ctypes.windll.setupapi
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND,
                                              wintypes.DWORD]
    setupapi.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wintypes.DWORD,
                                               ctypes.POINTER(_DevInfoData)]
    setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p,
                                                     ctypes.POINTER(_DevInfoData),
                                                     wintypes.LPWSTR, wintypes.DWORD,
                                                     ctypes.POINTER(wintypes.DWORD)]
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    handle = setupapi.SetupDiGetClassDevsW(None, "USB", None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
    if not handle or handle == ctypes.c_void_p(-1).value:
        return []
    found = []
    try:
        index = 0
        while True:
            data = _DevInfoData()
            data.cbSize = ctypes.sizeof(_DevInfoData)
            if not setupapi.SetupDiEnumDeviceInfo(handle, index, ctypes.byref(data)):
                break
            buffer = ctypes.create_unicode_buffer(512)
            if setupapi.SetupDiGetDeviceInstanceIdW(handle, ctypes.byref(data), buffer, 512, None):
                found.append(buffer.value)
            index += 1
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(handle)
    return found


def apple_devices(instance_ids: list[str] | None = None) -> list[tuple[str, str]]:
    """(USB product id, serial) of each Apple device plugged in, e.g. ("1261", "000A27…")."""
    ids = present_usb_devices() if instance_ids is None else instance_ids
    found = []
    for instance in ids:
        match = re.match(r"USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})\\([^\\&]+)$", instance.upper())
        if match and match.group(1) == APPLE:
            found.append((match.group(2).lower(), match.group(3)))
    return found


def ipod_usb_details() -> tuple[str, str]:
    """The plugged-in iPod's (USB product id, serial), if there's one Apple device
    that looks like an iPod (several: the first; LuxTunes reads SysInfo too)."""
    try:
        devices = apple_devices()
    except OSError as error:
        log.debug("couldn't list USB devices: %s", error)
        return "", ""
    for product, serial in devices:
        if len(serial) == 16 and all(c in string.hexdigits for c in serial):
            return product, serial
    return devices[0] if devices else ("", "")


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class _InterfaceData(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("InterfaceClassGuid", _Guid),
                ("Flags", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]


class _DeviceNumber(ctypes.Structure):
    _fields_ = [("DeviceType", wintypes.DWORD), ("DeviceNumber", wintypes.DWORD),
                ("PartitionNumber", wintypes.DWORD)]


GUID_DEVINTERFACE_DISK = (0x53F56307, 0xB6BF, 0x11D0, (0x94, 0xF2, 0x00, 0xA0, 0xC9, 0x1E,
                                                       0xFB, 0x8B))
IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x2D1080
DIGCF_DEVICEINTERFACE = 0x10
VETO = {1: "a legacy device", 2: "it is busy being closed", 3: "a program is using it",
        4: "a Windows service is using it", 5: "it is busy: something still has it open",
        6: "another device",
        7: "its driver", 12: "missing rights"}


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                  ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k


def _device_number(path: str) -> int | None:
    """The disk number of a volume ("\\\\.\\E:") or a disk's device path."""
    k = _kernel32()
    handle = k.CreateFileW(path, 0, 3, None, 3, 0, None)       # no access needed; share all
    if handle in (None, wintypes.HANDLE(-1).value):
        return None
    try:
        number = _DeviceNumber()
        returned = wintypes.DWORD()
        if not k.DeviceIoControl(handle, IOCTL_STORAGE_GET_DEVICE_NUMBER, None, 0,
                                 ctypes.byref(number), ctypes.sizeof(number),
                                 ctypes.byref(returned), None):
            return None
        return number.DeviceNumber
    finally:
        k.CloseHandle(handle)


def _disk_devinst(number: int) -> int | None:
    """The Plug and Play device node of disk `number` (what Safely Remove ejects)."""
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(_Guid), wintypes.LPCWSTR,
                                              wintypes.HWND, wintypes.DWORD]
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                     ctypes.POINTER(_Guid), wintypes.DWORD,
                                                     ctypes.POINTER(_InterfaceData)]
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(_InterfaceData), ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_DevInfoData)]
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    d1, d2, d3, d4 = GUID_DEVINTERFACE_DISK
    guid = _Guid(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))
    handle = setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None,
                                           DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if not handle or handle == ctypes.c_void_p(-1).value:
        return None
    try:
        index = 0
        while True:
            interface = _InterfaceData()
            interface.cbSize = ctypes.sizeof(_InterfaceData)
            if not setupapi.SetupDiEnumDeviceInterfaces(handle, None, ctypes.byref(guid), index,
                                                        ctypes.byref(interface)):
                return None
            index += 1
            needed = wintypes.DWORD()
            setupapi.SetupDiGetDeviceInterfaceDetailW(handle, ctypes.byref(interface), None, 0,
                                                      ctypes.byref(needed), None)
            if not needed.value:
                continue
            detail = ctypes.create_string_buffer(needed.value)
            # SP_DEVICE_INTERFACE_DETAIL_DATA_W: cbSize is 8 in 64-bit Windows, 6 in 32-bit.
            ctypes.c_uint32.from_buffer(detail).value = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 \
                else 6
            info = _DevInfoData()
            info.cbSize = ctypes.sizeof(_DevInfoData)
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                    handle, ctypes.byref(interface), detail, needed, None, ctypes.byref(info)):
                continue
            path = ctypes.wstring_at(ctypes.addressof(detail) + 4)
            if _device_number(path) == number:
                return info.DevInst
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(handle)


def safely_remove(mountpoint: str) -> str | None:
    """Eject the drive as "Safely Remove Hardware" does: Windows lets go of the
    whole USB device (an iPod then shows "OK to disconnect"). None, or why not."""
    number = _device_number("\\\\.\\" + mountpoint.rstrip("\\/")[:2])
    if number is None:
        return "Windows did not say which disk the iPod is"
    devinst = _disk_devinst(number)
    if devinst is None:
        return "Windows did not find the iPod's disk"
    cfgmgr = ctypes.WinDLL("cfgmgr32")
    cfgmgr.CM_Get_Parent.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
                                     wintypes.ULONG]
    cfgmgr.CM_Request_Device_EjectW.argtypes = [wintypes.DWORD, ctypes.POINTER(ctypes.c_int),
                                                wintypes.LPWSTR, wintypes.ULONG, wintypes.ULONG]
    parent = wintypes.DWORD()
    target = parent.value if cfgmgr.CM_Get_Parent(ctypes.byref(parent), devinst, 0) == 0 \
        else devinst
    reason = ""
    for attempt in range(4):
        veto = ctypes.c_int(0)
        name = ctypes.create_unicode_buffer(260)
        result = cfgmgr.CM_Request_Device_EjectW(target, ctypes.byref(veto), name, 260, 0)
        if result == 0 and veto.value == 0:
            return None
        reason = VETO.get(veto.value, f"code {result}/{veto.value}")
        if name.value:
            reason += f": {name.value}"
        time.sleep(0.5 * (attempt + 1))              # (often the system finishing up)
    return f"Windows would not let go of the iPod ({reason})"


def eject(mountpoint: str) -> str | None:
    """Eject the drive. Windows' own Safely Remove first; Explorer's Eject (in
    PowerShell) if that cannot be used. None, or what went wrong."""
    try:
        problem = safely_remove(mountpoint)
    except OSError as error:
        problem = str(error)
    if problem is None:
        return None
    log.info("Safely Remove did not eject %s (%s); trying Explorer's Eject", mountpoint, problem)
    if problem.startswith("Windows would not let go"):
        return problem                    # (Explorer would be refused the same way)
    return _explorer_eject(mountpoint)


def _explorer_eject(mountpoint: str) -> str | None:
    """Eject the drive as Explorer's Eject does. None, or what went wrong."""
    letter = mountpoint.rstrip("\\/")[:2]
    script = ("$d=(New-Object -ComObject Shell.Application).Namespace(17).ParseName('"
              + letter + "'); if ($d) { $d.InvokeVerb('Eject') } else { exit 1 }")
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                 script], capture_output=True, text=True, timeout=60,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        return str(error)
    if result.returncode != 0:
        return (result.stderr or result.stdout).strip() or "could not eject the iPod"
    return None
