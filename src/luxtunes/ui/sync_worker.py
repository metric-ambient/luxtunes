"""Runs an iPod or phone sync in the background, so LuxTunes stays usable meanwhile.

The sync gets its own connection to the library (SQLite connections can't be
shared between threads). It reports progress with signals; the main window
shows them in the Now Playing display. Before changing anything on the iPod
it may ask the main window to confirm (confirm_needed), and waits for the
answer. A sync started on the phone over Wi-Fi (remote: core/android/remote.py)
sends its progress and its questions to the phone instead, and the phone can
cancel it.
"""

from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QThread, Signal

from luxtunes.core import db, sync_log
from luxtunes.core.ipod import settings as ipod_settings, sync as ipod_sync
from luxtunes.core.ipod.errors import IPodDatabaseError


def needs_confirm(first_time: bool, removing: int) -> bool:
    """Only the first LuxTunes sync that takes songs off a device (or a very
    big removal) needs a yes."""
    return removing > 0 and (first_time or removing >= 100)


def _bullets(names, most: int = 15) -> str:
    names = list(names)
    return "\n".join(f"• {n}" for n in names[:most]) + ("\n…" if len(names) > most else "")


class SyncWorker(QThread):
    progress = Signal(str, int, int)          # text, done, total
    confirm_needed = Signal(int, int, object)  # songs to add, to remove, [Removal]
    playlists_confirm_needed = Signal(object)  # names of playlists the phone deleted
    rename_confirm_needed = Signal(str, str)   # the library's name here, the phone's new one
    succeeded = Signal(object)                # SyncReport
    failed = Signal(str)

    def __init__(self, db_path: str, ipod, device_key: str, parent=None, remote=None,
                 first_time: bool = False):
        super().__init__(parent)
        self.remote = remote                  # remote.Remote: the phone started this sync
        self.first_time = first_time
        self.db_path = db_path
        self.ipod = ipod
        self.device_key = device_key
        self._stop = threading.Event()
        self._answered = threading.Event()
        self._answer = False
        self.log_path = None                  # this sync's log (see core/sync_log.py)

    # Called from the main window ---------------------------------------------------------
    def stop(self):
        """Stop as soon as it's safe (the songs copied so far are kept)."""
        self._stop.set()
        self._answer_with(False)

    def answer(self, ok: bool):
        self._answer_with(ok)

    def _answer_with(self, ok: bool):
        self._answer = ok
        self._answered.set()

    # Runs in the background thread --------------------------------------------------------
    def _progress(self, text, done, total):
        self.progress.emit(text, done, total)
        if self.remote is not None and not self.remote.progress(text, done, total):
            self._stop.set()                  # cancelled on the phone
        return not self._stop.is_set()

    def _confirm_playlists(self, names):
        if self.remote is not None:
            choice = self.remote.ask(
                f"These playlists were deleted on this phone:\n\n{_bullets(names)}\n\n"
                "Delete them from the library too? Their songs stay in the library. Keep them, "
                "and they come back to this phone.",
                [["delete", "Delete Playlists", "destructive"], ["keep", "Keep Playlists", "normal"]],
                "keep")
            return choice == "delete" and not self._stop.is_set()
        self._answered.clear()
        self.playlists_confirm_needed.emit(list(names))
        self._answered.wait()
        return self._answer and not self._stop.is_set()

    def _confirm_rename(self, current, new):
        if self.remote is not None:
            choice = self.remote.ask(
                f"The library was renamed on this phone.\n\nOn this phone: “{new}”\n"
                f"On the computer: “{current}”\n\nUse this phone's name? If you keep the "
                "computer's name, it comes back to this phone.",
                [["use", f"Use “{new}”", "normal"], ["keep", f"Keep “{current}”", "normal"]],
                "keep")
            return choice == "use" and not self._stop.is_set()
        self._answered.clear()
        self.rename_confirm_needed.emit(current, new)
        self._answered.wait()
        return self._answer and not self._stop.is_set()

    def _confirm(self, adding, removing, removals=()):
        if self.remote is not None:
            if not needs_confirm(self.first_time, removing):
                return not self._stop.is_set()
            details = [f"{r.name} — {r.artist}" + (f" ({r.reason})" if r.reason else "")
                       for r in removals]
            choice = self.remote.ask(
                f"This sync takes {removing:,} item{'s' if removing != 1 else ''} off this phone "
                f"and adds {adding:,}. Continue?",
                [["sync", "Sync", "destructive"], ["cancel", "Cancel", "normal"]], "cancel",
                details)
            if choice != "sync":
                self._stop.set()
            return choice == "sync" and not self._stop.is_set()
        self._answered.clear()
        self.confirm_needed.emit(adding, removing, list(removals))
        self._answered.wait()
        return self._answer and not self._stop.is_set()

    def run(self):
        name = getattr(self.ipod, "name", None) or self.device_key
        with sync_log.SyncLog(sync_log.folder_for(self.db_path), name) as path:
            self.log_path = path
            self._run()

    def _run(self):
        log = logging.getLogger("luxtunes.sync")
        conn = None
        try:
            conn = db.connect(self.db_path)
            if self.device_key.startswith("android:"):
                from luxtunes.core.android import sync as android_sync
                record = android_sync.load_record(conn, self.ipod)
                report = android_sync.sync(conn, self.ipod, record, self._progress, self._confirm,
                                           self._confirm_playlists, stop=self._stop,
                                           confirm_rename=self._confirm_rename)
            else:
                record = ipod_settings.load_device(conn, self.device_key, self.ipod.name,
                                                   self.ipod.model_number, self.ipod.serial)
                report = ipod_sync.sync(conn, self.ipod, record, self._progress, self._confirm)
            log.info("finished: %d added, %d removed, %d playlists%s", report.added,
                     report.removed, report.playlists, " (stopped)" if report.cancelled else "")
            for problem in report.problems:
                log.warning("problem: %s", problem)
            self.succeeded.emit(report)
        except ipod_sync.SyncCancelled:
            log.info("stopped")
            report = ipod_sync.SyncReport(cancelled=True)
            self.succeeded.emit(report)
        except (IPodDatabaseError, OSError) as error:
            log.exception("the sync didn't finish")
            self.failed.emit(str(error))
        except Exception as error:          # never let a crash in the thread go unreported
            log.exception("the sync didn't finish")
            self.failed.emit(f"{type(error).__name__}: {error}")
        finally:
            if conn is not None:
                conn.close()


class FormatWorker(QThread):
    """Format iPod (core/ipod/format_ipod.py) in the background: removing
    thousands of files from an iPod takes a while."""
    progress = Signal(str)
    succeeded = Signal(object)                # format_ipod.FormatReport
    failed = Signal(str)

    def __init__(self, ipod, parent=None):
        super().__init__(parent)
        self.ipod = ipod

    def run(self):
        from luxtunes.core.ipod import format_ipod
        try:
            report = format_ipod.format_ipod(self.ipod, self.progress.emit)
        except Exception as error:            # (IPodDatabaseError above all)
            logging.getLogger(__name__).exception("formatting the iPod failed")
            self.failed.emit(str(error))
            return
        self.succeeded.emit(report)
