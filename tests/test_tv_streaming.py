"""TV streaming (core/tv_streaming.py): the one-time code, pairing, and the
streaming server, over real TLS connections on this computer. A stand-in TV
(Python's own HTTPS client with a certificate of its own) plays the TV app's
part. Names are made up."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import logging
import os
import socket
import ssl
import threading
import time

import pytest

pytest.importorskip("cryptography")

from luxtunes.core import db, library, network_prefs, tv_streaming  # noqa: E402
from luxtunes.core.android import wifi  # noqa: E402


# ---- The code and the proofs --------------------------------------------------------------

def test_codes():
    code = tv_streaming.new_code()
    assert len(code) == 10 and all(c in tv_streaming.ALPHABET for c in code)
    assert tv_streaming.show_code("7K3QDXM92A") == "7K3QD-XM92A"
    assert tv_streaming.normalize_code(" 7k3qd-xm92a ") == "7K3QDXM92A"
    assert tv_streaming.normalize_code("OIL00-11111") == "01100" + "11111"
    assert tv_streaming.normalize_code("7K3QD-XM92") is None          # too short
    assert tv_streaming.normalize_code("7K3QD-XM92U") is None         # U is not in the alphabet


def test_the_proofs_match_the_protocols_example():
    key = tv_streaming.pairing_key("7K3QDXM92A", bytes(range(16)), 1000)
    text = tv_streaming.transcript("a" * 64, "b" * 64, bytes([1] * 16), bytes([2] * 16))
    assert key.hex() == "d8e2f7e2af0bc397963f6bcc700cae14810e7dbcf81c72e7568c6c86d228ddb4"
    assert tv_streaming.proof(key, "tv", text).hex() == \
        "35dc5bd7d40fe985c0fd78669d08dd4dcfd24617d4ff70d7fda83d763bc57137"
    assert tv_streaming.proof(key, "computer", text).hex() == \
        "4f2b4015f273bb59889c263096605b98313c468db03d6064dc027fdb2de85d38"


# ---- Pairing ------------------------------------------------------------------------------

@pytest.fixture
def identities(tmp_path):
    computer = wifi.identity(tmp_path / "computer")
    tv = wifi.identity(tmp_path / "tv")
    other = wifi.identity(tmp_path / "other")
    return computer, tv, other


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def start_body(tv_pem: str, nonce: bytes = bytes([1] * 16)) -> dict:
    return {"protocol": 1, "tv": {"id": "ab" * 16, "name": "Living Room TV\x07"},
            "certificate": tv_pem, "nonce": b64(nonce)}


def tv_proof(session_answer: dict, code: str, fp_computer: str, fp_tv: str, nonce_tv: bytes,
             side: str = "tv") -> bytes:
    key = tv_streaming.pairing_key(code, base64.b64decode(session_answer["salt"]),
                                   session_answer["iterations"])
    text = tv_streaming.transcript(fp_computer, fp_tv, nonce_tv,
                                   base64.b64decode(session_answer["nonce"]))
    return tv_streaming.proof(key, side, text)


def test_a_tv_pairs_with_the_right_code(identities):
    (_, _, computer_pem), (_, _, tv_pem), _ = identities
    fp_computer, fp_tv = wifi.fingerprint(computer_pem), wifi.fingerprint(tv_pem)
    got = []
    session = tv_streaming.PairingSession(fp_computer, on_paired=got.append, rounds=1000)
    status, answer = session.start(start_body(tv_pem))
    assert status == 200 and answer["iterations"] == 1000
    assert "computer" not in answer                  # (nothing about it before the proof)
    mine = tv_proof(answer, session.code, fp_computer, fp_tv, bytes([1] * 16))
    status, done = session.finish({"pairing": answer["pairing"], "proof": b64(mine)})
    assert status == 200
    assert base64.b64decode(done["proof"]) == tv_proof(answer, session.code, fp_computer, fp_tv,
                                                       bytes([1] * 16), "computer")
    assert done["computer"] == tv_streaming.computer_name()
    assert got == [{"id": "ab" * 16, "name": "Living Room TV", "cert": tv_pem,
                    "fingerprint": fp_tv}]
    assert session.done and not session.open()
    assert session.start(start_body(tv_pem))[0] == 409            # the code is used up


def test_someone_in_between_cannot_pass_a_pairing_on(identities):
    """A TV talking to an impostor sees the impostor's certificate: its proof
    then never matches what the real computer expects."""
    (_, _, computer_pem), (_, _, tv_pem), (_, _, impostor_pem) = identities
    session = tv_streaming.PairingSession(wifi.fingerprint(computer_pem), rounds=1000)
    status, answer = session.start(start_body(tv_pem))
    relayed = tv_proof(answer, session.code, wifi.fingerprint(impostor_pem),
                       wifi.fingerprint(tv_pem), bytes([1] * 16))
    status, result = session.finish({"pairing": answer["pairing"], "proof": b64(relayed)})
    assert status == 403 and result == {"error": "code", "tries_left": 4}


def test_wrong_tries_count_against_the_code(identities):
    (_, _, computer_pem), (_, _, tv_pem), _ = identities
    session = tv_streaming.PairingSession(wifi.fingerprint(computer_pem), rounds=1000)
    results = []
    for _ in range(5):
        status, answer = session.start(start_body(tv_pem, os.urandom(16)))   # a new pairing
        results.append(session.finish({"pairing": answer["pairing"],
                                       "proof": b64(os.urandom(32))}))
    assert [r[1].get("tries_left") for r in results[:4]] == [4, 3, 2, 1]
    assert results[4] == (403, {"error": "cancelled"})
    assert session.start(start_body(tv_pem))[0] == 409


def test_an_old_or_unknown_pairing_and_an_expired_code(identities):
    (_, _, computer_pem), (_, _, tv_pem), _ = identities
    session = tv_streaming.PairingSession(wifi.fingerprint(computer_pem), rounds=1000)
    status, first = session.start(start_body(tv_pem))
    session.start(start_body(tv_pem))                              # replaces the first
    assert session.finish({"pairing": first["pairing"], "proof": b64(bytes(32))})[0] == 410
    later = time.time() + tv_streaming.CODE_TIME + 1
    assert session.start(start_body(tv_pem), now=later)[0] == 409


def test_a_phone_cannot_pair_as_a_tv(identities):
    (_, _, computer_pem), (_, _, phone_pem), _ = identities
    session = tv_streaming.PairingSession(wifi.fingerprint(computer_pem),
                                          phone_fingerprints={wifi.fingerprint(phone_pem)})
    assert session.start(start_body(phone_pem)) == (403, {"error": "not a tv"})


def test_unusable_requests_are_refused(identities):
    (_, _, computer_pem), (_, _, tv_pem), _ = identities
    session = tv_streaming.PairingSession(wifi.fingerprint(computer_pem))
    assert session.start({**start_body(tv_pem), "protocol": 9})[0] == 400
    assert session.start({**start_body(tv_pem), "certificate": "not one"})[0] == 400
    assert session.start({**start_body(tv_pem), "nonce": "short"})[0] == 400
    assert session.start({**start_body(tv_pem), "tv": {"id": "../x"}})[0] == 400


# ---- Over the network ------------------------------------------------------------------------

@pytest.fixture
def loopback(monkeypatch):
    """This computer's own address stands in for the home network."""
    monkeypatch.setattr(wifi, "is_local", lambda address: True)


def free_ports() -> int:
    """A port whose next port is free too."""
    for _ in range(50):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port >= 65534:
            continue
        try:
            with socket.socket() as one, socket.socket() as two:
                one.bind(("127.0.0.1", port))
                two.bind(("127.0.0.1", port + 1))
            return port
        except OSError:
            continue
    raise RuntimeError("no free ports")


def tv_context(tv_identity=None) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE          # (pinned by fingerprint below)
    if tv_identity is not None:
        context.load_cert_chain(str(tv_identity[0]), str(tv_identity[1]))
    return context


def ask(port: int, method: str, path: str, tv_identity=None, body=None, headers=None):
    connection = http.client.HTTPSConnection("127.0.0.1", port, context=tv_context(tv_identity),
                                             timeout=10)
    try:
        connection.request(method, path, body=json.dumps(body) if body is not None else None,
                           headers=headers or {})
        response = connection.getresponse()
        seen = hashlib.sha256(connection.sock.getpeercert(binary_form=True)).hexdigest()
        return response.status, dict(response.getheaders()), response.read(), seen
    finally:
        connection.close()


def test_pairing_over_the_network(identities, loopback):
    computer, tv, _ = identities
    fp_computer, fp_tv = wifi.fingerprint(computer[2]), wifi.fingerprint(tv[2])
    got = []
    session = tv_streaming.PairingSession(fp_computer, on_paired=got.append, rounds=1000)
    port = free_ports()
    server = tv_streaming.PairingServer(session, "127.0.0.1", port, computer)
    try:
        status, _, data, seen = ask(port + 1, "POST", "/tv/v1/pair/start",
                                    body=start_body(tv[2]))
        answer = json.loads(data)
        assert status == 200 and seen == fp_computer
        mine = tv_proof(answer, session.code, seen, fp_tv, bytes([1] * 16))
        status, _, data, _ = ask(port + 1, "POST", "/tv/v1/pair/finish",
                                 body={"pairing": answer["pairing"], "proof": b64(mine)})
        result = json.loads(data)
        assert status == 200 and result["port"] == port
        assert base64.b64decode(result["proof"]) == tv_proof(answer, session.code, seen, fp_tv,
                                                             bytes([1] * 16), "computer")
        assert got and got[0]["fingerprint"] == fp_tv
        for _ in range(50):                        # the pairing port closes by itself
            try:
                socket.create_connection(("127.0.0.1", port + 1), timeout=0.2).close()
            except OSError:
                break
            time.sleep(0.1)
        else:
            pytest.fail("the pairing port stayed open")
    finally:
        server.stop()


FRAME = bytes(range(256)) * 40          # stands in for a song's file


@pytest.fixture
def streaming(tmp_path, identities, loopback):
    computer, tv, other = identities
    conn = db.connect(tmp_path / "library.db")
    song = tmp_path / "song.mp3"
    song.write_bytes(FRAME)
    conn.execute("INSERT INTO tracks (persistent_id, name, artist, location, total_time, "
                 "media_kind, bookmarkable) VALUES ('AAAA000000000001', 'First Light', "
                 "'Example Band', ?, 300000, 'music', 0)", (str(song),))
    conn.execute("INSERT INTO tracks (persistent_id, name, location, total_time, media_kind, "
                 "bookmarkable) VALUES ('AAAA000000000002', 'Example Film', ?, 6000000, "
                 "'movie', 1)", (str(tmp_path / "missing.m4v"),))
    conn.commit()
    library.add_to_playlist(conn, library.create_playlist(conn, "Evening"), [2, 1])
    paired = {"ab" * 16: {"name": "Living Room TV", "cert": tv[2],
                          "fingerprint": wifi.fingerprint(tv[2])}}
    events, playing = [], []
    port = free_ports()
    server = tv_streaming.StreamServer(
        str(tmp_path / "library.db"), lambda: paired, "127.0.0.1", port,
        on_events=lambda tv_id, e: events.extend(e),
        on_activity=lambda tv_id, item: playing.append(item),
        art=lambda path, size: (b"picture", "image/jpeg"), library_name=lambda: "Our Music",
        identity_files=computer)
    yield {"port": port, "tv": tv, "other": other, "conn": conn, "paired": paired,
           "events": events, "playing": playing, "fp_computer": wifi.fingerprint(computer[2])}
    server.stop()
    conn.close()


def test_a_paired_tv_gets_the_library(streaming):
    port, tv = streaming["port"], streaming["tv"]
    status, _, data, seen = ask(port, "GET", "/tv/v1/hello", tv)
    assert status == 200 and seen == streaming["fp_computer"]
    assert json.loads(data)["library"] == "Our Music" and json.loads(data)["protocol"] == 1
    status, headers, data, _ = ask(port, "GET", "/tv/v1/library", tv,
                                   headers={"Accept-Encoding": "gzip"})
    if headers.get("Content-Encoding") == "gzip":
        import gzip
        data = gzip.decompress(data)
    found = json.loads(data)
    assert not found["unchanged"]
    names = {item["id"]: item["name"] for item in found["items"]}
    assert names == {"AAAA000000000001": "First Light", "AAAA000000000002": "Example Film"}
    assert all("location" not in item and "path" not in item for item in found["items"])
    [evening] = found["playlists"]
    assert evening["name"] == "Evening" and evening["items"] == ["AAAA000000000002",
                                                                 "AAAA000000000001"]
    status, _, data, _ = ask(port, "GET", f"/tv/v1/library?since={found['version']}", tv)
    assert json.loads(data) == {"version": found["version"], "unchanged": True}


def test_media_with_ranges(streaming):
    port, tv = streaming["port"], streaming["tv"]
    status, headers, data, _ = ask(port, "GET", "/tv/v1/media/AAAA000000000001", tv)
    assert status == 200 and data == FRAME and headers["Content-Type"] == "audio/mpeg"
    status, headers, data, _ = ask(port, "GET", "/tv/v1/media/AAAA000000000001", tv,
                                   headers={"Range": "bytes=100-199"})
    assert status == 206 and data == FRAME[100:200]
    assert headers["Content-Range"] == f"bytes 100-199/{len(FRAME)}"
    status, _, data, _ = ask(port, "GET", "/tv/v1/media/AAAA000000000001", tv,
                             headers={"Range": "bytes=-10"})
    assert status == 206 and data == FRAME[-10:]
    status, headers, _, _ = ask(port, "GET", "/tv/v1/media/AAAA000000000001", tv,
                                headers={"Range": f"bytes={len(FRAME)}-"})
    assert status == 416 and headers["Content-Range"] == f"bytes */{len(FRAME)}"
    assert ask(port, "GET", "/tv/v1/media/AAAA000000000002", tv)[0] == 404   # file missing
    assert ask(port, "GET", "/tv/v1/media/..%2F..%2Fetc%2Fpasswd", tv)[0] == 404
    assert streaming["playing"][:1] == ["AAAA000000000001"]


def test_a_tv_that_stops_reading_midway_is_not_an_error(streaming, tmp_path, caplog):
    """The TV's player closes a download when it seeks, skips, or has read
    enough ahead: the computer notes it quietly, without an error."""
    (tmp_path / "song.mp3").write_bytes(os.urandom(8 * 1024 * 1024))
    caplog.set_level(logging.DEBUG, logger="luxtunes.core.tv_streaming")
    raw = socket.create_connection(("127.0.0.1", streaming["port"]), timeout=10)
    secure = tv_context(streaming["tv"]).wrap_socket(raw)
    secure.sendall(b"GET /tv/v1/media/AAAA000000000001 HTTP/1.1\r\nHost: tv\r\n\r\n")
    assert secure.recv(1024).startswith(b"HTTP/1.1 200")
    secure.close()                                 # (without reading the rest)
    for _ in range(100):
        if any("closed the connection" in r.getMessage() for r in caplog.records):
            break
        time.sleep(0.05)
    else:
        pytest.fail("the server did not notice the TV hanging up")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_art(streaming):
    port, tv = streaming["port"], streaming["tv"]
    status, headers, data, _ = ask(port, "GET", "/tv/v1/art/AAAA000000000001?size=300", tv)
    assert status == 200 and data == b"picture" and headers["Content-Type"] == "image/jpeg"
    assert ask(port, "GET", "/tv/v1/art/NOSUCHITEM?size=300", tv)[0] == 404


def test_events_are_checked_and_counted_once(streaming):
    port, tv = streaming["port"], streaming["tv"]
    one = {"id": "AAAA000000000001", "type": "play", "at": "2026-12-05T20:15:00Z",
           "event": b64(bytes([7] * 16))}
    bad = [{"id": "AAAA000000000001", "type": "rating", "at": "2026-12-05T20:15:00Z",
            "event": b64(bytes([8] * 16)), "rating": 500},
           {"id": "AAAA000000000001", "type": "explode", "at": "x", "event": "y"}]
    status, _, data, _ = ask(port, "POST", "/tv/v1/events", tv, body={"events": [one, *bad]})
    assert status == 200 and json.loads(data) == {"accepted": 1}
    status, _, data, _ = ask(port, "POST", "/tv/v1/events", tv, body={"events": [one]})
    assert json.loads(data) == {"accepted": 1}                    # (a repeat: counted once)
    assert [e["type"] for e in streaming["events"]] == ["play"]
    changed = tv_streaming.apply_events(streaming["conn"], streaming["events"])
    assert changed[1]["play_count"] == 1 and changed[1]["play_date"] == "2026-12-05T20:15:00Z"
    assert tv_streaming.apply_events(streaming["conn"], streaming["events"]) == {}   # once only


def test_only_a_paired_tv_gets_in(streaming):
    port = streaming["port"]
    with pytest.raises((ssl.SSLError, ConnectionError, OSError)):
        ask(port, "GET", "/tv/v1/hello")                          # no certificate
    with pytest.raises((ssl.SSLError, ConnectionError, OSError)):
        ask(port, "GET", "/tv/v1/hello", streaming["other"])      # not a paired TV's


def test_a_forgotten_tv_is_turned_away(streaming):
    port, tv = streaming["port"], streaming["tv"]
    connection = http.client.HTTPSConnection("127.0.0.1", port, context=tv_context(tv),
                                             timeout=10)
    try:
        connection.request("GET", "/tv/v1/hello")
        assert connection.getresponse().read() and True
        streaming["paired"].clear()                               # forgotten meanwhile
        connection.request("GET", "/tv/v1/library")
        response = connection.getresponse()
        assert response.status == 403 and json.loads(response.read()) == {"error": "not paired"}
    finally:
        connection.close()
    with pytest.raises((ssl.SSLError, ConnectionError, OSError)):
        ask(port, "GET", "/tv/v1/hello", tv)


def test_ranges():
    assert tv_streaming.parse_range(None, 100) is None
    assert tv_streaming.parse_range("bytes=0-", 100) == (0, 99)
    assert tv_streaming.parse_range("bytes=10-500", 100) == (10, 99)
    assert tv_streaming.parse_range("bytes=-5", 100) == (95, 99)
    assert tv_streaming.parse_range("bytes=100-", 100) is False
    assert tv_streaming.parse_range("bytes=5-1", 100) is False
    assert tv_streaming.parse_range("bytes=0-1,5-6", 100) is False


def test_events_from_the_tv_are_checked():
    good = {"id": "AAAA000000000001", "type": "position", "at": "2026-12-05T20:15:00Z",
            "ms": 412000, "event": b64(bytes(16))}
    assert tv_streaming.check_event(good)["ms"] == 412000
    assert tv_streaming.check_event({**good, "ms": -1}) is None
    assert tv_streaming.check_event({**good, "ms": True}) is None
    assert tv_streaming.check_event({**good, "event": "short"}) is None
    future = tv_streaming.check_event({**good, "at": "2999-01-01T00:00:00Z"})
    assert future["at"] <= library.now_utc()                      # the future counts as now


def test_places_only_for_items_that_remember_them(tmp_path):
    conn = db.connect(tmp_path / "library.db")
    conn.execute("INSERT INTO tracks (persistent_id, name, location, total_time, bookmarkable) "
                 "VALUES ('AAAA000000000001', 'Song', '/x.mp3', 1000, 0)")
    conn.execute("INSERT INTO tracks (persistent_id, name, location, total_time, bookmarkable) "
                 "VALUES ('AAAA000000000002', 'Film', '/y.m4v', 6000000, 1)")
    conn.commit()
    events = [{"id": pid, "type": "position", "at": "2026-12-05T20:15:00Z", "ms": 9_000_000,
               "event": b64(bytes([n] * 16))} for n, pid in enumerate(
                   ("AAAA000000000001", "AAAA000000000002"))]
    changed = tv_streaming.apply_events(conn, events)
    assert list(changed) == [2] and changed[2]["bookmark_time"] == 6000000   # (at most its length)


def test_tv_streaming_is_a_local_network_feature():
    assert "tv_streaming" in network_prefs.FEATURES and "tv_streaming" in network_prefs.LOCAL
