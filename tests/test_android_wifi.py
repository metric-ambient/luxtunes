"""Wi-Fi sync (core/android/wifi.py, pairing.py and remote.py): pairing over
the USB cable, the opening message, the connection's rules, a sync started on
the phone, and every Android sync test again with the
phone reached over an encrypted connection, as the phone app reaches LuxTunes
(the phone is tests/wifi_phone.py, the app's side of
docs/wifi-sync-protocol.md, over a test folder)."""

import base64
import json
import os
import socket
import ssl
import threading
import time

import pytest

pytest.importorskip("cryptography")

import test_android                                     # noqa: E402
from luxtunes.core import db                              # noqa: E402
from luxtunes.core.android import device, pairing, phonepath, remote, sync, wifi  # noqa: E402
from luxtunes.core.ipod.sync import SyncCancelled       # noqa: E402
from wifi_phone import FakePhone, Refused               # noqa: E402

# As in test_android_phonepath.py: not about how the phone is reached.
SKIP = {"test_finds_phones_the_desktop_shows", "test_notices_a_file_transfer_device",
        "test_nothing_outside_the_luxtunes_folder_is_ever_deleted",
        "test_a_stalled_phone_stops_the_sync_cleanly",
        "test_a_library_database_that_cant_be_copied_is_a_problem_not_a_crash",
        "test_a_dropped_connection_stops_the_sync_at_once",
        "test_leftovers_the_phone_wont_remove_are_one_clear_message",
        "test_stop_while_removing_keeps_a_true_record"}
globals().update({name: test for name, test in vars(test_android).items()
                  if name.startswith("test_") and name not in SKIP})

KEY = "android:TESTSERIAL1"


@pytest.fixture(autouse=True)
def on_this_computer(monkeypatch, tmp_path):
    """The tests' "network" is this computer (127.0.0.1), which LuxTunes
    otherwise turns away: only local network addresses are let in. The
    computer's own certificate goes in the test's folder."""
    monkeypatch.setattr(wifi, "is_local", lambda address: True)
    monkeypatch.setattr(wifi, "local_address", lambda: "127.0.0.1")
    monkeypatch.setattr(wifi, "identity_folder", lambda: tmp_path / "computer-keys")
    monkeypatch.setattr(test_android, "fake_phone", over_wifi)
    yield
    wifi.disconnect_all()


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


SECRET = bytes(range(32))


def entry_for(fake, secret=SECRET) -> dict:
    return {"name": "Phone 1", "cert": fake.cert, "fingerprint": wifi.fingerprint(fake.cert),
            "secret": secret, "network": "127.0.0.0/8"}


class Listening:
    """A wifi.Server for the tests, with the phones that got in."""

    def __init__(self, phones: dict, port: int | None = None, on_connected=None):
        self.connected = []

        def got(connection):
            self.connected.append(connection)
            if on_connected is not None:
                on_connected(connection)
        self.server = wifi.Server(lambda: phones, port or free_port(), "127.0.0.1", got,
                                  lambda: "Test Library")
        self.port = self.server.port

    def wait(self, count: int = 1):
        for _ in range(250):
            if len(self.connected) >= count:
                return self.connected[-1]
            time.sleep(0.02)
        raise AssertionError("no phone got in")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.server.stop()


def computer_fingerprint() -> str:
    return wifi.fingerprint(wifi.identity()[2])


def over_wifi(tmp_path):
    """A phone paired already (as after a USB sync), connected over Wi-Fi."""
    fake = FakePhone(tmp_path / "phone")
    with Listening({KEY: entry_for(fake)}) as listening:
        fake.connect("127.0.0.1", listening.port, computer_fingerprint(), SECRET)
        listening.wait()
    [phone] = wifi.connected_phones()
    return phone


def usb_phone(tmp_path):
    """The same phone folder, reached by USB (as the desktop shows a phone)."""
    gvfs = tmp_path / "gvfs" / "mtp:host=Example_Phone_1_TESTSERIAL1"
    return device.Phone(str(gvfs), "Example", "Phone 1", "TESTSERIAL1",
                        {"Internal shared storage": str(gvfs / "Internal shared storage")})


def test_the_phone_syncs_over_wifi(tmp_path):
    phone = over_wifi(tmp_path)
    assert phone.name == "Phone 1" and list(phone.storages) == ["Internal shared storage"]
    assert phone.key == KEY                             # the same device as by USB
    root = phonepath.phone_root(phone.storage()) / sync.FOLDER
    assert isinstance(root, phonepath.PhonePath)
    conn = test_android.small_library(tmp_path)
    report = test_android.run(conn, phone)
    assert report.added == 3 and not report.problems, report.problems
    on_phone = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    assert sorted(p.name for p in (on_phone / "LuxTunes Media").rglob("*.mp3")) == [
        "Caramel.mp3", "Rovers.mp3", "Westland.mp3"]
    assert not list(on_phone.rglob("*.luxtunes-part"))        # (written, then named)
    assert device.find_phones()[-1].key == phone.key
    device.eject(phone)                                       # Eject: goodbye, and gone
    assert wifi.connected_phones() == [] and not wifi.names()


def test_pairing_over_usb_only_when_ticked_then_syncing_over_wifi(tmp_path):
    """A phone pairs at a sync by cable only with "Sync this phone over Wi-Fi"
    ticked: certificates swapped through the LuxTunes folder, plus a secret
    for it. Then it connects over Wi-Fi, and only it does."""
    conn = test_android.small_library(tmp_path)
    usb = usb_phone(tmp_path)
    fake = FakePhone(usb.folder).set_up()                     # (the app does this by itself)
    test_android.run(conn, usb)
    assert not (fake.luxtunes_folder() / pairing.COMPUTER_FILE).exists()   # not ticked
    assert pairing.paired(conn) == {} and not pairing.is_on(conn, usb.key)
    pairing.set_on(conn, usb.key, True, "Phone 1")
    assert pairing.phones(conn) == [(usb.key, "Phone 1", False)]   # pairs at the next sync
    report = test_android.run(conn, usb)
    assert not report.problems, report.problems
    computer = fake.computer()
    _, _, own = wifi.identity()
    assert computer["version"] == 2 and computer["certificate"] == own
    assert computer["fingerprint"] == wifi.fingerprint(own)
    assert computer["address"] == "127.0.0.1" and computer["port"] == pairing.port(conn)
    assert wifi.on_network("127.0.0.1", computer["network"])
    assert len(base64.b64decode(computer["secret"])) == 32
    assert "PRIVATE" not in json.dumps(computer)                # no private key
    paired = pairing.paired(conn)
    assert list(paired) == [usb.key] and paired[usb.key]["cert"] == fake.cert
    assert paired[usb.key]["secret"] == base64.b64decode(computer["secret"])
    assert pairing.phones(conn) == [(usb.key, "Phone 1", True)]
    test_android.run(conn, usb)                                 # the secret is kept
    assert fake.computer()["secret"] == computer["secret"]

    with Listening(pairing.paired(conn), pairing.port(conn)) as listening:
        fake.connect()                                         # where the USB sync said
        assert listening.wait().device_key == usb.key
    [phone] = wifi.connected_phones()
    assert phone.key == usb.key                                # the same settings as by USB
    assert fake.answer["library"] == "Test Library"
    report = test_android.run(conn, phone)
    assert not report.problems and report.added == 0           # synced already, by cable


def test_a_sync_over_wifi_after_one_by_cable_sends_nothing_again(tmp_path, monkeypatch):
    """Songs, covers and playlists already put there by cable stay as they are."""
    from luxtunes.core import tags
    conn = test_android.small_library(tmp_path)
    tags.write_tags(str(tmp_path / "0.mp3"), {}, artworks=[test_android.ART])
    usb = usb_phone(tmp_path)
    fake = FakePhone(usb.folder).set_up()
    pairing.set_on(conn, usb.key, True, "Phone 1")
    test_android.run(conn, usb)
    assert list(fake.luxtunes_folder().rglob("cover.jpg"))
    with Listening(pairing.paired(conn), pairing.port(conn)) as listening:
        fake.connect()
        listening.wait()
    [phone] = wifi.connected_phones()
    report = test_android.run(conn, phone)
    assert report.added == 0 and not report.problems, report.problems
    sent = [r["path"][-1] for r in fake.requests if r.get("op") == "write"]
    assert not [name for name in sent if name.startswith("cover")], sent


def test_a_phone_without_the_app_is_not_paired(tmp_path):
    conn = test_android.small_library(tmp_path)
    usb = usb_phone(tmp_path)
    pairing.set_on(conn, usb.key, True, "Phone 1")
    test_android.run(conn, usb)
    folder = tmp_path / "gvfs" / "mtp:host=Example_Phone_1_TESTSERIAL1" / \
        "Internal shared storage" / "LuxTunes"
    assert not (folder / pairing.COMPUTER_FILE).exists()
    assert pairing.paired(conn) == {} and pairing.networks(conn) == set()
    assert pairing.phones(conn) == [(usb.key, "Phone 1", False)]


def test_forgetting_on_either_side(tmp_path):
    conn = test_android.small_library(tmp_path)
    usb = usb_phone(tmp_path)
    fake = FakePhone(usb.folder).set_up()
    pairing.set_on(conn, usb.key, True, "Phone 1")
    test_android.run(conn, usb)
    assert usb.key in pairing.paired(conn)
    # In the app: this computer forgotten. The next sync by cable unticks it here.
    fake.set_up(forgotten=[computer_fingerprint()])
    test_android.run(conn, usb)
    assert pairing.paired(conn) == {} and not pairing.is_on(conn, usb.key)
    assert not (fake.luxtunes_folder() / pairing.COMPUTER_FILE).exists()
    # The app uninstalled (no certificate): not paired, though still ticked.
    fake.set_up()
    pairing.set_on(conn, usb.key, True)
    test_android.run(conn, usb)
    assert usb.key in pairing.paired(conn)
    (fake.luxtunes_folder() / pairing.PHONE_FILE).unlink()
    test_android.run(conn, usb)
    assert pairing.paired(conn) == {} and pairing.is_on(conn, usb.key)
    # In LuxTunes: Forget (or untick). At once, and its file goes at the next sync by cable.
    fake.set_up()
    test_android.run(conn, usb)
    assert usb.key in pairing.paired(conn)
    pairing.forget(conn, usb.key)
    assert pairing.paired(conn) == {} and pairing.phones(conn) == []
    test_android.run(conn, usb)
    assert pairing.paired(conn) == {}
    assert not (fake.luxtunes_folder() / pairing.COMPUTER_FILE).exists()


def test_only_a_paired_phone_gets_an_answer(tmp_path):
    """Without the opening message made with a paired phone's secret, LuxTunes
    closes the connection without sending a byte (no certificate, nothing)."""
    paired_phone = FakePhone(tmp_path / "phone")
    stranger = FakePhone(tmp_path / "stranger", install_id="f" * 20)
    with Listening({KEY: entry_for(paired_phone)}) as listening:
        def says_nothing(message: bytes) -> bool:
            with socket.create_connection(("127.0.0.1", listening.port), timeout=5) as raw:
                raw.sendall(message)
                return raw.recv(100) == b""
        assert says_nothing(os.urandom(wifi.OPEN_SIZE))                  # a scanner
        assert says_nothing(b"\x16\x03\x01\x00\xa5" + os.urandom(51))       # a TLS hello
        assert says_nothing(wifi.opening_message(os.urandom(32)))        # another secret
        assert says_nothing(wifi.opening_message(SECRET, clock=int(time.time()) - 3600))
        used = wifi.opening_message(SECRET)
        paired_phone.connect("127.0.0.1", listening.port, computer_fingerprint(), SECRET,
                             opening=used)
        listening.wait()
        assert says_nothing(used)                                         # not twice
        with pytest.raises(Refused):           # the right secret, but not its certificate
            stranger.connect("127.0.0.1", listening.port, computer_fingerprint(), SECRET)
        with pytest.raises(Refused):           # another computer's certificate
            paired_phone.connect("127.0.0.1", listening.port, "0" * 64, SECRET)
        assert len(listening.connected) == 1


def test_a_forgotten_phone_is_turned_away_at_once(tmp_path):
    fake = FakePhone(tmp_path / "phone")
    phones = {KEY: entry_for(fake)}
    with Listening(phones) as listening:
        phones.clear()                                                    # Forget
        with pytest.raises((Refused, OSError)):
            fake.connect("127.0.0.1", listening.port, computer_fingerprint(), SECRET)
        assert listening.connected == []


def test_only_tls_1_3_and_only_local_networks(tmp_path, monkeypatch):
    fake = FakePhone(tmp_path / "phone")
    with Listening({KEY: entry_for(fake)}) as listening:
        old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        old.check_hostname, old.verify_mode = False, ssl.CERT_NONE
        old.maximum_version = ssl.TLSVersion.TLSv1_2
        with socket.create_connection(("127.0.0.1", listening.port), timeout=5) as raw:
            raw.sendall(wifi.opening_message(SECRET))
            with pytest.raises((ssl.SSLError, OSError)):
                old.wrap_socket(raw).recv(1)
        monkeypatch.setattr(wifi, "is_local", lambda address: False)
        with pytest.raises((Refused, OSError)):
            fake.connect("127.0.0.1", listening.port, computer_fingerprint(), SECRET)
    monkeypatch.undo()
    for address in ("192.168.1.20", "10.0.0.5", "172.16.3.4", "169.254.10.1", "fd00::1"):
        assert wifi.is_local(address), address
    for address in ("8.8.8.8", "127.0.0.1", "0.0.0.0", "224.0.0.1", "not an address",
                    # Private to Python, but test and benchmark ranges, not home networks
                    # (the LuxTunes app refuses them).
                    "198.18.0.1", "192.0.2.7", "198.51.100.3", "203.0.113.9", "240.0.0.1"):
        assert not wifi.is_local(address), address
    # A network is never wider than the private range its address is in.
    from types import SimpleNamespace
    monkeypatch.setattr(wifi.sys, "platform", "linux")
    monkeypatch.setattr(wifi.subprocess, "run", lambda *a, **k: SimpleNamespace(
        stdout="2: eth0    inet 172.20.1.5/8 brd 172.255.255.255 scope global eth0\n"
               "3: wlan0    inet 192.168.1.20/16 brd 192.168.255.255 scope global wlan0\n"))
    assert wifi.local_network("172.20.1.5") == "172.16.0.0/12"
    assert wifi.local_network("192.168.1.20") == "192.168.0.0/16"


def test_turning_wifi_sync_on_asks_the_windows_firewall(monkeypatch):
    """On Windows, LuxTunes listens for a moment (so Windows asks then); elsewhere not."""
    port = free_port()
    monkeypatch.setattr(wifi.sys, "platform", "linux")
    wifi.ask_firewall(port)
    with socket.create_server(("127.0.0.1", port)):          # (nothing listened)
        pass
    monkeypatch.setattr(wifi.sys, "platform", "win32")
    wifi.ask_firewall(port)
    with pytest.raises(OSError):                                # listening now...
        socket.create_server(("127.0.0.1", port))
    for _ in range(100):                                        # ...and not for long
        time.sleep(0.1)
        try:
            socket.create_server(("127.0.0.1", port)).close()
            break
        except OSError:
            continue
    else:
        raise AssertionError("still listening")


def test_networks():
    assert wifi.on_network("192.168.1.20", "192.168.1.0/24")
    assert not wifi.on_network("192.168.2.20", "192.168.1.0/24")
    assert not wifi.on_network(None, "192.168.1.0/24") and not wifi.on_network("x", "y")
    network = wifi.local_network("192.168.1.20")
    assert wifi.on_network("192.168.1.20", network)


def test_the_phone_is_asked_only_about_its_luxtunes_folders(tmp_path):
    phone_folder = tmp_path / "phone"
    (phone_folder / "Internal shared storage" / "DCIM").mkdir(parents=True)
    fake = FakePhone(phone_folder)
    with Listening({KEY: entry_for(fake)}) as listening:
        fake.connect("127.0.0.1", listening.port, computer_fingerprint(), SECRET)
        listening.wait()
    [phone] = wifi.connected_phones()
    conn = test_android.small_library(tmp_path)
    test_android.run(conn, phone)
    for request in fake.requests:
        for path in request.get("paths") or [request.get("path")]:
            if path is not None and request["op"] != "list":
                assert path[1] == "LuxTunes", request
    storage_root = phonepath.phone_root(phone.storage())
    assert phonepath.listdir(storage_root) == ["LuxTunes"]      # nothing else is shown


def start_session(tmp_path, fake, conn):
    """The phone taps Sync Now: a remote.Session, with a stand-in for the
    window that runs the sync as the sync worker would."""
    db_path = conn.execute("PRAGMA database_list").fetchone()[2]

    def start_sync(request):
        def run():
            own = db.connect(db_path)
            try:
                phone = request.connection.phone()
                record = sync.load_record(own, phone)
                stop = threading.Event()

                def progress(text, done, total):
                    if not request.remote.progress(text, done, total):
                        stop.set()
                    return not stop.is_set()
                try:
                    report = sync.sync(own, phone, record, progress, lambda *a: True,
                                       lambda names: request.remote.ask(
                                           "Delete them?", [["delete", "Delete", "destructive"],
                                                            ["keep", "Keep", "normal"]],
                                           "keep") == "delete", stop=stop)
                except SyncCancelled:                  # (as the sync worker does)
                    request.finish(cancelled=True)
                    return
                request.finish(report.added, report.removed, report.cancelled, report.problems)
            finally:
                own.close()
        threading.Thread(target=run, daemon=True).start()

    sessions = []

    def connected(connection):
        session = remote.Session(connection, db_path, start_sync)
        sessions.append(session)
        session.start()
    listening = Listening({KEY: entry_for(fake)}, on_connected=connected)
    fake.connect("127.0.0.1", listening.port, computer_fingerprint(), SECRET, start="sync")
    return listening, sessions


def test_a_sync_started_on_the_phone(tmp_path):
    """Sync Now: the phone gets its choices and an estimate, changes them,
    syncs, sees the progress, hears how it ended, and the connection ends."""
    conn = test_android.small_library(tmp_path)
    fake = FakePhone(tmp_path / "phone")
    seen = []

    def choose(request):
        seen.append(request)
        if len(seen) == 1:
            return {"action": "estimate", "settings": {
                "music_mode": "selected", "playlists": [request["catalogue"]["playlists"][0]["id"]],
                "not_a_choice": True, "convert_kbps": "fast"}}
        return {"action": "sync", "settings": {"music_mode": "all"}}
    fake.on_choices = choose
    listening, sessions = start_session(tmp_path, fake, conn)
    try:
        listening.wait()
        sessions[0].join(timeout=30)
    finally:
        listening.server.stop()
    assert not sessions[0].is_alive()
    first, second = seen
    assert first["catalogue"]["playlists"][0]["name"] == "Mix"
    assert first["catalogue"]["artists"] == ["The 1987"]
    assert first["estimate"]["songs"] == 3 and first["settings"]["music_mode"] == "all"
    assert dict(first["options"]["music_mode"])["selected"]
    assert second["estimate"]["songs"] == 2                         # the Mix: 2 songs
    assert second["settings"]["music_mode"] == "selected"
    assert second["settings"]["convert_kbps"] == 128               # (not a usable value)
    from luxtunes.core.ipod import settings
    assert settings.load_device(conn, KEY).settings.music_mode == "all"   # saved, as Apply does
    [done] = fake.done
    assert (done["added"], done["removed"], done["cancelled"]) == (3, 0, False)
    assert any(r["op"] == "progress" for r in fake.requests)
    on_phone = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    assert len(list((on_phone / "LuxTunes Media").rglob("*.mp3"))) == 3
    for _ in range(100):
        if not wifi.names():
            break
        time.sleep(0.02)
    assert not wifi.names()                                        # closed: gone


def test_progress_while_a_big_file_is_being_sent(tmp_path, monkeypatch):
    """The copy reports its progress while a file is still going to the phone:
    no progress message may go out in the middle of the file's pieces (it is
    sent between requests instead)."""
    monkeypatch.setattr(remote, "PROGRESS_EVERY", 0)          # every report goes out
    conn = test_android.small_library(tmp_path)
    big = tmp_path / "0.mp3"                                  # (over 50 MB: progress as it goes)
    one = big.read_bytes()
    big.write_bytes(one * (51_000_000 // len(one) + 1))
    conn.execute("UPDATE tracks SET size = ? WHERE id = 1", (big.stat().st_size,))
    conn.commit()
    fake = FakePhone(tmp_path / "phone")
    fake.on_choices = lambda request: {"action": "sync", "settings": {}}
    listening, sessions = start_session(tmp_path, fake, conn)
    try:
        listening.wait()
        sessions[0].join(timeout=30)
    finally:
        listening.server.stop()
    [done] = fake.done
    assert (done["added"], done["cancelled"], done["problems"]) == (3, False, [])
    assert any(r["op"] == "progress" for r in fake.requests)


def test_making_folders_after_the_connection_is_gone(tmp_path):
    """An error, not an endless climb to the top looking for a parent folder."""
    phone = over_wifi(tmp_path)
    root = phonepath.phone_root(phone.storage()) / sync.FOLDER
    wifi.disconnect_all()
    with pytest.raises(OSError):
        (root / "LuxTunes Media" / "Music").mkdir(parents=True, exist_ok=True)


def test_unpairing_ends_an_open_connection(tmp_path):
    phone = over_wifi(tmp_path)
    assert wifi.names()
    wifi.disconnect_device("android:SOMEONE ELSE")
    assert wifi.names()
    wifi.disconnect_device(phone.key)
    assert not wifi.names()


def test_cancelling_on_the_phone(tmp_path):
    conn = test_android.small_library(tmp_path)
    fake = FakePhone(tmp_path / "phone")
    fake.cancel = True                                             # tapped at once
    fake.on_choices = lambda request: {"action": "sync", "settings": {}}
    listening, sessions = start_session(tmp_path, fake, conn)
    try:
        listening.wait()
        sessions[0].join(timeout=30)
    finally:
        listening.server.stop()
    [done] = fake.done
    assert done["cancelled"] and done["added"] < 3


def test_the_phone_may_change_only_its_choices():
    from luxtunes.core.ipod.settings import SyncSettings
    old = SyncSettings()
    new = remote.apply_choices(old, {
        "sync_music": False, "music_mode": "selected", "artists": ["Someone"],
        "photos_folder": "/", "manual": True, "android_storage": "elsewhere",
        "playlists": "not a list", "sync_books": "yes", "podcasts_rule": "every one",
        "convert_kbps": 192})
    assert (new.sync_music, new.music_mode, new.artists, new.convert_kbps) == \
        (False, "selected", ["Someone"], 192)
    assert (new.photos_folder, new.manual, new.android_storage) == \
        (old.photos_folder, old.manual, old.android_storage)
    assert (new.playlists, new.sync_books, new.podcasts_rule) == \
        (old.playlists, old.sync_books, old.podcasts_rule)
    assert remote.apply_choices(old, "nonsense").to_json() == old.to_json()


def test_the_computers_key_stays_on_the_computer(tmp_path):
    cert_file, key_file, pem = wifi.identity()
    assert wifi.identity()[2] == pem                            # made once, then kept
    assert "PRIVATE KEY" in key_file.read_text() and "PRIVATE" not in pem
    import os
    if os.name == "posix":
        assert key_file.stat().st_mode & 0o077 == 0             # readable by you alone


def test_messages_have_limits():
    class Feed:
        def __init__(self, data):
            self.data = data

        def recv(self, n):
            piece, self.data = self.data[:n], self.data[n:]
            return piece
    too_big = wifi.JSON + (wifi.MAX_JSON + 1).to_bytes(4, "big")
    with pytest.raises(ConnectionError):
        wifi.receive_frame(Feed(too_big))
    with pytest.raises(ConnectionError):
        wifi.receive_frame(Feed(b"X" + (1).to_bytes(4, "big") + b"x"))
    with pytest.raises(ConnectionError):
        wifi.receive_json(Feed(wifi.JSON + (2).to_bytes(4, "big") + b"[]"))
    for name in ("", ".", "..", "a/b", "a\\b", "a\0b", "x" * 256, None, 5):
        assert not wifi.good_name(name)
    assert wifi.good_name("01 Song.mp3")


def test_an_unused_connection_is_closed(tmp_path, monkeypatch):
    over_wifi(tmp_path)
    assert len(wifi.names()) == 1
    monkeypatch.setattr(wifi, "IDLE", 0)
    time.sleep(0.01)
    assert wifi.names() == set() and wifi.connected_phones() == []


def test_a_ticked_phone_whose_app_has_no_key_yet_says_so(tmp_path):
    """Ticked for Wi-Fi sync, but the app has not put its certificate on the
    phone: the sync says what to do, instead of the phone staying unpaired
    without a word."""
    conn = test_android.small_library(tmp_path)
    usb = usb_phone(tmp_path)
    pairing.set_on(conn, usb.key, True, "Phone 1")
    report = test_android.run(conn, usb)
    assert any("not paired yet" in problem for problem in report.problems)
    assert pairing.phones(conn) == [(usb.key, "Phone 1", False)]
