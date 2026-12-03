"""Audio CDs on Windows (core/cd_windows.py), with a made-up drive in place of
Windows' CD driver: the track list, reading with and without error
correction, and a whole track ripped and encoded through cd.py."""

import array
import math
import struct
import subprocess
import sys

import pytest

from luxtunes.core import cd, cd_windows, encoders
from test_cd import needs_ffmpeg


def toc_bytes(tracks, leadout):
    """CDROM_TOC as Windows gives it: (number, start sector, is data) per track."""
    def msf(lba):
        lba += cd_windows.LEAD_IN
        return lba // (75 * 60), lba // 75 % 60, lba % 75

    entries = [*tracks, (0xAA, leadout, False)]
    data = bytearray(struct.pack(">H", 2 + len(entries) * 8) + bytes([tracks[0][0], tracks[-1][0]]))
    for number, lba, is_data in entries:
        data += bytes([0, 0x10 | (0x04 if is_data else 0), number, 0, 0, *msf(lba)])
    return bytes(data)


def test_the_track_list_becomes_the_same_toc_as_on_linux():
    tracks = [(1, 0, False), (2, 15_000, False), (3, 40_000, True)]          # a CD-Extra
    entries = cd_windows.parse_toc(toc_bytes(tracks, 60_000))
    assert entries == [(1, 0, False), (2, 15_000, False), (3, 40_000, True),
                       (0xAA, 60_000, False)]
    toc = cd.toc_from_entries(entries)
    assert (toc.first, toc.last, toc.offsets) == (1, 2, [150, 15_150])
    assert toc.leadout == 40_000 - cd.DATA_GAP + 150


def tone(sectors, start=0):
    """A 440 Hz tone, little-endian 16-bit stereo, as a CD's sectors."""
    frames = sectors * cd_windows.SECTOR_BYTES // 4
    samples = array.array("h", [int(8000 * math.sin(2 * math.pi * 440 * (start + i) / 44100))
                                for i in range(frames) for _ in (0, 1)])
    return samples.tobytes()


class FakeDrive:
    reads = []
    flaky = set()                      # sectors whose first read comes back wrong

    def __init__(self, device):
        self.device = device

    def __exit__(self, *exc):
        pass

    def read(self, lba, count):
        FakeDrive.reads.append((lba, count))
        data = tone(count, lba * cd_windows.SECTOR_BYTES // 4)
        if lba in FakeDrive.flaky:
            FakeDrive.flaky.discard(lba)
            return bytes(len(data))
        return data


@pytest.fixture
def drive(monkeypatch):
    FakeDrive.reads, FakeDrive.flaky = [], set()
    monkeypatch.setattr(cd_windows, "Drive", FakeDrive)
    return FakeDrive


def read_all(rip):
    out = bytearray()
    while chunk := rip.stdout.read1():
        out += chunk
    return bytes(out)


def test_reading_a_track_in_blocks(drive):
    rip = cd_windows.Rip("D:", 100, 45, verify=False)
    data = read_all(rip)
    assert rip.wait() == 0 and len(data) == 45 * cd_windows.SECTOR_BYTES
    assert drive.reads == [(100, 20), (120, 20), (140, 5)]


def test_error_correction_reads_until_two_reads_agree(drive):
    drive.flaky = {120}
    data = read_all(cd_windows.Rip("D:", 100, 40, verify=True))
    assert data == tone(40, 100 * cd_windows.SECTOR_BYTES // 4)
    assert drive.reads.count((120, 20)) == 3          # wrong, right, right again
    assert drive.reads.count((100, 20)) == 2


@needs_ffmpeg
def test_a_track_is_ripped_and_encoded_on_windows(tmp_path, monkeypatch, drive):
    monkeypatch.setattr(cd, "WINDOWS", True)
    track = cd.CdTrack(2, 75 * 3, "Tone")
    target = str(tmp_path / "tone.mp3")
    cd.rip_and_encode("D:", track, encoders.ImportSettings(), target, start=150 + 1000)
    assert drive.reads[0] == (1000, 20)                 # the lead-in is not read
    decoded = subprocess.run(["ffmpeg", "-v", "error", "-i", target, "-f", "s16le", "-ac", "1",
                              "-"], capture_output=True, check=True).stdout
    samples = array.array("h", decoded[:len(decoded) - len(decoded) % 2])
    music = samples[4410:44100 * 2]
    crossings = sum(1 for a, b in zip(music, music[1:]) if (a < 0) != (b < 0))
    assert 800 < crossings / (len(music) / 44100) < 960


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in FFmpeg is a shell script")
def test_ffmpeg_stopping_says_why_not_broken_pipe(tmp_path, monkeypatch, drive):
    """An FFmpeg that stops at once (as one without the raw audio reader did)
    gives its own message, not "[Errno 32] Broken pipe"."""
    import sys
    from luxtunes.core import paths
    fake = tmp_path / "fake_ffmpeg.py"
    fake.write_text("import sys\nsys.stderr.write(\"Unknown input format: 's16le'\\n\")\n"
                    "sys.exit(1)\n")
    launcher = tmp_path / "ffmpeg"
    launcher.write_text(f"#!/bin/sh\nexec \"{sys.executable}\" \"{fake}\" \"$@\"\n")
    launcher.chmod(0o755)
    monkeypatch.setattr(paths, "find_program", lambda name: str(launcher))
    monkeypatch.setattr(cd, "WINDOWS", True)
    track = cd.CdTrack(1, 75 * 60, "Long")
    with pytest.raises(cd.CdError, match="Unknown input format: 's16le'"):
        cd.rip_and_encode("D:", track, encoders.ImportSettings(), str(tmp_path / "x.mp3"),
                          start=150)
