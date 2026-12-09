"""Finding sponsor segments in podcast episodes, in the background
(core/podcast_skips.py), with its own connection to the library. Stoppable;
what is done is kept, and the next start carries on with the rest."""

from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QThread, Signal

from luxtunes.core import db, podcast_skips
from luxtunes.core.paths import find_program

log = logging.getLogger(__name__)


class SkipWorker(QThread):
    progress = Signal(int, int, str)          # episodes done, of how many, stage ("read", "compare")
    done = Signal(int, bool)                  # segments found (-1: stopped), stopped

    def __init__(self, db_path: str, parent=None):
        super().__init__(parent)
        self.db_path = db_path
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        conn = db.connect(self.db_path)
        try:
            found = podcast_skips.analyze(conn, find_program("ffmpeg"),
                                          progress=lambda d, t, stage: self.progress.emit(d, t, stage),
                                          stop=self._stop.is_set)
        except Exception:                      # never leave the window waiting
            log.exception("finding sponsor segments failed")
            found = 0
        finally:
            conn.close()
        self.done.emit(found, found < 0)
