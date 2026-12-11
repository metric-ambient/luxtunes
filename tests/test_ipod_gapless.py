"""Gapless details (pregap, sample count, postgap, gapless_data) for iPod tracks."""

import shutil
import struct
import subprocess
import wave
from types import SimpleNamespace

import pytest

from luxtunes.core.ipod import gapless, sync

# MPEG-1 Layer III, 128 kbit/s, 44.1 kHz, stereo, no padding: 417-byte frames.
HEADER = bytes([0xFF, 0xFB, 0x90, 0x00])
FRAME = 417


def make_mp3(path, frames=40, delay=576, padding=1000, lame=True, id3=True, tag_v1=True):
    """An MP3 of silent frames, with an Info frame (and LAME tag) first."""
    info = bytearray(FRAME)
    info[:4] = HEADER
    at = 4 + 32
    info[at:at + 4] = b"Info"
    info[at + 4:at + 8] = struct.pack(">I", 1 | 2)            # frames and bytes
    info[at + 8:at + 12] = struct.pack(">I", frames)
    info[at + 12:at + 16] = struct.pack(">I", FRAME * (frames + 1))
    if lame:
        tag = at + 16
        info[tag:tag + 9] = b"LAME3.100"
        info[tag + 21:tag + 24] = bytes([delay >> 4, (delay & 0x0F) << 4 | padding >> 8,
                                        padding & 0xFF])
    audio = bytes(info) + (HEADER + bytes(FRAME - 4)) * frames
    head = b"ID3\x04\x00\x00\x00\x00\x00\x14" + bytes(20) if id3 else b""
    tail = b"TAG" + bytes(125) if tag_v1 else b""
    path.write_bytes(head + audio + tail)
    return str(path), len(head)


def box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + kind + body


def make_m4a(path, codec=b"mp4a", frames=100, last=1000, priming=1024, length=None,
             smpb=None, edit=True):
    """An .m4a with one sound track: a 44.1 kHz media scale, a 600 movie scale,
    stts of 1024-sample frames (the last one shortened), and an optional edit
    list and iTunSMPB tag."""
    length = (frames - 1) * 1024 + last - priming if length is None else length
    mvhd = box(b"mvhd", bytes(12) + struct.pack(">I", 600) + bytes(84))
    mdhd = box(b"mdhd", bytes(12) + struct.pack(">I", 44100) + bytes(8))
    hdlr = box(b"hdlr", bytes(8) + b"soun" + bytes(12) + b"\0")
    stsd = box(b"stsd", bytes(4) + struct.pack(">I", 1) + box(codec, bytes(28)))
    stts = box(b"stts", bytes(4) + struct.pack(">I", 2)
               + struct.pack(">II", frames - 1, 1024) + struct.pack(">II", 1, last))
    mdia = box(b"mdia", mdhd + hdlr + box(b"minf", box(b"stbl", stsd + stts)))
    edts = b""
    if edit:
        duration = round(length * 600 / 44100)
        edts = box(b"edts", box(b"elst", bytes(4) + struct.pack(">I", 1)
                                + struct.pack(">Iihh", duration, priming, 1, 0)))
    udta = b""
    if smpb:
        free = box(b"----", box(b"mean", bytes(4) + b"com.apple.iTunes")
                   + box(b"name", bytes(4) + b"iTunSMPB")
                   + box(b"data", struct.pack(">II", 1, 0) + smpb.encode()))
        udta = box(b"udta", box(b"meta", bytes(4) + box(b"hdlr", bytes(25))
                                + box(b"ilst", free)))
    moov = box(b"moov", mvhd + box(b"trak", edts + mdia) + udta)
    path.write_bytes(box(b"ftyp", b"M4A " + bytes(4)) + moov + box(b"mdat", bytes(200)))
    return str(path)


def track(**fields):
    values = dict(pregap=0, samplecount=0, postgap=0, gapless_data=0, gapless_track_flag=0,
                  tracklen=0, samplerate=0)
    values.update(fields)
    return SimpleNamespace(**values)


# ---- MP3 -------------------------------------------------------------------------

def test_mp3_with_a_lame_tag(tmp_path):
    path, start = make_mp3(tmp_path / "a.mp3", frames=40, delay=576, padding=1000)
    details = gapless.read(path)
    assert details.pregap == 576 + gapless.DECODER_DELAY
    assert details.postgap == 1000 - gapless.DECODER_DELAY
    assert details.samplecount == 40 * 1152 - 576 - 1000
    # The eighth frame from the end, counted from the Info frame (frame 0).
    assert details.gapless_data == (41 - 8) * FRAME


def test_the_last_frames_are_found_by_walking_without_a_byte_count(tmp_path):
    path, start = make_mp3(tmp_path / "a.mp3", frames=40)
    with open(path, "rb") as f:
        assert gapless._last_frames_offset(f, start, FRAME, 40, None) == (41 - 8) * FRAME
        # A wrong byte count: the end does not line up, so every frame is walked.
        assert gapless._last_frames_offset(f, start, FRAME, 40, 41 * FRAME - 7) \
            == (41 - 8) * FRAME


def test_padding_smaller_than_the_decoder_delay(tmp_path):
    path, _ = make_mp3(tmp_path / "a.mp3", padding=100)
    details = gapless.read(path)
    assert details.postgap == 0
    assert details.samplecount == 40 * 1152 - 576 - 100


def test_mp3_without_a_lame_tag_has_none(tmp_path):
    path, _ = make_mp3(tmp_path / "a.mp3", lame=False)
    assert gapless.read(path) is None


def test_mp3_without_an_info_frame_has_none(tmp_path):
    path = tmp_path / "a.mp3"
    path.write_bytes((HEADER + bytes(FRAME - 4)) * 20)
    assert gapless.read(str(path)) is None


def test_not_audio_at_all(tmp_path):
    path = tmp_path / "a.mp3"
    path.write_bytes(b"not an mp3" * 50)
    assert gapless.read(str(path)) is None
    assert gapless.read(str(tmp_path / "missing.mp3")) is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize("rate, extra", [(44100, ["-b:a", "192k"]), (22050, ["-b:a", "64k"]),
                                         (44100, ["-q:a", "2"])])
def test_mp3_from_ffmpeg(tmp_path, rate, extra):
    path = tmp_path / "a.mp3"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=duration=3.3:sample_rate={rate}", "-ac", "2", "-c:a", "libmp3lame",
                    *extra, str(path)], check=True)
    details = gapless.read(str(path))
    assert details.samplecount == round(3.3 * rate)
    with open(path, "rb") as f:
        first, frame = gapless._first_frame(f, gapless._audio_start(f))
        assert details.gapless_data == gapless._walk(f, first, frame.length)


# ---- AAC -------------------------------------------------------------------------

def test_aac_from_the_itunsmpb_tag(tmp_path):
    smpb = " 00000000 00000840 000001CA 00000000003F31F6 00000000 00000000 00000000"
    details = gapless.read(make_m4a(tmp_path / "a.m4a", smpb=smpb))
    assert (details.pregap, details.postgap, details.samplecount) == (0x840, 0x1CA, 0x3F31F6)
    assert details.gapless_data == 0


def test_aac_from_the_edit_list(tmp_path):
    details = gapless.read(make_m4a(tmp_path / "a.m4a", frames=100, last=500, priming=1024,
                                    length=99 * 1024 + 500 - 1024))
    assert details.pregap == 1024
    assert details.samplecount == 99 * 1024 + 500 - 1024
    # The decoder gives a whole frame for the shortened last one.
    assert details.pregap + details.samplecount + details.postgap == 100 * 1024


def test_aac_without_an_edit_list_or_tag_has_none(tmp_path):
    assert gapless.read(make_m4a(tmp_path / "a.m4a", edit=False)) is None


def test_apple_lossless_needs_nothing(tmp_path):
    assert gapless.read(make_m4a(tmp_path / "a.m4a", codec=b"alac")) is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_aac_from_ffmpeg_for_the_ipod(tmp_path):
    from luxtunes.core import convert
    source = tmp_path / "a.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=duration=3.21731", "-ac", "2", str(source)], check=True)
    target = tmp_path / "a.m4a"
    subprocess.run(convert.ipod_audio_command("ffmpeg", str(source), str(target), 192),
                   check=True)
    details = gapless.read(str(target))
    with wave.open(str(source)) as w:
        assert details.samplecount == w.getnframes()            # to the sample
    assert (details.pregap + details.samplecount + details.postgap) % 1024 == 0


# ---- Sync ------------------------------------------------------------------------

def test_set_gapless_puts_the_details_on(tmp_path):
    path, _ = make_mp3(tmp_path / "a.mp3")
    t = track()
    assert sync.set_gapless(t, path)
    assert t.gapless_track_flag == 1 and t.pregap and t.samplecount and t.gapless_data


def test_set_gapless_without_details_marks_the_song_as_read(tmp_path):
    path, _ = make_mp3(tmp_path / "a.mp3", lame=False)
    t = track(tracklen=2000, samplerate=44100)
    assert not sync.set_gapless(t, path)
    assert t.gapless_track_flag == 0
    assert t.samplecount == 88200
    assert not gapless.needs_details(t, path)


def test_songs_already_on_the_ipod_get_details_once(tmp_path):
    with_tag, _ = make_mp3(tmp_path / "a.mp3")
    without, _ = make_mp3(tmp_path / "b.mp3", lame=False)
    lossless = make_m4a(tmp_path / "c.m4a", codec=b"alac")
    pointers = {n: SimpleNamespace(contents=track(tracklen=1000, samplerate=44100))
                for n in range(4)}
    files = {0: with_tag, 1: without, 2: lossless, 3: str(tmp_path / "d.wav")}
    db = SimpleNamespace(file_of=lambda p: files[next(k for k, v in pointers.items() if v is p)])
    told = []
    assert sync.add_missing_gapless(db, pointers, lambda *a: told.append(a)) == 1
    assert len(told) == 3                               # the .wav is not read
    assert pointers[0].contents.gapless_track_flag == 1
    assert pointers[1].contents.samplecount and pointers[2].contents.samplecount
    told.clear()
    assert sync.add_missing_gapless(db, pointers, lambda *a: told.append(a)) == 0
    assert told == []


def test_a_sync_writes_the_details_and_fills_in_songs_copied_without_them(tmp_path, monkeypatch):
    import test_itdb
    from luxtunes.core import db
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    mount = test_itdb.fake_ipod(tmp_path)
    conn = db.connect(tmp_path / "library.db")
    for i, lame in enumerate((True, False)):
        path, _ = make_mp3(tmp_path / f"{i}.mp3", lame=lame)
        conn.execute("INSERT INTO tracks (persistent_id, name, location, size, kind, total_time, "
                     "sample_rate) VALUES (?, ?, ?, ?, 'MPEG audio file', 1000, 44100)",
                     (f"ABCDEF00000000{i:02d}", f"Song {i}", path,
                      (tmp_path / f"{i}.mp3").stat().st_size))
    conn.commit()

    def details():
        with test_itdb.open_ipod(mount) as ipod_db:
            return {t.title: (t.gapless_track_flag, t.pregap, t.samplecount, t.postgap,
                              t.gapless_data) for t in ipod_db.tracks()}

    test_itdb.do_sync(conn, mount)
    expected = (1, 576 + gapless.DECODER_DELAY, 40 * 1152 - 1576,
                1000 - gapless.DECODER_DELAY, 33 * FRAME)
    assert details() == {"Song 0": expected, "Song 1": (0, 0, 44100, 0, 0)}

    # As a sync before this one left them.
    with test_itdb.open_ipod(mount) as ipod_db:
        for t in ipod_db.tracks():
            t.gapless_track_flag = t.pregap = t.samplecount = t.postgap = t.gapless_data = 0
        ipod_db.write()
    report = test_itdb.do_sync(conn, mount)
    assert report.gapless_added == 1
    assert details() == {"Song 0": expected, "Song 1": (0, 0, 44100, 0, 0)}
