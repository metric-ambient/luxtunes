"""Sponsor segments in podcast episodes, found on this computer, for playback
to skip (Preferences → Playback → "Skip sponsored podcast segments").

Two ways, both offline:

1. Chapters. An episode's own chapter markers (ID3 CHAP frames in an MP3, the
   chapter list in an M4A) whose titles say they are an ad ("Sponsor",
   "Ad break", "Advertisement", "Promo"...).

2. Audio that repeats. Pre-recorded ads are the same audio wherever they run,
   in other episodes of the show and on other shows. Each episode gets an
   audio fingerprint: decoded (FFmpeg) to 8 kHz mono, cut into frames of 368
   ms every 16 ms, and each frame's energy in 33 bands (300 to 2000 Hz)
   turned into 32 bits: whether the difference between neighboring bands
   rose or fell since the previous frame (the classic Haitsma-Kalker
   fingerprint). The same audio gives nearly the same bits even after another
   encoding; other audio gives random ones (half the bits differ).
   Two copies of an ad never start at quite the same moment in each file, so
   frames close together matter: 16 ms apart, two copies are at most 8 ms out
   of step, and their bits still match. To keep memory small, the episodes
   compared against are looked up by every INDEX_STEP-th fingerprint; the
   episode being checked uses all of its own, so one of them still lines up.
   Frames whose 32 bits match exactly between two episodes point to a shared
   stretch at some offset; at that offset the bit differences are measured
   frame by frame, and a stretch of at least MIN_SECONDS where they stay low
   is the same audio in both.

   A show's own theme also repeats. A stretch found only in the show's own
   episodes is taken as its theme (and kept) when it is in at least
   THEME_SHARE of them and sits within EDGE_SECONDS of an episode's start or
   end; anything else that repeats is skipped. Finding an ad too few times
   only means it plays; skipping the show itself would be worse.

Fingerprints are kept in the cache (cache_home()/luxtunes/fingerprints), as
they can always be made again; the segments are kept in the library
(podcast_skips) for playback. Nothing goes online.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import subprocess
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

VERSION = 1                       # bump when the fingerprint or the rules change
RATE = 8000
FRAME = 2944                      # 368 ms
HOP = 128                         # 16 ms: 62.5 fingerprints a second
INDEX_STEP = 4                    # the episodes compared against: every 4th (64 ms)
FPS = RATE / HOP
BANDS = np.geomspace(300, 2000, 34)
MIN_SECONDS = 12                  # shorter repeats (jingles, stingers) are left alone
SMOOTH_SECONDS = 2.0
MATCH_BER = 0.32                  # same audio: under a third of the bits differ (random: half)
MIN_VOTES = 5                     # exact frame matches needed to look at an offset
COMMON = 64                       # a fingerprint value this common (silence) is ignored
THEME_SHARE = 0.8
EDGE_SECONDS = 150
MOST_EPISODES = 80                # the newest episodes compared

SPONSOR_TITLE = re.compile(
    r"\b(sponsors?|sponsored|sponsorship|ads?|ad\s*break|ad\s*read|advert\w*|promo\w*|"
    r"commercials?|paid\s+promotion|brought\s+to\s+you\s+by|word\s+from\s+our)\b",
    re.IGNORECASE)


# ---- Chapters ----------------------------------------------------------------------------

def chapters(path: str, duration_ms: int = 0) -> list[tuple[int, int, str]]:
    """The episode's chapters: (start ms, end ms, title)."""
    suffix = Path(path).suffix.lower()
    try:
        if suffix == ".mp3":
            from mutagen.id3 import ID3
            tags = ID3(path)
            found = []
            for frame in tags.getall("CHAP"):
                title = ""
                for sub in frame.sub_frames.getall("TIT2"):
                    title = str(sub.text[0]) if sub.text else ""
                found.append((int(frame.start_time), int(frame.end_time), title))
            return sorted(found)
        if suffix in (".m4a", ".m4b", ".mp4", ".aac"):
            from mutagen.mp4 import MP4
            listed = getattr(MP4(path), "chapters", None) or []
            starts = [(int(c.start * 1000), c.title or "") for c in listed]
            ends = [s for s, _ in starts[1:]] + [duration_ms or (starts[-1][0] if starts else 0)]
            return [(s, e, t) for (s, t), e in zip(starts, ends)]
    except Exception as error:                     # no tags, or ones mutagen can't read
        log.debug("no chapters in %s: %s", path, error)
    return []


def sponsor_chapters(path: str, duration_ms: int = 0) -> list[tuple[int, int]]:
    """Chapters whose titles say they are an ad."""
    return [(s, e) for s, e, title in chapters(path, duration_ms)
            if e > s and SPONSOR_TITLE.search(title or "")]


# ---- Fingerprints -------------------------------------------------------------------------

def decode(ffmpeg: str, path: str) -> np.ndarray:
    result = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-i", path, "-vn", "-ac", "1",
                             "-ar", str(RATE), "-f", "s16le", "-"],
                            capture_output=True, timeout=1800)
    if result.returncode != 0:
        raise OSError((result.stderr or b"").decode(errors="replace").strip()[-200:]
                      or "FFmpeg could not read it")
    return np.frombuffer(result.stdout, dtype=np.int16).astype(np.float32) / 32768


def _band_edges() -> list[tuple[int, int]]:
    freqs = np.fft.rfftfreq(FRAME, 1 / RATE)
    edges = []
    for low, high in zip(BANDS[:-1], BANDS[1:]):
        a = int(np.searchsorted(freqs, low))
        b = max(a + 1, int(np.searchsorted(freqs, high)))
        edges.append((a, b))
    return edges


EDGES = _band_edges()
WINDOW = np.hanning(FRAME).astype(np.float32)
WEIGHTS = (1 << np.arange(31, -1, -1, dtype=np.uint64)).astype(np.uint64)


def fingerprint(samples: np.ndarray) -> np.ndarray:
    """32-bit fingerprints, FPS a second (one fewer than the frames)."""
    count = (len(samples) - FRAME) // HOP + 1
    if count < 2:
        return np.zeros(0, dtype=np.uint32)
    energies = np.empty((count, len(EDGES)), dtype=np.float32)
    chunk = 4096
    for start in range(0, count, chunk):
        stop = min(count, start + chunk)
        idx = np.arange(start, stop)[:, None] * HOP + np.arange(FRAME)[None, :]
        spectrum = np.abs(np.fft.rfft(samples[idx] * WINDOW, axis=1)) ** 2
        cumulative = np.concatenate([np.zeros((stop - start, 1), np.float32),
                                     np.cumsum(spectrum, axis=1, dtype=np.float64)
                                     .astype(np.float32)], axis=1)
        for band, (a, b) in enumerate(EDGES):
            energies[start:stop, band] = cumulative[:, b] - cumulative[:, a]
    across = energies[:, :-1] - energies[:, 1:]               # (count, 32)
    bits = (across[1:] - across[:-1]) > 0
    return (bits.astype(np.uint64) @ WEIGHTS).astype(np.uint32)


def fingerprint_file(ffmpeg: str, path: str) -> np.ndarray:
    return fingerprint(decode(ffmpeg, path))


# ---- Finding the same audio in two episodes ------------------------------------------------

_POPCOUNT = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


def bit_errors(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    x = np.bitwise_xor(a, b).view(np.uint8).reshape(-1, 4)
    return _POPCOUNT[x].sum(axis=1)


def _runs(mask: np.ndarray, shortest: int) -> list[tuple[int, int]]:
    """[start, end) of each stretch of True at least `shortest` long."""
    edges = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    return [(int(s), int(e)) for s, e in zip(starts, ends) if e - s >= shortest]


def shared_stretches(target: np.ndarray, others: list[np.ndarray]) -> list[tuple[int, int, int]]:
    """Stretches of `target` that are the same audio as part of another episode:
    (start frame, end frame, index in `others`)."""
    if len(target) == 0 or not others:
        return []
    hashes = np.concatenate([o[::INDEX_STEP] for o in others])
    owner = np.concatenate([np.full(len(o[::INDEX_STEP]), i, np.int32)
                            for i, o in enumerate(others)])
    frame = np.concatenate([np.arange(0, len(o), INDEX_STEP, dtype=np.int32) for o in others])
    order = np.argsort(hashes, kind="stable")
    hashes, owner, frame = hashes[order], owner[order], frame[order]
    values, counts = np.unique(hashes, return_counts=True)
    common = set(values[counts > COMMON].tolist())
    left = np.searchsorted(hashes, target, "left")
    right = np.searchsorted(hashes, target, "right")
    hits = right - left
    usable = (hits > 0) & (hits <= COMMON)
    if common:
        usable &= ~np.isin(target, list(common))
    t_frames = np.flatnonzero(usable)
    if len(t_frames) == 0:
        return []
    reps = hits[t_frames]
    t_rep = np.repeat(t_frames, reps)
    within = np.arange(int(reps.sum())) - np.repeat(np.cumsum(reps) - reps, reps)
    pos = np.repeat(left[t_frames], reps) + within
    episode, offset = owner[pos], frame[pos] - t_rep
    key = episode.astype(np.int64) * 10_000_000 + (offset.astype(np.int64) + 5_000_000)
    keys, votes = np.unique(key, return_counts=True)
    found = []
    smooth = max(1, int(SMOOTH_SECONDS * FPS))
    kernel = np.ones(smooth, np.float32) / smooth
    shortest = int(MIN_SECONDS * FPS)
    tried = set()
    for k in keys[votes >= MIN_VOTES]:
        index, off = int(k // 10_000_000), int(k % 10_000_000) - 5_000_000
        if (index, off // 2) in tried:
            continue                                  # (a neighbor offset did it already)
        tried.add((index, off // 2))
        other = others[index]
        errors = np.full(len(target), 32, np.float32)
        for shift in (off - 1, off, off + 1):         # (a frame either way)
            lo, hi = max(0, -shift), min(len(target), len(other) - shift)
            if hi > lo:
                errors[lo:hi] = np.minimum(errors[lo:hi],
                                           bit_errors(target[lo:hi], other[lo + shift:hi + shift]))
        rate = np.convolve(errors / 32, kernel, mode="same")
        for start, end in _runs(rate < MATCH_BER, shortest):
            found.append((start, end, index))
    return found


def merge(segments: list[tuple[int, int]], gap: int = 1500) -> list[tuple[int, int]]:
    """Overlapping or nearly touching segments (ms) as one."""
    merged: list[list[int]] = []
    for start, end in sorted(segments):
        if merged and start <= merged[-1][1] + gap:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged]


def repeated_segments(target: np.ndarray, others: list[tuple[np.ndarray, bool]],
                      duration_s: float) -> list[tuple[int, int]]:
    """The repeating stretches of `target` to skip (ms). others: (fingerprint,
    same show?) for each other episode."""
    stretches = shared_stretches(target, [fp for fp, _ in others])
    same_show = [i for i, (_, own) in enumerate(others) if own]
    by_place: dict[tuple[int, int], set] = {}
    for start, end, index in stretches:
        place = next((p for p in by_place if p[0] < end and start < p[1]), None)
        if place is None:
            by_place[(start, end)] = {index}
        else:
            by_place[place].add(index)
            grown = (min(place[0], start), max(place[1], end))
            if grown != place:
                by_place[grown] = by_place.pop(place)
    skips = []
    for (start, end), indexes in by_place.items():
        elsewhere = any(not others[i][1] for i in indexes)
        start_s, end_s = start / FPS, end / FPS
        near_edge = start_s < EDGE_SECONDS or (duration_s and end_s > duration_s - EDGE_SECONDS)
        share = len(indexes & set(same_show)) / len(same_show) if same_show else 0
        if not elsewhere and near_edge and share >= THEME_SHARE:
            continue                                  # the show's own theme
        skips.append((int(start_s * 1000), int(end_s * 1000)))
    return merge(skips)


# ---- The library ------------------------------------------------------------------------

def cache_folder() -> Path:
    from luxtunes.core.paths import cache_home
    return cache_home() / "luxtunes" / "fingerprints"


def fingerprint_path(track: dict) -> Path:
    name = re.sub(r"[^0-9A-Za-z]", "", str(track.get("persistent_id") or track["id"]))
    return cache_folder() / f"{name}.npy"


def segments(conn: sqlite3.Connection, track_id: int) -> list[tuple[int, int]]:
    """Where playback skips in this episode (ms)."""
    rows = conn.execute("SELECT start_ms, end_ms FROM podcast_skips WHERE track_id = ? "
                        "ORDER BY start_ms", (track_id,)).fetchall()
    return [(int(a), int(b)) for a, b in rows]


def episodes(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT t.id, t.persistent_id, t.location, t.album, t.total_time, t.size, "
        "a.version AS analyzed, a.file_size AS analyzed_size FROM tracks t "
        "LEFT JOIN podcast_analysis a ON a.track_id = t.id WHERE t.media_kind = 'podcast' "
        "ORDER BY COALESCE(t.release_date, t.date_added) DESC LIMIT ?", (MOST_EPISODES,))
    return [dict(r) for r in rows]


def needs_work(conn: sqlite3.Connection) -> bool:
    return any(e["analyzed"] != VERSION or e["analyzed_size"] != e["size"]
               for e in episodes(conn))


def analyze(conn: sqlite3.Connection, ffmpeg: str | None, progress=None, stop=None) -> int:
    """Fingerprint new episodes, then find every episode's sponsor segments
    again (a new episode can show that an older one's audio repeats). Returns
    how many segments there are."""
    from luxtunes.core.paths import find_file
    found = episodes(conn)
    prints: dict[int, np.ndarray] = {}
    cache_folder().mkdir(parents=True, exist_ok=True)
    fresh = [e for e in found if e["analyzed"] != VERSION or e["analyzed_size"] != e["size"]]
    for done, episode in enumerate(found):
        if stop is not None and stop():
            return -1
        path = fingerprint_path(episode)
        stale = episode in fresh
        if not stale and path.exists():
            try:
                prints[episode["id"]] = np.load(path)
                continue
            except (OSError, ValueError):
                pass
        location = find_file(episode.get("location"))
        if location is None or ffmpeg is None:
            continue
        if progress is not None:
            progress(done, len(found))
        try:
            fp = fingerprint_file(ffmpeg, location)
        except (OSError, subprocess.SubprocessError) as error:
            log.info("couldn't fingerprint %s: %s", location, error)
            continue
        np.save(path, fp)
        prints[episode["id"]] = fp
    total = 0
    with conn:
        for episode in found:
            if stop is not None and stop():
                return -1
            location = find_file(episode.get("location"))
            duration_ms = episode.get("total_time") or 0
            skips = [(a, b, "chapter") for a, b in
                     (sponsor_chapters(location, duration_ms) if location else [])]
            fp = prints.get(episode["id"])
            if fp is not None:
                others = [(prints[o["id"]], (o.get("album") or "") == (episode.get("album") or ""))
                          for o in found if o["id"] != episode["id"] and o["id"] in prints]
                skips += [(a, b, "repeat") for a, b in
                          repeated_segments(fp, others, duration_ms / 1000)]
            conn.execute("DELETE FROM podcast_skips WHERE track_id = ?", (episode["id"],))
            conn.executemany("INSERT INTO podcast_skips (track_id, start_ms, end_ms, source) "
                             "VALUES (?, ?, ?, ?)",
                             [(episode["id"], a, b, src) for a, b, src in skips])
            if fp is None:
                continue                  # (looked at again next time: FFmpeg or the file)
            conn.execute("INSERT INTO podcast_analysis (track_id, version, file_size) "
                         "VALUES (?, ?, ?) ON CONFLICT(track_id) DO UPDATE SET "
                         "version = excluded.version, file_size = excluded.file_size",
                         (episode["id"], VERSION, episode.get("size")))
            total += len(skips)
    return total
