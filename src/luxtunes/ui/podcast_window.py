"""All Episodes: the podcasts you subscribe to and every episode their feeds
list. An episode not in the library has a download circle in front of it:
click it to download that episode (or Download All for all of a podcast's).
Clicks add to the line while others download: a waiting episode shows a
ring, the one downloading a spinning arc, and clicking either takes that
episode off (Cancel stops them all).
Unsubscribe… is beside Refresh; a podcast's right-click menu has Copy RSS
Link, Download All, and Unsubscribe…. Played episodes are greyed. Also
Podcast Settings (refreshing, and when old episodes go) and the Podcasts
section's buttons.

This window never goes online itself: its buttons ask the main window, which
asks you first (unless Podcast Settings allows refreshing without asking).
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QSpinBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from luxtunes.core import podcasts
from luxtunes.ui import formatting


ICON_SIZE = 18
SPIN_STEP = 30          # degrees the arc turns each tick
SPIN_MS = 80


def _ring_icon(color: QColor, faint: QColor, angle: int | None, ratio: float) -> QIcon:
    """A thin ring; with an angle, a bold arc on it at that angle (spinning)."""
    pixmap = QPixmap(round(ICON_SIZE * ratio), round(ICON_SIZE * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    box = QRectF(2.5, 2.5, ICON_SIZE - 5, ICON_SIZE - 5)
    painter.setPen(QPen(faint if angle is not None else color, 1.6))
    painter.drawEllipse(box)
    if angle is not None:
        pen = QPen(color, 2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(box, -angle * 16, 100 * 16)     # Qt counts sixteenths, anticlockwise
    painter.end()
    return QIcon(pixmap)


def _date(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%b %-d, %Y")
    except ValueError:
        return iso[:10]


class PodcastWindow(QDialog):
    def __init__(self, conn, window, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.window = window              # the MainWindow: it does the going online
        self.setWindowTitle("All Episodes")
        self.resize(880, 520)

        self.feed_list = QListWidget()
        self.feed_list.currentRowChanged.connect(lambda _: self._show_episodes())
        self.feed_list.setToolTip("Right-click a podcast for Copy RSS Link, Download All,\n"
                                  "and Unsubscribe…")
        self.feed_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.feed_list.customContextMenuRequested.connect(self._feed_menu)
        self.about = QLabel()
        self.about.setWordWrap(True)
        self.about.setObjectName("deviceNote")
        self.episode_list = QTreeWidget()
        # Column 0: the download circle, for an episode not in the library.
        self.episode_list.setHeaderLabels(["", "Episode", "Released", "Length"])
        self.episode_list.setRootIsDecorated(False)
        self.episode_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.episode_list.itemClicked.connect(self._clicked)
        self.episode_list.itemDoubleClicked.connect(lambda item, _: self._download_episode(item))
        self.episode_list.setColumnWidth(0, 30)
        self.episode_list.setColumnWidth(1, 360)
        self._angle = 0
        self._downloading_row = None
        self._spinner = QTimer(self)          # turns the arc of the episode downloading
        self._spinner.setInterval(SPIN_MS)
        self._spinner.timeout.connect(self._spin)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.about)
        right_layout.addWidget(self.episode_list, 1)
        splitter = QSplitter()
        splitter.addWidget(self.feed_list)
        splitter.addWidget(right)
        splitter.setSizes([260, 620])

        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setToolTip("Check this podcast for new episodes and download them "
                                       "(Refresh in the Podcasts section checks them all)")
        self.refresh_button.clicked.connect(self._refresh_one)
        self.unsubscribe_button = QPushButton("Unsubscribe…")
        self.unsubscribe_button.setToolTip("Stop getting new episodes of this podcast")
        self.unsubscribe_button.clicked.connect(self._unsubscribe)
        self.download_all_button = QPushButton("Download All")
        self.download_all_button.setToolTip("Download every episode of this podcast that is not "
                                            "in your library")
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setToolTip(CANCEL_TIP)
        self.status = QLabel()
        self.status.setObjectName("deviceNote")
        self.download_all_button.clicked.connect(self._download_all)
        self.cancel_button.clicked.connect(lambda: self.window.cancel_podcasts())
        self.finished.connect(lambda _: self._spinner.stop())
        # Refresh and Unsubscribe… (bottom left) are for the podcast shown;
        # Subscribe… and Refresh for all of them are in the Podcasts section's
        # bar (and in File → Podcasts).
        buttons = QHBoxLayout()
        buttons.addWidget(self.refresh_button)
        buttons.addWidget(self.unsubscribe_button)
        buttons.addWidget(self.status, 1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.download_all_button)

        layout = QVBoxLayout(self)
        layout.addWidget(splitter, 1)
        layout.addLayout(buttons)
        self.reload()

    # ---- Showing ---------------------------------------------------------------------------

    def _current_feed(self) -> int | None:
        item = self.feed_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def reload(self, select: int | None = None):
        """Show the feeds again (after a refresh or download), keeping the one shown."""
        keep = select if select is not None else self._current_feed()
        self.feed_list.blockSignals(True)
        self.feed_list.clear()
        for info in podcasts.feeds(self.conn):
            item = QListWidgetItem(info["title"] or info["url"])
            item.setData(Qt.ItemDataRole.UserRole, info["id"])
            item.setToolTip(info["url"] + (f"\nLast problem: {info['last_error']}"
                                           if info["last_error"] else ""))
            self.feed_list.addItem(item)
            if info["id"] == keep:
                self.feed_list.setCurrentItem(item)
        if self.feed_list.currentItem() is None and self.feed_list.count():
            self.feed_list.setCurrentRow(0)
        self.feed_list.blockSignals(False)
        self._show_episodes()
        self.set_busy(self.window.podcasts_busy())

    def _show_episodes(self):
        feed_id = self._current_feed()
        same = feed_id is not None and feed_id == getattr(self, "_shown_feed", None)
        scrolled = self.episode_list.verticalScrollBar().value()
        self._shown_feed = feed_id
        self._downloading_row = None
        self.episode_list.clear()
        info = podcasts.feed(self.conn, feed_id) if feed_id is not None else None
        if info is None:
            self.about.setText("You do not subscribe to any podcasts yet. Click Subscribe… at "
                               "the top of the Podcasts section and paste a podcast's feed "
                               "address (its RSS link).")
            self._update_buttons()
            return
        lines = [f"<b>{_html(info['title'] or '')}</b>"
                 + (f" — {_html(info['author'])}" if info["author"] else "")]
        if info["last_error"]:
            lines.append(f"Last refresh did not work: {_html(info['last_error'])}")
        elif info["last_checked"]:
            lines.append(f"Checked {_date(info['last_checked'])}")
        self.about.setText("<br>".join(lines))
        dim = QBrush(self.palette().color(self.palette().ColorGroup.Disabled,
                                          self.palette().ColorRole.Text))
        for e in podcasts.episodes(self.conn, feed_id):
            length = formatting.format_duration(e["duration"]) if e["duration"] else ""
            done = formatting.progress_text({"bookmarkable": 1, "bookmark_time": e["position"],
                                             "total_time": e["total"], "play_count": e["plays"],
                                             "media_kind": "podcast"})
            row = QTreeWidgetItem(["", e["title"] or "Untitled Episode", _date(e["published"]),
                                   length])
            row.setData(0, Qt.ItemDataRole.UserRole, e["id"])
            row.setData(0, Qt.ItemDataRole.UserRole + 1, bool(e["track_id"]))
            row.setData(0, Qt.ItemDataRole.UserRole + 2, bool(e["removed"]))
            about = (e["description"] or "")[:600]
            row.setToolTip(1, "\n\n".join(part for part in (done, about) if part))
            if e["plays"]:                     # played: greyed
                for column in range(4):
                    row.setForeground(column, dim)
            self.episode_list.addTopLevelItem(row)
        self.update_queue(reread=False)
        if same:                                   # (after a refresh: where you were)
            self.episode_list.verticalScrollBar().setValue(scrolled)

    def update_queue(self, reread: bool = True):
        """Each episode's circle: download (not in the library), a ring (waiting
        to download), a spinning arc (downloading), or none (in the library).
        reread: check the library again, for episodes just downloaded. Rows are
        changed in place, so the list stays where it is."""
        in_library = {}
        if reread and self._current_feed() is not None:
            in_library = {e["id"]: bool(e["track_id"])
                          for e in podcasts.episodes(self.conn, self._current_feed())}
        queued = self.window.queued_episodes()
        now = self.window.episode_downloading()
        self._downloading_row = None
        for i in range(self.episode_list.topLevelItemCount()):
            row = self.episode_list.topLevelItem(i)
            episode_id = row.data(0, Qt.ItemDataRole.UserRole)
            if episode_id in in_library:
                row.setData(0, Qt.ItemDataRole.UserRole + 1, in_library[episode_id])
            if row.data(0, Qt.ItemDataRole.UserRole + 1):
                row.setIcon(0, QIcon())
                row.setToolTip(0, "")
            elif episode_id == now:
                self._downloading_row = row
                row.setIcon(0, self._spin_icon())
                row.setToolTip(0, "Downloading. Click to cancel.")
            elif episode_id in queued:
                row.setIcon(0, self._waiting_icon())
                row.setToolTip(0, "Waiting to download. Click to cancel.")
            else:
                row.setIcon(0, self._download_icon())
                again = row.data(0, Qt.ItemDataRole.UserRole + 2)
                row.setToolTip(0, "Download this episode" + (" again" if again else ""))
        if self._downloading_row is not None and self.isVisible():
            self._spinner.start()
        else:
            self._spinner.stop()
        self._update_buttons()

    def _spin(self):
        if self._downloading_row is None or not self.isVisible():
            self._spinner.stop()
            return
        self._angle = (self._angle + SPIN_STEP) % 360
        self._downloading_row.setIcon(0, self._spin_icon())

    def showEvent(self, event):
        super().showEvent(event)
        if self._downloading_row is not None:
            self._spinner.start()

    def _colors(self) -> tuple[QColor, QColor]:
        color = self.palette().color(self.palette().ColorRole.Highlight)
        faint = QColor(color)
        faint.setAlphaF(0.35)
        return color, faint

    def _spin_icon(self) -> QIcon:
        color, faint = self._colors()
        return _ring_icon(color, faint, self._angle, self.devicePixelRatioF())

    def _waiting_icon(self) -> QIcon:
        if getattr(self, "_waiting", None) is None:
            color, _ = self._colors()
            self._waiting = _ring_icon(color, color, None, self.devicePixelRatioF())
        return self._waiting

    def set_busy(self, busy: bool, text: str = ""):
        """While podcasts are being refreshed or downloaded. More episodes can
        still be clicked (they join the line); Refresh and Unsubscribe… wait."""
        self.status.setText(text)
        self.cancel_button.setVisible(busy)
        self._update_buttons()

    def _download_icon(self):
        if getattr(self, "_icon", None) is None:
            from luxtunes.ui import line_icons
            color = self.palette().color(self.palette().ColorRole.Highlight).name()
            self._icon = line_icons.icon("download_circle", color, ICON_SIZE)
        return self._icon

    def _update_buttons(self):
        busy = self.window.podcasts_busy()
        shown = self._current_feed() is not None
        self.download_all_button.setEnabled(bool(self._waiting_to_start()))
        self.refresh_button.setEnabled(shown and not busy)
        self.unsubscribe_button.setEnabled(shown and not busy)

    def _refresh_one(self):
        """Refresh: only the podcast shown."""
        feed_id = self._current_feed()
        if feed_id is not None and not self.window.podcasts_busy():
            self.window.refresh_podcasts(feed_ids=[feed_id])

    def _feed_menu(self, pos):
        """Right-clicking a podcast: Copy RSS Link, Download All, Unsubscribe…"""
        item = self.feed_list.itemAt(pos)
        if item is None:
            return
        self.feed_list.setCurrentItem(item)
        menu = self.feed_menu()
        menu.exec(self.feed_list.viewport().mapToGlobal(pos))

    def feed_menu(self) -> QMenu:
        busy = self.window.podcasts_busy()
        menu = QMenu(self)
        menu.addAction("Copy RSS Link", self._copy_link)
        menu.addAction("Download All", self._download_all).setEnabled(
            bool(self._waiting_to_start()))
        menu.addSeparator()
        menu.addAction("Unsubscribe…", self._unsubscribe).setEnabled(not busy)
        return menu

    def _copy_link(self):
        info = podcasts.feed(self.conn, self._current_feed()) if self._current_feed() else None
        if info is not None:
            QApplication.clipboard().setText(info["url"])

    # ---- Doing -------------------------------------------------------------------------------

    def _clicked(self, item, column: int):
        """A click on an episode's circle downloads it, or, waiting or
        downloading, takes it off."""
        if column == 0:
            self._download_episode(item, cancel=True)

    def _download_episode(self, item, cancel: bool = False):
        if item is None or item.data(0, Qt.ItemDataRole.UserRole + 1):
            return                                    # in the library already
        episode_id = item.data(0, Qt.ItemDataRole.UserRole)
        if episode_id in self.window.queued_episodes():
            if cancel:
                self.window.cancel_episode(episode_id)
            return
        self.window.download_episodes([episode_id])

    def _not_downloaded(self) -> list[int]:
        """The shown podcast's episodes that aren't in the library."""
        return [self.episode_list.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                for i in range(self.episode_list.topLevelItemCount())
                if not self.episode_list.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole + 1)]

    def _waiting_to_start(self) -> list[int]:
        """Not in the library, and not waiting or downloading either."""
        queued = self.window.queued_episodes()
        return [e for e in self._not_downloaded() if e not in queued]

    def _download_all(self):
        """Every episode of this podcast that is not in the library (or already
        in line), after saying how much room they will take."""
        ids = self._waiting_to_start()
        if not ids:
            return
        info = podcasts.feed(self.conn, self._current_feed()) or {}
        count = len(ids)
        size = podcasts.download_size(self.conn, ids)
        answer = QMessageBox.question(
            self, "Download All",
            f"Download {count:,} episode{'s' if count != 1 else ''} of "
            f"“{info.get('title') or 'this podcast'}”?\n\n"
            + (f"They take about {formatting.format_size(size)} of space on this computer."
               if size else "The podcast does not say how large they are."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self.window.download_episodes(ids)

    def _unsubscribe(self):
        feed_id = self._current_feed()
        info = podcasts.feed(self.conn, feed_id) if feed_id is not None else None
        if info is None or self.window.podcasts_busy():
            return
        answer = QMessageBox.question(
            self, "Unsubscribe",
            f"Unsubscribe from “{info['title']}”?\n\nThe episodes you downloaded stay in your "
            "library.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            podcasts.unsubscribe(self.conn, feed_id)
            self.reload()


class PodcastBar(QWidget):
    """The Podcasts section's buttons, at the right of the bar under the list:
    Subscribe…, Refresh (Cancel while podcasts are being checked or
    downloaded), All Episodes…, and Settings… (Podcast Settings). Its label
    isn't shown here: the window shows it under the volume."""
    changed = Signal()            # the label's text changed

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self.setObjectName("barGroup")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.label = QLabel(self)
        self.label.hide()
        self.subscribe = self._button("Subscribe…", "Subscribe to a podcast: paste a podcast's feed address "
                                      "(its RSS link) to get its episodes")
        self.refresh = self._button("Refresh", REFRESH_TIP)
        self.episodes = self._button("All Episodes…", "Every episode your podcasts offer, to "
                                     "download older ones, or unsubscribe")
        self.settings = self._button("Settings…", "Podcast Settings: refreshing, and when old "
                                     "episodes are removed to save space")
        for button in (self.subscribe, self.refresh, self.episodes, self.settings):
            row.addWidget(button)
        self.subscribe.clicked.connect(lambda: window.subscribe_to_podcast())
        self.refresh.clicked.connect(lambda: window.refresh_or_cancel_podcasts())
        self.episodes.clicked.connect(lambda: window._show_podcast_window())
        self.settings.clicked.connect(lambda: window.show_podcast_settings())
        self.hide()

    @staticmethod
    def _button(text: str, tip: str):
        from PySide6.QtWidgets import QToolButton
        button = QToolButton()
        button.setObjectName("dupButton")
        button.setText(text)
        button.setToolTip(tip)
        return button

    def update_state(self, conn):
        """How many podcasts you subscribe to; the buttons wait while one is busy."""
        count = len(podcasts.feeds(conn))
        busy = self.window.podcasts_busy()
        self.label.setText("Updating podcasts…" if busy else
                           f"{count:,} podcast subscription{'s' if count != 1 else ''}" if count
                           else "No podcast subscriptions yet")
        self.subscribe.setEnabled(not busy)
        self.refresh.setText("Cancel" if busy else "Refresh")
        self.refresh.setToolTip(CANCEL_TIP if busy else REFRESH_TIP)
        self.refresh.setEnabled(busy or count > 0)
        self.changed.emit()


REFRESH_TIP = "Check every podcast for new episodes and download them"
CANCEL_TIP = "Stop checking or downloading."


def _html(text: str) -> str:
    import html
    return html.escape(text or "")


def _heading(text: str) -> QLabel:
    label = QLabel(f"<b>{text}</b>")
    return label


class PodcastSettingsDialog(QDialog):
    """Podcast Settings, everything about podcasts in one place:

    Refreshing: without asking, and when LuxTunes starts (each asks to confirm
    when turned on, as everything that lets LuxTunes go online does; kept with
    the rest of what may go online, network_prefs).

    Removing old episodes, on their own, to save space: unplayed ones some
    days after they were downloaded; played ones (played to the end) some days
    after they were played. Each can be turned off. An episode you're partway
    through stays. The phone's LuxTunes app has these too, kept the same by
    syncing."""

    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.setWindowTitle("Podcast Settings")
        from luxtunes.core import network_prefs
        self.refresh_box = QCheckBox("Refresh podcasts without asking")
        self.startup_box = QCheckBox("Refresh podcasts when LuxTunes starts")
        self.refresh_box.setChecked(network_prefs.allowed(conn, "podcasts"))
        self.startup_box.setChecked(network_prefs.allowed(conn, "podcasts_startup"))
        self.startup_box.setEnabled(self.refresh_box.isChecked())
        self.refresh_box.toggled.connect(lambda on: self._going_online("podcasts", on))
        self.startup_box.toggled.connect(lambda on: self._going_online("podcasts_startup", on))
        refreshing = QVBoxLayout()
        refreshing.setSpacing(6)
        refreshing.addWidget(self.refresh_box)
        indent = QHBoxLayout()
        indent.addSpacing(24)
        indent.addWidget(self.startup_box)
        indent.addStretch(1)
        refreshing.addLayout(indent)
        unplayed, played = podcasts.removal_days(conn)
        grid = QGridLayout()
        self.unplayed_box = QCheckBox("Remove unplayed episodes after")
        self.played_box = QCheckBox("Remove played episodes after")
        self.unplayed_days, self.played_days = QSpinBox(), QSpinBox()
        for box, spin, days, default in ((self.unplayed_box, self.unplayed_days, unplayed,
                                          podcasts.UNPLAYED_DAYS),
                                         (self.played_box, self.played_days, played,
                                          podcasts.PLAYED_DAYS)):
            spin.setRange(1, podcasts.DAYS_MAX)
            spin.setSuffix(" days")
            spin.setFixedWidth(110)
            spin.setValue(days or default)
            box.setChecked(days is not None)
            spin.setEnabled(days is not None)
            box.toggled.connect(spin.setEnabled)
        grid.addWidget(self.unplayed_box, 0, 0)
        grid.addWidget(self.unplayed_days, 0, 1)
        grid.addWidget(self.played_box, 1, 0)
        grid.addWidget(self.played_days, 1, 1)
        grid.setColumnStretch(2, 1)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        tip = ("An episode you are partway through is never removed.\n"
               "You can download removed episodes again from All Episodes….")
        for widget in (self.unplayed_box, self.unplayed_days, self.played_box, self.played_days):
            widget.setToolTip(tip)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(_heading("Refreshing"))
        layout.addLayout(refreshing)
        layout.addSpacing(8)
        layout.addWidget(_heading("Removing old episodes"))
        layout.addLayout(grid)
        layout.addSpacing(4)
        layout.addWidget(buttons)
        layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetFixedSize)

    def _going_online(self, feature: str, on: bool):
        """Turning one on asks to confirm, saying what it sends; No leaves it off."""
        box = self.refresh_box if feature == "podcasts" else self.startup_box
        if on:
            from luxtunes.ui.preferences import confirm_going_online
            if not confirm_going_online(self, feature):
                box.blockSignals(True)
                box.setChecked(False)
                box.blockSignals(False)
                on = False
        if feature == "podcasts":
            self.startup_box.setEnabled(on)
            if not on:
                self.startup_box.setChecked(False)

    def values(self) -> tuple[int | None, int | None]:
        return (self.unplayed_days.value() if self.unplayed_box.isChecked() else None,
                self.played_days.value() if self.played_box.isChecked() else None)

    def accept(self):
        from luxtunes.core import network_prefs
        podcasts.set_removal_days(self.conn, *self.values())
        network_prefs.set_allowed(self.conn, "podcasts", self.refresh_box.isChecked())
        network_prefs.set_allowed(self.conn, "podcasts_startup",
                                  self.refresh_box.isChecked() and self.startup_box.isChecked())
        super().accept()
