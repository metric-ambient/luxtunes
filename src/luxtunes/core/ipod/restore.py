"""Restore from Firmware: writing Apple's firmware onto an iPod.

Which iPods: the ones whose firmware lives in a hidden first partition of the
iPod's own disk, ahead of the music partition: the iPod (1st to 5.5th
generation), iPod photo and iPod with color display, iPod mini, and iPod nano
(1st generation). For these the firmware file (.ipsw, a zip) holds one
"Firmware-…" image, and restoring the firmware means writing that image to
the start of the hidden partition, which is what iTunes did. The iPod then
installs it the next time it starts. Rockbox's ipodpatcher reads and writes
the same partition.

The later iPods (iPod classic, iPod nano from the 2nd generation, every iPod
shuffle) take their firmware through Apple's own restore mode over USB, with
checks inside the iPod that only iTunes or Finder pass. LuxTunes does not
write firmware to those.

Writing to a disk directly needs an administrator, so the writing is done by
WRITER, a small program run with the administrator's permission: pkexec on
Linux, the Windows administrator prompt (UAC), or the Mac's administrator
password prompt. It is standard-library Python only, and it checks everything
again itself before writing:
- the image is the one LuxTunes extracted (its SHA-256 is passed along);
- the disk has a Windows (MBR) partition table whose first partition is the
  iPod's firmware partition (type 0), and that partition already starts
  with Apple's firmware header, so no other disk is ever written to;
- the image fits in that partition.
After writing it reads the image back and compares it.

The music partition is not touched: songs, playlists, and other files stay.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shlex
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from luxtunes.core.ipod.firmware import Firmware

log = logging.getLogger(__name__)

# iPods whose firmware is a partition image (their UpdaterFamilyID): 1st and 2nd
# generation, 3rd, 4th (and Rev A), photo, color display, 5th (and Rev A), 5.5th,
# mini 1st generation (and Rev A), mini 2nd generation, nano 1st generation
# (and Rev A).
RESTORABLE = frozenset({1, 2, 4, 10, 5, 11, 13, 20, 25, 3, 6, 7, 14, 17})

HEADER = b"{{~~"          # Apple's firmware partition starts with a text "STOP" sign,
MAGIC_AT, MAGIC = 0x100, b"]ih["          # then its directory of images.

WRITER_FLAG = "--luxtunes-firmware-writer"


class RestoreError(Exception):
    """Why the firmware could not be written, in words for the person using LuxTunes."""


def can_restore(firmware: Firmware) -> bool:
    return firmware.updater_family in RESTORABLE


def extract_image(ipsw: str | Path, firmware: Firmware, folder: str | Path) -> Path:
    """The firmware image from inside the .ipsw, saved in folder. The .ipsw must
    already have passed firmware.check_file."""
    try:
        with zipfile.ZipFile(ipsw) as archive:
            names = [n for n in archive.namelist() if n.startswith("Firmware-")]
            if len(names) != 1:
                raise RestoreError("The firmware file does not hold one firmware image.")
            data = archive.read(names[0])
    except (OSError, zipfile.BadZipFile) as error:
        raise RestoreError(f"The firmware file could not be opened ({error}).") from error
    if not data.startswith(HEADER) or data[MAGIC_AT:MAGIC_AT + 4] != MAGIC:
        raise RestoreError("The firmware image inside the file is not one LuxTunes can write.")
    path = Path(folder) / names[0]
    path.write_bytes(data)
    return path


# ---- Which disk the iPod is ----

def disk_of(mountpoint: str) -> str:
    """The whole disk that holds the iPod's music partition: /dev/sdb on Linux,
    \\\\.\\PhysicalDrive2 on Windows, /dev/rdisk3 on a Mac."""
    if sys.platform == "win32":
        return _windows_disk(mountpoint)
    if sys.platform == "darwin":
        return _mac_disk(mountpoint)
    return _linux_disk(mountpoint)


def _linux_disk(mountpoint: str) -> str:
    dev = os.stat(mountpoint).st_dev
    sysfs = Path(f"/sys/dev/block/{os.major(dev)}:{os.minor(dev)}")
    try:
        partition = sysfs.resolve()
    except OSError as error:
        raise RestoreError("LuxTunes could not find the iPod's disk.") from error
    if not (partition / "partition").exists():
        raise RestoreError("The iPod's music partition is not on a partitioned disk.")
    return "/dev/" + partition.parent.name


def _windows_disk(mountpoint: str) -> str:
    import ctypes
    from ctypes import wintypes

    class StorageDeviceNumber(ctypes.Structure):
        _fields_ = [("DeviceType", wintypes.DWORD), ("DeviceNumber", wintypes.DWORD),
                    ("PartitionNumber", wintypes.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    volume = "\\\\.\\" + mountpoint.rstrip("\\/")              # \\.\E:
    handle = kernel32.CreateFileW(volume, 0, 3, None, 3, 0, None)   # no access needed
    if handle in (None, wintypes.HANDLE(-1).value):
        raise RestoreError("LuxTunes could not find the iPod's disk.")
    try:
        number = StorageDeviceNumber()
        returned = wintypes.DWORD()
        ok = kernel32.DeviceIoControl(wintypes.HANDLE(handle), 0x2D1080,  # GET_DEVICE_NUMBER
                                      None, 0, ctypes.byref(number), ctypes.sizeof(number),
                                      ctypes.byref(returned), None)
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(handle))
    if not ok:
        raise RestoreError("LuxTunes could not find the iPod's disk.")
    return f"\\\\.\\PhysicalDrive{number.DeviceNumber}"


def _mac_disk(mountpoint: str) -> str:
    import plistlib
    try:
        out = subprocess.run(["diskutil", "info", "-plist", mountpoint],
                             capture_output=True, check=True).stdout
        whole = plistlib.loads(out)["ParentWholeDisk"]
    except (OSError, subprocess.CalledProcessError, KeyError, ValueError) as error:
        raise RestoreError("LuxTunes could not find the iPod's disk.") from error
    return f"/dev/r{whole}"


# ---- Running the writer with an administrator's permission ----

def write_firmware(mountpoint: str, image: Path) -> str:
    """Write the image to the iPod's firmware partition, asking for an
    administrator's permission. Returns the writer's message on success;
    raises RestoreError otherwise."""
    disk = disk_of(mountpoint)
    sha256 = hashlib.sha256(image.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="luxtunes-restore-") as folder:
        report = Path(folder) / "report.json"
        # Made here, empty, for the writer to fill in. A file the administrator's
        # program makes itself belongs to the Administrators group on Windows,
        # and this folder is open only to its owner (tempfile makes it so), so
        # LuxTunes could not read the writer's report or notes, and could not
        # tell whether the firmware was written. A file made here stays
        # LuxTunes' own when the writer fills it.
        report.write_text("", encoding="utf-8")
        (Path(folder) / "notes.txt").write_text("", encoding="utf-8")
        args = ["--disk", disk, "--image", str(image), "--sha256", sha256,
                "--report", str(report)]
        log.info("writing firmware %s (%d bytes) to %s", image.name, image.stat().st_size, disk)
        outcome = _run_as_administrator(args, Path(folder))
        result = _read_report(report)
        _log_writer_notes(report)
        if result is None:
            if outcome == "declined":
                raise RestoreError("The firmware was not written: the administrator's "
                                   "permission was not given.")
            log.warning("the firmware writer left no report (%s)", outcome or "no details")
            raise RestoreError(
                "LuxTunes could not tell whether the firmware was written, because the "
                f"writer ended without a report ({outcome or 'no details'}). Eject the iPod "
                "and unplug it. If it shows a picture of a cable and then a progress bar, it "
                "is installing the firmware. If it starts as usual, try Restore iPod again.")
    log.info("the firmware writer reported: %s", result)
    if not result.get("ok"):
        raise RestoreError(result.get("message") or "The firmware was not written.")
    return result.get("message", "")


def _read_report(report: Path, seconds: float = 5) -> dict | None:
    """The writer's report, given a few seconds to appear (a file the
    administrator's program just wrote can take a moment to show)."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            if time.monotonic() >= deadline:
                log.info("the writer's report could not be read: %s", error)
                return None
            time.sleep(0.25)


def _log_writer_notes(report: Path) -> None:
    """What the writer noted as it went (in "notes.txt" beside the report), into
    LuxTunes' log: if a restore goes wrong, the log says how far it got."""
    try:
        notes = (report.parent / "notes.txt").read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        log.info("the firmware writer's notes could not be read: %s", error)
        return
    if not notes.strip():
        log.info("the firmware writer left no notes (it may not have started)")
    for line in notes.splitlines():
        log.info("firmware writer: %s", line)


def _writer_file(folder: Path) -> Path:
    path = folder / "luxtunes_firmware_writer.py"
    path.write_text(WRITER, encoding="utf-8")
    return path


def _run_as_administrator(args: list[str], folder: Path) -> str | None:
    """Run the writer as an administrator and wait for it. "declined" if the
    permission was not given; otherwise None or a note for the message."""
    if sys.platform == "win32":
        if getattr(sys, "frozen", False):
            return _windows_runas(sys.executable, [WRITER_FLAG, *args])
        return _windows_runas(sys.executable, ["-I", str(_writer_file(folder)), *args])
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        # (A Mac's /usr/bin/python3 may only offer to install the developer tools.)
        command = [sys.executable, WRITER_FLAG, *args]
    else:
        python = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else "python3"
        command = [python, "-I", str(_writer_file(folder)), *args]
    if sys.platform == "darwin":
        shell = " ".join(shlex.quote(part) for part in command)
        script = 'do shell script "{}" with administrator privileges'.format(
            shell.replace("\\", "\\\\").replace('"', '\\"'))
        done = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
        return "declined" if "-128" in (done.stderr or "") else None
    try:
        done = subprocess.run(["pkexec", *command], capture_output=True)
        return "declined" if done.returncode in (126, 127) else None
    except FileNotFoundError:
        raise RestoreError("LuxTunes asks for the administrator's permission with pkexec, "
                           "which is not installed on this computer.") from None


def _windows_runas(program: str, args: list[str]) -> str | None:
    """Start the program elevated (the Windows administrator prompt) and wait
    for it to end. Every Windows function here gets its argument types: a
    64-bit handle passed without them is cut to 32 bits, and the wait then
    ended at once, before the writer had written its report."""
    import ctypes
    from ctypes import wintypes

    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG),
                    ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                    ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                    ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE),
                    ("hProcess", wintypes.HANDLE)]

    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40                                      # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = program
    info.lpParameters = subprocess.list2cmdline(args)
    info.nShow = 0                                         # SW_HIDE
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    started = time.monotonic()
    log.info("asking for the administrator's permission to run %s %s", program,
             info.lpParameters)
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.get_last_error()
        log.info("the writer was not started (Windows error %d)", error)
        return "declined" if error == 1223 else f"Windows error {error}"   # 1223: cancelled
    if not info.hProcess:
        log.warning("Windows started the writer without a handle to wait on")
        return "Windows did not say when the writer ended"
    try:
        waited = kernel32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)       # INFINITE
        wait_error = ctypes.get_last_error() if waited == 0xFFFFFFFF else 0
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code)):
            code_error = ctypes.get_last_error()
            log.warning("the writer's exit code could not be read (Windows error %d)",
                        code_error)
            return f"its exit code could not be read: Windows error {code_error}"
        log.info("the writer ended after %.1f s: wait result %d (error %d), exit code %d",
                 time.monotonic() - started, waited, wait_error, code.value)
        if waited != 0:                                    # WAIT_OBJECT_0: it ended
            return f"Windows could not wait for it: wait result {waited}, error {wait_error}"
        return None if code.value == 0 else f"the writer's exit code was {code.value}"
    finally:
        kernel32.CloseHandle(info.hProcess)


def run_writer(argv: list[str]) -> int:
    """The packaged Windows or Mac app started with WRITER_FLAG (see __main__.py)."""
    sys.argv = ["luxtunes_firmware_writer", *argv]
    names = {"__name__": "luxtunes_firmware_writer"}
    exec(compile(WRITER, "luxtunes_firmware_writer", "exec"), names)
    return names["main"]()


# The writer, run as an administrator. Standard-library Python only.
WRITER = r'''
import argparse, hashlib, json, os, struct, sys

HEADER, MAGIC_AT, MAGIC = b"{{~~", 0x100, b"]ih["
CHUNK = 1 << 20


def sector_size(disk, f):
    if sys.platform == "win32":
        import ctypes, msvcrt
        geometry = ctypes.create_string_buffer(24)
        returned = ctypes.c_ulong()
        handle = msvcrt.get_osfhandle(f.fileno())
        if ctypes.windll.kernel32.DeviceIoControl(ctypes.c_void_p(handle), 0x70000, None, 0,
                                                  geometry, 24, ctypes.byref(returned), None):
            return struct.unpack_from("<I", geometry.raw, 20)[0]
        return 512
    if not os.path.exists(disk) or os.path.isfile(disk):
        return 512                       # a disk image (LuxTunes' tests)
    import fcntl
    request = 0x40046418 if sys.platform == "darwin" else 0x1268   # DKIOCGETBLOCKSIZE / BLKSSZGET
    try:
        return struct.unpack("I", fcntl.ioctl(f.fileno(), request, b"\0" * 4))[0]
    except OSError:
        return 512


def read_at(f, offset, length, sector):
    start = offset - offset % sector
    end = -(-(offset + length) // sector) * sector
    f.seek(start)
    data = f.read(end - start)
    return data[offset - start:offset - start + length]


def write(args):
    image = open(args.image, "rb").read()
    if hashlib.sha256(image).hexdigest() != args.sha256:
        return "The firmware image changed after LuxTunes checked it. Nothing was written."
    if not image.startswith(HEADER) or image[MAGIC_AT:MAGIC_AT + 4] != MAGIC:
        return "That is not an iPod firmware image. Nothing was written."
    unmount(args.disk)
    with open(args.disk, "r+b", buffering=0) as f:
        sector = sector_size(args.disk, f)
        note("opened the disk; sector size %d" % sector)
        mbr = read_at(f, 0, 512, sector)
        if mbr[:2] == b"ER":
            return ("This iPod is formatted for Mac. LuxTunes can restore only iPods "
                    "formatted for Windows. Nothing was written.")
        if mbr[510:512] != b"\x55\xaa":
            return "The iPod's disk has no partition table LuxTunes knows. Nothing was written."
        kind, = struct.unpack_from("<B", mbr, 446 + 4)
        start, count = struct.unpack_from("<II", mbr, 446 + 8)
        if kind != 0 or start == 0 or count == 0:
            return "The iPod's disk has no firmware partition. Nothing was written."
        # The partition table counts in the disk's sectors; some iPods (the
        # 5.5th generation) use 2048-byte sectors, where tools differ on the
        # unit. Only a place that already holds Apple's firmware header is used.
        place = None
        for unit in dict.fromkeys((sector, 512)):
            here = read_at(f, start * unit, MAGIC_AT + 4, sector)
            if here.startswith(HEADER) and here[MAGIC_AT:MAGIC_AT + 4] == MAGIC:
                place = (start * unit, count * unit)
                break
        if place is None:
            return ("The iPod's firmware partition does not hold Apple's firmware header, "
                    "so LuxTunes does not write to it. Nothing was written.")
        offset, room = place
        note("firmware partition at byte %d, %d bytes long; the image is %d bytes"
             % (offset, room, len(image)))
        padded = image + b"\0" * (-len(image) % sector)
        if len(padded) > room:
            return "The firmware is larger than the iPod's firmware partition. Nothing was written."
        f.seek(offset)
        for at in range(0, len(padded), CHUNK):
            f.write(padded[at:at + CHUNK])
        os.fsync(f.fileno())
        note("written; reading it back")
        if read_at(f, offset, len(image), sector) != image:
            return ("The firmware was written, but reading it back gave something different. "
                    "Try again before you unplug the iPod.")
    return None


def unmount(disk):
    """A Mac does not let a disk be written while its drives are mounted: the
    iPod's music partition is unmounted first (it comes back after the restore)."""
    if sys.platform != "darwin" or not disk.startswith("/dev/r"):
        return
    import subprocess
    whole = "/dev/" + disk[len("/dev/r"):]
    done = subprocess.run(["/usr/sbin/diskutil", "unmountDisk", whole], capture_output=True,
                          text=True)
    note("unmounted %s: %s" % (whole, (done.stdout or done.stderr).strip()))


NOTES = None


def note(text):
    """A line in notes.txt beside the report: LuxTunes copies it into its log."""
    if NOTES is None:
        return
    try:
        with open(NOTES, "a", encoding="utf-8") as out:
            out.write(text + "\n")
    except OSError:
        pass


def main():
    global NOTES
    argv = sys.argv[1:]
    report = argv[argv.index("--report") + 1] if "--report" in argv[:-1] else None
    if report:
        NOTES = os.path.join(os.path.dirname(report), "notes.txt")
    note("started (process %d, Python %s)" % (os.getpid(), sys.version.split()[0]))
    try:
        parser = argparse.ArgumentParser()
        for name in ("--disk", "--image", "--sha256", "--report"):
            parser.add_argument(name, required=True)
        args = parser.parse_args(argv)
        note("writing to %s" % args.disk)
        problem = write(args)
    except OSError as error:
        problem = "The firmware could not be written (%s)." % (error.strerror or error)
    except BaseException as error:                   # (always leave a report)
        problem = "The firmware writer failed (%s: %s)." % (type(error).__name__, error)
    note("finished: %s" % (problem or "written and read back"))
    result = {"ok": problem is None, "message": problem or "The firmware was written."}
    if not report:
        return 2
    try:
        with open(report, "w", encoding="utf-8") as out:
            json.dump(result, out)
    except OSError as error:
        note("the report could not be written: %s" % error)
        return 3
    note("report written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''
