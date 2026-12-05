"""Starts the LuxTunes window.

Only one LuxTunes runs at a time (two would both be changing the same
library). Starting it again, from the menu or because the desktop opens it
when an iPod or CD is plugged in, brings the open window to the front.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from luxtunes.core import db


def server_name(db_path: str | None) -> str:
    """One name per user and library file. In the user's private runtime folder
    ($XDG_RUNTIME_DIR, only they can open it) when there is one, rather than
    the shared /tmp, where another account could take the name first."""
    from luxtunes.core import db as library_db
    import hashlib
    path = os.path.abspath(os.path.expanduser(str(db_path or library_db.default_db_path())))
    if not hasattr(os, "getuid"):             # Windows: local server names are per session
        return f"luxtunes-{hashlib.sha1(path.encode()).hexdigest()[:10]}"
    name = f"luxtunes-{os.getuid()}-{hashlib.sha1(path.encode()).hexdigest()[:10]}"
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and os.path.isdir(runtime) and os.stat(runtime).st_uid == os.getuid():
        return os.path.join(runtime, name)
    return name


def tell_running_copy(name: str) -> bool:
    """If LuxTunes is already open, ask it to come to the front. True if it was."""
    from PySide6.QtNetwork import QLocalSocket
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(500):
        return False
    socket.write(b"show\n")
    socket.waitForBytesWritten(500)
    socket.disconnectFromServer()
    return True


def listen_for_others(name: str, window):
    """Bring `window` to the front whenever LuxTunes is started again."""
    from PySide6.QtNetwork import QLocalServer
    QLocalServer.removeServer(name)          # left over if LuxTunes ever crashed
    server = QLocalServer(window)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)   # only this user
    server.listen(name)

    def on_connection():
        while server.hasPendingConnections():
            server.nextPendingConnection().deleteLater()
        if window.isMinimized():
            window.showNormal()
        window.show()
        window.raise_()
        window.activateWindow()

    server.newConnection.connect(on_connection)
    return server


def _log_to_file(db_path: str | None) -> None:
    """The same status lines in "LuxTunes log.txt" in the Sync logs folder
    (Help → Show Sync Logs), as well: on Windows there is no terminal to see
    them in. Kept small: two files of 1 MB at most."""
    import logging.handlers
    if db_path == ":memory:":
        return
    from luxtunes.core import sync_log
    folder = sync_log.folder_for(str(db_path or db.default_db_path()))
    try:
        folder.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(folder / "LuxTunes log.txt",
                                                       maxBytes=1_000_000, backupCount=1,
                                                       encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.setLevel(logging.INFO)
    logging.getLogger().addHandler(handler)


FREEZE_SECONDS = 20       # the window not answering this long: where it's stuck goes in crash.log
_crash_log = None


def _record_crashes(db_path: str | None) -> None:
    """If LuxTunes crashes, or freezes and gets `kill -USR1 <its process id>`,
    write where each part of it was to crash.log beside the library, to help
    find the cause. (A freeze is also caught by itself: _watch_for_freezes.)"""
    global _crash_log
    import faulthandler
    import signal
    if db_path == ":memory:":
        return
    from luxtunes.core.paths import make_private, trim_log
    folder = (Path(db_path).expanduser().parent if db_path else db.default_db_path().parent)
    path = folder / "crash.log"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        trim_log(path)
        log = open(path, "a", encoding="utf-8")   # open for the app's lifetime
    except OSError:
        return
    make_private(path)
    _crash_log = log
    faulthandler.enable(log, all_threads=True)
    if hasattr(faulthandler, "register") and hasattr(signal, "SIGUSR1"):
        faulthandler.register(signal.SIGUSR1, log, all_threads=True)


def _collect_garbage_on_main_thread(app) -> None:
    """Python's garbage collector normally runs in whichever thread happens to
    be making objects at the time. If that's a background thread (writing tags,
    syncing a phone, reading artwork) and the garbage includes a Qt object, Qt
    deletes it from the wrong thread and LuxTunes crashes (crash.log: a
    "Segmentation fault" while "Garbage-collecting" in such a thread). So the
    automatic collector is turned off and the window's thread collects instead,
    every half second, just as often as Python would have."""
    import gc
    from PySide6.QtCore import QTimer
    gc.disable()
    thresholds = gc.get_threshold()

    def collect():
        counts = gc.get_count()
        if counts[0] > thresholds[0]:
            generation = 2 if counts[2] > thresholds[2] else 1 if counts[1] > thresholds[1] else 0
            gc.collect(generation)
    timer = QTimer(app)
    timer.setInterval(500)
    timer.timeout.connect(collect)
    timer.start()


def _mouse_for_own_title_bar() -> None:
    """With LuxTunes' own title bar on X11 (window_frame.py): Qt reads the mouse
    the older way (core X11 events, not XInput2). With XInput2, a quick drag of
    the title bar to a screen edge lost its button-up between Qt and the window
    manager, and Cinnamon's snap preview stayed up until the next click. The
    cost: touchpad scrolling moves in steps instead of smoothly, and touch
    screens act as a mouse. The desktop's own title bar (View → Appearance…)
    keeps XInput2. Set QT_XCB_NO_XI2 yourself to choose either way."""
    if not sys.platform.startswith("linux") or "QT_XCB_NO_XI2" in os.environ:
        return
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" and \
            os.environ.get("QT_QPA_PLATFORM", "").split(";")[0] != "xcb":
        return                               # (Wayland: Qt does not use X11 at all)
    from PySide6.QtCore import QSettings
    from luxtunes.ui import window_frame
    if window_frame.wanted(QSettings("LuxTunes", "LuxTunes")):
        os.environ["QT_XCB_NO_XI2"] = "1"


def _watch_for_freezes(app) -> None:
    """If the window's thread stops answering for FREEZE_SECONDS (a freeze:
    "LuxTunes is not responding"), write where every part of LuxTunes is to
    crash.log, by itself, so a freeze can be found without catching it in
    the act. A timer on the window's thread keeps putting the moment off;
    Python's own watchdog thread writes it if the timer stops coming."""
    import faulthandler
    import os
    if _crash_log is None or not hasattr(faulthandler, "dump_traceback_later"):
        return
    from PySide6.QtCore import QTimer
    # LUXTUNES_FREEZE_SECONDS=2 (say) also catches short pauses, to find what
    # makes the window hang for a few seconds.
    try:
        seconds = max(0.5, float(os.environ.get("LUXTUNES_FREEZE_SECONDS") or FREEZE_SECONDS))
    except ValueError:
        seconds = FREEZE_SECONDS

    def still_here():
        faulthandler.dump_traceback_later(seconds, repeat=False, file=_crash_log)
    still_here()
    timer = QTimer(app)
    timer.setInterval(int(min(5000, seconds * 1000 / 3)))
    timer.timeout.connect(still_here)
    timer.start()
    app.aboutToQuit.connect(faulthandler.cancel_dump_traceback_later)


def run(db_path: str | None = None) -> int:
    # Short status lines in the terminal (e.g. "repeat set to one"), handy for
    # reporting problems. Only a few events are logged, so it stays quiet.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    _log_to_file(db_path)
    _record_crashes(db_path)
    # Qt's note that the desktop portal already knows the app: harmless, and every launch.
    rules = os.environ.get("QT_LOGGING_RULES", "")
    os.environ["QT_LOGGING_RULES"] = ";".join(filter(None, (rules, "qt.qpa.services=false")))
    _mouse_for_own_title_bar()
    if sys.platform == "darwin":
        # Qt's FFmpeg playback (as on Linux and Windows): it plays FLAC and Ogg,
        # and hands each piece of sound to the equalizer (ui/eq_output.py).
        os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")
    app = QApplication(sys.argv)
    app.setApplicationName("LuxTunes")
    app.setOrganizationName("LuxTunes")
    app.setDesktopFileName("luxtunes")
    _collect_garbage_on_main_thread(app)
    _watch_for_freezes(app)
    from luxtunes.ui.about import app_icon
    app.setWindowIcon(app_icon())           # the penguin, in the taskbar and title bar
    name = server_name(db_path)
    if tell_running_copy(name):
        logging.getLogger(__name__).info("LuxTunes is already open: showing that window")
        return 0

    # Imported here so `luxtunes import-itunes` works without loading Qt.
    from luxtunes.ui.main_window import MainWindow

    conn = db.connect(db_path)
    from luxtunes.core import backup, starter_playlists
    backup.weekly(conn)                         # a dated copy of the library, once a week
    starter_playlists.add_if_new(conn)          # a new library's example smart playlists
    window = MainWindow(conn)
    listen_for_others(name, window)
    window.show()
    code = app.exec()
    conn.close()
    return code
