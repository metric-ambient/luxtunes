"""The LuxTunes library database.

Everything LuxTunes knows about your music lives in one SQLite file. The UI,
the importer and the sync engines all read and write through this module.

Conventions used throughout:
  * Dates are stored as ISO-8601 text in UTC, e.g. "2024-11-05T05:19:44Z".
    Text in this format sorts correctly, and is readable in any SQLite viewer.
  * Ratings use a 0-100 scale (20 = 1 star ... 100 = 5 stars). The iPod
    uses the same scale, so no conversion is needed when syncing.
  * Every track and playlist has a `persistent_id`: a 16-character hex string.
    Tracks imported from an iTunes library keep their Persistent ID, so the
    imported library and the iPod can always be matched up.
"""

from __future__ import annotations

import os
import secrets
import sqlite3
from pathlib import Path

from luxtunes.core.paths import data_home

# Bump this when the schema changes, and add a step to _migrate().
SCHEMA_VERSION = 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS library_info (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS tracks (
    id                    INTEGER PRIMARY KEY,
    persistent_id         TEXT NOT NULL UNIQUE,

    -- What the song is
    name                  TEXT,
    artist                TEXT,
    album_artist          TEXT,
    album                 TEXT,
    composer              TEXT,
    genre                 TEXT,
    grouping              TEXT,
    comments              TEXT,
    lyrics                TEXT,       -- read from the file's tags, not the XML
    year                  INTEGER,
    release_date          TEXT,
    track_number          INTEGER,
    track_count           INTEGER,
    disc_number           INTEGER,
    disc_count            INTEGER,
    bpm                   INTEGER,
    compilation           INTEGER NOT NULL DEFAULT 0,
    explicit              INTEGER NOT NULL DEFAULT 0,
    part_of_gapless_album INTEGER NOT NULL DEFAULT 0,

    -- Sorting overrides ("Sort Artist" etc. in Get Info)
    sort_name             TEXT,
    sort_artist           TEXT,
    sort_album_artist     TEXT,
    sort_album            TEXT,
    sort_composer         TEXT,

    -- Your listening history
    rating                INTEGER,    -- 0-100
    rating_computed       INTEGER NOT NULL DEFAULT 0,  -- 1 = inherited from album rating
    album_rating          INTEGER,
    album_rating_computed INTEGER NOT NULL DEFAULT 0,
    play_count            INTEGER NOT NULL DEFAULT 0,
    play_date             TEXT,       -- last played
    skip_count            INTEGER NOT NULL DEFAULT 0,
    skip_date             TEXT,       -- last skipped
    date_added            TEXT,
    date_modified         TEXT,

    -- The file itself
    location              TEXT,       -- absolute path on this computer
    kind                  TEXT,       -- e.g. "MPEG audio file"
    media_kind            TEXT NOT NULL DEFAULT 'music',  -- music / movie
    size                  INTEGER,    -- bytes
    total_time            INTEGER,    -- milliseconds
    bit_rate              INTEGER,    -- kbps
    sample_rate           INTEGER,    -- Hz
    volume_adjustment     INTEGER,
    start_time            INTEGER,    -- ms
    stop_time             INTEGER,    -- ms
    artwork_count         INTEGER NOT NULL DEFAULT 0,
    purchased             INTEGER NOT NULL DEFAULT 0,

    -- Where it came from
    itunes_track_id       INTEGER,    -- Track ID in the iTunes XML (not stable; for reference only)
    extra_json            TEXT        -- any imported fields we don't have a column for yet
);

CREATE INDEX IF NOT EXISTS idx_tracks_artist ON tracks (album_artist, artist, album);
CREATE INDEX IF NOT EXISTS idx_tracks_location ON tracks (location);

CREATE TABLE IF NOT EXISTS playlists (
    id                    INTEGER PRIMARY KEY,
    persistent_id         TEXT NOT NULL UNIQUE,
    name                  TEXT NOT NULL,
    parent_persistent_id  TEXT,       -- for playlists inside a folder
    is_folder             INTEGER NOT NULL DEFAULT 0,
    is_master             INTEGER NOT NULL DEFAULT 0,  -- the hidden "Library" playlist
    distinguished_kind    INTEGER,    -- imported built-in playlists (Music, Movies, ...)
    is_smart              INTEGER NOT NULL DEFAULT 0,
    smart_info            BLOB,       -- encoded smart-playlist rules (see core/smart.py)
    smart_criteria        BLOB,
    position              INTEGER     -- order in the sidebar
);

CREATE TABLE IF NOT EXISTS playlist_items (
    playlist_id  INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    position     INTEGER NOT NULL,
    track_id     INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    PRIMARY KEY (playlist_id, position)
);

CREATE INDEX IF NOT EXISTS idx_playlist_items_track ON playlist_items (track_id);
"""


def default_db_path() -> Path:
    """Where the library lives unless told otherwise.

    Follows the Linux convention (XDG): ~/.local/share/luxtunes/library.db.
    On Windows and on a Mac it's Music/LuxTunes/library.db, inside the Music
    folder, so it's backed up with the music.
    """
    from luxtunes.core.paths import MAC, WINDOWS
    if (WINDOWS or MAC) and not os.environ.get("XDG_DATA_HOME"):
        return Path.home() / "Music" / "LuxTunes" / "library.db"
    return data_home() / "luxtunes" / "library.db"


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    """A value kept in the library's library_info table, or None."""
    row = conn.execute("SELECT value FROM library_info WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    with conn:
        conn.execute("INSERT INTO library_info (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def new_persistent_id() -> str:
    """A fresh random 64-bit ID (16 hex digits), for tracks added in LuxTunes."""
    return secrets.token_hex(8).upper()


def connect(path: str | os.PathLike | None = None) -> sqlite3.Connection:
    """Open (and if needed, create) the library database."""
    from luxtunes.core.paths import make_private
    own_folder = not path
    path = Path(path) if path else default_db_path()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
        if own_folder:
            make_private(path.parent)       # LuxTunes' folder: backups, crash.log, iPod backups
    conn = sqlite3.connect(path)
    if str(path) != ":memory:":
        make_private(path)                  # (SQLite gives its -wal/-shm files the same)
    conn.row_factory = sqlite3.Row          # rows behave like dicts: row["name"]
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")  # safer if LuxTunes crashes mid-write
    _migrate(conn)
    _one_time_updates(conn)
    return conn


VIDEOS_REMEMBER = "videos_remember_place"   # library_info key: done once
SONGS_FORGET = "songs_forget_place"         # library_info key: done once


def _one_time_updates(conn: sqlite3.Connection) -> None:
    """Changes made once to an existing library (no schema change needed)."""
    if get_setting(conn, VIDEOS_REMEMBER) is None:
        # Movies and TV shows remember where playback stopped, like podcasts.
        conn.execute("UPDATE tracks SET bookmarkable = 1 "
                     "WHERE media_kind IN ('movie', 'tvshow')")
        set_setting(conn, VIDEOS_REMEMBER, "1")
        conn.commit()
    if get_setting(conn, SONGS_FORGET) is None:
        # Only podcasts, audiobooks, movies, and TV shows remember where playback
        # stopped (library.REMEMBERING_KINDS); songs never do.
        conn.execute("UPDATE tracks SET bookmarkable = 0, bookmark_time = NULL "
                     "WHERE media_kind NOT IN ('podcast', 'audiobook', 'movie', 'tvshow') "
                     "AND (bookmarkable OR bookmark_time IS NOT NULL)")
        set_setting(conn, SONGS_FORGET, "1")
        conn.commit()


def _migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        return
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"This library was created by a newer LuxTunes (schema {version}); "
            f"this version only understands schema {SCHEMA_VERSION}."
        )
    if version < 1:
        conn.executescript(SCHEMA)
    if version < 2:
        # The checkbox next to each song. Unchecked songs are skipped during
        # playback and (later) not synced, exactly.
        conn.execute("ALTER TABLE tracks ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1")
    if version < 3:
        # LuxTunes has no store and no DJ: drop those imported built-in lists
        # (Purchased = 19, iTunes DJ = 22) if an earlier import brought them in.
        conn.execute("DELETE FROM playlists WHERE distinguished_kind IN (19, 22)")
    if version < 4:
        # 1 = the library has metadata edits not yet written into the music file's
        # tags. The tag writer (Get Info update) writes them and clears the flag.
        conn.execute("ALTER TABLE tracks ADD COLUMN tags_dirty INTEGER NOT NULL DEFAULT 0")
    if version < 5:
        # Get Info: which tag fields still need writing into the file (a JSON
        # list), and the Options tab's "Remember playback position" (with the
        # saved position) and "Skip when shuffling".
        conn.execute("ALTER TABLE tracks ADD COLUMN dirty_fields TEXT")
        conn.execute("ALTER TABLE tracks ADD COLUMN bookmarkable INTEGER NOT NULL DEFAULT 0")
        conn.execute("ALTER TABLE tracks ADD COLUMN bookmark_time INTEGER")
        conn.execute("ALTER TABLE tracks ADD COLUMN skip_when_shuffling INTEGER NOT NULL DEFAULT 0")
    if version < 6:
        # iPods (and later other devices) LuxTunes has seen, with each one's
        # sync settings (the Summary/Music/Movies/... tabs) as JSON.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS devices (
                id             INTEGER PRIMARY KEY,
                device_key     TEXT NOT NULL UNIQUE,   -- FireWire GUID or serial number
                name           TEXT,
                model          TEXT,
                serial         TEXT,
                settings_json  TEXT,
                pending_name   TEXT,                   -- renamed in LuxTunes, written at next sync
                stats_imported TEXT,                   -- marker of the last Play Counts file read
                last_sync      TEXT
            )""")
    if version < 7:
        # TV shows: their own media kind plus show / season / episode, and
        # the fields the import stored for them (kept in extra_json until now).
        conn.execute("ALTER TABLE tracks ADD COLUMN show TEXT")
        conn.execute("ALTER TABLE tracks ADD COLUMN season INTEGER")
        conn.execute("ALTER TABLE tracks ADD COLUMN episode_number INTEGER")
        conn.execute("ALTER TABLE tracks ADD COLUMN episode_id TEXT")
        import json
        rows = conn.execute("SELECT id, extra_json FROM tracks WHERE extra_json LIKE '%TV Show%' "
                            "OR extra_json LIKE '%Series%'").fetchall()
        for track_id, extra_json in rows:
            try:
                extra = json.loads(extra_json)
            except (TypeError, ValueError):
                continue
            fields = {"show": extra.pop("Series", None), "season": extra.pop("Season", None),
                      "episode_number": extra.pop("Episode Order", None),
                      "episode_id": extra.pop("Episode", None)}
            if extra.pop("TV Show", False):
                fields["media_kind"] = "tvshow"
            fields = {k: v for k, v in fields.items() if v is not None}
            fields["extra_json"] = json.dumps(extra) if extra else None
            assignments = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE tracks SET {assignments} WHERE id = ?", [*fields.values(), track_id])
    if version < 8:
        # Get Info's Equalizer Preset: the name of the song's own preset.
        conn.execute("ALTER TABLE tracks ADD COLUMN equalizer TEXT")
    if version < 9:
        # Sound Check: the song's loudness correction in dB (from its ReplayGain
        # tags or measured), NULL until known.
        conn.execute("ALTER TABLE tracks ADD COLUMN loudness REAL")
    if version < 10:
        # Get Info's Video tab: a movie's or episode's description.
        if "description" not in {r[1] for r in conn.execute("PRAGMA table_info(tracks)")}:
            conn.execute("ALTER TABLE tracks ADD COLUMN description TEXT")
    if version < 11:
        # Timed lyrics (LRC) for highlighting the line being sung.
        if "synced_lyrics" not in {r[1] for r in conn.execute("PRAGMA table_info(tracks)")}:
            conn.execute("ALTER TABLE tracks ADD COLUMN synced_lyrics TEXT")
    if version < 12:
        # Featured artists ("a1, a2"), shown after the song's name: "(ft. a1, a2)".
        if "featured_artist" not in {r[1] for r in conn.execute("PRAGMA table_info(tracks)")}:
            conn.execute("ALTER TABLE tracks ADD COLUMN featured_artist TEXT")
    if version < 13:
        # Radio: songs you liked or disliked on a radio, with the genres
        # (catalogue indexes, JSON) and title of that radio.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS radio_feedback (
                track_id INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
                opinion  INTEGER NOT NULL,          -- 1 liked, -1 disliked
                genres   TEXT,
                radio    TEXT,
                date     TEXT
            )""")
    if version < 14:
        # Several artists: the Artists list ("Lümen; Grayfield") next to the Artist
        # text ("Lümen & Grayfield"). Names in lists are separated by ";" (a
        # comma is part of some names), so Featured Artist's "a1, a2" becomes "a1; a2".
        if "artists" not in {r[1] for r in conn.execute("PRAGMA table_info(tracks)")}:
            conn.execute("ALTER TABLE tracks ADD COLUMN artists TEXT")
        from luxtunes.core.names import from_old_featured
        rows = conn.execute("SELECT id, featured_artist FROM tracks "
                            "WHERE featured_artist LIKE '%,%'").fetchall()
        conn.executemany("UPDATE tracks SET featured_artist = ? WHERE id = ?",
                         [(from_old_featured(text), track_id) for track_id, text in rows])
    if version < 15:
        # Podcast subscriptions (core/podcasts.py): each feed, and every episode
        # it lists, with the song it became once downloaded.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS podcast_feeds (
                id           INTEGER PRIMARY KEY,
                url          TEXT NOT NULL UNIQUE,
                title        TEXT,
                author       TEXT,
                description  TEXT,
                image_url    TEXT,
                link         TEXT,
                added        TEXT,
                last_checked TEXT,
                last_error   TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS podcast_episodes (
                id          INTEGER PRIMARY KEY,
                feed_id     INTEGER NOT NULL REFERENCES podcast_feeds(id) ON DELETE CASCADE,
                guid        TEXT NOT NULL,
                title       TEXT,
                description TEXT,
                url         TEXT,
                published   TEXT,
                size        INTEGER,
                duration    INTEGER,       -- ms
                track_id    INTEGER REFERENCES tracks(id) ON DELETE SET NULL,
                first_seen  TEXT,
                UNIQUE (feed_id, guid)
            )""")
    if version < 16:
        # A podcast episode removed from the library (by hand, or on its own
        # after Podcast Settings' days) keeps what you did with it, so
        # downloading it again brings that back: plays, when last played,
        # where you were, the rating; and when it was removed on its own.
        have = {r[1] for r in conn.execute("PRAGMA table_info(podcast_episodes)")}
        for column in ("play_count INTEGER", "play_date TEXT", "bookmark_time INTEGER",
                       "rating INTEGER", "removed TEXT"):
            if column.split()[0] not in have:
                conn.execute(f"ALTER TABLE podcast_episodes ADD COLUMN {column}")
    if version < 17:
        # Saved Radio Mixes (core/radio.py): what a mix starts from, not its
        # songs. The seed song is found by its persistent id, so a mix whose
        # song left the library finds it again if it comes back with that id.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS radio_mixes (
                id                 INTEGER PRIMARY KEY,
                persistent_id      TEXT NOT NULL UNIQUE,
                name               TEXT NOT NULL,      -- without the " Radio" ending
                kind               TEXT NOT NULL,      -- song, album, or artist
                seed_persistent_id TEXT,
                discover           INTEGER NOT NULL DEFAULT 0,
                date_added         TEXT,
                date_modified      TEXT
            )""")
    if version < 18:
        # A saved Radio Mix keeps the mix itself (its songs, in order, and the
        # genres it was built around: the radio's JSON), so opening it again
        # goes back to those songs.
        if "state" not in {r[1] for r in conn.execute("PRAGMA table_info(radio_mixes)")}:
            conn.execute("ALTER TABLE radio_mixes ADD COLUMN state TEXT")
    if version < 19:
        # Sponsor segments found in podcast episodes (core/podcast_skips.py):
        # where each one starts and ends, and how it was found ("chapter" or
        # "repeat"); and which episodes have been looked at.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS podcast_skips (
                track_id  INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
                start_ms  INTEGER NOT NULL,
                end_ms    INTEGER NOT NULL,
                source    TEXT NOT NULL
            )""")
        conn.execute("CREATE INDEX IF NOT EXISTS podcast_skips_track ON podcast_skips(track_id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS podcast_analysis (
                track_id  INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE,
                version   INTEGER NOT NULL,
                file_size INTEGER
            )""")
    if version < 20:
        # Home Library (core/home_library.py). On a computer connected to one:
        # the item a song is on the Home Library (home_id), whether it is
        # waiting to be sent there (home_send: 1, or 2 to delete it here once
        # sent), and its details edited here and not yet sent (home_pending, a
        # JSON list). On both: what identifies the song's sound (audio_key,
        # with the file size and time it was worked out from), to find the
        # same song on both sides. On the computer sharing it: every change
        # made to a song, in order, for the connected computers to catch up on.
        have = {r[1] for r in conn.execute("PRAGMA table_info(tracks)")}
        for column in ("home_id TEXT", "home_send INTEGER NOT NULL DEFAULT 0",
                       "home_pending TEXT", "audio_key TEXT", "audio_key_stamp TEXT"):
            if column.split()[0] not in have:
                conn.execute(f"ALTER TABLE tracks ADD COLUMN {column}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tracks_home ON tracks (home_id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS home_changes (
                seq           INTEGER PRIMARY KEY AUTOINCREMENT,
                persistent_id TEXT NOT NULL,
                fields        TEXT NOT NULL,      -- JSON list; ["deleted"] when it went
                at            TEXT
            )""")
    # Future schema changes go here:
    # if version < 21:
    #     conn.execute("ALTER TABLE tracks ADD COLUMN ...")
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()


def stats(conn: sqlite3.Connection) -> dict:
    """A quick summary of what's in the library."""
    one = lambda sql: conn.execute(sql).fetchone()[0]
    return {
        "tracks": one("SELECT COUNT(*) FROM tracks"),
        "music": one("SELECT COUNT(*) FROM tracks WHERE media_kind = 'music'"),
        "rated": one("SELECT COUNT(*) FROM tracks WHERE rating > 0 AND rating_computed = 0"),
        "total_plays": one("SELECT COALESCE(SUM(play_count), 0) FROM tracks"),
        "playlists": one("SELECT COUNT(*) FROM playlists WHERE is_master = 0"),
        "smart_playlists": one("SELECT COUNT(*) FROM playlists WHERE is_smart = 1"),
    }
