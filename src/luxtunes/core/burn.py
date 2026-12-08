"""Burning a playlist to an audio CD (Linux).

The songs are decoded to CD audio (WAV: 44.1 kHz, 16-bit, stereo) with FFmpeg
in a folder under the cache, then written with cdrskin (or wodim, or
cdrecord) in track-at-once mode, which puts the usual 2-second gap between
songs. The burner's own output ("Track 03:   12 of   40 MB written") gives
the progress. No Qt in here, so it is unit-tested directly.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from luxtunes.core import library
from luxtunes.core.paths import cache_home, find_file

log = logging.getLogger(__name__)

LINUX = sys.platform.startswith("linux")
BURNERS = ("cdrskin", "wodim", "cdrecord")       # the first one installed is used
GAP_SECONDS = 2                                  # between songs (track-at-once)
CD_SECONDS = 79 * 60 + 57                        # what an 80-minute CD-R holds
WAV_BYTES_PER_SECOND = 44100 * 2 * 2
PROGRESS = re.compile(r"Track\s+(\d+):\s+(\d+)\s+of\s+(\d+)\s+MB written")
NO_DISC_WORDS = ("no disk", "no disc", "not blank", "no writable media", "wrong disk",
                 "cannot load media", "medium not present", "is not empty",
                 "no suitable media")


class BurnError(Exception):
    pass


def supported() -> bool:
    """Burning works on Linux (the Windows and Mac versions do not burn yet)."""
    return LINUX


def burner_path() -> str | None:
    if not LINUX:
        return None
    for name in BURNERS:
        path = shutil.which(name)
        if path:
            return path
    return None


# ---- Choosing the songs ------------------------------------------------------------------

@dataclass
class Plan:
    tracks: list[dict]          # what goes on the CD, in order
    skipped: int                # unchecked songs, videos, and missing files
    left_out: int               # songs that come after the CD is full
    seconds: float              # the CD's length, gaps included


def burnable(track: dict) -> bool:
    return (bool(track.get("enabled", 1))
            and track.get("media_kind") in (None, *library.AUDIO_KINDS)
            and find_file(track.get("location")) is not None)


def plan(tracks: list[dict], capacity: float = CD_SECONDS) -> Plan:
    """The songs that fit on one CD, in the playlist's order."""
    usable = [t for t in tracks if burnable(t)]
    chosen: list[dict] = []
    total = 0.0
    for track in usable:
        length = (track.get("total_time") or 0) / 1000 + (GAP_SECONDS if chosen else 0)
        if total + length > capacity:
            break
        chosen.append(track)
        total += length
    return Plan(chosen, len(tracks) - len(usable), len(usable) - len(chosen), total)


# ---- Preparing the audio -----------------------------------------------------------------

def work_folder(seconds: float) -> str:
    """A new folder for the CD audio, after checking there is room for it."""
    parent = cache_home() / "luxtunes"
    parent.mkdir(parents=True, exist_ok=True)
    needed = int(seconds * WAV_BYTES_PER_SECOND * 1.05) + 50_000_000
    free = shutil.disk_usage(parent).free
    if free < needed:
        raise BurnError(f"There is not enough free disk space to prepare the CD "
                        f"(it needs about {needed // 1_000_000:,} MB in {parent}).")
    return tempfile.mkdtemp(prefix="burn-", dir=parent)


def decode(ffmpeg: str, source: str, target: str) -> None:
    """One song as CD audio."""
    result = subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", source, "-map", "0:a:0",
         "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", "-f", "wav", target],
        capture_output=True, text=True, timeout=900)
    if result.returncode != 0 or not os.path.exists(target):
        detail = (result.stderr or "").strip().splitlines()[-1:] or ["FFmpeg failed"]
        raise BurnError(f"LuxTunes could not read “{os.path.basename(source)}”. ({detail[0]})")


def remove_folder(folder: str) -> None:
    shutil.rmtree(folder, ignore_errors=True)


# ---- Writing the CD ----------------------------------------------------------------------

def command(burner: str, device: str, files: list[str]) -> list[str]:
    return [burner, "-v", f"dev={device}", "gracetime=2", "-tao", "-audio", "-pad", "-eject",
            *files]


def total_mb(files: list[str]) -> list[int]:
    """Each file's size in MB, as the burner counts them."""
    return [max(1, round(Path(f).stat().st_size / (1024 * 1024))) for f in files]


def fraction_written(line: str, sizes: list[int]) -> float | None:
    """How much of the CD is written, from one line of the burner's output."""
    match = PROGRESS.search(line)
    if not match or not sizes:
        return None
    track, done, size = (int(g) for g in match.groups())
    before = sum(sizes[:max(0, track - 1)])
    return min(1.0, (before + min(done, size)) / max(1, sum(sizes)))


def explain(output: list[str]) -> str:
    """The burner failed: what to tell the person, with its last words."""
    text = "\n".join(output).lower()
    last = next((line.strip() for line in reversed(output) if line.strip()), "")
    if any(words in text for words in NO_DISC_WORDS):
        return "Put a blank CD-R in the drive, then try again." + (f" ({last})" if last else "")
    if "permission denied" in text or "operation not permitted" in text:
        return ("LuxTunes cannot use the CD drive. Add yourself to the “cdrom” group "
                "(sudo usermod -aG cdrom $USER), then log out and back in.")
    return "The CD could not be burned." + (f" ({last})" if last else "")


def write(burner: str, device: str, files: list[str],
          progress: Callable[[float], None]) -> None:
    """Write the CD (the drive opens when it is done). Raises BurnError."""
    sizes = total_mb(files)
    output: list[str] = []
    try:
        process = subprocess.Popen(command(burner, device, files), stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, bufsize=0)
    except OSError as error:
        raise BurnError(f"The burner could not start. ({error})") from error
    buffer = b""
    while True:
        chunk = process.stdout.read(256)
        if not chunk:
            break
        buffer += chunk
        # Progress lines end in a carriage return (written over each other).
        *lines, buffer = re.split(rb"[\r\n]", buffer)
        for raw in lines:
            line = raw.decode("utf-8", "replace")
            if not line.strip():
                continue
            fraction = fraction_written(line, sizes)
            if fraction is not None:
                progress(fraction)
            else:
                output.append(line)
                log.info("burner: %s", line)
    if buffer.strip():
        output.append(buffer.decode("utf-8", "replace"))
    if process.wait() != 0:
        raise BurnError(explain(output[-30:]))
