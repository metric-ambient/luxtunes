"""Plays the player's audio through the equalizer.

QMediaPlayer has no way to change its sound, but (Qt 6.8 and newer) it can
hand over each piece of decoded audio as it plays it (QAudioBufferOutput).
While the equalizer is in use, the player's own output is muted and those
pieces go through the filter (core/equalizer.py) to an audio sink of ours.
The player's muted output keeps the timing, so the pieces arrive at exactly
the pace they're played.

The filtering and our audio sink run in a thread of their own, so a busy
window (dragging sliders, scrolling a long list) never makes the sound stutter.

The same pieces feed the visualizer in the display at the top (set_levels):
its band levels are worked out in that thread too (core/spectrum.py) and sent
to the window about 30 times a second. Without the equalizer, the pieces are
only looked at: the player's own output stays on, and nothing is filtered.
"""

from __future__ import annotations

import ctypes
import logging
import time

import numpy as np
from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

from luxtunes.core import equalizer, spectrum

try:
    from PySide6.QtMultimedia import QAudioBuffer, QAudioBufferOutput
except ImportError:                       # Qt older than 6.8
    QAudioBuffer = QAudioBufferOutput = None

log = logging.getLogger(__name__)

CHANNELS = 2
BUFFER_SECONDS = 0.2          # the sink's own buffer
MAX_BEHIND_SECONDS = 0.4      # more waiting than this (the window was busy): drop the oldest
LEVEL_BANDS = 18              # visualizer bars for each side (left and right)
LEVELS_PER_SECOND = 30        # how often the visualizer is sent new levels


def available() -> bool:
    return QAudioBufferOutput is not None


def _format(rate: int) -> QAudioFormat:
    fmt = QAudioFormat()
    fmt.setSampleRate(rate)
    fmt.setChannelCount(CHANNELS)
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
    return fmt


def _raw(buffer) -> bytes:
    """The buffer's bytes (PySide6 versions hand them over differently)."""
    size = buffer.byteCount()
    data = buffer.constData()
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data)[:size]
    if hasattr(data, "toBytes"):                  # shiboken VoidPtr
        try:
            return bytes(data.toBytes())[:size]
        except Exception:
            pass
    return ctypes.string_at(int(data), size)


_DTYPES = {
    QAudioFormat.SampleFormat.Float: (np.float32, 1.0, 0.0),
    QAudioFormat.SampleFormat.Int16: (np.int16, 1 / 32768, 0.0),
    QAudioFormat.SampleFormat.Int32: (np.int32, 1 / 2147483648, 0.0),
    QAudioFormat.SampleFormat.UInt8: (np.uint8, 1 / 128, -128.0),
}


def samples(buffer) -> np.ndarray | None:
    """A QAudioBuffer as float32 stereo, shape (frames, 2)."""
    fmt = buffer.format()
    kind = _DTYPES.get(fmt.sampleFormat())
    channels = fmt.channelCount()
    if kind is None or channels < 1:
        return None
    dtype, scale, offset = kind
    data = np.frombuffer(_raw(buffer), dtype=dtype)
    data = data[: len(data) // channels * channels].reshape(-1, channels)
    data = (data.astype(np.float32) + offset) * scale
    if channels == 1:
        return np.repeat(data, 2, axis=1)
    return np.ascontiguousarray(data[:, :2])


class _AudioWorker(QObject):
    """Lives in the audio thread: filters the pieces and feeds our sink, and
    works out the visualizer's levels."""

    levels = Signal(object)                # (left, right): LEVEL_BANDS levels each, 0..1

    def __init__(self):
        super().__init__()
        self._levels_on = False
        self._analyzers = None             # (left, right) while the visualizer is on
        self._levels_rate = 0
        self._last_levels = 0.0
        self._rate = 0
        self._sink = None
        self._io = None
        self._filter = None
        self._preset = equalizer.Preset("Flat")
        self._volume = 1.0
        self._pending = bytearray()
        self._paused = False
        self._suspended = False            # our sink is suspended
        self._timer = None

    @Slot(int)
    def open(self, rate: int) -> None:
        if self._timer is None:            # made here, in the audio thread
            self._timer = QTimer(self)
            self._timer.setInterval(15)
            self._timer.timeout.connect(self._drain)
        self._close()
        fmt = _format(rate)
        self._rate = rate
        self._sink = QAudioSink(QMediaDevices.defaultAudioOutput(), fmt, self)
        self._sink.setBufferSize(int(rate * BUFFER_SECONDS) * fmt.bytesPerFrame())
        self._sink.setVolume(self._volume)
        self._io = self._sink.start()
        self._suspended = False
        self.pause(self._paused)
        self._filter = equalizer.StreamFilter(rate, CHANNELS)
        self._filter.set_preset(self._preset)
        self._timer.start()

    @Slot()
    def close(self) -> None:
        if self._timer is not None:
            self._timer.stop()
        self._close()

    def _close(self) -> None:
        if self._sink is not None:
            self._sink.stop()
            self._sink.deleteLater()
        self._sink = self._io = self._filter = None
        self._pending.clear()

    @Slot(bool)
    def set_levels(self, on: bool) -> None:
        self._analyzers = None
        self._levels_rate = 0
        self._levels_on = on

    def _send_levels(self, block: np.ndarray, rate: int) -> None:
        if not self._levels_on or not rate:
            return
        if self._analyzers is None or rate != self._levels_rate:
            self._analyzers = (spectrum.Analyzer(rate, LEVEL_BANDS),
                               spectrum.Analyzer(rate, LEVEL_BANDS))
            self._levels_rate = rate
        left = self._analyzers[0].feed(block[:, :1])
        right = self._analyzers[1].feed(block[:, 1:2])
        now = time.monotonic()
        if left is None or right is None or now - self._last_levels < 1 / LEVELS_PER_SECOND:
            return
        self._last_levels = now
        self.levels.emit((left, right))

    @Slot(object)
    def set_preset(self, preset) -> None:
        self._preset = preset
        if self._filter is not None:
            self._filter.set_preset(preset)

    @Slot(float)
    def set_volume(self, volume: float) -> None:
        self._volume = volume
        if self._sink is not None:
            self._sink.setVolume(volume)

    @Slot()
    def flush(self) -> None:
        self._pending.clear()
        if self._filter is not None:
            self._filter.reset()
        if self._sink is not None:
            self._sink.stop()
            self._io = self._sink.start()
            self._suspended = False
            self.pause(self._paused)

    @Slot(bool)
    def pause(self, paused: bool) -> None:
        self._paused = paused
        if self._sink is None or paused == self._suspended:
            return
        if paused:
            self._sink.suspend()
        else:
            self._sink.resume()
        self._suspended = paused

    # The slot takes a QAudioBuffer, not a Python object: Qt then hands each
    # piece to this thread by itself. As "object", every piece had to be made
    # into a Python object in Qt's own playback thread first, which needs
    # Python's lock; when the window's thread (holding that lock) stopped the
    # song at that moment, it waited for the playback thread for ever and
    # LuxTunes froze (the equalizer on, as one song handed over to the next).
    @Slot(QAudioBuffer if QAudioBuffer is not None else object)   # (Qt 6.8+ only uses it)
    def on_buffer(self, buffer) -> None:
        if not buffer.isValid() or buffer.frameCount() == 0:
            return                                # the end of a song
        if self._sink is None:                    # no equalizer: only the visualizer
            try:
                block = samples(buffer)
                if block is not None:
                    self._send_levels(block, buffer.format().sampleRate() or 48_000)
            except Exception:
                log.exception("visualizer: a piece of audio couldn't be looked at")
            return
        try:
            rate = buffer.format().sampleRate()
            if rate and rate != self._rate:
                self.open(rate)
            block = samples(buffer)
            if block is None:
                return
            filtered = self._filter.process(block)
            self._pending += filtered.tobytes()
            self._send_levels(filtered, self._rate)          # what is heard
        except Exception:
            log.exception("equalizer: a piece of audio couldn't be processed")
            return
        frame = 4 * CHANNELS
        most = int(self._rate * MAX_BEHIND_SECONDS) * frame
        if len(self._pending) > most:
            del self._pending[: len(self._pending) - most]
        self._drain()

    def _drain(self) -> None:
        if self._io is None or not self._pending:
            return
        frame = 4 * CHANNELS
        free = self._sink.bytesFree() // frame * frame
        if free <= 0:
            return
        written = self._io.write(bytes(self._pending[:free]))
        if written and written > 0:
            del self._pending[:written]


class EqualizerOutput(QObject):
    """Used from the window's thread; the work happens in the audio thread."""

    _open = Signal(int)
    _close = Signal()
    _preset = Signal(object)
    _volume = Signal(float)
    _flush = Signal()
    _pause = Signal(bool)
    _levels = Signal(bool)
    levels = Signal(object)             # the visualizer's (left, right) levels

    def __init__(self, media_player, parent=None):
        super().__init__(parent)
        self._media_player = media_player
        self._buffers = None
        self._thread = None
        self._worker = None
        self._eq_on = False             # the equalizer's sound is playing
        self._levels_on = False         # the visualizer wants levels

    def _ensure_thread(self) -> None:
        if self._thread is not None:
            return
        self._thread = QThread(self)
        self._thread.setObjectName("LuxTunes audio")
        self._worker = _AudioWorker()
        self._worker.moveToThread(self._thread)
        self._thread.finished.connect(self._worker.deleteLater)
        self._open.connect(self._worker.open)
        self._close.connect(self._worker.close)
        self._preset.connect(self._worker.set_preset)
        self._volume.connect(self._worker.set_volume)
        self._flush.connect(self._worker.flush)
        self._pause.connect(self._worker.pause)
        self._levels.connect(self._worker.set_levels)
        self._worker.levels.connect(self.levels)      # to the window's thread
        self._thread.start()

    @property
    def active(self) -> bool:
        """The equalizer's sound is playing (the player's own is muted)."""
        return self._eq_on

    def _rate(self) -> int:
        return QMediaDevices.defaultAudioOutput().preferredFormat().sampleRate() or 48000

    def _take_audio(self) -> None:
        """Hand the player's audio pieces to the audio thread (once)."""
        if self._buffers is not None:
            return
        self._buffers = QAudioBufferOutput(_format(self._rate()), self)
        # Straight to the audio thread, never through the window's.
        self._buffers.audioBufferReceived.connect(self._worker.on_buffer)
        self._media_player.setAudioBufferOutput(self._buffers)

    def _release_audio(self) -> None:
        """No longer needed by the equalizer or the visualizer: let go."""
        if self._buffers is None or self._eq_on or self._levels_on:
            return
        self._media_player.setAudioBufferOutput(None)
        self._buffers.deleteLater()
        self._buffers = None

    def start(self) -> None:
        if self._eq_on or not available():
            return
        self._ensure_thread()
        rate = self._rate()
        self._open.emit(rate)
        self._eq_on = True
        self._take_audio()
        log.info("equalizer output started (%d Hz)", rate)

    def stop(self) -> None:
        if not self._eq_on:
            return
        self._eq_on = False
        self._close.emit()
        self._release_audio()
        log.info("equalizer output stopped")

    def set_levels(self, on: bool) -> None:
        """The visualizer is showing (on) or not: look at the audio for it."""
        on = bool(on) and available()
        if on == self._levels_on:
            return
        self._ensure_thread()
        self._levels_on = on
        self._levels.emit(on)
        if on:
            self._take_audio()
        else:
            self._release_audio()

    def attach(self, media_player) -> None:
        """Playback moved to another QMediaPlayer (crossfade or gapless): take
        its audio from now on."""
        if media_player is self._media_player:
            return
        if self._buffers is not None:
            self._media_player.setAudioBufferOutput(None)
            media_player.setAudioBufferOutput(self._buffers)
        self._media_player = media_player

    def shutdown(self) -> None:
        """When LuxTunes closes: end the audio thread."""
        self.set_levels(False)
        self.stop()
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait(2000)
            self._thread = None

    def set_preset(self, preset: equalizer.Preset) -> None:
        self._ensure_thread()
        self._preset.emit(preset)

    def set_volume(self, volume: float) -> None:
        if self._thread is not None:
            self._volume.emit(float(volume))

    def flush(self) -> None:
        """Drop what's waiting to be heard (a seek or a new song)."""
        if self._thread is not None:
            self._flush.emit()

    def pause(self, paused: bool) -> None:
        if self._thread is not None:
            self._pause.emit(paused)
