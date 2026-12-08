"""Moving files to the Trash, and saying why when it can't."""

import subprocess
import sys
from types import SimpleNamespace

import pytest

from luxtunes.core import trash


def _gio(monkeypatch, returncode, stderr=""):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=returncode, stderr=stderr))


@pytest.mark.skipif(sys.platform == "win32", reason="Linux: the gio program")
def test_trash_reasons(tmp_path, monkeypatch):
    song = tmp_path / "song.avi"
    song.write_bytes(b"x")
    assert trash.move_to_trash(str(tmp_path / "missing.avi")) == (trash.MISSING, "")
    _gio(monkeypatch, 0)
    assert trash.move_to_trash(str(song)) is None
    _gio(monkeypatch, 1, f"gio: file://{song}: Unable to find or create trash directory for {song}")
    kind, message = trash.move_to_trash(str(song))
    assert kind == trash.NO_TRASH and message.startswith("Unable to find or create trash")
    _gio(monkeypatch, 1, f"gio: file://{song}: Trashing on system internal mounts is not supported")
    assert trash.move_to_trash(str(song))[0] == trash.NO_TRASH
    _gio(monkeypatch, 1, f"gio: file://{song}: Permission denied")
    assert trash.move_to_trash(str(song)) == (trash.FAILED, "Permission denied")
    assert "Permission denied" in trash.explain(str(song), trash.FAILED, "Permission denied")
    assert "could not be found at" in trash.explain("/nowhere/x.avi", trash.MISSING)
    assert "has no Trash LuxTunes can use" in trash.explain(str(song), trash.NO_TRASH)


def test_delete_permanently(tmp_path):
    song = tmp_path / "song.avi"
    song.write_bytes(b"x")
    assert trash.delete_permanently(str(song)) is None and not song.exists()
    assert trash.delete_permanently(str(song)) == "it could not be found"


def test_windows_uses_the_recycle_bin_but_never_deletes_for_good(tmp_path, monkeypatch):
    song = tmp_path / "song.mp3"
    song.write_bytes(b"x")
    monkeypatch.setattr(trash, "WINDOWS", True)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: 1 / 0)     # (no gio on Windows)
    recycled = []
    monkeypatch.setattr(trash, "_shell_recycle", lambda path: recycled.append(path) or
                        song.unlink() or 0)
    monkeypatch.setattr(trash, "_drive_type", lambda path: 2)          # a USB drive
    kind, message = trash.move_to_trash(str(song))
    assert kind == trash.NO_TRASH and "Recycle Bin" in message and song.exists() and not recycled
    monkeypatch.setattr(trash, "_drive_type", lambda path: trash.DRIVE_FIXED)
    assert trash.move_to_trash(str(song)) is None and recycled == [str(song)]
    song.write_bytes(b"x")
    monkeypatch.setattr(trash, "_shell_recycle", lambda path: 0x78)  # Windows said no
    kind, message = trash.move_to_trash(str(song))
    assert kind == trash.FAILED and "0x78" in message and song.exists()
