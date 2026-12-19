"""How values look in the song list, how columns sort, and how search matches.

Kept free of Qt so it can be tested on its own.
"""

from __future__ import annotations

import unicodedata
from datetime import datetime, timezone

from luxtunes.core import names

_ARTICLES = ("the ", "a ", "an ")


def sort_text(text: str | None) -> str:
    """Text as the lists sort it: case-insensitive, ignoring a leading The/A/An."""
    if not text:
        return ""
    text = text.strip().casefold()
    for article in _ARTICLES:
        if text.startswith(article) and len(text) > len(article):
            return text[len(article):]
    return text


def format_duration(ms: int | None) -> str:
    """180000 -> '3:00'; 3723000 -> '1:02:03'."""
    if ms is None:
        return ""
    seconds = int(round(ms / 1000))
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def format_date(iso_utc: str | None) -> str:
    """'2019-10-07T03:12:11Z' -> '10/6/2019 11:12 PM' (shown in local time)."""
    if not iso_utc:
        return ""
    try:
        moment = datetime.strptime(iso_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return iso_utc
    local = moment.astimezone()
    hour = local.hour % 12 or 12
    suffix = "AM" if local.hour < 12 else "PM"
    return f"{local.month}/{local.day}/{local.year} {hour}:{local.minute:02} {suffix}"


def format_bit_rate(kbps: int | None) -> str:
    return f"{kbps} kbps" if kbps else ""


def library_summary(count: int, total_ms: int, total_bytes: int, of_total: int | None = None,
                    noun: str = "song") -> str:
    """The text at the bottom of the window, e.g. '5,000 songs, 14.2 days, 35.00 GB'.

    With of_total (several songs selected): '12 of 35 songs, 54.8 minutes, 127.7 MB'.
    """
    if (of_total or count) != 1:
        noun = noun[:-1] + "ies" if noun.endswith("y") else noun + "s"   # categories
    seconds = total_ms / 1000
    if seconds >= 86400:
        length = f"{seconds / 86400:.1f} days"
    elif seconds >= 3600:
        length = f"{seconds / 3600:.1f} hours"
    else:
        length = f"{seconds / 60:.1f} minutes"
    size = total_bytes / 1_000_000_000
    size_text = f"{size:.2f} GB" if size >= 1 else f"{total_bytes / 1_000_000:.1f} MB"
    counted = f"{count:,} of {of_total:,}" if of_total is not None else f"{count:,}"
    return f"{counted} {noun}, {length}, {size_text}"


DATE_KEYS = {"date_added", "play_date", "skip_date", "date_modified", "release_date", "purchase_date"}
TEXT_KEYS = {
    "genre", "kind", "composer", "comments", "grouping", "category", "description",
    "show", "episode_id", "equalizer", "sort_name", "sort_artist", "sort_album_artist",
    "sort_album", "sort_composer", "sort_show", "album_artist", "featured_artist", "radio_from",
    "artists",
}


def format_size(size: int | None) -> str:
    """9436350 -> '9.4 MB'."""
    if not size:
        return ""
    if size >= 1_000_000_000:
        return f"{size / 1_000_000_000:.2f} GB"
    return f"{size / 1_000_000:.1f} MB"


def long_duration(ms: int | None) -> str:
    """A total length in words: 3120000 -> '52 min', 4320000 -> '1 hr 12 min'."""
    minutes = round((ms or 0) / 60000)
    if not minutes:
        return "Less than 1 min" if ms else ""
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} hr {minutes} min" if minutes else f"{hours} hr"


def album_totals(tracks: list[dict]) -> list[str]:
    """Under an album in Album List, one per line: how long it is, then (for
    anything but music: podcasts, movies, TV shows, audiobooks, which take far
    more room) how much space it takes. ['1 hr 12 min'], or
    ['3 hr 40 min', '1.52 GB']."""
    length = long_duration(sum(t.get("total_time") or 0 for t in tracks))
    lines = [length] if length else []
    if any((t.get("media_kind") or "music") != "music" for t in tracks):
        size = format_size(sum(t.get("size") or 0 for t in tracks))
        if size:
            lines.append(size)
    return lines


def _n_of_m(number, count) -> str:
    """Track/disc numbers as shown: '3 of 12', or just '3'."""
    if not number:
        return ""
    return f"{number} of {count}" if count else str(number)


def featured_names(text: str | None) -> list[str]:
    """"Ann; Bo" -> ["Ann", "Bo"]. Names are split at semicolons only, so
    "Simon & Garfunkel" and "Tyler, the Creator" stay one name."""
    return names.split_names(text)


def name_with_featured(track: dict) -> str:
    """A song's name followed by its featured artists: "Song (ft. Ann, Bo)"."""
    name = track.get("name") or ""
    featured = featured_names(track.get("featured_artist"))
    return f"{name} (ft. {', '.join(featured)})" if featured else name


LONG_KINDS = ("podcast", "audiobook")


def progress(track: dict) -> float | None:
    """How far into it you are (0 to 1) while its place is remembered and it
    isn't finished; 1 once a podcast or audiobook was played to the end; None
    when there's nothing to show."""
    total = track.get("total_time") or 0
    position = track.get("bookmark_time") or 0
    if track.get("bookmarkable") and total > 0 and 0 < position < total:
        return min(position / total, 0.99)
    if (track.get("media_kind") or "music") in LONG_KINDS and (track.get("play_count") or 0) > 0:
        return 1.0
    return None


def progress_text(track: dict) -> str:
    """"40%", "Played", or "" (the Progress column, and the Podcasts window)."""
    done = progress(track)
    if done is None:
        return ""
    if done >= 1:
        return "Played"
    return f"{max(1, int(done * 100))}%"


HOME_MARKS = {"home": "⌂", "sending": "↑", "here": "○"}
HOME_ORDER = {"⌂": 0, "↑": 1, "○": 2, "": 3}


def home_text(track: dict) -> str:
    """The Home Library column: ⌂ on the Home Library, ↑ waiting to be sent
    there, ○ only on this computer (nothing for podcasts, which stay here)."""
    if (track.get("media_kind") or "music") == "podcast":
        return ""
    from luxtunes.core.home_library import status
    return HOME_MARKS[status(track)]


def display_value(track: dict, key: str) -> str:
    """The text shown in a column for a track."""
    value = track.get(key)
    if key == "name":
        return name_with_featured(track)
    if key == "progress":
        return progress_text(track)
    if key == "home":
        return home_text(track)
    if key == "total_time":
        return format_duration(value)
    if key in DATE_KEYS:
        return format_date(value)
    if key == "bit_rate":
        return format_bit_rate(value)
    if key == "sample_rate":
        return f"{value / 1000:.3f} kHz" if value else ""
    if key == "size":
        return format_size(value)
    if key == "track_number":
        return _n_of_m(value, track.get("track_count"))
    if key == "disc_number":
        return _n_of_m(value, track.get("disc_count"))
    if key == "album_track":            # Album List view's "#" column
        number = track.get("track_number")
        return str(number) if number else ""
    if key in ("play_count", "skip_count", "bpm"):
        return str(value) if value else ""
    if value is None:
        return ""
    return str(value)


# ---- Sorting -------------------------------------------------------------

def _album_key(t: dict) -> tuple:
    return (
        sort_text(t.get("sort_album") or t.get("album")),
        t.get("disc_number") or 0,
        t.get("track_number") or 0,
        sort_text(t.get("sort_name") or t.get("name")),
    )


# Preferences → General → "Group compilations when browsing" (on by default).
GROUP_COMPILATIONS = True


def set_group_compilations(on: bool) -> None:
    global GROUP_COMPILATIONS
    GROUP_COMPILATIONS = bool(on)


def browse_artist(t: dict) -> str:
    """The artist a song is filed under when sorting or browsing by artist:
    its Album Artist (so an album with guest artists stays together). A
    compilation's songs stay together under the compilation's Album Artist,
    or "Various Artists"; with "Group compilations when browsing" off, each
    of its songs goes under its own artist instead."""
    if t.get("compilation"):
        if not GROUP_COMPILATIONS:
            return t.get("sort_artist") or t.get("artist") or ""
        return t.get("sort_album_artist") or t.get("album_artist") or "Various Artists"
    return (t.get("sort_album_artist") or t.get("album_artist")
            or t.get("sort_artist") or t.get("artist") or "")


def _artist_key(t: dict) -> tuple:
    return (sort_text(browse_artist(t)),) + _album_key(t)


def sort_key(key: str):
    """Returns a function giving the sort key for a column.

    Every column falls back to Artist > Album > Disc > Track order for ties.
    """
    if key in ("artist", "album_group"):
        return _artist_key
    if key == "album_track":
        return lambda t: (t.get("disc_number") or 0, t.get("track_number") or 0) + _artist_key(t)
    if key == "album":
        return lambda t: _album_key(t) + _artist_key(t)
    if key == "name":
        return lambda t: (sort_text(t.get("sort_name") or t.get("name")),) + _artist_key(t)
    if key in TEXT_KEYS:
        return lambda t: (sort_text(t.get(key)),) + _artist_key(t)
    if key in DATE_KEYS:
        return lambda t: (t.get(key) or "",) + _artist_key(t)
    if key == "progress":
        return lambda t: (-1 if progress(t) is None else progress(t),) + _artist_key(t)
    if key == "home":
        return lambda t: (HOME_ORDER.get(home_text(t), 3),) + _artist_key(t)
    # Numbers: rating, plays, year, bit rate, time, enabled...
    return lambda t: (t.get(key) or 0,) + _artist_key(t)


# ---- Search --------------------------------------------------------------

SEARCH_FIELDS = ("name", "artist", "album_artist", "album", "composer", "genre", "featured_artist",
                 "artists")


# The search box's menu: All, or just one kind of tag.
SEARCH_SCOPES = {"all": SEARCH_FIELDS, "artist": ("artist", "album_artist", "featured_artist", "artists"),
                 "album": ("album",),
                 "composer": ("composer",), "name": ("name",)}


# Letters that don't split into a plain letter plus an accent.
_PLAIN_LETTERS = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ł": "l", "đ": "d", "ð": "d",
                                "þ": "th", "ı": "i", "ŋ": "n", "ħ": "h"})


def fold(text: str) -> str:
    """Text as search compares it: no case and no accents, so "Lumen" finds
    "Lümen", "Beyonce" finds "Beyoncé" and "sigur ros" finds "Sigur Rós"."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c)).translate(_PLAIN_LETTERS)


def search_words(typed: str) -> list[str]:
    """What's typed in a search box, as the words to look for."""
    return fold(typed).split()


def search_text(track: dict, scope: str = "all") -> str:
    fields = SEARCH_SCOPES.get(scope, SEARCH_FIELDS)
    return fold(" ".join(str(track.get(f) or "") for f in fields))


def matches(search_blob: str, words: list[str]) -> bool:
    """True if every search word appears somewhere in the track's text."""
    return all(word in search_blob for word in words)


# ---- Get Info: start / stop times ("1:08.937") ----------------------------------

def format_time_ms(ms: int | None) -> str:
    """68937 -> '1:08.937' (how Start/Stop Time is shown)."""
    if ms is None:
        return ""
    minutes, rest = divmod(max(0, int(ms)), 60_000)
    return f"{minutes}:{rest // 1000:02}.{rest % 1000:03}"


def parse_time_ms(text: str) -> int | None:
    """'1:08.937', '68.9', '1:08' -> milliseconds; '' -> None. Raises ValueError."""
    text = text.strip()
    if not text:
        return None
    parts = text.split(":")
    if len(parts) > 3:
        raise ValueError(text)
    seconds = float(parts[-1])
    minutes = int(parts[-2]) if len(parts) > 1 else 0
    hours = int(parts[-3]) if len(parts) > 2 else 0
    if seconds < 0 or minutes < 0 or hours < 0:
        raise ValueError(text)
    return round(((hours * 60 + minutes) * 60 + seconds) * 1000)
