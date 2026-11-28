"""Format iPod: take everything LuxTunes (or iTunes) put on an iPod off it, and
leave it with an empty song list, as if it had just been restored.

What goes: songs, videos, podcasts and audiobooks (iPod_Control/Music), the
song list and playlists, album artwork, photos, play counts and On-The-Go
playlists, and the Rockbox playlists LuxTunes wrote.

What stays: Apple's own software (the firmware isn't touched), the iPod's
name, Rockbox and RepriseOS, games, and any files of your own from disk
mode. Nothing needs an administrator's password: it's only files.

The empty song list is written by LuxTunes' own engine (itdb/), so it's
signed the way this iPod checks it, and the nano 5th generation keeps its
HashInfo, so it can still be synced afterwards. The shuffles aren't covered
yet (their iTunesSD isn't written by that engine).

No Qt in here.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from luxtunes.core.ipod.errors import IPodDatabaseError

log = logging.getLogger(__name__)

# In iPod_Control/iTunes: what the iPod wrote since the last sync, and what
# iTunes or LuxTunes kept there. (The song list itself is rewritten, not removed.)
SINCE_LAST_SYNC = ("Play Counts", "PlayCounts.plist", "iTunesStats", "iTunesPState",
                   "iTunesShuffle", "LuxTunes Rockbox.json")
# Under Photos (at the top of the iPod, or in iPod_Control on some models).
PHOTO_FILES = ("Photo Database", ".luxtunes-photos")
PHOTO_FOLDERS = ("Thumbs", "Full Resolution")


@dataclass
class FormatReport:
    files_removed: int = 0
    bytes_freed: int = 0
    problems: list[str] = None

    def __post_init__(self):
        if self.problems is None:
            self.problems = []


def can_format(ipod) -> str | None:
    """Why this iPod can't be formatted by LuxTunes, or None if it can."""
    if ipod.unsupported:
        return ipod.unsupported
    if ipod.identity.family_key.startswith("shuffle"):
        return "Format iPod isn't available for the iPod shuffle yet."
    return None


def format_ipod(ipod, progress=None) -> FormatReport:
    """Erase what's on the iPod (see the top of this file). progress(text) is
    told what's happening. Raises IPodDatabaseError if the iPod can't be formatted;
    in that case nothing has been removed."""
    from luxtunes.core.ipod import sync

    problem = can_format(ipod)
    if problem:
        raise IPodDatabaseError(problem)

    def tell(text):
        if progress is not None:
            progress(text)

    root = Path(ipod.mountpoint)
    control = root / "iPod_Control"
    if not control.is_dir():
        raise IPodDatabaseError("This doesn't look like an iPod (it has no iPod_Control folder).")
    report = FormatReport()

    # 1. The empty song list first: once it's there, the iPod lists nothing,
    #    so a cable pulled while the files go leaves only space to free up.
    tell("Making an empty song list…")
    guid = ipod.firewire_guid or sync.usb_details(ipod.device)[1] or ""
    database = _open_song_list(ipod, guid)
    for track in database.tracks():
        database.remove_track(track)
    for playlist in database.playlists():
        database.remove_playlist(playlist)              # (the main list itself stays)
    database.write()
    log.info("formatting %s: empty song list written", ipod.mountpoint)

    # 2. Then everything the song list pointed at.
    tell("Erasing songs and videos…")
    music = control / "Music"
    if music.is_dir():
        for folder in music.iterdir():
            if folder.is_dir():
                _empty_folder(folder, report)
            else:
                _remove(folder, report)
    tell("Erasing artwork and photos…")
    artwork = control / "Artwork"
    if artwork.is_dir():
        _empty_folder(artwork, report)
    for photos in (root / "Photos", control / "Photos"):
        for name in PHOTO_FILES:
            _remove(photos / name, report)
        for name in PHOTO_FOLDERS:
            if (photos / name).is_dir():
                _empty_folder(photos / name, report)
                _remove_empty(photos / name)
    itunes = control / "iTunes"
    for name in SINCE_LAST_SYNC:
        _remove(itunes / name, report)
    for path in itunes.glob("OTGPlaylistInfo*"):
        _remove(path, report)
    # Rockbox's playlists that LuxTunes wrote (Rockbox itself stays).
    from luxtunes.core.ipod import rockbox
    try:
        rockbox.write_playlists(ipod.mountpoint, [])
    except OSError as error:
        report.problems.append(f"Rockbox playlists: {error}")
    log.info("formatted %s: %d files, %d bytes", ipod.mountpoint, report.files_removed,
             report.bytes_freed)
    return report


def _open_song_list(ipod, guid: str):
    """The iPod's song list, to empty. One that can't be read is replaced by a
    new empty one (formatting is what fixes it), except where its signature
    can't be made again without it (the nano 5th generation's hash72)."""
    from luxtunes.core.ipod import models
    from luxtunes.core.ipod.itdb import database

    family = ipod.identity
    try:
        return database.Database(ipod.mountpoint, family.family_key, guid,
                                 family.family.signature)
    except IPodDatabaseError as error:
        if "couldn't be read" not in str(error):
            raise
        hash_info = Path(ipod.mountpoint) / "iPod_Control" / "Device" / "HashInfo"
        if family.family.signature == models.HASH72 and not hash_info.exists():
            raise IPodDatabaseError(
                "This iPod nano's song list is damaged, and LuxTunes needs a working one "
                "(from iTunes) to sign a new one. Restoring it with Apple's software fixes "
                "that.") from error
        log.warning("formatting: the old song list can't be read (%s); starting a new one",
                    error)
    itunes = Path(ipod.mountpoint) / "iPod_Control" / "iTunes"
    for name in ("iTunesDB", "iTunesCDB"):
        (itunes / name).unlink(missing_ok=True)
    return database.Database(ipod.mountpoint, family.family_key, guid, family.family.signature)


def _remove(path: Path, report: FormatReport) -> None:
    try:
        if path.is_file() or path.is_symlink():
            size = path.stat().st_size if path.is_file() else 0
            path.unlink()
            report.files_removed += 1
            report.bytes_freed += size
    except OSError as error:
        report.problems.append(f"{path.name}: {error.strerror or error}")


def _empty_folder(folder: Path, report: FormatReport) -> None:
    """Remove everything inside folder (not the folder itself)."""
    for dirpath, dirnames, filenames in os.walk(folder, topdown=False):
        for name in filenames:
            _remove(Path(dirpath) / name, report)
        for name in dirnames:
            _remove_empty(Path(dirpath) / name)


def _remove_empty(folder: Path) -> None:
    try:
        folder.rmdir()
    except OSError:
        pass                    # not empty (a file that couldn't go): left as it is

