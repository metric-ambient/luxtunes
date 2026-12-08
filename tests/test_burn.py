"""Burn Playlist to Disc: choosing the songs, reading the burner's progress,
and explaining its failures (core/burn.py)."""

import sys

import pytest

from luxtunes.core import burn


def song(tmp_path, name, seconds, **extra):
    path = tmp_path / f"{name}.mp3"
    path.write_bytes(b"x")
    return {"name": name, "location": str(path), "total_time": seconds * 1000,
            "media_kind": "music", "enabled": 1, **extra}


def test_the_songs_that_fit_on_one_cd(tmp_path):
    tracks = [song(tmp_path, f"s{i}", 600) for i in range(9)]        # 9 × 10 minutes
    plan = burn.plan(tracks)
    assert len(plan.tracks) == 7 and plan.left_out == 2 and plan.skipped == 0
    assert plan.seconds == 7 * 600 + 6 * burn.GAP_SECONDS             # gaps between songs
    assert plan.seconds <= burn.CD_SECONDS


def test_unchecked_songs_videos_and_missing_files_are_skipped(tmp_path):
    tracks = [song(tmp_path, "kept", 200),
              song(tmp_path, "unchecked", 200, enabled=0),
              song(tmp_path, "film", 200, media_kind="movie"),
              {"name": "gone", "location": str(tmp_path / "gone.mp3"), "total_time": 1000,
               "media_kind": "music", "enabled": 1}]
    plan = burn.plan(tracks)
    assert [t["name"] for t in plan.tracks] == ["kept"] and plan.skipped == 3


def test_progress_across_the_whole_cd():
    sizes = [40, 20, 40]
    assert burn.fraction_written("Track 01:   10 of   40 MB written (fifo 100%)", sizes) == 0.1
    assert burn.fraction_written("Track 02:   20 of   20 MB written", sizes) == 0.6
    assert burn.fraction_written("Track 03:   40 of   40 MB written", sizes) == 1.0
    assert burn.fraction_written("Fixating...", sizes) is None


def test_failures_are_explained():
    assert "blank CD-R" in burn.explain(["wodim: No disk / Wrong disk!"])
    assert "blank CD-R" in burn.explain(["cdrskin: FATAL : No writable media detected."])
    assert "cdrom" in burn.explain(["/dev/sr0: Permission denied"])
    assert burn.explain(["something else went wrong"]).endswith("(something else went wrong)")


def test_the_burner_command():
    command = burn.command("/usr/bin/cdrskin", "/dev/sr0", ["01.wav", "02.wav"])
    assert command[:2] == ["/usr/bin/cdrskin", "-v"] and "dev=/dev/sr0" in command
    assert {"-tao", "-audio", "-pad", "-eject"} <= set(command)
    assert command[-2:] == ["01.wav", "02.wav"]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="burning is Linux only")
def test_the_first_burner_installed_is_used(monkeypatch):
    found = {"wodim": "/usr/bin/wodim"}
    monkeypatch.setattr(burn.shutil, "which", lambda name: found.get(name))
    assert burn.burner_path() == "/usr/bin/wodim"
    found["cdrskin"] = "/usr/bin/cdrskin"
    assert burn.burner_path() == "/usr/bin/cdrskin"


def test_write_reports_progress_and_failure(tmp_path, monkeypatch):
    """A stand-in burner prints cdrecord-style progress, then fails."""
    files = []
    for n in (1, 2):
        path = tmp_path / f"{n:02d}.wav"
        path.write_bytes(b"\0" * (2 * 1024 * 1024))
        files.append(str(path))
    script = tmp_path / "burner.py"
    script.write_text(
        "import sys\n"
        "sys.stdout.write('Track 01:    1 of    2 MB written\\r')\n"
        "sys.stdout.write('Track 02:    2 of    2 MB written\\n')\n"
        "sys.stdout.write('No disk / Wrong disk!\\n')\n"
        "sys.exit(1)\n")
    monkeypatch.setattr(burn, "command",
                        lambda burner, device, files: [sys.executable, str(script)])
    seen = []
    with pytest.raises(burn.BurnError, match="blank CD-R"):
        burn.write("burner", "/dev/sr0", files, seen.append)
    assert seen == [0.25, 1.0]
