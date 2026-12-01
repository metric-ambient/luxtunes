"""DEVICES → Network Device: Wi-Fi sync's page (core/android/wifi.py,
pairing.py and remote.py). Shown while Wi-Fi sync is on (Preferences →
Network) and no phone is connected over Wi-Fi.

This page also keeps LuxTunes listening for paired phones (wifi.Server),
whether or not it is on show: while Wi-Fi sync is on, at least one phone is
paired, and this computer is on the network where a phone was paired. It
looks again every few seconds (a laptop moves between networks), and stops
when Wi-Fi sync is turned off or LuxTunes closes.

A phone that connects with Connect Only appears under DEVICES (phone_connected).
One that taps Sync Now gets a remote.Session, which asks the window to sync
it (sync_requested) once the person has chosen what to sync on the phone.

The paired phones are listed, each with Forget. The text here avoids
contractions: these are directions to follow exactly.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from luxtunes.core import library, network_prefs
from luxtunes.core.android import pairing, remote, wifi
from luxtunes.ui.device_page import box, heading

log = logging.getLogger(__name__)

LOOK_EVERY = 5000                  # ms between looks at the network
UFW_CONF = Path("/etc/ufw/ufw.conf")


def firewall_on() -> bool:
    """Is the firewall most Linux Mint and Ubuntu computers use turned on?
    (Readable without administrator rights.)"""
    try:
        return "ENABLED=yes" in UFW_CONF.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


class NetworkDevicePage(QWidget):
    phone_connected = Signal(str)            # its device key: Connect Only, shown under DEVICES
    sync_requested = Signal(object)          # remote.SyncRequest: Sync Now on the phone
    forgotten = Signal(str)                  # a phone unpaired here

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("devicePage")
        self.conn = None
        self.server = None
        self._paired: dict = {}               # pairing.paired(), for the server's thread
        self._library = ""
        self._problem = ""
        self._db_path = None
        column = QVBoxLayout(self)
        column.setContentsMargins(30, 16, 30, 16)
        column.addWidget(heading("Network Device"))
        intro = QLabel(
            "Sync a paired phone over Wi-Fi, without the cable. The phone and this computer must "
            "be on the same network, and LuxTunes must be open.\n\n"
            "On the phone, open the LuxTunes app, go to Settings → Wi-Fi Sync, and tap Sync Now "
            "to choose what to sync on the phone. To sync it from here instead, tap Connect "
            "Only: the phone then appears under DEVICES.")
        intro.setWordWrap(True)
        column.addWidget(intro)
        self.status = QLabel()
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        self.firewall = QLabel()
        self.firewall.setWordWrap(True)
        self.firewall.setObjectName("hintNote")
        self.firewall.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.firewall)
        column.addSpacing(12)
        column.addWidget(heading("Paired Phones", 1.2))
        frame, inner = box()
        self.phones = QGridLayout()
        self.phones.setColumnStretch(0, 1)
        inner.addLayout(self.phones)
        column.addWidget(frame)
        how = QLabel(
            "To pair a phone, plug it in, tick “Sync this phone over Wi-Fi” on its Summary, and "
            "sync it by cable. LuxTunes and the app then swap certificates, so only that phone "
            "can connect, and only to this computer. Sync it by cable again if this computer's "
            "network address changes.\n\n"
            "While Wi-Fi sync is on and LuxTunes is open, LuxTunes listens on your local network, "
            "and only on the network where its phones were paired. It does not answer anything "
            "but a paired phone, and the connection is encrypted and never reaches the internet.")
        how.setWordWrap(True)
        how.setObjectName("hintNote")
        column.addWidget(how)
        column.addStretch(1)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update_listening)

    def set_conn(self, conn):
        self.conn = conn
        self._db_path = conn.execute("PRAGMA database_list").fetchone()[2] \
            if conn is not None else None
        self.refresh()
        self._timer.start(LOOK_EVERY)

    # ---- The paired phones ------------------------------------------------------------

    def refresh(self):
        while self.phones.count():
            widget = self.phones.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        if self.conn is None:
            return
        found = pairing.phones(self.conn)
        if not found:
            self.phones.addWidget(QLabel(
                "No phone is paired yet. Plug in a phone with the LuxTunes app, tick “Sync this "
                "phone over Wi-Fi” on its Summary, and sync it by cable."), 0, 0)
        for row, (key, name, done) in enumerate(found):
            label = QLabel(f"<b>{name}</b><br>" + (
                "Paired." if done else "Pairs at its next sync by cable."))
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setWordWrap(True)
            button = QPushButton("Forget")
            button.clicked.connect(lambda _=False, k=key, n=name: self._forget(k, n))
            self.phones.addWidget(label, row, 0)
            self.phones.addWidget(button, row, 1, Qt.AlignmentFlag.AlignTop)
        self.update_listening()

    def _forget(self, key: str, name: str):
        answer = QMessageBox.question(
            self, "Forget Phone",
            f"Forget “{name}” for Wi-Fi sync? It can then no longer connect to this computer "
            "over Wi-Fi. To pair it again, tick “Sync this phone over Wi-Fi” on its Summary and "
            "sync it by cable.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        pairing.forget(self.conn, key)
        self.forgotten.emit(key)
        self.refresh()

    # ---- Listening -----------------------------------------------------------------------

    def update_listening(self):
        """Listen, or stop, as Wi-Fi sync, the paired phones and the network say."""
        if self.conn is None:
            return
        self._paired = pairing.paired(self.conn)
        self._library = library.library_name(self.conn)
        allowed = network_prefs.allowed(self.conn, "wifi_sync")
        address = wifi.local_address() if allowed and self._paired else None
        on_paired_network = any(wifi.on_network(address, n) for n in pairing.networks(self.conn))
        want = bool(allowed and self._paired and address and on_paired_network)
        if self.server is not None and (not want or self.server.address != address):
            self.stop()
        if want and self.server is None:
            try:
                self.server = wifi.Server(lambda: self._paired, pairing.port(self.conn), address,
                                          self._connected, lambda: self._library)
                self._problem = ""
            except (wifi.WifiError, OSError) as error:
                if str(error) != self._problem:
                    log.warning("Wi-Fi sync: %s", error)
                self._problem = str(error)
        self._show_status(allowed, address, on_paired_network)

    def _show_status(self, allowed: bool, address, on_paired_network: bool):
        firewall = ""
        if not allowed:
            text = "Wi-Fi sync is turned off. Turn it on in Preferences → Network."
        elif not self._paired:
            text = "No phone is paired for Wi-Fi sync yet: see below."
        elif self.server is not None:
            text = (f"Ready: listening on {self.server.address}, port {self.server.port}, for "
                    "paired phones.")
            if firewall_on():
                network = next((n for n in pairing.networks(self.conn)
                                if wifi.on_network(address, n)), "")
                firewall = ("This computer's firewall is turned on. If the phone cannot reach "
                            "this computer, let phones on your home network in by running this "
                            "once in a terminal:\n"
                            f"sudo ufw allow from {network} to any port {self.server.port} "
                            "proto tcp")
        elif self._problem:
            text = f"LuxTunes cannot listen for phones. {self._problem}"
        elif not address:
            text = "This computer does not seem to be on a home or office network right now."
        elif not on_paired_network:
            text = ("Not listening: this computer is not on the network where its phones were "
                    "paired. Sync a phone by cable on this network to pair it here.")
        else:
            text = ""
        self.status.setText(text)
        self.firewall.setText(firewall)
        self.firewall.setVisible(bool(firewall))

    def _connected(self, connection):
        """A paired phone got in (on the server's thread)."""
        if connection.start == "sync":
            db_path = self._db_path                 # (not self.conn: another thread)
            if db_path is None:
                connection.close("LuxTunes is closing")
                return
            remote.Session(connection, db_path, self.sync_requested.emit).start()
        else:
            self.phone_connected.emit(connection.device_key)

    def stop(self):
        """Stop listening (Wi-Fi sync turned off, another network, or LuxTunes closes)."""
        if self.server is not None:
            self.server.stop()
            self.server = None

    def shut_down(self):
        self._timer.stop()
        self.stop()
