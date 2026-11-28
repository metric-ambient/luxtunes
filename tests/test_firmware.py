"""Restore from Firmware's file check (core/ipod/firmware.py): which file an iPod
needs, and that the one chosen is the genuine one for it."""

import hashlib
from types import SimpleNamespace

from luxtunes.core.ipod import firmware, models


def ipod(family_key, sysinfo=None):
    return SimpleNamespace(identity=models.Identity(family_key, models.FAMILIES[family_key]),
                           sysinfo=sysinfo or {})


def test_every_family_has_firmware_and_the_table_is_consistent():
    numbers = [f.updater_family for f in firmware.FIRMWARE]
    assert len(numbers) == len(set(numbers))
    for family_key, families in firmware.FAMILIES.items():
        assert family_key in models.FAMILIES
        assert all(n in numbers for n in families)
    for f in firmware.FIRMWARE:
        assert len(f.sha1) == 40 and int(f.sha1, 16) >= 0 and f.size > 0
        assert f.file_name.startswith("iPod_") and f.file_name.endswith(".ipsw")
    used = {n for families in firmware.FAMILIES.values() for n in families}
    assert used == set(numbers)                       # none left unreachable


def test_the_ipod_says_which_hardware_it_is():
    assert firmware.updater_family({"updaterFamilyID": "35"}) == 35
    assert firmware.updater_family({"UpdaterFamilyID": "0x26"}) == 38
    assert firmware.updater_family({"ModelNumStr": "xB147"}) is None
    exact = firmware.firmware_for(ipod("classic_3", {"updaterFamilyID": "38"}))
    assert [f.file_name for f in exact] == ["iPod_38.2.0.5.ipsw"]
    both = firmware.firmware_for(ipod("classic_3"))
    assert [f.version for f in both] == ["2.0.4", "2.0.5"]
    assert firmware.firmware_for(ipod("touch")) == []


def fake_release(tmp_path, monkeypatch, family=901, family_key="nano_3", data=b"firmware!"):
    path = tmp_path / "iPod_901.1.0.ipsw"
    path.write_bytes(data)
    fake = firmware.Firmware(family, "iPod test", "1.0", path.name,
                             hashlib.sha1(data).hexdigest(), len(data))
    monkeypatch.setattr(firmware, "FIRMWARE", firmware.FIRMWARE + (fake,))
    monkeypatch.setitem(firmware._BY_FAMILY, family, fake)
    monkeypatch.setitem(firmware.FAMILIES, family_key, (family,))
    return path, fake


def test_the_genuine_file_is_accepted(tmp_path, monkeypatch):
    path, fake = fake_release(tmp_path, monkeypatch)
    assert firmware.check_file(ipod("nano_3"), path) == (fake, "")


def test_a_changed_or_wrong_file_is_refused(tmp_path, monkeypatch):
    path, fake = fake_release(tmp_path, monkeypatch)
    path.write_bytes(b"firmware?")                       # same size, different bytes
    found, why = firmware.check_file(ipod("nano_3"), path)
    assert found is None and "isn't the genuine firmware" in why
    path.write_bytes(b"short")
    assert "isn't one of Apple's" in firmware.check_file(ipod("nano_3"), path)[1]
    path.write_bytes(b"firmware!")
    found, why = firmware.check_file(ipod("nano_4"), path)   # genuine, but another iPod's
    assert found is None and "for the iPod test, not this iPod" in why
    assert "iPod_31.1.0.4.ipsw" in why
    assert "couldn't be read" in firmware.check_file(ipod("nano_3"), tmp_path / "gone.ipsw")[1]
