"""Android sync, into a folder standing in for the phone (no phone needed)."""

import json
import sqlite3
import sys
from contextlib import closing

import pytest

pytest.importorskip("mutagen")

from luxtunes.core import db, library, tags  # noqa: E402
from luxtunes.core.android import device, sync  # noqa: E402
from luxtunes.core.ipod import settings  # noqa: E402

FRAME = b"\xff\xfb\x90\x64" + b"\x00" * 413


def small_library(tmp_path):
    conn = db.connect(tmp_path / "library.db")
    for i, name in enumerate(("Rovers", "Caramel", "Westland")):
        path = tmp_path / f"{i}.mp3"
        path.write_bytes(FRAME * 100)
        tags.write_tags(str(path), {"name": name, "artist": "The 1987"})
        conn.execute("INSERT INTO tracks (persistent_id, name, artist, album, location, size, kind, "
                     "total_time, play_count, rating) VALUES (?, ?, 'The 1987', 'The 1987', ?, ?, "
                     "'MPEG audio file', 2600, ?, 60)",
                     (f"ABCDEF00000000{i:02d}", name, str(path), path.stat().st_size, i))
    conn.commit()
    library.add_to_playlist(conn, library.create_playlist(conn, "Mix"), [3, 1])
    return conn


@pytest.mark.skipif(sys.platform == "win32", reason="Linux: gvfs and USB folders")
def test_finds_phones_the_desktop_shows(tmp_path):
    gvfs = tmp_path / "gvfs"
    (gvfs / "mtp:host=Google_Pixel_7_28141FDH2000XY" / "Internal shared storage").mkdir(parents=True)
    (gvfs / "mtp:host=Google_Pixel_7_28141FDH2000XY" / "SD card").mkdir()
    (gvfs / "smb-share:server=nas").mkdir()
    [phone] = device.find_phones(gvfs)
    assert (phone.maker, phone.model, phone.serial) == ("Google", "Pixel 7", "28141FDH2000XY")
    assert phone.key == "android:28141FDH2000XY" and phone.name == "Pixel 7"
    assert phone.uri == "mtp://Google_Pixel_7_28141FDH2000XY/"
    assert phone.storage().endswith("Internal shared storage")
    assert phone.storage("SD card").endswith("SD card")
    assert device.parse_host("mtp:host=SAMSUNG_SAMSUNG_Android_R58M12")[:2] == ("Samsung", "Android")


def fake_phone(tmp_path):
    folder = tmp_path / "phone"
    (folder / "Internal shared storage").mkdir(parents=True)
    return device.Phone(str(folder), "Google", "Pixel 7", "SERIAL1",
                        {"Internal shared storage": str(folder / "Internal shared storage")})


def run(conn, phone, **change):
    record = settings.load_device(conn, phone.key, phone.name)
    for key, value in change.items():
        setattr(record.settings, key, value)
    return sync.sync(conn, phone, record)


def test_sync_puts_files_playlists_and_details_on_the_phone(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    report = run(conn, phone)
    assert (report.added, report.removed) == (3, 0) and not report.problems, report.problems
    songs = sorted(p.name for p in (root / "LuxTunes Media" / "Music").rglob("*.mp3"))
    assert songs == ["Caramel.mp3", "Rovers.mp3", "Westland.mp3"]
    playlist = (root / "Playlists" / "Mix.m3u8").read_text(encoding="utf-8")
    assert playlist.startswith("#EXTM3U") and "../LuxTunes Media/Music/The 1987/" in playlist
    assert playlist.index("Westland") < playlist.index("Rovers")    # playlist order kept
    with closing(sqlite3.connect(root / "library.db")) as db:
        rows = dict(db.execute("SELECT name, rating FROM tracks"))
        assert rows == {"Rovers": 60, "Caramel": 60, "Westland": 60}
        assert db.execute("SELECT name FROM playlists").fetchall() == [("Mix",)]
        assert db.execute("SELECT COUNT(*) FROM playlist_items").fetchone()[0] == 2
        info = dict(db.execute("SELECT key, value FROM info"))
        assert info["format_version"] == "2" and info["library_id"]
    again = run(conn, phone)                                        # nothing changed
    assert (again.added, again.removed) == (0, 0)


def test_plays_and_ratings_come_back_and_only_our_files_are_removed(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    run(conn, phone)
    pid = {r["name"]: r["persistent_id"] for r in conn.execute("SELECT * FROM tracks")}
    (root / "changes.json").write_text(json.dumps({"version": 1, "tracks": [
        {"id": pid["Rovers"], "plays": 2, "last_played": "2026-10-20T10:00:00Z"},
        {"id": pid["Caramel"], "rating": 100}]}))
    mine = root.parent / "Music" / "my own song.mp3"                # outside the LuxTunes folder
    mine.parent.mkdir()
    mine.write_bytes(b"not LuxTunes'")
    report = run(conn, phone, music_mode="selected", playlists=[], artists=[], genres=[],
                 albums=[])
    got = {r["name"]: (r["play_count"], r["rating"]) for r in conn.execute("SELECT * FROM tracks")}
    assert got["Rovers"] == (2, 60) and got["Caramel"] == (1, 100)
    assert json.loads((root / "changes.json").read_text(encoding="utf-8"))["tracks"] == []   # can't count twice
    assert report.removed == 3 and mine.exists()
    assert not list((root / "LuxTunes Media").rglob("*.mp3"))
    assert not (root / "Playlists" / "Mix.m3u8").exists()
    assert all((tmp_path / f"{i}.mp3").exists() for i in range(3))   # the library's files stay


def test_edited_songs_are_copied_again(tmp_path):
    import os
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    run(conn, phone)
    source = tmp_path / "0.mp3"
    os.utime(source, ns=(1, 1))                       # e.g. tags rewritten after Get Info
    report = run(conn, phone)
    assert report.added == 1


@pytest.mark.skipif(sys.platform == "win32", reason="Linux: gvfs and USB folders")
def test_notices_a_file_transfer_device(tmp_path):
    usb = tmp_path / "usb"
    (usb / "1-2").mkdir(parents=True)
    (usb / "1-2:1.0").mkdir()
    (usb / "1-2:1.0" / "bInterfaceClass").write_text("08\n")
    assert not device.mtp_usb_connected(str(usb))
    (usb / "1-3:1.0").mkdir()
    (usb / "1-3:1.0" / "bInterfaceClass").write_text("ff\n")
    (usb / "1-3:1.0" / "interface").write_text("MTP\n")
    assert device.mtp_usb_connected(str(usb))


def test_unselected_media_stays_until_delete_is_turned_on(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    media = root / "LuxTunes Media"
    run(conn, phone)
    stray = media / "Music" / "left behind.mp3"                     # e.g. from a lost record
    stray.write_bytes(b"x")
    nothing = dict(music_mode="selected", playlists=[], artists=[], genres=[], albums=[])
    kept = run(conn, phone, android_delete_unselected=False, **nothing)
    assert kept.removed == 0 and len(list(media.rglob("*.mp3"))) == 4
    removals = []
    cleaned = sync.sync(conn, phone, _record(conn, phone, **nothing),
                        confirm=lambda add, remove, why: removals.extend(why) or True)
    assert cleaned.removed == 4 and not list(media.rglob("*.mp3"))
    assert any(r.reason == "Not synced by LuxTunes" and r.name == "left behind.mp3"
               for r in removals)
    assert media.is_dir() and not (media / "Music").exists()        # empty folders go too


def _record(conn, phone, **change):
    record = settings.load_device(conn, phone.key, phone.name)
    for key, value in change.items():
        setattr(record.settings, key, value)
    return record


def test_nothing_outside_the_luxtunes_folder_is_ever_deleted(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    storage = tmp_path / "phone" / "Internal shared storage"
    root = storage / "LuxTunes"
    run(conn, phone)
    photo = storage / "DCIM" / "photo.jpg"
    photo.parent.mkdir()
    photo.write_bytes(b"photo")
    # A tampered record pointing outside, and a link out of the media folder.
    manifest = json.loads((root / ".luxtunes-sync.json").read_text(encoding="utf-8"))
    manifest["files"]["FFFF000000000001"] = {"path": "../DCIM/photo.jpg", "name": "x"}
    manifest["covers"].append("../DCIM/photo.jpg")
    manifest["playlists"].append("../DCIM/photo.jpg")
    (root / ".luxtunes-sync.json").write_text(json.dumps(manifest))
    (root / "LuxTunes Media" / "Music" / "link.jpg").symlink_to(photo)
    report = run(conn, phone)
    assert photo.read_bytes() == b"photo"
    assert any("not inside the LuxTunes folder" in p for p in report.problems)
    manifest = json.loads((root / ".luxtunes-sync.json").read_text(encoding="utf-8"))
    assert "FFFF000000000001" not in manifest["files"]                # the bad entry is dropped
    for bad in ("../DCIM/photo.jpg", str(photo), "LuxTunes Media/Music/link.jpg"):
        with pytest.raises(sync.OutsideFolder):
            sync.contained(root, bad)
    with pytest.raises(sync.OutsideFolder):
        sync.contained(storage, "DCIM/photo.jpg")                   # only a LuxTunes folder


def test_a_chosen_playlist_brings_its_songs_and_videos(tmp_path):
    conn = small_library(tmp_path)
    video = tmp_path / "film.mkv"                       # a phone plays it; an iPod couldn't
    video.write_bytes(b"video")
    conn.execute("INSERT INTO tracks (persistent_id, name, location, size, media_kind) "
                 "VALUES ('ABCDEF0000000099', 'Film', ?, 5, 'movie')", (str(video),))
    conn.commit()
    mix = conn.execute("SELECT id, persistent_id FROM playlists WHERE name = 'Mix'").fetchone()
    film = conn.execute("SELECT id FROM tracks WHERE name = 'Film'").fetchone()[0]
    library.add_to_playlist(conn, mix[0], [film])
    phone = fake_phone(tmp_path)
    root = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    # Only the playlist is chosen: no artists, albums or genres, no movies.
    report = run(conn, phone, music_mode="selected", playlists=[mix[1]], artists=[], albums=[],
                 genres=[], sync_movies=False)
    assert report.added == 3 and not report.problems, report.problems
    names = sorted(p.name for p in (root / "LuxTunes Media").rglob("*.*"))
    assert names == ["Film.mkv", "Rovers.mp3", "Westland.mp3"]
    playlist = (root / "Playlists" / "Mix.m3u8").read_text(encoding="utf-8")
    assert "Film.mkv" in playlist and "Caramel" not in playlist


def test_entire_library_and_only_the_ticked_playlists(tmp_path):
    conn = small_library(tmp_path)
    other = library.create_playlist(conn, "Other")
    library.add_to_playlist(conn, other, [1])
    mix = conn.execute("SELECT persistent_id FROM playlists WHERE name = 'Mix'").fetchone()[0]
    phone = fake_phone(tmp_path)
    root = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    report = run(conn, phone, music_mode="library_playlists", playlists=[mix], artists=[],
                 albums=[], genres=[])
    assert report.added == 3                                  # every song
    assert sorted(p.name for p in (root / "Playlists").glob("*.m3u8")) == ["Mix.m3u8"]


# ---- Format v2: smart rules out, playlists back --------------------------------------------

def _db(root):
    # (closed afterwards: Windows can't replace a file that is still open)
    return closing(sqlite3.connect(root / "library.db"))


def _changes(root, conn, playlists=(), tracks=(), library=None, added=None, edited=None,
             folders=None):
    lid = library if library is not None else sync.library_id(conn)
    data = {"version": 2, "library_id": lid, "tracks": list(tracks), "playlists": list(playlists)}
    if folders is not None:
        data["folders"] = list(folders)
    if added is not None:
        data["added_tracks"] = list(added)
    if edited is not None:
        data["edited_tracks"] = list(edited)
    (root / "changes.json").write_text(json.dumps(data))


def _pid(conn, name):
    return conn.execute("SELECT persistent_id FROM tracks WHERE name = ?", (name,)).fetchone()[0]


def _list(conn, name):
    row = conn.execute("SELECT id FROM playlists WHERE name = ?", (name,)).fetchone()
    if row is None:
        return None
    return [t["name"] for t in library.load_tracks(conn, playlist_id=row[0])]


def _phone_root(tmp_path):
    return tmp_path / "phone" / "Internal shared storage" / "LuxTunes"


def test_smart_rules_and_rule_columns_reach_the_phone_unchanged(tmp_path):
    from luxtunes.core import smart
    conn = small_library(tmp_path)
    mix = conn.execute("SELECT persistent_id FROM playlists WHERE name = 'Mix'").fetchone()[0]
    rules = smart.SmartPlaylist(smart.Info(), smart.Group(False, [
        smart.Rule(0x28, smart.IS, mix), smart.Rule(0x23, smart.GREATER, 0)]))
    smart_id = smart.create(conn, "In Mix", rules)
    stored = conn.execute("SELECT persistent_id, smart_info, smart_criteria FROM playlists "
                          "WHERE id = ?", (smart_id,)).fetchone()
    phone = fake_phone(tmp_path)
    run(conn, phone, music_mode="selected", playlists=[stored[0]], artists=["The 1987"],
        albums=[], genres=[])
    with _db(_phone_root(tmp_path)) as out:
        info, criteria = out.execute("SELECT smart_info, smart_criteria FROM playlists "
                                     "WHERE id = ?", (stored[0],)).fetchone()
        assert (info, criteria) == (stored[1], stored[2])                  # byte for byte
        columns = {r[1] for r in out.execute("PRAGMA table_info(tracks)")}
        assert {"bpm", "kind", "date_modified", "purchased"} <= columns
        # "Mix" isn't synced, but the rule needs its songs: sent for reference only.
        assert out.execute("SELECT name FROM reference_playlists").fetchall() == [("Mix",)]
        assert out.execute("SELECT COUNT(*) FROM reference_items").fetchone()[0] == 2
        assert out.execute("SELECT COUNT(*) FROM playlists WHERE name = 'Mix'").fetchone()[0] == 0


def test_playlists_made_changed_and_deleted_on_the_phone(tmp_path):
    from luxtunes.core import smart
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    other = smart.create(conn, "Loved", smart.SmartPlaylist(smart.Info(), smart.Group(False, [
        smart.Rule(0x19, smart.GREATER, 80)])))
    old = library.create_playlist(conn, "Old")
    library.add_to_playlist(conn, old, [1])
    pids = {r["name"]: r["persistent_id"] for r in library.load_playlists(conn)}
    choose = dict(music_mode="selected", playlists=[pids["Mix"], pids["Loved"], pids["Old"]],
                  artists=[], albums=[], genres=[])
    run(conn, phone, **choose)
    new_rules = smart.encode(smart.SmartPlaylist(smart.Info(), smart.Group(False, [
        smart.Rule(0x19, smart.GREATER, 40)])))
    import base64
    b64 = lambda b: base64.b64encode(b).decode()
    _changes(root, conn, playlists=[
        {"id": "9F8E7D6C5B4A3921", "action": "create", "name": "Road Trip", "is_smart": 0,
         "items": [_pid(conn, "Caramel"), _pid(conn, "Rovers"), "00FF00FF00FF00FF"]},
        {"id": pids["Mix"], "action": "update", "name": "Mix 2", "is_smart": 0,
         "items": [_pid(conn, "Rovers")]},
        {"id": pids["Loved"], "action": "update", "name": "Liked", "is_smart": 1,
         "smart_info": b64(new_rules[0]), "smart_criteria": b64(new_rules[1])},
        {"id": pids["Old"], "action": "delete"}],
        tracks=[{"id": _pid(conn, "Rovers"), "plays": 1}])
    asked = []
    record = settings.load_device(conn, phone.key, phone.name)
    for key, value in choose.items():
        setattr(record.settings, key, value)
    report = sync.sync(conn, phone, record, confirm_playlists=lambda names: asked.extend(names)
                       or True)
    assert asked == ["Old"] and _list(conn, "Old") is None
    assert _list(conn, "Road Trip") == ["Caramel", "Rovers"]            # unknown id ignored
    assert conn.execute("SELECT persistent_id FROM playlists WHERE name = 'Road Trip'"
                        ).fetchone()[0] == "9F8E7D6C5B4A3921"
    assert _list(conn, "Mix 2") == ["Rovers"]
    assert sorted(_list(conn, "Liked")) == ["Caramel", "Rovers", "Westland"]   # rated 60
    assert report.phone_playlists.created == ["Road Trip"]
    # The new playlist joined this phone's selection, so it went straight back.
    assert "9F8E7D6C5B4A3921" in settings.load_device(conn, phone.key).settings.playlists
    with _db(root) as out:
        assert out.execute("SELECT name FROM playlists WHERE id = '9F8E7D6C5B4A3921'"
                           ).fetchone() == ("Road Trip",)
    assert json.loads((root / "changes.json").read_text(encoding="utf-8")) == \
        {"version": 2, "tracks": [], "playlists": [], "radio_mixes": []}
    assert conn.execute("SELECT play_count FROM tracks WHERE name = 'Rovers'").fetchone()[0] == 1


def test_songs_the_phone_couldnt_see_stay_in_a_playlist_it_edited(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    mix = conn.execute("SELECT id, persistent_id FROM playlists WHERE name = 'Mix'").fetchone()
    (tmp_path / "1.mp3").unlink()                     # Caramel can't go to the phone
    library.add_to_playlist(conn, mix[0], [2])        # Mix: Westland, Rovers, Caramel
    run(conn, phone)
    _changes(root, conn, playlists=[{"id": mix[1], "action": "update", "name": "Mix",
                                     "is_smart": 0, "items": [_pid(conn, "Rovers")]}])
    run(conn, phone)
    assert _list(conn, "Mix") == ["Rovers", "Caramel"]   # Westland removed on the phone


def test_playlist_changes_need_the_same_library_and_a_yes_to_delete(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    mix = conn.execute("SELECT persistent_id FROM playlists WHERE name = 'Mix'").fetchone()[0]
    _changes(root, conn, library="FFFFFFFFFFFFFFFF",
             playlists=[{"id": mix, "action": "delete"}],
             tracks=[{"id": _pid(conn, "Rovers"), "plays": 2}])
    report = run(conn, phone)
    assert _list(conn, "Mix") is not None
    assert any("different LuxTunes library" in p for p in report.problems)
    assert conn.execute("SELECT play_count FROM tracks WHERE name = 'Rovers'").fetchone()[0] == 2
    # Same library, but you say no: kept, and it goes back to the phone.
    _changes(root, conn, playlists=[{"id": mix, "action": "delete"}])
    record = settings.load_device(conn, phone.key, phone.name)
    report = sync.sync(conn, phone, record, confirm_playlists=lambda names: False)
    assert _list(conn, "Mix") is not None and report.phone_playlists.kept == ["Mix"]
    assert (root / "Playlists" / "Mix.m3u8").exists()


def test_the_phone_cant_touch_what_it_wasnt_sent_or_send_nonsense(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    folder = library.create_folder(conn)
    folder_pid = conn.execute("SELECT persistent_id FROM playlists WHERE id = ?",
                              (folder,)).fetchone()[0]
    master = conn.execute("SELECT persistent_id FROM playlists WHERE is_master").fetchone()
    run(conn, phone)
    entries = [{"id": folder_pid, "action": "delete"},
               {"id": "nonsense", "action": "create", "name": "x"},
               {"id": "ABABABABABABABAB", "action": "create", "name": "Bad", "is_smart": 1,
                "smart_info": "!!!", "smart_criteria": "AAAA"}]
    if master:
        entries.append({"id": master[0], "action": "delete"})
    _changes(root, conn, playlists=entries)
    report = run(conn, phone)
    assert conn.execute("SELECT 1 FROM playlists WHERE id = ?", (folder,)).fetchone()
    assert _list(conn, "Bad") is None
    assert len(report.problems) >= 3


def test_version_1_files_still_work_and_new_plays_arent_lost(tmp_path):
    from luxtunes.core.android import changes
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    rovers = _pid(conn, "Rovers")
    (root / "changes.json").write_text(json.dumps(
        {"version": 1, "tracks": [{"id": rovers, "plays": 2}]}))
    run(conn, phone)
    assert conn.execute("SELECT play_count FROM tracks WHERE name = 'Rovers'").fetchone()[0] == 2
    assert json.loads((root / "changes.json").read_text(encoding="utf-8")) == \
        {"version": 2, "tracks": [], "playlists": [], "radio_mixes": []}
    # The phone wrote again between reading and emptying: only the new plays stay.
    merged = changes.PhoneChanges(text="old", raw_tracks=[{"id": rovers, "plays": 2}])
    later = json.dumps({"version": 2, "tracks": [{"id": rovers, "plays": 3}]})
    left = changes.emptied(merged, later)
    assert left["tracks"] == [{"id": rovers, "plays": 1, "skips": 0}]


def test_the_chosen_storage_is_found_again_by_kind(tmp_path):
    phone = device.Phone(str(tmp_path), "M", "X", "S",
                         {"Internal shared storage": "/a", "SD card": "/b"})
    assert phone.storage("SD card", "removable") == "/b"
    assert device.storage_kind("SD card") == "removable"
    assert device.storage_kind("Internal shared storage") == "internal"
    renamed = device.Phone(str(tmp_path), "M", "X", "S",
                           {"Internal shared storage": "/a", "SanDisk 64GB": "/c"})
    assert renamed.storage("SD card", "removable") == "/c"         # same kind, new name
    assert renamed.storage("", "") == "/a"                         # default: the phone's own
    no_card = device.Phone(str(tmp_path), "M", "X", "S", {"Internal shared storage": "/a"})
    assert no_card.storage("SD card", "removable") == "/a"


def test_a_missing_sd_card_stops_the_sync_instead_of_filling_the_phone(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)                          # no SD card in it
    with pytest.raises(OSError, match="SD card"):
        run(conn, phone, android_storage="SD card", android_storage_kind="removable")
    assert not (tmp_path / "phone" / "Internal shared storage" / "LuxTunes").exists()


def test_stopping_still_leaves_a_database_for_the_songs_copied(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    record = settings.load_device(conn, phone.key, phone.name)
    copies = []

    def progress(text, done, total):
        if text.startswith("Copying"):
            copies.append(text)
            return len(copies) < 2               # Stop pressed during the second song
        return True

    report = sync.sync(conn, phone, record, progress)
    assert report.cancelled and report.added == 1
    with _db(root) as out:
        assert out.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 1
    assert (root / "Playlists").is_dir()
    # A player on the phone gets a changes.json to fill in, even on a first sync.
    assert json.loads((root / "changes.json").read_text(encoding="utf-8")) == \
        {"version": 2, "tracks": [], "playlists": [], "radio_mixes": []}
    assert settings.load_device(conn, phone.key).last_sync is None    # not a finished sync


def test_saying_no_at_the_sync_question_still_updates_the_database(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    (root / "library.db").unlink()
    record = settings.load_device(conn, phone.key, phone.name)
    report = sync.sync(conn, phone, record, confirm=lambda *a: False)
    assert report.cancelled
    with _db(root) as out:
        assert out.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 3


ART = b"\xff\xd8\xff\xe0" + b"\x00" * 64           # stands in for a JPEG


def test_album_covers_arrive_with_their_songs_even_if_stopped(tmp_path):
    conn = small_library(tmp_path)
    tags.write_tags(str(tmp_path / "1.mp3"), {}, artworks=[ART])     # only Caramel has art
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    record = settings.load_device(conn, phone.key, phone.name)
    copied = []

    def progress(text, done, total):
        if text.startswith("Copying"):
            if any("Caramel" in c for c in copied):
                return False                         # Stop, right after Caramel's copy
            copied.append(text)
        return True

    sync.sync(conn, phone, record, progress)
    [cover] = (root / "LuxTunes Media").rglob("cover.jpg")
    assert cover.read_bytes() == ART                 # written with Caramel, before Stop
    # A full sync: the album gets the cover even though its first song has no art.
    run(conn, phone)
    [cover] = (root / "LuxTunes Media").rglob("cover.jpg")
    assert cover.read_bytes() == ART
    with _db(root) as out:
        assert {r[0] for r in out.execute("SELECT artwork FROM tracks")} == \
            {str(cover.relative_to(root))}


def test_an_album_without_artwork_isnt_searched_every_sync(tmp_path, monkeypatch):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    run(conn, phone)
    reads = []
    real = sync.artwork_reader.read_embedded_artwork
    monkeypatch.setattr(sync.artwork_reader, "read_embedded_artwork",
                        lambda path: reads.append(path) or real(path))
    run(conn, phone)
    assert reads == []                    # nothing new on the phone: no artwork looked for


def test_converted_copies_keep_their_details_and_artwork(tmp_path):
    import subprocess

    from luxtunes.core import convert
    ffmpeg = convert.ffmpeg_path()
    if ffmpeg is None:
        pytest.skip("needs FFmpeg")
    source = tmp_path / "song.mp3"
    source.write_bytes(FRAME * 200)
    tags.write_tags(str(source), {"name": "Rovers", "artist": "The 1987"}, artworks=[ART])
    target = str(tmp_path / "copy.m4a")
    result = subprocess.run(convert.ipod_audio_command(ffmpeg, str(source), target, 128),
                            capture_output=True)
    if result.returncode != 0:
        pytest.skip("FFmpeg couldn't convert the test file")
    sync._tag_converted(target, str(source), {"name": "Rovers", "artist": "The 1987",
                                              "album": "The 1987", "lyrics": "La la"})
    fields = tags.read_fields(target)
    assert (fields["name"], fields["artist"], fields["album"]) == \
        ("Rovers", "The 1987", "The 1987")
    assert fields["lyrics"] == "La la" and fields["artwork_count"] == 1


def test_a_stopped_copy_leaves_no_half_file_on_the_phone(tmp_path):
    import threading

    root = tmp_path / "LuxTunes"
    root.mkdir()
    big = tmp_path / "movie.mkv"
    big.write_bytes(b"x" * (2 * sync.CHUNK + 5))
    stop = threading.Event()
    stop.set()
    with pytest.raises(sync.SyncCancelled):
        sync._copy(str(big), root, "LuxTunes Media/Movies/movie.mkv", stop)
    assert not (root / "LuxTunes Media" / "Movies" / "movie.mkv").exists()
    sync._copy(str(big), root, "LuxTunes Media/Movies/movie.mkv", threading.Event())
    assert (root / "LuxTunes Media" / "Movies" / "movie.mkv").stat().st_size == big.stat().st_size


def test_the_record_is_saved_during_a_long_sync(tmp_path, monkeypatch):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    monkeypatch.setattr(sync, "SAVE_EVERY", 1)          # (100 in real use)
    seen = []
    real = sync._save_manifest
    monkeypatch.setattr(sync, "_save_manifest",
                        lambda root, manifest, conn: seen.append(len(manifest["files"]))
                        or real(root, manifest, conn))
    run(conn, phone)
    # Saved after each song while copying, so a sync that's cut off (LuxTunes
    # killed) still left a record of the songs already copied.
    assert seen[:3] == [1, 2, 3]


def test_folders_that_differ_only_in_case_become_one_on_the_phone(tmp_path):
    # Phone storage ignores case: "Paint The Skyline" can't be made next to
    # "Paint the Skyline" (input/output error), so the phone's spelling is used.
    conn = small_library(tmp_path)
    conn.execute("UPDATE tracks SET artist = 'the 1987' WHERE name = 'Caramel'")
    conn.commit()
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    report = run(conn, phone)
    assert report.added == 3 and not report.problems
    music = root / "LuxTunes Media" / "Music"
    assert len([p for p in music.iterdir() if p.is_dir()]) == 1
    # Fixing the spelling later moves nothing out from under the phone either.
    conn.execute("UPDATE tracks SET artist = 'THE 1987'")
    conn.commit()
    for i in range(3):
        import os
        os.utime(tmp_path / f"{i}.mp3", ns=(1, 1))      # tags rewritten after the edit
    report = run(conn, phone)
    assert report.added == 3 and not report.problems
    assert len(list(music.rglob("*.mp3"))) == 3
    assert len([p for p in music.iterdir() if p.is_dir()]) == 1


def test_a_failed_recopy_keeps_the_old_copy(tmp_path, monkeypatch):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    conn.execute("UPDATE tracks SET album = 'Renamed'")
    conn.commit()
    import os
    for i in range(3):
        os.utime(tmp_path / f"{i}.mp3", ns=(2, 2))

    real_copy = sync._copy

    def broken(source, root_, relative, stop=None, *more):
        if str(relative).startswith("LuxTunes Media"):
            raise OSError(5, "Input/output error")      # as the phone said for those songs
        return real_copy(source, root_, relative, stop, *more)

    monkeypatch.setattr(sync, "_copy", broken)
    report = run(conn, phone)
    assert len(report.problems) == 3
    assert len(list((root / "LuxTunes Media").rglob("*.mp3"))) == 3      # old copies stay


def test_finishing_a_sync_doesnt_ask_the_phone_about_every_cover(tmp_path, monkeypatch):
    # Asking the phone whether each album's cover is there takes a second or more
    # per album over USB, so it is not asked for every album.
    import pathlib
    conn = small_library(tmp_path)
    tags.write_tags(str(tmp_path / "0.mp3"), {}, artworks=[ART])
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    assert list((root / "LuxTunes Media").rglob("cover.jpg"))
    asked = []
    real_exists = pathlib.Path.exists
    monkeypatch.setattr(pathlib.Path, "exists",
                        lambda self, *a, **k: asked.append(str(self)) or real_exists(self, *a, **k))
    written = []
    real_write = sync._write
    monkeypatch.setattr(sync, "_write", lambda root_, relative, data:
                        written.append(str(relative)) or real_write(root_, relative, data))
    run(conn, phone)
    assert not [a for a in asked if a.endswith(("cover.jpg", "cover.png"))]
    assert not [w for w in written if w.startswith(("Playlists/", "LuxTunes Media/"))]  # unchanged


def test_leftovers_the_phone_wont_remove_are_one_clear_message(tmp_path, monkeypatch):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    ghosts = root / "LuxTunes Media" / "Music" / "Ghost"
    ghosts.mkdir()
    for n in range(7):
        (ghosts / f"{n:02d} Song.mp3").write_bytes(b"")
    real_delete = sync._delete

    def refuse(root_, relative):
        if "Ghost" in str(relative):
            raise OSError(5, "Input/output error")
        return real_delete(root_, relative)

    monkeypatch.setattr(sync, "_delete", refuse)
    report = run(conn, phone)
    [problem] = report.problems
    assert problem.startswith("7 leftover files") and "restart it" in problem


def test_the_equalizer_goes_to_the_phone(tmp_path):
    from luxtunes.core import equalizer

    conn = small_library(tmp_path)
    settings = equalizer.Settings(on=True, preset="Rock")
    settings.make_preset("Car")
    equalizer.save(conn, settings)
    library.update_track_fields(conn, 1, {"equalizer": "Jazz"})
    root = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    run(conn, fake_phone(tmp_path))
    with closing(sqlite3.connect(root / "library.db")) as out:
        info = dict(out.execute("SELECT key, value FROM info"))
        assert info["equalizer_on"] == "1" and info["equalizer_preset"] == "Car"
        assert dict(out.execute("SELECT name, equalizer FROM tracks"))["Rovers"] == "Jazz"
        rock = out.execute("SELECT * FROM equalizer_presets WHERE name = 'Rock'").fetchone()
        assert rock[2:] == (0.0, 5.0, 4.0, 3.0, 1.5, -0.5, -1.0, 0.5, 2.5, 3.5, 4.5)
        names = [r[0] for r in out.execute(
            "SELECT name FROM equalizer_presets WHERE position IS NOT NULL ORDER BY position")]
        assert names == settings.names()
        assert out.execute("SELECT COUNT(*) FROM equalizer_presets WHERE name = 'Manual' "
                           "AND position IS NULL").fetchone()[0] == 1


def test_the_phones_equalizer_comes_back(tmp_path):
    from luxtunes.core import equalizer
    from luxtunes.core.android import changes as phone_changes

    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    run(conn, phone)
    with closing(sqlite3.connect(root / "library.db")) as out:
        assert dict(out.execute("SELECT key, value FROM info"))["equalizer_from_phone"] == "1"
    library.update_track_fields(conn, 1, {"equalizer": "Rock"})
    lid = sync.library_id(conn)
    car = {"name": "Car", "preamp": -2.0, "bands": [3.0] * 10}
    jazz = {"name": "Jazz", "preamp": 0.0, "bands": [1.0] * 10}
    (root / "changes.json").write_text(json.dumps({
        "version": 2, "library_id": lid, "tracks": [], "playlists": [],
        "equalizer": {"on": True, "preset": "Car", "presets": [jazz, car],
                      "manual": {"preamp": 1.0, "bands": [0.5] * 10}}}))
    report = run(conn, phone)
    assert report.equalizer_from_phone and not report.problems, report.problems
    settings = equalizer.load(conn)
    assert settings.on and settings.preset == "Car" and settings.names() == ["Jazz", "Car"]
    assert settings.manual.preamp == 1.0
    assert library.load_track(conn, 1)["equalizer"] is None      # Rock is gone from the list
    left = json.loads((root / "changes.json").read_text(encoding="utf-8"))
    assert "equalizer" not in left                                 # delivered
    with closing(sqlite3.connect(root / "library.db")) as out:
        names = [r[0] for r in out.execute("SELECT name FROM equalizer_presets "
                                           "WHERE position IS NOT NULL ORDER BY position")]
        assert names == ["Jazz", "Car"]

    # Something unreadable is reported and changes nothing.
    problems = []
    assert phone_changes._equalizer({"presets": [{"name": "Manual", "bands": [0] * 10}]},
                                    problems) is None and problems


# ---- Songs added on the phone ---------------------------------------------------------------

NEW_ID = "1A2B3C4D5E6F7081"
NEW_PATH = "LuxTunes Media/Music/Phone Band/Pocket Album/07 Found It.mp3"


def _song_on_phone(root, path=NEW_PATH, title="Found It"):
    """A song file a player on the phone copied into the LuxTunes folder."""
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(FRAME * 80)
    tags.write_tags(str(target), {"name": title, "artist": "Phone Band",
                                  "album": "Pocket Album", "track_number": 7})
    return target


def _added(**change):
    return {"id": NEW_ID, "path": NEW_PATH, "media_kind": "music", "name": "Found It (phone)",
            "artist": "Phone Band", "album": "Pocket Album", "genre": "Indie",
            "date_added": "2026-10-22T18:04:11Z", **change}


def test_songs_added_on_the_phone_come_into_the_library(tmp_path):
    from luxtunes.core import organize
    conn = small_library(tmp_path)
    organize.set_media_folder(conn, tmp_path / "Media")
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    on_phone = _song_on_phone(root)
    _changes(root, conn, added=[_added()], tracks=[{"id": NEW_ID, "plays": 2}],
             playlists=[{"id": "9F8E7D6C5B4A3921", "action": "create", "name": "New Finds",
                         "is_smart": 0, "items": [NEW_ID]}])
    asked = []
    record = settings.load_device(conn, phone.key, phone.name)
    report = sync.sync(conn, phone, record,
                       confirm=lambda adding, removing, removals: asked.append(removals) or True)
    assert not report.problems, report.problems
    song = conn.execute("SELECT * FROM tracks WHERE persistent_id = ?", (NEW_ID,)).fetchone()
    # LuxTunes' own reading of the file wins; the phone's details fill the gaps.
    assert (song["name"], song["artist"], song["genre"]) == ("Found It", "Phone Band", "Indie")
    assert song["date_added"] == "2026-10-22T18:04:11Z" and song["play_count"] == 2
    assert str(tmp_path / "Media") in song["location"] and on_phone.exists()
    assert report.imported == [song["id"]] and _list(conn, "New Finds") == ["Found It"]
    # Not offered for removal, not copied again, and in the phone's database.
    assert asked == [[]] and (report.added, report.removed) == (0, 0)
    assert sync.read_manifest(root)["files"][NEW_ID]["path"] == NEW_PATH
    with _db(root) as out:
        assert out.execute("SELECT path FROM tracks WHERE id = ?", (NEW_ID,)).fetchone() == \
            (NEW_PATH,)
        assert out.execute("SELECT value FROM info WHERE key = 'phone_imports'").fetchone() == \
            ("1",)
    assert "added_tracks" not in json.loads((root / "changes.json").read_text(encoding="utf-8"))
    again = run(conn, phone)
    assert (again.added, again.removed, again.imported) == (0, 0, [])
    assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 4


def test_songs_added_on_the_phone_stay_on_it_with_selected_items(tmp_path):
    from luxtunes.core import organize
    conn = small_library(tmp_path)
    organize.set_media_folder(conn, tmp_path / "Media")
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    nothing = dict(music_mode="selected", playlists=[], artists=["The 1987"], albums=[],
                   genres=[])
    run(conn, phone, **nothing)
    _song_on_phone(root)
    _changes(root, conn, added=[_added()])
    report = run(conn, phone, **nothing)
    assert report.removed == 0 and (root / NEW_PATH).exists()
    assert settings.load_device(conn, phone.key).settings.phone_songs == [NEW_ID]
    record = settings.load_device(conn, phone.key)
    report = sync.sync(conn, phone, record)
    assert report.removed == 0 and (root / NEW_PATH).exists()


def test_songs_added_on_the_phone_that_cant_be_used(tmp_path):
    from luxtunes.core import organize
    conn = small_library(tmp_path)
    organize.set_media_folder(conn, tmp_path / "Media")
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    _song_on_phone(root)
    taken = _pid(conn, "Rovers")
    _changes(root, conn, added=[
        _added(id=taken),                                         # id already used here
        _added(id="00000000000000AA", path="LuxTunes Media/../../escape.mp3"),
        _added(id="00000000000000BB", path="LuxTunes Media/Music/Gone/Gone/1 Gone.mp3"),
    ])
    report = run(conn, phone)
    assert report.imported == []
    assert any("already used by “Rovers”" in p for p in report.problems)
    assert any("not understood" in p for p in report.problems)
    assert len(report.problems) == 2                              # a deleted file: just skipped
    assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 3


def test_songs_added_on_the_phone_for_another_library_are_left(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    _song_on_phone(root)
    _changes(root, conn, added=[_added()], library="FFFFFFFFFFFFFFFF")
    report = run(conn, phone)
    assert report.imported == [] and any("different LuxTunes library" in p
                                         for p in report.problems)


def test_songs_the_phone_adds_while_syncing_wait_for_the_next_sync():
    from luxtunes.core.android import changes
    first = _added()
    merged = changes.PhoneChanges(text="old", added=[changes._added(first, [])])
    later = json.dumps({"version": 2, "added_tracks": [first, _added(id="00000000000000CC")]})
    left = changes.emptied(merged, later)
    assert [a["id"] for a in left["added_tracks"]] == ["00000000000000CC"]
    problems = []
    assert changes._added({"id": NEW_ID, "path": "Music/x.mp3"}, problems) is None
    assert changes._added({"id": NEW_ID, "path": None}, problems) is None
    assert changes._added(_added(year="1999", track_number=-1), problems).details.get("year") \
        is None
    assert len(problems) == 2


# ---- Song details edited on the phone --------------------------------------------------------

def test_details_edited_on_the_phone_are_saved_like_get_info(tmp_path):
    from luxtunes.core import organize
    conn = small_library(tmp_path)
    organize.set_media_folder(conn, tmp_path / "Media")
    conn.execute("UPDATE tracks SET sort_album = 'Old Sort', year = 2013, track_number = 4 "
                 "WHERE name = 'Rovers'")
    conn.commit()
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    _song_on_phone(root)
    rovers = _pid(conn, "Rovers")
    _changes(root, conn, added=[_added()], edited=[
        {"id": rovers, "album": "Blue (Remastered)", "year": 1971, "track_number": 0,
         "comments": "", "compilation": 1},
        {"id": NEW_ID, "genre": "Folk"},                          # added, then edited
        {"id": _pid(conn, "Caramel"), "year": "soon", "name": "", "artist": "Someone"},
        {"id": "00000000000000DD", "album": "Nowhere"}])
    report = run(conn, phone)
    song = conn.execute("SELECT * FROM tracks WHERE name = 'Rovers'").fetchone()
    assert (song["album"], song["year"], song["track_number"], song["compilation"]) == \
        ("Blue (Remastered)", 1971, None, 1)
    assert song["sort_album"] is None and song["tags_dirty"] == 1
    assert {"album", "year"} <= set(json.loads(song["dirty_fields"]))
    assert conn.execute("SELECT genre FROM tracks WHERE persistent_id = ?",
                        (NEW_ID,)).fetchone()[0] == "Folk"
    caramel = conn.execute("SELECT name, artist, year FROM tracks WHERE persistent_id = ?",
                             (_pid(conn, "Caramel"),)).fetchone()
    assert tuple(caramel) == ("Caramel", "Someone", None)    # the bad values were skipped
    assert len(report.edited) == 3 and len(report.problems) == 3, report.problems
    assert any("is not in your library" in p for p in report.problems)
    with _db(root) as out:
        assert out.execute("SELECT album FROM tracks WHERE id = ?", (rovers,)).fetchone() == \
            ("Blue (Remastered)",)
        assert out.execute("SELECT value FROM info WHERE key = 'phone_edits'").fetchone() == ("1",)
    assert "edited_tracks" not in json.loads((root / "changes.json").read_text(encoding="utf-8"))


def test_details_edited_on_the_phone_for_another_library_are_left(tmp_path):
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    _changes(root, conn, edited=[{"id": _pid(conn, "Rovers"), "album": "Elsewhere"}],
             library="FFFFFFFFFFFFFFFF")
    report = run(conn, phone)
    assert report.edited == [] and any("different LuxTunes library" in p for p in report.problems)
    assert conn.execute("SELECT album FROM tracks WHERE name = 'Rovers'").fetchone()[0] == \
        "The 1987"


def test_edits_the_phone_makes_while_syncing_wait_for_the_next_sync():
    from luxtunes.core.android import changes
    first = {"id": NEW_ID, "album": "A"}
    merged = changes.PhoneChanges(text="old", edited=[changes._edited(first, [])])
    later = json.dumps({"version": 2, "edited_tracks": [
        first, {"id": "00000000000000CC", "year": 1999}]})
    assert changes.emptied(merged, later)["edited_tracks"] == [{"id": "00000000000000CC",
                                                                "year": 1999}]
    changed = json.dumps({"version": 2, "edited_tracks": [{"id": NEW_ID, "album": "B"}]})
    assert changes.emptied(merged, changed)["edited_tracks"] == [{"id": NEW_ID, "album": "B"}]


def test_a_songs_equalizer_preset_set_on_the_phone(tmp_path):
    from luxtunes.core import equalizer
    conn = small_library(tmp_path)
    conn.execute("UPDATE tracks SET equalizer = 'Rock' WHERE name = 'Caramel'")
    conn.commit()
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    assert equalizer.load(conn).find("jazz") is not None          # a built-in preset
    rovers, caramel = _pid(conn, "Rovers"), _pid(conn, "Caramel")
    _changes(root, conn, edited=[{"id": rovers, "equalizer": "JAZZ"},
                                 {"id": caramel, "equalizer": ""}])
    report = run(conn, phone)
    eq = dict(conn.execute("SELECT name, equalizer FROM tracks").fetchall())
    assert eq["Rovers"] == "Jazz" and eq["Caramel"] is None    # LuxTunes' spelling; cleared
    assert not report.problems, report.problems
    with _db(root) as out:
        assert out.execute("SELECT equalizer FROM tracks WHERE id = ?", (rovers,)).fetchone() == \
            ("Jazz",)
    _changes(root, conn, edited=[{"id": rovers, "equalizer": "Deleted Meanwhile"},
                                 {"id": caramel, "equalizer": 3}])
    report = run(conn, phone)
    assert conn.execute("SELECT equalizer FROM tracks WHERE name = 'Rovers'").fetchone()[0] is None
    assert len(report.problems) == 1                              # 3 isn't a name
    assert "edited_tracks" not in json.loads((root / "changes.json").read_text(encoding="utf-8"))


PNG_ART = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64        # stands in for a PNG


def test_an_album_with_two_pictures_gets_a_cover_for_each(tmp_path, monkeypatch):
    # Like a standard edition's songs and the deluxe edition's extra ones, each
    # with its own cover: every song shows its own picture on the phone.
    conn = small_library(tmp_path)
    tags.write_tags(str(tmp_path / "0.mp3"), {}, artworks=[ART])         # Rovers: A
    tags.write_tags(str(tmp_path / "1.mp3"), {}, artworks=[ART])         # Caramel: A
    tags.write_tags(str(tmp_path / "2.mp3"), {}, artworks=[PNG_ART])     # Westland: B
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    [first] = (root / "LuxTunes Media").rglob("cover.jpg")
    [second] = (root / "LuxTunes Media").rglob("cover-2.png")
    assert first.read_bytes() == ART and second.read_bytes() == PNG_ART

    def artwork():
        with _db(root) as out:
            return dict(out.execute("SELECT t.id, t.artwork FROM tracks t"))
    covers = artwork()
    assert covers["ABCDEF0000000000"] == covers["ABCDEF0000000001"] == str(first.relative_to(root))
    assert covers["ABCDEF0000000002"] == str(second.relative_to(root))
    manifest = json.loads((root / ".luxtunes-sync.json").read_text(encoding="utf-8"))
    assert sorted(manifest["covers"]) == sorted([str(first.relative_to(root)),
                                                 str(second.relative_to(root))])

    # Nothing changed: no artwork is read again and no cover is written again.
    reads, written = [], []
    real_read = sync.artwork_reader.read_embedded_artwork
    monkeypatch.setattr(sync.artwork_reader, "read_embedded_artwork",
                        lambda path: reads.append(path) or real_read(path))
    real_write = sync._write
    monkeypatch.setattr(sync, "_write", lambda root_, relative, data:
                        written.append(str(relative)) or real_write(root_, relative, data))
    run(conn, phone)
    assert reads == [] and not [w for w in written if "/cover" in w]
    assert artwork() == covers
    monkeypatch.undo()

    # Westland gets picture A too: cover-2 goes, and every song shows cover.jpg.
    tags.write_tags(str(tmp_path / "2.mp3"), {}, artworks=[ART])
    run(conn, phone)
    assert not list((root / "LuxTunes Media").rglob("cover-2.*"))
    assert set(artwork().values()) == {str(first.relative_to(root))}

    # A song without artwork shows the album's cover.jpg.
    tags.write_tags(str(tmp_path / "0.mp3"), {}, artworks=[])
    run(conn, phone)
    assert artwork()["ABCDEF0000000000"] == str(first.relative_to(root))


def test_an_album_with_one_picture_still_has_just_cover_jpg(tmp_path):
    conn = small_library(tmp_path)
    for i in range(3):
        tags.write_tags(str(tmp_path / f"{i}.mp3"), {}, artworks=[ART])
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    found = sorted(p.name for p in (root / "LuxTunes Media").rglob("cover*"))
    assert found == ["cover.jpg"]


def test_updating_luxtunes_doesnt_rewrite_every_cover(tmp_path, monkeypatch):
    # The record from before LuxTunes remembered each cover's picture has only
    # "covers" (and "no_cover"). The first sync after updating must keep those
    # covers, not write every album's cover to the phone again (over an hour).
    conn = small_library(tmp_path)
    for i in range(3):
        tags.write_tags(str(tmp_path / f"{i}.mp3"), {}, artworks=[ART])
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    record = root / ".luxtunes-sync.json"
    manifest = json.loads(record.read_text(encoding="utf-8"))
    for key in ("art", "cover_hashes"):
        manifest.pop(key)
    manifest["no_cover"] = []
    record.write_text(json.dumps(manifest))
    written = []
    real_write = sync._write
    monkeypatch.setattr(sync, "_write", lambda root_, relative, data:
                        written.append(str(relative)) or real_write(root_, relative, data))
    run(conn, phone)
    assert not [w for w in written if "/cover" in w]
    [cover] = (root / "LuxTunes Media").rglob("cover.jpg")
    with _db(root) as out:
        assert {r[0] for r in out.execute("SELECT artwork FROM tracks")} == \
            {str(cover.relative_to(root))}
    # ...and from then on, nothing is read either.
    reads = []
    real_read = sync.artwork_reader.read_embedded_artwork
    monkeypatch.setattr(sync.artwork_reader, "read_embedded_artwork",
                        lambda path: reads.append(path) or real_read(path))
    run(conn, phone)
    assert reads == [] and not [w for w in written if "/cover" in w]


# ---- Stopping, and a phone that stops answering ------------------------------------------

STUCK_HELPER = r"""
import json, sys, time
for line in sys.stdin:
    request = json.loads(line)
    sys.stdout.write(json.dumps({"wrote": 1}) + "\n"); sys.stdout.flush()
    sys.stdout.write(json.dumps({"closing": True}) + "\n"); sys.stdout.flush()
    time.sleep(3600)            # like a phone that never finishes taking the file
"""


def test_stop_ends_a_copy_the_phone_is_stuck_on(tmp_path, monkeypatch):
    import threading
    import time

    from luxtunes.core.android import copier
    monkeypatch.setattr(copier, "HELPER", STUCK_HELPER)
    source = tmp_path / "book.m4b"
    source.write_bytes(b"x" * 1000)
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    started = time.monotonic()
    c = copier.Copier()
    with pytest.raises(copier.CopyStopped):
        c.copy(str(source), str(tmp_path / "out.m4b"), 1000, stop)
    assert time.monotonic() - started < 5          # not "after the current song"
    c.close()


def test_a_phone_that_never_finishes_a_file_is_given_up_on(tmp_path, monkeypatch):
    from luxtunes.core.android import copier
    monkeypatch.setattr(copier, "HELPER", STUCK_HELPER)
    monkeypatch.setattr(copier, "STALL", 1)
    source = tmp_path / "book.m4b"
    source.write_bytes(b"x" * 1000)
    c = copier.Copier()
    with pytest.raises(copier.PhoneStalled):
        c.copy(str(source), str(tmp_path / "out.m4b"), 1000)
    # The next file gets a fresh helper.
    monkeypatch.undo()
    c.copy(str(source), str(tmp_path / "out2.m4b"), 1000)
    assert (tmp_path / "out2.m4b").read_bytes() == b"x" * 1000
    c.close()


def test_a_stalled_phone_stops_the_sync_cleanly(tmp_path, monkeypatch):
    from luxtunes.core.android import copier
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    calls = []
    real = copier.Copier.copy

    def stalls_on_the_second(self, source, target, size, stop=None, progress=None):
        calls.append(target)
        if len(calls) == 2:
            raise copier.PhoneStalled("the phone stopped taking data after 0 of 0 MB")
        return real(self, source, target, size, stop, progress)
    monkeypatch.setattr(copier.Copier, "copy", stalls_on_the_second)
    report = run(conn, phone)
    assert report.cancelled and len(calls) == 2 and report.added == 1
    assert any("stopped" in p and "Sync Logs" in p for p in report.problems)
    manifest = json.loads((root / ".luxtunes-sync.json").read_text(encoding="utf-8"))
    assert len(manifest["files"]) == 1                 # what got there is remembered
    monkeypatch.undo()
    report = run(conn, phone)                          # and the next sync finishes the job
    assert not report.cancelled and report.added == 2


def test_stop_during_album_covers_picks_up_next_time(tmp_path, monkeypatch):
    conn = small_library(tmp_path)
    for i in range(3):
        tags.write_tags(str(tmp_path / f"{i}.mp3"), {}, artworks=[ART])
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    record = settings.load_device(conn, phone.key, phone.name)
    stop = __import__("threading").Event()

    def progress(text, done, total):
        if text.startswith("Checking album covers"):
            stop.set()                                  # Stop pressed during the covers
        return not stop.is_set()
    monkeypatch.setattr(sync, "_add_cover", lambda *a, **k: None)   # no cover during copying
    report = sync.sync(conn, phone, record, progress, stop=stop)
    assert report.cancelled and report.added == 3
    with _db(root) as out:                              # the phone's library is still written
        assert out.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 3
    monkeypatch.undo()
    run(conn, phone)                                    # carries on: the cover arrives
    assert len(list((root / "LuxTunes Media").rglob("cover.jpg"))) == 1


def test_stop_while_removing_keeps_a_true_record(tmp_path):
    import threading
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    conn.execute("DELETE FROM tracks")
    conn.commit()
    record = settings.load_device(conn, phone.key, phone.name)
    stop = threading.Event()
    seen = []

    def progress(text, done, total):
        if text.startswith("Removing"):
            seen.append(done)
            if done == 1:
                stop.set()
        return not stop.is_set()
    report = sync.sync(conn, phone, record, progress, stop=stop)
    assert report.cancelled and report.removed == 1
    manifest = json.loads((root / ".luxtunes-sync.json").read_text(encoding="utf-8"))
    assert len(manifest["files"]) == 2                  # the two still there
    report = run(conn, phone)
    assert report.removed == 2 and not list((root / "LuxTunes Media").rglob("*.mp3"))


def test_each_sync_writes_a_log(tmp_path):
    import logging

    from luxtunes.core import sync_log
    folder = tmp_path / "Sync logs"
    with sync_log.SyncLog(folder, "Pixel 7") as path:
        logging.getLogger("luxtunes.core.android.sync").debug("copying a song")
    text = path.read_text(encoding="utf-8")
    assert "Pixel 7" in text and "copying a song" in text and "ended" in text
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    for i in range(sync_log.KEEP + 5):
        (folder / f"old {i}.log").write_text("x")
    with sync_log.SyncLog(folder, "Pixel 7"):
        pass
    assert len(list(folder.glob("*.log"))) == sync_log.KEEP
    with sync_log.SyncLog(folder, "Old iPod", "song check") as path:
        pass
    assert path.name.endswith(" Old iPod (song check).log")
    assert "song check of “Old iPod” started" in path.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="runs a shell script")
def test_the_packaged_app_runs_the_copy_helper_itself(tmp_path, monkeypatch):
    """In the AppImage, sys.executable is LuxTunes, not Python: the helper is
    LuxTunes started with HELPER_FLAG (0.9.3 started it with Python's -I -c,
    which just opened another LuxTunes, so every copy failed)."""
    import os
    import sys
    from pathlib import Path

    import luxtunes
    from luxtunes.core.android import copier

    src = Path(luxtunes.__file__).resolve().parents[1]
    app = tmp_path / "luxtunes"                     # stands in for the packaged LuxTunes
    app.write_text(f'#!/bin/sh\nexec "{sys.executable}" -c "import sys; sys.path.insert(0, '
                   f"'{src}'); from luxtunes.__main__ import main; sys.exit(main(sys.argv[1:]))\" "
                   '"$@"\n')
    os.chmod(app, 0o755)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app))
    assert copier.helper_command() == [str(app), copier.HELPER_FLAG]
    source = tmp_path / "book.m4b"
    source.write_bytes(b"x" * 300_000)
    c = copier.Copier()
    c.copy(str(source), str(tmp_path / "out.m4b"), 300_000)
    c.close()
    assert (tmp_path / "out.m4b").read_bytes() == source.read_bytes()


def test_a_helper_that_fails_says_why(tmp_path, monkeypatch):
    from luxtunes.core.android import copier
    monkeypatch.setattr(copier, "HELPER", "import sys\nsys.stderr.write('no module named boom\\n')\n"
                                          "sys.exit(3)\n")
    source = tmp_path / "a.mp3"
    source.write_bytes(b"x" * 10)
    c = copier.Copier()
    with pytest.raises(OSError) as error:
        c.copy(str(source), str(tmp_path / "out.mp3"), 10)
    c.close()
    assert "ended unexpectedly" in str(error.value)
    assert "exit code 3" in str(error.value) and "no module named boom" in str(error.value)


def test_a_library_database_that_cant_be_copied_is_a_problem_not_a_crash(tmp_path, monkeypatch):
    from luxtunes.core.android import copier
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)

    def broken(self, source, target, size, stop=None, progress=None):
        raise OSError("the copying helper ended unexpectedly (exit code 2)")
    monkeypatch.setattr(copier.Copier, "copy", broken)
    report = run(conn, phone)                       # no exception
    assert any("library database could not be written" in p for p in report.problems)
    assert any("could not copy" in p.lower() or "ended unexpectedly" in p for p in report.problems)


def test_a_dropped_connection_stops_the_sync_at_once(tmp_path, monkeypatch):
    """Input/output error from the desktop's MTP layer means the phone (or the
    cable) dropped the connection: the sync stops there instead of trying the
    covers, playlists and database for minutes (as on a phone at USB 1.1 speed)."""
    import errno

    from luxtunes.core.android import copier
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    calls = []

    def drops(self, source, target, size, stop=None, progress=None):
        calls.append(target)
        raise OSError(errno.EIO, "Input/output error")
    monkeypatch.setattr(copier.Copier, "copy", drops)
    monkeypatch.setattr(sync, "phone_answers", lambda root, seconds=15: False)
    report = run(conn, phone)
    assert len(calls) == 1 and report.cancelled
    assert any("connection to the phone was lost" in p for p in report.problems)


def test_a_record_that_cant_be_saved_at_the_end_is_a_problem_not_a_crash(tmp_path, monkeypatch):
    import errno
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)

    def fails(*args, **kwargs):
        raise OSError(errno.EIO, "Input/output error")
    monkeypatch.setattr(sync, "_save_manifest", fails)
    report = run(conn, phone)                       # no exception
    assert any("sync record could not be saved" in p for p in report.problems)


def card_phone(tmp_path):
    folder = tmp_path / "phone"
    for name in ("Internal shared storage", "SD card"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    return device.Phone(str(folder), "Google", "Pixel 7", "SERIAL1",
                        {name: str(folder / name) for name in ("Internal shared storage", "SD card")})


def test_a_failing_sd_card_is_named_as_such(tmp_path, monkeypatch):
    import errno

    from luxtunes.core.android import copier
    conn = small_library(tmp_path)
    phone = card_phone(tmp_path)

    def fails(self, source, target, size, stop=None, progress=None):
        raise OSError(errno.EIO, "Input/output error")
    monkeypatch.setattr(copier.Copier, "copy", fails)
    # Each song fails but the phone still answers: the advice comes once.
    report = run(conn, phone, android_storage="SD card", android_storage_kind="removable")
    assert sum(p == sync.CARD_ADVICE for p in report.problems) == 1
    assert len(report.problems) == 5          # 3 songs, the advice, the library database
    # The card stops answering altogether: the sync stops, and says it's the card.
    monkeypatch.setattr(sync, "phone_answers", lambda root, seconds=15: False)
    report = run(conn, phone, android_storage="SD card", android_storage_kind="removable")
    assert report.cancelled
    assert any("SD card stopped accepting data" in p and "counterfeit" in p for p in report.problems)
    # On the phone's own storage, nothing about cards.
    report = run(conn, phone, android_storage="Internal shared storage",
                 android_storage_kind="internal")
    assert not any("SD card" in p for p in report.problems)


def test_library_renamed_on_the_phone(tmp_path):
    from luxtunes.core import library as lib
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    before = lib.library_name(conn)
    asked = []

    def send(name, library=None):
        lid = library if library is not None else sync.library_id(conn)
        (root / "changes.json").write_text(json.dumps(
            {"version": 2, "library_id": lid, "tracks": [], "playlists": [], "library_name": name}))

    def sync_answering(answer):
        record = settings.load_device(conn, phone.key, phone.name)
        return sync.sync(conn, phone, record,
                         confirm_rename=lambda current, new: asked.append((current, new)) or answer)

    def info(key):
        with _db(root) as out:
            row = out.execute("SELECT value FROM info WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    # Another library's rename is ignored, without asking.
    send("Somebody Else", library="0000000000000000")
    report = sync_answering(True)
    assert lib.library_name(conn) == before and report.library_renamed is None and asked == []
    # You're asked; no keeps this computer's name, and the phone is told so.
    send("Paper Tales")
    report = sync_answering(False)
    assert asked == [(before, "Paper Tales")] and lib.library_name(conn) == before
    assert info("library_name") == before and info("library_name_declined") == "Paper Tales"
    # The phone (an older app) sends the same name again: not asked again.
    send("Paper Tales")
    sync_answering(True)
    assert len(asked) == 1 and lib.library_name(conn) == before
    # A new name (spaces tidied), file with nothing else: asked, yes renames, and the
    # phone's next library.db carries it (and no longer a turned-down name).
    send("  Lantern   Valley ")
    report = sync_answering(True)
    assert asked[-1] == (before, "Lantern Valley")
    assert lib.library_name(conn) == "Lantern Valley" and report.library_renamed == "Lantern Valley"
    assert info("library_name") == "Lantern Valley" and info("library_name_declined") is None
    assert "library_name" not in json.loads((root / "changes.json").read_text(encoding="utf-8"))
    # The same name again changes nothing, and isn't asked.
    send("Lantern Valley")
    report = sync_answering(True)
    assert report.library_renamed is None and len(asked) == 2
    # Without anyone to ask, the name here stays.
    send("Harbor Lights")
    report = run(conn, phone)
    assert lib.library_name(conn) == "Lantern Valley" and report.library_renamed is None


def test_a_rename_made_while_the_file_was_read_stays_for_next_time():
    from luxtunes.core.android import changes
    merged = changes.PhoneChanges(text='{"library_name": "Harbor Lights"}',
                                  library_name="Harbor Lights")
    later = json.dumps({"version": 2, "tracks": [], "playlists": [], "library_name": "The Quay"})
    assert changes.emptied(merged, later)["library_name"] == "The Quay"
    same = json.dumps({"version": 2, "tracks": [], "playlists": [], "library_name": "Harbor Lights",
                       "extra": 1})
    assert "library_name" not in changes.emptied(merged, same)


def test_the_same_songs_from_another_library_stay_on_the_phone(tmp_path):
    """A phone synced from another computer's library with the same files: the
    songs are known by other ids here, but they are the same songs, so they
    stay on the phone rather than being removed and copied again."""
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    assert run(conn, phone).added == 3
    before = sorted(p.name for p in (root / "LuxTunes Media").rglob("*.mp3"))
    # The other computer's library: the same files, every song with a new id.
    for (track_id,) in conn.execute("SELECT id FROM tracks").fetchall():
        conn.execute("UPDATE tracks SET persistent_id = ? WHERE id = ?",
                     (f"{0xABC000 + track_id:016X}", track_id))
    conn.commit()
    report = run(conn, phone)
    assert (report.added, report.removed) == (0, 0) and not report.problems, report.problems
    assert sorted(p.name for p in (root / "LuxTunes Media").rglob("*.mp3")) == before
    manifest = json.loads((root / ".luxtunes-sync.json").read_text(encoding="utf-8"))
    assert all(pid.startswith("0000000000ABC") for pid in manifest["files"])
    with _db(root) as out:                                    # the phone's database: new ids
        ids = {r[0] for r in out.execute("SELECT id FROM tracks")}
    assert ids == set(manifest["files"])


# ---- Podcasts on the phone: subscriptions and episodes downloaded there ------------------

FEED = "https://example.com/radio-hour.xml"
EPISODE_ID = "2B3C4D5E6F708192"
EPISODE_PATH = "LuxTunes Media/Podcasts/Example Radio Hour/Episode 12.mp3"


def _episode(guid="episode-12", feed=FEED):
    return {"id": EPISODE_ID, "path": EPISODE_PATH, "media_kind": "podcast",
            "podcast": {"feed": feed, "guid": guid}, "name": "Episode 12",
            "album": "Example Radio Hour", "date_added": "2026-12-01T18:04:11Z"}


def _subscriptions(root, conn, subscriptions, added=None):
    _changes(root, conn, added=added)
    data = json.loads((root / "changes.json").read_text(encoding="utf-8"))
    data["podcast_subscriptions"] = subscriptions
    (root / "changes.json").write_text(json.dumps(data))


def test_podcasts_go_to_the_phone_in_its_database(tmp_path):
    from luxtunes.core import podcasts
    conn = small_library(tmp_path)
    feed_id = podcasts.subscribe_from_phone(conn, FEED, "Example Radio Hour")
    conn.execute("INSERT INTO podcast_episodes (feed_id, guid, title, url, published, size, "
                 "duration, track_id) VALUES (?, 'e1', 'Episode 1', 'https://example.com/1.mp3', "
                 "'2026-11-01T00:00:00Z', 1000, 60000, 1)", (feed_id,))
    conn.commit()
    phone = fake_phone(tmp_path)
    run(conn, phone)
    with _db(_phone_root(tmp_path)) as out:
        assert out.execute("SELECT value FROM info WHERE key = 'podcast_feeds'").fetchone() == \
            ("1",)
        assert out.execute("SELECT url, title FROM podcast_feeds").fetchall() == \
            [(FEED, "Example Radio Hour")]
        assert out.execute("SELECT feed_url, guid, title, track_id FROM podcast_episodes"
                           ).fetchall() == [(FEED, "e1", "Episode 1", "ABCDEF0000000000")]


def test_subscriptions_made_on_the_phone(tmp_path):
    from luxtunes.core import podcasts
    conn = small_library(tmp_path)
    podcasts.subscribe_from_phone(conn, "https://example.org/old.xml", "Old Show")
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    _subscriptions(root, conn, [
        {"url": FEED, "action": "subscribe", "title": "Example Radio Hour"},
        {"url": "https://example.org/old.xml", "action": "unsubscribe"},
        {"url": "http://example.net/insecure.xml", "action": "subscribe"},       # refused
        {"url": FEED, "action": "follow"}])                                        # refused
    report = run(conn, phone)
    assert [f["url"] for f in podcasts.feeds(conn)] == [FEED]
    assert sum("podcast subscription" in p for p in report.problems) == 2
    assert "podcast_subscriptions" not in json.loads((root / "changes.json").read_text())
    # Made for another library: not taken.
    _subscriptions(root, conn, [{"url": "https://example.org/new.xml", "action": "subscribe"}])
    data = json.loads((root / "changes.json").read_text())
    data["library_id"] = "0000000000000000"
    (root / "changes.json").write_text(json.dumps(data))
    report = run(conn, phone)
    assert [f["url"] for f in podcasts.feeds(conn)] == [FEED]
    assert any("different LuxTunes library" in p for p in report.problems)


def test_an_episode_downloaded_on_the_phone_comes_in_and_stays(tmp_path):
    from luxtunes.core import organize, podcasts
    conn = small_library(tmp_path)
    organize.set_media_folder(conn, tmp_path / "Media")
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)                                       # (podcasts are off for this phone)
    _song_on_phone(root, EPISODE_PATH, "Episode 12")
    _subscriptions(root, conn, [{"url": FEED, "action": "subscribe",
                                 "title": "Example Radio Hour"}], added=[_episode()])
    report = run(conn, phone)
    assert not report.problems, report.problems
    song = conn.execute("SELECT * FROM tracks WHERE persistent_id = ?", (EPISODE_ID,)).fetchone()
    assert song["media_kind"] == "podcast" and song["genre"] == "Podcast"
    assert "Podcasts" in song["location"] and song["bookmarkable"] == 1
    [feed] = podcasts.feeds(conn)
    assert feed["title"] == "Example Radio Hour" and feed["downloaded"] == 1
    [episode] = podcasts.episodes(conn, feed["id"])
    assert (episode["guid"], episode["track_id"]) == ("episode-12", song["id"])
    assert podcasts.plan_download(conn, episode["id"]) is None        # not downloaded again
    # It stays on the phone, though the phone's Podcasts tab chooses nothing.
    assert settings.load_device(conn, phone.key).settings.phone_episodes == [EPISODE_ID]
    again = run(conn, phone)
    assert again.removed == 0 and (root / EPISODE_PATH).exists()
    assert sync.read_manifest(root)["files"][EPISODE_ID]["path"] == EPISODE_PATH


def test_the_feeds_details_win_for_an_episode_from_the_phone(tmp_path):
    from luxtunes.core import organize
    conn = small_library(tmp_path)
    organize.set_media_folder(conn, tmp_path / "Media")
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    _song_on_phone(root, EPISODE_PATH, "a file title")
    _changes(root, conn, added=[{**_episode(), "release_date": "2026-11-20T08:00:00Z",
                                 "description": "Words about episode 12."}])
    report = run(conn, phone)
    assert not report.problems, report.problems
    song = conn.execute("SELECT * FROM tracks WHERE persistent_id = ?", (EPISODE_ID,)).fetchone()
    assert (song["name"], song["album"]) == ("Episode 12", "Example Radio Hour")
    assert song["release_date"] == "2026-11-20T08:00:00Z"
    assert song["description"] == "Words about episode 12."
    assert song["artist"] == "Phone Band"                  # the file's own, where the feed has none


def test_an_episode_from_a_feed_not_known_here_still_counts(tmp_path):
    from luxtunes.core import podcasts
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    run(conn, phone)
    _song_on_phone(root, EPISODE_PATH, "Episode 12")
    _changes(root, conn, added=[_episode(feed="https://example.com/other.xml")])
    report = run(conn, phone)
    assert not report.problems, report.problems
    [feed] = podcasts.feeds(conn)                           # remembered from the episode
    assert feed["url"] == "https://example.com/other.xml" and feed["downloaded"] == 1


def test_podcast_details_from_the_phone_are_checked():
    from luxtunes.core.android import changes
    problems = []
    plain = changes._added({"id": EPISODE_ID, "path": EPISODE_PATH, "media_kind": "video"},
                           problems)
    assert plain.media_kind == "music" and plain.podcast is None
    insecure = changes._added({**_episode(feed="http://example.com/feed.xml")}, problems)
    assert insecure.media_kind == "podcast" and insecure.podcast is None
    spaced = changes._added({**_episode(feed="https://example.com/a b.xml")}, problems)
    assert spaced.podcast is None
    good = changes._added(_episode(), problems)
    assert good.podcast == (FEED, "episode-12") and not problems


def test_places_and_podcast_settings_from_the_phone(tmp_path):
    """changes.json: where you stopped in a podcast on the phone becomes the
    place here; Podcast Settings changed there are taken as if set here; and
    the library.db sent back carries this computer's settings."""
    import json as json_

    from luxtunes.core import db, podcasts
    from luxtunes.core.android import changes as phone_changes
    from luxtunes.core.android import sync as android_sync
    conn = db.connect(tmp_path / "library.db")
    conn.execute("INSERT INTO tracks (persistent_id, name, media_kind, bookmarkable, total_time) "
                 "VALUES ('00000000000000B1', 'Episode', 'podcast', 1, 600000)")
    conn.execute("INSERT INTO tracks (persistent_id, name, media_kind) "
                 "VALUES ('00000000000000B2', 'A Song', 'music')")
    conn.commit()
    data = {"version": 2, "tracks": [
        {"id": "00000000000000B1", "plays": 0, "position": 240000},
        {"id": "00000000000000B2", "plays": 0, "position": 5000},          # remembers no place
        {"id": "00000000000000B3", "position": -4}],
        "podcast_settings": {"remove_unplayed_days": 10, "remove_played_days": None}}
    (tmp_path / "changes.json").write_text(json_.dumps(data))
    merged = phone_changes.read(tmp_path)
    assert merged.positions == {"00000000000000B1": 240000, "00000000000000B2": 5000}
    android_sync._apply_phone_positions(conn, merged)
    android_sync._apply_phone_podcast_settings(conn, merged)
    places = dict(conn.execute("SELECT persistent_id, bookmark_time FROM tracks"))
    assert places == {"00000000000000B1": 240000, "00000000000000B2": None}
    assert podcasts.removal_days(conn) == (10, None)
    # A place changed again on the phone meanwhile stays for next time; the same one doesn't.
    later = dict(data, tracks=[{"id": "00000000000000B1", "plays": 0, "position": 300000}])
    left = phone_changes.emptied(merged, json_.dumps(later))
    assert left["tracks"] == [{"id": "00000000000000B1", "plays": 0, "skips": 0,
                               "position": 300000}]
    assert "podcast_settings" not in left
    bad = dict(data, podcast_settings={"remove_unplayed_days": "soon"})
    (tmp_path / "changes.json").write_text(json_.dumps(bad))
    merged = phone_changes.read(tmp_path)
    assert merged.podcast_settings is None and merged.problems


def test_sponsor_segments_go_to_the_phone_and_come_back(tmp_path):
    """library.db carries the sponsor segments of the episodes on the phone
    (and which were looked through); segments the phone found in an episode
    it downloaded are taken, unless this computer looked through it itself."""
    import json as json_

    from luxtunes.core import podcast_skips
    from luxtunes.core.android import changes as phone_changes
    conn = small_library(tmp_path)
    conn.execute("UPDATE tracks SET size = 1000 WHERE id = 1")
    conn.execute("INSERT INTO podcast_skips (track_id, start_ms, end_ms, source) "
                 "VALUES (1, 1000, 31000, 'repeat')")
    conn.execute("INSERT INTO podcast_analysis (track_id, version, file_size) VALUES (1, ?, 1000)",
                 (podcast_skips.VERSION,))
    conn.commit()
    phone = fake_phone(tmp_path)
    run(conn, phone)
    with _db(_phone_root(tmp_path)) as out:
        info = dict(out.execute("SELECT key, value FROM info"))
        assert info["podcast_skips"] == "1"
        assert info["podcast_skips_version"] == str(podcast_skips.VERSION)
        assert out.execute("SELECT * FROM podcast_skips").fetchall() == \
            [("ABCDEF0000000000", 1000, 31000, "repeat")]
        assert out.execute("SELECT * FROM podcast_analysis").fetchall() == \
            [("ABCDEF0000000000", podcast_skips.VERSION)]
    # From the phone: an episode it downloaded, one looked through here (kept
    # as it is), one with other rules, and one that cannot be read.
    conn.execute("UPDATE tracks SET media_kind = 'podcast' WHERE id = 1")
    conn.execute("INSERT INTO tracks (persistent_id, name, media_kind, size) "
                 "VALUES ('00000000000000C1', 'Phone Episode', 'podcast', 500)")
    conn.commit()
    lid = sync.library_id(conn)
    data = {"version": 2, "library_id": lid, "podcast_skips": [
        {"id": "00000000000000C1", "version": podcast_skips.VERSION,
         "segments": [{"start_ms": 5000, "end_ms": 65000, "source": "chapter"},
                      {"start_ms": 9, "end_ms": 2}]},
        {"id": "ABCDEF0000000000", "version": podcast_skips.VERSION, "segments": []},
        {"id": "00000000000000C1", "version": podcast_skips.VERSION + 1, "segments": []},
        {"id": "not an id", "version": 1, "segments": []}]}
    (tmp_path / "changes.json").write_text(json_.dumps(data))
    merged = phone_changes.read(tmp_path)
    assert len(merged.sponsor_scans) == 2 and merged.problems
    sync._apply_phone_sponsor_segments(conn, merged)
    track = conn.execute("SELECT id FROM tracks WHERE persistent_id = '00000000000000C1'"
                         ).fetchone()[0]
    assert podcast_skips.segments(conn, track) == [(5000, 65000)]
    assert podcast_skips.segments(conn, 1) == [(1000, 31000)]
    assert tuple(conn.execute("SELECT version, file_size FROM podcast_analysis WHERE track_id = ?",
                        (track,)).fetchone()) == (podcast_skips.VERSION, 500)
    # Found again on the phone after the file was read: kept for next time.
    later = dict(data, podcast_skips=data["podcast_skips"] + [
        {"id": "00000000000000C2", "version": 1, "segments": []}])
    left = phone_changes.emptied(merged, json_.dumps(later))
    assert [e["id"] for e in left["podcast_skips"]] == ["00000000000000C2"]


def test_playlist_folders_go_to_the_phone_and_come_back(tmp_path):
    """library.db lists the folders and which folder each playlist is in; the
    phone can make, rename, move and delete folders, and put playlists in them."""
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    outer = library.create_folder(conn)
    library.move_playlist(conn, conn.execute("SELECT id FROM playlists WHERE name = 'Mix'"
                                             ).fetchone()[0], outer)
    run(conn, phone)
    pid = lambda name: conn.execute("SELECT persistent_id FROM playlists WHERE name = ?",
                                    (name,)).fetchone()[0]
    with _db(root) as out:
        assert out.execute("SELECT value FROM info WHERE key = 'playlist_folders'"
                           ).fetchone() == ("1",)
        assert out.execute("SELECT id, name, parent_id FROM playlist_folders").fetchall() == \
            [(pid("untitled folder"), "untitled folder", None)]
        assert out.execute("SELECT folder_id FROM playlists WHERE name = 'Mix'").fetchone() == \
            (pid("untitled folder"),)
    _changes(root, conn, folders=[
        {"id": "0A0B0C0D0E0F1011", "action": "create", "name": "Road", "parent": None},
        {"id": pid("untitled folder"), "action": "update", "name": "Moods",
         "parent": "0A0B0C0D0E0F1011"}],
        playlists=[{"id": pid("Mix"), "action": "update", "name": "Mix", "is_smart": 0,
                    "items": [_pid(conn, "Rovers")], "folder": "0A0B0C0D0E0F1011"}])
    run(conn, phone)
    parent = lambda name: conn.execute(
        "SELECT p.name FROM playlists c LEFT JOIN playlists p "
        "ON c.parent_persistent_id = p.persistent_id WHERE c.name = ?", (name,)).fetchone()[0]
    assert parent("Moods") == "Road" and parent("Mix") == "Road" and parent("Road") is None
    _changes(root, conn, folders=[{"id": "0A0B0C0D0E0F1011", "action": "delete"}])
    run(conn, phone)                                  # deleting a folder keeps what's in it
    assert parent("Moods") is None and parent("Mix") is None
    assert _list(conn, "Mix") == ["Rovers"]
    assert conn.execute("SELECT COUNT(*) FROM playlists WHERE name = 'Road'").fetchone()[0] == 0


def test_a_song_added_on_the_phone_and_already_here_is_no_problem(tmp_path):
    """The phone added something the library already has (as when both downloaded
    the same podcast episode): no warning, and the phone's copy counts as this
    one's copy on the phone, so it isn't sent again."""
    from luxtunes.core import add_files, organize
    conn = small_library(tmp_path)
    media = tmp_path / "Media"
    organize.set_media_folder(conn, media)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    here = _song_on_phone(tmp_path / "computer", "found.mp3")        # the same song, here
    track_id = add_files.add_file(conn, str(here), True, media)
    pid = conn.execute("SELECT persistent_id FROM tracks WHERE id = ?", (track_id,)).fetchone()[0]
    nothing = dict(music_mode="selected", playlists=[], artists=[], albums=[], genres=[])
    run(conn, phone, **nothing)
    _song_on_phone(root)
    _changes(root, conn, added=[_added()])
    report = run(conn, phone, **nothing)
    assert not report.problems, report.problems
    assert conn.execute("SELECT COUNT(*) FROM tracks WHERE persistent_id = ?",
                        (NEW_ID,)).fetchone()[0] == 0                 # not added twice
    assert sync.read_manifest(root)["files"][pid]["path"] == NEW_PATH
    assert report.added == 0 and (root / NEW_PATH).exists()


# ---- Saved Radio Mixes ---------------------------------------------------------------------

def test_saved_radio_mixes_go_to_the_phone_and_come_back(tmp_path):
    from luxtunes.core import radio
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    kept = radio.add_mix(conn, "artist", _pid(conn, "Rovers"), "The 1987", True)
    doomed = radio.add_mix(conn, "song", _pid(conn, "Caramel"), "Caramel")
    gone_song = radio.add_mix(conn, "song", "00FF00FF00FF00FF", "Somebody Else")
    run(conn, phone)
    with _db(root) as out:
        rows = {r[0]: r[1:5] for r in out.execute(
            "SELECT persistent_id, name, kind, seed, discover FROM radio_mixes")}
    mixes = {m["id"]: m for m in radio.saved_mixes(conn)}
    assert rows[mixes[kept]["persistent_id"]] == ("The 1987", "artist", _pid(conn, "Rovers"), 1)
    assert rows[mixes[gone_song]["persistent_id"]][2] == "00FF00FF00FF00FF"    # sent anyway
    data = {"version": 2, "library_id": sync.library_id(conn), "tracks": [], "playlists": [],
            "radio_mixes": [
                {"id": "9F8E7D6C5B4A3921", "action": "create", "name": "Westland radio",
                 "kind": "song", "seed": _pid(conn, "Westland"), "discover": 1},
                {"id": "0A0A0A0A0A0A0A0A", "action": "create", "name": "",
                 "kind": "album", "seed": "0B0B0B0B0B0B0B0B", "discover": 0},
                {"id": mixes[kept]["persistent_id"], "action": "update", "name": "Night Drive",
                 "discover": 0},
                {"id": mixes[doomed]["persistent_id"], "action": "delete"},
                {"id": "1111111111111111", "action": "update", "name": "Unknown"},
                {"id": "nonsense", "action": "create"}]}
    (root / "changes.json").write_text(json.dumps(data))
    asked = []
    record = settings.load_device(conn, phone.key, phone.name)
    report = sync.sync(conn, phone, record,
                       confirm_playlists=lambda names: asked.extend(names) or True)
    assert asked == ["Caramel Radio"]                    # asked with the playlists
    after = {m["persistent_id"]: m for m in radio.saved_mixes(conn)}
    assert after["9F8E7D6C5B4A3921"]["name"] == "Westland"              # "radio" taken off
    assert after["9F8E7D6C5B4A3921"]["discover"] is True
    assert after["0A0A0A0A0A0A0A0A"]["seed"] is None                     # kept, greyed
    assert after[mixes[kept]["persistent_id"]]["name"] == "Night Drive"
    assert after[mixes[kept]["persistent_id"]]["discover"] is False
    assert mixes[doomed]["persistent_id"] not in after and "1111111111111111" not in after
    assert "Westland Radio" in report.phone_playlists.created
    assert any("Radio Mix" in p for p in report.problems)               # the unreadable one
    assert json.loads((root / "changes.json").read_text(encoding="utf-8"))["radio_mixes"] == []
    with _db(root) as out:
        names = {r[0] for r in out.execute("SELECT name FROM radio_mixes")}
    assert "Westland" in names and "Caramel" not in names


def test_radio_mix_changes_need_the_same_library_and_a_yes_to_delete(tmp_path):
    from luxtunes.core import radio
    conn = small_library(tmp_path)
    phone = fake_phone(tmp_path)
    root = _phone_root(tmp_path)
    mix_id = radio.add_mix(conn, "song", _pid(conn, "Rovers"), "Rovers")
    pid = radio.load_mix(conn, mix_id)["persistent_id"]
    run(conn, phone)
    data = {"version": 2, "library_id": "FFFFFFFFFFFFFFFF", "tracks": [], "playlists": [],
            "radio_mixes": [{"id": pid, "action": "delete"}]}
    (root / "changes.json").write_text(json.dumps(data))
    report = run(conn, phone)
    assert radio.load_mix(conn, mix_id) is not None
    assert any("different LuxTunes library" in p for p in report.problems)
    data["library_id"] = sync.library_id(conn)
    (root / "changes.json").write_text(json.dumps(data))
    record = settings.load_device(conn, phone.key, phone.name)
    report = sync.sync(conn, phone, record, confirm_playlists=lambda names: False)
    assert radio.load_mix(conn, mix_id) is not None and report.phone_playlists.kept == \
        ["Rovers Radio"]


def test_radio_mixes_the_phone_adds_while_syncing_wait_for_the_next_sync():
    from luxtunes.core.android import changes
    first = {"id": "9F8E7D6C5B4A3921", "action": "create", "name": "A", "kind": "song",
             "seed": "1A2B3C4D5E6F7081", "discover": 0}
    later_entry = {"id": "77AA77AA77AA77AA", "action": "delete"}
    text = json.dumps({"version": 2, "tracks": [], "playlists": [], "radio_mixes": [first]})
    merged = changes.PhoneChanges(text=text)
    merged.radio_mixes = [changes._radio_mix(first, [])]
    later = json.dumps({"version": 2, "tracks": [], "playlists": [],
                        "radio_mixes": [first, later_entry]})
    assert changes.emptied(merged, later)["radio_mixes"] == [later_entry]
    assert changes.emptied(merged, text)["radio_mixes"] == []


def test_two_logs_open_at_once_both_get_every_detail(tmp_path):
    """A phone sync ending while an iPod's song check runs must not quiet the
    check's log (the logger's level is set back only when the last one closes)."""
    import logging

    from luxtunes.core import sync_log
    folder = tmp_path / "Sync logs"
    logger = logging.getLogger("luxtunes")
    before = logger.level
    phone = sync_log.SyncLog(folder, "Phone")
    check = sync_log.SyncLog(folder, "Old iPod", "song check")
    phone.__enter__()
    path = check.__enter__()
    phone.__exit__(None, None, None)
    logging.getLogger("luxtunes.core.ipod.import_songs").debug("left out: a detail")
    check.__exit__(None, None, None)
    text = path.read_text(encoding="utf-8")
    assert "left out: a detail" in text and "[MainThread]" in text
    assert logger.level == before
