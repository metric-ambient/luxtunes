"""Timed lyrics in the LRC format: "[01:23.45]A line of the song".

Used to highlight the line being sung in the Pop-Out Player. A line may carry
several times ("[00:12.00][01:40.00]Chorus"), tags like "[ar:Artist]" are
skipped, and lines without a time are ignored. No Qt in here.
"""

from __future__ import annotations

import bisect
import difflib
import re

TIME = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")


def parse(text: str | None) -> list[tuple[int, str]]:
    """[(milliseconds, line)] in time order; [] if the text has no timed lines."""
    lines = []
    for raw in (text or "").splitlines():
        times = []
        rest = raw.strip()
        while True:
            match = TIME.match(rest)
            if not match:
                break
            minutes, seconds, fraction = match.groups()
            ms = int((fraction or "0").ljust(3, "0")[:3])
            times.append((int(minutes) * 60 + int(seconds)) * 1000 + ms)
            rest = rest[match.end():].lstrip()
        for at in times:
            lines.append((at, rest))
    lines.sort(key=lambda line: line[0])
    return lines


def is_timed(text: str | None) -> bool:
    return bool(parse(text))


def plain(text: str | None) -> str:
    """The words without the times."""
    timed = parse(text)
    if not timed:
        return (text or "").strip()
    return "\n".join(line for _, line in timed).strip()


def line_at(lines: list[tuple[int, str]], position_ms: int) -> int:
    """The index of the line being sung at this moment (-1 before the first)."""
    return bisect.bisect_right([at for at, _ in lines], position_ms) - 1


def _words(text: str) -> list[str]:
    return re.sub(r"[^\w\s]", " ", (text or "").casefold()).split()


def same_words(lyrics: str | None, timed: str | None, at_least: float = 0.8) -> bool:
    """Do these lyrics and the timed ones say much the same (so the timed ones
    can highlight them)?"""
    first, second = _words(lyrics or ""), _words(plain(timed))
    if not first or not second:
        return False
    return difflib.SequenceMatcher(None, first, second, autojunk=False).ratio() >= at_least


# ---- Editing (Get Info → Lyrics) ---------------------------------------------------------

EDIT_TIME = re.compile(r"\s*(\d{1,3}):([0-5]?\d)(?:[.:,](\d{1,3}))?\s*")


def parse_time(text: str) -> int | None:
    """"1:23", "01:23", "1:23.4" or "01:23.45" -> milliseconds; None if it is
    not a time (empty text is not one either)."""
    match = EDIT_TIME.fullmatch(text or "")
    if not match:
        return None
    minutes, seconds, fraction = match.groups()
    ms = int((fraction or "0").ljust(3, "0")[:3])
    return (int(minutes) * 60 + int(seconds)) * 1000 + ms


def format_time(ms: int, hundredths: bool | None = None) -> str:
    """Milliseconds as "01:23", or "01:23.45" when it has hundredths (or when
    asked, as LRC files have them)."""
    ms = max(0, int(ms))
    minutes, rest = divmod(ms, 60_000)
    seconds, millis = divmod(rest, 1000)
    if hundredths is None:
        hundredths = millis // 10 != 0
    text = f"{minutes:02d}:{seconds:02d}"
    return f"{text}.{millis // 10:02d}" if hundredths else text


def build(lines: list[tuple[int | None, str]]) -> str:
    """LRC text from (time or None, line) pairs: lines without a time are left
    out. "" when no line has a time."""
    timed = [f"[{format_time(at, hundredths=True)}]{text.strip()}"
             for at, text in lines if at is not None]
    return "\n".join(timed)


def _key(line: str) -> str:
    return " ".join(_words(line))


def times_for_lines(lines: list[str], timed: str | None) -> list[int | None]:
    """A time for each of these lines (the song's lyrics, one per line) from
    timed lyrics that say much the same: matched line by line in order, so
    lines the timed lyrics lack (blank lines, a heading) get None, and a line
    sung twice gets each of its times in turn."""
    entries = parse(timed)
    result: list[int | None] = [None] * len(lines)
    if not entries:
        return result
    ours = [_key(line) for line in lines]
    theirs = [_key(text) for _, text in entries]
    matcher = difflib.SequenceMatcher(None, ours, theirs, autojunk=False)
    for tag, a1, a2, b1, b2 in matcher.get_opcodes():
        if tag == "equal" or (tag == "replace" and a2 - a1 == b2 - b1):
            for offset in range(a2 - a1):
                if ours[a1 + offset]:                    # (never a blank line)
                    result[a1 + offset] = entries[b1 + offset][0]
    return result
