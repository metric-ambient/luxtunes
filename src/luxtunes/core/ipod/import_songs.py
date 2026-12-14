"""Adding an iPod's songs to the library: for an iPod last synced with
another computer (or another library), whose songs aren't in this one.

Only songs that aren't in the library already are offered: not the same song
(the iPod's database id is the library song's persistent ID, which is how a
sync knows its own songs), and not a copy of one (same name, artist and album,
and about the same length, whatever the file type).

Song files on the iPod that its database does not list (put there by other
software, such as a firmware that plays FLAC or Rockbox) are offered too,
with the details from their own tags.

Each song left out is logged with the reason (at debug level, so in the log
of the check, see sync_log), with a count for each reason.

Each new song's file is copied from the iPod into the LuxTunes Media folder,
filed like any added song, and keeps what the iPod knew about it: plays,
skips, rating, when it was added and last played. Its persistent ID is the
iPod's id for it, so the next sync sees the iPod's copy as the same song
instead of removing it and copying it again. Nothing on the iPod changes, so
iPods that can only be read (formatted for Mac) work too.

The iPod is read with LuxTunes' own engine (itdb/), opened only to read, so
any iPod will do.
"""

from __future__ import annotations

import logging
import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from luxtunes.core import add_files, library, organize

log = logging.getLogger(__name__)

PROTECTED = (".m4p",)            # iTunes Store copy protection: can't play on Linux
# Inside iPod_Control only its Music folder holds songs: the rest is the iPod's
# own (its database, artwork, and games, whose sound effects are .wav and .m4a
# files). Photos at the iPod's root holds full-size photos, and Reprise (or
# Revola) RepriseOS's extensions, apps, and games. Lower case.
SONG_FOLDERS_IN_CONTROL = ("music",)
NOT_SONGS = ("photos", "reprise", "revola")

# Why a song is left out (Skipped.reason).
IN_LIBRARY = "already in the library (same song)"
COPY = "a copy of a library song (same name, artist, album, and length)"
TWICE = "on the iPod twice (same name, artist, album, and length)"
COPY_PROTECTED = "copy-protected (iTunes Store)"
UNPLAYABLE = "a file type LuxTunes cannot play"
NO_FILE = "listed in the iPod's database, but its file is not there"


@dataclass
class IPodSong:
    path: str                        # the file on the iPod
    dbid: int                        # the iPod's id for it
    fields: dict                     # name, artist, album… as the iPod's database has them
    stats: dict = field(default_factory=dict)   # play_count, rating, date_added…
    listed: bool = True              # in the iPod's database (False: a file found on it)


@dataclass
class Skipped:
    song: IPodSong
    reason: str
    track_id: int | None = None      # the library song it is a copy of


@dataclass
class ImportResult:
    added: list[int] = field(default_factory=list)
    already: int = 0                 # turned out to be in the library after all
    failed: list[str] = field(default_factory=list)
    stopped: bool = False


def _iso(unix) -> str | None:
    try:
        unix = int(unix or 0)
    except (TypeError, ValueError):
        return None
    if unix <= 0:
        return None
    return datetime.fromtimestamp(unix, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def persistent_id(dbid: int) -> str | None:
    return f"{dbid:016X}" if dbid else None


# ---- What's on the iPod -----------------------------------------------------------------

def read_songs(db, missing: list | None = None) -> list[IPodSong]:
    """Every song in the iPod's database whose file is there. missing gets a
    Skipped for each one whose file is not."""
    from luxtunes.core.ipod.itdb import itunesdb
    from luxtunes.core.ipod.sync import get_str
    kinds = {itunesdb.MEDIATYPE_MOVIE: "movie", itunesdb.MEDIATYPE_PODCAST: "podcast",
             itunesdb.MEDIATYPE_AUDIOBOOK: "audiobook", itunesdb.MEDIATYPE_TVSHOW: "tvshow",
             itunesdb.MEDIATYPE_MUSICVIDEO: "movie"}
    songs = []
    for pointer in db.tracks():
        path = db.file_of(pointer)
        t = pointer.contents
        text = lambda name: (get_str(t, name) or "").strip() or None   # noqa: E731
        if not path or not os.path.isfile(path):
            if missing is not None:
                where = path or (getattr(t, "ipod_path", None) or "").replace(":", "/")
                missing.append(Skipped(IPodSong(where, int(t.dbid or 0), {
                    "name": text("title"), "artist": text("artist"), "album": text("album"),
                    "total_time": t.tracklen or None}), NO_FILE))
            continue
        kind = next((k for bit, k in kinds.items() if t.mediatype & bit), "music")
        fields = {
            "name": text("title"), "artist": text("artist"), "album": text("album"),
            "album_artist": text("albumartist"), "genre": text("genre"),
            "composer": text("composer"), "comments": text("comment"),
            "grouping": text("grouping"), "year": t.year or None,
            "track_number": t.track_nr or None, "track_count": t.tracks or None,
            "disc_number": t.cd_nr or None, "disc_count": t.cds or None,
            "bpm": t.BPM or None, "total_time": t.tracklen or None,
            "compilation": 1 if t.compilation else None,
            "show": text("tvshow"), "season": t.season_nr or None,
            "episode_number": t.episode_nr or None, "episode_id": text("tvepisode"),
        }
        stats = {
            "media_kind": kind,
            "play_count": int(t.playcount or 0), "play_date": _iso(t.time_played),
            "skip_count": int(t.skipcount or 0), "skip_date": _iso(t.last_skipped),
            "rating": int(t.rating or 0), "date_added": _iso(t.time_added),
            "bookmark_time": int(t.bookmark_time or 0) or None,
        }
        songs.append(IPodSong(path, int(t.dbid or 0), fields, stats))
    return songs


def read_ipod(mountpoint: str, missing: list | None = None) -> list[IPodSong]:
    """The iPod's songs: those in its database, then song files it does not
    list. missing: as for read_songs."""
    from luxtunes.core.ipod.itdb import database
    with database.Database(mountpoint, read_only=True) as db:
        listed = read_songs(db, missing)
    unlisted = unlisted_songs(mountpoint, [song.path for song in listed]
                              + [skip.song.path for skip in missing or []])
    log.info("the iPod's database lists %d songs with their files; %d more song files are on "
             "it", len(listed), len(unlisted))
    return listed + unlisted


def unlisted_songs(mountpoint: str, listed: list[str]) -> list[IPodSong]:
    """Song files anywhere on the iPod that its database does not list
    (hidden folders, Photos, and every folder in iPod_Control but Music aside),
    with their own tags."""
    from luxtunes.core import tags
    known = {os.path.normcase(os.path.realpath(p)) for p in listed if p}
    root = os.path.realpath(mountpoint)
    songs = []
    for folder, folders, files in os.walk(root):
        relative = os.path.relpath(folder, root).replace(os.sep, "/").lower()
        prefix = "" if relative == "." else f"{relative}/"
        folders[:] = sorted(
            f for f in folders if not f.startswith(".")
            and f"{prefix}{f}".lower() not in NOT_SONGS
            and (relative != "ipod_control" or f.lower() in SONG_FOLDERS_IN_CONTROL))
        for name in sorted(files):
            extension = os.path.splitext(name)[1].lower()
            if name.startswith(".") or extension not in add_files.SUPPORTED:
                continue
            path = os.path.join(folder, name)
            if os.path.normcase(os.path.realpath(path)) in known:
                continue
            try:
                fields = tags.read_fields(path) if extension not in PROTECTED else {}
            except Exception as error:         # unreadable tags: still offered, by file name
                log.debug("couldn't read the tags of %s: %s", path, error)
                fields = {}
            keep = ("name", "artist", "album", "album_artist", "total_time")
            songs.append(IPodSong(path, 0, {k: fields.get(k) for k in keep},
                                  {"media_kind": None}, listed=False))
    return songs


# ---- Which are new ------------------------------------------------------------------------

def _song_key(fields: dict) -> tuple:
    """Name, artist, album: a copy of the same song, whatever its file type."""
    return add_files.song_key(fields, "")[:3]


def new_songs(conn, songs: list[IPodSong], skipped: list | None = None) -> list[IPodSong]:
    """The iPod's songs that aren't in the library (nor a copy of one), and
    that LuxTunes can play. skipped gets a Skipped for each one left out."""
    def leave_out(song, reason, track_id=None):
        if skipped is not None:
            skipped.append(Skipped(song, reason, track_id))

    ids = set()
    for (pid,) in conn.execute("SELECT persistent_id FROM tracks WHERE persistent_id IS NOT NULL"):
        try:
            ids.add(int(pid, 16))
        except ValueError:
            pass
    known: dict = {}
    for key, entries in add_files._known_songs(conn).items():
        known.setdefault(key[:3], []).extend(entries)
    found, seen = [], set()
    for song in songs:
        extension = Path(song.path).suffix.lower()
        if song.dbid and song.dbid in ids:
            leave_out(song, IN_LIBRARY)
            continue
        if extension in PROTECTED:
            leave_out(song, COPY_PROTECTED)
            continue
        if extension not in add_files.SUPPORTED:
            leave_out(song, UNPLAYABLE)
            continue
        key = _song_key(song.fields)
        same = add_files._same_song(known, key, song.fields.get("total_time")) if key[0] else None
        if same is not None:
            leave_out(song, COPY, same)
            continue
        if key[0] and (key, song.fields.get("total_time")) in seen:
            leave_out(song, TWICE)
            continue
        seen.add((key, song.fields.get("total_time")))
        found.append(song)
    return found


def log_left_out(found: list[IPodSong], skipped: list[Skipped]) -> None:
    """How many songs are offered, how many are left out for each reason, and
    (at debug level) each song left out."""
    reasons = Counter(skip.reason for skip in skipped)
    unlisted = sum(1 for song in found if not song.listed)
    log.info("%d songs can be added (%d of them not in the iPod's database); %d left out%s",
             len(found), unlisted, len(skipped),
             "".join(f"; {count} {reason}" for reason, count in reasons.most_common()))
    types = Counter(Path(s.song.path).suffix.lower() or "(none)" for s in skipped
                    if s.reason == UNPLAYABLE)
    if types:
        log.info("file types left out: %s",
                 ", ".join(f"{kind} ({count})" for kind, count in types.most_common()))
    for song in found:
        log.debug("can be added: %s", describe(song))
    for skip in skipped:
        copy_of = f", library song {skip.track_id}" if skip.track_id is not None else ""
        log.debug("left out (%s%s): %s", skip.reason, copy_of, describe(skip.song))


def describe(song: IPodSong) -> str:
    """The song for a log line: its file on the iPod, its length, and whether
    the iPod's database lists it (song names are left out: the log may be sent
    in a problem report)."""
    seconds = (song.fields.get("total_time") or 0) // 1000
    return (f"{song.path} ({seconds // 60}:{seconds % 60:02d}"
            f"{'' if song.listed else ', not in the database'})")


def protected_count(songs: list[IPodSong]) -> int:
    return sum(1 for s in songs if Path(s.path).suffix.lower() in PROTECTED)


# ---- Adding them ----------------------------------------------------------------------------

def import_songs(conn, songs: list[IPodSong], progress=None, stop=None) -> ImportResult:
    """Copy these songs into the library. progress(done, total, name) is told
    before each song and may return False to stop; so may `stop` (a
    threading.Event), which also stops a copy mid-way. Each song is saved as
    soon as it's added."""
    result = ImportResult()
    root = organize.media_folder(conn)
    known_songs = add_files._known_songs(conn)
    for done, song in enumerate(songs):
        name = song.fields.get("name") or Path(song.path).name
        if (stop is not None and stop.is_set()) or \
                (progress is not None and progress(done, len(songs), name) is False):
            result.stopped = True
            break
        pid = persistent_id(song.dbid)
        if pid and conn.execute("SELECT 1 FROM tracks WHERE persistent_id = ?", (pid,)).fetchone():
            pid = None                         # (taken: a fresh one)
        try:
            # The file's own tags first; the iPod's database fills in what they lack.
            track_id = add_files.add_file(
                conn, song.path, copy=True, root=root, stop=stop,
                details=_kind(song.stats.get("media_kind")),
                fallback=song.fields, persistent_id=pid,
                date_added=song.stats.get("date_added"), songs=known_songs)
        except add_files.AddStopped:
            result.stopped = True
            break
        except add_files.AlreadyAdded:
            log.debug("already in the library: %s", describe(song))
            result.already += 1
            continue
        except Exception as error:            # one odd file mustn't stop the rest
            log.warning("couldn't import %s from the iPod: %s", song.path, error,
                        exc_info=True)
            result.failed.append(f"{name}: {error}")
            continue
        _keep_stats(conn, track_id, song.stats)
        result.added.append(track_id)
    log.info("imported %d songs from the iPod (%d already there, %d failed)%s",
             len(result.added), result.already, len(result.failed),
             " (stopped)" if result.stopped else "")
    return result


def _kind(kind: str | None) -> dict:
    """The iPod's media kind and that kind's defaults (a podcast remembers its place…)."""
    if not kind:
        return {}
    return {"media_kind": kind, **library.kind_defaults(kind)}


def _keep_stats(conn, track_id: int, stats: dict) -> None:
    values = {key: stats.get(key) for key in ("play_count", "play_date", "skip_count", "skip_date",
                                             "rating", "bookmark_time")
              if stats.get(key) not in (None, 0, "")}
    if values:
        with conn:
            conn.execute(f"UPDATE tracks SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                         [*values.values(), track_id])
