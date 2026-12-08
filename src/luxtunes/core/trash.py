"""Moving files to the Trash (gio trash; on Windows, the Recycle Bin; on a
Mac, the Finder's Trash), saying why when it can't.

The desktop's Trash works per drive: on another drive the file goes to a
.Trash-<your user number> folder at the top of that drive, which needs to be
allowed there. Some drives (e.g. mounted by the system under /mnt with the top
folder owned by root) have no Trash LuxTunes can use; then the file stays.

On Windows only a computer's own drives have a Recycle Bin: Windows would
delete a file on a USB drive or network share for good instead, so there the
file stays too.

On a Mac the Finder's own way is used (mac_devices.move_to_trash), so a file
on another drive goes to that drive's Trash, as it does in the Finder.

No Qt in here.
"""

from __future__ import annotations

import os
import subprocess

from luxtunes.core.paths import MAC, WINDOWS, find_file

NO_TRASH = "no_trash"          # the drive has no Trash that can be used
MISSING = "missing"            # the file isn't where the library says
FAILED = "failed"              # anything else (permissions, ...)


def _mount_of(path: str) -> str:
    path = os.path.realpath(path)
    while not os.path.ismount(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return path


def explain(location: str | None, kind: str, message: str = "") -> str:
    """What to tell you about a file that wasn't moved to the Trash."""
    if kind == MISSING:
        return (f"It could not be found at “{location or 'no location'}”. It may have been moved, "
                "renamed, or deleted already, or its drive is not connected.")
    if kind == NO_TRASH:
        return (f"The drive it is on (“{_mount_of(location)}”) has no Trash LuxTunes can use, "
                "so the file was left where it is.")
    return f"It could not be moved to the Trash: {message or 'unknown error'}."


def move_to_trash(location: str | None) -> tuple[str, str] | None:
    """Move a song's file to the Trash. None if it worked, else (kind, gio's message)."""
    path = find_file(location)
    if path is None:
        return MISSING, ""
    if WINDOWS:
        return _recycle(path)
    if MAC:
        return _mac_trash(path)
    try:
        done = subprocess.run(["gio", "trash", path], capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        return FAILED, "the “gio” command is not installed"
    except (OSError, subprocess.SubprocessError) as error:
        return FAILED, str(error)
    if done.returncode == 0:
        return None
    message = (done.stderr or "").strip().splitlines()
    message = message[-1] if message else f"gio exited with {done.returncode}"
    # gio's message starts "gio: file:///…: "; keep what it says after that.
    if message.startswith("gio: ") and ": " in message[5:]:
        message = message[5:].split(": ", 1)[1]
    lowered = message.lower()
    if "trash" in lowered and ("not supported" in lowered or "unable to find or create" in lowered
                               or "trash directory" in lowered):
        return NO_TRASH, message
    if not os.path.exists(path):
        return MISSING, message
    return FAILED, message


def _mac_trash(path: str) -> tuple[str, str] | None:
    from luxtunes.core import mac_devices
    problem = mac_devices.move_to_trash(path)
    if problem is None:
        return None
    if not os.path.exists(path):
        return MISSING, problem
    if "trash" in problem.lower():
        return NO_TRASH, problem
    return FAILED, problem


# ---- Windows: the Recycle Bin ----------------------------------------------------------------

DRIVE_FIXED = 3                 # GetDriveTypeW: a drive inside the computer


def _drive_type(path: str) -> int:
    import ctypes
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    if not drive or drive.startswith("\\\\"):         # a network share (\\server\share)
        return 4
    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\")


def _shell_recycle(path: str) -> int:
    """The Recycle Bin, through Windows' own file operation (as File Explorer's Delete).
    Returns its result code: 0 when it worked."""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = (
        3, 0x4, 0x10, 0x40, 0x400)
    operation = SHFILEOPSTRUCTW(
        wFunc=FO_DELETE, pFrom=os.path.abspath(path) + "\0",       # (a list: two zeros at its end)
        fFlags=FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI)
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    return result or (1 if operation.fAnyOperationsAborted else 0)


def _recycle(path: str) -> tuple[str, str] | None:
    if _drive_type(path) != DRIVE_FIXED:
        return NO_TRASH, "only a computer's own drives have a Recycle Bin"
    try:
        result = _shell_recycle(path)
    except OSError as error:
        return FAILED, str(error)
    if result == 0 and not os.path.exists(path):
        return None
    if not os.path.exists(path):
        return MISSING, ""
    return FAILED, f"Windows could not move it (error {result:#x})"


def delete_permanently(location: str | None) -> str | None:
    """Delete a file for good (only after you've said so). None if it worked."""
    path = find_file(location)
    if path is None:
        return "it could not be found"
    try:
        os.remove(path)
    except OSError as error:
        return error.strerror or str(error)
    return None
