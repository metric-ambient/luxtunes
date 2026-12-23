"""Get Track Info Online…: matching library songs to MusicBrainz releases.
MusicBrainz's answers are made up here; nothing goes online."""

import json

import pytest

from luxtunes.core import cd, musicbrainz


def credit(name, mbid="a1"):
    return [{"name": name, "joinphrase": "", "artist": {"id": mbid, "name": name}}]


RELEASE = {
    "id": "rel-1", "title": "The 1987", "date": "2013-09-02", "status": "Official",
    "artist-credit": credit("The 1987"), "release-group": {"id": "rg-1", "genres": []},
    "genres": [{"name": "indie pop", "count": 4}],
    "media": [{"position": 1, "tracks": [
        {"position": 1, "title": "The 1987", "length": 80000, "recording": {}},
        {"position": 2, "title": "The Quay", "length": 244000, "recording": {}},
        {"position": 3, "title": "S.T.A.R.S.", "length": 204000, "recording": {}},
    ]}],
}


def song(i, name, **extra):
    return {"id": i, "name": name, "artist": "The 1987", "album": "The 1987", "artwork_count": 1,
            **extra}


def fake_musicbrainz(monkeypatch, answers):
    calls = []

    def get(url, timeout=15):
        calls.append(url)
        for part, answer in answers.items():
            if part in url:
                return json.dumps(answer).encode()
        raise AssertionError(f"unexpected request: {url}")

    monkeypatch.setattr(musicbrainz, "_get", get)
    monkeypatch.setattr(musicbrainz, "REQUEST_GAP", 0)
    return calls


def test_nothing_goes_online_without_your_ok(monkeypatch):
    calls = fake_musicbrainz(monkeypatch, {})
    with pytest.raises(cd.NotApproved):
        musicbrainz.lookup_songs([song(1, "The Quay")], approved=False)
    with pytest.raises(cd.NotApproved):
        cd.lookup(cd.blank_disc("/dev/sr0", cd.Toc(1, 1, [150], 300)), approved=False)
    with pytest.raises(cd.NotApproved):
        cd.cover_art("rel-1", approved=False)
    assert calls == []


def test_normalize_and_match():
    assert musicbrainz.normalize("S.T.A.R.S.") == musicbrainz.normalize("stars")
    assert musicbrainz.normalize("Sex (feat. Someone)") == "sex"
    assert musicbrainz.normalize("Café & Bar") == "cafeandbar"
    tracks = musicbrainz._release_tracks(RELEASE)
    assert musicbrainz.match_track({"name": "the quay"}, tracks, set())["number"] == 2
    # No name match: same track number with a similar length.
    by_number = {"name": "Track 03", "track_number": 3, "total_time": 203000}
    assert musicbrainz.match_track(by_number, tracks, set())["title"] == "S.T.A.R.S."
    far_off = {"name": "Track 03", "track_number": 3, "total_time": 400000}
    assert musicbrainz.match_track(far_off, tracks, set()) is None


def test_choose_release_prefers_the_right_track_count():
    songs = [song(1, "The Quay", track_count=16)]
    results = [{"id": "deluxe", "score": 100, "track-count": 22, "date": "2013"},
               {"id": "standard", "score": 95, "track-count": 16, "date": "2013", "status": "Official"},
               {"id": "unsure", "score": 40, "track-count": 16}]
    assert musicbrainz.choose_release(results, songs)["id"] == "standard"
    assert musicbrainz.choose_release([results[2]], songs) is None


def test_changes_never_clear_a_value():
    old = {"name": "The Quay", "year": None, "genre": "Rock", "compilation": 0}
    changes = {c.field: c for c in musicbrainz.changes_for(
        old, {"name": "The Quay", "year": 2013, "genre": "", "compilation": 0})}
    assert set(changes) == {"year"} and changes["year"].fills_blank


def test_lookup_songs(monkeypatch):
    calls = fake_musicbrainz(monkeypatch, {
        "/release?": {"releases": [{"id": "rel-1", "score": 100, "track-count": 3}]},
        "/release/rel-1": RELEASE,
        "/release-group/rg-1": {"genres": [{"name": "indie pop", "count": 2}]},
    })
    monkeypatch.setattr(musicbrainz, "cover_art", lambda *a, approved: b"\xff\xd8\xffcover")
    songs = [song(1, "The Quay", track_number=2, year=2013, genre="Indie Pop", track_count=3,
                  disc_number=1, disc_count=1),
             song(2, "stars", track_number=None, artwork_count=0),
             song(3, "Not On This Album")]
    seen = []
    result = musicbrainz.lookup_songs(songs, approved=True, progress=lambda *a: seen.append(a))
    assert len(result.albums) == 1 and not result.problems
    album = result.albums[0]
    assert album.title == "The 1987 — The 1987 (2013)"
    by_id = {p.track["id"]: {c.field: c.new for c in p.changes} for p in album.songs}
    assert 1 not in by_id                                   # already right: nothing to change
    assert by_id[2]["name"] == "S.T.A.R.S." and by_id[2]["track_number"] == 3
    assert by_id[2]["year"] == 2013 and by_id[2]["genre"] == "Indie pop"
    assert album.artwork == b"\xff\xd8\xffcover" and album.artwork_for == [2]
    assert [s["id"] for s in result.not_found] == [3]
    assert 'release%3A%22The+1987%22+AND+artist%3A%22The+1987%22' in calls[0]
    assert seen and seen[-1][2] == "Done"


def test_album_artwork_only(monkeypatch):
    calls = fake_musicbrainz(monkeypatch, {
        "/release?": {"releases": [{"id": "rel-1", "score": 100, "track-count": 3}]},
        "/release/rel-1": RELEASE,
        "/release-group/rg-1": {"genres": [{"name": "indie pop", "count": 2}]},
    })
    monkeypatch.setattr(musicbrainz, "cover_art", lambda *a, approved: b"\xff\xd8\xffcover")
    songs = [song(1, "The Quay", track_number=2, artwork_count=1),
             song(2, "stars", track_number=None, artwork_count=0),
             song(3, "Elsewhere", album="Has A Cover", artwork_count=1),
             song(4, "No Album", album=None, artwork_count=0)]
    result = musicbrainz.lookup_songs(songs, approved=True, artwork_only=True)
    assert len(result.albums) == 1
    album = result.albums[0]
    assert album.songs == [] and album.artwork_for == [2]           # the cover, nothing else
    assert [s["id"] for s in result.not_found] == [4]                 # no album: no cover
    assert not any("Has+A+Cover" in call for call in calls)           # every song has one


def test_offline_stops_early(monkeypatch):
    def offline(url, timeout=15):
        raise OSError("Network is unreachable")
    monkeypatch.setattr(musicbrainz, "_get", offline)
    monkeypatch.setattr(musicbrainz, "REQUEST_GAP", 0)
    monkeypatch.setattr(cd.time, "sleep", lambda seconds: None)     # (asked again first)
    tracks = [song(1, "A", album="One"), song(2, "B", album="Two")]
    result = musicbrainz.lookup_songs(tracks, approved=True)
    assert len(result.problems) == 1 and "Could not reach MusicBrainz" in result.problems[0]


def test_a_busy_musicbrainz_is_asked_again():
    import io
    import urllib.error
    import pytest

    def busy(times, then=b'{"releases": []}'):
        calls = []

        def get(url):
            calls.append(url)
            if len(calls) <= times:
                raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, io.BytesIO())
            return then
        return get, calls

    waits = []
    get, calls = busy(2)
    assert cd.musicbrainz_json(get, "u", sleep=waits.append) == {"releases": []}
    assert len(calls) == 3 and waits == [2, 5]
    get, calls = busy(10)
    with pytest.raises(cd.CdError, match="too busy"):
        cd.musicbrainz_json(get, "u", sleep=waits.append)
    assert len(calls) == len(cd.BUSY_WAITS) + 1


def test_every_genre_the_album_has_and_a_songs_own_first():
    group = [{"name": "metalcore", "count": 3}, {"name": "post-hardcore", "count": 2},
             {"name": "rock", "count": 1}, {"name": "rock opera", "count": 1},
             {"name": "symphonic rock", "count": 1}]
    edition = [{"name": "metal", "count": 4}]
    assert cd.genres_text([], group, edition) == \
        "Metalcore, Post-hardcore, Rock, Rock opera, Symphonic rock"   # the album's, not the edition's
    assert cd.genres_text([], [], edition) == "Metal"                  # only when the album has none
    assert cd.genres_text([{"name": "power ballad", "count": 1}], group, edition) == "Power ballad"
    assert cd.genres_text([], []) == ""
    same = musicbrainz.changes_for({"genre": "Metal Core, Post Hardcore"},
                                   {"genre": "Metalcore, Post-hardcore"})
    assert same == []


def test_a_dropped_connection_is_asked_again():
    import ssl
    import urllib.error
    waits = []

    def dropping(times):
        calls = []

        def get(url):
            calls.append(url)
            if len(calls) <= times:
                raise urllib.error.URLError(ssl.SSLEOFError(8, "EOF occurred in violation of protocol"))
            return b'{"releases": []}'
        return get, calls
    get, calls = dropping(2)
    assert cd.musicbrainz_json(get, "u", sleep=waits.append) == {"releases": []}
    assert len(calls) == 3 and waits == list(cd.DROPPED_WAITS)
    get, calls = dropping(10)
    with pytest.raises(cd.Offline) as failed:
        cd.musicbrainz_json(get, "u", sleep=waits.append)
    assert str(failed.value) == "Could not reach MusicBrainz. Try again in a few minutes."
    assert len(calls) == len(cd.DROPPED_WAITS) + 1
