"""Per-song gapless details for the iPod's database.

An MP3 or AAC file starts with a little silence the encoder adds (the
priming, or encoder delay) and ends with padding that fills out its last
frame. An iPod plays songs back to back without that silence when the
database tells it how much there is:

    pregap        samples to drop at the start
    samplecount   samples of real audio after that
    postgap       samples to drop at the end
    gapless_data  MP3 only: the byte offset of the eighth frame from the
                  end, counted from the start of the first frame (the iPod
                  uses it to find the end of the song without reading all of it)

pregap + samplecount + postgap is every sample the decoder puts out (for an
MP3 with very little padding, the postgap stops at 0).

Where the numbers come from:

* MP3: the LAME tag in the first frame (written by LAME and by FFmpeg) holds
  the encoder delay and padding, and its Xing part the number of audio frames
  and bytes. The iPod's decoder adds a delay of its own (DECODER_DELAY), so
  that is added to the pregap and taken off the postgap. A file without a
  LAME tag gets nothing (the gap cannot be known).
* AAC (.m4a): the "iTunSMPB" tag iTunes writes holds all three numbers.
  Without it, the edit list FFmpeg writes (moov → trak → edts → elst) gives
  the priming, and the sample table (stts) the length and the total.
* Apple Lossless has no priming or padding, so it needs nothing.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass

from luxtunes.core.ipod import video

DECODER_DELAY = 529            # samples an MP3 decoder's filter bank lags behind
LAST_FRAMES = 8                # gapless_data points at this frame from the end
TAIL_BYTES = 64 * 1024         # read from the end of an MP3 to find its last frames

# MPEG audio frame headers: bit rates (kbit/s) by [MPEG-1?][layer], sample rates by version.
_BITRATES = {
    (True, 1): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (True, 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (True, 3): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (False, 1): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (False, 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    (False, 3): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_SAMPLE_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


@dataclass
class Gapless:
    pregap: int
    samplecount: int
    postgap: int
    gapless_data: int = 0


def read(path: str) -> Gapless | None:
    """The gapless details of an MP3 or AAC file, or None when it has none
    (or cannot be read)."""
    extension = os.path.splitext(path)[1].lower()
    try:
        if extension == ".mp3":
            return read_mp3(path)
        if extension in (".m4a", ".m4b", ".mp4", ".aac"):
            return read_mp4(path)
    except (OSError, ValueError, struct.error, IndexError):
        return None
    return None


def apply(track, details: Gapless | None) -> bool:
    """Put the details on an iPod track; False (and nothing changed) without them."""
    if details is None:
        return False
    track.pregap = details.pregap
    track.samplecount = details.samplecount
    track.postgap = details.postgap
    track.gapless_data = details.gapless_data
    track.gapless_track_flag = 1
    return True


def needs_details(track, path: str | None) -> bool:
    """Whether a track already on the iPod should be looked at: an MP3 or AAC
    file with no gapless details and no sample count (a song that was looked
    at and had no details gets one, so it is not read again)."""
    if not path or track.gapless_track_flag or track.samplecount:
        return False
    return os.path.splitext(path)[1].lower() in (".mp3", ".m4a", ".m4b", ".mp4")


# ---- MP3 ---------------------------------------------------------------------------

@dataclass
class _Frame:
    length: int                # bytes, header included
    samples: int               # samples per channel
    mpeg1: bool
    mono: bool


def _frame(header: bytes) -> _Frame | None:
    """The frame a 4-byte MPEG audio header starts, or None when it is not one."""
    if len(header) < 4 or header[0] != 0xFF or header[1] & 0xE0 != 0xE0:
        return None
    version = (header[1] >> 3) & 3              # 3 = MPEG-1, 2 = MPEG-2, 0 = MPEG-2.5
    layer = 4 - ((header[1] >> 1) & 3)          # 1, 2 or 3 (4 is reserved)
    rate_index = header[2] >> 4
    frequency_index = (header[2] >> 2) & 3
    if version == 1 or layer == 4 or rate_index in (0, 15) or frequency_index == 3:
        return None
    mpeg1 = version == 3
    bitrate = _BITRATES[(mpeg1, layer)][rate_index] * 1000
    sample_rate = _SAMPLE_RATES[version][frequency_index]
    padding = (header[2] >> 1) & 1
    mono = header[3] >> 6 == 3
    if layer == 1:
        return _Frame((12 * bitrate // sample_rate + padding) * 4, 384, mpeg1, mono)
    samples = 1152 if layer == 2 or mpeg1 else 576
    return _Frame(samples // 8 * bitrate // sample_rate + padding, samples, mpeg1, mono)


def _audio_start(f) -> int:
    """Where the audio starts: after an ID3v2 tag, if there is one."""
    head = f.read(10)
    if len(head) == 10 and head[:3] == b"ID3":
        size = 0
        for byte in head[6:10]:
            size = size << 7 | (byte & 0x7F)
        footer = 10 if head[5] & 0x10 else 0
        return 10 + size + footer
    return 0


def _first_frame(f, start: int) -> tuple[int, _Frame] | None:
    """The first frame at or a little after start (some files have junk before it)."""
    f.seek(start)
    data = f.read(64 * 1024)
    at = 0
    while True:
        at = data.find(b"\xff", at)
        if at < 0 or at + 4 > len(data):
            return None
        frame = _frame(data[at:at + 4])
        # Two frames in a row, so a stray 0xFF in junk is not taken for one.
        if frame is not None:
            following = data[at + frame.length:at + frame.length + 4]
            if len(following) < 4 or _frame(following) is not None:
                return start + at, frame
        at += 1


def read_mp3(path: str) -> Gapless | None:
    with open(path, "rb") as f:
        found = _first_frame(f, _audio_start(f))
        if found is None:
            return None
        first, frame = found
        f.seek(first)
        data = f.read(frame.length)
        # The Xing/Info part sits after the side information.
        side = (32 if not frame.mono else 17) if frame.mpeg1 else (17 if not frame.mono else 9)
        xing = 4 + side
        if data[xing:xing + 4] not in (b"Xing", b"Info"):
            return None
        flags = struct.unpack(">I", data[xing + 4:xing + 8])[0]
        at = xing + 8
        frames = audio_bytes = None
        if flags & 1:
            frames = struct.unpack(">I", data[at:at + 4])[0]
            at += 4
        if flags & 2:
            audio_bytes = struct.unpack(">I", data[at:at + 4])[0]
            at += 4
        if flags & 4:
            at += 100
        if flags & 8:
            at += 4
        # The LAME tag: a 9-byte encoder name, then 12 more bytes, then the
        # encoder delay and padding as two 12-bit numbers.
        lame = data[at:at + 24]
        if len(lame) < 24 or not frames or not lame[:4].isalnum():
            return None
        delay = lame[21] << 4 | lame[22] >> 4
        padding = (lame[22] & 0x0F) << 8 | lame[23]
        if delay == 0 and padding == 0:
            return None
        total = frames * frame.samples            # frames counts audio frames, not this one
        samplecount = total - delay - padding
        if samplecount <= 0:
            return None
        offset = _last_frames_offset(f, first, frame.length, frames, audio_bytes)
        if offset is None:
            return None
        # The decoder's own delay moves the audio later: more to drop at the
        # start, less at the end.
        return Gapless(delay + DECODER_DELAY, samplecount,
                       max(padding - DECODER_DELAY, 0), offset)


def _last_frames_offset(f, first: int, first_length: int, frames: int,
                        audio_bytes: int | None) -> int | None:
    """Where the eighth frame from the end starts, counted from the first frame.

    With the byte count from the Xing part, only the end of the file is read:
    the frames found there must run exactly to the end of the audio. Without
    it (or if they do not), every frame is walked."""
    if frames < LAST_FRAMES:
        return None
    if audio_bytes:
        end = first + audio_bytes
        start = max(first + first_length, end - TAIL_BYTES)
        f.seek(start)
        tail = f.read(end - start)
        if len(tail) == end - start:
            chain = _chain_to_end(tail)
            if chain is not None and len(chain) >= LAST_FRAMES:
                return start + chain[-LAST_FRAMES] - first
    return _walk(f, first, first_length)


def _chain_to_end(data: bytes) -> list[int] | None:
    """Frame starts in data that follow one another and end exactly at its end."""
    for begin in range(min(len(data), 4096)):
        starts = []
        at = begin
        while at + 4 <= len(data):
            frame = _frame(data[at:at + 4])
            if frame is None:
                break
            starts.append(at)
            at += frame.length
        if at == len(data) and len(starts) >= LAST_FRAMES:
            return starts
    return None


def _walk(f, first: int, first_length: int) -> int | None:
    """Every frame from the first one on; the start of the eighth from the end."""
    f.seek(0, 2)
    length = f.tell()
    starts = []
    at = first + first_length
    while at + 4 <= length:
        f.seek(at)
        frame = _frame(f.read(4))
        if frame is None:
            break
        starts.append(at)
        at += frame.length
    if len(starts) < LAST_FRAMES:
        return None
    return starts[-LAST_FRAMES] - first


# ---- AAC (.m4a) --------------------------------------------------------------------

def read_mp4(path: str) -> Gapless | None:
    data = video._read_moov(path)
    if not data:
        return None
    moov = video._find(data, 0, len(data), b"moov")
    if moov is None:
        return None
    sound = _sound_track(data, moov)
    if sound is None or sound["codec"] != b"mp4a":
        return None                       # Apple Lossless (or no audio): nothing to trim
    tagged = _itunsmpb(data, moov)
    if tagged is not None:
        return tagged
    total, priming, length = sound["total"], sound["priming"], sound["length"]
    if priming is None or length is None or not total:
        return None
    postgap = total - priming - length
    if length <= 0 or postgap < 0:
        return None
    return Gapless(priming, length, postgap)


def _itunsmpb(data: bytes, moov: tuple[int, int]) -> Gapless | None:
    """The iTunSMPB tag: hex numbers, the 2nd to 4th being pregap, postgap and samplecount."""
    place = video._find(data, *moov, b"udta")
    place = video._find(data, *place, b"meta") if place else None
    if place is None:
        return None
    ilst = video._find(data, place[0] + 4, place[1], b"ilst")     # meta has version/flags
    if ilst is None:
        return None
    for kind, body, stop in video._boxes(data, *ilst):
        if kind != b"----":
            continue
        name = value = None
        for part, start, end in video._boxes(data, body, stop):
            if part == b"name":
                name = data[start + 4:end]
            elif part == b"data":
                value = data[start + 8:end]
        if name == b"iTunSMPB" and value:
            fields = value.decode("ascii", "replace").split()
            if len(fields) < 4:
                return None
            pregap, postgap, samplecount = (int(x, 16) for x in fields[1:4])
            if samplecount <= 0:
                return None
            return Gapless(pregap, samplecount, postgap)
    return None


def _sound_track(data: bytes, moov: tuple[int, int]) -> dict | None:
    """The first sound track's codec, total samples, and priming and length
    (from its edit list and sample durations)."""
    for kind, body, stop in video._boxes(data, *moov):
        if kind != b"trak":
            continue
        mdia = video._find(data, body, stop, b"mdia")
        hdlr = video._find(data, *mdia, b"hdlr") if mdia else None
        if hdlr is None or data[hdlr[0] + 8:hdlr[0] + 12] != b"soun":
            continue
        place = mdia
        for step in (b"minf", b"stbl"):
            place = video._find(data, *place, step) if place else None
        if place is None:
            return None
        stsd = video._find(data, *place, b"stsd")
        entry = next(video._boxes(data, stsd[0] + 8, stsd[1]), None) if stsd else None
        stts = video._find(data, *place, b"stts")
        # Every frame decodes to a whole frame of samples, even the last one,
        # whose duration FFmpeg shortens to where the audio ends.
        frames = frame_size = played = 0
        if stts:
            count = struct.unpack(">I", data[stts[0] + 4:stts[0] + 8])[0]
            for i in range(count):
                at = stts[0] + 8 + i * 8
                samples, delta = struct.unpack(">II", data[at:at + 8])
                frames += samples
                frame_size = max(frame_size, delta)
                played += samples * delta
        total = frames * frame_size
        priming = length = None
        edts = video._find(data, body, stop, b"edts")
        elst = video._find(data, *edts, b"elst") if edts else None
        if elst:
            version = data[elst[0]]
            count = struct.unpack(">I", data[elst[0] + 4:elst[0] + 8])[0]
            if count == 1:
                at = elst[0] + 8
                if version == 1:
                    duration, media_time = struct.unpack(">Qq", data[at:at + 16])
                else:
                    duration, media_time = struct.unpack(">Ii", data[at:at + 8])
                # The length is the track's duration less the priming (exact,
                # unlike the edit's duration, which is in the coarser movie scale).
                if media_time >= 0 and duration:
                    priming = media_time
                    length = played - media_time
        return {"codec": entry[0] if entry else None, "total": total,
                "priming": priming, "length": length}
    return None

