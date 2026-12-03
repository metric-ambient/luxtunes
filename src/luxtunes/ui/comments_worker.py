"""Once per library, in the background: MP3s (and WAV and AIFF files) with no
comment in the library get the comment from their file, of whichever kind it is
there (an old ID3v1 tag's, one moved into the newer tag, or one a program wrote
under its own description: tags.file_comment). With its own connection to the library; stoppable, and tried again at the
next start until it has gone through every song."""

from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal

from luxtunes.core import db
from luxtunes.core.paths import find_file
from luxtunes.core.tags import file_comment

# (Was "id3v1_comments_read" while only ID3v1 tags were read: a new key, so
# every library is looked through once more for the other kinds.)
DONE_KEY = "file_comments_read"


def needed(conn) -> bool:
    return db.get_setting(conn, DONE_KEY) != "1"


class CommentsWorker(QThread):
    found = Signal(int, str)                  # track id, comment

    def __init__(self, db_path: str, parent=None):
        super().__init__(parent)
        self.db_path = db_path
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        conn = db.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT id, location FROM tracks WHERE (comments IS NULL OR comments = '') "
                "AND (lower(location) LIKE '%.mp3' OR lower(location) LIKE '%.wav' "
                "OR lower(location) LIKE '%.aif' OR lower(location) LIKE '%.aiff') "
                "ORDER BY id").fetchall()
            for track_id, location in rows:
                if self._stop.is_set():
                    return
                path = find_file(location)
                comment = file_comment(path) if path else ""
                if comment:
                    with conn:
                        conn.execute("UPDATE tracks SET comments = ? WHERE id = ? AND "
                                     "(comments IS NULL OR comments = '')", (comment, track_id))
                    self.found.emit(track_id, comment)
            db.set_setting(conn, DONE_KEY, "1")
        finally:
            conn.close()
