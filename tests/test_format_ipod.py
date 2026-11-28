"""Format iPod (core/ipod/format_ipod.py): everything synced comes off, the iPod
keeps an empty, correctly signed song list, and what isn't LuxTunes' (Rockbox,
your own files) stays. On a fake iPod in a temporary folder."""

import dataclasses

import pytest

pytest.importorskip("mutagen")

from luxtunes.core.ipod import device, format_ipod, models, rockbox
from luxtunes.core.ipod.errors import IPodDatabaseError
from luxtunes.core.ipod.itdb import hash58, hash72
from test_itdb import (GUID, backups_here, do_sync, fake_ipod, open_ipod,  # noqa: F401
                       read_library, small_library, sync_nano)


def the_ipod(mount, family_key=None):
    ipod = device.read_ipod(str(mount), "", "vfat")
    if family_key:
        ipod = dataclasses.replace(ipod, identity=models.Identity(family_key,
                                                                  models.FAMILIES[family_key]))
    return ipod


def files_under(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def test_everything_synced_comes_off_and_the_rest_stays(tmp_path):
    mount, conn = fake_ipod(tmp_path), small_library(tmp_path, with_art=True)
    do_sync(conn, mount)
    control = mount / "iPod_Control"
    assert files_under(control / "Music")
    # What the iPod and others left there...
    (control / "iTunes" / "Play Counts").write_bytes(b"x" * 100)
    (control / "iTunes" / "OTGPlaylistInfo").write_bytes(b"x" * 10)
    (mount / "Photos" / "Thumbs").mkdir(parents=True)
    (mount / "Photos" / "Photo Database").write_bytes(b"x" * 10)
    (mount / "Photos" / "Thumbs" / "F1019_1.ithmb").write_bytes(b"x" * 10)
    rockbox.write_playlists(str(mount), [("Road Mix", [])])
    # ...and what isn't LuxTunes' to take.
    (mount / ".rockbox").mkdir()
    (mount / ".rockbox" / "rockbox.ipod").write_bytes(b"rockbox")
    (mount / "Notes").mkdir()
    (mount / "Notes" / "mine.txt").write_text("my own file")
    (mount / "Playlists" / "Mine.m3u8").write_text("#EXTM3U\n/Notes/mine.txt\n")

    report = format_ipod.format_ipod(the_ipod(mount))

    assert not report.problems and report.files_removed >= 3 and report.bytes_freed > 0
    with open_ipod(mount) as ipod_db:
        assert ipod_db.tracks() == [] and len(ipod_db.playlists()) == 1   # just the main list
        assert ipod_db.name() == "IPOD"                                    # its name is kept
    data = (control / "iTunes" / "iTunesDB").read_bytes()
    assert hash58.sign(data, hash58.parse_guid(GUID)) == data            # still signed for it
    assert files_under(control / "Music") == []
    assert [p for p in (control / "Music").iterdir()]                    # the F folders stay
    assert files_under(control / "Artwork") == []
    assert not (control / "iTunes" / "Play Counts").exists()
    assert not (control / "iTunes" / "OTGPlaylistInfo").exists()
    assert not (mount / "Photos" / "Photo Database").exists()
    assert not (mount / "Photos" / "Thumbs").exists()
    assert files_under(mount / "Playlists") == ["Mine.m3u8"]             # only LuxTunes' went
    assert (mount / ".rockbox" / "rockbox.ipod").read_bytes() == b"rockbox"
    assert (mount / "Notes" / "mine.txt").read_text() == "my own file"
    assert (control / "Device" / "SysInfo").exists()

    # It syncs again from scratch.
    assert do_sync(conn, mount).added == 3


def test_a_song_list_that_wont_read_is_replaced(tmp_path):
    mount = fake_ipod(tmp_path)
    itunes = mount / "iPod_Control" / "iTunes"
    itunes.mkdir(parents=True)
    (itunes / "iTunesDB").write_bytes(b"mhbd" + b"\xff" * 200)
    with pytest.raises(IPodDatabaseError):
        open_ipod(mount)
    format_ipod.format_ipod(the_ipod(mount))
    with open_ipod(mount) as ipod_db:
        assert ipod_db.tracks() == []


@pytest.mark.parametrize("family_key", ["nano_6", "nano_7"])
def test_newer_nanos_get_an_empty_signed_library(tmp_path, family_key):
    mount, conn = fake_ipod(tmp_path, model="xMC525"), small_library(tmp_path)
    sync_nano(conn, mount, family_key)
    assert read_library(mount)[0]
    format_ipod.format_ipod(the_ipod(mount, family_key))
    titles, _, _, paths = read_library(mount)
    assert titles == [] and paths == []
    assert files_under(mount / "iPod_Control" / "Music") == []
    assert sync_nano(conn, mount, family_key).added == 3


def test_a_nano_5th_generation_keeps_its_hashinfo(tmp_path):
    mount, conn = fake_ipod(tmp_path, model="xMC031"), small_library(tmp_path)
    guid = bytes.fromhex(GUID)
    info = hash72.HashInfo.new(guid, b"0123456789ab", bytes(range(16)))
    hash_info = mount / "iPod_Control/Device/HashInfo"
    hash_info.write_bytes(info.to_bytes())
    sync_nano(conn, mount, "nano_5")
    format_ipod.format_ipod(the_ipod(mount, "nano_5"))
    assert hash_info.read_bytes() == info.to_bytes()
    assert read_library(mount)[0] == []
    assert sync_nano(conn, mount, "nano_5").added == 3              # can still be synced


def test_a_damaged_nano_5th_generation_without_its_secret_is_left_alone(tmp_path):
    mount = fake_ipod(tmp_path, model="xMC031")
    itunes = mount / "iPod_Control" / "iTunes"
    itunes.mkdir(parents=True)
    (itunes / "iTunesCDB").write_bytes(b"\xff" * 300)
    with pytest.raises(IPodDatabaseError, match="damaged"):
        format_ipod.format_ipod(the_ipod(mount, "nano_5"))
    assert (itunes / "iTunesCDB").read_bytes() == b"\xff" * 300           # nothing removed


def test_shuffles_and_touches_are_refused(tmp_path):
    mount = fake_ipod(tmp_path)
    for family_key, words in (("shuffle_2", "shuffle"), ("touch", "different way")):
        ipod = the_ipod(mount, family_key)
        assert words in format_ipod.can_format(ipod)
        with pytest.raises(IPodDatabaseError):
            format_ipod.format_ipod(ipod)
