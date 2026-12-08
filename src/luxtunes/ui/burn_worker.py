"""Burn Playlist to Disc, in the background: the songs are made into CD audio,
then written (core/burn.py). Stopping works while the songs are prepared; once
writing has begun it cannot be stopped without spoiling the disc."""

from __future__ import annotations

import os
import threading

from PySide6.QtCore import QThread, Signal

from luxtunes.core import burn
from luxtunes.core.paths import find_file, find_program

PREPARING_SHARE = 0.15          # of the bar: preparing the songs; the rest is writing


class BurnWorker(QThread):
    preparing = Signal(int, int, str)       # done, total, song name
    writing = Signal()                      # the disc is being written: no stopping now
    written = Signal(float)                 # the whole bar, 0..1
    done = Signal(str, bool)                # problem ("" if none), stopped

    def __init__(self, tracks: list[dict], seconds: float, burner: str, device: str,
                 parent=None):
        super().__init__(parent)
        self.tracks = tracks
        self.seconds = seconds
        self.burner = burner
        self.device = device
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        folder = None
        try:
            ffmpeg = find_program("ffmpeg")
            if ffmpeg is None:
                raise burn.BurnError("Burning needs FFmpeg, which is not installed.")
            folder = burn.work_folder(self.seconds)
            files = []
            total = len(self.tracks)
            for number, track in enumerate(self.tracks):
                if self._stop.is_set():
                    self.done.emit("", True)
                    return
                self.preparing.emit(number, total, track.get("name") or "")
                self.written.emit(PREPARING_SHARE * number / total)
                source = find_file(track.get("location"))
                if source is None:
                    raise burn.BurnError(f"The file of “{track.get('name')}” is missing.")
                target = os.path.join(folder, f"{number + 1:02d}.wav")
                burn.decode(ffmpeg, source, target)
                files.append(target)
            if self._stop.is_set():
                self.done.emit("", True)
                return
            self.writing.emit()
            burn.write(self.burner, self.device, files,
                       lambda f: self.written.emit(PREPARING_SHARE + (1 - PREPARING_SHARE) * f))
            self.done.emit("", False)
        except burn.BurnError as error:
            self.done.emit(str(error), False)
        except Exception as error:              # never leave the window waiting
            self.done.emit(f"The CD could not be burned. ({error})", False)
        finally:
            if folder:
                burn.remove_folder(folder)
