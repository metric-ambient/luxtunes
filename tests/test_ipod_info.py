"""The iPod details helper (core/ipod/ipod_info.py): what it saves, and how
LuxTunes reads an iPod's serial number, software version, and generation from it."""

import plistlib
import shutil
from collections import namedtuple

from luxtunes.core.ipod import device, ipod_info, models
from test_ipod_core import make_ipod

DETAILS = {"SerialNumber": "8K1234ABCDE", "FireWireGUID": "000A2700211A5C80",
           "VisibleBuildID": 0x02058000, "UpdaterFamilyID": 35, "FamilyID": 35}


def helper_namespace():
    namespace = {"__name__": "luxtunes_ipod_info_helper"}
    exec(compile(ipod_info.HELPER, "luxtunes-ipod-info", "exec"), namespace)
    return namespace


def test_the_helper_keeps_only_the_property_list():
    plist_in = helper_namespace()["plist_in"]
    xml = plistlib.dumps(DETAILS)
    assert plist_in(b"\x00\x01junk" + xml + b"\x00\x00") == xml.rstrip()
    assert plist_in(b"no xml here") is None


def test_the_helper_checks_what_udev_hands_it():
    main = helper_namespace()["main"]
    import sys
    for args in (["/dev/sdb", "../../etc"], ["/dev/../etc/passwd", "000A2700211A5C80"], []):
        old, sys.argv = sys.argv, ["luxtunes-ipod-info", *args]
        try:
            assert main() == 2
        finally:
            sys.argv = old


def test_the_rule_runs_the_helper_for_apple_disks_only():
    assert 'ENV{ID_VENDOR_ID}=="05ac"' in ipod_info.RULE
    assert f'RUN+="{ipod_info.HELPER_PATH} %N $env{{ID_SERIAL_SHORT}}"' in ipod_info.RULE


def test_published_details(tmp_path, monkeypatch):
    monkeypatch.setattr(ipod_info, "PUBLISHED", tmp_path)
    monkeypatch.setattr(ipod_info, "LINUX", True)
    (tmp_path / "000A2700211A5C80.xml").write_bytes(plistlib.dumps(DETAILS))
    assert ipod_info.published("000a2700211a5c80")["SerialNumber"] == "8K1234ABCDE"
    assert ipod_info.published("../../etc/passwd") == {}
    (tmp_path / "000A270000000000.xml").write_bytes(b"not a plist")
    assert ipod_info.published("000A270000000000") == {}


def test_an_ipod_reads_its_details_from_the_helper(tmp_path, monkeypatch):
    """A classic whose SysInfo has only the old stand-in model number: with the
    helper's details it shows its serial number, software version, and generation."""
    mount, mounts = make_ipod(tmp_path)
    (mount / "iPod_Control" / "Device" / "SysInfo").write_text(
        "FirewireGuid: 0x000A2700211A5C80\nModelNumStr: xB147\n")
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(device, "usb_details", lambda node: ("1261", "000A2700211A5C80"))
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(159_760_000_000, 0, 0))
    monkeypatch.setattr(ipod_info, "published",
                        lambda guid: DETAILS if guid.upper() == "000A2700211A5C80" else {})
    [ipod] = device.find_ipods(mounts)
    assert ipod.serial == "8K1234ABCDE" and ipod.software_version == "2.0.5"
    assert ipod.model_name == "iPod classic (7th generation)" and ipod.identity.capacity_gb == 160
    assert ipod.key == "000A2700211A5C80"


def test_the_generation_from_the_updater_family():
    assert models.family_from_updater("classic", 24) == "classic_1"
    assert models.family_from_updater("classic", "0x23") == "classic_3"
    assert models.family_from_updater("classic_1", 35) is None      # already exact
    assert models.family_from_updater("classic", 7) is None          # a mini's, not a classic's
    assert models.family_from_updater("classic", None) is None
