"""The Mac's parts: drives, USB devices, audio CDs, phones over MTP, the
Trash, folders, and updates. These run anywhere: the system's answers (the
mount command, the I/O Registry, a CD's folder, libmtp) are stand-ins."""

from __future__ import annotations

import ctypes
import os
import struct
import threading

import pytest

from luxtunes.core import cd, cd_mac, mac_devices, paths, trash, updater
from luxtunes.core.android import mtp, phonepath
from luxtunes.core.ipod import device as ipod_device


# ---- Drives and USB devices -------------------------------------------------------------

MOUNT_OUTPUT = """\
/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)
devfs on /dev (devfs, local, nobrowse)
/dev/disk4s2 on /Volumes/MY IPOD (msdos, local, nodev, nosuid, noowners, noatime, fskit)
/dev/disk5 on /Volumes/Audio CD (cddafs, local, nodev, nosuid, read-only, noowners)
map auto_home on /System/Volumes/Data/home (autofs, automounted, nobrowse)
"""


def test_the_mount_commands_lines_are_read():
    found = mac_devices.parse_mount(MOUNT_OUTPUT)
    assert ("/dev/disk4s2", "/Volumes/MY IPOD", "msdos") in found
    assert ("/dev/disk5", "/Volumes/Audio CD", "cddafs") in found
    assert ("map auto_home", "/System/Volumes/Data/home", "autofs") in found


def test_a_partitions_disk():
    assert mac_devices.whole_disk("/dev/disk4s2") == "/dev/disk4"
    assert mac_devices.whole_disk("/dev/disk12") == "/dev/disk12"


def test_an_ipod_is_found_among_the_usb_devices():
    devices = [{"idVendor": 0x05AC, "idProduct": 0x1261, "USB Product Name": "iPod",
                "USB Serial Number": "000A27001A2B3C4D"},
               {"idVendor": 0x05AC, "idProduct": 0x0250, "USB Product Name": "Keyboard"},
               {"idVendor": 0x18D1, "idProduct": 0x4EE1, "USB Product Name": "Pixel"}]
    assert mac_devices.ipod_usb_details(devices) == ("1261", "000A27001A2B3C4D")
    two = devices + [{"idVendor": 0x05AC, "idProduct": 0x1209, "USB Product Name": "iPod"}]
    assert mac_devices.ipod_usb_details(two) == ("", "")          # (which one? neither)


def test_the_ipods_drive_is_found_on_a_mac(tmp_path, monkeypatch):
    ipod = tmp_path / "MY IPOD"
    (ipod / "iPod_Control" / "iTunes").mkdir(parents=True)
    monkeypatch.setattr(ipod_device, "MAC", True)
    monkeypatch.setattr(ipod_device, "WINDOWS", False)
    monkeypatch.setattr(mac_devices, "mounts", lambda: [("/dev/disk4s2", str(ipod), "msdos")])
    monkeypatch.setattr(mac_devices, "ipod_usb_details", lambda: ("1261", "000A27001A2B3C4D"))
    found = ipod_device.find_ipods()
    assert [i.mountpoint for i in found] == [str(ipod)]
    assert found[0].format_name == "Windows"
    assert found[0].firewire_guid == "000A27001A2B3C4D"
    assert ipod_device.unmounted_ipod_partitions() == []
    assert ipod_device.apple_usb_connected() is False


def test_lsof_says_who_is_using_a_drive():
    output = "p412\ncFinder\nn/Volumes/MY IPOD\np900\ncPreview\nfcwd\nn/Volumes/MY IPOD/Photos\n"
    assert ipod_device.parse_lsof(output) == [(412, "Finder", "/Volumes/MY IPOD"),
                                              (900, "Preview", "/Volumes/MY IPOD/Photos")]
    assert ipod_device.is_busy_error("Unmount of disk4 failed: at least one volume could not "
                                     "be unmounted: dissented by PID 412 (Finder)")


# ---- Audio CDs ---------------------------------------------------------------------------

def _msf(lba: int) -> tuple[int, int, int]:
    lba += 150
    return lba // (75 * 60), lba // 75 % 60, lba % 75


def raw_toc(tracks: list[tuple[int, int, bool]], leadouts: list[int]) -> bytes:
    """A raw full table of contents: (number, start, data) tracks, a lead-out per session."""
    entries = b""
    for number, lba, data in tracks:
        entries += bytes([1, 0x10 | (4 if data else 0), 0, number, 0, 0, 0, 0, *_msf(lba)])
    for session, lba in enumerate(leadouts, 1):
        entries += bytes([session, 0x10, 0, 0xA2, 0, 0, 0, 0, *_msf(lba)])
    entries += bytes([1, 0x50, 0, 0xB0, 1, 2, 3, 0, 4, 5, 6])          # (ADR 5: skipped)
    return struct.pack(">HBB", len(entries) + 2, 1, len(leadouts)) + entries


def test_the_raw_table_of_contents_is_read():
    data = raw_toc([(1, 0, False), (2, 15000, False), (3, 30000, False)], [45000])
    entries = cd_mac.parse_raw_toc(data)
    assert entries == [(1, 0, False), (2, 15000, False), (3, 30000, False), (0xAA, 45000, False)]
    toc = cd.toc_from_entries(entries)
    assert toc.offsets == [150, 15150, 30150] and toc.leadout == 45150


def test_a_cd_extras_data_session_is_left_out():
    data = raw_toc([(1, 0, False), (2, 20000, False), (3, 52000, True)], [40000, 70000])
    toc = cd.toc_from_entries(cd_mac.parse_raw_toc(data))
    assert toc.last == 2 and toc.leadout == 52000 - cd.DATA_GAP + 150


def test_the_table_of_contents_in_words_is_read_too():
    sessions = [{"First Track": 1, "Last Track": 2, "Leadout Block": 30000,
                 "Track Array": [{"Point": 2, "Start Block": 12000, "Data": False},
                                 {"Point": 1, "Start Block": 0, "Data": False}]}]
    assert cd_mac.parse_sessions(sessions) == [(1, 0, False), (2, 12000, False),
                                               (0xAA, 30000, False)]


def aiff(path, samples: list[int], chunks_before: bytes = b"") -> None:
    """A 16-bit stereo AIFF file holding these samples (big-endian, as a CD's folder has them)."""
    sound = struct.pack(f">{len(samples)}h", *samples)
    comm = b"COMM" + struct.pack(">I", 18) + struct.pack(">hIh", 2, len(samples) // 2, 16) + \
        bytes.fromhex("400EAC44000000000000")
    ssnd = b"SSND" + struct.pack(">I", len(sound) + 8) + struct.pack(">II", 0, 0) + sound
    body = b"AIFF" + comm + chunks_before + ssnd
    path.write_bytes(b"FORM" + struct.pack(">I", len(body)) + body)


def audio_cd(tmp_path, monkeypatch, sectors=(3, 2)) -> tuple[str, dict]:
    folder = tmp_path / "Audio CD"
    folder.mkdir()
    samples = {}
    for number, count in enumerate(sectors, 1):
        values = [(i * 37 + number) % 30000 - 15000 for i in range(count * 2352 // 2)]
        samples[number] = values
        aiff(folder / f"{number} Audio Track.aiff", values,
             chunks_before=b"NAME\x00\x00\x00\x03abc\x00" if number == 2 else b"")
    (folder / "notes.txt").write_text("not a track")
    monkeypatch.setattr(cd, "MAC", True)
    monkeypatch.setattr(cd, "WINDOWS", False)
    monkeypatch.setattr(cd_mac, "discs", lambda: {"/dev/disk5": str(folder)})
    return str(folder), samples


def test_a_mounted_audio_cd_is_found_and_its_tracks_listed(tmp_path, monkeypatch):
    folder, _ = audio_cd(tmp_path, monkeypatch)
    assert cd.drives() == ["/dev/disk5"]
    assert cd.audio_disc_present("/dev/disk5")
    assert not cd.audio_disc_present("/dev/disk9")
    assert cd.drive_status("/dev/disk5") == cd.CDS_DISC_OK
    assert cd.ripper_ready()
    assert sorted(cd_mac.track_files(folder)) == [1, 2]
    # No .TOC.plist: worked out from the tracks' sizes.
    toc = cd.read_toc("/dev/disk5")
    assert toc.offsets == [150, 153] and toc.leadout == 155


def test_the_cds_toc_plist_is_used(tmp_path, monkeypatch):
    import plistlib
    folder, _ = audio_cd(tmp_path, monkeypatch)
    data = raw_toc([(1, 0, False), (2, 3, False)], [5])
    with open(os.path.join(folder, cd_mac.TOC_FILE), "wb") as handle:
        plistlib.dump({"Format 0x02 TOC Data": data, "Sessions": []}, handle)
    toc = cd.read_toc("/dev/disk5")
    assert toc.offsets == [150, 153] and toc.leadout == 155


def test_a_track_is_read_little_endian(tmp_path, monkeypatch):
    _, samples = audio_cd(tmp_path, monkeypatch)
    rip = cd_mac.Rip("/dev/disk5", 2)
    data = b""
    while chunk := rip.stdout.read1():
        data += chunk
    assert rip.wait() == 0
    assert data == struct.pack(f"<{len(samples[2])}h", *samples[2])
    assert cd.guess_byte_order(data) == "little"
    with pytest.raises(OSError):
        cd_mac.Rip("/dev/disk5", 7)


def test_stopping_a_track_partway(tmp_path, monkeypatch):
    audio_cd(tmp_path, monkeypatch, sectors=(200,))
    rip = cd_mac.Rip("/dev/disk5", 1)
    assert rip.read1()
    rip.kill()
    assert rip.poll() == -1 and rip.read1() == b""


# ---- Folders, the Trash, and updates -----------------------------------------------------

def test_a_macs_folders(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "MAC", True)
    monkeypatch.setattr(paths, "WINDOWS", False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert paths.data_home() == tmp_path / "Library" / "Application Support"
    assert paths.cache_home() == tmp_path / "Library" / "Caches"
    from luxtunes.core import db
    assert db.default_db_path() == tmp_path / "Music" / "LuxTunes" / "library.db"


def test_homebrews_folders_are_added_to_path(monkeypatch, tmp_path):
    brew = tmp_path / "brew-bin"
    brew.mkdir()
    monkeypatch.setattr(paths, "MAC", True)
    monkeypatch.setattr(paths, "MAC_TOOL_FOLDERS", (str(brew), str(tmp_path / "missing")))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    paths.add_mac_tool_folders()
    assert os.environ["PATH"] == f"/usr/bin:/bin:{brew}"
    paths.add_mac_tool_folders()
    assert os.environ["PATH"] == f"/usr/bin:/bin:{brew}"


def test_the_trash_on_a_mac(tmp_path, monkeypatch):
    song = tmp_path / "a.mp3"
    song.write_bytes(b"x")
    monkeypatch.setattr(trash, "MAC", True)
    monkeypatch.setattr(trash, "WINDOWS", False)

    def moved(path):
        os.remove(path)
        return None
    monkeypatch.setattr(mac_devices, "move_to_trash", moved)
    assert trash.move_to_trash(str(song)) is None
    song.write_bytes(b"x")
    monkeypatch.setattr(mac_devices, "move_to_trash",
                        lambda path: "The volume doesn't support the Trash.")
    assert trash.move_to_trash(str(song))[0] == trash.NO_TRASH
    monkeypatch.setattr(mac_devices, "move_to_trash", lambda path: "Permission denied")
    assert trash.move_to_trash(str(song)) == (trash.FAILED, "Permission denied")


def test_the_mac_update_for_this_processor(monkeypatch):
    assets = [updater.Asset(name, f"https://github.com/x/{name}", 10, "")
              for name in ("LuxTunes-x86_64.AppImage", "LuxTunes-macOS-arm64.zip",
                           "LuxTunes-macOS-x86_64.zip", "luxtunes-1.0-py3-none-any.whl")]
    release = updater.Release("1.0", "v1.0", "", "", assets)
    monkeypatch.setattr(updater.platform, "machine", lambda: "arm64")
    assert release.asset("mac").name == "LuxTunes-macOS-arm64.zip"
    monkeypatch.setattr(updater.platform, "machine", lambda: "x86_64")
    assert release.asset("mac").name == "LuxTunes-macOS-x86_64.zip"


def test_only_luxtunes_is_swapped_in(tmp_path):
    import plistlib
    contents = tmp_path / "LuxTunes.app" / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    with pytest.raises(updater.UpdateError):
        updater.unpacked_mac_app(tmp_path)
    (contents / "MacOS" / "LuxTunes").write_bytes(b"\xcf\xfa\xed\xfe")
    with open(contents / "Info.plist", "wb") as handle:
        plistlib.dump({"CFBundleIdentifier": "com.example.other"}, handle)
    with pytest.raises(updater.UpdateError):
        updater.unpacked_mac_app(tmp_path)
    with open(contents / "Info.plist", "wb") as handle:
        plistlib.dump({"CFBundleIdentifier": updater.MAC_BUNDLE_ID}, handle)
    assert updater.unpacked_mac_app(tmp_path) == tmp_path / "LuxTunes.app"


def test_the_bundle_id_matches_the_build():
    from pathlib import Path
    build = Path(__file__).resolve().parents[1] / "packaging" / "macos" / "build.py"
    assert f'BUNDLE_ID = "{updater.MAC_BUNDLE_ID}"' in build.read_text()


# ---- Phones over MTP, with a stand-in libmtp ------------------------------------------------

class FakeLib:
    """libmtp's calls, answered from a dictionary of objects: id -> (storage,
    parent, name, folder, data)."""

    def __init__(self):
        self.storage = mtp._Storage(id=0x10001, MaxCapacity=64_000_000_000,
                                    FreeSpaceInBytes=10_000_000_000,
                                    StorageDescription=b"Internal shared storage")
        self.device = mtp._Device(storage=ctypes.pointer(self.storage))
        self.objects = {5: (0x10001, mtp.ROOT, "Music", True, b""),
                        6: (0x10001, 5, "old.mp3", False, b"old")}
        self.next_id = 100
        self.fail_send = False
        self._keep = []

    def LIBMTP_Get_Storage(self, device, sort):
        return 0

    def LIBMTP_Clear_Errorstack(self, device):
        pass

    def LIBMTP_Get_Errorstack(self, device):
        error = mtp._Error(errornumber=1, error_text=b"PTP: the phone said no")
        self._keep.append(error)
        return ctypes.pointer(error)

    def LIBMTP_Get_Files_And_Folders(self, device, storage, parent):
        head = None
        for object_id, (s, p, name, folder, data) in sorted(self.objects.items(), reverse=True):
            if s != storage or p != parent:
                continue
            entry = mtp._File(item_id=object_id, parent_id=p, storage_id=s,
                              filename=name.encode(), filesize=len(data),
                              modificationdate=1_700_000_000,
                              filetype=mtp.FILETYPE_FOLDER if folder else 2)
            entry.next = head if head is not None else ctypes.POINTER(mtp._File)()
            self._keep.append(entry)
            head = ctypes.pointer(entry)
        return head if head is not None else ctypes.POINTER(mtp._File)()

    def LIBMTP_destroy_file_t(self, entry):
        pass

    def LIBMTP_Get_File_To_File_Descriptor(self, device, object_id, fd, callback, data):
        os.write(fd, self.objects[object_id][4])
        return 0

    def LIBMTP_Send_File_From_File_Descriptor(self, device, fd, info, callback, data):
        info = info._obj
        sent = b""
        while chunk := os.read(fd, 4):
            sent += chunk
            if callback(len(sent), info.filesize, None):
                self.objects[self.next_id] = (info.storage_id, info.parent_id,
                                              info.filename.decode(), False, sent)
                self.next_id += 1
                return -1
        if self.fail_send:
            return -1
        self.objects[self.next_id] = (info.storage_id, info.parent_id, info.filename.decode(),
                                      False, sent)
        info.item_id = self.next_id
        self.next_id += 1
        return 0

    def LIBMTP_Create_Folder(self, device, name, parent, storage):
        self.objects[self.next_id] = (storage, parent, name.decode(), True, b"")
        self.next_id += 1
        return self.next_id - 1

    def LIBMTP_Delete_Object(self, device, object_id):
        del self.objects[object_id]
        return 0


@pytest.fixture
def phone(monkeypatch):
    fake = FakeLib()
    monkeypatch.setattr(mtp, "library", lambda: fake)
    backend = mtp.MtpBackend(ctypes.pointer(fake.device), (1, 4), "Example", "Phone 8",
                             "ABC123")
    phonepath.register(backend.key, backend)
    yield fake, phonepath.PhonePath(phonepath.PREFIX + backend.key + "/Internal shared storage")
    phonepath.unregister(backend.key)


def test_a_phones_storage_and_files(phone):
    fake, root = phone
    assert root.is_dir()
    assert phonepath.listdir(root) == ["Music"]
    assert (root / "music" / "OLD.mp3").read_bytes() == b"old"       # (names ignore case)
    assert phonepath.disk_usage(root) == (64_000_000_000, 10_000_000_000)
    assert not (root / "Music" / "missing.mp3").exists()


def test_writing_folders_and_files_on_a_phone(phone, tmp_path):
    fake, root = phone
    (root / "LuxTunes" / "Music" / "An Artist").mkdir(parents=True)
    (root / "LuxTunes" / "playlists.txt").write_text("a list")
    assert (root / "LuxTunes" / "playlists.txt").read_text() == "a list"
    song = tmp_path / "song.mp3"
    song.write_bytes(b"0123456789")
    told = []
    target = root / "LuxTunes" / "Music" / "An Artist" / "song.mp3"
    backend, parts = target._split()
    with open(song, "rb") as source:
        backend.write(parts, source, 10, progress=lambda *a: told.append(a))
    assert target.read_bytes() == b"0123456789"
    assert told[-1] == (10, 10, True)
    with pytest.raises(FileExistsError):
        target.copy_from(str(song))
    with pytest.raises(OSError):
        (root / "LuxTunes" / "Music").rmdir()                     # not empty
    target.unlink()
    (root / "LuxTunes" / "Music" / "An Artist").rmdir()
    assert phonepath.listdir(root / "LuxTunes" / "Music") == []


def test_stopping_a_copy_to_a_phone(phone, tmp_path):
    fake, root = phone
    from luxtunes.core.ipod.sync import SyncCancelled
    song = tmp_path / "song.mp3"
    song.write_bytes(b"x" * 40)
    stop = threading.Event()
    target = root / "Music" / "big.mp3"
    backend, parts = target._split()
    with open(song, "rb") as source, pytest.raises(SyncCancelled):
        backend.write(parts, source, 40, stop=stop,
                      progress=lambda sent, size, finishing: stop.set())
    assert not target.exists()                                    # (the partial copy is gone)


def test_a_failed_copy_says_what_the_phone_said(phone):
    fake, root = phone
    fake.fail_send = True
    with pytest.raises(OSError, match="the phone said no"):
        (root / "Music" / "new.txt").write_bytes(b"data")
    assert not (root / "Music" / "new.txt").exists()


def test_a_phone_that_could_not_be_opened_is_reported(monkeypatch):
    monkeypatch.setattr(mtp, "_busy", {(1, 4): "Example Phone"})
    assert mtp.problems() == [mtp.BUSY_PROBLEM.format(name="Example Phone")]
    from luxtunes.core.android import device
    monkeypatch.setattr(device, "MAC", True)
    assert device.problems() == mtp.problems()
    assert device.unmounted_phones() == []


def test_phones_are_found_opened_and_let_go(monkeypatch):
    fake = FakeLib()
    monkeypatch.setattr(mtp, "library", lambda: fake)
    for name, value in (("_backends", {}), ("_busy", {}), ("_ejected", set()),
                        ("_last_fingerprint", None), ("_last_look", 0.0)):
        monkeypatch.setattr(mtp, name, value)
    plugged = {"usb": "one", "devices": {(1, 4): "raw phone", (1, 6): "raw busy"}}
    monkeypatch.setattr(mac_devices, "usb_fingerprint", lambda: plugged["usb"])
    monkeypatch.setattr(mtp, "_detect_now", lambda: dict(plugged["devices"]))
    monkeypatch.setattr(mtp, "_raw_name", lambda raw: "Example Tablet")

    def opened(where, raw):
        if raw == "raw busy":
            return None
        return mtp.MtpBackend(ctypes.pointer(fake.device), where, "Example", "Phone 8", "ABC123")
    monkeypatch.setattr(mtp, "_open_now", opened)
    released = []
    monkeypatch.setattr(mtp.MtpBackend, "close", lambda self: released.append(self.key))
    phones = mtp.find_phones()
    assert [(p.name, p.key, sorted(p.storages)) for p in phones] == \
        [("Phone 8", "android:ABC123", ["Internal shared storage"])]
    assert mtp.problems() == [mtp.BUSY_PROBLEM.format(name="Example Tablet")]
    assert phonepath.phone_root(phones[0].storages["Internal shared storage"]).is_dir()
    # Unplugged: let go of, and no longer a problem.
    plugged.update(usb="none", devices={})
    assert mtp.phone_ids() == set() and mtp.problems() == []
    assert released == ["mtp-ABC123"]
    with pytest.raises(FileNotFoundError):
        phonepath.phone_root(phones[0].storages["Internal shared storage"]).stat()
