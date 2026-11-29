"""Audio CDs on Windows (used by cd.py): the CD drives, whether an audio disc
is in one, its table of contents, reading its audio, and opening the tray.

Windows' own CD driver is asked directly through DeviceIoControl (ctypes), so
nothing has to be installed:
- the drives are the drive letters Windows lists as CD-ROM drives ("D:");
- IOCTL_STORAGE_CHECK_VERIFY2 says whether a disc is in and ready;
- IOCTL_CDROM_READ_TOC gives the table of contents, in minutes, seconds, and
  frames (MSF), turned into sector numbers here;
- IOCTL_CDROM_RAW_READ reads the audio, 2352 bytes per sector (16-bit stereo,
  little-endian), a few sectors at a time;
- IOCTL_STORAGE_MEDIA_REMOVAL and IOCTL_STORAGE_EJECT_MEDIA open the tray.

There is no cdparanoia on Windows. With error correction on, each block is
read twice and read again until two reads agree (up to RETRIES times), which
catches most read errors from a scratched disc. Without it each block is read
once, with a retry only when the drive reports an error.

Only imported on Windows.
"""

from __future__ import annotations

import ctypes
import string
import struct
from ctypes import wintypes

DRIVE_CDROM = 5
GENERIC_READ = 0x80000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 1, 2
OPEN_EXISTING = 3
INVALID_HANDLE = wintypes.HANDLE(-1).value

IOCTL_STORAGE_CHECK_VERIFY2 = 0x2D0800
IOCTL_STORAGE_MEDIA_REMOVAL = 0x2D4804
IOCTL_STORAGE_EJECT_MEDIA = 0x2D4808
IOCTL_CDROM_READ_TOC = 0x24000
IOCTL_CDROM_RAW_READ = 0x2403E
CDDA = 2                                   # TRACK_MODE_TYPE: audio

SECTOR_BYTES = 2352
COOKED_SECTOR = 2048                       # RAW_READ_INFO counts its offset in these
SECTORS_PER_READ = 20                      # drivers refuse much more than 64 KB at once
RETRIES = 5
LEAD_IN = 150

_kernel32 = None


def _k32():
    global _kernel32
    if _kernel32 is None:
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _kernel32.CreateFileW.restype = wintypes.HANDLE
        _kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                          ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                          wintypes.HANDLE]
        _kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p,
                                              wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        _kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    return _kernel32


def drives() -> list[str]:
    """The CD and DVD drives: ["D:", "E:"]."""
    kernel32 = _k32()
    mask = kernel32.GetLogicalDrives()
    return [f"{letter}:" for i, letter in enumerate(string.ascii_uppercase)
            if mask & (1 << i) and kernel32.GetDriveTypeW(f"{letter}:\\") == DRIVE_CDROM]


class Drive:
    """An open CD drive (use with `with`)."""

    def __init__(self, device: str):
        self.handle = _k32().CreateFileW("\\\\.\\" + device.rstrip("\\/"), GENERIC_READ,
                                         FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                                         OPEN_EXISTING, 0, None)
        if self.handle in (None, INVALID_HANDLE):
            raise OSError(ctypes.get_last_error(), f"{device} could not be opened")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        _k32().CloseHandle(self.handle)

    def control(self, code: int, given: bytes | None = None, out_size: int = 0) -> bytes:
        given_buffer = ctypes.create_string_buffer(given, len(given)) if given else None
        out = ctypes.create_string_buffer(out_size) if out_size else None
        returned = wintypes.DWORD()
        ok = _k32().DeviceIoControl(self.handle, code, given_buffer, len(given or b""),
                                    out, out_size, ctypes.byref(returned), None)
        if not ok:
            error = ctypes.get_last_error()
            raise OSError(error, ctypes.FormatError(error).strip())
        return out.raw[:returned.value] if out is not None else b""

    def ready(self) -> bool:
        try:
            self.control(IOCTL_STORAGE_CHECK_VERIFY2)
            return True
        except OSError:
            return False

    def toc_entries(self) -> list[tuple[int, int, bool]]:
        """(track number, start sector, is data) for each track, then the lead-out
        (numbered 0xAA), as cd.toc_from_entries takes them."""
        data = self.control(IOCTL_CDROM_READ_TOC, out_size=4 + 100 * 8)
        return parse_toc(data)

    def read(self, lba: int, count: int) -> bytes:
        info = struct.pack("<qII", lba * COOKED_SECTOR, count, CDDA)
        return self.control(IOCTL_CDROM_RAW_READ, info, count * SECTOR_BYTES)

    def eject(self) -> None:
        try:
            self.control(IOCTL_STORAGE_MEDIA_REMOVAL, b"\0")     # PreventMediaRemoval = FALSE
        except OSError:
            pass
        self.control(IOCTL_STORAGE_EJECT_MEDIA)


def parse_toc(data: bytes) -> list[tuple[int, int, bool]]:
    """CDROM_TOC: length, first and last track, then 8 bytes per track (and one
    for the lead-out): reserved, control (low 4 bits) and ADR, track number,
    reserved, then the address as 0, minutes, seconds, frames."""
    if len(data) < 4:
        raise OSError(0, "the drive gave no track list")
    first, last = data[2], data[3]
    entries = []
    for i in range(last - first + 2):              # each track, then the lead-out
        at = 4 + i * 8
        if at + 8 > len(data):
            break
        control, number = data[at + 1] & 0x0F, data[at + 2]
        minutes, seconds, frames = data[at + 5], data[at + 6], data[at + 7]
        lba = (minutes * 60 + seconds) * 75 + frames - LEAD_IN
        entries.append((number, lba, bool(control & 0x04)))
    return entries


def audio_disc_present(device: str) -> bool:
    try:
        with Drive(device) as drive:
            if not drive.ready():
                return False
            return any(not data for number, _, data in drive.toc_entries() if number != 0xAA)
    except OSError:
        return False


def disc_in(device: str) -> bool:
    try:
        with Drive(device) as drive:
            return drive.ready()
    except OSError:
        return False


def eject(device: str) -> None:
    with Drive(device) as drive:
        drive.eject()


def _read_block(drive: Drive, lba: int, count: int, verify: bool) -> bytes:
    """One block of audio. With verify, two reads must agree."""
    last_error = None
    previous = None
    for _ in range(RETRIES + 1):
        try:
            data = drive.read(lba, count)
        except OSError as error:
            last_error = error
            continue
        if not verify or data == previous:
            return data
        previous = data
    if verify and previous is not None:
        return previous                  # the reads never agreed: keep the last one
    raise last_error or OSError(0, "the drive stopped reading")


class Rip:
    """Reads a track like the cdparanoia process cd.py otherwise runs: `stdout.read1`
    gives the audio in pieces, `wait`, `poll`, and `kill` work the same way, and
    `returncode` is 0 when the whole track was read."""

    def __init__(self, device: str, start: int, sectors: int, verify: bool):
        self.drive = Drive(device)
        self.at, self.end, self.verify = start, start + sectors, verify
        self.returncode = None
        self.error = ""
        self.stdout = self

    def read1(self, _size: int = 0) -> bytes:
        if self.returncode is not None or self.at >= self.end:
            self._finish(0 if self.returncode is None else self.returncode)
            return b""
        count = min(SECTORS_PER_READ, self.end - self.at)
        try:
            data = _read_block(self.drive, self.at, count, self.verify)
        except OSError as error:
            self.error = error.strerror or str(error)
            self._finish(1)
            return b""
        self.at += count
        return data

    def _finish(self, code: int) -> None:
        if self.returncode is None:
            self.returncode = code
            self.drive.__exit__()

    def poll(self):
        return self.returncode

    def wait(self):
        if self.returncode is None:
            self._finish(0 if self.at >= self.end else 1)
        return self.returncode

    def kill(self):
        self._finish(-1)
