"""File → Add to Library, in the background, so LuxTunes stays usable while a
big folder is added (and you can see which file it's on).

The add gets its own connection to the library (SQLite connections can't be
shared between threads); each file is saved as soon as it's added. Adding
an iPod's songs (synced with another computer) works the same way.
"""

from __future__ import annotations

import logging
import os
import threading

from PySide6.QtCore import QThread, Signal

from luxtunes.core import add_files, db, sync_log

log = logging.getLogger(__name__)


class AddWorker(QThread):
    searching = Signal(int)                 # files found so far
    progress = Signal(int, int, str)        # done, total, file being added
    done = Signal(object)                   # add_files.AddResult

    def __init__(self, db_path: str, paths: list[str], parent=None):
        super().__init__(parent)
        self.db_path = db_path
        self.paths = paths
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        conn = None
        result = add_files.AddResult()
        try:
            conn = db.connect(self.db_path)
            result = add_files.add_paths(
                conn, self.paths, stop=self._stop,
                progress=lambda done, total, path: self.progress.emit(done, total, path),
                found_so_far=self.searching.emit)
        except Exception as error:          # never let a crash in the thread go unreported
            result.failed.append(f"{type(error).__name__}: {error}")
        finally:
            if conn is not None:
                conn.close()
            self.done.emit(result)

    @staticmethod
    def short_name(path: str) -> str:
        """"Artist/Album/01 Song.mp3" for the display: enough to find the file."""
        parts = os.path.normpath(path).split(os.sep)
        return "/".join(parts[-3:])


class TransferWorker(QThread):
    """An imported iTunes library's files, copied or moved into the LuxTunes
    Media folder (organize.bring_in), with its own connection to the library."""
    progress = Signal(int, int, str)        # done, total, song being brought in
    done = Signal(object)                   # organize.Transfer

    def __init__(self, db_path: str, track_ids: list[int], move: bool, source_root: str,
                 parent=None):
        super().__init__(parent)
        self.db_path = db_path
        self.track_ids = track_ids
        self.move = move
        self.source_root = source_root
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        from luxtunes.core import organize
        conn = None
        result = organize.Transfer({}, [])
        try:
            conn = db.connect(self.db_path)
            result = organize.bring_in(conn, self.track_ids, self.move, stop=self._stop,
                                       progress=self.progress.emit,
                                       source_root=self.source_root)
        except Exception as error:          # never let a crash in the thread go unreported
            result.problems.append(f"{type(error).__name__}: {error}")
        finally:
            if conn is not None:
                conn.close()
            self.done.emit(result)


class IPodCheckWorker(QThread):
    """Reads an iPod's song list and finds the songs that aren't in the library."""
    found = Signal(str, object, int)        # device key, [IPodSong], protected songs left out

    def __init__(self, db_path: str, ipod, parent=None, name: str = ""):
        super().__init__(parent)
        self.db_path = db_path
        self.ipod = ipod
        self.name = name or getattr(ipod, "name", "") or "iPod"

    def run(self):
        threading.current_thread().name = "iPod song check"     # (named in the log)
        songs, protected = [], 0
        try:
            with sync_log.SyncLog(sync_log.folder_for(self.db_path), self.name, "song check"):
                songs, protected = self._check()
        finally:
            self.found.emit(self.ipod.key, songs, protected)

    def _check(self) -> tuple[list, int]:
        from luxtunes.core.ipod import import_songs
        conn = None
        try:
            skipped = []
            everything = import_songs.read_ipod(self.ipod.mountpoint, skipped)
            conn = db.connect(self.db_path)
            songs = import_songs.new_songs(conn, everything, skipped)
            import_songs.log_left_out(songs, skipped)
            return songs, import_songs.protected_count(everything)
        except Exception as error:          # an unreadable iPod: just nothing to offer
            log.warning("couldn't read the iPod's songs: %s", error, exc_info=True)
            return [], 0
        finally:
            if conn is not None:
                conn.close()


class IPodImportWorker(QThread):
    """Copies an iPod's songs into the library (see core/ipod/import_songs.py)."""
    progress = Signal(int, int, str)        # done, total, song name
    done = Signal(object)                   # import_songs.ImportResult

    def __init__(self, db_path: str, songs: list, parent=None, name: str = ""):
        super().__init__(parent)
        self.db_path = db_path
        self.songs = songs
        self.name = name or "iPod"
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        from luxtunes.core.ipod import import_songs
        conn = None
        result = import_songs.ImportResult()
        threading.current_thread().name = "adding iPod songs"    # (named in the log)
        try:
            with sync_log.SyncLog(sync_log.folder_for(self.db_path), self.name, "adding songs"):
                conn = db.connect(self.db_path)
                result = import_songs.import_songs(
                    conn, self.songs, stop=self._stop,
                    progress=lambda done, total, name: self.progress.emit(done, total, name))
        except Exception as error:          # never let a crash in the thread go unreported
            result.failed.append(f"{type(error).__name__}: {error}")
        finally:
            if conn is not None:
                conn.close()
            self.done.emit(result)
