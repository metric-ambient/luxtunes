"""Restore from Firmware's file check (core/ipod/firmware.py): which file an iPod
needs, where to download it, and that the one chosen is the genuine one for it."""

import dataclasses
import hashlib
from types import SimpleNamespace
from urllib.parse import quote

from luxtunes.core.ipod import firmware, models


def ipod(family_key, sysinfo=None):
    return SimpleNamespace(identity=models.Identity(family_key, models.FAMILIES[family_key]),
                           sysinfo=sysinfo or {})


def test_every_family_has_firmware_and_the_table_is_consistent():
    numbers = [f.updater_family for f in firmware.FIRMWARE]
    files = [f.file_name for f in firmware.FIRMWARE]
    assert len(files) == len(set(files)) and len({f.sha1 for f in firmware.FIRMWARE}) == len(files)
    for family_key, families in firmware.FAMILIES.items():
        assert family_key in models.FAMILIES
        assert all(n in numbers for n in families)
    for f in firmware.FIRMWARE:
        assert len(f.sha1) == 40 and int(f.sha1, 16) >= 0 and f.size > 0
        assert len(f.sha256) == 64 and int(f.sha256, 16) >= 0
        assert f.file_name.startswith("iPod_") and f.file_name.endswith(".ipsw")
        assert f.archive_path.count("/") == 1 and f.archive_path.endswith(".ipsw")
    # The archive keeps every file under Apple's name but one, saved as "…1.1.0".
    renamed = [f.archive_path for f in firmware.FIRMWARE
               if not f.archive_path.endswith("/" + f.file_name)]
    assert renamed == ["24 6g/iPod_24.1.1.0.ipsw"]
    assert len({f.sha256 for f in firmware.FIRMWARE}) == len(files)
    used = {n for families in firmware.FAMILIES.values() for n in families}
    assert used == set(numbers)                       # none left unreachable


def test_firmware_is_named_by_ipod_and_version():
    video = [f for f in firmware.FIRMWARE if f.file_name == "iPod_13.1.3.ipsw"][0]
    assert video.label == "iPod (5th generation) 1.3"


def test_the_ipod_says_which_hardware_it_is():
    assert firmware.updater_family({"updaterFamilyID": "35"}) == 35
    assert firmware.updater_family({"UpdaterFamilyID": "0x26"}) == 38
    assert firmware.updater_family({"ModelNumStr": "xB147"}) is None
    exact = firmware.firmware_for(ipod("classic_3", {"updaterFamilyID": "38"}))
    assert [f.file_name for f in exact] == ["iPod_38.2.0.5.ipsw"]
    both = firmware.firmware_for(ipod("classic_3"))
    assert [f.version for f in both] == ["2.0.4", "2.0.5"]                     # the newest of each
    every = firmware.all_firmware_for(ipod("video_1", {"updaterFamilyID": "13"}))
    assert [f.file_name for f in every] == ["iPod_13.1.2.1.ipsw", "iPod_13.1.3.ipsw",
                                            "iPod_20.1.2.1.ipsw", "iPod_20.1.3.ipsw"]
    assert firmware.firmware_for(ipod("touch")) == []


def test_the_same_firmware_under_another_id_is_offered_once():
    """iPod_13 and iPod_20 hold the same firmware: one download, both accepted."""
    assert [f.file_name for f in firmware.firmware_for(ipod("video_1"))] == ["iPod_13.1.3.ipsw"]
    rev_a = ipod("video_1", {"updaterFamilyID": "20"})
    assert [f.file_name for f in firmware.firmware_for(rev_a)] == ["iPod_20.1.3.ipsw"]
    assert "iPod_13.1.3.ipsw" in [f.file_name for f in firmware.all_firmware_for(rev_a)]
    video = [f.file_name for f in firmware.firmware_for(ipod("video"))]
    assert video == ["iPod_13.1.3.ipsw", "iPod_25.1.3.ipsw"]          # the 5.5th is its own
    shuffle = [f.file_name for f in firmware.firmware_for(ipod("shuffle_2"))]
    assert shuffle == ["iPod_130.1.0.4.ipsw"]
    for group in firmware.TWINS:                  # twins share their newest version
        assert len({firmware._BY_FAMILY[n][-1].version for n in group}) == 1


def test_each_file_has_its_own_download_link():
    for f in firmware.FIRMWARE:
        assert f.url.startswith(firmware.ARCHIVE) and " " not in f.url
        assert f.url == firmware.ARCHIVE + quote(f.archive_path)
    video = [f for f in firmware.FIRMWARE if f.file_name == "iPod_13.1.3.ipsw"][0]
    folder = video.archive_path.split("/")[0]
    assert video.url == firmware.ARCHIVE + quote(folder) + "/iPod_13.1.3.ipsw"


def fake_release(tmp_path, monkeypatch, family=901, family_key="nano_3", data=b"firmware!"):
    """A made-up iPod family with two versions; returns the older one's file."""
    path = tmp_path / "iPod_901.1.0.ipsw"
    path.write_bytes(data)
    older = firmware.Firmware(family, "iPod test", "1.0", path.name,
                              hashlib.sha1(data).hexdigest(), hashlib.sha256(data).hexdigest(),
                              len(data), "901 test/" + path.name)
    newer = firmware.Firmware(family, "iPod test", "1.1", "iPod_901.1.1.ipsw", "0" * 40, "0" * 64,
                              12345, "901 test/iPod_901.1.1.ipsw")
    monkeypatch.setattr(firmware, "FIRMWARE", firmware.FIRMWARE + (older, newer))
    monkeypatch.setitem(firmware._BY_FAMILY, family, [older, newer])
    monkeypatch.setitem(firmware.FAMILIES, family_key, (family,))
    return path, older


def test_the_genuine_file_is_accepted_even_an_older_version(tmp_path, monkeypatch):
    path, older = fake_release(tmp_path, monkeypatch)
    assert [f.version for f in firmware.firmware_for(ipod("nano_3"))] == ["1.1"]   # offered
    assert firmware.check_file(ipod("nano_3"), path) == (older, "")             # still taken


def test_a_changed_or_wrong_file_is_refused(tmp_path, monkeypatch):
    path, fake = fake_release(tmp_path, monkeypatch)
    path.write_bytes(b"firmware?")                       # same size, different bytes
    found, why = firmware.check_file(ipod("nano_3"), path)
    assert found is None and "is not the genuine firmware" in why
    path.write_bytes(b"short")
    assert "does not recognize this file" in firmware.check_file(ipod("nano_3"), path)[1]
    path.write_bytes(b"firmware!")
    found, why = firmware.check_file(ipod("nano_4"), path)   # genuine, but another iPod's
    assert found is None and "made for the iPod test, not for this iPod" in why
    assert "needs iPod nano (4th generation) 1.0.4 (or an older version)" in why
    assert "could not be read" in firmware.check_file(ipod("nano_3"), tmp_path / "gone.ipsw")[1]


def test_both_checksums_must_match(tmp_path, monkeypatch):
    path, older = fake_release(tmp_path, monkeypatch)
    wrong = dataclasses.replace(older, sha256="0" * 64)     # the SHA-1 alone isn't enough
    monkeypatch.setattr(firmware, "FIRMWARE", (wrong,))
    monkeypatch.setitem(firmware._BY_FAMILY, older.updater_family, [wrong])
    assert firmware.check_file(ipod("nano_3"), path)[0] is None
    assert firmware.checksums_of(path) == (older.sha1, older.sha256)
