"""Every Android sync test again, with the phone reached the way Windows
reaches it: through PhonePath and a Backend (core/android/phonepath.py),
not as a folder. The backend here keeps the files in the same test folder,
so the tests' own checks of the files still work."""

import pytest

import test_android
from luxtunes.core.android import device, phonepath, sync

# Not about this: finding phones on Linux, links leading out of the folder (a
# phone reached through a Backend has no links), and the copying helper of
# copier.py, which only the Linux phone folder uses.
SKIP = {"test_finds_phones_the_desktop_shows", "test_notices_a_file_transfer_device",
        "test_nothing_outside_the_luxtunes_folder_is_ever_deleted",
        "test_a_stalled_phone_stops_the_sync_cleanly",
        "test_a_library_database_that_cant_be_copied_is_a_problem_not_a_crash",
        "test_a_dropped_connection_stops_the_sync_at_once",
        # removing one file at a time: through a Backend they go in batches (tested below)
        "test_leftovers_the_phone_wont_remove_are_one_clear_message",
        "test_stop_while_removing_keeps_a_true_record"}
globals().update({name: test for name, test in vars(test_android).items()
                  if name.startswith("test_") and name not in SKIP})

DEVICE = "testphone"


def through_backend(tmp_path):
    folder = tmp_path / "phone"
    (folder / "Internal shared storage").mkdir(parents=True, exist_ok=True)
    phonepath.register(DEVICE, phonepath.FolderBackend(str(folder)))
    storage = f"{phonepath.PREFIX}{DEVICE}/Internal shared storage"
    return device.Phone(phonepath.PREFIX + DEVICE, "Google", "Pixel 7", "SERIAL1",
                        {"Internal shared storage": storage})


@pytest.fixture(autouse=True)
def phone_through_backend(monkeypatch):
    monkeypatch.setattr(test_android, "fake_phone", through_backend)
    yield
    phonepath.unregister(DEVICE)


def test_the_phone_is_really_reached_through_the_backend(tmp_path):
    phone = through_backend(tmp_path)
    root = phonepath.phone_root(phone.storage()) / sync.FOLDER
    assert isinstance(root, phonepath.PhonePath)
    conn = test_android.small_library(tmp_path)
    report = test_android.run(conn, phone)
    assert report.added == 3 and not report.problems, report.problems
    media = root / sync.MEDIA / "Music"
    assert sorted(p.name for p in phonepath.walk_files(media)) == [
        "Caramel.mp3", "Rovers.mp3", "Westland.mp3"]
    assert (root / sync.DATABASE).is_file() and not (root / "nothing").exists()
    with pytest.raises(sync.OutsideFolder):
        sync.contained(root, "../outside.txt")
    assert sync.ipod_plan_space(phone.storage(), 0) > 0


def test_removals_go_to_the_phone_in_one_request(tmp_path, monkeypatch):
    """A request to a phone reached through Windows can keep it busy for
    minutes, so every file goes in one request, followed by the folders they
    leave empty; one the phone refuses is reported, and the rest are removed
    and recorded."""
    phone = through_backend(tmp_path)
    root = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    conn = test_android.small_library(tmp_path)
    test_android.run(conn, phone)
    ghosts = root / "LuxTunes Media" / "Music" / "Ghost"
    ghosts.mkdir()
    for n in range(4):
        (ghosts / f"{n:02d} Song.mp3").write_bytes(b"")
    conn.execute("DELETE FROM tracks")
    conn.commit()
    calls = []
    real = phonepath.FolderBackend.remove_many

    def remove_many(self, many):
        calls.append(len(many))
        failed = real(self, [p for p in many if p[-1] != "00 Song.mp3"])
        failed.update({p: OSError(5, "Input/output error") for p in many
                       if p[-1] == "00 Song.mp3"})
        return failed

    monkeypatch.setattr(phonepath.FolderBackend, "remove_many", remove_many)
    report = test_android.run(conn, phone)
    [count] = calls                     # one request: 3 songs, 4 leftovers, then the
    assert count > 7                    # album and artist folders they leave empty
    assert report.removed == 6
    [problem] = report.problems
    assert problem.startswith("1 leftover file") and "00 Song.mp3" in problem
    assert [p.name for p in (root / "LuxTunes Media").rglob("*.mp3")] == ["00 Song.mp3"]
    music = root / "LuxTunes Media" / "Music"
    assert sorted(p.name for p in music.iterdir()) == ["Ghost"]     # the emptied folders: gone


def test_a_sync_with_nothing_new_changes_nothing_on_the_phone(tmp_path, monkeypatch):
    """Nothing is removed or written when nothing changed: on Windows, the first
    request after a removal has kept a phone busy for minutes."""
    phone = through_backend(tmp_path)
    conn = test_android.small_library(tmp_path)
    test_android.run(conn, phone)
    changes = []
    for name in ("remove", "write", "make_folder"):
        real = getattr(phonepath.FolderBackend, name)
        monkeypatch.setattr(phonepath.FolderBackend, name,
                            lambda self, *a, real=real, name=name, **k:
                            (changes.append((name, a[0])), real(self, *a, **k))[1])
    report = test_android.run(conn, phone)
    assert not report.problems and report.added == 0
    assert changes == []


def test_waiting_for_the_phone_is_said():
    assert sync.waiting_text(12.4) == "Waiting for the phone to answer (12 s)…"
    assert sync.waiting_text(150) == "Waiting for the phone to answer (2 min)…"
