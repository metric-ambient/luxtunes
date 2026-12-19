"""Parts of the main window's layout:

  LibraryTab   a library section's tab at the top left (Music, Movies…),
               which also takes songs dropped on it, like the sidebar's
               Library entries (Up Next's button at the bottom right is
               one too);
  DevicesButton  Devices, beside the tabs (only while something is plugged
               in): the Devices screen, with how many on it;
  ArtThumb     the playing (or selected) song's art, small, at the bottom
               left of the media bar; click for the Pop-Out Player,
               right-click for full-size art, and the arrow that shows in its
               corner while the pointer is over it opens the art larger;
  ClickLabel   the playing song's artist and album beside the art: click to
               go to them;
  ArtCorner    keeps the opened album art in the bottom-left corner: over
               the media bar's corner and up into the sidebar, as wide as
               the sidebar, with room kept under the sidebar's list for it;
  TopBarSizer  fits the top bar into the window: in a narrow window the tabs
               and view buttons get narrower (icons only), and the search box
               becomes a button that opens it (SearchPopup);
  MediaBarSizer  narrows the playback buttons' column (and the position bar
               in it) when the window is too narrow for all of the media bar;
  ElidedLabel  the library stats under the volume: cut short with "…" when
               there isn't room (the whole text is in its tooltip);
  Follow       shows a page's buttons in the media bar only while the page is
               shown (an iPod's Sync, a CD's Import CD…).
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QLineEdit,
    QMenu,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from luxtunes.ui.track_model import TRACK_IDS_MIME, track_ids_from_mime


def paint_count_badge(button: QToolButton, count: int, swapped: bool = False) -> None:
    """How many (Devices plugged in, songs in Up Next) in a small round badge
    just right of the top of the button's icon: the accent with its text
    color, or the other way round (swapped) on a button drawn in the accent."""
    if not count:
        return
    from luxtunes.ui import theme
    colors = theme.current
    painter = QPainter(button)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    text = str(count) if count < 100 else "99+"
    font = QFont(button.font())
    font.setPixelSize(9)
    font.setBold(True)
    painter.setFont(font)
    width = max(14, painter.fontMetrics().horizontalAdvance(text) + 6)
    icon = button.iconSize().height()
    # The icon is centered across; at the top (with text under it) or in the middle.
    top = 3 if button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextUnderIcon \
        else max(0, (button.height() - icon) // 2 - 5)
    badge = QRectF(button.width() / 2 + 4, top, width, 14)
    fill = QColor(colors.get("highlight", "#0099CC"))
    ink = QColor(colors.get("highlight_text", "#FFFFFF"))
    if swapped:
        fill, ink = ink, fill
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawRoundedRect(badge, 7, 7)
    painter.setPen(ink)
    painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()


class TopBar(QWidget):
    """The top bar. In Material, the chosen library tab (or device) is drawn
    here rather than by the tab: the accent from the tab's top down to the
    accent line along the bar's bottom, curving out into that line at both
    sides, so the tab looks open onto the window below it."""

    RADIUS, FLARE = 6, 6

    def paintEvent(self, event):
        from PySide6.QtGui import QPainterPath
        from PySide6.QtWidgets import QStyle, QStyleOption
        from luxtunes.ui import theme
        option = QStyleOption()
        option.initFrom(self)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, painter, self)
        if theme.current.get("tab_flare"):
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.current["highlight"]))
            bottom = float(self.height())
            r, f = self.RADIUS, self.FLARE
            for tab in self.findChildren(QToolButton, "libraryTab"):
                if not (tab.isChecked() and tab.isVisibleTo(self)):
                    continue
                top_left = tab.mapTo(self, QPoint(0, 0))
                x, y, w = float(top_left.x()), float(top_left.y()), float(tab.width())
                path = QPainterPath()
                path.moveTo(x - f, bottom)
                path.quadTo(x, bottom, x, bottom - f)
                path.lineTo(x, y + r)
                path.quadTo(x, y, x + r, y)
                path.lineTo(x + w - r, y)
                path.quadTo(x + w, y, x + w, y + r)
                path.lineTo(x + w, bottom - f)
                path.quadTo(x + w, bottom, x + w + f, bottom)
                path.closeSubpath()
                painter.drawPath(path)
        painter.end()


class LibraryTab(QToolButton):
    tracks_dropped = Signal(object, list)    # this tab's source, track ids
    items_dropped = Signal(list)             # Home Library items (home_page.py), to copy here

    def __init__(self, source, label: str, parent=None):
        super().__init__(parent)
        self.source = source
        self.setObjectName("libraryTab")
        self.setText(label)
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setCheckable(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setIconSize(QSize(20, 20))
        self.setFixedSize(66, 50)
        self.setAcceptDrops(True)
        self.count = 0                          # shown in a badge (Up Next: songs queued)

    def set_count(self, count: int):
        if count != self.count:
            self.count = count
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        paint_count_badge(self, self.count)

    def dragEnterEvent(self, event):
        from luxtunes.ui.home_page import ITEMS_MIME
        if event.mimeData().hasFormat(TRACK_IDS_MIME) or event.mimeData().hasFormat(ITEMS_MIME):
            event.acceptProposedAction()

    def dropEvent(self, event):
        from luxtunes.ui.home_page import items_from_mime
        items = items_from_mime(event.mimeData())
        if items:
            self.items_dropped.emit(items)
            event.acceptProposedAction()
            return
        ids = track_ids_from_mime(event.mimeData())
        if ids:
            self.tracks_dropped.emit(self.source, ids)
            event.acceptProposedAction()


class DevicesButton(QToolButton):
    """Devices, at the right of the library tabs: a tab for the Devices
    screen (each device plugged in is a button along its header). How many
    there are shows on the icon: in the accent, or, while the tab is chosen
    (and drawn in the accent), the other way round."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("libraryTab")            # looks like the tabs beside it
        self.setText("Devices")
        self.setToolTip("Devices: the iPods, phones, and CDs plugged in")
        self.setAccessibleName("Devices")
        self.setCheckable(True)                     # (checked while a device is on show)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setIconSize(QSize(20, 20))
        self.setFixedSize(66, 50)
        self.count = 0

    def set_count(self, count: int):
        if count != self.count:
            self.count = count
            self.setAccessibleName(f"Devices, {count} plugged in" if count else "Devices")
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        from luxtunes.ui import theme
        checked_style = str(theme.current.get("tab_checked", ""))
        # On the accent box (Material, while chosen): swapped, so it stands out.
        paint_count_badge(self, self.count, self.isChecked() and "background" in checked_style
                          and "transparent" not in checked_style)


class ArtThumb(QLabel):
    clicked = Signal()
    view_requested = Signal()
    resize_clicked = Signal()      # the arrow in its corner: open the art larger

    SIZE = 76                    # the media bar's height: the art fills its corner
    ARROW = 24

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("artThumb")
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to open the Pop-Out Player")
        self.setAccessibleName("Album art: open the Pop-Out Player")
        # Shows in the top-right corner while the pointer is over the art.
        self.resize_button = QToolButton(self)
        self.resize_button.setObjectName("artCornerButton")
        self.resize_button.setToolTip("Show the album art larger")
        self.resize_button.setAccessibleName("Show the album art larger")
        self.resize_button.setFixedSize(self.ARROW, self.ARROW)
        self.resize_button.setIconSize(QSize(14, 14))
        self.resize_button.setCursor(Qt.CursorShape.ArrowCursor)
        self.resize_button.move(self.SIZE - self.ARROW - 3, 3)
        self.resize_button.clicked.connect(self.resize_clicked)
        self.resize_button.hide()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.resize_button.show()
        self.resize_button.raise_()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.resize_button.hide()

    def set_picture(self, pixmap: QPixmap | None):
        if pixmap is None or pixmap.isNull():
            self.setPixmap(QPixmap())
            self.setText("♪")
            return
        ratio = self.devicePixelRatioF()
        scaled = pixmap.scaled(int(self.SIZE * ratio), int(self.SIZE * ratio),
                               Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
        scaled.setDevicePixelRatio(ratio)
        self.setText("")
        self.setPixmap(scaled)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        view = menu.addAction("View Full Size Album Art", self.view_requested.emit)
        view.setEnabled(self.pixmap() is not None and not self.pixmap().isNull())
        menu.exec(event.globalPos())


class ClickLabel(QLabel):
    """One line beside the art (the artist or the album): cut short with "…"
    when there isn't room, and, while it can be clicked, a link that is
    underlined under the pointer."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ""
        self._link = False
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text: str):
        self._full = text or ""
        self.setToolTip(self._full if not self._link else self.toolTip())
        self._fit()

    def text(self) -> str:
        return self._full

    def set_link(self, tip: str | None):
        """tip: what a click does ("Go To Artist"), or None for plain text."""
        self._link = tip is not None
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._link
                       else Qt.CursorShape.ArrowCursor)
        self.setToolTip(f"{tip}: {self._full}" if self._link else self._full)
        self.setAccessibleName(f"{tip}: {self._full}" if self._link else self._full)
        self._underline(False)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 4,
                     super().sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        super().setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight,
                                                      max(0, self.width())))

    def _underline(self, on: bool):
        font = self.font()
        if font.underline() != on:
            font.setUnderline(on)
            self.setFont(font)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._underline(self._link)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._underline(False)

    def mouseReleaseEvent(self, event):
        if self._link and event.button() == Qt.MouseButton.LeftButton \
                and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            return
        super().mouseReleaseEvent(event)


class ArtCorner(QObject):
    """Places the opened art over the window's bottom-left corner whenever
    the window, the sidebar or the media bar change size."""

    def __init__(self, art, central, left_panel, room, media_bar, corner_spacer, margin: int):
        super().__init__(central)
        self.art, self.central, self.left_panel = art, central, left_panel
        self.room, self.media_bar, self.corner_spacer = room, media_bar, corner_spacer
        self.margin = margin
        self.open = False
        self.after_place = None                  # called when the corner's room changes
        self._room_for = None                    # what the room was last worked out for
        for widget in (central, left_panel, media_bar):
            widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide):
            self.place()
        return False

    def set_open(self, open_: bool):
        self.open = open_
        self.place()

    def place(self):
        shown = self.open and self.media_bar.isVisible() and self.left_panel.isVisible()
        if not shown:
            if not self.art.isHidden():
                self.art.hide()
            self.room.setFixedHeight(0)
            self.corner_spacer.setFixedWidth(0)
            self._keep_room()
            return
        width = self.left_panel.width()
        height = min(width, self.art.max_side())
        bar = self.media_bar.geometry()
        self.art.setGeometry(0, bar.bottom() + 1 - height, width, height)
        if self.art.isHidden():
            self.art.show()
        siblings = self.art.parentWidget().children() if self.art.parentWidget() else []
        if siblings and siblings[-1] is not self.art:
            self.art.raise_()                    # (only when something covers it)
        self.room.setFixedHeight(max(0, height - bar.height()))
        # The arrow sits just right of the art.
        self.corner_spacer.setFixedWidth(max(0, width - self.margin))
        self._keep_room()

    def _keep_room(self):
        """The media bar's left part never gets narrower than the art (or
        thumbnail), its arrow and the moon: when the window is narrow the
        playback buttons move right instead of the art covering them.
        Worked out again only when the art's width changed: this runs on every
        step of resizing the window, and working it out makes the whole window
        lay itself out again (resizing stuttered)."""
        corner = self.corner_spacer.parentWidget()
        if corner is None or corner.layout() is None:
            return
        # (what the room depends on: the art's width, and which parts are shown)
        key = (self.corner_spacer.maximumWidth(),
               tuple(child.isHidden() for child in corner.findChildren(QWidget)
                     if child.parentWidget() is corner))
        if key == self._room_for:
            return
        self._room_for = key
        corner.layout().invalidate()
        corner.setMinimumWidth(corner.layout().minimumSize().width())
        if self.after_place is not None:
            self.after_place()


class TopBarSizer(QObject):
    """Keeps the library tabs in the middle of the top bar, with the two sides
    beside them the same width:
      - left: the playlists button, Devices, and the device buttons (or a
        device's sync) in the rest of the room;
      - right: the views and the search.
    When the window is too narrow for the tabs at full size and a side at
    SIDE_MIN, the tabs (and Devices, which matches them) get narrower, down to
    their icons only. On the right the search box shrinks first, then becomes
    a round button that opens it in a small box below (SearchPopup), and then
    the view buttons get narrower, down to their icons only. So every tab,
    view, and the search can still be reached in the narrowest window
    LuxTunes allows."""

    TAB_FULL, TAB_LEAST, TAB_GAP, TAB_HEIGHT = 66, 38, 6, 50
    TAB_TEXT = 62                       # narrower than this: the icon only
    VIEW_FULL, VIEW_LEAST, VIEW_GAP, VIEW_HEIGHT = 54, 34, 2, 46
    VIEW_TEXT = 50
    SEARCH_MAX, SEARCH_MIN, SEARCH_BUTTON, GAP = 240, 130, 34, 10
    SIDE_MIN = 210

    def __init__(self, bar, left, center, right, layout, tabs, views, search, search_button,
                 matching=()):
        """tabs: the library tabs in the middle; matching: buttons sized like
        them elsewhere (Devices)."""
        super().__init__(bar)
        self.bar, self.left, self.center, self.right = bar, left, center, right
        self.layout = layout
        self.tabs, self.views = list(tabs), list(views)
        self.matching = list(matching)
        self.search, self.search_button = search, search_button
        self.compact_search = False
        self._fitted_right = None
        self._fitted = None                      # what fit() last fitted to
        views_full = 4 * self.VIEW_FULL + 3 * self.VIEW_GAP
        self.full = views_full + self.GAP + self.SEARCH_MAX
        self.least_with_box = views_full + self.GAP + self.SEARCH_MIN
        bar.installEventFilter(self)
        search.installEventFilter(self)          # shown or hidden: the button follows

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self.bar and kind == QEvent.Type.Resize:
            self.fit()
        elif obj is self.search and kind in (QEvent.Type.Show, QEvent.Type.Hide,
                                             QEvent.Type.EnabledChange):
            self._follow_search()
        return False

    def _room(self) -> int:
        margins = self.layout.contentsMargins()
        return self.bar.width() - margins.left() - margins.right() - 2 * self.layout.spacing()

    def _shown_tabs(self) -> list:
        return [tab for tab in self.tabs if not tab.isHidden()] or self.tabs

    def tab_width(self) -> int:
        """The tabs' width: full when there is room for them and both sides at
        SIDE_MIN, otherwise what is left in the middle."""
        n = len(self._shown_tabs())
        middle = self._room() - 2 * self.SIDE_MIN
        width = (middle - self.TAB_GAP * (n - 1)) // max(n, 1)
        return max(self.TAB_LEAST, min(self.TAB_FULL, width))

    def side_width(self) -> int:
        n = len(self._shown_tabs())
        middle = n * self.tab_width() + self.TAB_GAP * (n - 1)
        return max(0, (self._room() - middle) // 2)

    def fit(self):
        """Fit the bar to its width (also after a tab is shown or hidden).
        This runs on every step of resizing the window, so it does nothing
        unless the room or the tabs shown changed (each change makes the bar
        lay itself out again, and doing that needlessly made resizing stutter)."""
        width, side = self.tab_width(), self.side_width()
        state = (width, side, tuple(tab.isHidden() for tab in self.tabs))
        if state == self._fitted:
            return
        self._fitted = state
        for widget in (self.left, self.right):
            if widget.width() != side or widget.maximumWidth() != side:
                widget.setFixedWidth(side)
        self._fit_tabs(width)
        self._fit_right(side)

    def _fit_tabs(self, width: int):
        style = (Qt.ToolButtonStyle.ToolButtonTextUnderIcon if width >= self.TAB_TEXT
                 else Qt.ToolButtonStyle.ToolButtonIconOnly)
        for tab in self.tabs + self.matching:
            if tab.width() != width or tab.minimumWidth() != width:
                tab.setFixedSize(width, self.TAB_HEIGHT)
            if tab.toolButtonStyle() != style:
                tab.setToolButtonStyle(style)

    def _fit_right(self, side: int):
        compact = side < self.least_with_box
        if compact != self.compact_search or self._fitted_right is None:
            self._fitted_right = True
            self.compact_search = compact
            if compact:
                # The search box takes no room (it stays in the bar, so the code
                # that shows and hides it is unchanged); a button opens it instead.
                if self.search.hasFocus():
                    self.search.clearFocus()
                self.search.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                self.search.setMinimumWidth(0)
                self.search.setMaximumWidth(0)
            else:
                self.search.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if compact:
            rest = side - 2 * self.GAP - self.SEARCH_BUTTON
        else:
            rest = side - self.GAP - self.SEARCH_MIN
        width = (rest - self.VIEW_GAP * 3) // 4
        width = max(self.VIEW_LEAST, min(self.VIEW_FULL, width))
        style = (Qt.ToolButtonStyle.ToolButtonTextUnderIcon if width >= self.VIEW_TEXT
                 else Qt.ToolButtonStyle.ToolButtonIconOnly)
        for view in self.views:
            if view.width() != width or view.minimumWidth() != width:
                view.setFixedSize(width, self.VIEW_HEIGHT)
            if view.toolButtonStyle() != style:
                view.setToolButtonStyle(style)
        if not compact:
            # Whatever the views leave, up to SEARCH_MAX (a set width: the side
            # may be wider than both need, and the spare room stays at its left).
            views = 4 * width + 3 * self.VIEW_GAP
            search = max(self.SEARCH_MIN, min(self.SEARCH_MAX, side - views - self.GAP))
            if self.search.width() != search or self.search.minimumWidth() != search:
                self.search.setFixedWidth(search)
        self._follow_search()

    def _follow_search(self):
        """The search button: there only in a narrow window, and only while the
        search box is (it is hidden on a device's page)."""
        button = self.search_button
        policy = button.sizePolicy()
        if policy.retainSizeWhenHidden() != self.compact_search:   # (no gap in a wide window)
            policy.setRetainSizeWhenHidden(self.compact_search)
            button.setSizePolicy(policy)
        visible = self.compact_search and not self.search.isHidden()
        if button.isHidden() == visible:
            button.setVisible(visible)
        if button.isEnabled() != self.search.isEnabled():
            button.setEnabled(self.search.isEnabled())
        if not self.compact_search and button.popup is not None:
            button.popup.hide()


class SearchButton(QToolButton):
    """The search, as a round button, in a narrow window (see TopBarSizer):
    click it to search in a small box below it. What is typed there goes into
    the search box itself, so searching works exactly as in a wide window."""

    def __init__(self, search: QLineEdit, menu: QMenu, scope, parent=None):
        """scope: the search box's own magnifier (its menu: All, Artist…)."""
        super().__init__(parent)
        self.setObjectName("searchButton")
        self.setToolTip("Search")
        self.setAccessibleName("Search")
        self.setCheckable(True)                  # (checked: something is searched for)
        self.setFixedSize(TopBarSizer.SEARCH_BUTTON, TopBarSizer.SEARCH_BUTTON)
        self.setIconSize(QSize(16, 16))
        self.search, self.menu, self.scope = search, menu, scope
        self.popup: SearchPopup | None = None
        self.clicked.connect(self.open_popup)
        search.textChanged.connect(lambda text: self.setChecked(bool(text)))

    def open_popup(self):
        self.setChecked(bool(self.search.text()))
        if self.popup is None:
            self.popup = SearchPopup(self.search, self.menu, self.scope, self.window())
        self.popup.open_below(self)


class SearchPopup(QFrame):
    """A small box below the search button with a search field in it (see
    SearchButton). Escape, or a click anywhere else, closes it."""

    WIDTH = 260

    def __init__(self, search: QLineEdit, menu: QMenu, scope, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("searchPopup")
        self.search, self.menu, self.search_scope = search, menu, scope
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self.field = QLineEdit()
        self.field.setObjectName("search")
        self.field.setClearButtonEnabled(True)
        self.field.setFixedHeight(34)
        self.field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.scope = self.field.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
        self.scope.triggered.connect(
            lambda: self.menu.exec(self.field.mapToGlobal(QPoint(0, self.field.height()))))
        layout.addWidget(self.field)
        self.setFixedWidth(self.WIDTH)
        self.field.textChanged.connect(self._typed)

    def _typed(self, text: str):
        if self.search.text() != text:
            self.search.setText(text)

    def open_below(self, button):
        self.field.setPlaceholderText(self.search.placeholderText())
        self.scope.setIcon(self.search_scope.icon())
        self.scope.setToolTip(self.search_scope.toolTip())
        self.field.setText(self.search.text())
        self.adjustSize()
        place = button.mapToGlobal(QPoint(button.width() - self.width(), button.height() + 4))
        screen = button.screen().availableGeometry() if button.screen() is not None else None
        if screen is not None:
            place.setX(max(screen.left(), min(place.x(), screen.right() - self.width())))
        self.move(place)
        self.show()
        self.field.setFocus()
        self.field.selectAll()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.hide()
            return
        super().keyPressEvent(event)


class MediaBarSizer(QObject):
    """The media bar's middle column (the playback buttons over the position
    bar) is 520 wide, less in a window too narrow for it beside the art and
    the moon: then it narrows (the position bar with it) so that all of it,
    to the time left at its right end, stays in the window. The volume and
    library stats at the right may go out of sight; nothing else does."""

    def __init__(self, media_bar, corner, center, full: int = 520, least: int = 300):
        super().__init__(media_bar)
        self.media_bar, self.corner, self.center = media_bar, corner, center
        self.full, self.least = full, least
        media_bar.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            self.fit()
        return False

    def fit(self):
        layout = self.media_bar.layout()
        margins = layout.contentsMargins()
        room = (self.media_bar.width() - margins.left() - margins.right()
                - 2 * layout.spacing() - self.corner.minimumWidth())
        width = max(self.least, min(self.full, room))
        if self.center.width() != width or self.center.maximumWidth() != width:
            self.center.setFixedWidth(width)


class ElidedLabel(QLabel):
    """A one-line label that shortens its text with "…" to fit, rather than
    pushing the things beside it about. text() is the whole text."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ""

    def setText(self, text: str):
        self._full = text or ""
        self._fit()
        self.updateGeometry()

    def text(self) -> str:
        return self._full

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 4,
                     super().sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight,
                                              max(0, self.width()))
        super().setText(shown)


class Follow(QObject):
    """Calls back whenever any of the watched widgets is shown or hidden, and
    keeps each (widget → buttons) pair's buttons shown only while the widget is."""

    def __init__(self, parent, callback=None):
        super().__init__(parent)
        self.callback = callback
        self.pairs: dict = {}

    def watch(self, widget, buttons=None):
        if buttons is not None:
            self.pairs[widget] = buttons
            buttons.setVisible(not widget.isHidden() and widget.isVisible())
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Type.Show, QEvent.Type.Hide) and not event.spontaneous():
            buttons = self.pairs.get(obj)
            if buttons is not None:
                buttons.setVisible(kind == QEvent.Type.Show)
            if self.callback is not None:
                self.callback()
        elif kind in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent) \
                and self.callback is not None:
            # Shown or hidden while what holds it is hidden (no Show or Hide
            # then): e.g. Display All while the top bar had no buttons to show.
            self.callback()
        return False
