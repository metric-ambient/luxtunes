"""Radio: mixes of related songs, likes and dislikes."""

import json
import random

from luxtunes.core import db, library, radio

GENRES = ["Metalcore", "Post-hardcore", "Deathcore", "Emo", "Screamo", "Country", "Jazz"]


def small_library(tmp_path, per_genre=30):
    conn = db.connect(tmp_path / "library.db")
    n = 0
    for genre in GENRES:
        for i in range(per_genre):
            n += 1
            conn.execute(
                "INSERT INTO tracks (persistent_id, name, artist, album, genre, year, play_count, "
                "location, media_kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'music')",
                (f"{n:016X}", f"{genre} song {i}", f"{genre} artist {i % 8}", f"{genre} album {i % 4}",
                 genre, 2005 + i % 10, i % 5, f"/music/{n}.mp3"))
    conn.commit()
    return conn


def song(conn, name):
    row = conn.execute("SELECT id FROM tracks WHERE name = ?", (name,)).fetchone()
    return library.load_track(conn, row[0])


def genres_of(conn):
    return [t["genre"] for t in radio.tracks(conn)]


def test_a_song_radio(tmp_path):
    conn = small_library(tmp_path)
    seed = song(conn, "Metalcore song 0")
    r = radio.start(conn, "song", seed, rng=random.Random(1))
    assert r.title == "Metalcore song 0 Radio" and r.kind == "song"
    songs = radio.tracks(conn)
    assert len(songs) == radio.RADIO_SIZE and songs[0]["id"] == seed["id"]
    assert len({t["id"] for t in songs}) == len(songs)
    picked = genres_of(conn)
    assert "Country" not in picked and "Jazz" not in picked       # unrelated genres stay out
    assert picked.count("Metalcore") > picked.count("Emo")
    artists = [t["artist"] for t in songs]
    assert max(artists.count(a) for a in set(artists)) <= round(radio.RADIO_SIZE * 0.2)
    saved = json.loads(conn.execute("SELECT value FROM library_info WHERE key = 'radio'")
                       .fetchone()[0])
    assert all(g.startswith(("mb:", "wd:")) for g in saved["genres"])   # lasting ids


def test_album_and_artist_titles():
    track = {"name": "Harbor Lights", "artist": "Ember Lane", "album": "The Answer Key"}
    assert radio.title_for("album", track) == "The Answer Key Radio"
    assert radio.title_for("artist", track) == "Ember Lane Radio"
    assert radio.title_for("song", track) == "Harbor Lights Radio"


def test_growing_refreshing_removing_and_saving(tmp_path):
    conn = small_library(tmp_path)
    radio.start(conn, "artist", song(conn, "Post-hardcore song 3"), rng=random.Random(2))
    before = [t["id"] for t in radio.tracks(conn)]
    added = radio.extend(conn, rng=random.Random(3))
    after = [t["id"] for t in radio.tracks(conn)]
    assert added and after[:len(before)] == before and not set(added) & set(before)
    radio.remove(conn, [after[1]])
    assert after[1] not in [t["id"] for t in radio.tracks(conn)]
    r = radio.refresh(conn, discover=True, rng=random.Random(4))
    assert r.discover and r.title == "Post-hardcore artist 3 Radio" and radio.tracks(conn)


def test_left_out(tmp_path):
    conn = small_library(tmp_path)
    copy = song(conn, "Metalcore song 1")
    conn.execute("INSERT INTO tracks (persistent_id, name, artist, genre, location, media_kind) "
                 "VALUES ('FFFFFFFFFFFFFFFF', ?, ?, 'Metalcore', '/music/copy.m4a', 'music')",
                 (copy["name"], copy["artist"]))
    conn.execute("UPDATE tracks SET enabled = 0 WHERE name = 'Metalcore song 2'")
    conn.execute("UPDATE tracks SET skip_when_shuffling = 1 WHERE name = 'Metalcore song 3'")
    conn.execute("UPDATE tracks SET media_kind = 'podcast' WHERE name = 'Metalcore song 4'")
    conn.commit()
    for seed in range(5):
        radio.start(conn, "song", song(conn, "Metalcore song 0"), rng=random.Random(seed))
        names = [t["name"] for t in radio.tracks(conn)]
        assert names.count("Metalcore song 1") <= 1                  # one copy of a song
        assert not {"Metalcore song 2", "Metalcore song 3", "Metalcore song 4"} & set(names)


def test_likes_and_dislikes(tmp_path):
    conn = small_library(tmp_path)
    seed = song(conn, "Metalcore song 0")
    radio.start(conn, "song", seed, rng=random.Random(5))
    disliked = song(conn, "Deathcore song 5")
    radio.set_opinion(conn, disliked["id"], -1)
    liked = song(conn, "Emo song 7")
    radio.set_opinion(conn, liked["id"], 1)
    feedback = {t["name"]: (t["radio_opinion"], t["radio_from"]) for t in radio.feedback_tracks(conn)}
    assert feedback == {"Deathcore song 5": (-1, "Metalcore song 0 Radio"),
                        "Emo song 7": (1, "Metalcore song 0 Radio")}
    liked_seen = 0
    for n in range(10):
        radio.start(conn, "song", seed, rng=random.Random(10 + n))
        ids = [t["id"] for t in radio.tracks(conn)]
        assert disliked["id"] not in ids                             # never on radios like this
        liked_seen += liked["id"] in ids
    radio.set_opinion(conn, liked["id"], 0)
    without = 0
    for n in range(10):
        radio.start(conn, "song", seed, rng=random.Random(10 + n))
        without += liked["id"] in [t["id"] for t in radio.tracks(conn)]
    assert liked_seen >= 5 and liked_seen > without                  # an Emo song, favoured
    radio.set_opinion(conn, liked["id"], 1)
    opinions = {t["id"]: t["radio_opinion"] for t in radio.tracks(conn)}
    assert opinions.get(liked["id"], 1) == 1
    radio.set_opinion(conn, disliked["id"], 0)                       # back to neutral
    assert [t["name"] for t in radio.feedback_tracks(conn)] == ["Emo song 7"]
    library.delete_tracks(conn, [liked["id"]])
    assert radio.feedback_tracks(conn) == []                         # gone with the song


def test_discover_prefers_songs_you_rarely_play(tmp_path):
    conn = small_library(tmp_path)
    conn.execute("UPDATE tracks SET play_count = 500 WHERE name LIKE 'Metalcore song 1%'")
    conn.commit()
    seed = song(conn, "Metalcore song 0")
    plays = {}
    for discover in (False, True):
        total = 0
        for n in range(5):
            radio.start(conn, "song", seed, discover=discover, rng=random.Random(20 + n))
            total += sum(t.get("play_count") or 0 for t in radio.tracks(conn)[1:])
        plays[discover] = total
    assert plays[True] < plays[False]


def test_forgetting_the_mix_keeps_likes_and_dislikes(tmp_path):
    """Each time LuxTunes opens, the Radio Mix starts empty (as Up Next does);
    likes and dislikes are kept."""
    conn = small_library(tmp_path)
    radio.start(conn, "song", song(conn, "Metalcore song 0"), rng=random.Random(5))
    liked = song(conn, "Emo song 7")
    radio.set_opinion(conn, liked["id"], 1)
    radio.forget(conn)
    assert radio.current(conn) is None and radio.tracks(conn) == []
    assert [t["id"] for t in radio.feedback_tracks(conn)] == [liked["id"]]


def test_songs_without_a_genre_borrow_their_artists(tmp_path):
    """A song with no genre counts, for the mix, as having the genre its
    artist's other songs have: it can start a mix that finds that genre, and
    it turns up on mixes of that genre. Nothing is written to the songs."""
    conn = small_library(tmp_path)
    for i in range(6):
        conn.execute("INSERT INTO tracks (persistent_id, name, artist, album, genre, location, "
                     "media_kind) VALUES (?, ?, 'Jazz artist 1', 'Untagged Album', NULL, ?, 'music')",
                     (f"{900 + i:016X}", f"Untagged song {i}", f"/music/u{i}.mp3"))
    conn.commit()
    lent = {t["name"]: t["genre"] for t in radio.borrowed_genres(library.load_tracks(conn))}
    assert lent["Untagged song 0"] == "Jazz" and lent["Metalcore song 0"] == "Metalcore"
    assert song(conn, "Untagged song 0")["genre"] is None                # not saved
    r = radio.start(conn, "song", song(conn, "Untagged song 0"), rng=random.Random(2))
    picked = [g for g in genres_of(conn) if g]
    assert r.genre_ids and picked.count("Jazz") > len(picked) * 0.6      # a jazz mix
    radio.start(conn, "song", song(conn, "Jazz song 3"), rng=random.Random(3))
    assert any(t["name"].startswith("Untagged") for t in radio.tracks(conn))   # and it's on one


# ---- Saved Radio Mixes ----------------------------------------------------------------

def test_saving_a_mix_keeps_what_it_starts_from_once(tmp_path):
    conn = small_library(tmp_path)
    seed = song(conn, "Emo song 2")
    assert radio.save_mix(conn) == (None, False)                    # no radio yet
    radio.start(conn, "artist", seed, discover=True, rng=random.Random(1))
    mix_id, created = radio.save_mix(conn)
    assert created and radio.save_mix(conn) == (mix_id, False)      # saved once
    [mix] = radio.saved_mixes(conn)
    assert (mix["name"], mix["kind"], mix["discover"]) == ("Emo artist 2", "artist", True)
    assert mix["seed_persistent_id"] == seed["persistent_id"] and mix["seed"]["id"] == seed["id"]
    assert radio.current_mix(conn)["id"] == mix_id
    radio.refresh(conn, discover=False, rng=random.Random(2))
    radio.set_mix_discover(conn, False)                             # Discover follows
    assert radio.load_mix(conn, mix_id)["discover"] is False


def test_opening_a_saved_mix_goes_back_to_its_songs(tmp_path):
    conn = small_library(tmp_path)
    seed = song(conn, "Metalcore song 4")
    radio.start(conn, "song", seed, discover=True, rng=random.Random(3))
    mix_id, _ = radio.save_mix(conn)
    radio.extend(conn, rng=random.Random(4))                 # it grows: kept with the mix
    radio.remove(conn, [radio.current(conn).track_ids[2]])   # and loses one: kept too
    songs = radio.current(conn).track_ids
    radio.rename_mix(conn, mix_id, "Night Drive")
    radio.start(conn, "artist", song(conn, "Emo song 1"), rng=random.Random(5))   # another one
    assert radio.current_mix(conn) is None
    r = radio.start_mix(conn, mix_id, rng=random.Random(6))
    assert r.title == "Night Drive Radio" and r.discover and r.track_ids == songs
    assert radio.current_mix(conn)["id"] == mix_id
    added = radio.extend(conn, rng=random.Random(7))         # and carries on from there
    assert added and not set(added) & set(songs)
    assert radio.Radio.from_json(radio.load_mix(conn, mix_id)["state"]).track_ids == \
        songs + added


def test_a_mix_made_on_the_phone_starts_fresh_once(tmp_path):
    conn = small_library(tmp_path)
    seed = song(conn, "Jazz song 5")
    mix_id = radio.add_mix(conn, "song", seed["persistent_id"], "Jazz song 5")
    first = radio.start_mix(conn, mix_id, rng=random.Random(1))
    assert first.track_ids[0] == seed["id"] and len(first.track_ids) > 1
    radio.forget(conn)
    assert radio.start_mix(conn, mix_id, rng=random.Random(2)).track_ids == first.track_ids


def test_names_never_end_in_radio_twice(tmp_path):
    conn = small_library(tmp_path)
    seed = song(conn, "Jazz song 1")
    mix_id = radio.add_mix(conn, "album", seed["persistent_id"], "Jazz album 1")
    for typed, stored in (("Late Night radio", "Late Night"), ("Late NightRADIO ", "Late Night"),
                          ("  Sunday   Set ", "Sunday Set"), ("Radio", "Jazz album 1"),
                          ("", "Jazz album 1")):
        assert radio.rename_mix(conn, mix_id, typed) == stored
    assert radio.shown_name("Example Trio") == "Example Trio Radio"
    assert radio.strip_radio("Talk Radio Radio") == "Talk Radio"


def test_a_mix_whose_song_is_gone_stays_greyed(tmp_path):
    conn = small_library(tmp_path)
    seed = song(conn, "Country song 3")
    mix_id = radio.add_mix(conn, "song", seed["persistent_id"], "Country song 3")
    with conn:
        conn.execute("DELETE FROM tracks WHERE id = ?", (seed["id"],))
    mix = radio.load_mix(conn, mix_id)
    assert mix is not None and mix["seed"] is None
    assert radio.start_mix(conn, mix_id) is None                     # cannot start
    assert radio.rename_mix(conn, mix_id, "") == "Country song 3"     # (keeps its name)
    radio.delete_mix(conn, mix_id)
    assert radio.saved_mixes(conn) == []
