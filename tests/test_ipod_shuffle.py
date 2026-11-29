"""The iPod shuffle's own song list (core/ipod/itdb/shuffle.py): iTunesSD in both
layouts, and the plays the shuffle counts (iTunesStats), as ZenPod checks them;
then a whole sync and Format iPod on a fake shuffle."""

import pytest

pytest.importorskip("mutagen")

from luxtunes.core.ipod import format_ipod
from luxtunes.core.ipod.itdb import itunesdb, shuffle
from test_format_ipod import the_ipod
from test_itdb import backups_here, fake_ipod, small_library, sync_nano  # noqa: F401


def le32(data, at):
    return int.from_bytes(data[at:at + 4], "little")


def be24(data, at):
    return int.from_bytes(data[at:at + 3], "big")


def add(db, path):
    t = itunesdb.Track(dbid=db.new_dbid())
    t.title, t.ipod_path = "Song", path
    db.tracks.append(t)
    db.master.items.append(t)
    return t


def sample():
    db = itunesdb.ITunesDB.new_empty("shuffle")
    a = add(db, ":iPod_Control:Music:F00:AAAA.mp3")
    b = add(db, ":iPod_Control:Music:F01:BBBB.m4a")
    c = add(db, ":iPod_Control:Music:F02:Lümen.wav")
    b.skip_when_shuffling = 1
    c.remember_playback_position = 1
    mix = itunesdb.Playlist("Road Mix", 0x1122334455667788)
    mix.items = [c, a]
    db.playlists.append(mix)
    db.playlists.append(itunesdb.Playlist("Empty", 7))         # not written
    db.serialize()
    return db, (a, b, c)


def test_first_and_second_generation_layout():
    db, _ = sample()
    sd = shuffle.write_itunes_sd(db, shuffle.V1)
    assert len(sd) == shuffle.V1_HEADER + 3 * shuffle.V1_ENTRY
    assert sd[:9] == bytes([0, 0, 3, 0x01, 0x06, 0x00, 0, 0, 0x12])
    first = sd[shuffle.V1_HEADER:shuffle.V1_HEADER + shuffle.V1_ENTRY]
    assert first[:6] == bytes([0x00, 0x02, 0x2E, 0x5A, 0xA5, 0x01])
    assert be24(first, 0x18) == 100 and be24(first, 0x1B) == 1     # volume as it is; an MP3
    assert first[0x22B:] == bytes([1, 0, 0])                        # in the shuffle
    second = sd[shuffle.V1_HEADER + shuffle.V1_ENTRY:]
    assert be24(second, 0x1B) == 2 and second[0x22B] == 0           # "skip when shuffling"
    third = sd[shuffle.V1_HEADER + 2 * shuffle.V1_ENTRY:]
    assert (be24(third, 0x1B), third[0x22C]) == (4, 1)
    assert shuffle.sd_paths(sd) == (shuffle.V1, ["/iPod_Control/Music/F00/AAAA.mp3",
                                                 "/iPod_Control/Music/F01/BBBB.m4a",
                                                 "/iPod_Control/Music/F02/Lümen.wav"])


def test_third_and_fourth_generation_layout():
    db, (a, _, _) = sample()
    sd = shuffle.write_itunes_sd(db, shuffle.V2)
    assert sd[:4] == b"bdhs" and le32(sd, 8) == 64 and le32(sd, 12) == 3
    assert le32(sd, 16) == 2                                       # main list and Road Mix
    hths = le32(sd, 36)
    assert hths == 64 and sd[hths:hths + 4] == b"hths" and le32(sd, hths + 4) == 32
    r0, r1 = le32(sd, hths + 20), le32(sd, hths + 24)
    assert r0 == hths + 32 and sd[r0:r0 + 4] == b"rths" and r1 - r0 == shuffle.RTHS_LEN
    assert le32(sd, r1 + 20) == 2 and sd[r1 + 284] == 0
    assert int.from_bytes(sd[r0 + 328:r0 + 336], "little") == a.dbid
    hphs = le32(sd, 40)
    assert hphs == r0 + 3 * shuffle.RTHS_LEN and sd[hphs:hphs + 4] == b"hphs"
    mix = le32(sd, hphs + 24)
    assert sd[mix:mix + 4] == b"lphs" and le32(sd, mix + 24) == 2
    assert le32(sd, mix + 16) == 0x55667788
    assert (le32(sd, mix + 44), le32(sd, mix + 48)) == (2, 0) and len(sd) == mix + 52
    main = le32(sd, hphs + 20)
    assert (le32(sd, main + 8), le32(sd, main + 16), le32(sd, main + 24)) == (3, 0, 1)
    layout, paths = shuffle.sd_paths(sd)
    assert layout == shuffle.V2 and paths[2] == "/iPod_Control/Music/F02/Lümen.wav"


def test_long_places_are_cut_between_letters():
    db = itunesdb.ITunesDB.new_empty("shuffle")
    add(db, ":iPod_Control:Music:F00:" + "ü" * 200 + ".mp3")
    db.serialize()
    _, paths = shuffle.sd_paths(shuffle.write_itunes_sd(db, shuffle.V2))
    assert len(paths[0].encode()) <= 255 and paths[0].startswith("/iPod_Control/Music/F00/ü")


def test_plays_are_matched_by_place():
    db, (a, _, c) = sample()
    sd = shuffle.write_itunes_sd(db, shuffle.V2)
    db.tracks.reverse()                     # the order can change between syncs
    stats = bytearray((3).to_bytes(4, "little") + bytes(4))
    for plays, skips, bookmark in ((2, 1, 0), (0, 0, 0), (1, 0, 5000)):
        entry = bytearray(32)
        entry[0:4] = (32).to_bytes(4, "little")
        entry[4:8] = bookmark.to_bytes(4, "little")
        entry[8:12] = plays.to_bytes(4, "little")
        entry[12:16] = (1234).to_bytes(4, "little")
        entry[16:20] = skips.to_bytes(4, "little")
        stats += entry
    assert shuffle.merge_stats(db, sd, bytes(stats)) == 2
    assert (a.playcount, a.skipcount, int.from_bytes(a.hdr[0x58:0x5C], "little")) == (2, 1, 1234)
    assert (c.playcount, c.bookmark_time) == (1, 5000)
    stats[0] = 2                            # counts that don't agree: nothing added
    assert shuffle.merge_stats(db, sd, bytes(stats)) == 0


def test_first_generation_plays():
    db, (a, _, _) = sample()
    sd = shuffle.write_itunes_sd(db, shuffle.V1)
    stats = bytearray([3, 0, 0, 0, 0, 0])
    for plays in (4, 0, 0):
        entry = bytearray(18)
        entry[0], entry[12] = 18, plays
        stats += entry
    assert shuffle.merge_stats(db, sd, bytes(stats)) == 1 and a.playcount == 4


@pytest.mark.parametrize("family_key, layout", [("shuffle_2", shuffle.V1),
                                                 ("shuffle_4", shuffle.V2)])
def test_a_shuffle_syncs_counts_plays_and_formats(tmp_path, family_key, layout):
    mount, conn = fake_ipod(tmp_path, model="xMC584"), small_library(tmp_path)
    itunes = mount / "iPod_Control" / "iTunes"
    assert sync_nano(conn, mount, family_key).added == 3
    sd = (itunes / "iTunesSD").read_bytes()
    found, paths = shuffle.sd_paths(sd)
    assert found == layout and len(paths) == 3
    assert all((mount / p.lstrip("/")).exists() for p in paths)
    # The shuffle plays the first song twice; the next sync brings that back.
    if layout == shuffle.V1:
        stats = bytearray([3, 0, 0, 0, 0, 0])
        for plays in (2, 0, 0):
            entry = bytearray(18)
            entry[0], entry[12] = 18, plays
            stats += entry
    else:
        stats = bytearray((3).to_bytes(4, "little") + bytes(4))
        for plays in (2, 0, 0):
            entry = bytearray(32)
            entry[0:4] = (32).to_bytes(4, "little")
            entry[8:12] = plays.to_bytes(4, "little")
            stats += entry
    (itunes / "iTunesStats").write_bytes(bytes(stats))
    first = mount / paths[0].lstrip("/")
    before = conn.execute("SELECT SUM(play_count) FROM tracks").fetchone()[0]
    report = sync_nano(conn, mount, family_key)
    assert report.added == 0
    assert conn.execute("SELECT SUM(play_count) FROM tracks").fetchone()[0] == before + 2
    assert not (itunes / "iTunesStats").exists()                # counted once only
    assert first.exists()
    # Format iPod: an empty iTunesSD, and the songs gone.
    format_ipod.format_ipod(the_ipod(mount, family_key))
    assert shuffle.sd_paths((itunes / "iTunesSD").read_bytes()) == (layout, [])
    assert not list((mount / "iPod_Control" / "Music").rglob("*.mp3"))
