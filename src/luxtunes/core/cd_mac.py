"""Audio CDs on a Mac (used by cd.py): which drives hold one, its table of
contents, reading its audio, and ejecting it.

A Mac mounts an audio CD by itself, as a folder in /Volumes (its file system
is "cddafs"), so nothing has to be installed:
- the disc is the device the folder is mounted from ("/dev/disk5");
- the folder holds a hidden .TOC.plist with the disc's table of contents: the
  raw table as the drive gives it ("Format 0x02 TOC Data", read here), and the
  same in words ("Sessions", used if the raw table is missing);
- each track is an AIFF file in the folder ("1 Audio Track.aiff"), whose sound
  is the track's audio exactly as on the disc (big-endian 16-bit stereo; read
  here and handed on little-endian, as cdparanoia gives it on Linux);
- `diskutil eject` opens the tray.

The system reads the disc and corrects what it can, so there is no separate
error correction setting here.

Only used on a Mac. No Qt in here.
"""

from __future__ import annotations

import array
import os
import plistlib
import re
import struct
import sys

from luxtunes.core import mac_devices

TOC_FILE = ".TOC.plist"
LEAD_IN = 150
LEADOUT_POINT = 0xA2
READ_BYTES = 2352 * 64


def discs() -> dict[str, str]:
    """{device: folder} for each audio CD mounted ("/dev/disk5": "/Volumes/Audio CD")."""
    return {device: folder for device, folder, filesystem in mac_devices.mounts()
            if filesystem == "cddafs"}


def folder_of(device: str) -> str | None:
    return discs().get(device)


# ---- The table of contents ---------------------------------------------------------------

def parse_raw_toc(data: bytes) -> list[tuple[int, int, bool]]:
    """(track number, start sector, is data) for each track, then the lead-out
    (numbered 0xAA, as cd.toc_from_entries takes them), from a raw "full" table
    of contents: a 4-byte header, then 11 bytes for each entry (session,
    ADR and control, TNO, point, MIN, SEC, FRAME, zero, PMIN, PSEC, PFRAME)."""
    if len(data) < 4:
        raise ValueError("the table of contents is too short")
    length, = struct.unpack_from(">H", data, 0)
    end = min(len(data), 2 + length)
    tracks: dict[int, tuple[int, bool]] = {}
    leadout = None
    for at in range(4, end - 10, 11):
        _, adr_control, _, point, _, _, _, _, pmin, psec, pframe = data[at:at + 11]
        if adr_control >> 4 != 1:                    # only ADR 1 entries give positions
            continue
        lba = (pmin * 60 + psec) * 75 + pframe - LEAD_IN
        if 1 <= point <= 99:
            tracks[point] = (lba, bool(adr_control & 0x04))
        elif point == LEADOUT_POINT:
            leadout = lba                            # (each session's: the last one counts)
    if not tracks or leadout is None:
        raise ValueError("the table of contents lists no tracks")
    entries = [(n, lba, is_data) for n, (lba, is_data) in sorted(tracks.items())]
    return entries + [(0xAA, leadout, False)]


def parse_sessions(sessions: list) -> list[tuple[int, int, bool]]:
    """The same, from the table of contents in words (.TOC.plist's "Sessions")."""
    entries, leadout = [], None
    for session in sessions:
        for track in session.get("Track Array") or []:
            entries.append((int(track["Point"]), int(track["Start Block"]),
                            bool(track.get("Data"))))
        if "Leadout Block" in session:
            leadout = int(session["Leadout Block"])
    if not entries or leadout is None:
        raise ValueError("the table of contents lists no tracks")
    return sorted(entries) + [(0xAA, leadout, False)]


def toc_entries(folder: str) -> list[tuple[int, int, bool]]:
    """The disc's table of contents, from its .TOC.plist; failing that, worked
    out from its tracks' sizes (without the gaps between tracks)."""
    try:
        with open(os.path.join(folder, TOC_FILE), "rb") as handle:
            toc = plistlib.load(handle)
    except (OSError, ValueError, plistlib.InvalidFileException):
        toc = {}
    raw = toc.get("Format 0x02 TOC Data")
    if isinstance(raw, bytes):
        try:
            return parse_raw_toc(raw)
        except ValueError:
            pass
    if isinstance(toc.get("Sessions"), list):
        try:
            return parse_sessions(toc["Sessions"])
        except (KeyError, TypeError, ValueError):
            pass
    return _entries_from_sizes(folder)


def _entries_from_sizes(folder: str) -> list[tuple[int, int, bool]]:
    files = track_files(folder)
    if not files:
        raise OSError(2, "no tracks on the CD")
    entries, at = [], 0
    for number in sorted(files):
        entries.append((number, at, False))
        at += sound_bytes(files[number]) // 2352
    return entries + [(0xAA, at, False)]


# ---- The tracks ------------------------------------------------------------------------

def track_files(folder: str) -> dict[int, str]:
    """{track number: its AIFF file} ("1 Audio Track.aiff")."""
    found = {}
    try:
        names = os.listdir(folder)
    except OSError:
        return found
    for name in names:
        match = re.match(r"^(\d+)\b.*\.aiff?$", name, re.IGNORECASE)
        if match:
            found.setdefault(int(match.group(1)), os.path.join(folder, name))
    return found


def sound_chunk(handle) -> tuple[int, int]:
    """(where the sound starts, how many bytes) in an open AIFF file: its SSND chunk."""
    form = handle.read(12)
    if len(form) < 12 or form[:4] != b"FORM" or form[8:12] not in (b"AIFF", b"AIFC"):
        raise OSError(22, "not an AIFF file")
    while True:
        header = handle.read(8)
        if len(header) < 8:
            raise OSError(22, "the AIFF file has no sound")
        kind, size = header[:4], struct.unpack(">I", header[4:])[0]
        if kind == b"SSND":
            offset, _ = struct.unpack(">II", handle.read(8))
            return handle.tell() + offset, size - 8 - offset
        handle.seek(size + (size & 1), os.SEEK_CUR)


def sound_bytes(path: str) -> int:
    try:
        with open(path, "rb") as handle:
            return sound_chunk(handle)[1]
    except OSError:
        return 0


def to_little_endian(data: bytes) -> bytes:
    """Big-endian 16-bit samples, the other way round."""
    samples = array.array("h", data[:len(data) - len(data) % 2])
    if sys.byteorder == "little":
        samples.byteswap()
        return samples.tobytes()
    return data


class Rip:
    """Reads a track like the cdparanoia process cd.py runs on Linux:
    `stdout.read1` gives the audio in pieces (little-endian), `wait`, `poll`,
    and `kill` work the same way, and `returncode` is 0 when the whole track
    was read."""

    def __init__(self, device: str, number: int):
        folder = folder_of(device)
        if folder is None:
            raise OSError(2, "the CD is no longer in the drive")
        path = track_files(folder).get(number)
        if path is None:
            raise OSError(2, f"track {number} is not on the CD")
        self.handle = open(path, "rb")
        try:
            start, self.left = sound_chunk(self.handle)
            self.handle.seek(start)
        except OSError:
            self.handle.close()
            raise
        self.returncode = None
        self.error = ""
        self.stdout = self

    def read1(self, _size: int = 0) -> bytes:
        if self.returncode is not None or self.left <= 0:
            self._finish(0 if self.returncode is None else self.returncode)
            return b""
        try:
            data = self.handle.read(min(READ_BYTES, self.left))
        except OSError as error:
            self.error = error.strerror or str(error)
            self._finish(1)
            return b""
        if not data:
            self.error = "the track ended early"
            self._finish(1)
            return b""
        self.left -= len(data)
        return to_little_endian(data)

    def _finish(self, code: int) -> None:
        if self.returncode is None:
            self.returncode = code
            self.handle.close()

    def poll(self):
        return self.returncode

    def wait(self):
        if self.returncode is None:
            self._finish(0 if self.left <= 0 else 1)
        return self.returncode

    def kill(self):
        self._finish(-1)


def eject(device: str) -> str | None:
    return mac_devices.eject(device)
