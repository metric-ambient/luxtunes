"""changes.json: what a player on the phone sends back at the next sync.

Format version 2 (version 1 files are still read the same way):

    {"version": 2, "library_id": "...",
     "tracks": [{"id", "plays", "last_played", "skips", "last_skipped", "rating",
                 "position"}],
     "playlists": [{"id", "action": "create"|"update"|"delete", "name", "is_smart",
                    "items": [track ids]  or  "smart_info"/"smart_criteria" (base64),
                    "folder": folder id or null}],                 ("folder" optional)
     "folders": [{"id", "action": "create"|"update"|"delete", "name",
                  "parent": folder id or null}],                          (optional)
     "equalizer": {"on", "preset", "manual": {"preamp", "bands"},
                   "presets": [{"name", "preamp", "bands"}]},   (optional)
     "added_tracks": [{"id", "path", "name", "artist", ..., "date_added",
                       "media_kind": "music"|"podcast",
                       "podcast": {"feed", "guid"}}],                    (optional)
     "podcast_subscriptions": [{"url", "action": "subscribe"|"unsubscribe",
                                "title"}],                               (optional)
     "edited_tracks": [{"id", "album": "...", "year": 1971, "equalizer": "Jazz", ...}],
                                                                         (optional)
     "podcast_settings": {"remove_unplayed_days": 30 or null,
                          "remove_played_days": 7 or null},             (optional)
     "library_name": "...",                                              (optional)
     "radio_mixes": [{"id", "action": "create"|"update"|"delete", "name",
                      "kind": "song"|"album"|"artist", "seed": track id,
                      "discover": 0|1}],                                 (optional)
     "podcast_skips": [{"id", "version",
                        "segments": [{"start_ms", "end_ms",
                                      "source": "chapter"|"repeat"}]}]}  (optional)

A track's "position" (milliseconds, optional) is where you stopped in a
podcast, audiobook or other item that remembers its place, sent when it
changed on the phone since the last sync: it becomes the place here too.
folders are playlist folders made, renamed, moved or deleted on the phone
(see apply_folders): deleting one keeps what was in it, one level up. A
playlist's "folder" puts it in that folder (null: the top level); without
it, a playlist stays where it is.
radio_mixes are saved Radio Mixes made, renamed, or deleted on the phone,
each in its final state (see apply_radio_mixes): applied with the playlists,
on the same terms (this library only, deletions confirmed first). A mix's
kind and seed never change; an update of a mix that is gone here makes it
again when its kind and seed are given.
podcast_settings are Podcast Settings changed on the phone (after how many
days unplayed and played episodes go; null for never): taken as if set here.

library_name is the library renamed on the phone (Settings → Library & Sync →
Rename Library…): taken as if renamed here (see sync._apply_phone_library_name).
The phone sends it until a library.db with that name arrives, so the same name
can come more than once.

added_tracks are songs added on the phone: copied into the library at the
next sync under the phone's id (see sync._import_phone_songs). edited_tracks
are details changed in the phone's Get Info, saved as if typed into Get Info
here (see sync._apply_phone_edits). A podcast episode downloaded on the phone
comes as an added track with media_kind "podcast" and, when known, the feed
and the episode's guid in it, so it counts as downloaded here too.
podcast_subscriptions are podcasts subscribed to or unsubscribed from on the
phone (see sync._apply_phone_subscriptions); the phone sends them until a
library.db shows them done.
podcast_skips are the sponsor segments the phone found in episodes it
downloaded, looked through with the rules of `version` (see
core/podcast_skips.py and podcast_skips.take_from_phone); each is sent once
and emptied at the sync, taken or not.

Tracks merge with the same rules as an iPod's play counts. Playlists are only
applied when the file was made against this library, only to playlists
LuxTunes sent to that phone (or new ones), and deletions are confirmed first.
Anything malformed is skipped and reported, never stored. See
docs/android-library-format.md. No Qt in here.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import sqlite3
import struct
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from luxtunes.core import library, smart
from luxtunes.core.ipod import stats

CHANGES = "changes.json"
POSITION_MAX = 7 * 24 * 3600 * 1000          # a week: no place in anything is further
VERSION = 2
ID = re.compile(r"^[0-9A-Fa-f]{16}$")
ACTIONS = ("create", "update", "delete")
NAME_MAX = 255
MEDIA_PREFIX = "LuxTunes Media/"
ADDED_KINDS = ("music", "podcast")           # what the phone may add
URL_MAX = 2000
DESCRIPTION_MAX = 20000
# Details from the phone's own tag reader, used only where LuxTunes' reader finds none.
ADDED_TEXT = ("name", "artist", "album_artist", "album", "genre", "composer")
ADDED_NUMBERS = ("year", "track_number", "track_count", "disc_number", "disc_count",
                 "total_time", "bit_rate", "compilation")
# What the phone's Get Info can change. Text "" clears it; a number 0 means none.
EDITED_TEXT = ("name", "artist", "album_artist", "album", "genre", "composer", "grouping",
               "comments", "featured_artist", "artists")
EDITED_NUMBERS = ("year", "track_number", "track_count", "disc_number", "disc_count",
                  "compilation")
# The phone's Set EQ…: the song's own equalizer preset, by name ("" = None).
EDITED_PRESET = "equalizer"


@dataclass
class PlaylistChange:
    id: str
    action: str
    name: str | None = None
    is_smart: bool = False
    items: list[str] = field(default_factory=list)
    smart_info: bytes | None = None
    smart_criteria: bytes | None = None
    raw: dict = field(default_factory=dict)       # as the phone wrote it
    folder: str | None = None                     # the folder it goes in (with move_folder)
    move_folder: bool = False                     # "folder" was given: put it there


@dataclass
class MixChange:
    id: str
    action: str                                   # "create", "update" or "delete"
    name: str | None = None                       # without the " Radio" ending
    kind: str | None = None
    seed: str | None = None                       # the seed song's persistent id
    discover: bool | None = None
    raw: dict = field(default_factory=dict)


@dataclass
class FolderChange:
    id: str
    action: str                                   # "create", "update" or "delete"
    name: str | None = None
    parent: str | None = None                     # None: the top level
    raw: dict = field(default_factory=dict)


@dataclass
class AddedTrack:
    id: str
    path: str                                     # relative to the LuxTunes folder
    details: dict = field(default_factory=dict)   # fallback details
    date_added: str | None = None
    raw: dict = field(default_factory=dict)
    media_kind: str = "music"                     # or "podcast": an episode the phone downloaded
    podcast: tuple | None = None                  # (feed address, episode guid)


@dataclass
class SponsorScan:
    id: str                                       # the episode's persistent id
    version: int                                  # the rules it was looked through with
    segments: list = field(default_factory=list)  # (start ms, end ms, "chapter"|"repeat")
    raw: dict = field(default_factory=dict)


@dataclass
class Subscription:
    url: str                                      # the feed's address (https://)
    action: str                                   # "subscribe" or "unsubscribe"
    title: str = ""
    raw: dict = field(default_factory=dict)


@dataclass
class EditedTrack:
    id: str
    fields: dict                                  # as the phone wrote them
    raw: dict = field(default_factory=dict)


@dataclass
class PhoneChanges:
    text: str | None = None                       # the file as read (None: no file)
    library_id: str | None = None
    tracks: list = field(default_factory=list)    # stats.IPodTrackStats
    raw_tracks: list = field(default_factory=list)
    playlists: list[PlaylistChange] = field(default_factory=list)
    folders: list[FolderChange] = field(default_factory=list)
    radio_mixes: list[MixChange] = field(default_factory=list)
    equalizer: object = None                      # equalizer.Settings made on the phone
    raw_equalizer: object = None                  # as the phone wrote it
    added: list[AddedTrack] = field(default_factory=list)
    edited: list[EditedTrack] = field(default_factory=list)
    library_name: str | None = None               # renamed on the phone (spaces tidied)
    subscriptions: list[Subscription] = field(default_factory=list)
    positions: dict = field(default_factory=dict)  # persistent id -> where you stopped (ms)
    podcast_settings: tuple | None = None          # (unplayed days, played days), None = never
    sponsor_scans: list[SponsorScan] = field(default_factory=list)
    raw_sponsor_scans: list = field(default_factory=list)  # every entry read, usable or not
    raw_podcast_settings: object = None
    problems: list[str] = field(default_factory=list)


@dataclass
class PlaylistResult:
    created: list[str] = field(default_factory=list)      # names
    updated: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)         # deletions you said no to
    folders: list[str] = field(default_factory=list)      # folders made or changed (names)
    new_ids: list[str] = field(default_factory=list)      # persistent ids of created ones


def _unix(text) -> int:
    if not text:
        return 0
    try:
        return int(datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ")
                   .replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        return 0


def _count(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _track(entry) -> stats.IPodTrackStats | None:
    if not isinstance(entry, dict) or not ID.match(str(entry.get("id") or "")):
        return None
    rated = "rating" in entry
    try:
        rating = max(0, min(100, int(entry.get("rating") or 0))) if rated else 0
    except (TypeError, ValueError):
        rated, rating = False, 0
    return stats.IPodTrackStats(
        dbid=int(entry["id"], 16), recent_plays=_count(entry.get("plays")),
        recent_skips=_count(entry.get("skips")), last_played=_unix(entry.get("last_played")),
        last_skipped=_unix(entry.get("last_skipped")), rating=rating,
        rating_at_sync=-1 if rated else 0)


def _blob(text) -> bytes | None:
    try:
        return base64.b64decode(str(text), validate=True)
    except (binascii.Error, ValueError):
        return None


def _playlist(entry, problems: list[str]) -> PlaylistChange | None:
    if not isinstance(entry, dict):
        return None
    pid = str(entry.get("id") or "")
    action = entry.get("action")
    label = entry.get("name") or pid or "a playlist"
    if not ID.match(pid) or action not in ACTIONS:
        problems.append(f"Playlist change from the phone skipped ({label}): not understood.")
        return None
    change = PlaylistChange(pid.upper(), action, raw=entry)
    if action == "delete":
        return change
    if "folder" in entry:                         # where it goes: a folder, or the top level
        folder = entry.get("folder")
        if folder is None or ID.match(str(folder)):
            change.move_folder = True
            change.folder = str(folder).upper() if folder is not None else None
    name = entry.get("name")
    change.name = str(name).strip()[:NAME_MAX] if isinstance(name, str) and name.strip() else None
    change.is_smart = bool(entry.get("is_smart"))
    if change.is_smart:
        info, criteria = _blob(entry.get("smart_info")), _blob(entry.get("smart_criteria"))
        try:
            if info is None or criteria is None:
                raise smart.SmartFormatError("missing rules")
            smart.decode(info, criteria)
        except (smart.SmartFormatError, struct.error, ValueError):
            problems.append(f"Smart playlist “{label}” from the phone skipped: its rules "
                            "could not be read.")
            return None
        change.smart_info, change.smart_criteria = info, criteria
    else:
        items = entry.get("items") or []
        if not isinstance(items, list):
            items = []
        change.items = [str(i).upper() for i in items if ID.match(str(i))]
    return change


def _radio_mix(entry, problems: list[str]) -> MixChange | None:
    from luxtunes.core import radio
    if not isinstance(entry, dict):
        return None
    pid = str(entry.get("id") or "")
    action = entry.get("action")
    label = entry.get("name") or pid or "a Radio Mix"
    if not ID.match(pid) or action not in ACTIONS:
        problems.append(f"Radio Mix change from the phone skipped ({label}): not understood.")
        return None
    change = MixChange(pid.upper(), action, raw=entry)
    if action == "delete":
        return change
    name = entry.get("name")
    if isinstance(name, str):
        change.name = radio.strip_radio(name)[:NAME_MAX]
    kind, seed = entry.get("kind"), entry.get("seed")
    if kind is not None or seed is not None:
        if kind not in radio.KINDS or not ID.match(str(seed or "")):
            problems.append(f"Radio Mix “{label}” from the phone skipped: what it starts from "
                            "was not understood.")
            return None
        change.kind, change.seed = kind, str(seed).upper()
    elif action == "create":
        problems.append(f"Radio Mix “{label}” from the phone skipped: it does not say what it "
                        "starts from.")
        return None
    discover = entry.get("discover")
    if discover in (0, 1, True, False):
        change.discover = bool(discover)
    return change


def _folder(entry, problems: list[str]) -> FolderChange | None:
    if not isinstance(entry, dict):
        return None
    fid = str(entry.get("id") or "")
    action = entry.get("action")
    parent = entry.get("parent")
    if not ID.match(fid) or action not in ACTIONS or \
            (parent is not None and not ID.match(str(parent))):
        label = entry.get("name") or fid or "a folder"
        problems.append(f"Folder change from the phone skipped ({label}): not understood.")
        return None
    name = entry.get("name")
    return FolderChange(fid.upper(), action,
                        str(name).strip()[:NAME_MAX] if isinstance(name, str) and name.strip()
                        else None,
                        str(parent).upper() if parent is not None else None, raw=entry)


def _added(entry, problems: list[str]) -> AddedTrack | None:
    """A song added on the phone, or None (reported) if it can't be used.
    Its path must be a plain path inside LuxTunes Media."""
    if not isinstance(entry, dict):
        return None
    pid = str(entry.get("id") or "")
    path = entry.get("path")
    label = entry.get("name") if isinstance(entry.get("name"), str) else pid or "a song"
    path = path if isinstance(path, str) else ""
    if not ID.match(pid) or not path.startswith(MEDIA_PREFIX) or "\\" in path or \
            any(p in ("", ".", "..") for p in path.split("/")):
        problems.append(f"Song added on the phone skipped ({label}): not understood.")
        return None
    details = {}
    for key in ADDED_TEXT:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            details[key] = value.strip()[:NAME_MAX]
    for key in ADDED_NUMBERS:
        value = entry.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            details[key] = value
    added = entry.get("date_added")
    added = str(added) if added and _unix(added) else None
    kind = entry.get("media_kind") if entry.get("media_kind") in ADDED_KINDS else "music"
    if kind == "podcast":                       # the feed's date and words for the episode
        released, words = entry.get("release_date"), entry.get("description")
        if isinstance(released, str) and _unix(released):
            details["release_date"] = released.strip()[:40]
        if isinstance(words, str) and words.strip():
            details["description"] = words.strip()[:DESCRIPTION_MAX]
    podcast = None
    link = entry.get("podcast")
    if kind == "podcast" and isinstance(link, dict):
        feed, guid = _feed_url(link.get("feed")), link.get("guid")
        if feed and isinstance(guid, str) and 0 < len(guid.strip()) <= URL_MAX:
            podcast = (feed, guid.strip())
    return AddedTrack(pid.upper(), path, details, added, raw=entry, media_kind=kind,
                      podcast=podcast)


def _feed_url(value) -> str | None:
    """A feed address from the phone: https:// only, no spaces, not too long."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value.lower().startswith("https://") or len(value) > URL_MAX or \
            any(c.isspace() for c in value):
        return None
    return value


def _subscription(entry, problems: list[str]) -> Subscription | None:
    if isinstance(entry, dict):
        url, action, title = _feed_url(entry.get("url")), entry.get("action"), entry.get("title")
        if url and action in ("subscribe", "unsubscribe"):
            title = " ".join(title.split())[:NAME_MAX] if isinstance(title, str) else ""
            return Subscription(url, action, title, raw=entry)
    problems.append("A podcast subscription from the phone was skipped: not understood.")
    return None


SEGMENTS_MAX = 200                    # in one episode: more is not an episode's ads
SEGMENT_SOURCES = ("chapter", "repeat")


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _sponsor_scan(entry, problems: list[str]) -> SponsorScan | None:
    """One episode's sponsor segments, as the phone found them."""
    if not isinstance(entry, dict) or not ID.match(str(entry.get("id") or "")) \
            or not _whole(entry.get("version")) or entry["version"] < 1 \
            or not isinstance(entry.get("segments"), list) \
            or len(entry["segments"]) > SEGMENTS_MAX:
        problems.append("Sponsor segments from the phone could not be read for one episode.")
        return None
    segments = []
    for part in entry["segments"]:
        if not isinstance(part, dict):
            continue
        start, end = part.get("start_ms"), part.get("end_ms")
        if _whole(start) and _whole(end) and 0 <= start < end <= POSITION_MAX:
            source = part.get("source") if part.get("source") in SEGMENT_SOURCES else "repeat"
            segments.append((start, end, source))
    return SponsorScan(str(entry["id"]).upper(), entry["version"], sorted(segments), entry)


def _edited(entry, problems: list[str]) -> EditedTrack | None:
    """One song's details changed on the phone (only the known fields; their
    values are checked when they're applied)."""
    if not isinstance(entry, dict):
        return None
    pid = str(entry.get("id") or "")
    if not ID.match(pid):
        problems.append(f"Song details edited on the phone skipped ({pid or 'no id'}): "
                        "not understood.")
        return None
    fields = {k: entry[k] for k in (*EDITED_TEXT, *EDITED_NUMBERS, EDITED_PRESET) if k in entry}
    return EditedTrack(pid.upper(), fields, raw=entry)


def _equalizer(entry, problems: list[str]):
    """The phone's whole equalizer (on, chosen preset, Manual values, preset
    list), or None if it can't be read (reported, and nothing changes)."""
    from luxtunes.core import equalizer
    try:
        if not isinstance(entry, dict) or not isinstance(entry.get("presets"), list):
            raise ValueError("not understood")
        presets, names = [], set()
        for p in entry["presets"]:
            name = equalizer.clean_name(p["name"])
            if name.casefold() in names:
                raise ValueError(f"two presets called “{name}”")
            names.add(name.casefold())
            presets.append(equalizer.Preset.from_dict({**p, "name": name}))
        manual = entry.get("manual") or {}
        settings = equalizer.Settings(
            on=bool(entry.get("on")), presets=presets,
            manual=equalizer.Preset.from_dict({"bands": [0] * 10, **manual,
                                               "name": equalizer.MANUAL}))
        chosen = str(entry.get("preset") or equalizer.MANUAL)
        settings.preset = chosen if settings.find(chosen) else equalizer.MANUAL
        return settings
    except (TypeError, ValueError, KeyError) as error:
        problems.append(f"The equalizer from the phone could not be read ({error}); "
                        "LuxTunes' equalizer was left as it is.")
        return None


def apply_equalizer(conn: sqlite3.Connection, changes: PhoneChanges) -> bool:
    """Make LuxTunes' equalizer the phone's. Songs whose own preset the phone
    no longer has lose it. True if anything was applied."""
    from luxtunes.core import equalizer
    phone = changes.equalizer
    if phone is None:
        return False
    before = equalizer.load(conn)
    kept = {p.name.casefold() for p in phone.presets}
    for preset in before.presets:
        if preset.name.casefold() not in kept:
            library.rename_equalizer_preset(conn, preset.name, None)
    equalizer.save(conn, phone)
    return True


def read(root: Path) -> PhoneChanges:
    """changes.json from the phone's LuxTunes folder (empty if there's none)."""
    result = PhoneChanges()
    try:
        result.text = (root / CHANGES).read_text(encoding="utf-8")
        data = json.loads(result.text)
    except OSError:
        return result
    except ValueError:
        result.problems.append("The phone's changes.json could not be read; it was left as it is.")
        result.text = None                        # never empty a file we couldn't read
        return result
    if not isinstance(data, dict):
        return result
    lid = data.get("library_id")
    result.library_id = str(lid) if lid else None
    name = data.get("library_name")
    if isinstance(name, str) and " ".join(name.split()):
        result.library_name = " ".join(name.split())[:200]
    for entry in data.get("tracks") or []:
        item = _track(entry)
        if item is not None:
            result.tracks.append(item)
            result.raw_tracks.append(entry)
            position = entry.get("position")
            if isinstance(position, int) and not isinstance(position, bool) \
                    and 0 <= position <= POSITION_MAX:
                result.positions[str(entry["id"]).upper()] = position
    settings = data.get("podcast_settings")
    if isinstance(settings, dict):
        def days(value):
            if value is None:
                return None
            if isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 3650:
                return value
            raise ValueError(value)
        try:
            result.podcast_settings = (days(settings.get("remove_unplayed_days")),
                                       days(settings.get("remove_played_days")))
            result.raw_podcast_settings = settings
        except ValueError:
            result.problems.append("The phone's Podcast Settings could not be read; they were "
                                   "left as they are here.")
    if "equalizer" in data:
        result.equalizer = _equalizer(data["equalizer"], result.problems)
        if result.equalizer is not None:
            result.raw_equalizer = data["equalizer"]
    added = data.get("added_tracks") or []
    seen = set()
    for entry in added if isinstance(added, list) else []:
        item = _added(entry, result.problems)
        if item is not None and item.id not in seen:            # one entry per song
            seen.add(item.id)
            result.added.append(item)
    subscriptions = data.get("podcast_subscriptions") or []
    for entry in subscriptions if isinstance(subscriptions, list) else []:
        item = _subscription(entry, result.problems)
        if item is not None:
            result.subscriptions.append(item)
    scans = data.get("podcast_skips") or []
    seen = set()
    for entry in scans if isinstance(scans, list) else []:
        result.raw_sponsor_scans.append(entry)
        item = _sponsor_scan(entry, result.problems)
        if item is not None and item.id not in seen:            # one entry per episode
            seen.add(item.id)
            result.sponsor_scans.append(item)
    edited = data.get("edited_tracks") or []
    seen = set()
    for entry in edited if isinstance(edited, list) else []:
        item = _edited(entry, result.problems)
        if item is not None and item.id not in seen:            # one entry per song
            seen.add(item.id)
            result.edited.append(item)
    seen = set()
    folders = data.get("folders") or []
    for entry in folders if isinstance(folders, list) else []:
        change = _folder(entry, result.problems)
        if change is not None and change.id not in seen:      # one entry per folder
            seen.add(change.id)
            result.folders.append(change)
    seen = set()
    for entry in data.get("playlists") or []:
        change = _playlist(entry, result.problems)
        if change is not None and change.id not in seen:      # one entry per playlist
            seen.add(change.id)
            result.playlists.append(change)
    seen = set()
    mixes = data.get("radio_mixes") or []
    for entry in mixes if isinstance(mixes, list) else []:
        change = _radio_mix(entry, result.problems)
        if change is not None and change.id not in seen:      # one entry per mix
            seen.add(change.id)
            result.radio_mixes.append(change)
    return result


# ---- Applying playlist changes -----------------------------------------------------------

def editable(row) -> bool:
    """Your own playlists and smart playlists (imported default smart playlists
    count too); never folders, the hidden Library list or library sections."""
    kind = row["distinguished_kind"]
    return not row["is_folder"] and not row["is_master"] and (kind is None or kind >= 200)


def _row(conn, pid: str):
    return conn.execute("SELECT * FROM playlists WHERE upper(persistent_id) = ?",
                        (pid,)).fetchone()


def _folder_id(conn, pid: str | None) -> int | None:
    """The library id of the folder with this persistent id, or None."""
    if pid is None:
        return None
    row = _row(conn, pid)
    return row["id"] if row is not None and row["is_folder"] else None


def apply_folders(conn: sqlite3.Connection, changes: PhoneChanges,
                  problems: list[str] | None = None) -> list[str]:
    """Playlist folders made, renamed, moved or deleted on the phone. Deleting a
    folder keeps what was in it: its playlists and folders move up a level.
    Returns the names of the folders made or changed."""
    problems = problems if problems is not None else []
    done = []
    for change in changes.folders:
        row = _row(conn, change.id)
        if row is not None and not row["is_folder"]:
            problems.append(f"The phone tried to change “{row['name']}” as a folder; left as "
                            "it is.")
            continue
        if change.action == "delete":
            if row is None:
                continue                                         # already gone
            with conn:
                conn.execute("UPDATE playlists SET parent_persistent_id = ? WHERE "
                             "parent_persistent_id = ?",
                             (row["parent_persistent_id"], row["persistent_id"]))
                conn.execute("DELETE FROM playlists WHERE id = ?", (row["id"],))
            done.append(row["name"])
            continue
        if row is None:                                          # create (or a gone one)
            name = change.name or "untitled folder"
            with conn:
                cursor = conn.execute(
                    "INSERT INTO playlists (persistent_id, name, is_folder, position) VALUES "
                    "(?, ?, 1, (SELECT COALESCE(MAX(position) + 1, 0) FROM playlists))",
                    (change.id, name))
            folder_id = cursor.lastrowid
        else:
            folder_id, name = row["id"], change.name or row["name"]
            if name != row["name"]:
                with conn:
                    conn.execute("UPDATE playlists SET name = ? WHERE id = ?", (name, folder_id))
        parent = _folder_id(conn, change.parent)
        if not library.move_playlist(conn, folder_id, parent):   # never into itself
            problems.append(f"The folder “{name}” could not go where the phone put it; it "
                            "stays where it was.")
        done.append(name)
    return done


def deletions(conn: sqlite3.Connection, changes: PhoneChanges, sent: set[str]) -> list[str]:
    """Names of the playlists the phone deleted that would really be deleted here."""
    names = []
    for change in changes.playlists:
        row = _row(conn, change.id) if change.action == "delete" else None
        if row is not None and change.id in sent and editable(row):
            names.append(row["name"])
    return names


def _mix_row(conn, pid: str):
    return conn.execute("SELECT * FROM radio_mixes WHERE upper(persistent_id) = ?",
                        (pid,)).fetchone()


def mix_deletions(conn: sqlite3.Connection, changes: PhoneChanges) -> list[str]:
    """Names (as shown, "… Radio") of the saved mixes the phone deleted that
    are still here."""
    from luxtunes.core import radio
    names = []
    for change in changes.radio_mixes:
        row = _mix_row(conn, change.id) if change.action == "delete" else None
        if row is not None:
            names.append(radio.shown_name(row["name"]))
    return names


def apply_radio_mixes(conn: sqlite3.Connection, changes: PhoneChanges,
                      allow_delete: bool = True, result: PlaylistResult | None = None
                      ) -> PlaylistResult:
    """Apply the phone's saved Radio Mix changes (the phone's version wins).
    Names go into result as shown ("… Radio"), beside the playlists'."""
    from luxtunes.core import radio
    result = result if result is not None else PlaylistResult()
    for change in changes.radio_mixes:
        row = _mix_row(conn, change.id)
        if change.action == "delete":
            if row is None:
                continue                                         # already gone
            shown = radio.shown_name(row["name"])
            if not allow_delete:
                result.kept.append(shown)
                continue
            radio.delete_mix(conn, row["id"])
            result.deleted.append(shown)
            continue
        if row is None:
            if change.kind is None:                              # gone here, and unknown
                continue
            seed_row = conn.execute("SELECT * FROM tracks WHERE upper(persistent_id) = ?",
                                    (change.seed,)).fetchone()
            name = change.name or radio.name_for(change.kind, dict(seed_row) if seed_row
                                                 else {})
            radio.add_mix(conn, change.kind, change.seed, name,
                                   bool(change.discover), persistent_id=change.id)
            result.created.append(radio.shown_name(name))
            continue
        if change.name is not None:
            radio.rename_mix(conn, row["id"], change.name)
        if change.discover is not None and bool(row["discover"]) != change.discover:
            with conn:
                conn.execute("UPDATE radio_mixes SET discover = ?, date_modified = ? "
                             "WHERE id = ?", (int(change.discover), library.now_utc(),
                                              row["id"]))
        mix = radio.load_mix(conn, row["id"])
        result.updated.append(radio.shown_name(mix["name"]))
    return result


def apply_playlists(conn: sqlite3.Connection, changes: PhoneChanges, sent: set[str],
                    on_phone: set[str], allow_delete: bool = True,
                    problems: list[str] | None = None) -> PlaylistResult:
    """Apply the phone's playlist changes. sent: persistent ids of the playlists
    LuxTunes last sent to this phone (only those may be changed or deleted).
    on_phone: track persistent ids that were on the phone, so songs it couldn't
    see stay in a playlist it edited."""
    problems = problems if problems is not None else []
    result = PlaylistResult()
    track_ids = {r[0].upper(): r[1] for r in conn.execute(
        "SELECT persistent_id, id FROM tracks WHERE persistent_id IS NOT NULL")}
    touched_smart = []
    for change in changes.playlists:
        row = _row(conn, change.id)
        if row is not None and change.action == "create" and not editable(row):
            change.id = _free_id(conn)            # the id is taken: a new one (the phone copes)
            row = None
        elif row is not None and change.action != "create" and \
                (change.id not in sent or not editable(row)):
            problems.append(f"The phone tried to change “{row['name']}”, which LuxTunes "
                            "did not send it; left as it is.")
            continue
        if change.action == "delete":
            if row is None:
                continue                                         # already gone
            if not allow_delete:
                result.kept.append(row["name"])
                continue
            library.delete_playlist(conn, row["id"])
            result.deleted.append(row["name"])
            continue
        if row is not None and bool(row["is_smart"]) != change.is_smart:
            problems.append(f"“{row['name']}” from the phone skipped: a playlist can't change "
                            "between smart and plain.")
            continue
        if row is None:                                          # create (or update of a gone one)
            name = change.name or "untitled playlist"
            with conn:
                cursor = conn.execute(
                    "INSERT INTO playlists (persistent_id, name, position) VALUES (?, ?, "
                    "(SELECT COALESCE(MAX(position) + 1, 0) FROM playlists))",
                    (change.id, name))
            playlist_id = cursor.lastrowid
            result.created.append(name)
            result.new_ids.append(change.id)
        else:
            playlist_id = row["id"]
            if change.name and change.name != row["name"]:
                with conn:
                    conn.execute("UPDATE playlists SET name = ? WHERE id = ?",
                                 (change.name, playlist_id))
            result.updated.append(change.name or row["name"])
        if change.move_folder:                                   # into a folder, or out
            library.move_playlist(conn, playlist_id, _folder_id(conn, change.folder))
        if change.is_smart:
            with conn:
                conn.execute("UPDATE playlists SET is_smart = 1, smart_info = ?, "
                             "smart_criteria = ? WHERE id = ?",
                             (change.smart_info, change.smart_criteria, playlist_id))
            touched_smart.append(playlist_id)
        else:
            _set_items(conn, playlist_id, change.items, track_ids, on_phone,
                       existing=row is not None)
    for playlist_id in touched_smart:
        smart.refresh(conn, playlist_id, force=True)
    return result


def _free_id(conn) -> str:
    from luxtunes.core.db import new_persistent_id
    while True:
        pid = new_persistent_id()
        if _row(conn, pid) is None:
            return pid


def _set_items(conn, playlist_id: int, items: list[str], track_ids: dict, on_phone: set[str],
               existing: bool) -> None:
    """The phone's order, then (in their old order) songs the phone couldn't see."""
    new = [track_ids[pid] for pid in items if pid in track_ids]
    if existing:
        by_id = {v: k for k, v in track_ids.items()}
        old = [r[0] for r in conn.execute("SELECT track_id FROM playlist_items WHERE "
                                          "playlist_id = ? ORDER BY position", (playlist_id,))]
        new += [t for t in old if by_id.get(t) not in on_phone]
    with conn:
        conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (playlist_id,))
        conn.executemany("INSERT INTO playlist_items (playlist_id, position, track_id) "
                         "VALUES (?, ?, ?)", [(playlist_id, i, t) for i, t in enumerate(new)])


# ---- Emptying the file --------------------------------------------------------------------

def emptied(merged: PhoneChanges, now_text: str | None) -> dict:
    """The file to write once `merged` is in the library. If the phone wrote to
    it meanwhile (now_text differs), what it added since is kept: plays and
    skips above what was merged, other ratings, other playlist entries."""
    empty = {"version": VERSION, "tracks": [], "playlists": [], "radio_mixes": []}
    if now_text is None or now_text == merged.text:
        return empty
    try:
        data = json.loads(now_text)
    except ValueError:
        return empty
    if not isinstance(data, dict):
        return empty
    done = {str(e.get("id")).upper(): e for e in merged.raw_tracks}
    for entry in data.get("tracks") or []:
        if not isinstance(entry, dict):
            continue
        before = done.get(str(entry.get("id")).upper())
        if before is None:
            empty["tracks"].append(entry)
            continue
        left = dict(entry)
        left["plays"] = _count(entry.get("plays")) - _count(before.get("plays"))
        left["skips"] = _count(entry.get("skips")) - _count(before.get("skips"))
        if "rating" in entry and entry.get("rating") == before.get("rating"):
            left.pop("rating")
        if "position" in entry and entry.get("position") == before.get("position"):
            left.pop("position")
        if left["plays"] > 0 or left["skips"] > 0 or "rating" in left or "position" in left:
            left["plays"], left["skips"] = max(0, left["plays"]), max(0, left["skips"])
            empty["tracks"].append(left)
    applied = {json.dumps(c.raw, sort_keys=True) for c in merged.playlists}
    for entry in data.get("playlists") or []:
        if json.dumps(entry, sort_keys=True) not in applied:
            empty["playlists"].append(entry)
    applied = {json.dumps(c.raw, sort_keys=True) for c in merged.radio_mixes}
    mixes = data.get("radio_mixes")
    for entry in mixes if isinstance(mixes, list) else []:
        if json.dumps(entry, sort_keys=True) not in applied:
            empty["radio_mixes"].append(entry)
    # Songs the phone added after the file was read stay for next time.
    read_ids = {a.id for a in merged.added}
    added = data.get("added_tracks")
    later = [e for e in added if isinstance(e, dict)
             and str(e.get("id") or "").upper() not in read_ids] if isinstance(added, list) else []
    if later:
        empty["added_tracks"] = later
    # Edits the phone made after the file was read stay for next time.
    taken = {json.dumps(e.raw, sort_keys=True) for e in merged.edited}
    edited = data.get("edited_tracks")
    newer = [e for e in edited if isinstance(e, dict)
             and json.dumps(e, sort_keys=True) not in taken] if isinstance(edited, list) else []
    if newer:
        empty["edited_tracks"] = newer
    # Podcast Settings changed on the phone after the file was read stay too.
    later_settings = data.get("podcast_settings")
    if later_settings is not None and later_settings != merged.raw_podcast_settings:
        empty["podcast_settings"] = later_settings
    # Folder changes the phone made after the file was read stay for next time.
    taken = {json.dumps(f.raw, sort_keys=True) for f in merged.folders}
    folders = data.get("folders")
    newer = [e for e in folders if isinstance(e, dict)
             and json.dumps(e, sort_keys=True) not in taken] if isinstance(folders, list) else []
    if newer:
        empty["folders"] = newer
    # Subscriptions the phone made after the file was read stay for next time.
    taken = {json.dumps(s.raw, sort_keys=True) for s in merged.subscriptions}
    subs = data.get("podcast_subscriptions")
    newer = [e for e in subs if isinstance(e, dict)
             and json.dumps(e, sort_keys=True) not in taken] if isinstance(subs, list) else []
    if newer:
        empty["podcast_subscriptions"] = newer
    # Sponsor segments the phone found after the file was read stay for next
    # time (the ones read go, also those not taken: sending them again would
    # not change that).
    taken = {json.dumps(e, sort_keys=True) for e in merged.raw_sponsor_scans}
    scans = data.get("podcast_skips")
    newer = [e for e in scans if isinstance(e, dict)
             and json.dumps(e, sort_keys=True) not in taken] if isinstance(scans, list) else []
    if newer:
        empty["podcast_skips"] = newer
    # An equalizer the phone wrote after the one taken stays for next time.
    if "equalizer" in data and json.dumps(data["equalizer"], sort_keys=True) != \
            json.dumps(merged.raw_equalizer, sort_keys=True):
        empty["equalizer"] = data["equalizer"]
    # A rename the phone made after the file was read stays for next time.
    later_name = data.get("library_name")
    if isinstance(later_name, str) and " ".join(later_name.split()) and \
            " ".join(later_name.split()) != merged.library_name:
        empty["library_name"] = later_name
    if data.get("library_id"):
        empty["library_id"] = data["library_id"]
    return empty
