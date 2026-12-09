"""Podcasts, in the background so the window stays usable: reading feeds, then
downloading episodes. Only started after you said yes to going online (or
turned on Podcast Settings → Refresh podcasts without asking). The
library itself is only changed on the main thread (MainWindow), from what
these report."""

from __future__ import annotations

import os
import threading
from collections import deque

from PySide6.QtCore import QThread, Signal

from luxtunes.core import podcasts


class FeedWorker(QThread):
    """Reads each feed: feeds is [(feed id or None for a new subscription, address)]."""
    read = Signal(object, str, object, str)     # feed id or None, address, podcasts.Feed or None, problem
    progress = Signal(int, int, str)            # feeds done, in all, which

    def __init__(self, feeds: list[tuple], approved: bool, parent=None):
        super().__init__(parent)
        self.feeds = list(feeds)
        self.approved = approved
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        for done, (feed_id, url) in enumerate(self.feeds):
            if self._stop.is_set():
                break
            self.progress.emit(done, len(self.feeds), url)
            try:
                self.read.emit(feed_id, url, podcasts.fetch_feed(url, approved=self.approved), "")
            except (podcasts.FeedError, OSError, ValueError) as error:
                self.read.emit(feed_id, url, None, _say(error))
            except Exception as error:      # never let a crash in the thread go unreported
                self.read.emit(feed_id, url, None, f"{type(error).__name__}: {error}")


class _Either:
    """Stops a download when either event is set (all of them, or just this one)."""
    def __init__(self, a, b):
        self.a, self.b = a, b

    def is_set(self) -> bool:
        return self.a.is_set() or self.b.is_set()


class DownloadWorker(QThread):
    """Downloads episodes (podcasts.Download) one after another, each podcast's
    cover once. More can be added while it runs (add), and one can be taken
    off (cancel_episode): waiting, it is dropped; downloading, it stops and
    the next one starts."""
    downloaded = Signal(int, str, object, str)  # episode id, file (or ""), cover bytes or None, problem
    progress = Signal(int, int, str, int, int)  # episodes done, in all, title, bytes so far, expected
    started_episode = Signal(int)               # this episode is downloading now
    cancelled_episode = Signal(int)             # this episode was taken off

    def __init__(self, downloads: list, covers: dict, approved: bool, parent=None):
        super().__init__(parent)
        self.downloads = deque(downloads)
        self.covers = dict(covers)               # podcast name -> its cover's address
        self.approved = approved
        self._stop = threading.Event()
        self._skip = threading.Event()           # stop just the episode downloading
        self._lock = threading.RLock()
        self._ended = False                      # takes no more (add says so)
        self.current = None
        self._images: dict = {}

    def stop(self):
        self._stop.set()

    def add(self, downloads: list) -> bool:
        """More episodes, at the end of the line. False once it has ended."""
        with self._lock:
            if self._ended or self._stop.is_set():
                return False
            have = self._queued_ids()
            for item in downloads:
                if item.episode_id not in have:
                    have.add(item.episode_id)
                    self.downloads.append(item)
            return True

    def _queued_ids(self) -> set:
        ids = {d.episode_id for d in self.downloads}
        if self.current is not None:
            ids.add(self.current.episode_id)
        return ids

    def queued_ids(self) -> set:
        with self._lock:
            return self._queued_ids()

    def downloading_id(self):
        with self._lock:
            return self.current.episode_id if self.current is not None else None

    def cancel_episode(self, episode_id: int) -> bool:
        with self._lock:
            if self.current is not None and self.current.episode_id == episode_id:
                self._skip.set()             # run() says cancelled_episode when it stops
                return True
            waiting = next((d for d in self.downloads if d.episode_id == episode_id), None)
            if waiting is None:
                return False
            self.downloads.remove(waiting)
        self.cancelled_episode.emit(episode_id)      # (outside the lock: its slots ask again)
        return True

    def _cover(self, podcast: str):
        if podcast not in self._images:
            self._images[podcast] = podcasts.fetch_image(self.covers.get(podcast, ""),
                                                         approved=self.approved)
        return self._images[podcast]

    def run(self):
        done = 0
        while True:
            with self._lock:
                if self._stop.is_set() or not self.downloads:
                    self.current = None
                    self._ended = True
                    break
                item = self.current = self.downloads.popleft()
                self._skip.clear()
                total = done + 1 + len(self.downloads)
            self.started_episode.emit(item.episode_id)
            self.progress.emit(done, total, item.title, 0, 0)
            last = [0]

            def tell(got, expected, d=done, t=item.title):
                if got - last[0] >= 1_000_000:       # about once a megabyte
                    last[0] = got
                    self.progress.emit(d, d + 1 + len(self.downloads), t, got, expected)
            try:
                os.makedirs(os.path.dirname(item.target), exist_ok=True)
                path = podcasts.download_episode(item.url, item.target, approved=self.approved,
                                                 stop=_Either(self._stop, self._skip),
                                                 progress=tell)
                self.downloaded.emit(item.episode_id, path, self._cover(item.podcast), "")
                done += 1
            except InterruptedError:
                if self._stop.is_set():
                    break
                self.cancelled_episode.emit(item.episode_id)     # just this one: carry on
            except (podcasts.FeedError, OSError, ValueError) as error:
                self.downloaded.emit(item.episode_id, "", None, _say(error))
            except Exception as error:
                self.downloaded.emit(item.episode_id, "", None, f"{type(error).__name__}: {error}")
        with self._lock:
            self.current = None
            self._ended = True


def _say(error) -> str:
    """A problem in words (urllib's errors wrap the reason)."""
    reason = getattr(error, "reason", None)
    if reason is not None and not isinstance(reason, int):
        return str(reason)
    code = getattr(error, "code", None)
    if code:
        return f"the site answered {code} {getattr(error, 'msg', '') or ''}".strip()
    return str(error) or type(error).__name__
