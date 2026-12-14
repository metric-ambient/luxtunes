"""Syncing the library to an Android device: plain files any music player can
use, plus a small database for players that want everything LuxTunes knows.

On the phone's chosen storage (its own, or an SD card):

    LuxTunes/
        LuxTunes Media/       the files, filed like the computer's media folder:
            Music/<Artist>/<Album>/<disc-track Name>.mp3   (+ cover.jpg per album,
                                                            cover-2.jpg… for other art)
            Movies/  TV Shows/  Podcasts/  Audiobooks/
        Playlists/<name>.m3u8 one per synced playlist (paths relative to it)
        library.db            SQLite: every song's details, ratings, plays,
                              lyrics, playlists (see docs/android-library-format.md)
        changes.json          written by a player on the phone: plays, skips and
                              ratings since the last sync, playlist changes and
                              songs added there; added to the library here, then
                              emptied
        .luxtunes-sync.json   what LuxTunes put there

Nothing outside the LuxTunes folder is ever written or deleted (see
contained()), and the library's own files are never changed. With "Delete
media not in this selection" on, media no longer chosen is taken off. The
same sync settings as an iPod's choose what goes (all music or selected
playlists/artists/albums/genres, movies, TV shows, podcasts, audiobooks),
and "Convert higher bit rate songs" works the same.
On Windows the phone is not a folder on the computer: its paths are
PhonePaths (phonepath.py), read and written through Windows Portable Devices
(wpd.py), and the same code below runs on them.
No Qt in here.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import secrets
import shutil
import sqlite3
import struct
import tempfile
import time
from pathlib import Path, PurePosixPath

from luxtunes import __version__
from luxtunes.core import artwork as artwork_reader
from luxtunes.core import library, organize, podcasts
from luxtunes.core.android import changes as phone_changes
from luxtunes.core.android import phonepath
from luxtunes.core.android.phonepath import PhonePath
from luxtunes.core.android.changes import CHANGES
from luxtunes.core.android.device import Phone, storage_kind
from luxtunes.core.db import get_setting, set_setting
from luxtunes.core.ipod import plan as ipod_plan
from luxtunes.core.ipod import settings as ipod_settings
from luxtunes.core.ipod import stats
from luxtunes.core.android.copier import Copier, CopyStopped, PhoneStalled
from luxtunes.core.ipod.sync import Removal, SyncCancelled, SyncReport, _convert_for_ipod
from luxtunes.core.paths import find_file

log = logging.getLogger(__name__)

FOLDER = "LuxTunes"
MEDIA = "LuxTunes Media"
PLAYLISTS = "Playlists"
DATABASE = "library.db"
MANIFEST = ".luxtunes-sync.json"
SAVE_EVERY = 100            # songs between saves of the record during a sync
FORMAT_VERSION = 2          # 2: smart rules, reference playlists, playlists back


# ---- The library's own id (so a phone knows which library it came from) ------------------

def load_record(conn: sqlite3.Connection, phone: Phone) -> ipod_settings.DeviceRecord:
    """The phone's settings record. Its name comes from the phone only the first
    time; after that a rename in the sidebar is kept."""
    known = conn.execute("SELECT 1 FROM devices WHERE device_key = ?", (phone.key,)).fetchone()
    if known:
        return ipod_settings.load_device(conn, phone.key)
    return ipod_settings.load_device(conn, phone.key, phone.name, phone.model_name, phone.serial)


def library_id(conn: sqlite3.Connection) -> str:
    known = get_setting(conn, "library_id")
    if known:
        return known
    new = secrets.token_hex(8).upper()
    set_setting(conn, "library_id", new)
    return new


# ---- What's on the phone ---------------------------------------------------------------

def read_manifest(root: Path) -> dict:
    try:
        data = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("files", {})
    data.setdefault("covers", [])
    data.setdefault("playlists", [])
    return data


class OutsideFolder(OSError):
    """A path that isn't inside the LuxTunes folder: never written or deleted."""


def contained(root: Path, relative) -> Path:
    """root/relative, but only if it's inside the LuxTunes folder (after following
    any links, so a link can't lead elsewhere). Every write and delete on the
    phone goes through here: nothing outside that folder is ever touched."""
    if Path(root).name != FOLDER:
        raise OutsideFolder(f"{root} is not a LuxTunes folder")
    if isinstance(root, PhonePath):           # (no links on a phone reached this way)
        inside = os.path.normpath(str(relative).replace("\\", "/")).replace("\\", "/")
        if inside in (".", "") or inside.startswith(("/", "../")) or inside == "..":
            raise OutsideFolder(f"{relative}: not inside the LuxTunes folder, left alone")
        return root / inside
    base = os.path.realpath(root)
    target = os.path.realpath(os.path.join(root, relative))
    if target == base or os.path.commonpath([base, target]) != base:
        raise OutsideFolder(f"{relative}: not inside the LuxTunes folder, left alone")
    return Path(target)


def _delete(root: Path, relative) -> None:
    """Remove a file inside the LuxTunes folder (gone already is fine)."""
    path = contained(root, relative)
    if path.is_dir():
        raise OutsideFolder(f"{relative} is a folder, left alone")
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _same_file(path, data: bytes) -> bool:
    """The file is there already, with exactly these bytes."""
    try:
        return path.stat().st_size == len(data) and path.read_bytes() == data
    except OSError:
        return False


def _write(root: Path, relative, data: bytes) -> None:
    """Write a file in the LuxTunes folder. Phones can't change a file in
    place, so an old one is removed first. One that is the same already is
    left as it is: on Windows, the first request after a removal has kept a
    phone busy for minutes."""
    path = contained(root, relative)
    if _same_file(path, data):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    _delete(root, relative)
    path.write_bytes(data)


CHUNK = 4 * 1024 * 1024


def _copy(source: str, root: Path, relative, stop=None, copier: Copier | None = None,
          progress=None) -> None:
    """Copy a file into the LuxTunes folder. With a `copier` (see copier.py), by a
    helper program that Stop, or a phone that stopped answering, can always cut
    short, even while the phone is still taking the file. With only `stop` (a
    threading.Event), a piece at a time. Either way a half-copied file is
    removed, and Stop raises SyncCancelled; a phone that stopped answering
    raises PhoneStalled."""
    target = contained(root, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    _delete(root, relative)
    try:
        if isinstance(target, PhonePath):
            target.copy_from(source, stop, progress)
        elif copier is not None:
            try:
                copier.copy(source, str(target), os.path.getsize(source), stop, progress)
            except CopyStopped:
                raise SyncCancelled() from None
        elif stop is None:
            shutil.copyfile(source, target)
        else:
            with open(source, "rb") as src, open(target, "wb") as dst:
                while True:
                    if stop.is_set():
                        raise SyncCancelled()
                    block = src.read(CHUNK)
                    if not block:
                        break
                    dst.write(block)
    except BaseException as error:
        # No half-copied song left behind. If the phone stopped answering, even
        # that may hang: it's given a little while, then left for the next sync.
        if not _within(lambda: _delete(root, relative), 20 if isinstance(error, PhoneStalled)
                       else 60):
            log.warning("couldn't remove the half-copied %s from the phone (it isn't "
                        "answering); the next sync removes it", relative)
        raise


LOST_CONNECTION = {errno.EIO, errno.ENODEV, errno.ENXIO, errno.ENOTCONN, errno.ETIMEDOUT,
                   errno.ESHUTDOWN, errno.ECONNRESET}


def lost_connection(error: OSError) -> bool:
    """An error that can mean the phone isn't reachable any more (Input/output
    error is how the desktop's MTP layer reports a dropped USB connection, but
    also some problems with one file: see phone_answers)."""
    return getattr(error, "errno", None) in LOST_CONNECTION


CARD_ADVICE = ("The phone's SD card is not accepting some files. SD cards that fail like this, "
               "partway through big files, are often worn out or counterfeit. Try syncing to "
               "the phone's internal storage (“Sync to” on the phone's Summary), and test the "
               "card on a computer.")


def card_problem(title: str, error) -> str:
    """What to say when the phone's SD card stopped taking a file."""
    return (f"{title}: the phone's SD card stopped accepting data ({error}). The sync "
            f"stopped there. {CARD_ADVICE.split('. ', 1)[1]}")


def phone_answers(root: Path, seconds: float = 15) -> bool:
    """The phone still lists the LuxTunes folder (an Input/output error can be
    about one file, or mean the whole connection is gone)."""
    ok = []
    _within(lambda: (phonepath.listdir(root), ok.append(True)), seconds)
    return bool(ok)


def _within(job, seconds: float) -> bool:
    """Run job() (something on the phone that might hang), waiting at most
    `seconds`. True if it finished (errors count as finished)."""
    import threading
    done = threading.Event()

    def run():
        try:
            job()
        except OSError:
            pass
        finally:
            done.set()
    threading.Thread(target=run, daemon=True, name="phone-job").start()
    return done.wait(seconds)


def _folders_left_empty(root, removing: list) -> list:
    """The folders in the media folder that the files in `removing` leave
    empty, deepest first (so each is empty when its turn comes). Worked out from
    what is known of the phone's folders, without asking the phone again."""
    media = root / MEDIA
    going = set(removing)
    candidates = set()
    for path in removing:
        folder = path.parent
        while folder != media and media in folder.parents:
            candidates.add(folder)
            folder = folder.parent
    empties = []
    for folder in sorted(candidates, key=lambda p: len(p.parts), reverse=True):
        try:
            inside = [folder / name for name in phonepath.listdir(folder)]
        except OSError:
            continue
        if all(path in going for path in inside):
            going.add(folder)
            empties.append(folder)
    return empties


def _remove_empty_folders(root: Path, relative: str, stop: str = MEDIA) -> None:
    """Remove the folders above a removed file while they're empty, up to (not
    including) root/stop."""
    root = root if isinstance(root, PhonePath) else Path(root)
    stop_path = root / stop
    folder = root / PurePosixPath(relative).parent
    while folder != stop_path and stop_path in folder.parents:
        try:
            contained(root, folder.relative_to(root)).rmdir()     # only works when empty
        except OSError:
            return
        folder = folder.parent


def existing_files(root: Path) -> set[str]:
    """Paths (relative to the LuxTunes folder) of the files in its media folder."""
    found = set()
    for path in phonepath.walk_files(root / MEDIA):
        found.add(path.relative_to(root).as_posix())
    return found


# ---- What the phone sends back --------------------------------------------------------------

def _empty_changes(root: Path, merged: phone_changes.PhoneChanges) -> None:
    """Right after merging: empty changes.json, so nothing counts twice, keeping
    anything the phone added since it was read."""
    if merged.text is None:
        if not (root / CHANGES).exists():
            # None yet: an empty one, ready for a player on the phone to fill.
            _write(root, CHANGES, json.dumps(phone_changes.emptied(merged, None)).encode())
        return                                    # (an unreadable file is left alone)
    try:
        now = (root / CHANGES).read_text(encoding="utf-8")
    except OSError:
        now = None
    _write(root, CHANGES, json.dumps(phone_changes.emptied(merged, now)).encode("utf-8"))


def _log_phone_changes(conn, root: Path, merged) -> None:
    """What the phone sent, for the terminal (run LuxTunes from one to see it)."""
    if merged.text is None:
        log.info("no %s on the phone (%s): nothing to bring back", CHANGES, root / CHANGES)
        return
    entries = sum(1 for _ in merged.tracks)
    known = sum(1 for t in merged.tracks if conn.execute(
        "SELECT 1 FROM tracks WHERE persistent_id = ?",
        (stats.persistent_id(t.dbid),)).fetchone())
    same = merged.library_id == library_id(conn)
    log.info("%s on the phone: %d song entries (%d found in this library), %d playlist "
             "changes, library_id %s", CHANGES, entries, known, len(merged.playlists),
             "matches" if same else f"{merged.library_id!r} doesn't match {library_id(conn)!r}")


def _import_phone_songs(conn, root: Path, merged, manifest: dict, record, report,
                        tell) -> None:
    """Songs added on the phone (format v2 "added_tracks"): each file is copied
    into the library as Add to Library would, under the phone's id, and
    recorded as if this sync had put it there, so it isn't copied again or
    offered for removal. Runs before the plays and playlists, which may use
    these ids."""
    if not merged.added:
        return
    if merged.library_id != library_id(conn):
        report.problems.append("Songs added on the phone were added for a different LuxTunes "
                               "library, so they were not brought in.")
        return
    from luxtunes.core import add_files
    from luxtunes.core.tags import TagError
    files = manifest["files"]
    media_root = organize.media_folder(conn)
    known = None
    adopted: dict[str, bool] = {}             # library id -> is an episode (see below)
    for i, added in enumerate(merged.added):
        key = added.id                            # the id it's on the phone under, here
        label = added.details.get("name") or PurePosixPath(added.path).stem
        tell("Adding songs from the phone…", i, len(merged.added), can_stop=False)
        try:
            source = contained(root, added.path)
        except OutsideFolder:
            report.problems.append(f"“{label}” added on the phone: not inside the LuxTunes "
                                   "folder, so it was not brought in.")
            continue
        if not source.is_file():
            continue                                  # deleted on the phone before this sync
        row = conn.execute("SELECT id, name, location FROM tracks WHERE upper(persistent_id) = ?",
                           (added.id,)).fetchone()
        if row is not None:
            if (files.get(added.id) or {}).get("path") == added.path:
                continue                              # brought in by an earlier sync
            if not _same_size(row[2], source):
                report.problems.append(f"“{label}” added on the phone was not brought in: its id "
                                       f"is already used by “{row[1]}” in your library.")
                continue
            track_id = row[0]                         # brought in by a sync that was cut off
        else:
            if known is None:
                known = add_files._known_locations(conn)
            try:
                details = {"media_kind": "music"}
                if added.media_kind == "podcast":      # an episode the phone downloaded
                    # The feed's names and date win, as for an episode downloaded here.
                    details = {"media_kind": "podcast", "genre": "Podcast",
                               **library.kind_defaults("podcast"),
                               **{k: added.details[k] for k in
                                  ("name", "album", "release_date", "description")
                                  if added.details.get(k)}}
                with _on_computer(source) as local:
                    track_id = add_files.add_file(
                        conn, local, True, media_root, known, details=details,
                        persistent_id=added.id, fallback=added.details,
                        date_added=added.date_added)
            except add_files.AlreadyAdded as error:
                # The same song or episode is in the library already: the usual
                # case for podcasts, which the phone and this computer each
                # download from the same feed. Nothing to report: the phone's
                # copy becomes this one's copy on the phone, so it isn't sent
                # again (unless this one is there already).
                track_id = error.track_id
                key = conn.execute("SELECT persistent_id FROM tracks WHERE id = ?",
                                   (track_id,)).fetchone()[0]
                if added.podcast is not None:
                    try:
                        podcasts.link_phone_episode(conn, *added.podcast, track_id,
                                                    added.details.get("name", ""))
                    except (podcasts.FeedError, sqlite3.Error) as problem:
                        log.warning("couldn't link %s to its podcast: %s", added.path, problem)
                if key in files:
                    log.info("added on the phone, and already there from here: %s", added.path)
                    continue
                log.info("added on the phone, and already in the library: %s", added.path)
                adopted[key] = added.media_kind == "podcast"
            except (TagError, OSError, ValueError) as error:
                log.warning("couldn't bring in %s from the phone: %s", added.path, error)
                report.problems.append(f"“{label}” added on the phone could not be brought in: "
                                       f"{getattr(error, 'strerror', None) or error}")
                continue
            report.imported.append(track_id)
        if added.podcast is not None and key == added.id:
            try:                                 # downloaded here too, as far as the feed goes
                podcasts.link_phone_episode(conn, *added.podcast, track_id,
                                            added.details.get("name", ""))
            except (podcasts.FeedError, sqlite3.Error) as error:
                log.warning("couldn't link %s to its podcast: %s", added.path, error)
        track = conn.execute("SELECT name, artist, album, location FROM tracks WHERE id = ?",
                             (track_id,)).fetchone()
        try:
            st = os.stat(track[3])
            on_phone = source.stat().st_size
        except (OSError, TypeError):
            continue
        files[key] = {"path": added.path, "size": on_phone, "source_size": st.st_size,
                           "source_mtime": st.st_mtime_ns, "name": track[0],
                           "artist": track[1], "album": track[2]}
    in_library = {r[0] for r in conn.execute("SELECT persistent_id FROM tracks")}
    episodes = {a.id for a in merged.added if a.media_kind == "podcast"}
    episodes |= {pid for pid, episode in adopted.items() if episode}
    brought_all = [pid for pid in files if pid in {a.id for a in merged.added} or pid in adopted]
    brought = [pid for pid in brought_all if pid not in episodes]
    settings = record.settings
    if any(pid in episodes for pid in brought_all):
        # Episodes downloaded on the phone stay on it, whatever the Podcasts tab says.
        settings.phone_episodes = [p for p in dict.fromkeys(
            settings.phone_episodes + [p for p in brought_all if p in episodes])
            if p in in_library]
        ipod_settings.save_settings(conn, record.id, settings)
    if brought and settings.sync_music and settings.music_mode == "selected":
        settings.phone_songs = [p for p in dict.fromkeys(settings.phone_songs + brought)
                                if p in in_library]
        ipod_settings.save_settings(conn, record.id, settings)
    elif brought and not settings.sync_music:
        report.problems.append("Songs added on the phone were added to your library, but Sync "
                               "Music is off for this phone, so they will not stay on it.")
    _save_manifest(root, manifest, conn)
    log.info("songs added on the phone: %d brought in", len(report.imported))


def _apply_phone_positions(conn: sqlite3.Connection, merged) -> None:
    """Where you stopped in a podcast or audiobook on the phone: the place here too."""
    if not merged.positions:
        return
    with conn:
        changed = 0
        for pid, position in merged.positions.items():
            changed += conn.execute(
                "UPDATE tracks SET bookmark_time = ? WHERE persistent_id = ? "
                "AND bookmarkable AND COALESCE(bookmark_time, 0) != ?",
                (position or None, pid, position)).rowcount
    if changed:
        log.info("from the phone: %d playback place(s)", changed)


def _apply_phone_sponsor_segments(conn: sqlite3.Connection, merged) -> None:
    """Sponsor segments the phone found in episodes it downloaded (after
    added_tracks, so those episodes are in the library)."""
    if not merged.sponsor_scans or merged.library_id != library_id(conn):
        return
    from luxtunes.core import podcast_skips
    taken = podcast_skips.take_from_phone(conn, merged.sponsor_scans)
    log.info("from the phone: sponsor segments for %d episode(s)", taken)


def _apply_phone_podcast_settings(conn: sqlite3.Connection, merged) -> None:
    """Podcast Settings changed on the phone: taken as if set here."""
    if merged.podcast_settings is None:
        return
    from luxtunes.core import podcasts
    podcasts.set_removal_days(conn, *merged.podcast_settings)
    log.info("from the phone: Podcast Settings %s", merged.podcast_settings)


def _apply_phone_subscriptions(conn, merged, report) -> None:
    """Podcasts subscribed to, or unsubscribed from, on the phone (changes.json
    "podcast_subscriptions"): the same here, without going online. Runs before
    the episodes the phone downloaded are brought in, which may be from them."""
    if not merged.subscriptions:
        return
    if merged.library_id != library_id(conn):
        report.problems.append("Podcast subscriptions from the phone were made for a different "
                               "LuxTunes library, so they were not taken.")
        return
    for sub in merged.subscriptions:
        try:
            if sub.action == "subscribe":
                podcasts.subscribe_from_phone(conn, sub.url, sub.title)
            else:
                podcasts.unsubscribe_url(conn, sub.url)
        except podcasts.FeedError as error:
            report.problems.append(f"Podcast “{sub.title or sub.url}” from the phone: {error}")
    log.info("podcast subscriptions from the phone: %d", len(merged.subscriptions))


def _phone_value(key: str, value):
    """A value from the phone's Get Info as Get Info here would take it
    (ValueError if it can't be used)."""
    if key == phone_changes.EDITED_PRESET:
        if not isinstance(value, str):
            raise ValueError("not a preset name")
        return value
    if key in phone_changes.EDITED_TEXT:
        if not isinstance(value, str):
            raise ValueError("not text")
        if key == "name" and not value.strip():
            raise ValueError("a song needs a name")
        return value
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("not a whole number")
    if key == "compilation":
        if value not in (0, 1):
            raise ValueError("not 0 or 1")
        return value
    return "" if value == 0 else value            # 0: none


def _apply_phone_edits(conn, merged, report) -> None:
    """Song details changed in the phone's Get Info (format v2 "edited_tracks"),
    saved exactly as Get Info here saves them: sort names follow, the tags are
    marked to be written into the file, date_modified is set. The phone's value
    wins. Runs after songs added on the phone, which may have been edited too."""
    if not merged.edited:
        return
    if merged.library_id != library_id(conn):
        report.problems.append("Song details edited on the phone were for a different "
                               "LuxTunes library, so they were not applied.")
        return
    from luxtunes.core import equalizer
    presets = equalizer.load(conn)        # the phone's own presets are taken first
    for edit in merged.edited:
        row = conn.execute("SELECT id, name FROM tracks WHERE upper(persistent_id) = ?",
                           (edit.id,)).fetchone()
        if row is None:
            report.problems.append(f"Details edited on the phone for a song that is not in "
                                   f"your library ({edit.id}) were skipped.")
            continue
        fields = {}
        for key, value in edit.fields.items():
            try:
                fields[key] = library.clean_field_value(key, _phone_value(key, value))
            except (ValueError, KeyError) as error:
                report.problems.append(f"“{row[1]}”: the {key.replace('_', ' ')} edited on the "
                                       f"phone was not used ({error}).")
        if fields.get("equalizer"):
            # The phone's Set EQ…: the preset's name as LuxTunes spells it. A
            # preset that's gone (deleted here meanwhile) clears the song's own.
            preset = presets.find(fields["equalizer"])
            if preset is None:
                log.info("a song's equalizer preset from the phone no longer exists; cleared")
            fields["equalizer"] = preset.name if preset else None
        # update_track_fields cleans again; values already clean stay the same.
        if fields and library.update_track_fields(conn, row[0], fields):
            report.edited.append(row[0])
    log.info("song details edited on the phone: %d songs updated", len(report.edited))


class _on_computer:
    """A file on the phone as a path on the computer, for reading: the path
    itself when the phone is a folder, else a copy in a temporary folder
    (removed afterwards)."""

    def __init__(self, source):
        self.source, self.folder = source, None

    def __enter__(self) -> str:
        if not isinstance(self.source, PhonePath):
            return str(self.source)
        self.folder = tempfile.TemporaryDirectory(prefix="luxtunes-from-phone-")
        local = os.path.join(self.folder.name, self.source.name)
        phonepath.copy_out(self.source, local)
        return local

    def __exit__(self, *exc):
        if self.folder is not None:
            self.folder.cleanup()


def _song_key(name, artist, album, size) -> tuple:
    return (str(name or "").strip().casefold(), str(artist or "").strip().casefold(),
            str(album or "").strip().casefold(), size)


def adopt_same_songs(files: dict, wanted: dict, present: set[str]) -> int:
    """Songs already on the phone that this library knows by other ids: the
    phone was synced from another computer's library (or this library was
    made again) with the same music files. Each wanted song that has no
    record here, but whose name, artist, album, and file size match a song
    recorded on the phone that is not wanted under its old id, takes over that
    record: the file stays, and is neither removed nor copied again. Returns
    how many were taken over."""
    spare: dict[tuple, list[str]] = {}
    for pid, entry in files.items():
        if pid in wanted or entry.get("path") not in present or not entry.get("source_size"):
            continue
        key = _song_key(entry.get("name"), entry.get("artist"), entry.get("album"),
                        entry.get("source_size"))
        spare.setdefault(key, []).append(pid)
    if not spare:
        return 0
    taken = 0
    for pid, track in wanted.items():
        if pid in files:
            continue
        source = find_file(track.get("location"))
        try:
            st = os.stat(source) if source else None
        except OSError:
            st = None
        if st is None:
            continue
        old_ids = spare.get(_song_key(track.get("name"), track.get("artist"), track.get("album"),
                                      st.st_size))
        if not old_ids:
            continue
        entry = files.pop(old_ids.pop())
        entry["source_mtime"] = st.st_mtime_ns          # this computer's copy of the file
        files[pid] = entry
        taken += 1
    return taken


def _same_size(location: str | None, source: Path) -> bool:
    try:
        return bool(location) and os.path.getsize(location) == source.stat().st_size
    except OSError:
        return False


def _apply_phone_equalizer(conn, merged, report) -> None:
    """The equalizer as changed on the phone becomes LuxTunes' (the phone's
    change wins: it's the newer one in practice)."""
    if merged.equalizer is None:
        return
    if merged.library_id != library_id(conn):
        report.problems.append("Equalizer changes on the phone were made for a different "
                               "LuxTunes library, so they were not applied.")
        return
    if phone_changes.apply_equalizer(conn, merged):
        report.equalizer_from_phone = True
        log.info("equalizer taken from the phone (%d presets)", len(merged.equalizer.presets))


def _apply_phone_library_name(conn, merged, report, manifest: dict, confirm_rename) -> None:
    """The library renamed on the phone: you're asked whether to use that name
    here too (confirm_rename(current, new) -> bool; without one, the name here
    stays). Yes renames it as Preferences → General → Library Name would, and
    the next library.db carries the name, which tells the phone it was taken.
    No keeps this name: it's remembered on the phone (the record's
    declined_library_name, and library.db's info library_name_declined) so the
    phone drops its rename and you aren't asked again about that name. Only for
    this library; the same name again changes nothing."""
    name = merged.library_name
    current = library.library_name(conn)
    if not name or name == current:
        manifest.pop("declined_library_name", None)
        return
    if merged.library_id != library_id(conn):
        log.info("library name %r from the phone ignored: made for another library", name)
        return
    if name == manifest.get("declined_library_name"):
        log.info("library name %r from the phone already turned down", name)
        return
    if confirm_rename is None or not confirm_rename(current, name):
        manifest["declined_library_name"] = name
        log.info("library name %r from the phone turned down; it stays %r", name, current)
        return
    library.set_library_name(conn, name)
    manifest.pop("declined_library_name", None)
    report.library_renamed = name
    log.info("library renamed on the phone: %r -> %r", current, name)


def _apply_phone_playlists(conn, root: Path, merged, manifest: dict, record, report,
                           confirm_playlists) -> None:
    """Playlists, folders, and saved Radio Mixes made, changed or deleted on
    the phone (format v2). Deleted playlists and mixes are confirmed together."""
    if not merged.playlists and not merged.folders and not merged.radio_mixes:
        return
    if merged.library_id != library_id(conn):
        report.problems.append("Playlist and Radio Mix changes on the phone were made for a "
                               "different LuxTunes library, so they were not applied.")
        return
    # Folders first: a playlist made on the phone may go into a folder made there too.
    folders = phone_changes.apply_folders(conn, merged, report.problems)
    if folders:
        log.info("phone folders: %d made or changed", len(folders))
    sent = {p.upper() for p in manifest.get("sent_playlists") or []}
    on_phone = {pid.upper() for pid in manifest["files"]}
    doomed = phone_changes.deletions(conn, merged, sent) + \
        phone_changes.mix_deletions(conn, merged)
    allow = True
    if doomed and confirm_playlists is not None:
        allow = bool(confirm_playlists(doomed))
    result = phone_changes.apply_playlists(conn, merged, sent, on_phone, allow, report.problems)
    phone_changes.apply_radio_mixes(conn, merged, allow, result)
    result.folders = folders
    report.phone_playlists = result
    settings = record.settings
    if result.new_ids:
        if not settings.sync_music:
            report.problems.append(
                "Playlists made on the phone were added to your library, but Sync Music is "
                "off for this phone, so they will not go back to it: " + ", ".join(result.created))
        elif settings.music_mode != "all":
            # A new playlist must stay on the phone that made it.
            settings.playlists = list(dict.fromkeys(settings.playlists + result.new_ids))
            ipod_settings.save_settings(conn, record.id, settings)
    log.info("phone playlists: %d created, %d changed, %d deleted, %d kept", len(result.created),
             len(result.updated), len(result.deleted), len(result.kept))


# ---- Where each song goes ------------------------------------------------------------------

def phone_path(track: dict, extension: str, taken: set[str]) -> str:
    """"LuxTunes Media/Music/Artist/Album/01 Name.mp3" (relative to the LuxTunes folder)."""
    parts = organize.relative_parts(track)
    stem = "/".join([MEDIA, *parts])
    path = stem + extension
    n = 2
    while path.casefold() in taken:
        path = f"{stem} {n}{extension}"
        n += 1
    taken.add(path.casefold())
    return path


class PhoneNames:
    """Phone storage ignores the case of names, but the computer's view of it
    doesn't: making "Paint The Skyline" next to an existing "Paint the Skyline"
    fails with an input/output error. So each part of a path is spelled the
    way it already is on the phone (listings are read once and remembered)."""

    def __init__(self, root: Path):
        self.root = root if isinstance(root, PhonePath) else Path(root)
        self._folders: dict[str, dict[str, str]] = {}

    def _names(self, parent: str) -> dict[str, str]:
        if parent not in self._folders:
            try:
                names = phonepath.listdir(self.root / parent if parent else self.root)
            except OSError:
                names = []
            self._folders[parent] = {n.casefold(): n for n in names}
        return self._folders[parent]

    def resolve(self, relative: str) -> str:
        done: list[str] = []
        for part in relative.split("/"):
            done.append(self._names("/".join(done)).get(part.casefold(), part))
        return "/".join(done)

    def add(self, relative: str) -> None:
        """A file was written there (its folders exist now too)."""
        parts = relative.split("/")
        for i, part in enumerate(parts):
            self._names("/".join(parts[:i])).setdefault(part.casefold(), part)


def transfer_kbps(song: dict, settings) -> int | None:
    """Android plays FLAC, Ogg and the rest, so only "Convert higher bit rate
    songs" ever converts (always to AAC: a phone plays the FLAC itself, so
    Apple Lossless would only be a bigger copy)."""
    if not settings.convert:
        return None
    return ipod_plan.transfer_kbps(song, settings, alac_ok=False)


# ---- The database for players on the phone ------------------------------------------------

TRACK_COLUMNS = (
    "media_kind", "name", "artist", "album_artist", "album", "genre", "composer", "grouping",
    "year", "track_number", "track_count", "disc_number", "disc_count", "total_time", "bit_rate",
    "sample_rate", "size", "rating", "rating_computed", "album_rating", "play_count", "play_date",
    "skip_count", "skip_date", "date_added", "compilation", "comments", "lyrics", "bookmarkable",
    "bookmark_time", "skip_when_shuffling", "start_time", "stop_time", "volume_adjustment",
    "show", "season", "episode_number", "sort_name", "sort_artist", "sort_album",
    "sort_album_artist", "sort_composer", "enabled",
    # v2: everything else a smart playlist rule can test (smart.FIELDS)
    "bpm", "kind", "date_modified", "purchased",
    # LuxTunes 0.7.0: the song's own equalizer preset (a name in equalizer_presets)
    "equalizer",
    # LuxTunes 0.8.0: Sound Check's loudness correction in dB (NULL: not known yet)
    "loudness",
    # LuxTunes 0.8.5: timed lyrics (LRC) for highlighting the line being sung (NULL: none)
    "synced_lyrics",
    # LuxTunes 0.9.0: featured artists, "Ann; Bo" (NULL: none), shown "Song (ft. Ann, Bo)";
    # names are separated by ";" from 0.9.2 (0.9.0 and 0.9.1 used ",")
    "featured_artist",
    # LuxTunes 0.9.2: each artist of a song by several, "Lümen; Grayfield" (NULL: just Artist)
    "artists",
    # 1 for "Part of a gapless album" (Get Info): never crossfaded into the album's next song
    "part_of_gapless_album")

# The equalizer's bands as equalizer_presets columns.
EQ_COLUMNS = ("band_32", "band_64", "band_125", "band_250", "band_500", "band_1k", "band_2k",
              "band_4k", "band_8k", "band_16k")

SCHEMA = """
CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE tracks (id TEXT PRIMARY KEY, path TEXT NOT NULL, artwork TEXT, {columns});
CREATE TABLE playlists (id TEXT PRIMARY KEY, name TEXT NOT NULL, is_smart INTEGER,
                        position INTEGER, file TEXT, smart_info BLOB, smart_criteria BLOB,
                        folder_id TEXT);
CREATE TABLE playlist_folders (id TEXT PRIMARY KEY, name TEXT NOT NULL, parent_id TEXT,
                               position INTEGER);
CREATE TABLE playlist_items (playlist_id TEXT, position INTEGER, track_id TEXT);
CREATE INDEX playlist_items_by_list ON playlist_items (playlist_id, position);
CREATE TABLE reference_playlists (id TEXT PRIMARY KEY, name TEXT NOT NULL, is_smart INTEGER,
                                  is_folder INTEGER);
CREATE TABLE reference_items (playlist_id TEXT, track_id TEXT);
CREATE TABLE equalizer_presets (name TEXT PRIMARY KEY, position INTEGER, preamp REAL,
                                {eq_columns});
CREATE TABLE podcast_feeds (url TEXT PRIMARY KEY, title TEXT, author TEXT, description TEXT,
                            image_url TEXT, added TEXT);
CREATE TABLE radio_mixes (persistent_id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
                          seed TEXT, discover INTEGER, date_modified TEXT);
CREATE TABLE podcast_episodes (feed_url TEXT, guid TEXT, title TEXT, description TEXT,
                               url TEXT, published TEXT, size INTEGER, duration INTEGER,
                               track_id TEXT, plays INTEGER, position INTEGER,
                               removed TEXT, PRIMARY KEY (feed_url, guid));
CREATE TABLE podcast_analysis (track_id TEXT PRIMARY KEY, version INTEGER);
CREATE TABLE podcast_skips (track_id TEXT, start_ms INTEGER, end_ms INTEGER, source TEXT);
"""


def _write_folders(out, conn) -> dict:
    """Every playlist folder, A-Z, with the folder it's in (parent_id, None at
    the top level). Returns {playlist persistent id: its folder's persistent id}
    for the playlists that are in one."""
    rows = conn.execute("SELECT persistent_id, name, is_folder, parent_persistent_id "
                        "FROM playlists WHERE is_master = 0").fetchall()
    folders = sorted((r for r in rows if r["is_folder"]), key=lambda r: r["name"].casefold())
    ids = {r["persistent_id"] for r in folders}
    out.executemany("INSERT INTO playlist_folders VALUES (?, ?, ?, ?)",
                    [(r["persistent_id"], r["name"],
                      r["parent_persistent_id"] if r["parent_persistent_id"] in ids else None, i)
                     for i, r in enumerate(folders)])
    return {r["persistent_id"]: r["parent_persistent_id"] for r in rows
            if not r["is_folder"] and r["parent_persistent_id"] in ids}


def _write_podcasts(out, conn) -> None:
    """The podcasts subscribed to here, and every episode their feeds list
    (track_id: the episode's id when it's in the library; plays and position:
    from the library, or kept from before it was removed; removed: when Podcast
    Settings removed it), so the phone can show them (played ones greyed) and
    refresh them itself."""
    feeds = conn.execute("SELECT id, url, title, author, description, image_url, added "
                         "FROM podcast_feeds").fetchall()
    out.executemany("INSERT INTO podcast_feeds VALUES (?, ?, ?, ?, ?, ?)",
                    [tuple(f[1:]) for f in feeds])
    rows = conn.execute(
        "SELECT f.url, e.guid, e.title, e.description, e.url, e.published, e.size, e.duration, "
        "t.persistent_id, COALESCE(t.play_count, e.play_count, 0), "
        "COALESCE(t.bookmark_time, e.bookmark_time, 0), e.removed "
        "FROM podcast_episodes e JOIN podcast_feeds f ON f.id = e.feed_id "
        "LEFT JOIN tracks t ON t.id = e.track_id").fetchall()
    out.executemany("INSERT OR IGNORE INTO podcast_episodes VALUES "
                    "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [tuple(r) for r in rows])


def _write_sponsor_segments(out, conn, placed: dict) -> None:
    """For the episodes on the phone that have been looked through here
    (core/podcast_skips.py): podcast_analysis lists them, and podcast_skips
    their sponsor segments (ms; none for an episode where none were found),
    so the phone skips them without looking through the audio itself."""
    rows = conn.execute(
        "SELECT t.persistent_id, a.version FROM podcast_analysis a "
        "JOIN tracks t ON t.id = a.track_id").fetchall()
    out.executemany("INSERT INTO podcast_analysis VALUES (?, ?)",
                    [tuple(r) for r in rows if r[0] in placed])
    rows = conn.execute(
        "SELECT t.persistent_id, s.start_ms, s.end_ms, s.source FROM podcast_skips s "
        "JOIN tracks t ON t.id = s.track_id ORDER BY t.persistent_id, s.start_ms").fetchall()
    out.executemany("INSERT INTO podcast_skips VALUES (?, ?, ?, ?)",
                    [tuple(r) for r in rows if r[0] in placed])


def _write_radio_mixes(out, conn) -> None:
    """Every saved Radio Mix (name without " Radio"; seed: its song's
    persistent id, whether or not that song is on the phone)."""
    rows = conn.execute("SELECT persistent_id, name, kind, seed_persistent_id, discover, "
                        "date_modified FROM radio_mixes ORDER BY id").fetchall()
    out.executemany("INSERT INTO radio_mixes VALUES (?, ?, ?, ?, ?, ?)",
                    [tuple(r) for r in rows])


def _write_equalizer(out, conn) -> None:
    """The equalizer: on/off and the chosen preset in info, every preset (and
    the Manual values, position NULL) in equalizer_presets."""
    from luxtunes.core import equalizer
    settings = equalizer.load(conn)
    # equalizer_from_phone: this LuxTunes takes the phone's equalizer changes
    # (changes.json "equalizer"), so the phone can drop its own copy.
    out.executemany("INSERT INTO info VALUES (?, ?)",
                    [("equalizer_on", "1" if settings.on else "0"),
                     ("equalizer_preset", settings.current.name),
                     ("equalizer_from_phone", "1")])
    rows = [(p.name, i, p.preamp, *p.bands) for i, p in enumerate(settings.presets)]
    rows.append((equalizer.MANUAL, None, settings.manual.preamp, *settings.manual.bands))
    marks = ", ".join("?" for _ in range(3 + len(EQ_COLUMNS)))
    out.executemany(f"INSERT INTO equalizer_presets VALUES ({marks})", rows)


def _referenced(group, found: set[str]) -> set[str]:
    """Persistent ids that "Playlist is …" rules in this group point to."""
    from luxtunes.core import smart
    for rule in group.rules:
        if isinstance(rule, smart.Group):
            _referenced(rule, found)
        elif rule.known and rule.field == 0x28 and rule.value:
            found.add(str(rule.value).upper())
    return found


def _write_references(out, conn, playlists: list[dict], placed: dict) -> None:
    """Playlists that synced smart playlists' rules point to but that aren't
    synced themselves: their songs (those on the phone), for evaluating the
    rules there. Not shown as playlists."""
    from luxtunes.core import smart
    synced = {p["persistent_id"].upper() for p in playlists}
    wanted: set[str] = set()
    for p in playlists:
        if p.get("is_smart"):
            row = conn.execute("SELECT smart_info, smart_criteria FROM playlists WHERE "
                               "persistent_id = ?", (p["persistent_id"],)).fetchone()
            try:
                rules = smart.decode(row[0], row[1]).rules if row else None
            except (smart.SmartFormatError, struct.error):
                rules = None
            if rules is not None:
                _referenced(rules, wanted)
    by_id = {r[0]: r[1] for r in conn.execute("SELECT id, persistent_id FROM tracks")}
    now = time.time()
    for pid in sorted(wanted - synced):
        row = conn.execute("SELECT name, is_smart, is_folder FROM playlists WHERE "
                           "upper(persistent_id) = ?", (pid,)).fetchone()
        if row is None:
            continue
        out.execute("INSERT INTO reference_playlists VALUES (?, ?, ?, ?)",
                    (pid, row[0], int(row[1] or 0), int(row[2] or 0)))
        members = smart.playlist_members(conn, pid, now)
        out.executemany("INSERT INTO reference_items VALUES (?, ?)",
                        [(pid, by_id[t]) for t in sorted(members)
                         if by_id.get(t) in placed])


def database_fingerprint(path: str) -> str:
    """A fingerprint of everything in a library database for the phone except
    the time it was made (info synced_at): equal for the same songs,
    playlists, and details."""
    digest = hashlib.sha256()
    con = sqlite3.connect(path)
    try:
        for line in con.iterdump():
            if line.startswith('INSERT INTO "info"') and "'synced_at'" in line:
                continue
            digest.update(line.encode("utf-8", "surrogatepass") + b"\n")
    finally:
        con.close()
    return digest.hexdigest()


def build_database(path: str, conn: sqlite3.Connection, placed: dict, covers: dict,
                   playlists: list[dict], lists_files: dict,
                   declined_name: str | None = None) -> None:
    """placed: persistent id -> phone path; covers: persistent id -> the cover
    file showing that song's own artwork (see _write_covers). declined_name: a
    library name the phone asked for and you turned down (info
    library_name_declined, so the phone drops it and shows library_name)."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
    columns = [c for c in TRACK_COLUMNS if c in existing]
    out = sqlite3.connect(path)
    try:
        out.executescript(SCHEMA.format(columns=", ".join(columns),
                                        eq_columns=", ".join(f"{c} REAL" for c in EQ_COLUMNS)))
        info = {"format_version": str(FORMAT_VERSION), "library_id": library_id(conn),
                "library_name": library.library_name(conn), "luxtunes_version": __version__,
                "synced_at": library.now_utc(),
                # This LuxTunes takes songs added on the phone (changes.json
                # "added_tracks") and details edited there ("edited_tracks").
                "phone_imports": "1", "phone_edits": "1",
                # ...and podcasts: subscriptions and episodes downloaded on the phone
                # (changes.json "podcast_subscriptions", added_tracks of kind podcast).
                "podcast_feeds": "1",
                # ...and where you stopped (tracks' "position") and Podcast
                # Settings ("podcast_settings"), with these as they are here.
                "positions": "1",
                # ...and playlist folders (playlist_folders, playlists.folder_id, and
                # changes.json "folders" and a playlist's "folder").
                "playlist_folders": "1",
                # ...and sponsor segments: the podcast_analysis and podcast_skips
                # tables are there, and changes.json "podcast_skips" is taken when
                # made with the rules of podcast_skips_version.
                "podcast_skips": "1"}
        from luxtunes.core import podcast_skips
        info["podcast_skips_version"] = str(podcast_skips.VERSION)
        from luxtunes.core import podcasts
        unplayed, played = podcasts.removal_days(conn)
        info["podcast_remove_unplayed_days"] = str(unplayed) if unplayed else ""
        info["podcast_remove_played_days"] = str(played) if played else ""
        if declined_name and declined_name != info["library_name"]:
            info["library_name_declined"] = declined_name
        out.executemany("INSERT INTO info VALUES (?, ?)", info.items())
        _write_podcasts(out, conn)
        _write_sponsor_segments(out, conn, placed)
        by_pid = {t["persistent_id"]: t for t in library.load_tracks(conn)}
        rows = []
        for pid, path_on_phone in placed.items():
            track = by_pid.get(pid)
            if track is None:
                continue
            cover = covers.get(pid)
            rows.append((pid, path_on_phone, cover, *(track.get(c) for c in columns)))
        marks = ", ".join("?" for _ in range(3 + len(columns)))
        out.executemany(f"INSERT INTO tracks VALUES ({marks})", rows)
        folder_of = _write_folders(out, conn)
        for position, entry in enumerate(playlists):
            blobs = conn.execute("SELECT smart_info, smart_criteria FROM playlists WHERE "
                                 "persistent_id = ? AND is_smart", (entry["persistent_id"],)
                                 ).fetchone() or (None, None)
            out.execute("INSERT INTO playlists VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (entry["persistent_id"], entry["name"], int(entry.get("is_smart") or 0),
                         position, lists_files.get(entry["persistent_id"]), blobs[0], blobs[1],
                         folder_of.get(entry["persistent_id"])))
            ids = [t["persistent_id"] for t in library.load_tracks_by_ids(conn, entry["track_ids"])]
            out.executemany("INSERT INTO playlist_items VALUES (?, ?, ?)",
                            [(entry["persistent_id"], i, pid) for i, pid in enumerate(ids)
                             if pid in placed])
        _write_references(out, conn, playlists, placed)
        _write_equalizer(out, conn)
        _write_radio_mixes(out, conn)
        out.commit()
    finally:
        out.close()


def playlist_text(entry: dict, tracks: list[dict], placed: dict) -> str:
    """An .m3u8 playlist; paths are relative to the Playlists folder."""
    lines = ["#EXTM3U", f"#PLAYLIST:{entry['name']}"]
    for t in tracks:
        path = placed.get(t["persistent_id"])
        if not path:
            continue
        seconds = round((t.get("total_time") or 0) / 1000)
        who = t.get("artist") or ""
        lines.append(f"#EXTINF:{seconds},{who + ' - ' if who else ''}{t.get('name') or ''}")
        lines.append("../" + path)
    return "\n".join(lines) + "\n"


# ---- The sync ---------------------------------------------------------------------------

def waiting_text(seconds: float) -> str:
    """The status line while the phone has not answered one request for a while
    (after songs are removed, Windows has kept a phone busy for minutes)."""
    minutes = int(seconds // 60)
    so_far = f"{minutes} min" if minutes else f"{int(seconds)} s"
    return f"Waiting for the phone to answer ({so_far})…"


def sync(conn: sqlite3.Connection, phone: Phone, record: ipod_settings.DeviceRecord,
         progress=None, confirm=None, confirm_playlists=None, stop=None,
         confirm_rename=None) -> SyncReport:
    """See _sync. While it runs, a request the phone is slow to answer shows
    as "Waiting for the phone to answer" instead of the sync seeming to hang."""
    def waiting(what, seconds):
        log.info("still waiting for the phone (%s, %.0f s so far)", what, seconds)
        if progress is not None:
            progress(waiting_text(seconds), 0, 0)

    phonepath.on_waiting(waiting)
    try:
        return _sync(conn, phone, record, progress, confirm, confirm_playlists, stop,
                     confirm_rename)
    finally:
        phonepath.not_waiting(waiting)


def _sync(conn: sqlite3.Connection, phone: Phone, record: ipod_settings.DeviceRecord,
          progress=None, confirm=None, confirm_playlists=None, stop=None,
          confirm_rename=None) -> SyncReport:
    """Sync this phone. progress(text, done, total) may return False to stop
    copying; confirm(adding, removing, removals) is asked before anything on the
    phone changes; confirm_playlists(names) before deleting playlists the phone
    deleted (no: they're kept, and go back to the phone); confirm_rename(current,
    new) before taking a library name set on the phone (no: this one stays, and
    goes back to the phone). stop: a threading.Event that also cuts a long copy
    short. Raises OSError if the phone can't be written to."""
    report = SyncReport()
    settings = record.settings

    def tell(text, done=0, total=0, can_stop=True):
        if progress is not None and progress(text, done, total) is False and can_stop:
            raise SyncCancelled()

    storage = phone.storage(settings.android_storage, settings.android_storage_kind)
    if settings.android_storage_kind == "removable" and storage is not None and \
            device_storage_kind(phone, storage) != "removable":
        raise OSError(f"The SD card chosen for this phone (“{settings.android_storage}”) "
                      "is not there. Put it back, or choose another storage on the phone's page.")
    if storage is None:
        raise OSError("Cannot see the phone's storage. Unlock the phone and choose "
                      "“File transfer” in its USB notification.")
    root = phonepath.phone_root(storage) / FOLDER
    # An SD card that's worn out or counterfeit fails partway through big files
    # (Input/output errors, or the phone stops taking data): said as such.
    on_card = device_storage_kind(phone, storage) == "removable"
    log.info("syncing %s %s (%s), storage %s%s, LuxTunes folder %s", phone.maker, phone.model,
             phone.key, settings.android_storage or "default", " (SD card)" if on_card else "",
             root)
    tell("Reading the phone…")
    (root / MEDIA).mkdir(parents=True, exist_ok=True)     # there even before the first song
    manifest = read_manifest(root)
    files: dict = manifest["files"]

    # 1. What a player on the phone sends back: songs added there, details
    # edited there, plays, skips and ratings, then its playlist changes; then
    # changes.json is emptied straight away.
    merged = phone_changes.read(root)
    report.problems += merged.problems
    _log_phone_changes(conn, root, merged)
    _apply_phone_subscriptions(conn, merged, report)
    _import_phone_songs(conn, root, merged, manifest, record, report, tell)
    # The equalizer first: a song's preset set on the phone (edits) may be one
    # the phone has just made.
    _apply_phone_equalizer(conn, merged, report)
    _apply_phone_edits(conn, merged, report)
    _apply_phone_library_name(conn, merged, report, manifest, confirm_rename)
    report.stats = stats.merge(conn, merged.tracks)
    log.info("from the phone: %d plays, %d skips, %d ratings added to the library",
             report.stats.plays, report.stats.skips, report.stats.ratings)
    _apply_phone_positions(conn, merged)
    _apply_phone_sponsor_segments(conn, merged)
    _apply_phone_podcast_settings(conn, merged)
    _apply_phone_playlists(conn, root, merged, manifest, record, report, confirm_playlists)
    _empty_changes(root, merged)

    # 2. What should be there.
    from luxtunes.core import smart
    smart.refresh_all(conn)
    clean = settings.android_delete_unselected
    on_phone = sum(int(f.get("size") or 0) for f in files.values())
    room = ipod_plan_space(storage, on_phone)
    the_plan = ipod_plan.build_plan(conn, settings, free_space=room, kbps_for=transfer_kbps,
                                    phone=True)
    wanted = {t["persistent_id"]: t for t in the_plan.tracks if t.get("persistent_id")}
    if not clean and room is not None:
        # What's kept but no longer chosen still takes up room.
        kept = sum(int(f.get("size") or 0) for pid, f in files.items() if pid not in wanted)
        if kept:
            the_plan = ipod_plan.build_plan(conn, settings, free_space=room - kept,
                                            kbps_for=transfer_kbps, phone=True)
            wanted = {t["persistent_id"]: t for t in the_plan.tracks if t.get("persistent_id")}
    report.problems += [f"{t.get('name')}: file not found" for t in the_plan.missing]
    present = existing_files(root)
    log.info("plan: %d items wanted (%d already recorded on the phone), %d files found in the "
             "media folder, delete unselected: %s", len(wanted), len(files), len(present), clean)
    adopted = adopt_same_songs(files, wanted, present)
    if adopted:
        log.info("%d songs already on the phone (synced from another library with the same "
                 "files) are kept, not copied again", adopted)

    def changed(pid: str, track: dict) -> bool:
        entry = files.get(pid)
        if entry is None or entry.get("path") not in present:
            return True
        source = find_file(track.get("location"))
        try:
            st = os.stat(source) if source else None
        except OSError:
            st = None
        return st is not None and (st.st_size != entry.get("source_size")
                                   or st.st_mtime_ns != entry.get("source_mtime"))

    # With "Delete media not in this selection" on: whatever was synced before
    # but isn't chosen now, and stray files in LuxTunes Media that no sync put
    # there. Off: those stay. Either way, nothing outside the LuxTunes folder.
    to_remove = [pid for pid in files if pid not in wanted] if clean else []
    ours = {f["path"].casefold() for f in files.values()} | \
        {c.casefold() for c in manifest.get("covers") or []}
    strays = sorted(p for p in present if p.casefold() not in ours
                    and not PurePosixPath(p).name.startswith(".")) if clean else []
    to_copy = [t for pid, t in wanted.items() if changed(pid, t)]
    log.info("to copy: %d (%.1f GB); to remove: %d, plus %d stray files", len(to_copy),
             sum(int(t.get("size") or 0) for t in to_copy) / 1e9, len(to_remove), len(strays))
    in_library = {r[0] for r in conn.execute("SELECT persistent_id FROM tracks")}
    removals = [Removal(files[pid].get("name") or "", files[pid].get("artist") or "",
                        files[pid].get("album") or "",
                        "Not in your sync settings" if pid in in_library
                        else "Not in your LuxTunes library")
                for pid in to_remove]
    removals += [Removal(PurePosixPath(p).name, "",
                         str(PurePosixPath(p).parent.relative_to(MEDIA)),
                         "Not synced by LuxTunes") for p in strays]
    if confirm is not None and not confirm(len(to_copy), len(removals), removals):
        # Nothing on the phone changes, but its database still gets brought up
        # to date with what's there (the phone's own changes are in already).
        report.cancelled = True
        _finish(conn, root, phone, record, report, manifest, the_plan, tell, stopped=True,
                on_phone=present)
        return report

    # 3. Take off what's no longer wanted (only ever inside the LuxTunes folder).
    gone = [(files[pid]["path"], pid, files[pid].get("name")) for pid in to_remove] + \
           [(p, None, PurePosixPath(p).name) for p in strays]
    stuck: list[str] = []

    def removed(relative, pid):
        _remove_empty_folders(root, relative)
        if pid is not None:
            del files[pid]
        report.removed += 1

    def not_removed(relative, pid, name, error):
        if pid is None:
            stuck.append(name)               # a leftover file the phone won't let go of
            log.warning("couldn't remove leftover %s from the phone: %s", relative, error)
        else:
            report.problems.append(f"{name}: {getattr(error, 'strerror', None) or error}")

    # A phone reached through Windows Portable Devices gets ONE removal request:
    # every file, then the folders they leave empty. A later request there can
    # keep it busy for minutes, whatever it names, and so can listing a
    # folder something was just removed from. A phone folder (Linux) takes
    # removals one at a time.
    batch = max(len(gone), 1) if isinstance(root, PhonePath) else 1
    i = 0
    while i < len(gone):
        # Stop works here too: what's removed so far is recorded below, and the
        # rest is removed next time.
        if (progress is not None and progress("Removing media from the phone…", i, len(gone))
                is False) or (stop is not None and stop.is_set()):
            log.info("stopped while removing: %d of %d removed", report.removed, len(gone))
            report.cancelled = True
            break
        chunk, i = gone[i:i + batch], i + batch
        began = time.monotonic()
        if batch == 1:
            relative, pid, name = chunk[0]
            log.debug("removing %s", relative)
            try:
                _delete(root, relative)
            except OutsideFolder as error:
                report.problems.append(f"{name}: {error}")
                if pid is not None:
                    del files[pid]               # a bad entry in the record: forget it
                continue
            except OSError as error:
                not_removed(relative, pid, name, error)
                continue
            removed(relative, pid)
        else:
            targets = []
            for relative, pid, name in chunk:
                try:
                    targets.append((contained(root, relative), relative, pid, name))
                except OutsideFolder as error:
                    report.problems.append(f"{name}: {error}")
                    if pid is not None:
                        del files[pid]
            for _, relative, _, _ in targets:
                log.debug("removing %s", relative)
            emptied = _folders_left_empty(root, [t[0] for t in targets])
            try:
                failed = phonepath.remove_files([t[0] for t in targets] + emptied)
            except OSError as error:
                failed = {t[0]: error for t in targets}
            for path, relative, pid, name in targets:
                if path in failed:
                    not_removed(relative, pid, name, failed[path])
                else:
                    if pid is not None:
                        del files[pid]
                    report.removed += 1
        if time.monotonic() - began > 2:
            log.info("removing %d file(s) took %.1f s", len(chunk), time.monotonic() - began)
    if stuck:
        report.problems.append(
            f"{len(stuck):,} leftover file{'s' if len(stuck) != 1 else ''} on the phone could not "
            "be removed (" + ", ".join(stuck[:5]) + (", …" if len(stuck) > 5 else "") + "). "
            "These are usually left by an earlier copy that failed. Your songs are not affected. "
            "To clear them, unplug the phone, restart it, and sync again.")

    if report.cancelled:
        _finish(conn, root, phone, record, report, manifest, the_plan, tell, stopped=True,
                on_phone=present, stop=stop)
        return report

    # 4. Copy new and changed songs.
    taken = {f["path"].casefold() for f in files.values()}      # incl. kept ones
    copier = Copier()
    stalled = False
    card_warned = False                 # the SD card advice, once per sync
    fresh: set[str] = set()                   # album folders that got songs this sync
    new_covers: set[str] = set()              # covers written this sync
    names = PhoneNames(root)
    scratch = tempfile.TemporaryDirectory(prefix="luxtunes-android-")
    try:
        for i, track in enumerate(to_copy):
            pid = track["persistent_id"]
            source = find_file(track.get("location"))
            if source is None:
                report.problems.append(f"{track.get('name')}: file not found")
                continue
            kbps = transfer_kbps(track, settings)
            sending = source
            if kbps is not None:
                tell(f"Converting “{track.get('name')}”", i, len(to_copy))
                sending = _convert_for_ipod(source, kbps, scratch.name, report, track)
                if sending is None:
                    continue
                _tag_converted(sending, source, track)
            title = track.get("name") or ""
            tell(f"Copying “{title}”", i, len(to_copy))
            old = files.get(pid)
            if old:
                taken.discard(old["path"].casefold())
            relative = names.resolve(phone_path(track, Path(sending).suffix.lower(), taken))
            shown = [0.0]

            def copying(wrote, size, finishing, title=title, i=i):
                # Big files (audiobooks, movies) show how far they've got.
                now = time.monotonic()
                if size < 50_000_000 or (now - shown[0] < 0.5 and not finishing):
                    return
                shown[0] = now
                text = (f"Finishing “{title}” on the phone…" if finishing else
                        f"Copying “{title}” ({wrote / 1e6:,.0f} of {size / 1e6:,.0f} MB)")
                if progress is not None:
                    progress(text, i, len(to_copy))
            log.debug("copying %s (%s) to %s", source, f"converted to {kbps} kbps"
                      if kbps is not None else "as it is", relative)
            try:
                try:
                    _copy(sending, root, relative, stop, copier, copying)
                except OSError as error:
                    if (not isinstance(error, PhoneStalled) and lost_connection(error)
                            and not phone_answers(root)):
                        # The phone (or the cable) dropped the connection: every
                        # further file would fail the same way, after a long wait.
                        raise PhoneStalled(f"the connection to the phone was lost "
                                           f"({error.strerror or error})") from error
                    raise
            except PhoneStalled as error:
                # The phone stopped answering: no more copying this time (each
                # further file would hang the same way). What's there is kept.
                if on_card:
                    log.error("the SD card stopped accepting %s: %s", relative, error)
                    report.problems.append(card_problem(title, error))
                else:
                    report.problems.append(
                        f"{title}: {error}. The sync stopped there. Unlock the phone and sync "
                        "again; if it keeps happening with this item, the sync log has the "
                        "details (Help → Show Sync Logs).")
                if old and old["path"].casefold() != relative.casefold():
                    taken.add(old["path"].casefold())
                else:
                    files.pop(pid, None)
                stalled = True
                report.cancelled = True
                break
            except OSError as error:
                log.warning("couldn't copy %s: %s", relative, error)
                report.problems.append(f"{track.get('name')}: {error.strerror or error}")
                if on_card and lost_connection(error) and not card_warned:
                    card_warned = True          # once per sync, after the first such error
                    report.problems.append(CARD_ADVICE)
                if old and old["path"].casefold() != relative.casefold():
                    taken.add(old["path"].casefold())     # the old copy stays for now
                else:
                    files.pop(pid, None)
                continue
            finally:
                if sending != source:
                    try:
                        os.remove(sending)
                    except OSError:
                        pass
            st = os.stat(source)
            files[pid] = {"path": relative, "size": (root / relative).stat().st_size
                          if kbps is not None else st.st_size,
                          "source_size": st.st_size, "source_mtime": st.st_mtime_ns,
                          "name": track.get("name"), "artist": track.get("artist"),
                          "album": track.get("album")}
            names.add(relative)
            if old and old["path"].casefold() != relative.casefold():
                # Moved (e.g. its album was renamed): the old copy goes only
                # now that the new one is there.
                try:
                    _delete(root, old["path"])
                    _remove_empty_folders(root, old["path"])
                except OSError:
                    pass
            report.added += 1
            # The album's cover goes with its first song, so it's there even if
            # the sync is stopped later.
            fresh.add(str(PurePosixPath(relative).parent))
            _add_cover(root, relative, track, source, manifest, report, new_covers)
            if report.added % SAVE_EVERY == 0:
                # Now and then, the record of what's here (if LuxTunes is cut
                # off, the next sync knows these songs are already there).
                _save_manifest(root, manifest, conn)
    except SyncCancelled:
        log.info("stopped while copying (%d copied)", report.added)
        report.cancelled = True
    finally:
        copier.close()
        scratch.cleanup()
        # What's there now, even if stopped. If the phone stopped answering, even
        # this may hang: it gets a minute, then the next sync works it out.
        record_bytes = _manifest_bytes(manifest, conn)     # (the library: this thread only)
        if not _within(lambda: _write(root, MANIFEST, record_bytes), 60):
            log.error("couldn't save the sync record on the phone (it isn't answering)")

    # 5–7. Covers, playlists and the database, also after Stop: they describe
    # exactly what's on the phone now, so a player can use the songs copied so far.
    if stalled:
        # The playlists and the database are left as they were: writing them to a
        # phone that stopped answering would hang. The next sync brings them up to date.
        log.error("the phone stopped answering; playlists and library.db weren't updated")
        return report
    _finish(conn, root, phone, record, report, manifest, the_plan, tell,
            stopped=report.cancelled, fresh=fresh, on_phone=present | new_covers, stop=stop)
    return report


def _tag_converted(converted: str, source: str, track: dict) -> None:
    """A converted copy has no tags (FFmpeg drops them): write the library's
    details, lyrics and the original's artwork into it, so players on the
    phone show them. The library's own file is never touched."""
    from luxtunes.core import tags as tag_io
    fields = {k: track.get(k) for k in tag_io.TAG_FIELDS}
    art = artwork_reader.read_embedded_artwork(source)
    try:
        tag_io.write_tags(converted, fields,
                          lyrics=track.get("lyrics") or tag_io.UNCHANGED,
                          artworks=[art] if art else tag_io.UNCHANGED)
    except (tag_io.TagError, OSError, ValueError) as error:
        log.warning("couldn't tag the converted copy of %s: %s", source, error)


def _is_png(art: bytes) -> bool:
    return art[:4] == b"\x89PNG"


def _cover_name(folder: str, art: bytes | None = None, number: int = 1,
                png: bool | None = None) -> str:
    """cover.jpg for an album folder's first picture, cover-2.jpg, cover-3.jpg…
    for the others (.png for a PNG picture)."""
    png = _is_png(art) if png is None else png
    stem = "cover" if number == 1 else f"cover-{number}"
    return f"{folder}/{stem}.{'png' if png else 'jpg'}"


def _art_hash(art: bytes) -> str:
    return hashlib.sha1(art).hexdigest()


def _source_stat(source: str | None):
    try:
        return os.stat(source) if source else None
    except OSError:
        return None


def _remember_art(manifest: dict, pid: str, st, art: bytes | None) -> None:
    """What a song's embedded picture is (or that it has none), with the size and
    time of its file, so later syncs only read it again once the file changes."""
    manifest.setdefault("art", {})[pid] = {
        "size": st.st_size, "mtime": st.st_mtime_ns,
        "hash": _art_hash(art) if art else None, "png": bool(art) and _is_png(art)}


def _add_cover(root: Path, relative: str, track: dict, source: str, manifest: dict,
               report: SyncReport, new_covers: set | None = None) -> None:
    """cover.jpg for this song's album folder, if it has none yet (so it's there
    even if the sync is stopped; _write_covers sorts out the rest)."""
    if (track.get("media_kind") or "music") not in library.AUDIO_KINDS:
        return
    folder = str(PurePosixPath(relative).parent)
    covers = manifest.setdefault("covers", [])
    if any(str(PurePosixPath(c).parent) == folder for c in covers):
        return
    art = artwork_reader.read_embedded_artwork(source)
    st = _source_stat(source)
    if st is not None and track.get("persistent_id"):
        _remember_art(manifest, track["persistent_id"], st, art)
    if not art:
        return                       # another song of the album may have one (see _write_covers)
    cover = _cover_name(folder, art)
    try:
        _write(root, cover, art)
        covers.append(cover)
        manifest.setdefault("cover_hashes", {})[cover] = _art_hash(art)
        if new_covers is not None:
            new_covers.add(cover)
    except OSError as error:
        report.problems.append(f"Cover for {folder}: {error.strerror or error}")


def _finish(conn, root: Path, phone: Phone, record, report: SyncReport, manifest: dict,
            the_plan, tell, stopped: bool, fresh: set[str] = frozenset(),
            on_phone: set[str] | None = None, stop=None) -> None:
    placed = {pid: f["path"] for pid, f in manifest["files"].items()}

    # 5. Album covers (cover.jpg for players that look for it next to the songs, plus
    # cover-2.jpg… when an album's songs carry different pictures).
    # After Stop, only the covers already there (no artwork is read, to stop quickly).
    by_pid = {t["persistent_id"]: t for t in library.load_tracks(conn) if t.get("persistent_id")}
    def covers_progress(done, total):
        # Stop works during the covers too: the rest are done next time.
        # ("Checking": most albums already have theirs; only new or changed ones are sent)
        tell("Checking album covers…", done, total, can_stop=False)
        if stop is not None and stop.is_set() and not report.cancelled:
            log.info("stopped while adding album covers (%d of %d album folders done)",
                     done, total)
            report.cancelled = True
        return stop is None or not stop.is_set()
    covers = _write_covers(root, placed, by_pid, manifest, report, read_new=not stopped,
                           fresh=fresh, on_phone=on_phone, tell=covers_progress,
                           save=lambda: _save_manifest(root, manifest, conn))
    stopped = stopped or report.cancelled

    # 6. Playlists as .m3u8 files.
    tell("Writing playlists…", can_stop=False)
    lists_files = _write_playlists(conn, root, the_plan.playlists, placed, manifest)
    manifest["sent_playlists"] = [p["persistent_id"] for p in the_plan.playlists]
    report.playlists = len(lists_files)

    # Its podcast episodes, older ones too, get their sponsor segments looked
    # for here (core/podcast_skips.py), for the next sync's library.db.
    from luxtunes.core import podcast_skips
    podcast_skips.remember_on_phone(
        conn, record.key, [pid for pid in placed
                           if (by_pid.get(pid) or {}).get("media_kind") == "podcast"])

    # 7. The database for players that want everything.
    tell("Writing the library database…", can_stop=False)
    with tempfile.TemporaryDirectory(prefix="luxtunes-android-db-") as folder:
        local = os.path.join(folder, DATABASE)
        build_database(local, conn, placed, covers, the_plan.playlists, lists_files,
                       manifest.get("declined_library_name"))
        # The same as on the phone already (all but its time of writing): left
        # as it is (see _write: a removal can keep a phone busy for minutes).
        content = database_fingerprint(local)
        if content == manifest.get("database_content") and (root / DATABASE).is_file():
            log.info("the library database on the phone is up to date: not written again")
        else:
            # Through the helper (see copier.py), so a phone that stopped answering
            # can't hang LuxTunes here. Not stoppable: it's quick, and a player needs it.
            copier = Copier()
            try:
                _copy(local, root, DATABASE, None, copier)
            except OSError as error:            # a stalled phone, or the copy didn't work
                log.error("couldn't write the library database to the phone: %s", error)
                report.problems.append(f"The library database could not be written to the "
                                       f"phone: {error}. Sync again to update it.")
                return
            finally:
                copier.close()
            manifest["database_content"] = content
    try:
        _save_manifest(root, manifest, conn)
    except OSError as error:            # the phone stopped answering at the very end
        log.error("couldn't save the sync record on the phone: %s", error)
        report.problems.append(f"The sync record could not be saved on the phone "
                               f"({error.strerror or error}). Sync again to finish.")
        return
    # 8. Wi-Fi sync pairing, over the cable (pairing.py): only for a phone
    # ticked for it, with Wi-Fi sync allowed.
    from luxtunes.core.android import pairing
    try:
        pairing.exchange(conn, root, phone, report.problems)
    except OSError as error:
        log.warning("Wi-Fi sync pairing was not finished: %s", error)
        report.problems.append("Wi-Fi sync pairing could not be finished "
                               f"({error.strerror or error}). Sync by cable again.")
    if not stopped:
        ipod_settings.mark_synced(conn, record.id)      # a rename stays in LuxTunes
    log.info("%s %s: +%d -%d, %d playlists", "stopped syncing" if stopped else "synced",
             phone.name, report.added, report.removed, report.playlists)


def device_storage_kind(phone: Phone, folder: str) -> str:
    name = next((n for n, f in phone.storages.items() if f == folder), "")
    return storage_kind(name)


def media_bytes(storage: str | None) -> int:
    """How much LuxTunes has put on this storage (from its own record there)."""
    if not storage:
        return 0
    files = read_manifest(phonepath.phone_root(storage) / FOLDER)["files"]
    return sum(int(f.get("size") or 0) for f in files.values())


def ipod_plan_space(storage: str, on_phone: int) -> int | None:
    """Room for songs: free space plus what LuxTunes already put there."""
    try:
        return phonepath.disk_usage(storage)[1] + on_phone
    except OSError:
        return None


def _manifest_bytes(manifest: dict, conn) -> bytes:
    manifest["version"] = FORMAT_VERSION
    manifest["library_id"] = library_id(conn)
    return json.dumps(manifest, indent=1).encode("utf-8")


def _save_manifest(root: Path, manifest: dict, conn) -> None:
    _write(root, MANIFEST, _manifest_bytes(manifest, conn))


SAVE_COVERS_EVERY = 100


def _write_covers(root: Path, placed: dict, tracks: dict, manifest: dict,
                  report: SyncReport, read_new: bool = True, fresh=frozenset(),
                  on_phone: set[str] | None = None, tell=None, save=None) -> dict:
    """The cover files of each album folder, and which one shows each song.
    Returns persistent id -> cover path (for tracks.artwork).

    An album whose songs carry different pictures (the first 12 songs with the
    standard edition's cover, the last 6 with the deluxe one's) gets one file per
    picture: the first in disc and track order is cover.jpg (what other players
    look for), the next cover-2.jpg, then cover-3.jpg…, each .png for a PNG.
    Each song points to its own picture; a song without one to cover.jpg.

    Speed: each song's picture is known by a hash kept in the record ("art"),
    with its file's size and time, so a song's artwork is only read again when
    its file changed. A cover file is only written when its picture is new or
    changed ("cover_hashes"). read_new False (after Stop): nothing is read or
    deleted; the covers already there stay, and songs point to them as far as
    the record knows.

    on_phone: the files known to be on the phone (read once at the start of
    the sync, plus covers written since). Asking the phone about each cover
    instead takes a second or more per album over USB: many minutes for a big
    library. (fresh: unused now, kept for callers.)

    tell(done, total) returning False (Stop) stops the reading and writing: the
    remaining folders keep the covers already there, nothing is deleted, and the
    next sync carries on where this one stopped. save(): the record is saved
    every SAVE_COVERS_EVERY folders, so even a crash loses little."""
    old = list(manifest.get("covers") or [])
    old_hashes = dict(manifest.get("cover_hashes") or {})
    cache = dict(manifest.get("art") or {})
    there = {p.casefold() for p in on_phone} if on_phone is not None else None
    written: set[str] = set()

    def exists(relative: str) -> bool:
        if relative in written:
            return True
        if there is not None:
            return relative.casefold() in there
        return (root / relative).exists()

    pictures_read: dict[str, bytes] = {}       # hash -> picture, read this sync

    def art_of(pid: str, song: dict) -> dict | None:
        entry = cache.get(pid)
        if not read_new:
            return entry
        source = find_file(song.get("location"))
        st = _source_stat(source)
        if st is None:
            return entry
        if entry and entry.get("size") == st.st_size and entry.get("mtime") == st.st_mtime_ns:
            return entry
        art = artwork_reader.read_embedded_artwork(source)
        _remember_art(manifest, pid, st, art)
        if art:
            pictures_read[_art_hash(art)] = art
        return manifest["art"][pid]

    def picture(digest: str, holders: list[dict]) -> bytes | None:
        if digest in pictures_read:
            return pictures_read[digest]
        for song in holders:
            art = artwork_reader.read_embedded_artwork(find_file(song.get("location")))
            if art and _art_hash(art) == digest:
                return art
        return None

    by_folder: dict[str, list[str]] = {}
    for pid, path in sorted(placed.items(), key=lambda item: item[1]):
        by_folder.setdefault(str(PurePosixPath(path).parent), []).append(pid)

    manifest["art"] = cache                   # art_of adds to it
    covers: dict[str, str] = {}               # persistent id -> cover path
    kept: list[str] = []                      # cover files in use after this sync
    hashes: dict[str, str] = {}
    complete = read_new                       # every folder looked at (deleting is safe)
    for done, (folder, pids) in enumerate(sorted(by_folder.items())):
        if tell is not None and done % 25 == 0:
            if tell(done, len(by_folder)) is False and read_new:
                read_new = complete = False   # Stop: keep the rest as they are
        if save is not None and read_new and done and done % SAVE_COVERS_EVERY == 0:
            # Progress so far (the old covers stay listed until they're replaced).
            manifest["covers"] = sorted(set(kept) | set(old))
            manifest["cover_hashes"] = {**old_hashes, **hashes}
            try:
                save()
            except OSError as error:
                log.warning("couldn't save the sync record midway: %s", error)
        songs = [(p, tracks[p]) for p in pids if p in tracks and
                 (tracks[p].get("media_kind") or "music") in library.AUDIO_KINDS]
        if not songs:
            continue
        pictures_read.clear()                 # only this folder's pictures stay in memory
        known = [(pid, song, art_of(pid, song)) for pid, song in songs]
        if not read_new:
            # After Stop: keep what's there; point songs at it from the record.
            here = [c for c in old if str(PurePosixPath(c).parent) == folder and exists(c)]
            if not here:
                continue
            first = next((c for c in here if PurePosixPath(c).stem == "cover"), sorted(here)[0])
            by_hash = {old_hashes[c]: c for c in here if c in old_hashes}
            for pid, _song, info in known:
                covers[pid] = by_hash.get((info or {}).get("hash"), first)
            kept += here
            hashes.update({c: old_hashes[c] for c in here if c in old_hashes})
            continue
        # The folder's pictures, in order of first appearance (disc and track order).
        order: list[tuple[str, bool]] = []
        for _pid, _song, info in known:
            digest = (info or {}).get("hash")
            if digest and digest not in (d for d, _ in order):
                order.append((digest, bool(info.get("png"))))
        if not order:
            continue
        names: dict[str, str] = {}
        for number, (digest, png) in enumerate(order, start=1):
            relative = _cover_name(folder, number=number, png=png)
            if number == 1 and relative in old and relative not in old_hashes and exists(relative):
                # A cover.jpg from before LuxTunes remembered which picture each
                # cover holds: it was made from this same first picture, so it
                # stays (rewriting every album's cover over USB took over an hour).
                old_hashes[relative] = digest
            if old_hashes.get(relative) != digest or not exists(relative):
                data = picture(digest, [s for _p, s, i in known if (i or {}).get("hash") == digest])
                if data is None:
                    continue                  # the file changed since: next sync
                try:
                    _write(root, relative, data)
                    written.add(relative)
                except OSError as error:
                    report.problems.append(f"Cover for {folder}: {error.strerror or error}")
                    continue
            names[digest] = relative
            kept.append(relative)
            hashes[relative] = digest
        if not names:
            continue
        first = names.get(order[0][0]) or next(iter(names.values()))
        for pid, _song, info in known:
            covers[pid] = names.get((info or {}).get("hash"), first)
    if complete:
        for gone in set(old) - set(kept):
            try:
                _delete(root, gone)
                _remove_empty_folders(root, gone)
            except OSError:
                pass
        # Forget songs no longer on the phone.
        manifest["art"] = {pid: e for pid, e in manifest["art"].items() if pid in placed}
    if complete:
        manifest["covers"] = sorted(set(kept))
        manifest["cover_hashes"] = hashes
    else:
        # Stopped: everything still there stays listed, and what's remembered
        # stays remembered, so the next sync picks up from here.
        manifest["covers"] = sorted(set(kept) | {c for c in old if exists(c)})
        manifest["cover_hashes"] = {**old_hashes, **hashes}
    manifest.pop("no_cover", None)            # from before: the "art" record replaces it
    return covers


def _write_playlists(conn, root: Path, playlists: list[dict], placed: dict,
                     manifest: dict) -> dict:
    """Returns playlist persistent id -> its file (relative to the LuxTunes folder).
    A playlist file that hasn't changed since the last sync isn't written again
    (each write to the phone takes a moment)."""
    import hashlib
    written = {}
    names = set()
    old_hashes = manifest.get("playlist_hashes") or {}
    hashes = {}
    for entry in playlists:
        name = organize.safe_name(entry["name"] or "Playlist", organize.FOLDER_MAX, True)
        while name.casefold() in names:
            name += " 2"
        names.add(name.casefold())
        relative = f"{PLAYLISTS}/{name}.m3u8"
        tracks = library.load_tracks_by_ids(conn, entry["track_ids"])
        data = playlist_text(entry, tracks, placed).encode("utf-8")
        digest = hashlib.sha1(data).hexdigest()
        if old_hashes.get(relative) != digest or not (root / relative).exists():
            _write(root, relative, data)
        hashes[relative] = digest
        written[entry["persistent_id"]] = relative
    for gone in set(manifest.get("playlists") or []) - set(written.values()):
        try:
            _delete(root, gone)
        except OSError:
            pass
    manifest["playlists"] = sorted(written.values())
    manifest["playlist_hashes"] = hashes
    return written
