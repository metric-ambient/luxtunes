"""What LuxTunes is doing, and the devices plugged in.

ActivityHub keeps the tasks running in the background (each with a key such
as "sync", "import", "add", "tags", or "loudness": a title, a line of detail,
a progress bar, and ✕ to stop it) and the window's short messages. Two
places show them:

  - DeviceStrip, at the top left beside the Devices tab: a button for each
    device plugged in (when all of them fit), then one for each TV streaming
    from this computer (set_tvs), or, while a device is busy (a sync, a CD
    import: DEVICE_TASKS), that task in their place, and a short message
    about a device (note) the same way.
  - StatusLine, at the bottom right under the volume: the library stats, or
    in their place the newest other task, or a short message while it lasts.

A click on a device task (one started with a link) asks for that device's
screen (task_clicked).

What showed at the bottom right (short messages, and how a task there ended)
is kept, the newest HISTORY of them, for the ↑ button beside it
(MessagesPopup): some go by too fast to read. That box also lists every task
running now in full, and can be made bigger.
"""

from __future__ import annotations

import time
from collections import deque

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPainter
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

# Shown at the top left: a sync, a CD import, adding an iPod's songs to the
# library, and a short message about a device ("note").
DEVICE_TASKS = ("sync", "import", "device_add", "note")
HISTORY = 500
MESSAGE_SECONDS = 8                 # a short message at the bottom right shows this long


class ActivityHub(QObject):
    changed = Signal()
    stop_requested = Signal(str)        # the key of the task whose ✕ was clicked
    task_clicked = Signal(str)          # the key of a device task with a link

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tasks: dict[str, dict] = {}    # key -> title, detail, bar, stop_tip, stoppable, done…
        self.message = ""
        self._message_timer = QTimer(self)
        self._message_timer.setSingleShot(True)
        self._message_timer.timeout.connect(self.clear_message)
        self._end_timers: dict[str, QTimer] = {}
        self.history: deque = deque(maxlen=HISTORY)    # (time.time(), text), oldest first

    def remember(self, text: str):
        """Keep a message that showed at the bottom right (once, if the same
        one shows twice in a row)."""
        text = (text or "").strip()
        if not text:
            return
        if self.history and self.history[-1][1] == text and time.time() - self.history[-1][0] < 5:
            return
        self.history.append((time.time(), text))

    # ---- Tasks ---------------------------------------------------------------------

    def start_task(self, key: str, title: str, detail: str, stop_tip: str,
                   link: str = "", icon: QIcon | None = None):
        """A background task starts (or starts again). link: the tip for a
        click on it (which goes to its device), or "" for none; icon: the
        device's, for a device task."""
        self._stop_timer(key)
        self.tasks.pop(key, None)               # a restarted task is the newest again
        self.tasks[key] = {"title": title, "detail": detail, "bar": (0, 0, 0),
                           "stop_tip": stop_tip, "stoppable": True, "done": False,
                           "link": link, "icon": icon}
        self.changed.emit()

    def update_task(self, key: str, title: str | None, detail: str, fraction: float | None):
        """Both lines and the bar (fraction None: busy, no amount known)."""
        task = self.tasks.get(key)
        if task is None:
            return
        if title is not None:
            task["title"] = title
        task["detail"] = detail
        task["bar"] = (0, 0, 0) if fraction is None else \
            (0, 1000, int(max(0.0, min(1.0, fraction)) * 1000))
        self.changed.emit()

    def update_count(self, key: str, text: str, done: int, total: int):
        """"Copying “Song” (3 of 40)" and the bar to match."""
        task = self.tasks.get(key)
        if task is None:
            return
        task["detail"] = f"{text} ({done + 1} of {total})" if total else text
        task["bar"] = (0, total, done) if total else (0, 0, 0)
        self.changed.emit()

    def set_stopping(self, key: str, detail: str):
        """Stop was clicked: say so, and its ✕ cannot be clicked again."""
        task = self.tasks.get(key)
        if task is None:
            return
        task["detail"] = detail
        task["stoppable"] = False
        self.changed.emit()

    def finish_task(self, key: str, message: str, seconds: int = 6):
        """A task ended: it says how for a few seconds, then goes."""
        task = self.tasks.get(key)
        if task is None:
            return
        task.update(detail=message, bar=(0, 1, 1), stoppable=False, done=True)
        if key not in DEVICE_TASKS:
            self.remember(message)
        self.changed.emit()
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self.end_task(key))
        self._end_timers[key] = timer
        timer.start(seconds * 1000)

    def end_task(self, key: str):
        self._stop_timer(key)
        if self.tasks.pop(key, None) is not None:
            self.changed.emit()

    def _stop_timer(self, key: str):
        timer = self._end_timers.pop(key, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def note(self, text: str, ms: int = 0):
        """A short message about a device ("“Example iPod” is connected."), at
        the top left: for ms milliseconds, or until the next one (ms 0)."""
        if not text:
            self.clear_note()
            return
        self.start_task("note", text, "", "")
        task = self.tasks["note"]
        task.update(stoppable=False, done=True, note=True)
        if ms:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: self.end_task("note"))
            self._end_timers["note"] = timer
            timer.start(ms)
        self.changed.emit()

    def clear_note(self):
        self.end_task("note")

    def device_tasks(self) -> list[str]:
        return [key for key in self.tasks if key in DEVICE_TASKS]

    def other_tasks(self) -> list[str]:
        return [key for key in self.tasks if key not in DEVICE_TASKS]

    def is_visible(self, key: str) -> bool:
        """The task can be seen: a device task always (top left); another one
        while it is the newest of them and no message covers it (bottom right)."""
        if key in DEVICE_TASKS:
            return key in self.tasks
        others = self.other_tasks()
        return bool(others) and others[-1] == key and not self.message

    def stop(self, key: str):
        task = self.tasks.get(key)
        if task is not None and task["stoppable"] and not task["done"]:
            self.stop_requested.emit(key)

    # ---- Short messages ------------------------------------------------------------

    def show_message(self, text: str, seconds: int = MESSAGE_SECONDS):
        """A short message at the bottom right, for a few seconds ("" takes it
        away). It stays in the recent messages."""
        self.message = text or ""
        self.remember(self.message)
        if self.message:
            self._message_timer.start(seconds * 1000)
        else:
            self._message_timer.stop()
        self.changed.emit()

    def clear_message(self):
        """The library's totals again, in the message's place."""
        self._message_timer.stop()
        if self.message:
            self.message = ""
            self.changed.emit()


class TaskIcon(QWidget):
    """A device's icon, with the turning "syncing" arrows on its corner while
    its task runs."""

    SIZE = 20

    def __init__(self, parent=None):
        super().__init__(parent)
        self.icon = QIcon()
        self.busy = False
        self._angle = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._turn)
        self.setFixedSize(self.SIZE + 10, self.SIZE + 8)

    def set_state(self, icon: QIcon | None, busy: bool):
        self.icon = icon or QIcon()
        self.busy = busy
        if busy and self.isVisible():
            self._timer.start()
        elif not busy:
            self._timer.stop()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if self.busy:
            self._timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()

    def _turn(self):
        self._angle = (self._angle + 9) % 360
        self.update()

    def paintEvent(self, event):
        from luxtunes.ui import theme
        from luxtunes.ui.widgets import draw_sync_arrows
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        top = 6
        self.icon.paint(painter, 0, top, self.SIZE, self.SIZE)
        if self.busy:
            from PySide6.QtGui import QColor
            draw_sync_arrows(painter, QColor(theme.current["highlight"]),
                             self.SIZE + 2, top + 1, self._angle)
        painter.end()


class TaskRow(QWidget):
    """One task: (an icon,) its title and detail, a progress bar, and ✕.
    compact: one line (title and detail side by side) with a short bar."""

    clicked = Signal(str)

    def __init__(self, hub: ActivityHub, key: str, compact: bool, with_icon: bool, parent=None):
        super().__init__(parent)
        self.hub, self.key, self.compact = hub, key, compact
        self.icon = TaskIcon() if with_icon else None
        from luxtunes.ui.media_bar import ElidedLabel        # long texts end in "…"
        self.title = ElidedLabel()
        self.title.setObjectName("activityTitle")
        self.detail = ElidedLabel()
        self.detail.setObjectName("activityDetail")
        for label in (self.title, self.detail):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.bar = QProgressBar()
        self.bar.setObjectName("activityProgress")
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.stop = QToolButton()
        self.stop.setObjectName("activityStop")
        self.stop.setText("✕")
        self.stop.setFixedSize(18, 18)
        self.stop.clicked.connect(lambda: hub.stop(key))

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        if self.icon is not None:
            row.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignVCenter)
        if compact:
            self.title.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            row.addWidget(self.title)
            row.addWidget(self.detail, 1)
            self.bar.setFixedWidth(80)
            row.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            text = QVBoxLayout()
            text.setContentsMargins(0, 0, 0, 0)
            text.setSpacing(1)
            text.addWidget(self.title)
            text.addWidget(self.detail)
            text.addSpacing(2)
            text.addWidget(self.bar)
            row.addLayout(text, 1)
        row.addWidget(self.stop, 0, Qt.AlignmentFlag.AlignVCenter)
        self.refresh()

    def refresh(self):
        task = self.hub.tasks.get(self.key)
        if task is None:
            return
        if self.title.text() != task["title"]:
            self.title.setText(task["title"])
        if self.detail.text() != task["detail"]:
            self.detail.setText(task["detail"])
        low, high, value = task["bar"]
        self.bar.setRange(low, high)
        if high:
            self.bar.setValue(value)
        note = bool(task.get("note"))           # a message: just its text
        self.bar.setVisible(not note)
        self.detail.setVisible(not note or self.compact)
        self.stop.setVisible(not task["done"])
        self.stop.setEnabled(task["stoppable"])
        self.stop.setToolTip(task["stop_tip"])
        if self.icon is not None:
            self.icon.set_state(task["icon"], not task["done"])
        link = task["link"]
        self.setCursor(Qt.CursorShape.PointingHandCursor if link else Qt.CursorShape.ArrowCursor)
        self.setToolTip("\n".join(part for part in (task["title"], task["detail"], link)
                                  if part))

    def mouseReleaseEvent(self, event):
        task = self.hub.tasks.get(self.key)
        if event.button() == Qt.MouseButton.LeftButton and task and task["link"] \
                and self.rect().contains(event.position().toPoint()):
            self.hub.task_clicked.emit(self.key)
        super().mouseReleaseEvent(event)


class DeviceStrip(QWidget):
    """Top left, beside the Devices tab: a button for each device plugged in,
    but only when all of them fit (else none: Devices opens the Devices
    screen, which has them all); while a device is busy, its task instead.
    After the devices, a TV streaming from this computer shows the same way,
    with its name (set_tvs); it is only a sign, and a click does nothing.
    With the mouse over a device's button, an eject button shows at its top
    right (not for a phone connected over Wi-Fi: there is nothing to eject)."""

    device_clicked = Signal(str)            # the device's key
    device_menu = Signal(str, object)       # the device's key, where (global)
    device_eject = Signal(str)              # the device's key
    items_shown_changed = Signal(bool)

    ITEM_WIDTH, GAP = 88, 6

    def __init__(self, hub: ActivityHub, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._devices: list[tuple[str, str, str]] = []     # key, name, icon shape
        self._current: str | None = None
        self.items_shown = False
        self.buttons: dict[str, QToolButton] = {}
        self.eject_buttons: dict[str, QToolButton] = {}
        self._tvs: list[str] = []                          # names of the TVs streaming
        self.tv_buttons: list[QToolButton] = []
        self._rows: dict[str, TaskRow] = {}
        self._row_layout = None

        self._pages = QStackedWidget(self)
        self._items = QWidget()
        self._items_row = QHBoxLayout(self._items)
        self._items_row.setContentsMargins(0, 0, 0, 0)
        self._items_row.setSpacing(self.GAP)
        self._items_row.addStretch(1)
        self._tasks = QWidget()
        self._tasks_column = QVBoxLayout(self._tasks)
        self._tasks_column.setContentsMargins(4, 0, 0, 0)
        self._tasks_column.setSpacing(4)
        self._pages.addWidget(self._items)
        self._pages.addWidget(self._tasks)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._pages)
        hub.changed.connect(self._refresh)

    # ---- Devices -------------------------------------------------------------------

    def set_devices(self, devices: list[tuple[str, str, str]], current: str | None):
        """devices: (key, name, icon shape) for each device plugged in, in order;
        current: the one whose screen is on show, or None."""
        if devices != self._devices:
            self._devices = list(devices)
            self._build_buttons()
        self.set_current(current)
        self._refresh()

    def set_current(self, current: str | None):
        self._current = current
        for key, button in self.buttons.items():
            if button.isChecked() != (key == current):
                button.setChecked(key == current)

    def _build_buttons(self):
        for button in self.buttons.values():
            button.hide()
            button.setParent(None)
            button.deleteLater()
        self.buttons, self.eject_buttons = {}, {}
        from luxtunes.ui.widgets import NETWORK_PREFIX
        for key, name, _shape in self._devices:
            button = QToolButton()
            button.setObjectName("libraryTab")              # looks like the tabs
            button.setCheckable(True)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(20, 20))
            button.setFixedSize(self.ITEM_WIDTH, 50)
            button.setToolTip(name)
            button.setAccessibleName(name)
            button.setProperty("full_name", name)
            button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            button.clicked.connect(lambda checked=False, k=key: self.device_clicked.emit(k))
            button.customContextMenuRequested.connect(
                lambda pos, k=key, b=button: self.device_menu.emit(k, b.mapToGlobal(pos)))
            self._items_row.insertWidget(self._items_row.count() - 1, button)
            self.buttons[key] = button
            if not key.startswith(NETWORK_PREFIX):
                eject = QToolButton(button)
                eject.setObjectName("deviceEject")
                eject.setFixedSize(18, 18)
                eject.setIconSize(QSize(12, 12))
                eject.setCursor(Qt.CursorShape.PointingHandCursor)
                eject.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                eject.setToolTip(f"Eject “{name}”")
                eject.setAccessibleName(f"Eject {name}")
                eject.setStyleSheet(
                    "QToolButton#deviceEject { border: none; background: transparent; "
                    "border-radius: 9px; padding: 0; } QToolButton#deviceEject:hover "
                    "{ background: rgba(128, 128, 128, 110); }")
                eject.move(self.ITEM_WIDTH - 20, 2)
                eject.clicked.connect(lambda checked=False, k=key: self.device_eject.emit(k))
                eject.hide()
                button.installEventFilter(self)
                self.eject_buttons[key] = eject
        self.refresh_icons()

    def eventFilter(self, watched, event):
        """A device's eject button shows while the mouse is over its button."""
        if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            for key, button in self.buttons.items():
                if button is watched and key in self.eject_buttons:
                    eject = self.eject_buttons[key]
                    if event.type() == QEvent.Type.Enter:
                        self._color_eject(key)
                        eject.show()
                        eject.raise_()
                    else:
                        eject.hide()
        return super().eventFilter(watched, event)

    def _color_eject(self, key: str):
        from luxtunes.ui import line_icons, theme
        on = self.buttons[key].isChecked()
        color = theme.current["tab_on_text"] if on else theme.current["text"]
        self.eject_buttons[key].setIcon(line_icons.icon("eject", color, 12))

    def refresh_icons(self):
        """The buttons' icons and names, in the style's colors (and after a resize:
        a name too long for its button ends in "…")."""
        from luxtunes.ui import line_icons, theme
        colors = theme.current
        shapes = {key: shape for key, _name, shape in self._devices}
        shown = [(button, shapes[key]) for key, button in self.buttons.items()]
        shown += [(button, "tv_filled") for button in self.tv_buttons]
        for button, shape in shown:
            button.setIcon(line_icons.tab_icon(shape, colors["text_dim"],
                                               colors["tab_on_text"], 20))
            name = button.property("full_name")
            text = button.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight,
                                                   self.ITEM_WIDTH - 8)
            button.setText(text.replace("&", "&&"))

    # ---- TVs streaming ---------------------------------------------------------------

    def set_tvs(self, names: list[str]):
        """names: the TVs playing from this computer now (none: no TV buttons)."""
        names = list(names)
        if names == self._tvs:
            return
        self._tvs = names
        for button in self.tv_buttons:
            button.hide()
            button.setParent(None)
            button.deleteLater()
        self.tv_buttons = []
        for name in names:
            button = QToolButton()
            button.setObjectName("libraryTab")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(20, 20))
            button.setFixedSize(self.ITEM_WIDTH, 50)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            tip = f"Streaming to “{name}” over your home network"
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.setProperty("full_name", name)
            self._items_row.insertWidget(self._items_row.count() - 1, button)
            self.tv_buttons.append(button)
        self.refresh_icons()
        self._refresh()

    def _width_of(self, n: int) -> int:
        return n * self.ITEM_WIDTH + (n - 1) * self.GAP

    def items_fit(self) -> bool:
        """The device buttons fit, beside the TV buttons."""
        n = len(self._devices)
        return n > 0 and self._width_of(n + len(self._tvs)) <= self.width()

    def tvs_fit(self) -> bool:
        n = len(self._tvs)
        return n > 0 and self._width_of(n) <= self.width()

    # ---- Showing -------------------------------------------------------------------

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh()

    def _refresh(self):
        busy = self.hub.device_tasks()
        if busy:
            self._show_tasks(busy)
            self._pages.setCurrentWidget(self._tasks)
            shown = False
        else:
            self._show_tasks([])
            self._pages.setCurrentWidget(self._items)
            shown = self.items_fit()
            tvs = self.tvs_fit()
            for button in self.buttons.values():
                button.setVisible(shown)
            for button in self.tv_buttons:
                button.setVisible(tvs)
            self._items.setVisible(shown or tvs)
        if shown != self.items_shown:
            self.items_shown = shown
            self.items_shown_changed.emit(shown)

    def _show_tasks(self, keys: list[str]):
        compact = len(keys) > 1
        if set(keys) != set(self._rows) or any(row.compact != compact
                                               for row in self._rows.values()):
            for row in self._rows.values():
                row.hide()
                row.setParent(None)
                row.deleteLater()
            self._rows = {}
            for key in keys:
                row = TaskRow(self.hub, key, compact, with_icon=not compact)
                self._tasks_column.addWidget(row)
                self._rows[key] = row
        for row in self._rows.values():
            row.refresh()


class StatusLine(QStackedWidget):
    """Bottom right, under the volume: the library stats (stats_label), or in
    their place the newest task that is not a device's, or a short message
    (for MESSAGE_SECONDS; a click on it shows the stats again)."""

    def __init__(self, hub: ActivityHub, stats_label: QLabel, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.stats = stats_label
        self.addWidget(stats_label)
        from luxtunes.ui.media_bar import ElidedLabel
        self.message = ElidedLabel()
        self.message.setObjectName("libraryStats")
        self.message.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.message.setCursor(Qt.CursorShape.PointingHandCursor)
        self.message.installEventFilter(self)          # (a click takes the message away)
        self.addWidget(self.message)
        self._task_page = QWidget()
        self._task_box = QHBoxLayout(self._task_page)
        self._task_box.setContentsMargins(0, 0, 0, 0)
        self.addWidget(self._task_page)
        self.row: TaskRow | None = None
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(20)
        hub.changed.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        others = self.hub.other_tasks()
        newest = others[-1] if others else None
        if self.row is not None and self.row.key != newest:
            self.row.hide()
            self.row.setParent(None)
            self.row.deleteLater()
            self.row = None
        if newest is not None and self.row is None:
            self.row = TaskRow(self.hub, newest, compact=True, with_icon=False)
            self._task_box.addWidget(self.row)
        if self.row is not None:
            self.row.refresh()
            if len(others) > 1:      # the rest, in the tooltip
                names = [f"{self.hub.tasks[k]['title']}: {self.hub.tasks[k]['detail']}"
                         for k in others]
                self.row.setToolTip("\n".join(names))
        if self.hub.message:
            self.message.setText(self.hub.message)
            self.message.setToolTip(f"{self.hub.message}\n\nClick to show the totals again.")
            self.setCurrentWidget(self.message)
        elif self.row is not None:
            self.setCurrentWidget(self._task_page)
        else:
            self.setCurrentWidget(self.stats)


    def eventFilter(self, watched, event):
        if watched is self.message and event.type() == QEvent.Type.MouseButtonRelease:
            self.hub.clear_message()
            return True
        return super().eventFilter(watched, event)


class MessagesPopup(QWidget):
    """The ↑ beside the stats: what is running now (each task's full title and
    detail), then what showed there lately, newest first, in a box above it.
    It starts a quarter of the screen wide (at least MIN_WIDTH), as tall as
    the messages need up to half the screen; the grip at its top left makes
    it bigger or smaller, and that size is kept while LuxTunes runs. A click
    anywhere else closes it."""

    MIN_WIDTH = 320

    def __init__(self, hub: ActivityHub, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        from PySide6.QtWidgets import QFrame, QListWidget, QSizeGrip
        self.hub = hub
        self.chosen_size: QSize | None = None       # set by dragging the grip
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        frame = QFrame(self)
        frame.setObjectName("messagesPopup")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        column = QVBoxLayout(frame)
        column.setContentsMargins(8, 6, 8, 8)
        column.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(6)
        # A grip at the top left resizes from that corner, so the box stays
        # above the ↑ it opened from.
        self.grip = QSizeGrip(frame)
        self.grip.setToolTip("Drag to make this bigger or smaller")
        top.addWidget(self.grip, 0, Qt.AlignmentFlag.AlignTop)
        title = QLabel("Recent Messages")
        title.setObjectName("messagesPopupTitle")
        top.addWidget(title, 1)
        column.addLayout(top)
        self.list = QListWidget()
        self.list.setObjectName("messagesList")
        self.list.setWordWrap(True)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setMinimumHeight(24)
        column.addWidget(self.list, 1)
        self._dragging = False
        self.grip.installEventFilter(self)

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent
        if watched is self.grip:
            if event.type() == QEvent.Type.MouseButtonPress:
                self._dragging = True
            elif event.type() == QEvent.Type.MouseButtonRelease:
                self._dragging = False
                self.chosen_size = self.size()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._dragging:
            self.chosen_size = self.size()

    def entries(self) -> list[str]:
        """The lines shown: each task running now, then the messages, newest first."""
        from datetime import datetime
        lines = []
        for task in reversed(list(self.hub.tasks.values())):
            if not task["done"]:
                detail = f": {task['detail']}" if task.get("detail") else ""
                lines.append(f"Now  {task['title']}{detail}")
        for when, text in reversed(self.hub.history):
            at = datetime.fromtimestamp(when)
            stamp = f"{at.hour % 12 or 12}:{at.minute:02d} {'AM' if at.hour < 12 else 'PM'}"
            lines.append(f"{stamp}  {text}")
        return lines or ["No messages yet."]

    def open_above(self, button: QWidget):
        from PySide6.QtCore import QPoint
        self.list.clear()
        for line in self.entries():
            self.list.addItem(line)
        screen = button.screen().availableGeometry()
        self.setMinimumSize(200, 80)
        self.setMaximumSize(screen.width(), screen.height())
        if self.chosen_size is not None:
            width = min(self.chosen_size.width(), screen.width())
            height = min(self.chosen_size.height(), screen.height())
        else:
            width = max(self.MIN_WIDTH, screen.width() // 4)
            # As tall as the messages need, up to half the screen (then it scrolls).
            self.resize(width, 200)
            self.list.doItemsLayout()
            tallest = screen.height() // 2 - 40
            rows = 0
            for i in range(self.list.count()):
                rows += self.list.sizeHintForRow(i)
                if rows > tallest:
                    break
            chrome = self.sizeHint().height() - self.list.sizeHint().height()
            height = max(80, chrome + min(tallest, rows + 4))
        self.resize(width, height)
        corner = button.mapToGlobal(QPoint(button.width(), 0))
        x = max(screen.left(), min(corner.x() - width, screen.right() - width))
        y = max(screen.top(), corner.y() - height - 4)
        self.move(x, y)
        self.show()
