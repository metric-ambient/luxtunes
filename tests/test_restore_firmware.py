"""Restore from Firmware's writing (core/ipod/restore.py): the firmware image
taken from the .ipsw, and the writer program, run on a made-up iPod disk (a
disk image file) instead of a real iPod."""

import hashlib
import json
import struct
import subprocess
import sys
import zipfile

import pytest

from luxtunes.core.ipod import firmware, restore

START, COUNT = 63, 4096                     # the firmware partition, in 512-byte sectors


def image(version: bytes, size=200_000) -> bytes:
    data = bytearray(size)
    data[0:4] = restore.HEADER
    data[restore.MAGIC_AT:restore.MAGIC_AT + 4] = restore.MAGIC
    data[0x200:0x200 + len(version)] = version
    return bytes(data)


def disk(tmp_path, old=None, kind=0, mac=False):
    """A made-up iPod disk: an MBR, the firmware partition (type 0) holding the
    old firmware, then a music partition (FAT32)."""
    data = bytearray((START + COUNT + 100) * 512)
    if mac:
        data[0:2] = b"ER"
    else:
        struct.pack_into("<B", data, 446 + 4, kind)
        struct.pack_into("<II", data, 446 + 8, START, COUNT)
        struct.pack_into("<B", data, 462 + 4, 0x0B)
        struct.pack_into("<II", data, 462 + 8, START + COUNT, 100)
        data[510:512] = b"\x55\xaa"
    old = image(b"old firmware") if old is None else old
    data[START * 512:START * 512 + len(old)] = old
    path = tmp_path / "ipod-disk.img"
    path.write_bytes(bytes(data))
    return path


def run(tmp_path, disk_path, new, sha256=None):
    image_path = tmp_path / "Firmware-new"
    image_path.write_bytes(new)
    writer = restore._writer_file(tmp_path)
    report = tmp_path / "report.json"
    subprocess.run([sys.executable, "-I", str(writer), "--disk", str(disk_path),
                    "--image", str(image_path),
                    "--sha256", sha256 or hashlib.sha256(new).hexdigest(),
                    "--report", str(report)], check=True)
    return json.loads(report.read_text())


def test_the_firmware_is_written_to_the_firmware_partition_only(tmp_path):
    path = disk(tmp_path)
    before = path.read_bytes()
    new = image(b"new firmware", 150_123)                  # not a whole number of sectors
    assert run(tmp_path, path, new) == {"ok": True, "message": "The firmware was written."}
    after = path.read_bytes()
    at = START * 512
    assert after[at:at + len(new)] == new
    padded_end = at + -(-len(new) // 512) * 512
    assert after[len(new) + at:padded_end] == bytes(padded_end - at - len(new))
    assert after[:at] == before[:at] and after[padded_end:] == before[padded_end:]


@pytest.mark.parametrize("change, words", [
    (dict(old=bytes(1000)), "does not hold Apple's firmware header"),
    (dict(kind=0x0B), "no firmware partition"),
    (dict(mac=True), "formatted for Mac"),
])
def test_another_disk_is_never_written(tmp_path, change, words):
    path = disk(tmp_path, **change)
    before = path.read_bytes()
    result = run(tmp_path, path, image(b"new firmware"))
    assert not result["ok"] and words in result["message"]
    assert "Nothing was written" in result["message"] and path.read_bytes() == before


def test_a_changed_or_too_large_image_is_refused(tmp_path):
    path = disk(tmp_path)
    before = path.read_bytes()
    result = run(tmp_path, path, image(b"new"), sha256="0" * 64)
    assert not result["ok"] and "changed after LuxTunes checked it" in result["message"]
    result = run(tmp_path, path, image(b"new", COUNT * 512 + 1))
    assert not result["ok"] and "larger than" in result["message"]
    assert path.read_bytes() == before


def test_the_image_comes_out_of_the_ipsw(tmp_path):
    ipsw = tmp_path / "iPod_13.1.3.ipsw"
    with zipfile.ZipFile(ipsw, "w") as archive:
        archive.writestr("Firmware-13.6.3", image(b"x"))
        archive.writestr("manifest.plist", "<plist/>")
    video = [f for f in firmware.FIRMWARE if f.file_name == "iPod_13.1.3.ipsw"][0]
    out = restore.extract_image(ipsw, video, tmp_path)
    assert out.name == "Firmware-13.6.3" and out.read_bytes() == image(b"x")
    with zipfile.ZipFile(ipsw, "w") as archive:
        archive.writestr("Firmware-13.6.3", b"not firmware")
    with pytest.raises(restore.RestoreError):
        restore.extract_image(ipsw, video, tmp_path)


def test_which_ipods_luxtunes_restores():
    by_family = {f.updater_family: f for f in firmware.FIRMWARE}
    assert restore.can_restore(by_family[13]) and restore.can_restore(by_family[25])
    assert restore.can_restore(by_family[14]) and restore.can_restore(by_family[7])
    for later in (19, 24, 26, 35, 130, 132):              # restore mode over USB only
        assert not restore.can_restore(by_family[later])
    assert restore.RESTORABLE <= set(by_family)
