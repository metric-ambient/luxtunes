"""Adding an iPod's songs (synced with another computer) to the library."""

from pathlib import Path

import pytest

pytest.importorskip("mutagen")

from luxtunes.core import add_files, db, library, organize, tags  # noqa: E402
from luxtunes.core.ipod import import_songs  # noqa: E402

FRAME = b"\xff\xfb\x90\x64" + b"\x00" * 413


def mp3(path, **fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(FRAME * 40)
    if fields:
        tags.write_tags(str(path), fields)
    return str(path)


def song(path, dbid, **fields):
    return import_songs.IPodSong(str(path), dbid, fields, {
        "media_kind": "music", "play_count": 12, "play_date": "2024-05-01T10:00:00Z",
        "skip_count": 2, "rating": 80, "date_added": "2019-03-04T05:06:07Z"})


def test_only_songs_not_in_the_library_are_imported_with_their_details(tmp_path):
    conn = db.connect(tmp_path / "library.db")
    organize.set_media_folder(conn, tmp_path / "Media")
    have = add_files.add_paths(conn, [mp3(tmp_path / "mine" / "a.mp3", name="Mine", artist="A",
                                          album="B")]).added[0]
    pid = library.load_track(conn, have)["persistent_id"]
    music = tmp_path / "IPOD" / "iPod_Control" / "Music" / "F01"
    on_ipod = [
        song(mp3(music / "AAAA.mp3", name="Mine", artist="A", album="B"), int(pid, 16)),  # same song
        song(mp3(music / "BBBB.m4a"), 7, name="Mine", artist="A", album="B"),    # a copy of it
        song(mp3(music / "CCCC.mp3", name="New Song", artist="C"), 0xABCDEF, name="New Song",
             artist="C", album="From iPod"),
        song(music / "DDDD.m4p", 9, name="Store Song"),                         # protected
    ]
    (music / "DDDD.m4p").write_bytes(b"x")
    new = import_songs.new_songs(conn, on_ipod)
    assert [s.dbid for s in new] == [0xABCDEF]
    assert import_songs.protected_count(on_ipod) == 1

    result = import_songs.import_songs(conn, new)
    assert len(result.added) == 1 and not result.failed
    track = library.load_track(conn, result.added[0])
    assert track["name"] == "New Song" and track["album"] == "From iPod"   # filled in by the iPod
    assert track["persistent_id"] == "0000000000ABCDEF"    # the next sync knows it's the same song
    assert (track["play_count"], track["skip_count"], track["rating"]) == (12, 2, 80)
    assert track["date_added"] == "2019-03-04T05:06:07Z"
    assert track["location"].startswith(str(tmp_path / "Media"))         # copied off the iPod
    assert (music / "CCCC.mp3").exists()                                 # the iPod is untouched
    assert import_songs.new_songs(conn, on_ipod) == []                   # nothing left to add


def test_song_files_the_ipod_does_not_list_are_offered_too(tmp_path):
    conn = db.connect(tmp_path / "library.db")
    ipod = tmp_path / "IPOD"
    listed = mp3(ipod / "iPod_Control" / "Music" / "F00" / "AAAA.mp3", name="Listed")
    unlisted = mp3(ipod / "iPod_Control" / "Music" / "F01" / "BBBB.mp3", name="Put There",
                   artist="Elsewhere", album="Other")
    loose = ipod / "Music" / "Some Band" / "01 Track.flac"
    loose.parent.mkdir(parents=True)
    loose.write_bytes(b"not really flac")                     # unreadable tags: by file name
    for ignored in (ipod / ".rockbox" / "beep.mp3", ipod / "iPod_Control" / "iTunes" / "x.mp3",
                    ipod / "iPod_Control" / "Games_RO" / "Puzzle" / "audio" / "click.wav",
                    ipod / "iPod_Control" / "Games_RO" / "Puzzle" / "theme.m4a",
                    ipod / "Reprise" / "Games" / "puzzle" / "sfx.wav",
                    ipod / "Music" / "._01 Track.mp3", ipod / "Notes" / "read me.txt"):
        ignored.parent.mkdir(parents=True, exist_ok=True)
        ignored.write_bytes(b"x")
    found = import_songs.unlisted_songs(str(ipod), [listed])
    assert sorted(song.path for song in found) == sorted([unlisted, str(loose)])
    assert all(not song.listed and song.dbid == 0 for song in found)
    by_path = {song.path: song for song in found}
    assert by_path[unlisted].fields["name"] == "Put There"
    assert import_songs.new_songs(conn, found) == found


def test_each_song_left_out_is_logged_with_why(tmp_path, caplog):
    import logging
    from types import SimpleNamespace
    conn = db.connect(tmp_path / "library.db")
    organize.set_media_folder(conn, tmp_path / "Media")
    have = add_files.add_paths(conn, [mp3(tmp_path / "mine" / "a.mp3", name="Mine", artist="A",
                                          album="B")]).added[0]
    pid = int(library.load_track(conn, have)["persistent_id"], 16)
    music = tmp_path / "IPOD" / "iPod_Control" / "Music" / "F01"
    on_ipod = [
        song(mp3(music / "AAAA.mp3"), pid, name="Mine"),
        song(mp3(music / "BBBB.mp3"), 7, name="Mine", artist="A", album="B"),
        song(mp3(music / "CCCC.mp3"), 8, name="Twice", artist="C", total_time=1000),
        song(mp3(music / "DDDD.mp3"), 9, name="Twice", artist="C", total_time=1000),
        song(music / "EEEE.m4p", 10, name="Store Song"),
        song(music / "FFFF.wma", 11, name="Windows Song"),
    ]
    # A song the database lists whose file is gone.
    gone = SimpleNamespace(title="Gone", artist=None, album=None, dbid=12, tracklen=5000,
                           ipod_path=":iPod_Control:Music:F02:GONE.mp3")
    db_ = SimpleNamespace(tracks=lambda: [SimpleNamespace(contents=gone)],
                          file_of=lambda pointer: None)
    skipped = []
    assert import_songs.read_songs(db_, skipped) == []
    found = import_songs.new_songs(conn, on_ipod, skipped)
    assert [s.dbid for s in found] == [8]
    reasons = {Path(s.song.path).name: s.reason for s in skipped}
    assert reasons == {"GONE.mp3": import_songs.NO_FILE, "AAAA.mp3": import_songs.IN_LIBRARY,
                       "BBBB.mp3": import_songs.COPY, "DDDD.mp3": import_songs.TWICE,
                       "EEEE.m4p": import_songs.COPY_PROTECTED,
                       "FFFF.wma": import_songs.UNPLAYABLE}
    with caplog.at_level(logging.DEBUG, logger="luxtunes"):
        import_songs.log_left_out(found, skipped)
    text = caplog.text
    assert "1 songs can be added" in text and "6 left out" in text
    assert ".wma (1)" in text and f"library song {have}" in text
    assert "BBBB.mp3 (0:00)" in text and "can be added: " in text and "CCCC.mp3" in text
    assert "Mine" not in text                                   # no song names in the log


def test_reading_an_ipod_finds_listed_unlisted_and_missing_songs(tmp_path, monkeypatch):
    import test_itdb
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    mount, conn = test_itdb.fake_ipod(tmp_path), test_itdb.small_library(tmp_path)
    test_itdb.do_sync(conn, mount)
    files = sorted((mount / "iPod_Control" / "Music").rglob("*.mp3"))
    files[0].unlink()
    extra = mp3(mount / "iPod_Control" / "Music" / "F49" / "ZZZZ.mp3", name="Extra")
    missing = []
    songs = import_songs.read_ipod(str(mount), missing)
    assert sum(1 for s in songs if s.listed) == 2
    assert [s.path for s in songs if not s.listed] == [extra]
    assert [s.reason for s in missing] == [import_songs.NO_FILE]
    assert missing[0].song.path.endswith(files[0].name)
