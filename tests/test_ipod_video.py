"""Reading a video's size and format, to warn about videos an iPod cannot play."""

import struct

from luxtunes.core.ipod import video


def box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + kind + body


def track(handler: bytes, entry: bytes) -> bytes:
    hdlr = box(b"hdlr", bytes(8) + handler + bytes(12) + b"\0")
    stsd = box(b"stsd", bytes(4) + struct.pack(">I", 1) + entry)
    stbl = box(b"stbl", stsd)
    return box(b"trak", box(b"tkhd", bytes(84)) + box(b"mdia", hdlr + box(b"minf", stbl)))


def make_video(path, width, height, kind=b"avc1", profile=66, moov_first=False):
    """A tiny .m4v: a sound track, then a video track of this size and format."""
    visual = bytes(6) + struct.pack(">H", 1) + bytes(16) + struct.pack(">HH", width, height)
    visual += bytes(78 - len(visual))
    if kind == b"avc1":
        visual += box(b"avcC", bytes([1, profile, 0, 30, 0xFF]))
    sound = track(b"soun", box(b"mp4a", bytes(28)))
    moov = box(b"moov", box(b"mvhd", bytes(100)) + sound + track(b"vide", box(kind, visual)))
    ftyp, mdat = box(b"ftyp", b"M4V " + bytes(4)), box(b"mdat", bytes(500))
    path.write_bytes(ftyp + (moov + mdat if moov_first else mdat + moov))
    return str(path)


def test_reads_the_video_tracks_size_and_format(tmp_path):
    info = video.video_info(make_video(tmp_path / "a.m4v", 1920, 1080, profile=100))
    assert (info.width, info.height, info.format, info.profile) == (1920, 1080, "avc1", 100)
    info = video.video_info(make_video(tmp_path / "b.mp4", 640, 360, moov_first=True))
    assert (info.width, info.height, info.profile) == (640, 360, 66)


def test_what_an_ipod_cannot_play(tmp_path):
    problem = lambda *a, **k: video.ipod_problem(video.video_info(make_video(tmp_path / "v.m4v",
                                                                              *a, **k)))
    assert problem(640, 480) is None
    assert problem(480, 640) is None                        # an upright video
    assert problem(320, 240, kind=b"mp4v") is None
    assert problem(1280, 720) == "size"
    assert problem(1920, 1080, profile=100) == "size"       # too large comes first
    assert problem(640, 480, profile=100) == "format"       # High profile
    assert problem(640, 480, kind=b"hvc1") == "format"      # HEVC


def test_an_unreadable_file_is_not_warned_about(tmp_path):
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video at all")
    assert video.video_info(str(junk)) is None
    assert video.ipod_problem(None) is None
    assert video.video_info(str(tmp_path / "missing.mp4")) is None
