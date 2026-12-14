"""Syncing an iPod, with LuxTunes' own iPod engine (itdb/).

The order of a sync:
  1. Open the iPod's database. That also reads "Play Counts" (or a shuffle's
     iTunesStats), the iPod's record of plays, skips and rating changes since
     the last sync.
  2. Add those to the library (stats.merge: only ever adds, never resets),
     then rename "Play Counts" so the same plays can never be counted twice.
  3. Work out the plan (plan.py) and compare it with what's on the iPod:
     remove songs that aren't wanted any more (from the iPod only), copy the
     missing ones, and refresh every song's details (names, ratings, play
     counts...) from the library. A wanted song whose file can't be found on
     this computer stays on the iPod.
  4. Rebuild the playlists, set the iPod's name, and save the database
     (with the signature the iPod checks).
  5. On an iPod that also runs Rockbox: its plays, playlists, and tags and
     covers it can read (rockbox.py).

Nothing here deletes or changes anything in the library except step 2.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from luxtunes.core import artwork as artwork_reader
from luxtunes.core import library
from luxtunes.core.ipod import gapless, plan as ipod_plan, rockbox, stats
from luxtunes.core.ipod import settings as ipod_settings
from luxtunes.core.ipod.errors import IPodDatabaseError
from luxtunes.core.ipod.itdb.itunesdb import (MEDIATYPE_AUDIO, MEDIATYPE_AUDIOBOOK,
                                             MEDIATYPE_MOVIE, MEDIATYPE_PODCAST,
                                             MEDIATYPE_TVSHOW)
from luxtunes.core.ipod.device import IPod, usb_details
from luxtunes.core.convert import ffmpeg_path
from luxtunes.core.paths import find_file
from luxtunes.ui.formatting import name_with_featured

log = logging.getLogger(__name__)

# iPod classic (all of 6G/6.5G/7G) reports this USB product id; they need hash58.


class SyncCancelled(Exception):
    pass


@dataclass
class SyncReport:
    added: int = 0
    removed: int = 0
    updated: int = 0
    playlists: int = 0
    stats: stats.MergeResult | None = None
    problems: list[str] = field(default_factory=list)
    cancelled: bool = False
    photos: int = 0
    phone_playlists: object = None     # Android: changes.PlaylistResult from the phone
    equalizer_from_phone: bool = False  # Android: the phone's equalizer was taken
    artwork_restored: int = 0          # iPod: songs given back artwork they were missing
    imported: list = field(default_factory=list)   # Android: track ids of songs added on the phone
    edited: list = field(default_factory=list)     # Android: track ids edited on the phone
    library_renamed: str | None = None             # Android: the library's new name from the phone
    rockbox_plays: int = 0             # iPod with Rockbox: plays read from its log
    rockbox_playlists: int = 0         # …playlists written for it
    rockbox_fixed: int = 0             # …song files given tags or a cover it can show
    gapless_added: int = 0             # iPod: songs already on it given gapless details
    adopted: int = 0                   # iPod: songs on it under another ID, kept (not copied again)


@dataclass
class Removal:
    """A song the sync is about to take off the iPod, and why."""
    name: str
    artist: str
    album: str
    reason: str


def get_str(track, field: str) -> str | None:
    """A song's text field."""
    return getattr(track, field)


def set_str(track, field: str, value) -> None:
    setattr(track, field, None if value in (None, "") else str(value))


def same_track(a, b) -> bool:
    """The same song on the iPod (not just the same ID)."""
    return a.contents is b.contents


def describe_removals(to_remove, on_ipod: dict, library_ids: set[int]) -> list[Removal]:
    removals = []
    for pointer in to_remove:
        t = pointer.contents
        if not same_track(on_ipod[t.dbid], pointer):
            reason = "A second copy of a song that stays on the iPod"
        elif t.dbid not in library_ids:
            reason = "Not in your LuxTunes library"
            kind = (get_str(t, "filetype") or "") + (get_str(t, "ipod_path") or "")
            if "protected" in kind.lower() or kind.lower().endswith(".m4p"):
                reason += " (protected file from the iTunes Store)"
        else:
            reason = "Not in your sync settings"
        removals.append(Removal(get_str(t, "title") or "", get_str(t, "artist") or "",
                                get_str(t, "album") or "", reason))
    return removals


# ---- Small conversions ------------------------------------------------------------------

def to_unix(iso: str | None) -> int:
    if not iso:
        return 0
    try:
        return int(datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        return 0


def dbid_of(track: dict) -> int:
    try:
        return int(track["persistent_id"], 16)
    except (KeyError, TypeError, ValueError):
        return 0


# ---- Songs already on the iPod under another ID ---------------------------------

ADOPT_LENGTH_MS = 2000      # the same recording: lengths within this much


def _adopt_key(name, artist, album) -> tuple:
    return tuple((value or "").strip().casefold() for value in (name, artist, album))


def adopt_matching(db, on_ipod: dict, wanted: dict, settings, alac_ok: bool) -> int:
    """Songs on the iPod whose ID is not a library song's, but that are a
    library song the sync wants there (same name, artist, album, and length,
    in the kind of file the sync would copy): given that song's ID, so the
    sync keeps the iPod's file instead of removing it and copying it again
    (an iPod last synced from another library, or from the same music added
    again). on_ipod (ID -> track) is updated. Returns how many."""
    wanting: dict[tuple, list] = {}
    for dbid, song in wanted.items():
        if dbid in on_ipod:
            continue
        for name in {song.get("name"), name_with_featured(song)}:
            for artist in {song.get("artist"), song.get("album_artist")}:
                key = _adopt_key(name, artist, song.get("album"))
                if key[0]:
                    wanting.setdefault(key, []).append((dbid, song))
    if not wanting:
        return 0
    adopted = 0
    taken: set[int] = set()
    for dbid, pointer in list(on_ipod.items()):
        if dbid in wanted:
            continue
        t = pointer.contents
        path = db.file_of(pointer) or ""
        found = None
        for artist in {get_str(t, "artist"), get_str(t, "albumartist")}:
            for new_id, song in wanting.get(_adopt_key(get_str(t, "title"), artist,
                                                       get_str(t, "album")), ()):
                if new_id in taken or abs((song.get("total_time") or 0) - (t.tracklen or 0)) \
                        > ADOPT_LENGTH_MS:
                    continue
                converted = ipod_plan.transfer_kbps(song, settings, alac_ok=alac_ok) is not None
                ours = os.path.splitext(song.get("location") or "")[1].lower()
                theirs = os.path.splitext(path)[1].lower()
                if theirs == (".m4a" if converted else ours) and theirs:
                    found = (new_id, song)
                    break
            if found:
                break
        if found is None:
            continue
        new_id, song = found
        t.dbid = new_id
        del on_ipod[dbid]
        on_ipod[new_id] = pointer
        taken.add(new_id)
        adopted += 1
        log.debug("kept the iPod's copy of %s (was ID %016X)", song.get("persistent_id"), dbid)
    if adopted:
        log.info("kept %d songs already on the iPod under another ID", adopted)
    return adopted


# ---- Copying details from the library to an iPod track -------------------------

STRING_MAP = {
    "title": "name", "album": "album", "artist": "artist", "albumartist": "album_artist",
    "genre": "genre", "composer": "composer", "comment": "comments", "grouping": "grouping",
    "sort_title": "sort_name", "sort_artist": "sort_artist", "sort_album": "sort_album",
    "sort_albumartist": "sort_album_artist", "sort_composer": "sort_composer",
    "filetype": "kind",
}


def fill_track(t, song: dict) -> None:
    """Copy one library song's details onto its iPod track."""
    for field_name, key in STRING_MAP.items():
        set_str(t, field_name, song.get(key))
    # iPods have no Featured Artist field: it goes after the name, "Song (ft. Ann, Bo)".
    set_str(t, "title", name_with_featured(song) or None)
    movie = song.get("media_kind") == "movie"
    tv = song.get("media_kind") == "tvshow"
    t.size = int(song.get("size") or t.size or 0)
    t.tracklen = int(song.get("total_time") or 0)
    t.cd_nr = int(song.get("disc_number") or 0)
    t.cds = int(song.get("disc_count") or 0)
    t.track_nr = int(song.get("track_number") or 0)
    t.tracks = int(song.get("track_count") or 0)
    t.bitrate = int(song.get("bit_rate") or 0)
    t.samplerate = min(int(song.get("sample_rate") or 0), 65535)
    t.year = int(song.get("year") or 0)
    t.BPM = int(song.get("bpm") or 0)
    rating = 0 if song.get("rating_computed") else int(song.get("rating") or 0)
    t.rating = rating
    t.app_rating = rating                    # equal = "not changed on the iPod"
    t.playcount = t.playcount2 = int(song.get("play_count") or 0)
    t.recent_playcount = 0
    t.skipcount = int(song.get("skip_count") or 0)
    t.recent_skipcount = 0
    t.time_added = to_unix(song.get("date_added"))
    t.time_modified = to_unix(song.get("date_modified"))
    t.time_played = to_unix(song.get("play_date"))
    t.last_skipped = to_unix(song.get("skip_date"))
    t.compilation = 1 if song.get("compilation") else 0
    t.checked = 0 if song.get("enabled", 1) else 1          # 0 means checked
    t.starttime = int(song.get("start_time") or 0)
    t.stoptime = int(song.get("stop_time") or 0)
    t.volume = max(-255, min(255, round((song.get("volume_adjustment") or 0) * 2.55)))
    # Sound Check's level, used when the iPod's own Sound Check is on.
    from luxtunes.core import loudness
    t.soundcheck = loudness.ipod_soundcheck(song.get("loudness"))
    t.remember_playback_position = 1 if song.get("bookmarkable") else 0
    t.skip_when_shuffling = 1 if song.get("skip_when_shuffling") else 0
    t.bookmark_time = int(song.get("bookmark_time") or 0)
    t.gapless_album_flag = 1 if song.get("part_of_gapless_album") else 0
    t.lyrics_flag = 1 if song.get("lyrics") else 0
    if tv:
        t.mediatype = MEDIATYPE_TVSHOW
        set_str(t, "tvshow", song.get("show") or song.get("album"))
        set_str(t, "tvepisode", song.get("episode_id"))
        t.season_nr = int(song.get("season") or 0)
        t.episode_nr = int(song.get("episode_number") or 0)
    else:
        t.mediatype = {"movie": MEDIATYPE_MOVIE, "podcast": MEDIATYPE_PODCAST,
                       "audiobook": MEDIATYPE_AUDIOBOOK}.get(song.get("media_kind"),
                                                           MEDIATYPE_AUDIO)
    podcast = song.get("media_kind") == "podcast"
    # A podcast's bullet on the iPod: 2 = unplayed, 1 = played (and for everything else).
    t.mark_unplayed = 2 if podcast and not song.get("play_count") else 1
    t.flag4 = 1 if podcast else 0
    t.movie_flag = 1 if movie or tv else 0
    t.dbid = dbid_of(song)
    kind = (song.get("kind") or "").lower()
    t.type2 = 1 if "mpeg" in kind else 0


def set_gapless(track, path: str) -> bool:
    """Read a song file's gapless details onto its iPod track. Without any,
    the sample count still goes on (from its length), which also marks the
    song as looked at, so it is not read again on every sync."""
    if gapless.apply(track, gapless.read(path)):
        return True
    track.samplecount = track.tracklen * track.samplerate // 1000 or 1
    return False


def add_missing_gapless(db, kept: dict, tell) -> int:
    """Gapless details for songs already on the iPod that were copied
    without them (only the start and end of each file are read)."""
    todo = [(pointer, db.file_of(pointer)) for pointer in kept.values()]
    todo = [(pointer, path) for pointer, path in todo
            if gapless.needs_details(pointer.contents, path)]
    added = 0
    for i, (pointer, path) in enumerate(todo):
        tell("Reading gapless details…", i, len(todo))
        added += set_gapless(pointer.contents, path)
    if todo:
        log.info("read gapless details of %d songs on the iPod, %d had them", len(todo), added)
    return added


def restore_missing_artwork(db, kept: dict, library_by_dbid: dict, tell,
                            sizes: set[int] | None = None) -> int:
    """Give songs on the iPod without artwork their file's artwork. Songs the
    library knows have none (artwork_count 0) aren't read. With `sizes` (the
    iPod's artwork format ids), songs missing any of them are redone too.
    Returns how many."""
    def lacking(pointer):
        if not db.has_artwork(pointer):
            return True
        return bool(sizes) and not sizes <= db.artwork_formats(pointer)
    missing = [(dbid, pointer) for dbid, pointer in kept.items()
               if library_by_dbid[dbid].get("artwork_count") != 0 and lacking(pointer)]
    if missing:
        log.info("artwork: %d of %d songs on the iPod read back without (all) their artwork",
                 len(missing), len(kept))
    restored = 0
    for i, (dbid, pointer) in enumerate(missing):
        tell("Checking album artwork…", i, len(missing), can_stop=False)
        path = find_file(library_by_dbid[dbid].get("location"))
        art = artwork_reader.read_embedded_artwork(path) if path else None
        if art and db.set_artwork(pointer, art):
            restored += 1
    if restored:
        log.info("added missing album artwork to %d songs on the iPod", restored)
    return restored


def _convert_for_ipod(path: str, kbps, folder: str, report: SyncReport,
                      song: dict) -> str | None:
    """An AAC copy of the song for the iPod (kbps: its bit rate), or an Apple
    Lossless one (kbps is plan.ALAC), in `folder`; None (and a problem noted)
    if it can't be made. The library's file is never changed."""
    from luxtunes.core import convert
    ffmpeg = convert.ffmpeg_path()
    if ffmpeg is None:
        if not any("FFmpeg" in p for p in report.problems):
            report.problems.append("Converting songs needs FFmpeg (sudo apt install ffmpeg); "
                                   "those songs were not copied.")
        return None
    target = os.path.join(folder, f"{song.get('id') or 'song'}.m4a")
    try:
        command = (convert.ipod_alac_command(ffmpeg, path, target, song.get("sample_rate"))
                   if kbps == ipod_plan.ALAC else
                   convert.ipod_audio_command(ffmpeg, path, target, kbps))
        result = subprocess.run(command, capture_output=True, text=True, timeout=1800)
    except (OSError, subprocess.SubprocessError) as error:
        report.problems.append(f"{song.get('name')}: could not convert ({error})")
        return None
    if result.returncode != 0 or not os.path.exists(target):
        last = (result.stderr.strip().splitlines() or ["FFmpeg failed"])[-1]
        report.problems.append(f"{song.get('name')}: could not convert ({last})")
        return None
    return target


ROOM_TO_SPARE = 32 * 1024 * 1024      # for the database and artwork


def needs_room(mountpoint: str, songs: list) -> bool:
    """The songs' files (before any conversion) won't fit in the iPod's free space."""
    needed = ROOM_TO_SPARE
    for song in songs:
        path = find_file(song.get("location"))
        if path:
            try:
                needed += os.path.getsize(path)
            except OSError:
                pass
    return needed > shutil.disk_usage(mountpoint).free


def unlisted_song_files(mountpoint: str, listed: list) -> list[str]:
    """Song files in the iPod's music folders (iPod_Control/Music/F00…F99)
    that its database doesn't list. Nothing else on the iPod is looked at.
    With an empty database nothing counts as unlisted (to be safe)."""
    known = {os.path.normcase(os.path.realpath(p)).lower() for p in listed if p}
    if not known:
        return []
    music = Path(mountpoint) / "iPod_Control" / "Music"
    found = []
    try:
        folders = [e for e in os.scandir(music) if e.is_dir(follow_symlinks=False)
                   and len(e.name) == 3 and e.name[0] in "Ff" and e.name[1:].isdigit()]
    except OSError:
        return []
    for folder in folders:
        try:
            entries = list(os.scandir(folder.path))
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file(follow_symlinks=False) or entry.name.startswith("."):
                continue
            if os.path.normcase(os.path.realpath(entry.path)).lower() not in known:
                found.append(entry.path)
    return found


def _sync_photos(ipod: IPod, settings, report: SyncReport, progress) -> None:
    from luxtunes.core.ipod import photos
    try:
        if not settings.sync_photos:
            if photos.remove_all(ipod.mountpoint):
                log.info("removed LuxTunes' photos from %s", ipod.mountpoint)
            return
        albums = photos.chosen_albums(settings.photos_folder, settings.photos_mode,
                                      settings.photo_folders)

        def step(done, total):
            if progress is None:
                return True
            return progress("Adding photos…", done, total) is not False

        report.photos, problems = photos.sync(ipod.mountpoint, albums, settings.full_resolution,
                                              step, ipod.identity.family_key)
        report.problems += problems
    except (IPodDatabaseError, OSError) as error:
        report.problems.append(f"Photos: {error}")


def read_ipod_stats(db, ratings_too: bool) -> list[stats.IPodTrackStats]:
    items = []
    for pointer in db.tracks():
        t = pointer.contents
        rating_at_sync = t.app_rating if ratings_too else t.rating
        items.append(stats.IPodTrackStats(
            dbid=t.dbid, recent_plays=t.recent_playcount, recent_skips=t.recent_skipcount,
            last_played=int(t.time_played or 0), last_skipped=int(t.last_skipped or 0),
            rating=t.rating, rating_at_sync=rating_at_sync))
    return items


PLAY_COUNT_FILES = ("Play Counts", "iTunesStats", "PlayCounts.plist")


def set_aside_play_counts(ipod: IPod) -> list[Path]:
    """Rename the iPod's play-count files once they're in the library, so the
    same plays can't be added twice (even if the sync stops halfway)."""
    moved = []
    for name in PLAY_COUNT_FILES:
        path = ipod.control / "iTunes" / name
        if path.exists():
            target = path.with_name(name + ".luxtunes-imported")
            os.replace(path, target)
            moved.append(target)
    return moved


BACKUPS_KEPT = 3


def back_up_song_list(ipod: IPod, root: Path | None = None) -> Path | None:
    """Copy the iPod's song list (iPod_Control/iTunes, not the songs) to
    ~/.local/share/luxtunes/iPod backups/<iPod>/<date>, keeping the last few.
    Copying that folder back onto the iPod undoes a sync. Its album artwork
    list (iPod_Control/Artwork/ArtworkDB, not the pictures) goes in an
    "Artwork" folder inside it, to copy back to iPod_Control/Artwork."""
    import shutil
    from luxtunes.core.paths import data_home, make_private
    source = ipod.control / "iTunes"
    if not source.is_dir():
        return None
    backups = root or data_home() / "luxtunes" / "iPod backups"
    folder = backups / ipod.key
    target = folder / datetime.now().strftime("%Y-%m-%d %H%M%S")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        make_private(backups)                # only you can open them
        shutil.copytree(source, target)
        art = ipod.control / "Artwork" / "ArtworkDB"
        if art.is_file():
            (target / "Artwork").mkdir()
            shutil.copy2(art, target / "Artwork" / "ArtworkDB")
    except OSError as error:
        log.warning("couldn't back up the iPod's song list: %s", error)
        return None
    for old in sorted(p for p in folder.iterdir() if p.is_dir())[:-BACKUPS_KEPT]:
        shutil.rmtree(old, ignore_errors=True)
    log.info("backed up the iPod's song list to %s", target)
    return target


# ---- The sync ---------------------------------------------------------------------------

def _merge_rockbox_plays(conn, ipod: IPod, state: dict, report: SyncReport) -> None:
    """Plays and skips from Rockbox's scrobbler log into the library, added to
    the stock firmware's. Remembered on the iPod at once, so they can't count twice."""
    plays, seen = rockbox.read_scrobbler_log(ipod.mountpoint, state)
    if not seen:
        return
    if plays:
        result = stats.merge(conn, rockbox.plays_to_stats(conn, plays))
        report.rockbox_plays = result.plays
        total = report.stats
        total.plays += result.plays
        total.skips += result.skips
        total.songs += result.songs
        for track_id, changes in result.changed.items():
            total.changed.setdefault(track_id, {}).update(changes)
        log.info("read %d plays and %d skips from Rockbox's log", result.plays, result.skips)
    state["scrobbler"] = seen
    rockbox.save_state(ipod.mountpoint, state)


def _ready_for_rockbox(source: str, path: str, song: dict, scratch: str,
                       ffmpeg: str | None) -> str:
    """The file to copy to an iPod that also runs Rockbox: a converted song
    (`source` != `path`) gets its tags and cover; an unconverted one whose
    cover Rockbox can't show is copied to `scratch` and given one. The
    library's file is never changed."""
    if source != path:
        rockbox.fix_file(source, song, path, ffmpeg, needs_tags=True)
        return source
    art = artwork_reader.read_embedded_artwork(path)
    if art is None or rockbox.rockbox_can_show(art) or not ffmpeg:
        return path
    copy = os.path.join(scratch, "rockbox" + os.path.splitext(path)[1])
    try:
        shutil.copyfile(path, copy)
    except OSError:
        return path
    if rockbox.fix_file(copy, song, None, ffmpeg, needs_tags=False):
        return copy
    try:
        os.remove(copy)
    except OSError:
        pass
    return path


SAVE_CHECKED_EVERY = 200


def _check_for_rockbox(db, ipod: IPod, kept: dict, library_by_dbid: dict, state: dict,
                       ffmpeg: str | None, report: SyncReport, tell) -> None:
    """Songs already on the iPod: tags (converted ones have none, and edits
    made since it was copied) and a cover Rockbox can show, written into the
    iPod's copy. Each is checked once (until its file or details change);
    Stop keeps what was done."""
    checked = state.setdefault("checked", {})
    todo = []
    for dbid, pointer in kept.items():
        song = library_by_dbid[dbid]
        path = db.file_of(pointer)
        pid = song.get("persistent_id")
        if path and pid and checked.get(pid) != rockbox.checked_key(path, song):
            todo.append((pointer, song, path, pid))
    for i, (pointer, song, path, pid) in enumerate(todo):
        tell("Getting songs ready for Rockbox…", i, len(todo))
        # Edited since: write all its details; otherwise only if it has none.
        edited = rockbox.details_changed(checked.get(pid, ""), song) or None
        if rockbox.fix_file(path, song, find_file(song.get("location")), ffmpeg,
                            needs_tags=edited):
            report.rockbox_fixed += 1
            try:
                pointer.contents.size = os.path.getsize(path)
            except OSError:
                pass
        checked[pid] = rockbox.checked_key(path, song)
        if i % SAVE_CHECKED_EVERY == SAVE_CHECKED_EVERY - 1:
            rockbox.save_state(ipod.mountpoint, state)
    if todo:
        log.info("checked %d songs for Rockbox, %d changed", len(todo), report.rockbox_fixed)


def open_database(ipod: IPod):
    """The iPod's database, opened by LuxTunes' own engine. The iPod's FireWire
    GUID (which its song list is signed with) is saved on it for next time."""
    from luxtunes.core.ipod import device
    from luxtunes.core.ipod.itdb import database
    guid = ipod.firewire_guid or usb_details(ipod.device)[1] or ""
    log.info("FireWire ID: %s", "known" if guid else "not known (no SysInfo entry or USB serial)")
    try:
        db = database.Database(ipod.mountpoint, ipod.identity.family_key, guid,
                               ipod.identity.family.signature)
    except database.MissingGuid:
        if device.running_rockbox(ipod.device) or "Rockbox" in ipod.other_firmware:
            raise IPodDatabaseError(
                "LuxTunes could not read this iPod's ID, which its song list must be signed "
                "with. While Rockbox is running, the iPod does not give it. Connect the iPod "
                "once while Apple's software or Disk Mode is running, then sync. LuxTunes "
                "saves the ID on the iPod, so syncing while Rockbox runs works after that.")
        raise IPodDatabaseError(
            "LuxTunes could not read this iPod's ID, which its song list must be signed "
            "with. Unplug the iPod, connect it again, and sync again.")
    if guid and not ipod.firewire_guid:
        ipod.firewire_guid = guid.upper().removeprefix("0X")
    device.remember_guid(ipod)
    return db


def sync(conn, ipod: IPod, record: ipod_settings.DeviceRecord, progress=None,
         confirm=None) -> SyncReport:
    """Sync this iPod. progress(text, done, total) may return False to stop
    copying. confirm(adding, removing, removals) is asked before anything on
    the iPod changes (removals: a Removal for each song to come off) and may
    return False to cancel. Raises IPodDatabaseError."""
    report = SyncReport()
    if ipod.unsupported:
        raise IPodDatabaseError(ipod.unsupported)
    if not os.access(ipod.mountpoint, os.W_OK):
        if sys.platform == "darwin":
            raise IPodDatabaseError(
                "The iPod can only be read, not written to. Eject it, unplug it, and plug it "
                "in again; if that does not help, check it with Disk Utility (First Aid).")
        raise IPodDatabaseError(
            "The iPod can only be read, not written to. iPods formatted for Mac cannot be "
            "written to on Linux or Windows; restoring it with the Windows format fixes "
            "that (it erases the iPod).")

    def tell(text, done=0, total=0, can_stop=True):
        if progress is not None and progress(text, done, total) is False and can_stop:
            raise SyncCancelled()

    tell("Reading the iPod…")
    from luxtunes.core.ipod.itdb import database
    if not database.supports(ipod.identity.family_key, ipod.identity.family.signature):
        raise IPodDatabaseError(f"LuxTunes cannot sync the {ipod.identity.name} yet.")
    log.info("syncing %s", ipod.identity.name)
    with open_database(ipod) as db:
        settings = record.settings
        with_rockbox = settings.rockbox and rockbox.has_rockbox(ipod.mountpoint)
        if settings.rockbox_originals and not with_rockbox:
            settings = replace(settings, rockbox_originals=False)   # (no Rockbox to play them)
        rockbox_state = rockbox.load_state(ipod.mountpoint) if with_rockbox else {}
        all_tracks = db.tracks()
        on_ipod = {}
        for pointer in all_tracks:
            on_ipod.setdefault(pointer.contents.dbid, pointer)

        library_by_dbid = {dbid_of(song): song for song in library.load_tracks(conn)}

        # What should be on the iPod: in Apple's song list (wanted), and copied
        # as they are for Rockbox only (rockbox_songs, see rockbox.sync_files).
        keep = set()
        rockbox_songs: dict = {}
        if settings.manual:
            wanted = {}
        else:
            capacity = shutil.disk_usage(ipod.mountpoint).total
            from luxtunes.core import smart
            smart.refresh_all(conn)          # smart playlists go over as they are right now
            the_plan = ipod_plan.build_plan(conn, settings, free_space=capacity,
                                            video=ipod.supports_video)
            wanted = {dbid_of(t): t for t in the_plan.tracks if dbid_of(t)}
            rockbox_songs = {dbid: t for dbid, t in wanted.items()
                             if ipod_plan.rockbox_only(t, settings)}
            for dbid in rockbox_songs:
                del wanted[dbid]
            keep = set(wanted)
            for t in the_plan.missing:
                if dbid_of(t) in on_ipod:     # can't be copied again, so don't take it off
                    keep.add(dbid_of(t))
                    report.problems.append(f"{t.get('name')}: file not found on this computer "
                                           "(the copy on the iPod is kept)")
                else:
                    report.problems.append(f"{t.get('name')}: file not found")
        # Songs on the iPod under another ID that are library songs: kept.
        if not settings.manual:
            report.adopted = adopt_matching(db, on_ipod, wanted, settings, ipod.supports_alac)
        # Unwanted songs, plus any second copy of a song (same ID twice).
        to_remove = [] if settings.manual else [
            p for p in all_tracks
            if p.contents.dbid not in keep or not same_track(on_ipod[p.contents.dbid], p)]
        to_add = [t for dbid, t in wanted.items() if dbid not in on_ipod]

        copied_for_rockbox = rockbox_state.get("files", {})
        rockbox_new = [t for t in rockbox_songs.values()
                       if t.get("persistent_id") not in copied_for_rockbox]
        # (A song moving from Apple's song list to the Rockbox folder is not "removed".)
        going = [p for p in to_remove if p.contents.dbid not in rockbox_songs]
        if confirm is not None and not confirm(
                len(to_add) + len(rockbox_new), len(going),
                describe_removals(going, on_ipod, set(library_by_dbid))):
            report.cancelled = True
            return report

        back_up_song_list(ipod)          # a way back, should the iPod not read the new one

        # 1. Plays, skips and ratings from the iPod into the library.
        first_sync = record.last_sync is None
        report.stats = stats.merge(conn, read_ipod_stats(db, ratings_too=not first_sync))
        set_aside_play_counts(ipod)
        if with_rockbox:
            _merge_rockbox_plays(conn, ipod, rockbox_state, report)
        ffmpeg = ffmpeg_path() if with_rockbox else None
        checked = rockbox_state.setdefault("checked", {})

        # 2. Take unwanted songs off the iPod (never out of the library). Only
        # out of its database for now: the files go once the database is saved,
        # so if LuxTunes is stopped before that the iPod stays as it was.
        doomed_files = []
        for i, pointer in enumerate(to_remove):
            tell("Removing songs from the iPod…", i, len(to_remove), can_stop=False)
            path = db.file_of(pointer)
            if path:
                doomed_files.append(path)
            db.remove_track(pointer)
            report.removed += 1

        # 3. Refresh the details of songs that stay.
        kept = {dbid: p for dbid, p in on_ipod.items() if dbid in library_by_dbid
                and (settings.manual or dbid in keep)}
        for dbid, pointer in kept.items():
            fill_track(pointer.contents, library_by_dbid[dbid])
            report.updated += 1

        # 3b. Album artwork the iPod is missing for songs already on it (e.g.
        # lost by an earlier sync): added again from the song's file.
        if ipod.supports_artwork:
            report.artwork_restored = restore_missing_artwork(db, kept, library_by_dbid, tell)

        # 3c. Gapless details for songs copied before LuxTunes wrote them.
        try:
            report.gapless_added = add_missing_gapless(db, kept, tell)
        except SyncCancelled:
            report.cancelled = True        # save what was done; copy nothing new
            to_add = []

        def save_database():
            db.write()

        def delete_files(paths):
            for path in paths:
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
                except OSError as error:
                    log.warning("couldn't delete %s from the iPod: %s", path, error)

        # 3c'. Songs copied for Rockbox only that are no longer wanted there (all
        # of them once that option is off: they go into Apple's song list instead).
        if with_rockbox and not settings.manual:
            report.removed += rockbox.remove_files(
                ipod.mountpoint, rockbox_state,
                {t.get("persistent_id") for t in rockbox_songs.values()})

        # 3d. If the new songs won't fit while the removed ones' files are still
        # there, save the database without them first, then delete their files.
        if doomed_files and needs_room(ipod.mountpoint, to_add):
            tell("Making room on the iPod…", can_stop=False)
            save_database()
            delete_files(doomed_files)
            doomed_files = []

        # 4. Copy new songs (converted on the way when the settings say so).
        added = {}
        scratch = tempfile.TemporaryDirectory(prefix="luxtunes-sync-")
        try:
            for i, song in enumerate(to_add):
                path = find_file(song.get("location"))
                if path is None:
                    report.problems.append(f"{song.get('name')}: file not found")
                    continue
                kbps = ipod_plan.transfer_kbps(song, settings, alac_ok=ipod.supports_alac)
                source = path
                if kbps is not None:
                    tell(f"Converting “{song.get('name')}”", i, len(to_add))
                    source = _convert_for_ipod(path, kbps, scratch.name, report, song)
                    if source is None:
                        continue
                upload = source
                if with_rockbox:
                    upload = _ready_for_rockbox(source, path, song, scratch.name, ffmpeg)
                tell(f"Copying “{song.get('name')}”", i, len(to_add))
                pointer = db.new_track()
                fill_track(pointer.contents, song)
                pointer.contents.size = os.path.getsize(upload)
                if source != path:
                    pointer.contents.type2 = 0
                    if kbps == ipod_plan.ALAC:
                        from luxtunes.core.convert import ipod_sample_rate
                        rate = song.get("sample_rate") or 0
                        pointer.contents.samplerate = min(ipod_sample_rate(rate) or rate, 65535)
                        length = song.get("total_time") or 0
                        pointer.contents.bitrate = (round(pointer.contents.size * 8 / length)
                                                    if length else 0)
                        set_str(pointer.contents, "filetype", "Apple Lossless audio file")
                    else:
                        pointer.contents.bitrate = kbps
                        pointer.contents.samplerate = 44100
                        set_str(pointer.contents, "filetype", "AAC audio file")
                set_gapless(pointer.contents, upload)
                try:
                    db.copy_file(pointer, upload)
                except IPodDatabaseError as error:
                    db.remove_track(pointer)
                    report.problems.append(f"{song.get('name')}: {error}")
                    continue
                finally:
                    for temporary in {source, upload} - {path}:
                        try:
                            os.remove(temporary)
                        except OSError:
                            pass
                if with_rockbox and song.get("persistent_id"):
                    checked[song["persistent_id"]] = rockbox.checked_key(db.file_of(pointer) or "",
                                                                         song)
                art = artwork_reader.read_embedded_artwork(path) if ipod.supports_artwork \
                    else None
                if art:
                    db.set_artwork(pointer, art)
                added[dbid_of(song)] = pointer
                report.added += 1
        except SyncCancelled:
            report.cancelled = True        # keep what was copied; still save below
        finally:
            scratch.cleanup()

        # 4a. Songs copied as they are for Rockbox only (FLAC, Ogg, Opus).
        rockbox_files: dict = {}
        if rockbox_songs and not report.cancelled:
            try:
                copied, rockbox_files = rockbox.sync_files(
                    ipod.mountpoint, list(rockbox_songs.values()), rockbox_state, ffmpeg,
                    tell=tell, problems=report.problems)
                report.added += copied
            except SyncCancelled:
                report.cancelled = True
        if report.cancelled:                 # what is there now, for the playlists
            rockbox_files = {pid: os.path.join(ipod.mountpoint, entry["path"])
                             for pid, entry in rockbox_state.get("files", {}).items()
                             if os.path.isfile(os.path.join(ipod.mountpoint, entry["path"]))}

        # 4b. Rockbox: songs already on the iPod get tags and a cover it can
        # show, if they lack them (each song is checked once).
        if with_rockbox and not report.cancelled:
            try:
                _check_for_rockbox(db, ipod, kept, library_by_dbid, rockbox_state, ffmpeg,
                                   report, tell)
            except SyncCancelled:
                report.cancelled = True

        # 5. Playlists: recreate the chosen ones from the library.
        present = {**kept, **added}
        rockbox_playlists = []
        for playlist in db.playlists():
            if not (db.is_master(playlist) or db.is_podcasts(playlist)):
                db.remove_playlist(playlist)
        if not settings.manual:
            # The Podcasts menu: the special playlist holds every podcast on the iPod.
            episodes = [pointer for dbid, pointer in present.items()
                        if library_by_dbid.get(dbid, {}).get("media_kind") == "podcast"]
            podcasts = db.podcasts_playlist(create=bool(episodes))
            if podcasts:
                for pointer in db.playlist_tracks(podcasts):
                    db.remove_from_playlist(podcasts, pointer)
                for pointer in episodes:
                    db.add_to_playlist(podcasts, pointer)
            for entry in the_plan.playlists:
                songs = [t for t in library.load_tracks_by_ids(conn, entry["track_ids"])
                         if dbid_of(t) in present or t.get("persistent_id") in rockbox_files]
                playlist = db.new_playlist(entry["name"])
                for song in songs:
                    if dbid_of(song) in present:
                        db.add_to_playlist(playlist, present[dbid_of(song)])
                report.playlists += 1
                rockbox_playlists.append((entry["name"], songs))

        # 6. Name, then save (signed as this iPod checks it: hash58, hash72 or hashAB).
        if record.pending_name:
            db.set_name(record.pending_name)
        tell("Updating the iPod's database…", can_stop=False)
        save_database()
        name = db.name()

        # 6b. Now the removed songs' files, and any song file the database
        # doesn't list (left by a sync that was cut off, e.g. LuxTunes killed).
        delete_files(doomed_files)
        listed = [db.file_of(t) for t in db.tracks()]
        orphans = unlisted_song_files(ipod.mountpoint, listed)
        for path in orphans:
            try:
                os.remove(path)
            except OSError as error:
                log.warning("couldn't delete %s from the iPod: %s", path, error)
        if orphans:
            log.info("removed %d song files the iPod's database didn't list", len(orphans))

        # 6c. Rockbox: the playlists as .m3u8 files, and what was checked.
        if with_rockbox:
            if not settings.manual:
                report.rockbox_playlists = rockbox.write_playlists(ipod.mountpoint, [
                    (name, [{"path": (db.file_of(present[dbid_of(song)])
                                      if dbid_of(song) in present
                                      else rockbox_files[song["persistent_id"]]),
                             "seconds": (song.get("total_time") or 0) / 1000,
                             "artist": song.get("artist"), "name": song.get("name")}
                            for song in songs])
                    for name, songs in rockbox_playlists])
            on_ipod_now = {library_by_dbid[d].get("persistent_id") for d in present
                           if d in library_by_dbid}
            for pid in [pid for pid in checked if pid not in on_ipod_now]:
                del checked[pid]
            rockbox.save_state(ipod.mountpoint, rockbox_state)

    # 7. Photos: one way, from the chosen folder (never back from the iPod).
    if not report.cancelled and ipod.supports_photos:
        _sync_photos(ipod, settings, report, progress)

    ipod_settings.mark_synced(conn, record.id, name)
    log.info("synced %s: +%d -%d ~%d, %d playlists, plays %s", name, report.added,
             report.removed, report.updated, report.playlists,
             report.stats.plays if report.stats else 0)
    return report
