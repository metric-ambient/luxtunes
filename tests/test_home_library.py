"""Home Library (core/home_library.py): telling songs apart by their sound,
noting edits on each side, timed lyrics beside the files, and the whole
round trip over real TLS connections on this computer: pairing, finding the
songs on both sides, sending a song, sending an edit, catching up on
another computer's edit, copying a song back, and deleting one. Names are
made up."""

from __future__ import annotations

import concurrent.futures
import json
import socket
import struct
import time
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
pytest.importorskip("mutagen")

from luxtunes.core import db, home_library, library, network_prefs, organize, tags  # noqa: E402
from luxtunes.core.android import wifi  # noqa: E402

FRAME = b"\xff\xfb\x90\x64" + b"\x00" * 413


def mp3(path: Path, audio: bytes = b"", **fields) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(FRAME * 40 + audio)
    if fields:
        tags.write_tags(str(path), fields)
    return str(path)


# ---- What a song sounds like ----------------------------------------------------------------

def test_the_sound_key_ignores_the_tags(tmp_path):
    song = mp3(tmp_path / "a.mp3", name="Paper Lanterns", artist="Example Band")
    key = home_library.audio_key(song)
    assert key and key.startswith("mpeg:")
    tags.write_tags(song, {"name": "Paper Lanterns (Live)", "genre": "Folk", "comments": "x" * 900},
                    lyrics="A line\nAnother line")
    assert home_library.audio_key(song) == key
    other = mp3(tmp_path / "b.mp3", audio=b"\x01" * 417, name="Paper Lanterns")
    assert home_library.audio_key(other) != key


def _atom(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def test_the_sound_key_of_mp4_flac_and_others(tmp_path):
    audio = bytes(range(256)) * 50
    first = tmp_path / "a.m4a"
    first.write_bytes(_atom(b"ftyp", b"M4A " * 2) + _atom(b"moov", b"\x00" * 40)
                      + _atom(b"mdat", audio))
    second = tmp_path / "b.m4a"                       # retagged: the moov atom grew
    second.write_bytes(_atom(b"ftyp", b"M4A " * 2) + _atom(b"moov", b"\x07" * 4000)
                       + _atom(b"mdat", audio))
    assert home_library.audio_key(str(first)) == home_library.audio_key(str(second))
    assert home_library.audio_key(str(first)).startswith(f"mp4:{len(audio)}:")
    info = bytes(18) + bytes(range(1, 17))           # STREAMINFO with its audio MD5
    flac = tmp_path / "c.flac"
    flac.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + info + b"audio")
    assert home_library.audio_key(str(flac)) == "flac:" + bytes(range(1, 17)).hex()
    ogg = tmp_path / "d.ogg"
    ogg.write_bytes(b"OggS" + bytes(100))
    assert home_library.audio_key(str(ogg)) is None
    assert home_library.audio_key(str(tmp_path / "missing.mp3")) is None


def test_finding_songs_by_sound_then_by_details():
    rows = [{"id": 1, "persistent_id": "A" * 16, "media_kind": "music", "name": "Night Swim",
             "artist": "Example Band", "album_artist": None, "album": "Tides",
             "total_time": 200_000},
            {"id": 2, "persistent_id": "B" * 16, "media_kind": "music", "name": "Morning",
             "artist": "Example Band", "album_artist": None, "album": "Tides",
             "total_time": 180_000}]
    finder = home_library.Finder(rows, {1: "mpeg:1:abc"})
    assert finder.find({"key": "mpeg:1:abc", "name": "Renamed"}) == "A" * 16
    assert finder.find({"name": " morning ", "artist": "EXAMPLE BAND", "album": "Tides",
                        "time": 181_000}) == "B" * 16
    assert finder.find({"name": "Morning", "artist": "Example Band", "album": "Tides",
                        "time": 240_000}) is None                    # a different length
    assert finder.find({"name": "Morning"}) is None                  # too little to go on


# ---- Noting edits -----------------------------------------------------------------------------

def _song(conn, pid: str, location: str = "", **fields) -> int:
    values = {"persistent_id": pid, "name": "Night Swim", "artist": "Example Band",
              "album": "Tides", "location": location, "media_kind": "music"}
    values.update(fields)
    cursor = conn.execute(f"INSERT INTO tracks ({', '.join(values)}) VALUES "
                          f"({', '.join('?' * len(values))})", list(values.values()))
    conn.commit()
    return cursor.lastrowid


def test_edits_wait_to_be_sent_when_connected(tmp_path):
    conn = db.connect(tmp_path / "library.db")
    network_prefs.set_allowed(conn, "home_connect", True)
    linked = _song(conn, "A" * 16, home_id="C" * 16)
    alone = _song(conn, "B" * 16)
    library.update_track_fields(conn, linked, {"name": "Night Swim (Edit)", "genre": "Pop"})
    library.update_track_fields(conn, alone, {"name": "Elsewhere"})
    row = library.load_track(conn, linked)
    assert set(json.loads(row["home_pending"])) == {"name", "genre"}
    assert library.load_track(conn, alone)["home_pending"] is None    # not on the Home Library
    library.set_synced_lyrics(conn, linked, "[00:01.00]Hello")
    assert "synced_lyrics" in json.loads(library.load_track(conn, linked)["home_pending"])
    plan = home_library.plan(conn)
    [edit] = plan["edits"]
    assert edit["home_id"] == "C" * 16 and edit["values"]["name"] == "Night Swim (Edit)"
    home_library.edit_sent(conn, linked, edit["values"], False)
    assert library.load_track(conn, linked)["home_pending"] is None
    # Details from the Home Library are not sent back, and do not undo an edit on its way.
    library.update_track_fields(conn, linked, {"album": "Tides (Deluxe)"})
    changed = home_library.apply_pulled(conn, linked, {"album": "Tides", "genre": "Rock",
                                                       "rating": 100})
    assert changed["genre"] == "Rock" and "album" not in changed
    track = library.load_track(conn, linked)
    assert track["album"] == "Tides (Deluxe)" and track["genre"] == "Rock"
    assert json.loads(track["home_pending"]) == ["album"]


def test_new_songs_wait_to_be_sent_once_linked(tmp_path):
    conn = db.connect(tmp_path / "library.db")
    network_prefs.set_allowed(conn, "home_connect", True)
    before = _song(conn, "A" * 16)
    home_library.link(conn, {}, [], send=False, keep="", newest=0)
    assert home_library.mark_new_songs(conn) == 0
    added = _song(conn, "B" * 16)
    episode = _song(conn, "C" * 16, media_kind="podcast")
    assert home_library.mark_new_songs(conn) == 1
    assert library.load_track(conn, added)["home_send"] == 1
    assert library.load_track(conn, before)["home_send"] == 0          # only here
    assert library.load_track(conn, episode)["home_send"] == 0         # podcasts stay out


def test_changes_are_noted_when_sharing(tmp_path):
    conn = db.connect(tmp_path / "library.db")
    network_prefs.set_allowed(conn, "home_share", True)
    assert not network_prefs.allowed(conn, "home_connect")
    first = _song(conn, "A" * 16)
    second = _song(conn, "B" * 16)
    library.update_track_fields(conn, first, {"name": "One"})
    library.update_track_fields(conn, first, {"genre": "Folk"})
    library.update_track_fields(conn, second, {"volume_adjustment": 10})    # not kept in step
    library.delete_tracks(conn, [second])
    found = home_library.changes_since(conn, 0)
    assert found["changes"] == {"A" * 16: ["genre", "name"], "B" * 16: ["deleted"]}
    assert not found["full"] and not found["more"]
    assert home_library.changes_since(conn, found["seq"])["changes"] == {}
    conn.execute("INSERT INTO library_info (key, value) VALUES (?, '5') ON CONFLICT(key) DO "
                 "UPDATE SET value = excluded.value", (home_library.TRIMMED_SETTING,))
    assert home_library.changes_since(conn, 1)["full"]


def test_only_one_side_at_a_time(tmp_path):
    conn = db.connect(tmp_path / "library.db")
    network_prefs.set_allowed(conn, "home_connect", True)
    network_prefs.set_allowed(conn, "home_share", True)
    assert network_prefs.allowed(conn, "home_share")
    assert not network_prefs.allowed(conn, "home_connect")


# ---- Timed lyrics beside the file --------------------------------------------------------------

def test_timed_lyrics_are_written_beside_the_song(tmp_path):
    song = mp3(tmp_path / "Night Swim.mp3")
    assert home_library.write_lrc(song, "[00:01.00]Hello\n[00:02.50]Again")
    written = (tmp_path / "Night Swim.lrc").read_text(encoding="utf-8")
    assert written.startswith(home_library.LRC_MARK) and "[00:02.50]Again" in written
    assert home_library.write_lrc(song, None)
    assert not (tmp_path / "Night Swim.lrc").exists()
    (tmp_path / "Night Swim.lrc").write_text("[00:05.00]Someone else's", encoding="utf-8")
    assert not home_library.write_lrc(song, "[00:01.00]Hello")      # left alone
    assert not home_library.write_lrc(song, None)
    assert "Someone else's" in (tmp_path / "Night Swim.lrc").read_text(encoding="utf-8")


def test_a_lrc_file_moves_with_its_song(tmp_path):
    conn = db.connect(tmp_path / "library.db")
    organize.set_media_folder(conn, tmp_path / "Media")
    organize.set_enabled(conn, True)
    song = mp3(tmp_path / "Media" / "Music" / "Old" / "song.mp3")
    track_id = _song(conn, "A" * 16, song, name="Night Swim", artist="Example Band")
    home_library.write_lrc(song, "[00:01.00]Hello")
    assert organize.organize_track(conn, track_id) is None
    moved = Path(library.load_track(conn, track_id)["location"])
    assert moved.with_suffix(".lrc").is_file() and not Path(song).with_suffix(".lrc").exists()


# ---- Over the network --------------------------------------------------------------------------

def free_ports() -> int:
    for _ in range(50):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            number = probe.getsockname()[1]
        if number >= 65534:
            continue
        try:
            with socket.socket() as one, socket.socket() as two:
                one.bind(("127.0.0.1", number))
                two.bind(("127.0.0.1", number + 1))
            return number
        except OSError:
            continue
    raise RuntimeError("no free ports")


class Window:
    """Stands in for a computer's window: its library is used on one thread."""

    def __init__(self, path: Path, media: Path, feature: str):
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.conn = self.call(lambda _: db.connect(path))
        self.path = str(path)

        def prepare(conn):
            organize.set_media_folder(conn, media)
            organize.set_enabled(conn, True)
            network_prefs.set_allowed(conn, feature, True)
        self.call(prepare)

    def call(self, function, *args):
        return self.pool.submit(lambda: function(getattr(self, "conn", None), *args)).result()


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(wifi, "is_local", lambda address: True)
    ids = {"home": wifi.identity(tmp_path / "id-home")}
    ids.update({name: home_library.identity(tmp_path / f"id-{name}") for name in ("desk", "den")})
    host = Window(tmp_path / "home.db", tmp_path / "HomeMedia", "home_share")
    paired: dict = {}
    number = free_ports()
    return {"host": host, "ids": ids, "paired": paired, "port": number, "tmp": tmp_path}


def _pair(env, name: str) -> dict:
    host, ids = env["host"], env["ids"]
    fp_home = wifi.fingerprint(ids["home"][2])
    session = home_library.pairing_session(fp_home, rounds=1000,
                                           on_paired=lambda c: env["paired"].update({c["id"]: c}))
    pairing = home_library.pairing_server(session, "127.0.0.1", env["port"], ids["home"])
    try:
        with pytest.raises(home_library.HomeError, match="not right"):
            home_library.pair("127.0.0.1", env["port"], "00000-00000", "0" * 32, name,
                              ids[name], min_rounds=1000)
        found = home_library.pair("127.0.0.1", env["port"], session.code,
                                  ("a" if name == "desk" else "b") * 32, name, ids[name],
                                  min_rounds=1000)
    finally:
        pairing.stop()
    assert found["fingerprint"] == fp_home and found["port"] == env["port"]
    return found


def test_the_whole_round_trip(home):
    host, tmp = home["host"], home["tmp"]
    # The Home Library has two songs; the desk computer has one of them (retagged)
    # and a new one.
    shared = mp3(tmp / "HomeMedia" / "Music" / "Example Band" / "Tides" / "01 Night Swim.mp3",
                 name="Night Swim", artist="Example Band", album="Tides")
    only_home = mp3(tmp / "HomeMedia" / "Music" / "Example Band" / "Tides" / "02 Morning.mp3",
                    audio=b"\x02" * 417, name="Morning", artist="Example Band", album="Tides")
    host.call(lambda c: (_song(c, "1111111111111111", shared, name="Night Swim"),
                         _song(c, "2222222222222222", only_home, name="Morning")))
    desk = Window(tmp / "desk.db", tmp / "DeskMedia", "home_connect")
    mine = mp3(tmp / "DeskMedia" / "a.mp3", name="Night Swim!", artist="Example Band",
               album="Tides")
    new = mp3(tmp / "DeskMedia" / "b.mp3", audio=b"\x03" * 417, name="First Snow",
              artist="Example Band", album="Winter")
    desk_mine = desk.call(lambda c: _song(c, "AAAAAAAAAAAAAAAA", mine, name="Night Swim!"))
    desk_new = desk.call(lambda c: _song(c, "BBBBBBBBBBBBBBBB", new, name="First Snow",
                                         album="Winter", synced_lyrics="[00:01.00]Snow"))

    found = _pair(home, "desk")
    server = home_library.HomeServer(
        host.path, lambda: home["paired"], "127.0.0.1", home["port"], host.call,
        lambda: str(tmp / "HomeMedia"), library_name=lambda: "Home Music",
        identity_files=home["ids"]["home"])
    try:
        client = home_library.Client(found, home["ids"]["desk"])
        hello = client.hello()
        assert hello["library"] == "Home Music" and hello["items"] == 2

        # Linking: the retagged song is found by its sound; the new one is sent.
        songs = desk.call(home_library.candidates)
        keys, new_keys = home_library.known_keys(None, [(s["id"], s["location"], None, None,
                                                         s["media_kind"]) for s in songs])
        matched = client.match(home_library.match_requests(songs, keys))
        assert matched == {str(desk_mine): "1111111111111111"}
        desk.call(home_library.link, {desk_mine: "1111111111111111"}, [desk_new], True, "",
                  hello["seq"])
        work = desk.call(home_library.plan)
        [song] = work["songs"]
        assert song["track_id"] == desk_new
        item = client.send_song(song["path"], song["info"])
        assert item == "BBBBBBBBBBBBBBBB"                            # kept its id
        desk.call(home_library.song_sent, desk_new, item)
        received = host.call(lambda c: library.load_track(c, c.execute(
            "SELECT id FROM tracks WHERE persistent_id = ?", (item,)).fetchone()[0]))
        assert received["name"] == "First Snow" and received["synced_lyrics"] == "[00:01.00]Snow"
        assert received["location"].endswith("Example Band/Winter/First Snow.mp3")
        assert Path(received["location"]).with_suffix(".lrc").is_file()
        assert not any((tmp / "HomeMedia" / home_library.INCOMING).iterdir())
        # Offering the same song again finds it.
        assert client.send_song(song["path"], song["info"]) == item

        # An edit on the desk reaches the Home Library, and its file.
        desk.call(lambda c: library.update_track_fields(c, desk_mine, {"genre": "Dream Pop"}))
        [edit] = desk.call(home_library.plan)["edits"]
        client.edit(edit["home_id"], edit["values"])
        desk.call(home_library.edit_sent, desk_mine, edit["values"], False)
        now_at = host.call(lambda c: library.load_track(c, 1)["location"])
        assert tags.read_fields(now_at)["genre"] == "Dream Pop"

        # The den computer catches up on that edit.
        den = Window(tmp / "den.db", tmp / "DenMedia", "home_connect")
        den_copy = mp3(tmp / "DenMedia" / "c.mp3", name="Night Swim", artist="Example Band",
                       album="Tides")
        den_song = den.call(lambda c: _song(c, "DDDDDDDDDDDDDDDD", den_copy,
                                            home_id="1111111111111111"))
        den_found = _pair(home, "den")
        den_client = home_library.Client(den_found, home["ids"]["den"])
        news = den_client.changes(0)
        assert "1111111111111111" in news["changes"]
        values = den_client.details(["1111111111111111"])["1111111111111111"]
        changed = den.call(home_library.apply_pulled, den_song, values)
        assert changed["genre"] == "Dream Pop"
        assert den.call(lambda c: library.load_track(c, den_song))["home_pending"] is None

        # Copying a song from the Home Library to the den.
        library_items = den_client.library()
        assert {i["id"] for i in library_items["items"]} >= {"2222222222222222", item}
        copied = den_client.download("2222222222222222", tmp / "DenMedia" / ".incoming")
        assert copied.read_bytes() == Path(only_home).read_bytes()
        track_id = den.call(home_library.copy_here, copied, "2222222222222222",
                            {"synced_lyrics": None})
        here = den.call(lambda c: library.load_track(c, track_id))
        assert here["home_id"] == "2222222222222222" and here["persistent_id"] == "2222222222222222"
        assert Path(here["location"]).is_file() and not copied.exists()

        # Forgetting a computer turns it away.
        home["paired"].pop("b" * 32)
        with pytest.raises(home_library.HomeError, match="no longer knows"):
            den_client.hello()
    finally:
        server.stop()


def test_a_computer_not_paired_is_turned_away(home):
    found = _pair(home, "desk")
    server = home_library.HomeServer(
        home["host"].path, lambda: home["paired"], "127.0.0.1", home["port"], home["host"].call,
        lambda: str(home["tmp"] / "HomeMedia"), identity_files=home["ids"]["home"])
    try:
        stranger = home_library.Client(found, home["ids"]["den"])
        with pytest.raises(home_library.HomeError):
            stranger.hello()
        impostor = dict(found, fingerprint="0" * 64)
        with pytest.raises(home_library.HomeError):
            home_library.Client(impostor, home["ids"]["desk"]).hello()
    finally:
        server.stop()


def test_addresses():
    assert home_library.parse_address("192.168.1.20") == ("192.168.1.20", None)
    assert home_library.parse_address(" 192.168.1.20:52800 ") == ("192.168.1.20", 52800)
    assert home_library.parse_address("[fe80::1]:52800") == ("fe80::1", 52800)
    assert home_library.parse_address("home.example") is None
    assert home_library.parse_address("192.168.1.20:80") is None


def test_playlists_smart_playlists_and_mixes_follow_their_computer(tmp_path):
    from luxtunes.core import radio, smart
    desk = db.connect(tmp_path / "desk.db")
    network_prefs.set_allowed(desk, "home_connect", True)
    home = db.connect(tmp_path / "home.db")
    network_prefs.set_allowed(home, "home_share", True)
    a = _song(desk, "AAAAAAAAAAAAAAAA", home_id="1111111111111111", genre="Folk")
    b = _song(desk, "BBBBBBBBBBBBBBBB", home_id="2222222222222222", name="Morning")
    alone = _song(desk, "CCCCCCCCCCCCCCCC", name="Only Here")
    _song(home, "1111111111111111", genre="Folk")
    _song(home, "2222222222222222", name="Morning")
    _song(home, "3333333333333333", name="Elsewhere", genre="Folk")
    home_library.link(desk, {}, [], send=False, keep="", newest=0)
    road = library.create_playlist(desk, "Road Trip")
    library.add_to_playlist(desk, road, [b, alone, a])
    smart.create(desk, "Folk Songs", smart.SmartPlaylist(smart.Info(), smart.Group(False, [
        smart.Rule(0x08, smart.S_CONTAINS, "folk")])))
    state = json.dumps({"kind": "song", "seed": a, "title": "Night Swim", "genres": [],
                        "tracks": [a, alone, b], "discover": False, "mix": None})
    radio.add_mix(desk, "song", "AAAAAAAAAAAAAAAA", "Night Swim", state=state)
    payload = home_library.lists_waiting(desk)
    assert payload is not None
    [plain] = [p for p in payload["playlists"] if not p["smart"]]
    assert plain["items"] == ["2222222222222222", "1111111111111111"]     # only songs at home
    assert home_library.apply_lists(home, "d" * 32, payload) == {"playlists": 2, "mixes": 1,
                                                                 "deleted": 0}
    home_library.lists_sent(desk, payload)
    assert home_library.lists_waiting(desk) is None                 # nothing new to send
    by_name = {p["name"]: p for p in library.load_playlists(home)}
    assert [t["name"] for t in library.load_tracks(home, playlist_id=by_name["Road Trip"]["id"])] \
        == ["Morning", "Night Swim"]
    folk = library.load_tracks(home, playlist_id=by_name["Folk Songs"]["id"])
    assert by_name["Folk Songs"]["is_smart"] and {t["name"] for t in folk} == {"Night Swim",
                                                                             "Elsewhere"}
    [mix] = radio.saved_mixes(home)
    assert mix["name"] == "Night Swim" and mix["seed"]["persistent_id"] == "1111111111111111"
    assert len(json.loads(mix["state"])["tracks"]) == 2
    # Renamed and deleted on the desk: the same on the Home Library; another computer's stays.
    library.rename_playlist(desk, road, "Long Drive")
    library.delete_playlist(desk, next(p["id"] for p in library.load_playlists(desk)
                                       if p["name"] == "Folk Songs"))
    other = library.create_playlist(home, "Made Elsewhere")
    home_library.apply_lists(home, "e" * 32, {"playlists": [{"id": library.load_playlists(home)[
        [p["id"] for p in library.load_playlists(home)].index(other)]["persistent_id"],
        "name": "Made Elsewhere", "smart": False, "items": []}], "mixes": []})
    changed = home_library.lists_waiting(desk)
    assert home_library.apply_lists(home, "d" * 32, changed)["deleted"] == 1
    assert {p["name"] for p in library.load_playlists(home)} == {"Long Drive", "Made Elsewhere"}


def test_home_playlists_and_mixes_copied_here_and_deleted_there(tmp_path):
    from luxtunes.core import radio, smart
    home = db.connect(tmp_path / "home.db")
    network_prefs.set_allowed(home, "home_share", True)
    a = _song(home, "1111111111111111", genre="Folk")
    b = _song(home, "2222222222222222", name="Morning")
    road = library.create_playlist(home, "Road Trip")
    library.add_to_playlist(home, road, [b, a])
    smart.create(home, "Folk Songs", smart.SmartPlaylist(smart.Info(), smart.Group(False, [
        smart.Rule(0x08, smart.S_CONTAINS, "folk")])))
    state = json.dumps({"kind": "song", "seed": a, "title": "Night Swim", "genres": [],
                        "tracks": [a, b], "discover": False, "mix": None})
    radio.add_mix(home, "song", "1111111111111111", "Night Swim", state=state)
    shown = home_library.browse_snapshot(home)
    lists = {p["name"]: p for p in shown["playlists"]}
    assert lists["Folk Songs"]["criteria"] and lists["Road Trip"]["items"] == [
        "2222222222222222", "1111111111111111"]
    [mix] = shown["mixes"]
    assert mix["seed"] == "1111111111111111" and mix["tracks"] == ["1111111111111111",
                                                                   "2222222222222222"]
    # Copied to a computer that has the songs (linked by their Home Library ids).
    desk = db.connect(tmp_path / "desk.db")
    network_prefs.set_allowed(desk, "home_connect", True)
    here_a = _song(desk, "AAAAAAAAAAAAAAAA", home_id="1111111111111111", genre="Folk")
    here_b = _song(desk, "BBBBBBBBBBBBBBBB", home_id="2222222222222222", name="Morning")
    made = home_library.copy_playlist_here(desk, lists["Road Trip"])
    assert [t["id"] for t in library.load_tracks(desk, playlist_id=made)] == [here_b, here_a]
    folk = home_library.copy_playlist_here(desk, lists["Folk Songs"])
    assert [t["id"] for t in library.load_tracks(desk, playlist_id=folk)] == [here_a]
    assert {p["persistent_id"] for p in library.load_playlists(desk)} >= {
        lists["Road Trip"]["id"], lists["Folk Songs"]["id"]}       # (the same ids)
    assert home_library.copy_mix_here(desk, mix) is not None
    [copied] = radio.saved_mixes(desk)
    assert copied["persistent_id"] == mix["id"] and json.loads(copied["state"])["tracks"] == [
        here_a, here_b]
    # Deleted there.
    assert home_library.apply_delete_list(home, "playlist", lists["Road Trip"]["id"])
    assert home_library.apply_delete_list(home, "mix", mix["id"])
    assert not home_library.apply_delete_list(home, "mix", mix["id"])
    assert [p["name"] for p in home_library.browse_snapshot(home)["playlists"]] == ["Folk Songs"]
    assert radio.saved_mixes(home) == []


def test_a_copy_takes_the_details_its_file_lacks(tmp_path):
    """A file on the Home Library with no tags of its own (its details only in
    its library) comes here with those details, in the library and in its tags."""
    here = db.connect(tmp_path / "here.db")
    organize.set_media_folder(here, tmp_path / "Media")
    organize.set_enabled(here, True)
    copied = tmp_path / "incoming" / "ABCDEF0123456789.mp3"
    mp3(copied)                                          # (no tags)
    values = {"name": "Harbor Lights", "artist": "Example Band", "album": "Tides",
              "genre": "Folk", "track_number": 3, "total_time": 123_000, "artwork_count": 0}
    track_id = home_library.copy_here(here, copied, "ABCDEF0123456789", values)
    track = library.load_track(here, track_id)
    assert (track["name"], track["artist"], track["genre"]) == ("Harbor Lights", "Example Band",
                                                                "Folk")
    assert track["home_id"] == "ABCDEF0123456789" and track["home_pending"] is None
    assert track["location"].endswith("Example Band/Tides/03 Harbor Lights.mp3")
    assert tags.read_fields(track["location"])["name"] == "Harbor Lights"
    assert home_library.needs_details(here) == []
    # One copied before (named after its item): read again at the next sync.
    with here:
        here.execute("UPDATE tracks SET name = home_id WHERE id = ?", (track_id,))
    assert home_library.needs_details(here) == ["ABCDEF0123456789"]
    home_library.apply_pulled(here, track_id, values)
    assert library.load_track(here, track_id)["name"] == "Harbor Lights"


def test_the_list_is_read_again_after_a_change_even_if_file_times_stay(home, monkeypatch):
    host = home["host"]
    host.call(lambda c: _song(c, "1111111111111111", genre="Folk"))
    server = home_library.HomeServer(host.path, lambda: {}, "127.0.0.1", home["port"],
                                     host.call, lambda: str(home["tmp"] / "HomeMedia"),
                                     identity_files=home["ids"]["home"])
    try:
        first = server.library("")
        real_stat = home_library.os.stat

        class Still:
            st_mtime_ns, st_size = 1, 1
        monkeypatch.setattr(home_library.os, "stat",
                            lambda path, *a, **k: Still() if str(path).startswith(host.path)
                            else real_stat(path, *a, **k))
        server.library("")
        server.call(home_library.apply_edit, "1111111111111111", {"media_kind": "audiobook"},
                    None, lambda *a: None)
        again = server.library(first["version"])
        assert not again["unchanged"]
        assert again["items"][0]["media_kind"] == "audiobook"
    finally:
        server.stop()


def test_damaged_files_are_found(tmp_path):
    good = mp3(tmp_path / "good.mp3", name="Night Swim")
    zeros = tmp_path / "zeros.mp3"
    zeros.write_bytes(bytes(300_000))
    junk = tmp_path / "junk.mp3"
    junk.write_bytes(bytes(range(1, 251)) * 400)
    video = tmp_path / "clip.mkv"
    video.write_bytes(bytes(range(1, 251)) * 400)
    empty = tmp_path / "empty.flac"
    empty.write_bytes(b"")
    assert not home_library.file_damaged(good)
    assert home_library.file_damaged(str(zeros)) and home_library.file_damaged(str(junk))
    assert not home_library.file_damaged(str(video))          # (only audio is opened)
    assert home_library.file_damaged(str(empty))
    assert home_library.sound_key(str(zeros)) == home_library.DAMAGED
    # Bytes that are not audio, with now and then what looks like an MPEG frame
    # (the tag reader can open those): no run of frames, so damaged.
    import random
    rng = random.Random(4)
    noise = tmp_path / "noise.mp3"
    noise.write_bytes(bytes(rng.randrange(1, 256) for _ in range(300_000)))
    assert home_library.file_damaged(str(noise))
    tagged = mp3(tmp_path / "tagged.mp3", name="Night Swim", artist="Example Band",
                 comments="x" * 5000)             # (frames after a large ID3 tag)
    assert not home_library.file_damaged(tagged)


def test_a_damaged_file_is_replaced_by_a_good_copy(home, monkeypatch):
    from luxtunes.core import trash
    host, tmp = home["host"], home["tmp"]
    gone = []
    monkeypatch.setattr(trash, "move_to_trash",
                        lambda location: (gone.append(location), Path(location).unlink(), None)[2])
    broken = tmp / "HomeMedia" / "Music" / "Example Band" / "Tides" / "01 Night Swim.mp3"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(bytes(200_000))
    fine = mp3(tmp / "HomeMedia" / "Music" / "Example Band" / "Tides" / "02 Morning.mp3",
               audio=b"\x02" * 417, name="Morning")
    host.call(lambda c: (_song(c, "1111111111111111", str(broken), name="Night Swim",
                               genre="Folk"),
                         _song(c, "2222222222222222", fine, name="Morning")))
    checked = home_library.check_files(host.path, lambda new: host.call(home_library.save_keys,
                                                                         new))
    assert checked == 2 and host.call(home_library.damaged_items) == ["1111111111111111"]
    assert home_library.check_files(host.path, lambda new: None) == 0     # (checked once)
    found = _pair(home, "desk")
    server = home_library.HomeServer(
        host.path, lambda: home["paired"], "127.0.0.1", home["port"], host.call,
        lambda: str(tmp / "HomeMedia"), identity_files=home["ids"]["home"])
    try:
        client = home_library.Client(found, home["ids"]["desk"])
        shown = {i["id"]: i for i in client.library()["items"]}
        assert shown["1111111111111111"].get("damaged") and not shown["2222222222222222"].get(
            "damaged")
        assert client.damaged() == ["1111111111111111"]
        good = mp3(tmp / "desk" / "a.mp3", name="Night Swim")
        info = {"id": "AAAAAAAAAAAAAAAA", "name": "Night Swim"}
        with pytest.raises(home_library.RequestError) as refused:
            client.send_song(good, info, replace="2222222222222222")     # (not damaged)
        assert refused.value.answer["status"] == 409
        assert client.send_song(good, info, replace="1111111111111111") == "1111111111111111"
        assert gone == [str(broken)]
        row = host.call(lambda c: c.execute("SELECT * FROM tracks WHERE persistent_id = "
                                            "'1111111111111111'").fetchone())
        assert not home_library.file_damaged(row["location"]) and row["genre"] == "Folk"
        assert tags.read_fields(row["location"])["genre"] == "Folk"   # (its details, written in)
        assert client.damaged() == [] and host.call(
            lambda c: c.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]) == 2
    finally:
        server.stop()


def test_files_with_older_sound_keys_are_checked_again(tmp_path):
    conn = db.connect(tmp_path / "home.db")
    zeros = tmp_path / "zeros.mp3"
    zeros.write_bytes(bytes(100_000))
    st = zeros.stat()
    track = _song(conn, "1111111111111111", str(zeros))
    conn.execute("UPDATE tracks SET audio_key = 'mp3:1:abc', audio_key_stamp = ? WHERE id = ?",
                 (f"{st.st_size}:{st.st_mtime_ns}", track))       # (worked out without the check)
    conn.commit()
    assert home_library.check_files(str(tmp_path / "home.db"),
                                    lambda new: home_library.save_keys(conn, new)) == 1
    assert home_library.damaged_items(conn) == ["1111111111111111"]


def test_a_song_moved_or_rewritten_during_the_check_is_not_marked_damaged(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "home.db")
    folder = tmp_path / "HomeMedia" / "Music" / "Example Band"
    old = mp3(folder / "Tides" / "01 Night Swim.mp3", name="Night Swim")
    other = mp3(folder / "Tides" / "02 Morning.mp3", audio=b"\x02" * 417, name="Morning")
    moved_id = _song(conn, "1111111111111111", old)
    rewritten_id = _song(conn, "2222222222222222", other)
    from luxtunes.core import organize
    organize.set_media_folder(conn, tmp_path / "HomeMedia")
    conn.commit()
    real_key = home_library.sound_key

    def edited_meanwhile(path):
        # An edit lands while the check runs: one song filed under its new
        # album (its file moved), the other's details written into its file.
        if not conn.execute("SELECT 1 FROM tracks WHERE id = ? AND location != ?",
                            (moved_id, old)).fetchone():
            new_place = folder / "Bonus Tracks" / "01 Night Swim.mp3"
            new_place.parent.mkdir(parents=True, exist_ok=True)
            Path(old).rename(new_place)
            conn.execute("UPDATE tracks SET location = ?, audio_key = NULL WHERE id = ?",
                         (str(new_place), moved_id))
            conn.commit()
        if path == other:
            with open(other, "ab") as handle:
                handle.write(b"\x00" * 10)
        return real_key(path)
    monkeypatch.setattr(home_library, "sound_key", edited_meanwhile)
    home_library.check_files(str(tmp_path / "home.db"),
                             lambda new: home_library.save_keys(conn, new))
    assert home_library.damaged_items(conn) == []
    keys = dict(conn.execute("SELECT id, audio_key FROM tracks").fetchall())
    assert keys[moved_id] is None and keys[rewritten_id] is None      # (checked next time)
    monkeypatch.setattr(home_library, "sound_key", real_key)
    home_library.check_files(str(tmp_path / "home.db"),
                             lambda new: home_library.save_keys(conn, new))
    keys = dict(conn.execute("SELECT id, audio_key FROM tracks").fetchall())
    assert home_library.damaged_items(conn) == [] and keys[moved_id] and keys[rewritten_id]


def test_a_song_here_is_a_home_item_only_by_its_link(tmp_path):
    conn = db.connect(tmp_path / "desk.db")
    linked = _song(conn, "1111111111111111", home_id="2222222222222222")
    _song(conn, "3333333333333333", name="Only Here")
    # Its own id is another item's there (a damaged duplicate, say): not that item.
    assert home_library.local_tracks_for(conn, ["1111111111111111"]) == []
    assert home_library.local_tracks_for(conn, ["3333333333333333"]) == []
    assert home_library.local_tracks_for(conn, ["2222222222222222"]) == [linked]


def test_a_damaged_song_and_its_working_twin_are_merged(tmp_path, monkeypatch):
    from luxtunes.core import trash
    monkeypatch.setattr(trash, "move_to_trash",
                        lambda location: (Path(location).unlink(), None)[1])
    home = db.connect(tmp_path / "home.db")
    network_prefs.set_allowed(home, "home_share", True)
    broken = tmp_path / "old" / "07 Igloo.mp3"
    broken.parent.mkdir()
    broken.write_bytes(bytes(150_000))
    good = mp3(tmp_path / "new" / "07 Igloo.mp3", name="Igloo")
    old = _song(home, "1111111111111111", str(broken), name="Igloo", artist="Old Name",
                album="Old Album", total_time=125_000, date_added="2021-03-01T10:00:00Z",
                play_count=12, rating=80, audio_key=home_library.DAMAGED)
    new = _song(home, "2222222222222222", good, name="Igloo", artist="New Name",
                album="New Album", total_time=125_400, date_added="2026-12-19T15:44:00Z")
    lonely = tmp_path / "old" / "08 Lonely.mp3"
    lonely.write_bytes(bytes(150_000))
    _song(home, "3333333333333333", str(lonely), name="Night Swim", total_time=99_000,
          audio_key=home_library.DAMAGED)
    for n in (1, 2):                    # (two twins: not told apart, so not merged)
        _song(home, f"444444444444444{n}", mp3(tmp_path / "new" / f"n{n}.mp3", name="Night Swim"),
              name="Night Swim", total_time=99_000, date_added="2026-12-19T15:44:00Z")
    road = library.create_playlist(home, "Road Trip")
    library.add_to_playlist(home, road, [new])
    before = home_library.latest_change(home)
    assert home_library.find_duplicates(home) == [(old, new)]
    assert home_library.merge_duplicates(home) == 1
    row = home.execute("SELECT * FROM tracks WHERE id = ?", (old,)).fetchone()
    assert row["location"] == good and row["artist"] == "New Name" and row["album"] == "New Album"
    assert (row["play_count"], row["rating"], row["date_added"]) == (12, 80,
                                                                     "2021-03-01T10:00:00Z")
    assert row["audio_key"] != home_library.DAMAGED and not broken.exists()
    assert home.execute("SELECT 1 FROM tracks WHERE id = ?", (new,)).fetchone() is None
    assert [t["id"] for t in library.load_tracks(home, playlist_id=road)] == [old]
    # A computer linked to the twin is told which item it became.
    changes = home_library.changes_since(home, before)["changes"]
    assert home_library.merged_into(changes["2222222222222222"]) == "1111111111111111"
    desk = db.connect(tmp_path / "desk.db")
    mine = _song(desk, "AAAAAAAAAAAAAAAA", home_id="2222222222222222")
    home_library.relink(desk, [(mine, "1111111111111111")])
    assert home_library.local_tracks_for(desk, ["1111111111111111"]) == [mine]


def test_a_missing_file_counts_as_damaged_while_the_media_folder_is_there(tmp_path):
    from luxtunes.core import organize
    conn = db.connect(tmp_path / "home.db")
    media = tmp_path / "Media"
    media.mkdir()
    organize.set_media_folder(conn, media)
    here = mp3(media / "Igloo.mp3", name="Igloo")
    gone = _song(conn, "1111111111111111", str(tmp_path / "Elsewhere" / "Igloo.mp3"),
                 name="Igloo", album="Winter Songs", total_time=60_000,
                 date_added="2021-01-01T00:00:00Z")
    _song(conn, "2222222222222222", str(tmp_path / "Elsewhere" / "Igloo2.mp3"), name="Igloo",
          album="Other Songs", total_time=60_000, date_added="2021-01-01T00:00:00Z")
    twin = _song(conn, "3333333333333333", here, name="Igloo", album="Winter Songs",
                 total_time=60_200, date_added="2026-10-30T00:00:00Z")
    path = str(tmp_path / "home.db")
    assert home_library.check_files(path, lambda new: home_library.save_keys(conn, new)) == 3
    assert sorted(home_library.damaged_items(conn)) == ["1111111111111111", "2222222222222222"]
    assert home_library.check_files(path, lambda new: None) == 0        # (noted once)
    # Two missing songs could be its twin: the one on its album is.
    assert home_library.find_duplicates(conn) == [(gone, twin)]
    # The media folder not there (a drive not plugged in): nothing is marked.
    other = db.connect(tmp_path / "other.db")
    organize.set_media_folder(other, tmp_path / "Unplugged")
    _song(other, "4444444444444444", str(tmp_path / "Unplugged" / "a.mp3"))
    assert home_library.check_files(str(tmp_path / "other.db"),
                                    lambda new: home_library.save_keys(other, new)) == 0
    assert home_library.damaged_items(other) == []


def test_a_twin_goes_to_the_damaged_song_of_its_kind(tmp_path):
    conn = db.connect(tmp_path / "home.db")
    common = {"name": "Chapter 1", "album": "Old Stories", "total_time": 600_000,
              "date_added": "2021-01-01T00:00:00Z", "audio_key": home_library.DAMAGED}
    in_music = _song(conn, "1111111111111111", str(tmp_path / "gone1.m4b"), **common)
    as_book = _song(conn, "2222222222222222", str(tmp_path / "gone2.m4b"),
                    **dict(common, media_kind="audiobook"))
    twin = _song(conn, "3333333333333333", mp3(tmp_path / "c1.mp3", name="Chapter 1"),
                 **dict(common, media_kind="audiobook", audio_key=None,
                        date_added="2026-12-19T00:00:00Z"))
    assert home_library.find_duplicates(conn) == [(as_book, twin)]
    assert in_music                     # (left as it is: no twin of its kind)


def test_two_songs_of_one_name_on_a_compilation_are_not_one_item(tmp_path):
    conn = db.connect(tmp_path / "home.db")
    _song(conn, "1111111111111111", name="Come Home", artist="Example Band",
          album_artist="Example Mixes", album="Example Mixes", total_time=211_500)
    rows = conn.execute("SELECT * FROM tracks").fetchall()
    finder = home_library.Finder(rows, {})
    other = {"name": "Come Home", "artist": "Another Band", "album_artist": "Example Mixes",
             "album": "Example Mixes", "time": 212_500}
    assert finder.find(other) is None
    assert finder.find(dict(other, artist="Example Band")) == "1111111111111111"
    # Two songs here found to be one item: the second is sent as a song of its own.
    desk = db.connect(tmp_path / "desk.db")
    a = _song(desk, "AAAAAAAAAAAAAAAA")
    b = _song(desk, "BBBBBBBBBBBBBBBB")
    home_library.link(desk, {a: "1111111111111111", b: "1111111111111111"}, [], send=True,
                      keep="", newest=0)
    assert library.load_track(desk, a)["home_id"] == "1111111111111111"
    assert library.load_track(desk, b)["home_id"] is None
    assert library.load_track(desk, b)["home_send"] == 1
