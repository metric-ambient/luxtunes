"""The building blocks of the main window: the star-rating column, the
sidebar, and the album art pane."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QEvent, QMimeData, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QDrag, QFont, QFontMetrics, QIcon, QPainter, QPalette, QPen,
                           QPixmap, QPolygonF)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionSlider,
    QStyleOptionViewItem,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from luxtunes.core import library
from luxtunes.ui.track_model import TRACK_IDS_MIME, TrackRole, track_ids_from_mime


# ---- Star ratings ----------------------------------------------------------

class RatingDelegate(QStyledItemDelegate):
    """Draws 0-5 stars, and sets the rating where you click on them.

    It takes two clicks: the first selects the song, a click on an already
    selected song sets its rating. A click that brings the window to the
    front only does that. Ratings inherited from an album rating are drawn
    as hollow stars.
    """

    STAR, HOLLOW = "★", "☆"
    PADDING = 4
    FOCUS_CLICK = 0.4          # seconds after the window became active

    def __init__(self, parent=None, key="rating", editable=True):
        super().__init__(parent)
        self.key = key                       # "rating" or "album_rating"
        self.computed_key = f"{key}_computed"
        self.editable = editable
        self._activated_at = 0.0
        if editable and QApplication.instance() is not None:
            QApplication.instance().focusChanged.connect(self._focus_changed)

    def _focus_changed(self, old, new):
        # Focus coming in from another window (or another program).
        if new is not None and (old is None or old.window() is not new.window()):
            self._activated_at = time.monotonic()

    def _window_was_in_front(self, widget) -> bool:
        if widget is None or not widget.window().isActiveWindow():
            return False
        return time.monotonic() - self._activated_at > self.FOCUS_CLICK

    @staticmethod
    def _row_selected(view, index) -> bool:
        selection = view.selectionModel() if view is not None else None
        return selection is not None and selection.isRowSelected(index.row(), index.parent())

    def stars_at(self, option, index, x: float) -> int:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)     # the same font the stars are drawn in
        star_width = max(1, QFontMetrics(opt.font).horizontalAdvance(self.STAR))
        x -= option.rect.left() + self.PADDING
        return 0 if x < 0 else min(5, int(x // star_width) + 1)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        track = index.data(TrackRole) or {}
        stars = round((track.get(self.key) or 0) / 20)
        if stars <= 0:
            return
        computed = bool(track.get(self.computed_key))
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        color = opt.palette.color(
            QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        )
        if computed:
            color.setAlpha(120)
        painter.save()
        painter.setPen(color)
        painter.drawText(
            opt.rect.adjusted(self.PADDING, 0, 0, 0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            (self.HOLLOW if computed else self.STAR) * stars,
        )
        painter.restore()

    def editorEvent(self, event, model, option, index):
        if not self.editable or getattr(event, "button", lambda: None)() != Qt.MouseButton.LeftButton:
            return False
        kind = event.type()
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            # Checked before the view handles the click (and selects the row).
            if self._window_was_in_front(option.widget) and self._row_selected(option.widget, index):
                model.setData(index, self.stars_at(option, index, event.position().x()) * 20,
                              Qt.ItemDataRole.EditRole)
            # A press still selects the row; a quick second click mustn't play the song.
            return kind == QEvent.Type.MouseButtonDblClick
        if kind == QEvent.Type.MouseButtonRelease:
            return True                      # the press already did it; no text editor
        return False


# ---- Sliders that jump to the click --------------------------------------

class JumpSlider(QSlider):
    """A slider that moves straight to where you click (Qt's default only steps
    a bit closer per click). You can keep holding and drag from there. The new
    value is given only when you let go: sliderReleased once the handle was
    held (the usual case, since it is under the mouse after the jump), else
    clicked_to."""

    clicked_to = Signal(int)
    _marks: tuple = ()

    def set_marks(self, marks) -> None:
        """Stretches (start, end, in the slider's values) shaded along the
        groove: a podcast episode's sponsor segments."""
        marks = tuple(marks)
        if marks != self._marks:
            self._marks = marks
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._marks or self.maximum() <= self.minimum():
            return
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        style = self.style()
        groove = style.subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self)
        handle = style.subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self)
        span = max(1, groove.width() - handle.width())
        left = groove.x() + handle.width() / 2
        total = self.maximum() - self.minimum()
        color = QColor(self.palette().color(QPalette.ColorRole.Highlight))
        color.setAlpha(110)
        height = max(4, groove.height() // 2 + 2)
        top = groove.center().y() - height / 2 + 1
        painter = QPainter(self)
        for start, end in self._marks:
            x0 = left + span * (max(start, self.minimum()) - self.minimum()) / total
            x1 = left + span * (min(end, self.maximum()) - self.minimum()) / total
            if x1 > x0:
                painter.fillRect(QRectF(x0, top, max(2.0, x1 - x0), height), color)
        painter.end()

    def mouseReleaseEvent(self, event):
        held = self.isSliderDown()
        clicked = self._clicked and event.button() == Qt.MouseButton.LeftButton
        self._clicked = False
        super().mouseReleaseEvent(event)
        if clicked and not held:
            self.clicked_to.emit(self.value())

    _clicked = False

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            style = self.style()
            groove = style.subControlRect(
                QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self)
            handle = style.subControlRect(
                QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self)
            span = max(1, groove.width() - handle.width())
            x = int(event.position().x() - groove.x() - handle.width() / 2)
            value = QStyle.sliderValueFromPosition(
                self.minimum(), self.maximum(), max(0, min(span, x)), span, opt.upsideDown)
            self.setValue(value)
            self._clicked = True
        # Let Qt continue, so the handle (now under the mouse) can be dragged.
        super().mousePressEvent(event)


class ScrollingLabel(QWidget):
    """One line of text that scrolls sideways when it doesn't fit (pausing at
    the start of each pass); centered and still when it does."""

    STEP_MS = 30          # one pixel per step
    PAUSE_MS = 2000       # rest at the start before scrolling again
    GAP = 40              # space between the end of the text and its next pass

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._text = text
        self._offset = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:
        if text == self._text:
            return
        self._text = text
        self.setToolTip(text)
        self._restart()

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self._text),
                     self.fontMetrics().height() + 2)

    def minimumSizeHint(self) -> QSize:
        return QSize(10, self.fontMetrics().height() + 2)

    def _overflows(self) -> bool:
        return self.fontMetrics().horizontalAdvance(self._text) > self.width()

    def _restart(self) -> None:
        self._offset = 0
        self._timer.stop()
        if self._overflows() and self.isVisible():
            self._timer.start(self.PAUSE_MS)
        self.update()

    def _step(self) -> None:
        if not self._overflows():
            self._restart()
            return
        self._timer.setInterval(self.STEP_MS)
        self._offset += 1
        if self._offset >= self.fontMetrics().horizontalAdvance(self._text) + self.GAP:
            self._offset = 0                     # back at the start: rest a moment
            self._timer.setInterval(self.PAUSE_MS)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._restart()

    def showEvent(self, event):
        super().showEvent(event)
        self._restart()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self.updateGeometry()
            self._restart()

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter
        painter = QPainter(self)
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        rect = self.rect()
        if not self._overflows():
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._text)
            return
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        width = self.fontMetrics().horizontalAdvance(self._text)
        for x in (-self._offset, width + self.GAP - self._offset):
            painter.drawText(rect.adjusted(x, 0, x + width, 0), flags, self._text)


# ---- Sidebar ---------------------------------------------------------------

SOURCE_MUSIC = ("library", "music")
SOURCE_MOVIES = ("library", "movie")
SOURCE_TV_SHOWS = ("library", "tvshow")
SOURCE_PODCASTS = ("library", "podcast")
SOURCE_AUDIOBOOKS = ("library", "audiobook")
SOURCE_UP_NEXT = ("queue", "up_next")
SOURCE_RADIO = ("radio", "current")              # PLAYING → Radio
SOURCE_RADIO_LIKES = ("view", "radio_feedback")  # View → Radio Likes & Dislikes (no sidebar item)


def device_icon() -> QIcon:
    """An iPod (a click wheel), in the text color, like the phone's icon."""
    from luxtunes.ui import line_icons, theme
    return line_icons.icon("ipod", theme.current["text"], 16)


def phone_icon() -> QIcon:
    """An Android phone: LuxTunes' own smartphone outline, in the text color.
    (The icon themes' "phone" is a landline on Windows and a phone with keys
    in Mint-Y, so it isn't used.)"""
    from luxtunes.ui import line_icons, theme
    return line_icons.icon("smartphone", theme.current["text"], 16)


def cd_icon() -> QIcon:
    """An audio CD, in the text color, like the phone's icon."""
    from luxtunes.ui import line_icons, theme
    return line_icons.icon("disc", theme.current["text"], 16)


def radio_icon() -> QIcon:
    """PLAYING → Radio Mix: two joined notes inside a circular arrow (a mix of
    songs that keeps going), drawn here in the text color. Not a radio, a
    Wi-Fi signal or sparkles: nothing about it goes online or is "AI"."""
    import math
    from PySide6.QtGui import QBrush, QPainter, QPixmap, QPolygonF
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    color = QApplication.palette().color(QPalette.ColorRole.WindowText)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    # The loop: a circle of radius 26 round the middle, open at the top right
    # (Qt's angles go anticlockwise from 3 o'clock, in 16ths of a degree).
    painter.setPen(QPen(color, 4))
    painter.drawArc(QRectF(6, 6, 52, 52), 20 * 16, -310 * 16)
    # Its arrowhead, pointing clockwise where the loop ends.
    angle = math.radians(-70)
    x, y = 32 + 26 * math.cos(angle), 32 + 26 * math.sin(angle)
    along = (math.cos(angle + math.pi / 2), math.sin(angle + math.pi / 2))
    out = (math.cos(angle), math.sin(angle))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(color))
    painter.drawPolygon(QPolygonF([QPointF(x + along[0] * 8, y + along[1] * 8),
                                   QPointF(x + out[0] * 6, y + out[1] * 6),
                                   QPointF(x - out[0] * 6, y - out[1] * 6)]))
    # Two notes joined by a beam, in the middle of the loop.
    heads = (QPointF(24.5, 40.5), QPointF(40.5, 36.5))
    for head in heads:
        painter.drawEllipse(head, 4.8, 3.6)
    stem = QPen(color, 2.5)
    stem.setCapStyle(Qt.PenCapStyle.FlatCap)
    painter.setPen(stem)
    tops = [QPointF(h.x() + 4.2, h.y() - 16.8) for h in heads]
    for head, top in zip(heads, tops):
        painter.drawLine(QPointF(head.x() + 4.2, head.y()), top)
    beam = QPen(color, 4.2)
    beam.setCapStyle(Qt.PenCapStyle.FlatCap)
    painter.setPen(beam)
    painter.drawLine(tops[0], tops[1])
    painter.end()
    return QIcon(pixmap)


def playlist_icon(p: dict) -> QIcon:
    """The sidebar icon for a playlist, as in the LuxTunes app: a folder, a
    bolt in the accent color (smart) or the playlist icon (QueueMusic)."""
    from luxtunes.ui import line_icons, theme
    if p["is_folder"]:
        return line_icons.icon("folder", theme.current["text"], 16)
    if p["is_smart"]:
        return line_icons.icon("bolt", theme.current["highlight"], 16)
    return line_icons.icon("queue_music", theme.current["text"], 16)


EJECT_WIDTH = 22
# DEVICES → Network Device (Wi-Fi sync's search page): not a device to eject or rename.
NETWORK_PREFIX = "wifi:"
NETWORK_DEVICE = NETWORK_PREFIX + "network"


def draw_sync_arrows(painter, color, cx: float, cy: float, angle: float) -> None:
    """The "syncing" symbol shown instead of eject: a thin ring split into two
    arcs that chase each other clockwise, each ending in an arrowhead that
    points inwards off the ring. Turned by `angle` degrees (it spins)."""
    radius, width, inner, tip_angle, span = 6.0, 1.2, 2.4, 33, 126

    def point(r, degrees):          # Qt's y axis points down, so sine is negated
        a = math.radians(degrees)
        return QPointF(r * math.cos(a), -r * math.sin(a))

    painter.save()
    painter.translate(cx, cy)
    painter.rotate(angle)
    # A fresh pen: the one the painter has may be switched off (Qt.NoPen).
    pen = QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap)
    ring = QRectF(-radius, -radius, 2 * radius, 2 * radius)
    for tail in (126, -54):                          # the two arcs, half a turn apart
        end = tail - span                            # each runs clockwise from its tail
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(ring, int(end * 16), int(span * 16))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([point(radius + width / 2, end),
                                       point(radius - inner, end),
                                       point(radius + 0.1, end - tip_angle)]))
    painter.restore()


INDENT = 10                  # per level, drawn by SidebarDelegate (see Sidebar)


def _inset(option, index):
    """The item's own part of the row: in from the left by its level's indent.
    The tree's indentation is 0, because Qt paints the selection across the
    indent strip on its own (a separate rounded blob left of the highlight);
    indenting here instead leaves that strip blank."""
    depth = 0
    parent = index.parent()
    while parent.isValid():
        depth += 1
        parent = parent.parent()
    opt = QStyleOptionViewItem(option)
    opt.rect = option.rect.adjusted(INDENT * depth, 0, 0, 0)
    return opt


class SidebarDelegate(QStyledItemDelegate):
    """Indents each item (see _inset) and draws the little eject button at the
    right end of a device's row."""

    def updateEditorGeometry(self, editor, option, index):
        super().updateEditorGeometry(editor, _inset(option, index), index)

    def paint(self, painter, option, index):
        option = _inset(option, index)
        source = index.data(Qt.ItemDataRole.UserRole)
        if not (isinstance(source, tuple) and source and source[0] == "device") \
                or str(source[1]).startswith(NETWORK_PREFIX):  # (nothing to eject)
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        style.drawPrimitive(QStyle.PrimitiveElement.PE_PanelItemViewItem, opt, painter, widget)
        text_opt = QStyleOptionViewItem(opt)
        text_opt.rect = opt.rect.adjusted(0, 0, -EJECT_WIDTH, 0)       # leave room for the button
        text_opt.state &= ~QStyle.StateFlag.State_Selected
        text_opt.backgroundBrush = Qt.BrushStyle.NoBrush
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        text_opt.palette.setColor(QPalette.ColorRole.Text, opt.palette.color(
            QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text))
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, text_opt, painter, widget)
        # The eject symbol: a triangle over a bar.
        painter.save()
        try:
            painter.setRenderHint(painter.RenderHint.Antialiasing)
            color = opt.palette.color(QPalette.ColorRole.HighlightedText if selected
                                       else QPalette.ColorRole.Text)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            cx = opt.rect.right() - EJECT_WIDTH // 2
            cy = opt.rect.center().y()
            sidebar = self.parent()
            if sidebar is not None and sidebar.is_busy(source[1]):
                draw_sync_arrows(painter, color, cx, cy, sidebar.spin_angle)
                return
            painter.drawPolygon(QPolygonF([QPointF(cx - 5, cy + 1), QPointF(cx + 5, cy + 1),
                                           QPointF(cx, cy - 5)]))
            painter.drawRect(QRectF(cx - 5, cy + 3, 10, 2))
        finally:
            painter.restore()


PLAYLIST_MIME = "application/x-luxtunes-playlist-id"   # a playlist dragged in the sidebar
IS_FOLDER_ROLE = Qt.ItemDataRole.UserRole + 1
SECTION_ROLE = Qt.ItemDataRole.UserRole + 2         # a heading's title, if it folds
FOLDING_SECTIONS = ("SMART PLAYLISTS", "PLAYLISTS", "RADIO MIXES")


class _HeadingRow(QWidget):
    """What lies over a heading with buttons: a click beside the buttons is a
    click on the heading."""

    def __init__(self, clicked, parent=None):
        super().__init__(parent)
        self._clicked = clicked

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._clicked()
            return
        super().mousePressEvent(event)


DRAG_SCROLL_EDGE = 40       # px from the top or bottom where a drag scrolls the sidebar
DRAG_SCROLL_FASTEST = 18    # px per tick right at the edge
DRAG_SCROLL_MS = 30


class Sidebar(QTreeWidget):
    """LIBRARY / PLAYING / DEVICES (hidden: tabs and buttons choose them), then
    SMART PLAYLISTS / PLAYLISTS / RADIO MIXES. Emits the chosen source: ("library", "music"), ("library", "movie"), ("queue", "up_next"),
    ("radio", "current"), ("device", <key>), ("radio_mix", <id>) (a saved
    Radio Mix: choosing one starts it) or ("playlist", <id>)."""

    source_selected = Signal(object)
    tracks_dropped = Signal(object, list)   # target source, track ids
    playlist_renamed = Signal(int, str)     # playlist id, new name
    mix_renamed = Signal(int, str)          # saved Radio Mix id, new name (as typed)
    menu_requested = Signal(object, object)  # source, global position (right-click)
    delete_requested = Signal(object)       # source (Delete key)
    device_renamed = Signal(str, str)       # device key, new name
    eject_requested = Signal(str)           # device key (the eject button next to an iPod)
    new_playlist_requested = Signal()       # the + beside PLAYLISTS
    new_smart_playlist_requested = Signal()  # the bolt beside SMART PLAYLISTS
    new_folder_requested = Signal()          # the folder beside PLAYLISTS
    playlist_moved = Signal(int, object)     # playlist id, folder id (None: the top level)
    folders_folded = Signal()                # a folder was folded shut or opened (remembered)
    sections_folded = Signal()               # a heading was folded shut or opened (remembered)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        # Songs dragged from the song list can be dropped on normal playlists,
        # Up Next and the Library sections. Only those items carry the "drop
        # enabled" flag.
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setDropIndicatorShown(True)
        self.invisibleRootItem().setFlags(Qt.ItemFlag.ItemIsEnabled)
        # Rename your own playlists by double-clicking them, pressing F2, or
        # clicking one that is already selected (only those items are editable).
        self.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.SelectedClicked)
        self.itemChanged.connect(self._on_item_changed)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setIndentation(0)              # SidebarDelegate indents (and keeps the indent blank)
        self.setIconSize(QSize(16, 16))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.itemSelectionChanged.connect(self._on_selection)
        self._section_color = None
        self._up_next_item: QTreeWidgetItem | None = None
        self.setItemDelegate(SidebarDelegate(self))
        self.setMouseTracking(True)
        self.show_icons = True                   # Preferences → General → Show source icons
        self.syncing_key: str | None = None      # the iPod syncing now (spinning arrows)
        self.busy_keys: set[str] = set()         # e.g. a CD importing (spinning arrows too)
        self.spin_angle = 0.0
        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(50)
        self._spin_timer.timeout.connect(self._spin)
        # Dragging a playlist (or folder) onto a folder puts it in there; onto
        # PLAYLISTS (or a playlist not in a folder) takes it out again.
        self._press_item: QTreeWidgetItem | None = None
        self._press_pos = None
        self._drop_target: QTreeWidgetItem | None = None
        self._playlists_section: QTreeWidgetItem | None = None
        self._smart_section: QTreeWidgetItem | None = None
        # Folders folded shut by a click on their icon (playlist ids), kept when
        # the list is rebuilt, and remembered by the main window for next time.
        self.collapsed_folders: set[int] = set()
        # Headings (SMART PLAYLISTS, PLAYLISTS, RADIO MIXES) folded shut by a
        # click on them, by title, remembered the same way.
        self.collapsed_sections: set[str] = set()
        self._folder_press: QTreeWidgetItem | None = None     # pressed, not yet let go
        self._folder_clicked: QTreeWidgetItem | None = None   # the folder last clicked
        self._folder_clicked_at = 0.0
        # Dragging songs or a playlist and holding it near the top or bottom
        # scrolls the list, faster the nearer the edge (_drag_scroll). Qt's own
        # scrolling while dragging is turned off: it needs the pointer within a
        # few pixels of the edge, and never runs for a playlist dragged here.
        self.setAutoScrollMargin(0)
        self._drag_pos = None                    # where the drag is (viewport), or None
        self._drag_scroll_timer = QTimer(self)
        self._drag_scroll_timer.setInterval(DRAG_SCROLL_MS)
        self._drag_scroll_timer.timeout.connect(self._drag_scroll)

    def populate(self, playlists: list[dict], has_movies: bool, section_color, queue_length=0,
                 devices: list[tuple[str, str]] = (), has_tv_shows: bool = False,
                 has_podcasts: bool = False, has_audiobooks: bool = False,
                 radio_mixes: list[dict] = ()):
        self.blockSignals(True)
        self.clear()
        self._folder_press = self._folder_clicked = None      # (those items are gone)
        self._section_color = section_color

        section = self._section("LIBRARY")
        # The Library's sections are the tabs at the top of the window. Their
        # entries stay here, hidden, so choosing a tab selects them.
        section.setHidden(True)
        # Songs dropped on a section move there (those already in it stay as they are).
        # Their icons are the tabs' (View Options shows the one chosen).
        from luxtunes.ui import line_icons, theme
        tab_icon = lambda shape: line_icons.icon(shape, theme.current["text"], 16)
        self._item(section, "Music", SOURCE_MUSIC, tab_icon("music"), droppable=True)
        if has_movies:
            self._item(section, "Movies", SOURCE_MOVIES, tab_icon("movie"), droppable=True)
        if has_tv_shows:
            self._item(section, "TV Shows", SOURCE_TV_SHOWS, tab_icon("tv_filled"), droppable=True)
        if has_podcasts:
            self._item(section, "Podcasts", SOURCE_PODCASTS, tab_icon("mic"), droppable=True)
        if has_audiobooks:
            self._item(section, "Audiobooks", SOURCE_AUDIOBOOKS, tab_icon("audiobooks"),
                       droppable=True)

        # Up Next and Radio Mix are buttons at the bottom right, and the
        # devices are in Devices at the top: their entries stay here, hidden,
        # so choosing them selects these.
        section = self._section("PLAYING")
        section.setHidden(True)
        self._up_next_item = self._item(
            section, "Up Next", SOURCE_UP_NEXT,
            line_icons.icon("queue_music", theme.current["text"], 16),
            droppable=True)
        self.set_queue_length(queue_length)
        self._item(section, "Radio Mix", SOURCE_RADIO, radio_icon())

        if devices:     # iPods and phones and audio CDs: (key, name)
            section = self._section("DEVICES")
            section.setHidden(True)
            for key, name in devices:
                is_cd = key.startswith("cd:")
                network = key.startswith(NETWORK_PREFIX)
                icon = cd_icon() if is_cd else \
                    phone_icon() if key.startswith("android:") or network else device_icon()
                self._item(section, name, ("device", key), icon,
                           editable=not (is_cd or network))

        # SMART PLAYLISTS (smart playlists not in a folder), then PLAYLISTS (the
        # rest, and every folder with what is in it), then RADIO MIXES.
        smart_section = self._section("SMART PLAYLISTS")
        self._smart_section = smart_section
        self._add_header_buttons(smart_section, (
            ("bolt", "New Smart Playlist…", self.new_smart_playlist_requested),))
        section = self._section("PLAYLISTS")
        self._playlists_section = section
        self._add_header_buttons(section, (
            ("plus", "New Playlist", self.new_playlist_requested),
            ("folder_plus", "New Playlist Folder", self.new_folder_requested)))
        shown = [p for p in playlists
                 if p["distinguished_kind"] not in library.LIBRARY_SECTION_KINDS
                 and p["distinguished_kind"] not in library.UNSUPPORTED_KINDS]
        folder_ids = {p["persistent_id"] for p in shown if p["is_folder"]}
        # Folders first, each once the folder it is in has its place (a folder
        # in a folder that is not there goes to the top level).
        folders = [p for p in shown if p["is_folder"]]
        placed: set[str] = set()
        ordered = []
        while folders:
            ready = [p for p in folders if p["parent_persistent_id"] not in folder_ids
                     or p["parent_persistent_id"] in placed]
            if not ready:                            # (a loop of folders: the top level)
                ready = folders[:1]
            for p in ready:
                placed.add(p["persistent_id"])
                ordered.append(p)
            folders = [p for p in folders if p["persistent_id"] not in placed]
        by_persistent_id = {}
        for p in ordered + [p for p in shown if not p["is_folder"]]:
            parent = by_persistent_id.get(p["parent_persistent_id"])
            if parent is None:
                parent = smart_section if p["is_smart"] and not p["is_folder"] else section
            mine = library.is_user_playlist(p)
            renamable = mine or bool(p["is_folder"]) or bool(p["is_smart"] and not p["distinguished_kind"])
            item = self._item(parent, p["name"], ("playlist", p["id"]), playlist_icon(p),
                              droppable=mine, editable=renamable)
            item.setData(0, IS_FOLDER_ROLE, bool(p["is_folder"]))
            if p["is_folder"]:              # opened, folded and renamed, never chosen
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            by_persistent_id[p["persistent_id"]] = item

        if radio_mixes:     # saved Radio Mixes: {"id", "name", "seed"} (seed None: song gone)
            from luxtunes.core.radio import shown_name
            section = self._section("RADIO MIXES")
            for mix in radio_mixes:
                item = self._item(section, shown_name(mix["name"]), ("radio_mix", mix["id"]),
                                  radio_icon())
                if mix.get("seed") is None:
                    item.setForeground(0, self.palette().color(
                        QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text))
                    item.setToolTip(0, "Its song is no longer in the library")

        if not self.show_icons:
            stack = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
            while stack:
                item = stack.pop()
                item.setIcon(0, QIcon())
                stack.extend(item.child(i) for i in range(item.childCount()))
        # Everything open, except the folders you folded shut. (Each item on its
        # own: expandAll() can open them all again after a folder was shut.)
        stack = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item.childCount():
                source = item.data(0, Qt.ItemDataRole.UserRole)
                folded = bool(item.data(0, IS_FOLDER_ROLE)) and source[1] in self.collapsed_folders
                folded = folded or item.data(0, SECTION_ROLE) in self.collapsed_sections
                item.setExpanded(not folded)
            self._show_section_state(item)
            stack.extend(item.child(i) for i in range(item.childCount()))
        self.blockSignals(False)

    def _add_header_buttons(self, section: QTreeWidgetItem, buttons):
        """Buttons at the right of a heading: (shape, tip, signal) each. The bolt
        (New Smart Playlist) is in the accent, as smart playlists are."""
        from luxtunes.ui import line_icons, theme
        holder = _HeadingRow(lambda: self.toggle_section(section))
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 4, 0)
        row.setSpacing(2)
        row.addStretch(1)
        color = theme.current["text"]
        for shape, tip, signal in buttons:
            button = QToolButton()
            button.setObjectName("sidebarHeaderButton")
            button.setIcon(line_icons.icon(
                shape, theme.current["highlight"] if shape == "bolt" else color, 14))
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.setAutoRaise(True)
            button.setFixedSize(22, 20)
            button.clicked.connect(signal.emit)
            row.addWidget(button)
        self.setItemWidget(section, 0, holder)

    def set_queue_length(self, length: int):
        if self._up_next_item is not None:
            self._up_next_item.setText(0, f"Up Next ({length})" if length else "Up Next")

    def _section(self, title: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem(self, [title])
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)  # not selectable
        if title in FOLDING_SECTIONS:
            item.setData(0, SECTION_ROLE, title)
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(max(6.0, font.pointSizeF() - 1))
        item.setFont(0, font)
        if self._section_color is not None:
            item.setForeground(0, self._section_color)
        return item

    @staticmethod
    def _item(parent, text, source, icon, droppable=False, editable=False) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [text])
        item.setData(0, Qt.ItemDataRole.UserRole, source)
        item.setIcon(0, icon)
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if droppable:
            flags |= Qt.ItemFlag.ItemIsDropEnabled
        if editable:
            flags |= Qt.ItemFlag.ItemIsEditable
        item.setFlags(flags)
        return item

    # ---- Moving playlists into and out of folders ----------------------------

    def _playlist_target(self, pos):
        """Where a playlist dropped at pos goes: (True, folder item) for a folder,
        (True, None) for the top level, (False, None) for nowhere."""
        item = self.itemAt(pos)
        if item is None:                              # below the last playlist
            return True, None
        if item is self._playlists_section or item is self._smart_section:
            return True, None
        source = item.data(0, Qt.ItemDataRole.UserRole)
        if not source or source[0] != "playlist":
            return False, None
        if item.data(0, IS_FOLDER_ROLE):
            return True, item
        parent = item.parent()                        # beside a playlist: into its folder
        if parent is not None and parent.data(0, IS_FOLDER_ROLE):
            return True, parent
        return True, None

    def _set_drop_target(self, item):
        if item is not self._drop_target:
            self._drop_target = item
            self.viewport().update()

    def dragEnterEvent(self, event):
        self._follow_drag(event.position().toPoint())
        if event.mimeData().hasFormat(PLAYLIST_MIME):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def _follow_drag(self, pos) -> None:
        """Near the top or bottom edge: keep scrolling while the drag stays there."""
        self._drag_pos = pos
        if self._drag_speed(pos):
            if not self._drag_scroll_timer.isActive():
                self._drag_scroll_timer.start()
        else:
            self._drag_scroll_timer.stop()

    def _drag_speed(self, pos) -> int:
        """Pixels to scroll each tick: up (negative) or down, 0 away from the edges."""
        height = self.viewport().height()
        edge = min(DRAG_SCROLL_EDGE, height // 4)
        if edge <= 0:
            return 0
        if pos.y() < edge:
            nearness = (edge - max(pos.y(), 0)) / edge
            return -max(2, round(nearness * DRAG_SCROLL_FASTEST))
        if pos.y() > height - edge:
            nearness = (pos.y() - (height - edge)) / edge
            return max(2, round(min(nearness, 1.0) * DRAG_SCROLL_FASTEST))
        return 0

    def _drag_scroll(self) -> None:
        if self._drag_pos is None:
            self._drag_scroll_timer.stop()
            return
        speed = self._drag_speed(self._drag_pos)
        bar = self.verticalScrollBar()
        before = bar.value()
        bar.setValue(before + speed)
        if not speed or bar.value() == before:          # away from the edge, or at the end
            self._drag_scroll_timer.stop()
            return
        if self._drop_target is not None:               # a playlist: the folder under it now
            ok, folder = self._playlist_target(self._drag_pos)
            self._set_drop_target(folder if ok else None)
        self.viewport().update()

    def _stop_drag_scroll(self) -> None:
        self._drag_pos = None
        self._drag_scroll_timer.stop()

    def dragMoveEvent(self, event):
        self._follow_drag(event.position().toPoint())
        if event.mimeData().hasFormat(PLAYLIST_MIME):
            ok, folder = self._playlist_target(event.position().toPoint())
            self._set_drop_target(folder if ok else None)
            if ok:
                event.acceptProposedAction()
            else:
                event.ignore()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event):
        self._stop_drag_scroll()
        self._set_drop_target(None)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._stop_drag_scroll()
        data = event.mimeData()
        if data.hasFormat(PLAYLIST_MIME):
            self._set_drop_target(None)
            ok, folder = self._playlist_target(event.position().toPoint())
            if ok:
                playlist_id = int(bytes(data.data(PLAYLIST_MIME)).decode())
                folder_id = folder.data(0, Qt.ItemDataRole.UserRole)[1] if folder else None
                event.acceptProposedAction()
                # After the drag has ended: moving rebuilds this list.
                QTimer.singleShot(0, lambda: self.playlist_moved.emit(playlist_id, folder_id))
            else:
                event.ignore()
            return
        super().dropEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_target is not None:            # the folder a playlist would go into
            rect = self.visualItemRect(self._drop_target).adjusted(2, 1, -2, -1)
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(self.palette().color(QPalette.ColorRole.Highlight), 2))
            painter.setBrush(QColor(0, 0, 0, 0))
            painter.drawRoundedRect(QRectF(rect), 4, 4)
            painter.end()

    def _start_playlist_drag(self, item):
        source = item.data(0, Qt.ItemDataRole.UserRole)
        data = QMimeData()
        data.setData(PLAYLIST_MIME, str(source[1]).encode())
        drag = QDrag(self)
        drag.setMimeData(data)
        icon = item.icon(0)
        if not icon.isNull():
            drag.setPixmap(icon.pixmap(16, 16))
        drag.exec(Qt.DropAction.MoveAction)
        self._stop_drag_scroll()
        self._set_drop_target(None)

    # ---- Receiving dropped songs -------------------------------------------

    def mimeTypes(self):
        return [TRACK_IDS_MIME]

    def supportedDropActions(self):
        return Qt.DropAction.CopyAction

    def dropMimeData(self, parent, index, data, action):
        ids = track_ids_from_mime(data)
        if parent is None or not ids:
            return False
        source = parent.data(0, Qt.ItemDataRole.UserRole)
        if source is None:
            return False
        self.tracks_dropped.emit(source, ids)
        return True

    def _on_context_menu(self, pos):
        item = self.itemAt(pos)
        source = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if source is not None:
            # (A folder is never chosen as a screen, and choosing a saved Radio
            # Mix starts it.)
            if not item.data(0, IS_FOLDER_ROLE) and source[0] != "radio_mix":
                self.setCurrentItem(item)
            self.menu_requested.emit(source, self.viewport().mapToGlobal(pos))

    def set_syncing(self, key: str | None):
        """Show spinning arrows instead of eject for the iPod that's syncing."""
        self.syncing_key = key
        self._update_spinning()

    def set_busy(self, key: str, busy: bool):
        """Spinning arrows instead of eject for another device (a CD importing)."""
        if busy:
            self.busy_keys.add(key)
        else:
            self.busy_keys.discard(key)
        self._update_spinning()

    def is_busy(self, key) -> bool:
        return key == self.syncing_key or key in self.busy_keys

    def _update_spinning(self):
        if self.syncing_key is None and not self.busy_keys:
            self._spin_timer.stop()
        else:
            self._spin_timer.start()
        self.viewport().update()

    def _spin(self):
        self.spin_angle = (self.spin_angle + 6) % 360    # one slow turn every 3 seconds, clockwise
        self.viewport().update()

    def _eject_hit(self, pos):
        """The iPod whose eject button is under `pos`, if any."""
        item = self.itemAt(pos)
        source = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if source and source[0] == "device" and pos.x() >= self.viewport().width() - EJECT_WIDTH \
                and not str(source[1]).startswith(NETWORK_PREFIX):
            return source[1]
        return None

    def _folder_icon_hit(self, pos) -> QTreeWidgetItem | None:
        """The folder whose icon is under pos (a click there folds it open or shut)."""
        item = self.itemAt(pos)
        if item is None or not item.data(0, IS_FOLDER_ROLE):
            return None
        depth, parent = 0, item.parent()
        while parent is not None:
            depth, parent = depth + 1, parent.parent()
        left = self.visualItemRect(item).left() + INDENT * depth
        return item if left <= pos.x() < left + self.iconSize().width() + 8 else None

    def _show_section_state(self, item: QTreeWidgetItem):
        """A heading that folds: ▸ after its title while folded shut, and a tip."""
        title = item.data(0, SECTION_ROLE)
        if not title:
            return
        folded = title in self.collapsed_sections
        item.setText(0, f"{title} ▸" if folded else title)
        item.setToolTip(0, f"Click to show the {title.lower()}" if folded
                        else f"Click to hide the {title.lower()}")

    def toggle_section(self, item: QTreeWidgetItem, opened: bool | None = None):
        """Fold a heading shut (its list hidden), or open it again (opened: which)."""
        title = item.data(0, SECTION_ROLE)
        if not title:
            return
        expanded = (title in self.collapsed_sections) if opened is None else opened
        if expanded == (title not in self.collapsed_sections) and opened is not None:
            return                                   # (as it is already)
        item.setExpanded(expanded)
        if expanded:
            self.collapsed_sections.discard(title)
        else:
            self.collapsed_sections.add(title)
        self._show_section_state(item)
        self.sections_folded.emit()

    def _open_above(self, item: QTreeWidgetItem) -> bool:
        """Open the folders and the heading an item is inside. True if any was shut."""
        opened = False
        parent = item.parent()
        while parent is not None:
            if parent.data(0, IS_FOLDER_ROLE) and not parent.isExpanded():
                self.toggle_folder(parent)
                opened = True
            elif parent.data(0, SECTION_ROLE) in self.collapsed_sections:
                self.toggle_section(parent, opened=True)
                opened = True
            parent = parent.parent()
        return opened

    def toggle_folder(self, item: QTreeWidgetItem):
        """Fold a playlist folder shut (its playlists hidden), or open again."""
        source = item.data(0, Qt.ItemDataRole.UserRole)
        expanded = not item.isExpanded()
        item.setExpanded(expanded)
        if expanded:
            self.collapsed_folders.discard(source[1])
        else:
            self.collapsed_folders.add(source[1])
        self.folders_folded.emit()

    # A folder is never a screen of its own: clicking it opens or folds it,
    # and clicking its name again (after a moment) renames it. Its icon always
    # opens or folds it. It can still be dragged into another folder.

    def _folder_at(self, pos) -> QTreeWidgetItem | None:
        item = self.itemAt(pos)
        return item if item is not None and item.data(0, IS_FOLDER_ROLE) else None

    def mouseDoubleClickEvent(self, event):
        if self._folder_at(event.position().toPoint()) is not None \
                and event.button() == Qt.MouseButton.LeftButton:
            return                                # (a quick second click: no rename, no screen)
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        heading = self.itemAt(pos)
        if heading is not None and heading.data(0, SECTION_ROLE) \
                and event.button() == Qt.MouseButton.LeftButton:
            self.toggle_section(heading)             # a heading: fold its list or open it
            return
        folder = self._folder_icon_hit(pos)
        if folder is not None and event.button() == Qt.MouseButton.LeftButton:
            self.toggle_folder(folder)
            self._folder_clicked = None
            return
        folder = self._folder_at(pos)
        if folder is not None and event.button() == Qt.MouseButton.LeftButton:
            # Acted on when the button comes up (unless the folder is dragged).
            self._press_item, self._press_pos = folder, pos
            self._folder_press = folder
            return
        self._folder_clicked = None
        key = self._eject_hit(event.position().toPoint())
        if key is not None and event.button() == Qt.MouseButton.LeftButton:
            if not self.is_busy(key):                # no ejecting mid-sync / mid-import
                self.eject_requested.emit(key)
            return
        self._press_item, self._press_pos = None, None
        if event.button() == Qt.MouseButton.LeftButton:
            item = self.itemAt(event.position().toPoint())
            source = item.data(0, Qt.ItemDataRole.UserRole) if item else None
            if source and source[0] == "playlist":    # may be dragged into a folder
                self._press_item, self._press_pos = item, event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        folder, self._folder_press = self._folder_press, None
        self._press_item, self._press_pos = None, None
        if folder is not None:
            if self._folder_at(event.position().toPoint()) is folder:
                now = time.monotonic()
                if folder is self._folder_clicked and \
                        now - self._folder_clicked_at > QApplication.doubleClickInterval() / 1000:
                    self._folder_clicked = None   # its name clicked again: rename it
                    self.editItem(folder, 0)
                else:
                    self.toggle_folder(folder)
                    self._folder_clicked, self._folder_clicked_at = folder, now
            return
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_item is not None and event.buttons() & Qt.MouseButton.LeftButton \
                and self.state() != QAbstractItemView.State.EditingState \
                and (event.position().toPoint() - self._press_pos).manhattanLength() \
                >= QApplication.startDragDistance():
            item, self._press_item = self._press_item, None
            self._folder_press = None                 # dragged, not clicked
            self._start_playlist_drag(item)
            return
        hit = self._eject_hit(event.position().toPoint())
        tip = ""
        if hit:
            tip = ("Importing…" if hit.startswith("cd:") else "Syncing…") if self.is_busy(hit) else "Eject"
        self.viewport().setToolTip(tip)
        super().mouseMoveEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.state() != \
                QAbstractItemView.State.EditingState:
            item = self.currentItem()
            source = item.data(0, Qt.ItemDataRole.UserRole) if item else None
            if source is not None:
                self.delete_requested.emit(source)
                return
        super().keyPressEvent(event)

    def _item_for(self, source) -> QTreeWidgetItem | None:
        stack = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        while stack:
            item = stack.pop(0)
            if item.data(0, Qt.ItemDataRole.UserRole) == source:
                return item
            stack.extend(item.child(i) for i in range(item.childCount()))
        return None

    def reveal_source(self, source) -> bool:
        """Open the folders a playlist is inside, and scroll to it. True if a
        folder had to be opened."""
        item = self._item_for(source)
        if item is None:
            return False
        opened = self._open_above(item)
        self.scrollToItem(item)
        return opened

    def flash_source(self, source, times: int = 3, interval_ms: int = 110):
        """Blink a playlist's highlight a few times, ending chosen (as Ctrl+L
        blinks the song), without showing it again each time."""
        def step(on: bool):
            item = self._item_for(source)
            if item is None:
                return
            self.blockSignals(True)
            item.setSelected(on)
            self.blockSignals(False)
            self.viewport().update()
        for n, on in enumerate([False, True] * times):
            QTimer.singleShot(interval_ms * n, lambda on=on: step(on))

    def rename_source(self, source):
        """Open the in-place name editor with the whole name selected (new
        playlists), scrolled into view (and its folders opened) first. A saved
        Radio Mix is edited without choosing it (that would start it)."""
        if source and source[0] == "radio_mix":
            item = self._item_for(source)
            if item is not None:
                self._open_above(item)
                self.blockSignals(True)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
                self.blockSignals(False)
                self.scrollToItem(item)
                self.editItem(item, 0)
            return
        if self.select_source(source):
            item = self.currentItem()
            self._open_above(item)                   # inside a folder or heading folded shut
            self.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)
            self.editItem(item, 0)

    def _on_item_changed(self, item, column):
        source = item.data(0, Qt.ItemDataRole.UserRole)
        if source and source[0] == "playlist" and item.flags() & Qt.ItemFlag.ItemIsEditable:
            self.playlist_renamed.emit(source[1], item.text(0))
        elif source and source[0] == "radio_mix" and item.flags() & Qt.ItemFlag.ItemIsEditable:
            self.mix_renamed.emit(source[1], item.text(0))
        elif source and source[0] == "device":
            self.device_renamed.emit(source[1], item.text(0))

    def select_source(self, source) -> bool:
        iterator_stack = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        while iterator_stack:
            item = iterator_stack.pop(0)
            if item.data(0, Qt.ItemDataRole.UserRole) == source:
                # Choosing an item scrolls to it, and Qt opens every folder
                # above it to do that: a folder you folded shut would open
                # whenever the list is rebuilt with a playlist in it chosen.
                parent, folded = item.parent(), False
                while parent is not None:
                    folded = folded or not parent.isExpanded()
                    parent = parent.parent()
                scroll = self.hasAutoScroll()
                if folded:
                    self.setAutoScroll(False)
                self.setCurrentItem(item)
                self.setAutoScroll(scroll)
                return True
            iterator_stack.extend(item.child(i) for i in range(item.childCount()))
        return False

    def _on_selection(self):
        items = self.selectedItems()
        if items:
            source = items[0].data(0, Qt.ItemDataRole.UserRole)
            if source is not None:
                self.source_selected.emit(source)


# ---- Album art -------------------------------------------------------------

class ArtworkPane(QWidget):
    """The square album art box in the bottom-left. Its size follows the
    sidebar's width. It shows whatever happened last: a song starting, or
    you clicking one."""

    image_clicked = Signal()
    view_requested = Signal()          # right-click → View Full Size Album Art
    shrink_clicked = Signal()          # the arrow in its corner: back to the thumbnail

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QLabel()
        self.image.setObjectName("artImage")
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.image.setCursor(Qt.CursorShape.PointingHandCursor)
        self.image.setToolTip("Click to open the artwork viewer")
        self.image.installEventFilter(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.image)
        # Shows in the picture's top-right corner while the pointer is over it.
        self.shrink_button = QToolButton(self)
        self.shrink_button.setObjectName("artCornerButton")
        self.shrink_button.setToolTip("Show the album art smaller")
        self.shrink_button.setAccessibleName("Show the album art smaller")
        self.shrink_button.setFixedSize(24, 24)
        self.shrink_button.setIconSize(QSize(14, 14))
        self.shrink_button.clicked.connect(self.shrink_clicked)
        self.shrink_button.hide()
        self._pixmap: QPixmap | None = None
        self._placeholder = "No Artwork"
        self.data: bytes | None = None    # the picture as it is in the file (full size)
        self.caption = ""                 # "Album — Artist", for the viewer's title

    def eventFilter(self, obj, event):
        if obj is self.image and event.type() == QEvent.Type.ContextMenu:
            menu = QMenu(self)
            view = menu.addAction("View Full Size Album Art", self.view_requested.emit)
            view.setEnabled(self._pixmap is not None)
            menu.exec(event.globalPos())
            return True
        if event.type() == QEvent.Type.MouseButtonRelease:
            if getattr(event, "button", lambda: None)() == Qt.MouseButton.RightButton:
                return True
            if obj is self.image:
                self.image_clicked.emit()
                return True
        return super().eventFilter(obj, event)

    def picture(self) -> QPixmap | None:
        """The art at full size (for the media bar's thumbnail), or None."""
        return self._pixmap

    def set_image(self, data: bytes | None, placeholder: str = "No Artwork", caption: str = ""):
        pixmap = QPixmap()
        self._pixmap = pixmap if data and pixmap.loadFromData(data) else None
        self.data = data if self._pixmap is not None else None
        self.caption = caption
        self._placeholder = placeholder
        self._rescale()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale()
        self._place_shrink()

    def _place_shrink(self):
        self.shrink_button.move(self.width() - self.shrink_button.width() - 4, 4)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._place_shrink()
        self.shrink_button.show()
        self.shrink_button.raise_()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.shrink_button.hide()

    def screen_limit(self) -> int:
        """A quarter of the screen's width (and at most half its height).
        The sidebar is never allowed to be wider than this either."""
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry()
        return min(area.width() // 4, area.height() // 2)

    def max_side(self) -> int:
        """The largest the art box may get: screen_limit(), and never larger
        than the picture itself."""
        limit = self.screen_limit()
        if self._pixmap is not None:
            limit = min(limit, max(self._pixmap.width(), self._pixmap.height()))
        return max(64, limit)

    def showEvent(self, event):
        super().showEvent(event)
        self._rescale()                  # (shown again after the window was minimized)

    def _rescale(self):
        # Square box that follows the sidebar's width, up to max_side().
        side = min(self.width(), self.max_side())
        if side < 16:
            # Not laid out (hidden, or the window minimized): a picture scaled to
            # this would be blank, and stay blank. It is scaled when it shows again.
            return
        if self.image.height() != side:
            self.image.setFixedHeight(side)
        if self._pixmap is None:
            self.image.setPixmap(QPixmap())
            self.image.setText(self._placeholder)
        else:
            self.image.setPixmap(
                self._pixmap.scaled(
                    side, side,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
