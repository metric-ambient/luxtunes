"""TV streaming's window parts (core/tv_streaming.py):

  TvStreaming   keeps the streaming server running while TV Streaming is on
                (Preferences → Network), a TV is paired, and this computer is
                on the network where a TV was paired; it looks again every few
                seconds (a laptop moves between networks). Plays, skips,
                places, and ratings from a TV are applied here, on the
                window's thread, and a TV playing something shows at the top
                left, beside Devices (streaming_to).
  PairTvDialog  Pair a TV…: this computer's address and a one-time code to
                type on the TV, until a TV pairs or the code expires.
  PairedTvs     the paired TVs, each with Forget (on Preferences → Network).

The texts avoid contractions: they are directions to follow exactly.
"""

from __future__ import annotations

import logging
import queue
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QImage
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtWidgets import (
    QDialog,
    QApplication,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from luxtunes.core import library, network_prefs, tv_streaming
from luxtunes.core.android import pairing as phone_pairing
from luxtunes.core.android import wifi

log = logging.getLogger(__name__)

LOOK_EVERY = 5000                 # ms between looks at the network
QUIET = 90                        # seconds without a request before "Streaming" goes


def scaled_art(path: str, size: int):
    """The file's artwork, made at most size pixels on its longer side (JPEG).
    QImage can be used off the window's thread."""
    found = tv_streaming.default_art(path, size)
    if not found:
        return None
    data, kind = found
    image = QImage.fromData(data)
    if image.isNull():
        return found
    if image.width() <= size and image.height() <= size:
        return found
    image = image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    out = QByteArray()
    buffer = QBuffer(out)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "JPEG", 88)
    buffer.close()
    return bytes(out.data()), "image/jpeg"


class TvStreaming(QObject):
    """See the module's docstring. tracks_changed(track id, fields) tells the
    window a song's plays, place, or rating changed."""

    tracks_changed = Signal(int, dict)
    streaming_to = Signal(list)             # names of the TVs playing from here now
    playlists_changed = Signal()            # a TV made, changed, or deleted playlists
    _wake = Signal()                        # (from the server's threads: take the inbox now)

    def __init__(self, conn, activity, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.activity = activity
        self.server = None
        self.problem = ""
        self._db_path = conn.execute("PRAGMA database_list").fetchone()[2]
        self._paired: dict = {}
        self._library = ""
        self._inbox: queue.Queue = queue.Queue()        # from the server's threads
        self._last_seen: dict[str, float] = {}           # tv id -> when it last played
        self._streaming: list[str] = []                  # what streaming_to last said
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update_listening)
        self._timer.start(LOOK_EVERY)
        self._drain = QTimer(self)
        self._drain.timeout.connect(self._take_inbox)
        self._drain.start(500)
        self._wake.connect(self._take_inbox)          # (queued onto the window's thread)
        self.update_listening()

    def paired(self) -> dict:
        return self._paired

    def update_listening(self):
        """Listen, or stop, as TV Streaming, the paired TVs, and the network say."""
        if self.conn is None:
            return
        self._paired = tv_streaming.tvs(self.conn)
        self._library = library.library_name(self.conn)
        allowed = network_prefs.allowed(self.conn, "tv_streaming")
        address = wifi.local_address() if allowed and self._paired else None
        on_network = any(wifi.on_network(address, n) for n in tv_streaming.networks(self.conn))
        want = bool(allowed and self._paired and address and on_network)
        if self.server is not None and (not want or self.server.address != address):
            self.stop()
        if want and self.server is None:
            try:
                self.server = tv_streaming.StreamServer(
                    self._db_path, lambda: self._paired, address, tv_streaming.port(self.conn),
                    on_events=self._events_arrived, on_activity=self._tv_playing,
                    art=scaled_art, seen=tv_streaming.seen_events(self.conn),
                    library_name=lambda: self._library)
                self.problem = ""
            except (tv_streaming.TvError, wifi.WifiError, OSError) as error:
                if str(error) != self.problem:
                    log.warning("TV streaming: %s", error)
                self.problem = str(error)
        self._show_activity()

    # -- from the server's threads --
    def _events_arrived(self, tv_id: str, events: list):
        self._inbox.put(("events", tv_id, events))
        self._wake.emit()

    def _tv_playing(self, tv_id: str, item: str):
        self._inbox.put(("playing", tv_id, item))

    # -- on the window's thread --
    def _take_inbox(self):
        while True:
            try:
                kind, tv_id, data = self._inbox.get_nowait()
            except queue.Empty:
                break
            if kind == "events":
                try:
                    changed = tv_streaming.apply_events(self.conn, data)
                except Exception:
                    log.exception("TV streaming: applying a TV's plays failed")
                    continue
                for track_id, fields in changed.items():
                    self.tracks_changed.emit(track_id, fields)
                if any(e["type"] in tv_streaming.PLAYLIST_EVENTS for e in data):
                    self.playlists_changed.emit()
            else:
                self._last_seen[tv_id] = time.monotonic()
        self._show_activity()

    def _show_activity(self):
        """streaming_to: the TVs that asked for a song or video within QUIET
        seconds (shown at the top left, beside Devices)."""
        now = time.monotonic()
        active = [tv_id for tv_id, when in self._last_seen.items()
                  if now - when < QUIET and tv_id in self._paired]
        names = [] if self.server is None else \
            [self._paired[t].get("name") or "TV" for t in active]
        if names != self._streaming:
            self._streaming = names
            self.streaming_to.emit(names)

    def forget(self, tv_id: str):
        tv_streaming.forget_tv(self.conn, tv_id)
        self._last_seen.pop(tv_id, None)
        self.update_listening()

    def stop(self):
        if self.server is not None:
            self.server.stop()
            self.server = None

    def shut_down(self):
        self._timer.stop()
        self._drain.stop()
        self.stop()


class PairTvDialog(QDialog):
    """Pair a TV…: see the module's docstring. paired(name) is emitted on the
    window's thread once a TV has paired."""

    paired_signal = Signal(dict)

    def __init__(self, conn, streaming: TvStreaming | None, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.streaming = streaming
        self.server = None
        self.session = None
        self.setWindowTitle("Pair a TV")
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.intro = QLabel()
        self.intro.setWordWrap(True)
        layout.addWidget(self.intro)
        self.where = QLabel()
        self.where.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.where)
        self.code = QLabel()
        font = QFont(self.code.font())
        font.setPointSizeF(font.pointSizeF() * 2.2)
        font.setBold(True)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.code.setFont(font)
        self.code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.code)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.firewall = QWidget()
        firewall_layout = QVBoxLayout(self.firewall)
        firewall_layout.setContentsMargins(0, 6, 0, 0)
        self.firewall_note = QLabel(
            "This computer's firewall is turned on. If the TV cannot reach this computer, let "
            "TVs on your home network in by running this command once in a terminal:")
        self.firewall_note.setWordWrap(True)
        firewall_layout.addWidget(self.firewall_note)
        command_row = QHBoxLayout()
        self.firewall_command = QLineEdit()
        self.firewall_command.setReadOnly(True)
        mono = QFont(self.firewall_command.font())
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setFamily("monospace")
        self.firewall_command.setFont(mono)
        command_row.addWidget(self.firewall_command, 1)
        self.copy_command = QPushButton("Copy")
        self.copy_command.setToolTip("Copy the command, to paste it into a terminal.")
        self.copy_command.clicked.connect(self._copy_firewall_command)
        command_row.addWidget(self.copy_command)
        firewall_layout.addLayout(command_row)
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

    def _copy_firewall_command(self):
        QApplication.clipboard().setText(self.firewall_command.text())
        self.copy_command.setText("Copied")
        QTimer.singleShot(2000, lambda: self.copy_command.setText("Copy"))

    def _start(self):
        self._stop_server()
        self.firewall.hide()
        address = wifi.local_address()
        if not address:
            self.intro.setText("This computer does not seem to be on a home or office network "
                               "right now. Connect it to the same network as the TV, then try "
                               "again.")
            self.where.clear()
            self.code.clear()
            self.status.clear()
            return
        try:
            cert_file, key_file, pem = wifi.identity()
            fp_computer = wifi.fingerprint(pem)
            phones = phone_pairing.fingerprints(self.conn)
            port = tv_streaming.port(self.conn)
            self.session = tv_streaming.PairingSession(
                fp_computer, phones, on_paired=lambda tv: self.paired_signal.emit(tv))
            self.server = tv_streaming.PairingServer(self.session, address, port,
                                                     (cert_file, key_file, pem))
        except (tv_streaming.TvError, wifi.WifiError, OSError, ValueError) as error:
            self.session = None
            self.intro.setText(f"LuxTunes cannot pair a TV right now. {error}")
            self.where.clear()
            self.code.clear()
            self.status.clear()
            return
        self._network = wifi.local_network(address)
        self.intro.setText(
            "On the TV, open the LuxTunes TV app and choose Pair with a Computer. Type this "
            "computer's address and the code below.")
        shown = address if port == tv_streaming.PORT else f"{address}:{port}"
        self.where.setText(f"<b>{tv_streaming.computer_name()}</b> · {shown}")
        self.code.setText(tv_streaming.show_code(self.session.code))
        self.new_code.setEnabled(True)
        from luxtunes.ui.network_device_page import firewall_on
        if firewall_on():
            self.firewall_command.setText(
                f"sudo ufw allow from {self._network} to any port {port}:{port + 1} proto tcp")
            self.firewall_command.setCursorPosition(0)
            self.firewall.show()
            self.adjustSize()
        self._show_time()
        self._tick.start(1000)

    def _show_time(self):
        session = self.session
        if session is None:
            return
        if session.paired:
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
            self.status.setText(f"The code works for {left // 60}:{left % 60:02d} more, "
                                f"for one TV.{tries}")

    def _paired(self, tv: dict):
        tv = dict(tv, network=self._network, paired=library.now_utc())
        tv_streaming.add_tv(self.conn, tv)
        self._tick.stop()
        self.code.clear()
        self.status.setText(f"Paired with “{tv['name']}”. It can now play your library while "
                            "LuxTunes is open and TV Streaming is on.")
        if self.streaming is not None:
            self.streaming.update_listening()
        parent = self.parent()
        if parent is not None and hasattr(parent, "_device_message"):
            parent._device_message(f"“{tv['name']}” is now paired.", 6000)

    def _stop_server(self):
        if self.server is not None:
            self.server.stop()
            self.server = None

    def done(self, result):
        self._tick.stop()
        self._stop_server()
        super().done(result)


class PairedTvs(QWidget):
    """The paired TVs, each with Forget."""

    def __init__(self, conn, streaming: TvStreaming | None, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.streaming = streaming
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setColumnStretch(0, 1)
        self.refresh()

    def refresh(self):
        while self.grid.count():
            widget = self.grid.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        found = tv_streaming.tvs(self.conn)
        if not found:
            self.grid.addWidget(QLabel("No TV is paired yet."), 0, 0)
            return
        for row, (tv_id, tv) in enumerate(sorted(found.items(),
                                                 key=lambda e: e[1].get("name", "").casefold())):
            self.grid.addWidget(QLabel(tv.get("name") or "TV"), row, 0)
            button = QPushButton("Forget")
            button.clicked.connect(lambda _=False, i=tv_id, n=tv.get("name") or "TV":
                                   self._forget(i, n))
            self.grid.addWidget(button, row, 1)

    def _forget(self, tv_id: str, name: str):
        answer = QMessageBox.question(
            self, "Forget TV",
            f"Forget “{name}”? It can then no longer play this computer's library. To use it "
            "again, pair it again with Pair a TV….",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.streaming is not None:
            self.streaming.forget(tv_id)
        else:
            tv_streaming.forget_tv(self.conn, tv_id)
        self.refresh()
