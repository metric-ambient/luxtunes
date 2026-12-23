"""The song list table, with the "Album List" view built in.

In Album List view every run of songs from the same album gets one tall
"Album by Artist" cell on the left (a QTableView *span*), showing the art,
album name, artist, album rating, and how long the album is (and, for
anything but music, how much space it takes). A line separates albums, and albums
with only a few songs get a taller last row so the art always fits; that
row's song is drawn at the top, as high as the others, and the room under it
is left blank (TopStripDelegate, TrackTableView.paintEvent).
The same table is used for the plain song list; album mode just switches
those extras on.
"""

from __future__ import annotations

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QDrag, QFont, QPainter, QPainterPath, QPalette, QPen,
                           QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QStyledItemDelegate,
                               QStyleOptionViewItem, QTableView)

from luxtunes.core import albums
from luxtunes.ui import formatting
from luxtunes.ui.art_cache import ART_CACHE
from luxtunes.ui.header_view import TrackHeaderView
from luxtunes.ui.track_model import ALBUM_GROUP_COLUMN, TrackRole

ROW_HEIGHT = 19
ART_SIZE = 90
PAD = 8
# An album block is at least this tall, so the art and text fit.
ALBUM_BLOCK_HEIGHT = ART_SIZE + 2 * PAD


class AlbumCellDelegate(QStyledItemDelegate):
    """Paints the tall album cell: art on the left, name / artist / stars beside it."""

    def paint(self, painter, option, index):
        track = index.data(TrackRole) or {}
        rect = option.rect
        palette = option.palette
        painter.save()
        painter.fillRect(rect, palette.color(QPalette.ColorRole.Base))   # never highlighted

        art_rect = QRect(rect.x() + PAD, rect.y() + PAD, ART_SIZE, ART_SIZE)
        view = option.widget
        ratio = painter.device().devicePixelRatioF()
        pixmap = ART_CACHE.get(track, ART_SIZE, notify=view.viewport() if view else None,
                               ratio=ratio)
        if pixmap is not None:
            shown = pixmap.deviceIndependentSize()
            x = art_rect.x() + round(ART_SIZE - shown.width()) // 2
            y = art_rect.y() + round(ART_SIZE - shown.height()) // 2
            painter.drawPixmap(x, y, pixmap)
        elif ART_CACHE.loading(track, ART_SIZE, ratio):  # still being read
            painter.fillRect(art_rect, palette.color(QPalette.ColorRole.AlternateBase))
        else:
            painter.fillRect(art_rect, palette.color(QPalette.ColorRole.AlternateBase))
            painter.setPen(palette.color(QPalette.ColorRole.PlaceholderText))
            painter.drawText(art_rect, Qt.AlignmentFlag.AlignCenter, "♪")

        text_x = art_rect.right() + PAD
        width = max(10, rect.right() - text_x - PAD)
        bold = QFont(option.font)
        bold.setBold(True)
        line = option.fontMetrics.height() + 2

        album = albums.group_title(track)
        artist = albums.group_subtitle(track)
        painter.setFont(bold)
        painter.setPen(palette.color(QPalette.ColorRole.Text))
        painter.drawText(QRect(text_x, rect.y() + PAD, width, line),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                         painter.fontMetrics().elidedText(album, Qt.TextElideMode.ElideRight, width))
        painter.setFont(option.font)
        painter.drawText(QRect(text_x, rect.y() + PAD + line, width, line),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                         option.fontMetrics.elidedText(artist, Qt.TextElideMode.ElideRight, width))
        # Album rating: filled stars for the rating, hollow for the rest.
        stars = round((track.get("album_rating") or 0) / 20)
        dim = QColor(palette.color(QPalette.ColorRole.Text))
        dim.setAlpha(110)
        painter.setPen(dim)
        painter.drawText(QRect(text_x, rect.y() + PAD + 2 * line, width, line),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                         "★" * stars + "☆" * (5 - stars))
        # The album's length under the stars (and its size under that, for
        # podcasts, movies…).
        totals = view.album_totals(index.row()) if hasattr(view, "album_totals") else []
        for n, text in enumerate(totals):
            painter.drawText(QRect(text_x, rect.y() + PAD + (3 + n) * line, width, line),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                             option.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight,
                                                           width))
        painter.restore()


def drag_icon(count: int, ratio: float = 1.0) -> QPixmap:
    """What follows the mouse while several songs are dragged: a small music
    file with a red bubble saying how many, so you can still see where
    they're going."""
    size = 56
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    # The file: a page with its top-right corner folded over.
    left, top, width, height, fold = 8.0, 12.0, 30.0, 38.0, 9.0
    page = QPainterPath()
    page.moveTo(left, top)
    page.lineTo(left + width - fold, top)
    page.lineTo(left + width, top + fold)
    page.lineTo(left + width, top + height)
    page.lineTo(left, top + height)
    page.closeSubpath()
    p.setPen(QPen(QColor(90, 90, 90), 1.2))
    p.setBrush(QColor(250, 250, 250))
    p.drawPath(page)
    corner = QPainterPath()
    corner.moveTo(left + width - fold, top)
    corner.lineTo(left + width - fold, top + fold)
    corner.lineTo(left + width, top + fold)
    p.setBrush(QColor(215, 215, 215))
    p.drawPath(corner)
    # The music note.
    note = QFont(QApplication.font())
    note.setPixelSize(22)
    p.setFont(note)
    p.setPen(QColor(60, 60, 60))
    p.drawText(QRectF(left, top + 6, width, height - 6), Qt.AlignmentFlag.AlignCenter, "\u266b")
    # The bubble with the count.
    text = f"{count:,}" if count < 1000 else "999+"
    badge = QFont(QApplication.font())
    badge.setPixelSize(11)
    badge.setBold(True)
    p.setFont(badge)
    text_width = p.fontMetrics().horizontalAdvance(text)
    bubble_w = max(20.0, text_width + 10.0)
    bubble = QRectF(size - bubble_w - 1, 2, bubble_w, 20)
    p.setPen(QPen(QColor(255, 255, 255), 1.5))
    p.setBrush(QColor(220, 50, 47))
    p.drawRoundedRect(bubble, 10, 10)
    p.setPen(QColor(255, 255, 255))
    p.drawText(bubble, Qt.AlignmentFlag.AlignCenter, text)
    p.end()
    return pixmap


class TopStripDelegate(QStyledItemDelegate):
    """While the table paints: draws a cell of an album's taller last row with
    its usual delegate, in the row's top ROW_HEIGHT only, so the song lines up
    with the others instead of sitting in the middle of the tall row."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.inner = None
        self.used = False

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        r = option.rect
        view = self.parent()
        normal = view.normal_row_height() if hasattr(view, "normal_row_height") else ROW_HEIGHT
        opt.rect = QRect(r.x(), r.y(), r.width(), min(r.height(), normal))
        self.used = True
        self.inner.paint(painter, opt, index)


class TrackTableView(QTableView):
    """The song list. set_album_mode(True) turns on the Album List look."""

    ROWS_FOR_3 = 1000          # wheelEvent: lists this long scroll 3 rows a notch
    ROWS_FOR_4 = 5000          # ...and this long, 4

    def __init__(self, parent=None):
        super().__init__(parent)
        # Column header with a landing marker and drag-off-to-hide (header_view.py).
        self.setHorizontalHeader(TrackHeaderView(Qt.Orientation.Horizontal, self))
        # A new sort: the selected song stays in view, wherever it moved to.
        self.horizontalHeader().sortIndicatorChanged.connect(
            lambda *_: QTimer.singleShot(0, self._show_current))
        self.album_mode = False
        self._group_starts: dict[int, int] = {}   # first row -> number of rows
        self._group_totals: dict[int, list] = {}  # first row -> ["1 hr 12 min", size]
        self._tall_rows: list[int] = []
        self._tall_set: set[int] = set()
        self._heights_moved = False          # tall rows were set: any row may be tall now
        self._wanted: dict[int, int] = {}    # row -> height, for the taller rows
        self._painting = False
        self._top_strip = TopStripDelegate(self)
        self._album_delegate = AlbumCellDelegate(self)
        self.setItemDelegateForColumn(ALBUM_GROUP_COLUMN, self._album_delegate)
        self.clicked.connect(self._on_clicked)

    def setModel(self, model):
        # Before the list's order changes, the tall rows go back to the usual
        # height. This is connected before Qt's own (in super().setModel), so it
        # runs first: Qt notes each row's height then and moves it along with
        # the row, so a tall height would otherwise land on another song.
        if model is not None:
            model.layoutAboutToBeChanged.connect(self._flatten_tall_rows)
        super().setModel(model)
        # Rebuild the album cells whenever the list's contents or order change.
        model.modelReset.connect(self.refresh_album_layout)
        model.layoutChanged.connect(self.refresh_album_layout)

    def _show_current(self):
        index = self.currentIndex()
        if not (index.isValid() and self.selectionModel().isSelected(index)):
            rows = self.selectionModel().selectedRows() if self.selectionModel() else []
            index = min(rows, key=lambda i: i.row()) if rows else index
        if index.isValid() and self.selectionModel().isRowSelected(index.row()):
            self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)

    def set_album_mode(self, on: bool):
        self.album_mode = on
        self.refresh_album_layout()

    def normal_row_height(self) -> int:
        """A song's row height: ROW_HEIGHT, or more if Qt keeps rows taller
        than that for the font in use (its smallest section size)."""
        return max(ROW_HEIGHT, self.verticalHeader().minimumSectionSize())

    def album_totals(self, row: int) -> list[str]:
        """The length (and size) of the album whose block holds row, a line each."""
        group = self.group_at(row)
        return self._group_totals.get(group[0], []) if group else []

    def group_at(self, row: int) -> tuple[int, int] | None:
        """(first_row, count) of the album run containing `row`."""
        for start, count in self._group_starts.items():
            if start <= row < start + count:
                return start, count
        return None

    def refresh_album_layout(self, *args):
        self.clearSpans()
        rows = self.model().rowCount() if self.model() is not None else 0
        self._group_starts = {}
        self._group_totals = {}
        wanted: dict[int, int] = {}          # row -> its height, for the taller ones
        normal = self.normal_row_height()
        if self.album_mode and rows:
            tracks = self.model().visible_tracks()
            for start, count in albums.consecutive_groups(tracks):
                self._group_starts[start] = count
                self._group_totals[start] = formatting.album_totals(tracks[start:start + count])
                if count > 1:
                    self.setSpan(start, ALBUM_GROUP_COLUMN, count, 1)
                missing = ALBUM_BLOCK_HEIGHT - count * normal
                if missing > 0:     # short album: make its last row taller so the art fits
                    wanted[start + count - 1] = normal + missing
        self._set_row_heights(rows, wanted)
        self._tall_rows = sorted(wanted)
        self._tall_set = set(wanted)
        self._wanted = wanted
        self.viewport().update()
        if wanted or self._heights_moved:
            # Once the change is fully done: Qt can put rows' old heights back
            # after this (when the list is re-sorted), so look at them again.
            QTimer.singleShot(0, self._recheck_heights)

    def _flatten_tall_rows(self, *args):
        header = self.verticalHeader()
        count = self.model().rowCount() if self.model() is not None else 0
        normal = self.normal_row_height()
        for row in (range(count) if self._heights_moved else self._tall_rows):
            if header.sectionSize(row) != normal:
                header.resizeSection(row, normal)

    def _recheck_heights(self):
        rows = self.model().rowCount() if self.model() is not None else 0
        wanted = {r: h for r, h in self._wanted.items() if r < rows}
        if wanted or self._heights_moved:
            self._heights_moved = True                # (look at every row)
            self._set_row_heights(rows, wanted)

    def _set_row_heights(self, rows: int, wanted: dict[int, int]):
        """Every row the usual height, except those in `wanted`. Every row is
        looked at: when the list is re-sorted, Qt moves each row's height along
        with the row (it notes them before the change, so they can't be put
        back first), so a tall height can turn up on any row (uneven rows in
        every view, until this)."""
        header = self.verticalHeader()
        if not self._tall_rows and not wanted and not self._heights_moved:
            return                           # (nothing tall before or now: nothing moved)
        normal = self.normal_row_height()
        for row in range(rows):
            height = wanted.get(row, normal)
            if header.sectionSize(row) != height:
                header.resizeSection(row, height)
        self._heights_moved = bool(wanted)

    def mousePressEvent(self, event):
        # Before Qt changes the selection: was the clicked album already all
        # selected? (Ctrl-click on its cell then takes it out of the selection.)
        self._album_was_selected = False
        index = self.indexAt(event.position().toPoint())
        if self.album_mode and index.isValid() and index.column() == ALBUM_GROUP_COLUMN:
            group = self.group_at(index.row())
            if group:
                start, count = group
                self._album_was_selected = all(
                    self.selectionModel().isRowSelected(r) for r in range(start, start + count))
        super().mousePressEvent(event)

    def _on_clicked(self, index):
        # Clicking the album cell selects the whole album; Ctrl-click adds or
        # removes it, and Shift-click selects every album from the last one
        # clicked to this one.
        if not (self.album_mode and index.column() == ALBUM_GROUP_COLUMN):
            return
        group = self.group_at(index.row())
        if not group:
            return
        start, count = group
        end = start + count - 1
        modifiers = QApplication.keyboardModifiers()
        ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        Flag = QItemSelectionModel.SelectionFlag
        anchor = getattr(self, "_album_anchor", None)
        if shift and anchor in self._group_starts:
            first, last = min(anchor, start), max(anchor + self._group_starts[anchor] - 1, end)
            flags = Flag.Select if ctrl else Flag.ClearAndSelect
        elif ctrl:
            first, last = start, end
            flags = Flag.Deselect if getattr(self, "_album_was_selected", False) else Flag.Select
            self._album_anchor = start
        else:
            first, last = start, end
            flags = Flag.ClearAndSelect
            self._album_anchor = start
        model = self.model()
        selection = QItemSelection(model.index(first, 0),
                                   model.index(last, model.columnCount() - 1))
        self.selectionModel().select(selection, flags | Flag.Rows)
        self.selectionModel().setCurrentIndex(model.index(start, 1), Flag.NoUpdate)

    def wheelEvent(self, event):
        """The scroll wheel moves whole rows, more of them in a longer list
        (2 rows a notch up to ROWS_FOR_3, 3 up to ROWS_FOR_4, then 4)."""
        if self.verticalScrollMode() != QAbstractItemView.ScrollMode.ScrollPerItem \
                or event.modifiers() & Qt.KeyboardModifier.ControlModifier \
                or not event.angleDelta().y():
            super().wheelEvent(event)
            return
        rows = self.model().rowCount() if self.model() is not None else 0
        step = 2 if rows < self.ROWS_FOR_3 else 3 if rows < self.ROWS_FOR_4 else 4
        # Fine-grained wheels and touchpads send parts of a notch: add them up.
        self._wheel_left = getattr(self, "_wheel_left", 0) + event.angleDelta().y()
        notches = int(self._wheel_left / 120)
        self._wheel_left -= notches * 120
        if notches:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - notches * step)
        event.accept()

    def startDrag(self, supported_actions):
        """One song drags as its row (in Album List, without the album's cell
        beside it); two or more as a small file icon with a count, instead of
        a picture of every row."""
        indexes = [i for i in self.selectionModel().selectedIndexes()
                   if self.model().flags(i) & Qt.ItemFlag.ItemIsDragEnabled]
        count = len({i.row() for i in indexes})
        if count < 2 and not (self.album_mode and indexes):
            super().startDrag(supported_actions)
            return
        data = self.model().mimeData(indexes)
        if data is None:
            return
        drag = QDrag(self)
        drag.setMimeData(data)
        picture = self._song_row_picture(indexes) if count < 2 else None
        if picture is not None:
            drag.setPixmap(picture[0])
            drag.setHotSpot(picture[1])
        else:
            drag.setPixmap(drag_icon(count, self.devicePixelRatioF()))
            drag.setHotSpot(QPoint(20, 30))
        action = self.defaultDropAction()
        if action == Qt.DropAction.IgnoreAction:
            action = Qt.DropAction.CopyAction
        drag.exec(supported_actions, action)

    def _song_row_picture(self, indexes):
        """Album List: a picture of one song's own cells (not the album's cell
        that spans its block, and a song's usual height even in a tall last
        row), and where the mouse is on it. None if none of it is in view."""
        rect = QRect()
        for index in indexes:
            if index.column() != ALBUM_GROUP_COLUMN and not self.isColumnHidden(index.column()):
                rect = rect.united(self.visualRect(index))
        rect.setHeight(min(rect.height(), self.normal_row_height()))
        rect = rect.intersected(self.viewport().rect())
        if rect.isEmpty():
            return None
        pixmap = self.viewport().grab(rect)
        mouse = self.viewport().mapFromGlobal(QCursor.pos()) - rect.topLeft()
        hot = QPoint(max(0, min(rect.width() - 1, mouse.x())),
                     max(0, min(rect.height() - 1, mouse.y())))
        return pixmap, hot

    def itemDelegateForIndex(self, index):
        inner = super().itemDelegateForIndex(index)
        if self._painting and index.row() in self._tall_set \
                and index.column() != ALBUM_GROUP_COLUMN:
            self._top_strip.inner = inner
            return self._top_strip
        return inner

    def paintEvent(self, event):
        self._top_strip.used = False
        self._painting = self.album_mode and bool(self._tall_set)
        try:
            super().paintEvent(event)
        finally:
            self._painting = False
        if not self.album_mode or not self._group_starts:
            return
        painter = QPainter(self.viewport())
        try:
            # Under the song of an album's taller last row: blank, as the room
            # below the list is (not the row's stripe or selection), apart
            # from the album's own cell on the left. Only once the song has
            # been drawn at the top (TopStripDelegate), never over it.
            if self._top_strip.used:
                normal = self.normal_row_height()
                base = self.palette().color(QPalette.ColorRole.Base)
                width = self.viewport().width()
                album_x = self.columnViewportPosition(ALBUM_GROUP_COLUMN)
                album_w = 0 if self.isColumnHidden(ALBUM_GROUP_COLUMN) \
                    else self.columnWidth(ALBUM_GROUP_COLUMN)
                for row in self._tall_rows:
                    y = self.rowViewportPosition(row) + normal
                    height = self.rowHeight(row) - normal
                    if height <= 0 or y > self.viewport().height() or y + height < 0:
                        continue
                    if album_w:
                        painter.fillRect(QRect(0, y, max(0, album_x), height), base)
                        painter.fillRect(QRect(album_x + album_w, y,
                                               width - album_x - album_w, height), base)
                    else:
                        painter.fillRect(QRect(0, y, width, height), base)
            # A thin line above each album, across the whole width.
            color = QColor(self.palette().color(QPalette.ColorRole.Text))
            color.setAlpha(60)
            painter.setPen(color)
            width = self.viewport().width()
            first = max(0, self.rowAt(0))
            last = self.rowAt(self.viewport().height() - 1)
            if last < 0:
                last = self.model().rowCount() - 1
            for row in range(first, last + 1):
                if row in self._group_starts and row > 0:
                    y = self.rowViewportPosition(row)
                    painter.drawLine(0, y, width, y)
        finally:
            painter.end()
