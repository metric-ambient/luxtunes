"""A sync started on the phone (Wi-Fi sync, wifi.py): the phone chooses what
to sync, sees the progress, and answers the sync's questions.

When a phone connects with "start": "sync", a Session runs on its own
thread: it sends the phone its sync choices ("choices": the settings it may
change, the library's catalogue, the space on the phone and an estimate), and
the phone answers with "estimate" (send the choices again, with a new
estimate), "sync" (save the choices, as Apply does, and sync), or "close".
The sync itself is started by the window (start_sync), so it shows and runs
like any other; while it runs, the sync worker sends "progress" (the phone's
answer can cancel it) and "ask" (the questions LuxTunes would otherwise ask
here), and the Session sends "done" at the end. After "done" the phone
closes the connection (a new Sync Now starts a new one): that is the
normal end, as an Eject is, and the Session ends quietly.

The messages are in docs/wifi-sync-protocol.md. No Qt in here.
"""

from __future__ import annotations

import copy
import logging
import threading
import time

from luxtunes.core.ipod import plan as ipod_plan
from luxtunes.core.ipod import settings as ipod_settings
from luxtunes.core.ipod.settings import (BIT_RATES, EPISODE_RULES, MOVIE_RULES, PODCAST_RULES,
                                         PODCAST_SCOPES, TV_SCOPES, SyncSettings)

log = logging.getLogger(__name__)

PROGRESS_EVERY = 0.5        # seconds between progress messages (one more when the text changes)
MAX_LIST = 100_000          # entries in one list of choices from the phone
MAX_TEXT = 1000

# What the phone may change, by kind of value.
FLAGS = ("only_checked", "convert", "sync_music", "include_music_videos", "autofill",
         "sync_movies", "movies_auto", "sync_tv", "tv_auto", "sync_podcasts", "podcasts_auto",
         "sync_books", "android_delete_unselected")
LISTS = ("playlists", "artists", "albums", "genres", "movies", "tv_shows", "tv_episodes",
         "podcast_shows", "podcast_episodes", "books")
OPTIONS = {
    "music_mode": [["all", "Entire music library"],
                   ["library_playlists", "Entire music library and selected playlists"],
                   ["selected", "Selected playlists, artists, albums, and genres"]],
    "movies_rule": [[r, r] for r in MOVIE_RULES],
    "tv_rule": [[r, r] for r in EPISODE_RULES],
    "tv_scope": [[r, r] for r in TV_SCOPES],
    "podcasts_rule": [[r, r] for r in PODCAST_RULES],
    "podcasts_scope": [[r, r] for r in PODCAST_SCOPES],
    "books_mode": [["all", "All audiobooks"], ["selected", "Selected audiobooks"]],
    "convert_kbps": [[k, f"{k} kbps"] for k in BIT_RATES],
}
FIELDS = FLAGS + LISTS + tuple(OPTIONS)


# ---- The choices --------------------------------------------------------------------------

def phone_settings(settings: SyncSettings) -> dict:
    return {name: copy.deepcopy(getattr(settings, name)) for name in FIELDS}


def apply_choices(settings: SyncSettings, sent) -> SyncSettings:
    """A copy of settings with the phone's choices in it. Anything the phone may
    not change, or that is not a usable value, is left as it was."""
    new = copy.deepcopy(settings)
    if not isinstance(sent, dict):
        return new
    for name, value in sent.items():
        if name in FLAGS and isinstance(value, bool):
            setattr(new, name, value)
        elif name in LISTS and isinstance(value, list) and len(value) <= MAX_LIST \
                and all(isinstance(v, str) and len(v) <= MAX_TEXT for v in value):
            setattr(new, name, list(dict.fromkeys(value)))
        elif name in OPTIONS and value in [choice[0] for choice in OPTIONS[name]] \
                and type(value) is type(OPTIONS[name][0][0]):
            setattr(new, name, value)
    return new


def catalogue(conn) -> dict:
    """What can be chosen, as the sync page's lists show it (no file paths)."""
    choices = ipod_plan.library_choices(conn, phone=True)
    return {
        "playlists": [{"id": p["persistent_id"], "name": p["name"], "smart": bool(p["is_smart"])}
                      for p in choices.playlists],
        "artists": list(choices.artists),
        "albums": [{"key": key, "name": label} for key, label in choices.albums],
        "genres": list(choices.genres),
        "movies": [{"id": m["persistent_id"], "name": m.get("name") or "",
                    "minutes": round((m.get("total_time") or 0) / 60000),
                    "bytes": m.get("size") or 0} for m in choices.movies],
        "podcasts": [{"name": show, "episodes": [
            {"id": e["persistent_id"], "name": e.get("name") or "",
             "date": (e.get("release_date") or e.get("date_added") or "")[:10],
             "played": bool(e.get("play_count")), "bytes": e.get("size") or 0}
            for e in choices.episodes if ipod_plan.podcast_show(e) == show]}
            for show in choices.shows],
        "books": [{"key": key, "name": label, "bytes": choices.book_details.get(key, {})
                   .get("size", 0)} for key, label in choices.books],
        "tv": [{"name": show or "Untitled", "key": show, "episodes": [
            {"id": e["persistent_id"], "name": e.get("name") or "",
             "season": e.get("season") or 0, "episode": e.get("episode_number") or 0,
             "played": bool(e.get("play_count")), "bytes": e.get("size") or 0}
            for e in choices.tv_episodes if ipod_plan.show_of(e) == show]}
            for show in choices.tv_shows],
    }


def estimate(conn, settings: SyncSettings, space) -> dict:
    """How the phone would look after a sync with these choices (as the sync
    page's capacity bar shows it)."""
    from luxtunes.core.android import sync as android_sync
    free = space.capacity - space.other if space is not None else None
    plan = ipod_plan.build_plan(conn, settings, free_space=free, seed=0,
                                kbps_for=android_sync.transfer_kbps, phone=True, video=True)
    books = len({ipod_plan.book_key(t) for t in plan.tracks
                 if t.get("media_kind") == "audiobook"})
    after = (space.capacity - space.other - plan.music_bytes - plan.video_bytes) \
        if space is not None else 0
    return {"audio": plan.music_bytes, "video": plan.video_bytes,
            "other": space.other if space is not None else 0, "free": max(0, after),
            "too_big": after < 0, "missing": len(plan.missing),
            "songs": plan.count("music"), "movies": plan.count("movie"),
            "episodes": plan.count("tvshow"), "podcasts": plan.count("podcast"),
            "books": books}


def choices_message(conn, settings: SyncSettings, space, storage: str | None) -> dict:
    return {"settings": phone_settings(settings), "fields": list(FIELDS),
            "options": OPTIONS, "catalogue": catalogue(conn),
            "capacity": {"storage": (storage or "").rsplit("/", 1)[-1],
                         "capacity": space.capacity if space else 0,
                         "free": space.free if space else 0},
            "estimate": estimate(conn, settings, space)}


# ---- While syncing --------------------------------------------------------------------------

class Remote:
    """What the sync worker uses to talk to the phone that started the sync."""

    def __init__(self, connection):
        self.connection = connection
        self.cancelled = False
        self._sent_at = 0.0
        self._sent_text = None

    def progress(self, text: str, done: int, total: int) -> bool:
        """Tell the phone (not more than every PROGRESS_EVERY seconds, unless
        the text changes). False once the person cancels on the phone."""
        now = time.monotonic()
        if text == self._sent_text and now - self._sent_at < PROGRESS_EVERY:
            return not self.cancelled
        if self.connection.asking:
            # Reported while a request is under way (a big file still going to the
            # phone): a message now would land among the file's pieces. The next
            # report, between requests, goes out instead.
            return not self.cancelled
        self._sent_at, self._sent_text = now, text
        fields = {"text": text}
        if total:
            fields.update(done=done, total=total)
        try:
            answer = self.connection.request("progress", **fields)
        except OSError:
            return not self.cancelled          # (a lost connection stops the sync anyway)
        if answer.get("cancel"):
            self.cancelled = True
        return not self.cancelled

    def ask(self, text: str, choices: list, default: str, details=None) -> str:
        """A question for the person on the phone; the choice's id. If the
        phone cannot answer, the default."""
        fields = {"title": "Sync", "text": text, "choices": choices, "default": default}
        if details:
            fields["details"] = list(details)[:2000]
        try:
            answer = self.connection.request("ask", wait=_person_time(), **fields)
        except OSError:
            return default
        choice = answer.get("choice")
        return choice if choice in [c[0] for c in choices] else default


def _person_time():
    from luxtunes.core.android import wifi
    return wifi.PERSON_TIME


class SyncRequest:
    """The phone asked for a sync: the window starts it (start_sync) and
    calls finish() when it ends."""

    def __init__(self, device_key: str, connection):
        self.device_key, self.connection = device_key, connection
        self.remote = Remote(connection)
        self.result: dict = {}
        self._done = threading.Event()

    def finish(self, added=0, removed=0, cancelled=False, problems=()) -> None:
        self.result = {"added": added, "removed": removed, "cancelled": cancelled,
                       "problems": [str(p)[:500] for p in list(problems)[:50]]}
        self._done.set()

    def wait(self) -> dict:
        self._done.wait()
        return self.result


class Session(threading.Thread):
    """One phone that started with "sync" (see the module's docstring).
    start_sync(request) is called on this thread; it must hand the request
    to the window (thread-safely) and return; the session then waits."""

    def __init__(self, connection, db_path: str, start_sync):
        super().__init__(name="Wi-Fi sync from the phone", daemon=True)
        self.connection, self.db_path, self.start_sync = connection, db_path, start_sync

    def run(self):
        from luxtunes.core import db
        conn = None
        try:
            conn = db.connect(self.db_path)
            self._run(conn)
        except OSError as error:                 # (the phone went away: no message)
            log.info("Wi-Fi sync: the phone's session ended (%s)", error)
        except Exception:
            log.exception("Wi-Fi sync: the phone's session failed")
            self.connection.close("the session failed")
        finally:
            if conn is not None:
                conn.close()

    def _run(self, conn):
        from luxtunes.core.android import device as android_device
        from luxtunes.core.android import sync as android_sync
        phone = self.connection.phone()
        settings = space = storage = None
        while not self.connection.closed:
            record = android_sync.load_record(conn, phone)
            if settings is None:                 # (measured once per sync, not per estimate)
                settings = record.settings
                storage = phone.storage(settings.android_storage, settings.android_storage_kind)
                space = android_device.space(storage, android_sync.media_bytes(storage)) \
                    if storage else None
            answer = self.connection.request(
                "choices", wait=_person_time(), **choices_message(conn, settings, space, storage))
            action = answer.get("action")
            if action == "estimate":
                settings = apply_choices(settings, answer.get("settings"))
                continue
            if action != "sync":
                self.connection.close()
                return
            settings = apply_choices(record.settings, answer.get("settings"))
            ipod_settings.save_settings(conn, record.id, settings)
            request = SyncRequest(self.connection.device_key, self.connection)
            self.start_sync(request)
            result = request.wait()
            try:
                self.connection.request("done", **result)
            finally:
                self.connection.close()          # (the phone closes it too: a normal end)
            return
