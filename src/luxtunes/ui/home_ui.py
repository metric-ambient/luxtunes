"""The Home Library's window parts (core/home_library.py):

  HomeSharing        on the computer sharing its library as the Home Library:
                     keeps the server running while sharing is on, a computer
                     is paired, and this computer is on the network where one
                     was paired. Everything the paired computers change in
                     the library is done here, on the window's thread.
  HomeSync           on a computer connected to a Home Library: sends the songs
                     added here and the details edited here, and catches up on
                     edits made elsewhere (when something waits to be sent,
                     and every 15 minutes, while on the home network); copies
                     songs from the Home Library; reads its song list for the
                     Home tab. The network part runs on threads of its own.
  PairComputerDialog Pair a Computer…: this computer's address and a one-time
                     code, until a computer pairs or the code expires.
  ConnectDialog      Connect to a Home Library…: its address and code, then
  LinkDialog         finding the songs that are on both sides, and linking them.
  HomeSettings       the paired computers, or the Home Library connected to,
                     on Preferences → Network.

Nothing here runs unless Share This Library or Connect to a Home Library is
chosen in Preferences → Network.

The texts avoid contractions: they are directions to follow exactly.
"""

from __future__ import annotations

import concurrent.futures
import logging
import queue
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from luxtunes.core import home_library, library, network_prefs, organize, tv_streaming
from luxtunes.core.android import pairing as phone_pairing
from luxtunes.core.android import wifi

log = logging.getLogger(__name__)

LOOK_EVERY = 5000                 # ms between looks at the network (sharing)
TICK = 30_000                     # ms between looks for something to send (connected)
CATCH_UP_EVERY = 15 * 60          # seconds between catching up on edits made elsewhere
CALL_TIME = 300                   # seconds the server waits for the window
SHOW_SENT_MS = 500                # songs sent are shown as sent this often (not one by one)
PREVIEWS_KEPT = 20                # files kept for listening from the Home tab
CHECK_EVERY = 6 * 3600           # s between checks of the library's files for damage
RELOAD_QUIET = 15_000             # ms without new songs before the library is shown again


def _on_home_network(found: dict | None) -> bool:
    if not found:
        return False
    address = wifi.local_address()
    return bool(address) and (not found.get("network") or wifi.on_network(address,
                                                                          found["network"]))


class _Poster(QObject):
    """Runs a function on the window's thread, from any thread."""

    run = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.run.connect(self._run)

    @staticmethod
    def _run(function):
        try:
            function()
        except Exception:
            log.exception("Home Library: a step on the window's thread failed")


# ---- Sharing ----------------------------------------------------------------------------------

class HomeSharing(QObject):
    """See the module's docstring. window: the main window (its _update_file,
    _after_edit, and reload_library show what the computers changed)."""

    _wake = Signal()

    def __init__(self, conn, window=None, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.window = window
        self.server = None
        self.problem = ""
        self._db_path = conn.execute("PRAGMA database_list").fetchone()[2]
        self._paired: dict = {}
        self._library = ""
        self._calls: queue.Queue = queue.Queue()
        self._reload_timer = QTimer(self)        # the library shown again once songs stop coming
        self._reload_timer.setSingleShot(True)
        self._reload_timer.setInterval(RELOAD_QUIET)
        self._reload_timer.timeout.connect(lambda: self.window is not None
                                           and self.window.reload_library())
        self._lrc_stop = threading.Event()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update_listening)
        self._timer.start(LOOK_EVERY)
        self._wake.connect(self._take_calls)
        self.update_listening()

    def update_listening(self):
        if self.conn is None:
            return
        allowed = home_library.sharing(self.conn)
        self._paired = home_library.computers(self.conn) if allowed else {}
        self._library = library.library_name(self.conn)
        address = wifi.local_address() if allowed and self._paired else None
        on_network = any(wifi.on_network(address, n) for n in home_library.networks(self.conn))
        want = bool(allowed and self._paired and address and on_network)
        if self.server is not None and (not want or self.server.address != address):
            self.stop()
        if want and self.server is None:
            try:
                self.server = home_library.HomeServer(
                    self._db_path, lambda: self._paired, address, home_library.port(self.conn),
                    self.call, library_name=lambda: self._library)
                self.problem = ""
                self._write_lrc_once()
                self._last_check = 0.0
            except (tv_streaming.TvError, wifi.WifiError, OSError) as error:
                if str(error) != self.problem:
                    log.warning("Home Library: %s", error)
                self.problem = str(error)

        if self.server is not None and not getattr(self, "_checking", False) and \
                time.monotonic() - getattr(self, "_last_check", 0.0) > CHECK_EVERY:
            self._check_files()

    def _check_files(self):
        """Every file of the library checked for damage (home_library.check_files),
        on a thread; a file is checked again only once it changes."""
        self._checking, self._last_check = True, time.monotonic()

        def work():
            try:
                count = home_library.check_files(
                    self._db_path, lambda new: self.call(home_library.save_keys, new),
                    self._lrc_stop)
                merged = self.call(home_library.merge_duplicates)
                damaged = len(self.call(home_library.damaged_items))
                log.info("Home Library: checked %d files (%d damaged in the library; %d "
                         "duplicates merged)", count, damaged, merged)
            except Exception:
                log.exception("Home Library: checking the files failed")
            finally:
                self._checking = False
        threading.Thread(target=work, daemon=True, name="Home Library file check").start()

    def _write_lrc_once(self):
        """Timed lyrics beside every song, once (later ones as they change)."""
        from luxtunes.core.db import get_setting, set_setting
        if get_setting(self.conn, home_library.LRC_SETTING):
            return
        set_setting(self.conn, home_library.LRC_SETTING, "1")
        threading.Thread(target=home_library.write_all_lrc, args=(self._db_path, self._lrc_stop),
                         daemon=True, name="Home Library lyrics").start()

    # -- from the server's threads --
    def call(self, function, *args):
        """Run function(conn, *args) on the window's thread; wait for it."""
        future: concurrent.futures.Future = concurrent.futures.Future()
        self._calls.put((function, args, future))
        self._wake.emit()
        try:
            return future.result(timeout=CALL_TIME)
        except concurrent.futures.TimeoutError:
            raise home_library.HomeError("LuxTunes on the Home Library is busy. Try again "
                                         "later.") from None

    # -- on the window's thread --
    def _take_calls(self):
        while True:
            try:
                function, args, future = self._calls.get_nowait()
            except queue.Empty:
                break
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(self._run(function, args))
            except BaseException as error:          # (handed to the server's thread)
                future.set_exception(error)

    def _run(self, function, args):
        if function is home_library.apply_edit:
            track_id = home_library.apply_edit(self.conn, *args, write_file=self._write_file)
            if track_id is not None and self.window is not None:
                self.window._after_edit(track_id)
                if "media_kind" in args[1]:         # (it moves to another section)
                    if self._reload_timer.isActive():
                        self._reload_soon()         # (songs are coming in)
                    else:
                        QTimer.singleShot(0, self.window.reload_library)
            return track_id
        if function is home_library.apply_delete:
            done = home_library.apply_delete(self.conn, *args)
            self._reload_soon()
            return done
        result = function(self.conn, *args)
        if function in (home_library.import_upload, home_library.apply_lists,
                        home_library.merge_duplicates):
            self._reload_soon()
        return result

    def _write_file(self, conn, track_id: int, artworks):
        if self.window is not None:
            self.window._update_file(track_id, artworks, from_home=True)
        else:
            home_library.default_write_file(conn, track_id, artworks)

    def _reload_soon(self):
        """The library changed (songs received, playlists sent): shown again once
        nothing more has come for RELOAD_QUIET, so the list does not jump back
        while songs keep coming in."""
        if self.window is not None:
            self._reload_timer.start()                 # (again from now, at each one)

    def forget(self, computer_id: str):
        home_library.forget_computer(self.conn, computer_id)
        self.update_listening()

    def stop(self):
        if self.server is not None:
            self.server.stop()
            self.server = None

    def shut_down(self):
        self._timer.stop()
        self._reload_timer.stop()
        self._lrc_stop.set()
        self.stop()


# ---- Connected -------------------------------------------------------------------------------


def preview_folder():
    """Where items played from the Home tab are kept for a while (a cache:
    nothing in it is in the library)."""
    from luxtunes.core.paths import cache_home
    return cache_home() / "luxtunes" / "Home Library previews"


def _prune_previews(folder, keep) -> None:
    """The newest PREVIEWS_KEPT files stay; older ones go."""
    try:
        files = sorted((p for p in folder.iterdir() if p.is_file()),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    for path in files[PREVIEWS_KEPT:]:
        if path != keep:
            try:
                path.unlink()
            except OSError:
                pass

class HomeSync(QObject):
    """See the module's docstring. changed(): connected, linked, or busy
    changed (the Home tab and page follow); library_loaded(dict): the Home
    Library's song list; copied(): songs were copied here."""

    changed = Signal()
    library_loaded = Signal(dict)
    library_failed = Signal(str)
    copied = Signal()

    def __init__(self, conn, activity, window=None, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.activity = activity
        self.window = window
        self.busy = False                   # sending or catching up
        self.copying = False
        self.last_result = ""               # what the last sync did (or why it could not)
        self.reachable = None               # the Home Library answered last time (None: not tried)
        self._wanted = False
        self._last_catch_up = 0.0
        self._stop = threading.Event()
        self._copy_stop = threading.Event()
        self._reload_after = False
        self._edits: queue.Queue = queue.Queue()
        self._editing = False
        self._edit_stop = threading.Event()
        self._edit_total = 0                # changes queued since the progress bar showed
        self._edit_count = [0, 0, 0]        # sent, not sent, stopped (shown when all are done)
        self._edit_index = 0                # the change being sent, of _edit_total
        self._problems_seen: list[str] = []
        self.unsent: dict[str, dict] = {}    # item -> changes not saved there yet (shown anyway)
        self.damaged: set[str] = set()       # items whose files are damaged there (last sync)
        self._sent_ids: list[int] = []          # songs sent, to show as sent (_show_sent)
        self.delete_after_repair: set[int] = set()   # songs here to delete once replaced there
        self._lists_refused = ""            # the playlists the Home Library could not take
        self._updated = 0                   # songs here changed by the sync running
        self._kind_pulled = False           # one of them moved to another section
        self._manual = False                # Sync Now was clicked
        self._poster = _Poster(self)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)
        self._timer.start(TICK)
        activity.stop_requested.connect(self._stop_requested)
        QTimer.singleShot(6000, self.tick)

    def post(self, function, *args):
        self._poster.run.emit(lambda: function(*args))

    # -- state --
    def enabled(self) -> bool:
        return self.conn is not None and home_library.connected(self.conn) and \
            home_library.server(self.conn) is not None

    def linked(self) -> bool:
        return self.enabled() and home_library.linked(self.conn)

    def name(self) -> str:
        found = home_library.server(self.conn) if self.conn is not None else None
        return (found or {}).get("name") or "Home Library"

    def _stop_requested(self, key: str):
        if key == "home":
            self._stop.set()
            self.activity.set_stopping("home", "Stopping…")
        elif key == "home_copy":
            self._copy_stop.set()
            self.activity.set_stopping("home_copy", "Stopping…")
        elif key == "home_edit":
            self._edit_stop.set()
            self.activity.set_stopping("home_edit", "Stopping…")

    # -- syncing --
    def sync_now(self):
        self._wanted = True
        self._manual = True
        self.tick()

    def tick(self):
        if not self.linked() or self.busy:
            return
        found = home_library.server(self.conn)
        if not _on_home_network(found):
            return
        new = home_library.mark_new_songs(self.conn)
        if new and self.window is not None:
            self.window._refresh_home_column()
        due = time.monotonic() - self._last_catch_up > CATCH_UP_EVERY or not self._last_catch_up
        lists = home_library.lists_waiting(self.conn)
        if lists is not None and not (self._wanted or due) and \
                home_library.lists_hash(lists) == self._lists_refused:
            lists = None                  # (refused last time: tried again at the next catch-up)
        repair = self._wanted or due or bool(self.delete_after_repair)
        if not (repair or lists is not None or home_library.has_work(self.conn)):
            return
        self._wanted = False
        work = home_library.plan(self.conn)
        work["repair"] = repair
        work["lists"] = lists
        work["refresh"] = home_library.needs_details(self.conn)
        self.busy = True
        self._stop.clear()
        self.changed.emit()
        threading.Thread(target=self._sync, args=(work, found), daemon=True,
                         name="Home Library sync").start()

    def _sync(self, work: dict, found: dict):
        client = home_library.Client(found)
        problems: list[str] = []
        sent = edits = pulled = repaired = merged = 0
        started = False
        try:
            client.hello()
            total = len(work["songs"]) + len(work["edits"])
            if total:
                started = True
                self.post(self.activity.start_task, "home", "Home Library",
                          "Sending…", "Stop sending to the Home Library")
            done = 0
            taken = {item.upper() for item in work["linked"]}    # items songs here are
            for edit in work["edits"]:
                if self._stop.is_set():
                    break
                self.post(self.activity.update_count, "home",
                          f"Sending changes to “{edit['name'] or 'Untitled'}”", done, total)
                done += 1
                artworks = None
                if edit["artwork"]:
                    artworks = home_library._artworks_of(edit["artwork"])
                try:
                    client.edit(edit["home_id"], edit["values"], artworks)
                except home_library.RequestError as error:
                    if error.answer.get("status") == 404:
                        self.post(self._unlink, [edit["track_id"]])
                    else:
                        problems.append(f"{edit['name']}: {error}")
                    continue
                edits += 1
                log.info("Home Library: sent the changes to %r (%s)", edit["name"],
                         ", ".join(sorted(edit["values"]) + (["artwork"] if artworks else [])))
                self._remember(f"Changes to “{edit['name'] or 'Untitled'}” sent to the Home "
                               "Library.")
                self.post(home_library.edit_sent, self.conn, edit["track_id"], edit["values"],
                          artworks is not None)
            for song in work["songs"]:
                if self._stop.is_set():
                    break
                self.post(self.activity.update_count, "home",
                          f"Sending “{song['name'] or 'Untitled'}”", done, total)
                done += 1
                if not song["path"]:
                    problems.append(f"{song['name']}: its file could not be found")
                    continue
                info = dict(song["info"])
                if not info.get("key"):
                    info["key"] = home_library.audio_key(song["path"])
                try:
                    home_id = client.send_song(song["path"], info, stop=self._stop)
                    if home_id.upper() in taken:    # (another song here is that item)
                        home_id = client.send_song(song["path"], info, stop=self._stop,
                                                   new=True)
                except home_library.RequestError as error:
                    problems.append(f"{song['name']}: {error}")
                    continue
                if home_id.upper() in taken:        # (a Home Library that cannot take it as new)
                    problems.append(f"{song['name']}: not sent. Update LuxTunes on the Home "
                                    "Library's computer, then send it again.")
                    self.post(home_library.not_sent, self.conn, song["track_id"])
                    continue
                taken.add(home_id.upper())
                sent += 1
                log.info("Home Library: sent %r", song["name"])
                self._remember(f"“{song['name'] or 'Untitled'}” sent to the Home Library.")
                self.post(self._song_sent, song["track_id"], home_id)
            if work.get("repair") and not self._stop.is_set():
                from luxtunes.core.paths import find_file
                damaged = client.damaged()
                self.post(self._damaged_known, set(damaged))
                # Songs here linked to an item another song here is linked to
                # (a wrong match): linked to their own item there, by their own
                # id, if it has one that no song here is linked to; otherwise
                # sent as songs of their own.
                wrong = {pid: song for pid, song in work.get("own", {}).items()
                         if song["linked_to"] in work.get("shared", ()) and pid not in damaged
                         and pid not in {i.upper() for i in work["linked"]}}
                if wrong:
                    self.post(home_library.send_details, self.conn, work.get("keepers", []))
                    there = {p.upper() for p in client.details(list(wrong))}
                    self.post(self._relink, [(s["track_id"], p) for p, s in wrong.items()
                                             if p in there])
                    self.post(self._send_again, [s["track_id"] for p, s in wrong.items()
                                                 if p not in there])
                fixable = []
                for pid in damaged:
                    song = work["here"].get(pid)
                    path = find_file(song["location"]) if song else None
                    if path and not home_library.file_damaged(path):
                        fixable.append((pid, song, path))
                # A damaged item that is a song here by its own id, while that
                # song is linked to another item (sent when the two were not
                # matched): the two are merged there. When another song here
                # is linked to that item too (a wrong match), the song is
                # linked to its own item instead, and replaces its file.
                for pid in damaged:
                    if pid in work["here"] or pid not in work.get("own", {}):
                        continue
                    song = work["own"][pid]
                    track_id, linked_to, name = song["track_id"], song["linked_to"], song["name"]
                    if linked_to in work.get("shared", ()):
                        path = find_file(song["location"])
                        if path and not home_library.file_damaged(path):
                            self.post(self._relink, [(track_id, pid)])
                            fixable.append((pid, song, path))
                        continue
                    if linked_to in damaged:
                        continue
                    try:
                        client.merge(pid, linked_to)
                    except home_library.RequestError as error:
                        if error.answer.get("status") == 404:
                            break                   # (a Home Library that cannot merge)
                        continue
                    merged += 1
                    log.info("Home Library: merged the older copy of %r there", name)
                    self._remember(f"“{name or 'Untitled'}” merged with its older copy on the "
                                   "Home Library.")
                    self.post(self._relink, [(track_id, pid)])
                    damaged = [d for d in damaged if d != pid]
                for track_id in list(self.delete_after_repair):      # (fine there already)
                    pid = next((p for p, s in work["here"].items() if s["track_id"] == track_id),
                               None)
                    if pid is not None and pid not in damaged:
                        self.post(self._repaired, track_id)
                if fixable and not started:
                    started = True
                    self.post(self.activity.start_task, "home", "Home Library",
                              "Replacing damaged songs…", "Stop sending to the Home Library")
                for index, (pid, song, path) in enumerate(fixable):
                    if self._stop.is_set():
                        break
                    self.post(self.activity.update_count, "home",
                              f"Replacing “{song['name'] or 'Untitled'}”", index, len(fixable))
                    try:
                        client.send_song(path, song["info"], stop=self._stop, replace=pid)
                    except home_library.RequestError as error:
                        problems.append(f"{song['name']}: {error}")
                        continue
                    repaired += 1
                    log.info("Home Library: replaced the damaged copy of %r there", song["name"])
                    self._remember(f"Damaged “{song['name'] or 'Untitled'}” replaced on the Home "
                                   "Library.")
                    self.post(self._repaired, song["track_id"], pid)
            if not self._stop.is_set():
                pulled = self._catch_up(client, work)
            if work.get("lists") is not None and not self._stop.is_set():
                try:
                    answer = client.send_lists(work["lists"])
                    log.info("Home Library: sent %s playlists and %s mixes (%s deleted there)",
                             answer.get("playlists"), answer.get("mixes"), answer.get("deleted"))
                    self.post(home_library.lists_sent, self.conn, work["lists"])
                    self._lists_refused = ""
                except home_library.RequestError as error:
                    self._lists_refused = home_library.lists_hash(work["lists"])
                    problems.append(
                        "Playlists were not sent: update LuxTunes on the Home Library's computer."
                        if error.answer.get("status") == 404 else f"Playlists were not sent: {error}")
            self.reachable = True
        except home_library.RequestError as error:  # (it answered: it can be reached)
            problems.insert(0, str(error))
            self.reachable = True
        except home_library.HomeError as error:
            if str(error) != "Stopped.":
                problems.insert(0, str(error))
                self.reachable = False
        except Exception as error:                  # (never leave the window waiting)
            log.exception("Home Library: the sync failed")
            problems.insert(0, f"{type(error).__name__}: {error}")
        self.post(self._sync_done, started, sent, edits, pulled, problems, repaired, merged)

    def _catch_up(self, client, work: dict) -> int:
        after, full, changed = work["since"], work["full"], {}
        while True:
            news = client.changes(after)
            full = full or bool(news.get("full"))
            for pid, fields in (news.get("changes") or {}).items():
                changed.setdefault(pid.upper(), set()).update(fields)
            after = news.get("seq", after)
            if not news.get("more"):
                break
        linked = {pid.upper(): track_id for pid, track_id in work["linked"].items()}
        moved = {p: home_library.merged_into(fields) for p, fields in changed.items()}
        moved = {p: item for p, item in moved.items() if item and p in linked}
        if moved:                                   # (merged into another item there)
            self.post(self._relink, [(linked[p], item) for p, item in moved.items()])
        gone = [linked[p] for p, fields in changed.items()
                if home_library.DELETED in fields and p in linked and p not in moved]
        if gone:
            self.post(self._unlink, gone)
        wanted = list(linked) if full else [p for p, fields in changed.items()
                                            if p in linked and home_library.DELETED not in fields]
        for pid in work.get("refresh") or ():            # (copied before their details came)
            if pid.upper() in linked and pid.upper() not in wanted:
                wanted.append(pid.upper())
        count = 0
        for start in range(0, len(wanted), home_library.MAX_DETAILS):
            if self._stop.is_set():
                return count
            batch = wanted[start:start + home_library.MAX_DETAILS]
            found = client.details(batch)
            for pid in batch:
                values = found.get(pid) or found.get(pid.lower())
                if values is None:
                    continue
                artworks = None
                if home_library.ARTWORK in changed.get(pid, ()):
                    try:
                        artworks = client.artwork(pid)
                    except home_library.RequestError:
                        artworks = None         # (its file is missing there: the details still come)
                count += 1
                self.post(self._pulled, linked[pid], values, artworks)
        self.post(home_library.caught_up, self.conn, after, full)
        self._last_catch_up = time.monotonic()
        return count

    # -- on the window's thread --
    def _song_sent(self, track_id: int, home_id: str):
        after = home_library.song_sent(self.conn, track_id, home_id)
        if after == 2 and self.window is not None:
            self.window._delete_after_sending(track_id)
        elif self.window is not None:
            self._sent_ids.append(track_id)
            if len(self._sent_ids) == 1:            # (shown once for a run of songs sent)
                QTimer.singleShot(SHOW_SENT_MS, self._show_sent)

    def _show_sent(self):
        ids, self._sent_ids = self._sent_ids, []
        if ids and self.window is not None:
            self.window._refresh_home_column(ids)

    def _pulled(self, track_id: int, values: dict, artworks):
        changes = home_library.apply_pulled(self.conn, track_id, values)
        if changes:
            self._updated += 1
            self._kind_pulled |= "media_kind" in changes
        if self.window is None:
            return
        if artworks is not None and artworks == home_library.artworks_here(self.conn, track_id):
            artworks = None                     # (the file has these pictures already)
        if artworks is not None:
            self.window._update_file(track_id, artworks, from_home=True)
        elif changes:
            self.window._update_file(track_id, from_home=True)
        if changes or artworks is not None:
            self.window._after_edit(track_id)

    def _send_again(self, track_ids: list[int]):
        """Songs linked by mistake: no longer linked, and sent as songs of their own."""
        if track_ids:
            home_library.send_again(self.conn, track_ids)
            self._wanted = True

    def _relink(self, pairs: list[tuple[int, str]]):
        home_library.relink(self.conn, pairs)
        if self.window is not None:
            self.window._refresh_home_column([track_id for track_id, _item in pairs])

    def _unlink(self, track_ids: list[int]):
        home_library.unlink(self.conn, track_ids)
        if self.window is not None:
            self.window._refresh_home_column(track_ids)

    def _remember(self, text: str):
        """A line for the recent messages (the ↑ at the bottom right), from any thread."""
        self.post(self.activity.remember, text)

    def _damaged_known(self, damaged: set[str]):
        self.damaged = damaged

    def _repaired(self, track_id: int, pid: str | None = None):
        """A song's good copy replaced the damaged one on the Home Library (or
        it was not damaged there): deleted here now if that was asked."""
        if pid is not None:
            self.damaged.discard(pid)
        if track_id in self.delete_after_repair:
            self.delete_after_repair.discard(track_id)
            if self.window is not None:
                self.window._delete_after_sending(track_id)

    def _sync_done(self, started: bool, sent: int, edits: int, pulled: int, problems: list[str],
                   repaired: int = 0, merged: int = 0):
        self.busy = False
        parts = []
        if sent:
            parts.append(f"{sent} song{'s' if sent != 1 else ''} sent")
        if repaired:
            parts.append(f"{repaired} damaged song{'s' if repaired != 1 else ''} replaced "
                         "on the Home Library")
        if merged:
            parts.append(f"{merged} duplicate{'s' if merged != 1 else ''} merged on the Home "
                         "Library")
        if edits:
            parts.append(f"{edits} change{'s' if edits != 1 else ''} sent")
        updated, self._updated = self._updated, 0
        moved, self._kind_pulled = self._kind_pulled, False
        if updated:
            parts.append(f"{updated} song{'s' if updated != 1 else ''} updated from the "
                         "Home Library")
        text = ", ".join(parts)
        if problems:
            log.warning("Home Library: %s", "; ".join(problems[:20]))
            text = (text + ". " if text else "") + problems[0]
        log.info("Home Library: sync done: %s", text or "nothing to send or bring back")
        self.last_result = text
        manual, self._manual = self._manual, False
        if started:
            self.activity.finish_task("home", text or "Up to date with the Home Library.")
        elif text or manual:                         # (a sync with nothing to send says so too)
            self.activity.show_message(text or "Up to date with the Home Library.")
        if self.window is not None:
            if moved:
                self.window.reload_library()
            self.window._refresh_home_column()
            if self.window.home_page.loaded:          # (its list, playlists too, as it is now)
                self.load_library(self.window.home_page.version)
        self.changed.emit()

    # -- reading the Home Library's songs (the Home tab) --
    def load_library(self, version: str = ""):
        found = home_library.server(self.conn)
        if found is None:
            return

        def work():
            try:
                data = home_library.Client(found).library(version)
                self.reachable = True
                self.post(self.library_loaded.emit, data)
            except home_library.HomeError as error:
                self.reachable = False
                self.post(self.library_failed.emit, str(error))
        threading.Thread(target=work, daemon=True, name="Home Library list").start()

    # -- copying songs here --
    def copy_here(self, items: list[dict], then=None):
        """items: the Home Library's items ({"id", "name"}) to copy here; then():
        called on the window's thread once they are (a playlist made of them)."""
        found = home_library.server(self.conn)
        if found is None:
            return
        if not items:
            if then is not None:
                then()
            return
        if self.copying:
            QMessageBox.information(self.window, "Copy to My Library",
                                    "Songs are being copied already. Try again when that is "
                                    "finished.")
            return
        self.copying = True
        self._copy_then = then
        self._copy_stop.clear()
        folder = organize.media_folder(self.conn) / home_library.INCOMING
        self.activity.start_task("home_copy", "Copying from the Home Library", "Starting…",
                                 "Stop copying")

        def work():
            client = home_library.Client(found)
            problems, done = [], 0
            for index, item in enumerate(items):
                if self._copy_stop.is_set():
                    break
                name = item.get("name") or "Untitled"
                self.post(self.activity.update_count, "home_copy", f"Copying “{name}”",
                          index, len(items))
                try:
                    values = client.details([item["id"]]).get(item["id"], {})
                    path = client.download(item["id"], folder, stop=self._copy_stop)
                except home_library.HomeError as error:
                    if str(error) == "Stopped.":
                        break
                    problems.append(f"{name}: {error}")
                    if isinstance(error, home_library.RequestError):
                        continue
                    break
                except Exception as error:          # (the copy always ends, and says why)
                    log.exception("Home Library: copying “%s” failed", name)
                    problems.append(f"{name}: {type(error).__name__}: {error}")
                    break
                result = concurrent.futures.Future()
                self.post(self._copied_one, path, item["id"], values, result)
                try:
                    result.result(timeout=CALL_TIME)
                    done += 1
                    self._remember(f"“{name}” copied from the Home Library.")
                except Exception as error:
                    problems.append(f"{name}: {error}")
            self.post(self._copy_done, done, problems)
        threading.Thread(target=work, daemon=True, name="Home Library copy").start()

    def _copied_one(self, path, item: str, values: dict, result):
        try:
            result.set_result(home_library.copy_here(self.conn, path, item, values))
        except Exception as error:
            try:
                path.unlink()
            except OSError:
                pass
            result.set_exception(error)

    def _copy_done(self, done: int, problems: list[str]):
        self.copying = False
        if done:
            self.reachable = True                   # (it answered, whatever the last sync said)
            self.changed.emit()
        text = f"{done} item{'s' if done != 1 else ''} copied to My Library"
        if problems:
            log.warning("Home Library: copying: %s", "; ".join(problems[:20]))
            text += f". {problems[0]}"
        self.activity.finish_task("home_copy", text + ".")
        then, self._copy_then = getattr(self, "_copy_then", None), None
        if then is not None:
            then()
        if self.window is not None and done:
            self.window.reload_library()
        self.copied.emit()

    # -- listening to an item on the Home Library (the Home tab's double-click) --
    def preview(self, item: str, then):
        """Bring an item's file into a cache folder to play it (it is not added
        here); then(path, problem) on the window's thread. A file brought
        before is played again from there; only the newest few are kept."""
        found = home_library.server(self.conn)
        folder = preview_folder()
        ready = [p for p in folder.glob(f"{item.upper()}.*") if p.suffix != ".part"] \
            if folder.is_dir() else []
        if ready:
            then(ready[0], "")
            return
        if found is None:
            then(None, "This computer is not connected to a Home Library.")
            return

        def work():
            try:
                path = home_library.Client(found).download(item.upper(), folder)
            except home_library.HomeError as error:
                self.post(then, None, str(error))
                return
            _prune_previews(folder, keep=path)
            self.post(then, path, "")
        threading.Thread(target=work, daemon=True, name="Home Library preview").start()

    # -- editing items on the Home Library (the Home tab's right-click) --
    def home_tracks(self, items: list[dict], artwork: bool = False) -> list[dict]:
        """The items as songs to show in Get Info or to look up online: what the
        list shows, with the details the Home Library keeps (and, with artwork,
        its pictures). Read now (the network at home answers quickly)."""
        found = home_library.server(self.conn)
        if found is None:
            return []
        client = home_library.Client(found)
        details = client.details([i["id"] for i in items])
        tracks = []
        for item in items:
            values = details.get(item["id"])
            if values is None:
                continue
            track = dict(item)
            track.update(values)
            track["_home_item"] = True
            if artwork:
                track["_details"] = {"artworks": client.artwork(item["id"]),
                                     "lyrics": values.get("lyrics") or ""}
            tracks.append(track)
        return tracks

    def edit_home(self, item: str, values: dict, artworks=None, name: str = ""):
        """Send a change to an item on the Home Library (on a thread of its own;
        several changes go one after another, with a progress bar at the bottom
        right). name: the item's, for the progress bar."""
        if self._edit_total == 0:
            self._edit_stop.clear()
            self._edit_count, self._edit_index = [0, 0, 0], 0
            self.activity.start_task("home_edit", "Saving changes to the Home Library",
                                     "Starting…", "Stop saving changes")
        self._edit_total += 1
        self.unsent.setdefault(item, {}).update(values)
        self._edits.put((item, values, artworks, name))
        self._start_edits()

    def _start_edits(self):
        if self._editing:
            return
        found = home_library.server(self.conn)     # (read here: the database is this thread's)
        self._editing = True
        threading.Thread(target=self._send_edits, args=(found,), daemon=True,
                         name="Home Library edits").start()

    def _send_edits(self, found):
        client = home_library.Client(found) if found else None
        sent, problems, stopped = 0, [], 0
        while True:
            try:
                item, values, artworks, name = self._edits.get(timeout=1)
            except queue.Empty:
                break
            if self._edit_stop.is_set():
                stopped += 1
                self.post(self._edit_finished, item, values)
                continue
            self.post(self._edit_progress, name)
            fields = ", ".join(sorted(values) + (["artwork"] if artworks is not None else []))
            if client is None:
                problems.append("This computer is not connected to a Home Library.")
                continue
            try:
                client.edit(item, values, artworks)
                sent += 1
                log.info("Home Library: saved the changes to item %s there (%s)", item, fields)
                self._remember(f"Changes to “{name or 'Untitled'}” saved on the Home Library.")
            except home_library.HomeError as error:
                problems.append(str(error))
                log.warning("Home Library: the changes to item %s were not saved: %s", item,
                            error)
            except Exception as error:              # (the queue keeps going whatever happens)
                problems.append(str(error))
                log.exception("Home Library: sending the changes to item %s failed", item)
            self.post(self._edit_finished, item, values)
        self.post(self._edits_done, sent, problems, stopped)

    def _edit_finished(self, item: str, values: dict):
        """A change was sent (or given up on): the Home Library's list shows what
        it has from now on."""
        left = self.unsent.get(item)
        if left is None:
            return
        for key, value in values.items():
            if left.get(key) == value:
                del left[key]
        if not left:
            del self.unsent[item]

    def _edit_progress(self, name: str):
        """“Name” (12 of 300), as each change is sent."""
        self.activity.update_count("home_edit", f"“{name}”" if name else "Saving",
                                   min(self._edit_index, self._edit_total - 1), self._edit_total)
        self._edit_index += 1

    def _edits_done(self, sent: int, problems: list[str], stopped: int = 0):
        self._editing = False
        self._edit_count[0] += sent
        self._edit_count[1] += len(problems)
        self._edit_count[2] += stopped
        self._problems_seen += problems
        if sent:
            self.reachable = True
            self.changed.emit()
        if not self._edits.empty():               # (one came in as the last ended)
            self._start_edits()
            return
        saved, failed, left = self._edit_count
        problems, self._problems_seen = self._problems_seen, []
        self._edit_total = 0
        text = f"{saved:,} change{'s' if saved != 1 else ''} saved on the Home Library"
        if left:
            text += f", {left:,} stopped before {'it was' if left == 1 else 'they were'} sent"
        if failed:
            text += f", {failed:,} not saved"
        self.activity.finish_task("home_edit", text + ".")
        if problems:
            QMessageBox.warning(self.window, "Home Library",
                                "Some changes could not be saved on the Home Library:\n\n"
                                + "\n".join(dict.fromkeys(problems[:5])))
        if (saved or left) and self.window is not None and self.window.home_page.loaded:
            # (changes stopped before they were sent show as the Home Library has them)
            self.load_library("" if left else self.window.home_page.version)

    # -- deleting from the Home Library --
    def delete_from_home(self, items: list[str], lists=(), then=None):
        """Delete items (their ids on the Home Library) and playlists or mixes
        (("playlist" or "mix", id)) from the Home Library, on a thread; then
        then(items gone, lists gone, problems) on the window's thread."""
        found = home_library.server(self.conn)
        if found is None or not (items or lists):
            return

        def work():
            client = home_library.Client(found)
            gone, gone_lists, problems = [], [], []
            try:
                for item in items:
                    try:
                        client.delete(item)
                        gone.append(item)
                    except home_library.RequestError as error:
                        if error.answer.get("status") == 404:
                            gone.append(item)               # (not there already)
                        else:
                            problems.append(str(error))
                for kind, pid in lists:
                    try:
                        client.delete_list(kind, pid)
                        gone_lists.append((kind, pid))
                    except home_library.RequestError as error:
                        if error.answer.get("status") == 404:
                            gone_lists.append((kind, pid))
                        else:
                            problems.append(str(error))
            except home_library.HomeError as error:
                problems.append(str(error))
            log.info("Home Library: deleted %d items and %d lists there", len(gone),
                     len(gone_lists))
            self.post(self._deleted_from_home, gone, gone_lists, problems, then)
        threading.Thread(target=work, daemon=True, name="Home Library delete").start()

    def _deleted_from_home(self, gone: list[str], gone_lists: list, problems: list[str], then):
        if then is not None:
            then(gone, gone_lists, problems)
        if problems:
            QMessageBox.warning(self.window, "Delete from Home Library",
                                "Some could not be deleted from the Home Library:\n\n"
                                + "\n".join(dict.fromkeys(problems[:10])))
        elif (gone or gone_lists) and self.window is not None:
            count = len(gone) + len(gone_lists)
            self.window._show_status_message(
                f"{count} deleted from the Home Library.")
        if self.window is not None and self.window.home_page.loaded:
            self.load_library(self.window.home_page.version)

    def forget(self):
        home_library.forget_server(self.conn)
        self.changed.emit()

    def shut_down(self):
        self._timer.stop()
        self._stop.set()
        self._copy_stop.set()


# ---- Pairing (sharing) ---------------------------------------------------------------------

def _big_code_label() -> QLabel:
    code = QLabel()
    font = QFont(code.font())
    font.setPointSizeF(font.pointSizeF() * 2.2)
    font.setBold(True)
    font.setStyleHint(QFont.StyleHint.Monospace)
    code.setFont(font)
    code.setAlignment(Qt.AlignmentFlag.AlignCenter)
    code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return code


class PairComputerDialog(QDialog):
    """Pair a Computer…: see the module's docstring."""

    paired_signal = Signal(dict)

    def __init__(self, conn, sharing: HomeSharing | None, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.sharing = sharing
        self.server = None
        self.session = None
        self.setWindowTitle("Pair a Computer")
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.intro = QLabel()
        self.intro.setWordWrap(True)
        layout.addWidget(self.intro)
        self.where = QLabel()
        self.where.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.where)
        self.code = _big_code_label()
        layout.addWidget(self.code)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.firewall = QWidget()
        firewall_layout = QVBoxLayout(self.firewall)
        firewall_layout.setContentsMargins(0, 6, 0, 0)
        note = QLabel("This computer's firewall is turned on. If the other computer cannot "
                      "reach this one, let computers on your home network in by running this "
                      "command once in a terminal:")
        note.setWordWrap(True)
        firewall_layout.addWidget(note)
        row = QHBoxLayout()
        self.firewall_command = QLineEdit()
        self.firewall_command.setReadOnly(True)
        row.addWidget(self.firewall_command, 1)
        copy = QPushButton("Copy")
        copy.setToolTip("Copy the command, to paste it into a terminal.")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(
            self.firewall_command.text()))
        row.addWidget(copy)
        firewall_layout.addLayout(row)
        layout.addWidget(self.firewall)
        buttons = QDialogButtonBox()
        self.new_code = buttons.addButton("New Code", QDialogButtonBox.ButtonRole.ActionRole)
        self.new_code.clicked.connect(self._start)
        buttons.addButton(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.paired_signal.connect(self._paired)
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._show_time)
        self.resize(520, 0)
        self._start()

    def _start(self):
        self._stop_server()
        self.firewall.hide()
        address = wifi.local_address()
        if not address:
            self.intro.setText("This computer does not seem to be on a home network right now. "
                               "Connect it to the same network as the other computer, then try "
                               "again.")
            for label in (self.where, self.code, self.status):
                label.clear()
            return
        try:
            cert_file, key_file, pem = wifi.identity()
            refused = set(phone_pairing.fingerprints(self.conn))
            refused |= {tv["fingerprint"] for tv in tv_streaming.tvs(self.conn).values()}
            number = home_library.port(self.conn)
            self.session = home_library.pairing_session(
                wifi.fingerprint(pem), refused, on_paired=lambda c: self.paired_signal.emit(c))
            self.server = home_library.pairing_server(self.session, address, number,
                                                      (cert_file, key_file, pem))
        except (tv_streaming.TvError, wifi.WifiError, OSError, ValueError) as error:
            self.session = None
            self.intro.setText(f"LuxTunes cannot pair a computer right now. {error}")
            for label in (self.where, self.code, self.status):
                label.clear()
            return
        self._network = wifi.local_network(address)
        self.intro.setText(
            "On the other computer, open LuxTunes, choose Edit → Preferences… → Network, click "
            "Connect to a Home Library, and then click Connect…. Type this computer's address "
            "and the code below.")
        shown = address if number == home_library.PORT else f"{address}:{number}"
        self.where.setText(f"<b>{tv_streaming.computer_name()}</b> · {shown}")
        self.code.setText(tv_streaming.show_code(self.session.code))
        from luxtunes.ui.network_device_page import firewall_on
        if firewall_on():
            self.firewall_command.setText(f"sudo ufw allow from {self._network} to any port "
                                          f"{number}:{number + 1} proto tcp")
            self.firewall_command.setCursorPosition(0)
            self.firewall.show()
            self.adjustSize()
        self._show_time()
        self._tick.start(1000)

    def _show_time(self):
        session = self.session
        if session is None or session.paired:
            return
        left = int(session.expires - time.time())
        if session.done and session.tries_left <= 0:
            self.status.setText("The code was cancelled after too many wrong tries. Click New "
                                "Code for another one.")
            self.code.setEnabled(False)
            self._tick.stop()
        elif left <= 0:
            self.status.setText("The code has expired. Click New Code for another one.")
            self.code.setEnabled(False)
            self._tick.stop()
            self._stop_server()
        else:
            self.code.setEnabled(True)
            tries = "" if session.tries_left == tv_streaming.MAX_TRIES else \
                f" Wrong tries left: {session.tries_left}."
            self.status.setText(f"The code works for {left // 60}:{left % 60:02d} more, for one "
                                f"computer.{tries}")

    def _paired(self, computer: dict):
        computer = dict(computer, network=self._network, paired=library.now_utc())
        home_library.add_computer(self.conn, computer)
        self._tick.stop()
        self.code.clear()
        self.status.setText(f"Paired with “{computer['name']}”. Its new songs and edits now come "
                            "here while LuxTunes is open on both computers.")
        if self.sharing is not None:
            self.sharing.update_listening()

    def _stop_server(self):
        if self.server is not None:
            self.server.stop()
            self.server = None

    def done(self, result):
        self._tick.stop()
        self._stop_server()
        super().done(result)


# ---- Connecting (connected) -------------------------------------------------------------------

class ConnectDialog(QDialog):
    """Connect to a Home Library…: its address and the code it shows. Once
    paired, LinkDialog finds the songs on both sides."""

    _result = Signal(object)

    def __init__(self, conn, sync: HomeSync | None, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.sync = sync
        self.found = None
        self.setWindowTitle("Connect to a Home Library")
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)   # (room for the text)
        intro = QLabel("On the computer that keeps every song:<ol style='margin-left: -20px'>"
                       "<li>Open LuxTunes and choose Edit → Preferences… → Network.</li>"
                       "<li>Click <b>Share This Library</b>, and then <b>Pair a Computer…</b>"
                       "</li><li>Type the address and the code it shows below.</li></ol>")
        intro.setWordWrap(True)
        intro.setMinimumWidth(440)
        layout.addWidget(intro)
        form = QFormLayout()
        self.address = QLineEdit()
        self.address.setPlaceholderText("Shown in Pair a Computer…")
        known = home_library.server(conn)
        if known:
            self.address.setText(known["address"] if known.get("port") == home_library.PORT
                                 else f"{known['address']}:{known.get('port')}")
        self.code = QLineEdit()
        self.code.setPlaceholderText("10 letters and numbers")
        self.code.setMaxLength(11)
        self.code.textEdited.connect(self._format_code)
        form.addRow("Address:", self.address)
        form.addRow("Code:", self.code)
        layout.addLayout(form)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox()
        self.connect_button = buttons.addButton("Connect", QDialogButtonBox.ButtonRole.AcceptRole)
        self.connect_button.clicked.connect(self._connect)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._result.connect(self._finished)

    def _format_code(self, text: str):
        """The code as it is typed: capitals, only the code's own letters and
        numbers (O typed as 0, I and L as 1), with the dash after the fifth."""
        cursor = self.code.cursorPosition()
        before = sum(1 for c in text[:cursor] if c.isalnum())     # characters left of it
        typed = text.upper().replace("O", "0").replace("I", "1").replace("L", "1")
        kept = "".join(c for c in typed if c in tv_streaming.ALPHABET)[:tv_streaming.CODE_LENGTH]
        shown = kept if len(kept) <= 5 else f"{kept[:5]}-{kept[5:]}"
        if shown != text:
            self.code.setText(shown)
            place = min(before, len(kept))
            self.code.setCursorPosition(place + (1 if place > 5 else 0))

    def _connect(self):
        parsed = home_library.parse_address(self.address.text())
        if parsed is None:
            self.status.setText("Type the address shown on the other computer, like "
                                "192.168.1.20.")
            return
        if tv_streaming.normalize_code(self.code.text()) is None:
            self.status.setText("Type the code shown on the other computer: 10 letters and "
                                "numbers, like 7K3QD-XM92A.")
            return
        address, number = parsed
        number = number or home_library.PORT
        local = wifi.local_address()
        if not local:
            self.status.setText("This computer does not seem to be on a home network right now.")
            return
        self.status.setText("Pairing…")
        self.connect_button.setEnabled(False)
        computer_id = home_library.client_id(self.conn)
        code, name = self.code.text(), tv_streaming.computer_name()

        def work():
            try:
                found = home_library.pair(address, number, code, computer_id, name)
                found["network"] = wifi.local_network(local)
                self._result.emit(found)
            except (home_library.HomeError, wifi.WifiError, OSError, ValueError) as error:
                self._result.emit(str(error))
        threading.Thread(target=work, daemon=True, name="Home Library pairing").start()

    def _finished(self, outcome):
        self.connect_button.setEnabled(True)
        if isinstance(outcome, str):
            self.status.setText(outcome)
            return
        outcome["paired"] = library.now_utc()
        previous = home_library.server(self.conn)
        if previous and previous.get("fingerprint") != outcome["fingerprint"]:
            home_library.forget_server(self.conn)        # another Home Library: start over
        network_prefs.set_allowed(self.conn, "home_connect", True)
        home_library.set_server(self.conn, outcome)
        self.found = outcome
        self.accept()
        if self.sync is not None:
            self.sync.changed.emit()
        if not home_library.linked(self.conn):
            LinkDialog(self.conn, self.sync, self.parent()).exec()


class LinkDialog(QDialog):
    """Finds the songs here that the Home Library has (by their sound, or by
    their details), then links them, after you choose whose details count
    and whether the others are sent."""

    _progress = Signal(int, int)
    _result = Signal(object)

    def __init__(self, conn, sync: HomeSync | None, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.sync = sync
        self._stop = threading.Event()
        self.found: dict[int, str] = {}
        self.unmatched: list[int] = []
        self.newest = 0
        self.setWindowTitle("Link With the Home Library")
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)   # (room for the text)
        self.text = QLabel("Looking for the songs on this computer in the Home Library…")
        self.text.setWordWrap(True)
        self.text.setMinimumWidth(480)
        layout.addWidget(self.text)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        layout.addWidget(self.bar)
        self.choices = QWidget()
        choices = QVBoxLayout(self.choices)
        choices.setContentsMargins(0, 6, 0, 0)
        choices.addWidget(QLabel("For the songs on both computers:"))
        self.keep = QButtonGroup(self)
        for value, label, tip in (
                ("", "Keep the details each computer has (only later edits are shared)",
                 "Nothing changes now. From now on, edits on either side are shared."),
                ("here", "Use the details on this computer for the Home Library",
                 "The names, genres, lyrics, artwork, and other details of these songs here "
                 "replace the ones on the Home Library."),
                ("home", "Use the details on the Home Library for this computer",
                 "The details on the Home Library replace the ones here.")):
            button = QRadioButton(label)
            button.setToolTip(tip)
            button.setProperty("keep", value)
            button.setChecked(value == "")
            self.keep.addButton(button)
            choices.addWidget(button)
        self.send = QCheckBox()
        self.send.setChecked(True)
        choices.addSpacing(6)
        choices.addWidget(self.send)
        self.choices.hide()
        layout.addWidget(self.choices)
        buttons = QDialogButtonBox()
        self.link_button = buttons.addButton("Link", QDialogButtonBox.ButtonRole.AcceptRole)
        self.link_button.setEnabled(False)
        self.link_button.clicked.connect(self._link)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._progress.connect(self._show_progress)
        self._result.connect(self._found)
        self.resize(520, 0)
        self._start()

    def _start(self):
        found = home_library.server(self.conn)
        songs = home_library.candidates(self.conn, only_unlinked=False)
        rows = [(s["id"], s["location"], s["audio_key"], s["audio_key_stamp"], s["media_kind"])
                for s in songs]

        def work():
            try:
                client = home_library.Client(found)
                hello = client.hello()
                keys, new = home_library.known_keys(None, rows)
                matched: dict[int, str] = {}
                for start in range(0, len(songs), home_library.MAX_MATCH):
                    if self._stop.is_set():
                        return
                    self._progress.emit(start, len(songs))
                    batch = home_library.match_requests(songs[start:start + home_library.MAX_MATCH],
                                                        keys)
                    for ref, pid in client.match(batch).items():
                        matched[int(ref)] = pid
                self._result.emit({"matched": matched, "all": [s["id"] for s in songs],
                                   "newest": hello.get("seq", 0), "keys": new,
                                   "name": hello.get("library") or hello.get("computer")})
            except (home_library.HomeError, ValueError) as error:
                self._result.emit(str(error))
        threading.Thread(target=work, daemon=True, name="Home Library linking").start()

    def _show_progress(self, done: int, total: int):
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(done)
        self.text.setText(f"Looking for the songs on this computer in the Home Library… "
                          f"{done:,} of {total:,}")

    def _found(self, outcome):
        self.bar.hide()
        if isinstance(outcome, str):
            self.text.setText(f"LuxTunes could not look in the Home Library. {outcome}")
            return
        if outcome["keys"]:
            home_library.save_keys(self.conn, outcome["keys"])
        self.found = outcome["matched"]
        self.unmatched = [i for i in outcome["all"] if i not in self.found]
        self.newest = outcome["newest"]
        both, alone = len(self.found), len(self.unmatched)
        self.text.setText(
            f"{both:,} item{'s' if both != 1 else ''} on this computer {'are' if both != 1 else 'is'} "
            f"also on the Home Library. {alone:,} {'are' if alone != 1 else 'is'} only on this "
            "computer.")
        self.send.setText(f"Send the {alone:,} item{'s' if alone != 1 else ''} that "
                          f"{'are' if alone != 1 else 'is'} only on this computer to the Home "
                          "Library")
        self.send.setVisible(alone > 0)
        self.choices.show()
        self.link_button.setEnabled(True)
        self.adjustSize()

    def _link(self):
        keep = self.keep.checkedButton().property("keep") if self.keep.checkedButton() else ""
        home_library.link(self.conn, self.found, self.unmatched, self.send.isChecked(),
                          keep or "", self.newest)
        self.accept()
        if self.sync is not None:
            if self.sync.window is not None:
                self.sync.window._refresh_home_column()
            self.sync.changed.emit()
            self.sync.sync_now()

    def done(self, result):
        self._stop.set()
        super().done(result)


# ---- Preferences → Network ---------------------------------------------------------------------

class HomeSettings(QWidget):
    """The paired computers (sharing) or the Home Library (connected), with
    Pair a Computer…, Connect…, and Forget."""

    def __init__(self, conn, window=None, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.window = window
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        share_row = QHBoxLayout()
        self.share_label = QLabel("Paired computers:")
        self.pair_button = QPushButton("Pair a Computer…")
        self.pair_button.setToolTip("Show a one-time code to type on a computer that connects "
                                    "to this library.")
        self.pair_button.clicked.connect(self._pair)
        share_row.addWidget(self.share_label)
        share_row.addStretch(1)
        share_row.addWidget(self.pair_button)
        layout.addLayout(share_row)
        self.computers = QGridLayout()
        self.computers.setColumnStretch(0, 1)
        layout.addLayout(self.computers)
        connect_row = QHBoxLayout()
        self.home_label = QLabel()
        self.home_label.setWordWrap(True)
        self.connect_button = QPushButton("Connect…")
        self.connect_button.setToolTip("Pair with the Home Library on another computer.")
        self.connect_button.clicked.connect(self._connect)
        self.forget_button = QPushButton("Forget")
        self.forget_button.setToolTip("Stop using the Home Library. Nothing is deleted on "
                                      "either computer.")
        self.forget_button.clicked.connect(self._forget_home)
        connect_row.addWidget(self.home_label, 1)
        connect_row.addWidget(self.connect_button)
        connect_row.addWidget(self.forget_button)
        layout.addLayout(connect_row)
        self.refresh()

    def set_modes(self, share: bool, connect: bool):
        """Which side the Network tab's boxes show: the rows for it are shown."""
        self._share, self._connect_on = share, connect
        for widget in (self.share_label, self.pair_button):
            widget.setVisible(share)
        for i in range(self.computers.count()):
            item = self.computers.itemAt(i).widget()
            if item is not None:
                item.setVisible(share)
        for widget in (self.home_label, self.connect_button, self.forget_button):
            widget.setVisible(connect)
        self.forget_button.setVisible(connect and home_library.server(self.conn) is not None)

    def refresh(self):
        while self.computers.count():
            widget = self.computers.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        paired = home_library.computers(self.conn)
        if not paired:
            self.computers.addWidget(QLabel("No computer is paired yet."), 0, 0)
        for row, (computer_id, computer) in enumerate(
                sorted(paired.items(), key=lambda e: e[1].get("name", "").casefold())):
            self.computers.addWidget(QLabel(computer.get("name") or "Computer"), row, 0)
            button = QPushButton("Forget")
            button.clicked.connect(lambda _=False, i=computer_id, n=computer.get("name"):
                                   self._forget_computer(i, n or "Computer"))
            self.computers.addWidget(button, row, 1)
        found = home_library.server(self.conn)
        if found:
            where = found["address"] if found.get("port") == home_library.PORT else \
                f"{found['address']}:{found.get('port')}"
            self.home_label.setText(f"Home Library: <b>{found.get('name')}</b> · {where}")
            self.connect_button.setText("Connect Again…")
        else:
            self.home_label.setText("Not connected to a Home Library yet.")
            self.connect_button.setText("Connect…")
        self.set_modes(getattr(self, "_share", False), getattr(self, "_connect_on", False))

    def _pair(self):
        if not home_library.sharing(self.conn):
            network_prefs.set_allowed(self.conn, "home_share", True)
            self._ask_firewall()
        sharing = getattr(self.window, "home_sharing", None)
        PairComputerDialog(self.conn, sharing, self.window or self).exec()
        self.refresh()

    def _ask_firewall(self):
        try:
            wifi.ask_firewall(home_library.port(self.conn))
        except OSError:
            pass

    def _connect(self):
        sync = getattr(self.window, "home_sync", None)
        ConnectDialog(self.conn, sync, self.window or self).exec()
        self.refresh()

    def _forget_computer(self, computer_id: str, name: str):
        answer = QMessageBox.question(
            self, "Forget Computer",
            f"Forget “{name}”? It can then no longer send songs and edits here, or copy songs "
            "from here. To use it again, pair it again with Pair a Computer….",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        sharing = getattr(self.window, "home_sharing", None)
        if sharing is not None:
            sharing.forget(computer_id)
        else:
            home_library.forget_computer(self.conn, computer_id)
        self.refresh()

    def _forget_home(self):
        answer = QMessageBox.question(
            self, "Forget Home Library",
            "Forget the Home Library? Songs added and details edited here are then no longer "
            "sent to it. Nothing is deleted on either computer. Songs and edits that have not "
            "been sent yet are not sent.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        sync = getattr(self.window, "home_sync", None)
        if sync is not None:
            sync.forget()
        else:
            home_library.forget_server(self.conn)
        if self.window is not None and hasattr(self.window, "_refresh_home_column"):
            self.window._refresh_home_column()
        self.refresh()
