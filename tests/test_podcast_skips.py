"""Sponsor segments in podcast episodes (core/podcast_skips.py): chapters marked
as ads, and audio that repeats across episodes."""

import numpy as np

from luxtunes.core import db, podcast_skips as ps

RATE = ps.RATE


def noise(seconds, seed):
    rng = np.random.default_rng(seed)
    sound = rng.standard_normal(int(seconds * RATE)).astype(np.float32) * 0.2
    wobble = 0.6 + 0.4 * np.sin(np.arange(len(sound)) / RATE * 2 * np.pi * (1 + seed % 5))
    return sound * wobble.astype(np.float32)


def episode(body_seed, inserts, seconds=300):
    """A made-up episode: its own noise, with clips put in at the given seconds.
    Each clip is slightly changed (as a different encoding would) and may
    start a few milliseconds out of step."""
    body = noise(seconds, body_seed)
    parts, at = [], 0
    for second, clip in sorted(inserts, key=lambda p: p[0]):
        cut = int(second * RATE)
        parts.append(body[at:cut])
        at = cut
        changed = clip + np.random.default_rng(body_seed).standard_normal(len(clip)) * 0.004
        parts.append(changed.astype(np.float32))
    parts.append(body[at:])
    return np.concatenate(parts)


THEME = noise(15, 900)
AD = noise(25, 901)
OTHER_AD = noise(20, 902)


def found(target, others, seconds):
    return ps.repeated_segments(ps.fingerprint(target), others, seconds)


def near(segments, start, end, slack=1500):
    return any(abs(a - start * 1000) <= slack and abs(b - end * 1000) <= slack
               for a, b in segments)


def test_repeated_audio_is_found_and_the_theme_is_kept():
    one = episode(1, [(0, THEME), (100, AD)])
    two = episode(2, [(0, THEME), (60.009, OTHER_AD), (200.0031, AD)])   # out of step a little
    three = episode(3, [(0, THEME)])
    four = episode(4, [(40.0057, OTHER_AD)])                             # another show
    prints = {name: ps.fingerprint(audio) for name, audio in
              (("one", one), ("two", two), ("three", three), ("four", four))}
    show = {"one": "A", "two": "A", "three": "A", "four": "B"}

    def segments(name, audio):
        others = [(prints[o], show[o] == show[name]) for o in prints if o != name]
        return ps.repeated_segments(prints[name], others, len(audio) / RATE)

    first = segments("one", one)
    assert near(first, 115, 140) and len(first) == 1               # the ad, not the theme
    second = segments("two", two)
    assert near(second, 75, 95) and near(second, 235, 260) and len(second) == 2
    assert segments("three", three) == []                          # only the theme repeats
    fourth = segments("four", four)
    assert near(fourth, 40, 60) and len(fourth) == 1               # found on another show


def test_an_ad_read_straight_after_the_theme_is_skipped():
    """The same ad right after the theme in some episodes, later on in another:
    skipped in all of them, and the theme is still kept."""
    episodes = {}
    for number in range(1, 7):
        inserts = [(0, THEME)]
        if number <= 3:
            inserts.append((0, AD))                       # straight after the theme
        elif number == 4:
            inserts.append((100, AD))
        episodes[number] = episode(number, inserts)
    prints = {number: ps.fingerprint(audio) for number, audio in episodes.items()}

    def segments(number):
        others = [(prints[o], True) for o in prints if o != number]
        return ps.repeated_segments(prints[number], others, len(episodes[number]) / RATE)
    for number in (1, 2, 3):
        assert near(segments(number), 15, 40) and len(segments(number)) == 1
    assert near(segments(4), 115, 140) and len(segments(4)) == 1
    assert segments(5) == [] and segments(6) == []        # only the theme


def test_unrelated_episodes_share_nothing():
    a, b = ps.fingerprint(noise(240, 11)), ps.fingerprint(noise(240, 12))
    assert ps.repeated_segments(a, [(b, True)], 240) == []


def test_sponsor_chapters(tmp_path):
    from mutagen.id3 import CHAP, ID3, TIT2
    path = tmp_path / "episode.mp3"
    tags = ID3()
    for i, (start, end, title) in enumerate([(0, 60000, "Intro"),
                                             (60000, 120000, "Sponsor: Example Co."),
                                             (120000, 900000, "The interview"),
                                             (900000, 960000, "Ad break")]):
        tags.add(CHAP(element_id=f"ch{i}", start_time=start, end_time=end,
                      sub_frames=[TIT2(encoding=3, text=[title])]))
    tags.save(str(path))
    assert ps.sponsor_chapters(str(path)) == [(60000, 120000), (900000, 960000)]


def test_sponsor_titles():
    for title in ("Sponsor", "Ad Break", "A word from our sponsors", "Advertisement",
                  "Brought to you by Example", "Promo", "ads"):
        assert ps.SPONSOR_TITLE.search(title), title
    for title in ("Adventures in Time", "The Adam Interview", "Address the room", "Leadership"):
        assert not ps.SPONSOR_TITLE.search(title), title


def test_the_library_keeps_each_episodes_segments(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "library.db")
    audio = {}
    for n, (name, show, inserts) in enumerate([
            ("Ep 1", "Show A", [(0, THEME), (100, AD)]),
            ("Ep 2", "Show A", [(0, THEME), (200.0031, AD)]),
            ("Ep 3", "Show A", [(0, THEME)])], 1):
        path = tmp_path / f"ep{n}.mp3"
        path.write_bytes(b"x")
        audio[str(path)] = episode(n, inserts)
        conn.execute("INSERT INTO tracks (persistent_id, name, album, location, media_kind, "
                     "total_time, size, release_date) VALUES (?, ?, ?, ?, 'podcast', ?, 1, ?)",
                     (f"EP{n:014d}", name, show, str(path), int(len(audio[str(path)]) / RATE * 1000),
                      f"2026-0{n}-01T00:00:00Z"))
    conn.commit()
    monkeypatch.setattr(ps, "cache_folder", lambda: tmp_path / "fingerprints")
    monkeypatch.setattr(ps, "fingerprint_file", lambda ffmpeg, path: ps.fingerprint(audio[path]))
    assert ps.needs_work(conn)
    assert ps.analyze(conn, "ffmpeg") == 2
    ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM tracks")}
    assert near(ps.segments(conn, ids["Ep 1"]), 115, 140)
    assert near(ps.segments(conn, ids["Ep 2"]), 215, 240)
    assert ps.segments(conn, ids["Ep 3"]) == []
    assert not ps.needs_work(conn)                       # looked at once
    conn.execute("DELETE FROM tracks WHERE id = ?", (ids["Ep 1"],))
    assert conn.execute("SELECT COUNT(*) FROM podcast_skips WHERE track_id = ?",
                        (ids["Ep 1"],)).fetchone()[0] == 0


def test_merge():
    assert ps.merge([(0, 1000), (1500, 3000), (10000, 12000)]) == [(0, 3000), (10000, 12000)]


def test_analyze_saves_as_it_goes_and_reports_both_stages(tmp_path, monkeypatch):
    """Each episode is saved in its own short write (another connection can
    write in between), and progress names the stage."""
    import sqlite3

    from luxtunes.core import db
    path = tmp_path / "library.db"
    conn = db.connect(path)
    for i in range(3):
        conn.execute("INSERT INTO tracks (persistent_id, name, album, media_kind, total_time, "
                     "size, location) VALUES (?, ?, 'Show', 'podcast', 600000, 1000, ?)",
                     (f"00000000000000A{i}", f"E{i}", f"/no/e{i}.mp3"))
    conn.commit()
    monkeypatch.setattr(ps, "cache_folder", lambda: tmp_path / "prints")
    rng = np.random.default_rng(3)
    monkeypatch.setattr(ps, "fingerprint_file",
                        lambda ffmpeg, location: rng.integers(0, 2**32, 4000, dtype=np.uint32))
    monkeypatch.setattr("luxtunes.core.paths.find_file", lambda location: location)
    other = sqlite3.connect(path, timeout=0)
    stages, writes = [], []

    def progress(done, total, stage):
        stages.append(stage)
        if stage == "compare":                    # the library is free between episodes
            other.execute("UPDATE tracks SET bookmark_time = ? WHERE id = 1", (done,))
            other.commit()
            writes.append(done)
    assert ps.analyze(conn, "ffmpeg", progress) == 0
    assert stages == ["read"] * 3 + ["compare"] * 3 and writes == [0, 1, 2]
    assert not ps.needs_work(conn)


def test_older_episodes_on_a_phone_are_looked_through_too(tmp_path, monkeypatch):
    """Beyond the newest episodes, those on a phone get a result as well
    (compared with the newest ones, once); other older ones do not."""
    from luxtunes.core import db
    conn = db.connect(tmp_path / "library.db")
    for i in range(5):
        conn.execute("INSERT INTO tracks (persistent_id, name, album, media_kind, total_time, "
                     "size, location, release_date) VALUES (?, ?, 'Show', 'podcast', 600000, "
                     "1000, ?, ?)", (f"00000000000000B{i}", f"E{i}", f"/no/e{i}.mp3",
                                     f"2026-01-0{i + 1}"))
    conn.commit()
    monkeypatch.setattr(ps, "MOST_EPISODES", 2)              # the newest: E4 and E3
    monkeypatch.setattr(ps, "cache_folder", lambda: tmp_path / "prints")
    rng = np.random.default_rng(5)
    monkeypatch.setattr(ps, "fingerprint_file",
                        lambda ffmpeg, location: rng.integers(0, 2**32, 4000, dtype=np.uint32))
    monkeypatch.setattr("luxtunes.core.paths.find_file", lambda location: location)
    ps.remember_on_phone(conn, "android:PHONE1", ["00000000000000B1", "00000000000000B4"])
    assert ps.needs_work(conn)
    ps.analyze(conn, "ffmpeg")
    done = {r[0] for r in conn.execute(
        "SELECT t.persistent_id FROM podcast_analysis a JOIN tracks t ON t.id = a.track_id")}
    assert done == {"00000000000000B4", "00000000000000B3", "00000000000000B1"}
    assert not ps.needs_work(conn)                           # (once only)
    ps.remember_on_phone(conn, "android:PHONE1", ["00000000000000B0"])   # synced again
    assert ps.needs_work(conn)
