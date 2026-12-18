"""Get Info → Lyrics: the song's words, with a time beside each line.

The words are an ordinary text box: type or paste the whole song. Beside
each line is a cell for the moment it is sung ("01:23", or "01:23.45"), which
the Pop-Out Player uses to highlight the line being sung. Click a cell to
type its time; Enter or Tab goes on to the next line, Shift+Tab back, Esc
leaves it as it was, and an empty cell has no time.

Each line's time is kept with the line itself (QTextBlock.userState, the
milliseconds, or -1 for none), so it stays with its words while lines are
added, removed, or moved above it. Lines without a time are left out of the
timed lyrics; with no times at all there are none (plain lyrics only).
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QTextBlock
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QWidget

from luxtunes.core import lrc

NO_TIME = -1
GAP = 8                      # between the words and the times


class _Times(QWidget):
    """The column of times at the right of the text box (painted, one per line)."""

    def __init__(self, editor: "LyricsEditor"):
        super().__init__(editor)
        self.editor = editor
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.setToolTip("When each line is sung (minutes:seconds). Click to type a time;\n"
                        "Enter or Tab goes on to the next line. Leave it empty for no time.")

    def sizeHint(self) -> QSize:
        return QSize(self.editor.times_width(), 0)

    def paintEvent(self, event):
        painter = QPainter(self)
        palette = self.palette()
        painter.fillRect(event.rect(), palette.alternateBase())
        painter.setPen(QColor(palette.mid().color()))
        painter.drawLine(0, 0, 0, self.height())
        block = self.editor.firstVisibleBlock()
        while block.isValid():
            rect = self.editor.line_rect(block)
            if rect.top() > event.rect().bottom():
                break
            if block.isVisible() and rect.bottom() >= event.rect().top():
                at = block.userState()
                if at >= 0:
                    painter.setPen(palette.text().color())
                    text = lrc.format_time(at)
                elif block.text().strip():
                    painter.setPen(QColor(palette.placeholderText().color()))
                    text = "–:––"
                else:
                    text = ""
                painter.drawText(rect.adjusted(6, 0, -6, 0),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, text)
            block = block.next()

    def mousePressEvent(self, event):
        block = self.editor.block_at(event.position().y())
        if block is not None:
            self.editor.edit_time(block)


class LyricsEditor(QPlainTextEdit):
    """The lyrics text box with its column of times (see the module's docstring)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.times = _Times(self)
        self._cell: QLineEdit | None = None
        self._cell_block: QTextBlock | None = None
        self.blockCountChanged.connect(lambda _: self._fit_margin())
        self.updateRequest.connect(self._scrolled)
        self.textChanged.connect(self.times.update)
        self._fit_margin()

    # ---- What it holds --------------------------------------------------------------

    def set_lyrics(self, text: str | None, timed: str | None = None) -> None:
        """The song's words, with the times from `timed` (LRC) that fit them.
        Words that are themselves timed (LRC) show as plain lines with their times."""
        text = (text or "").replace("\r\n", "\n")
        if lrc.is_timed(text):
            timed, text = text, lrc.plain(text)
        self._close_cell(save=False)
        self.setPlainText(text)
        times = lrc.times_for_lines(text.split("\n"), timed) if timed else []
        block = self.document().firstBlock()
        for at in times:
            if not block.isValid():
                break
            block.setUserState(NO_TIME if at is None else at)
            block = block.next()
        while block.isValid():
            block.setUserState(NO_TIME)
            block = block.next()
        self.times.update()

    def lyrics(self) -> str:
        return self.toPlainText()

    def timed_lyrics(self) -> str:
        """The lines that have a time, as LRC ("" when none has)."""
        self._close_cell(save=True)
        lines = []
        block = self.document().firstBlock()
        while block.isValid():
            at = block.userState()
            lines.append((at if at >= 0 else None, block.text()))
            block = block.next()
        return lrc.build(lines)

    def line_times(self) -> list[int | None]:
        """Each line's time (None for none)."""
        found = []
        block = self.document().firstBlock()
        while block.isValid():
            found.append(block.userState() if block.userState() >= 0 else None)
            block = block.next()
        return found

    def set_time(self, line: int, ms: int | None) -> None:
        block = self.document().findBlockByNumber(line)
        if block.isValid():
            block.setUserState(NO_TIME if ms is None else max(0, ms))
            self.times.update()

    # ---- Layout -----------------------------------------------------------------------

    def times_width(self) -> int:
        return self.fontMetrics().horizontalAdvance("00:00.00") + 16

    def _fit_margin(self):
        self.setViewportMargins(0, 0, self.times_width() + GAP, 0)
        self._place_times()

    def _place_times(self):
        view = self.viewport().geometry()            # (the margin at its right holds the times)
        self.times.setGeometry(QRect(view.right() + 1 + GAP, view.top(), self.times_width(),
                                     view.height()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_times()
        if self._cell is not None and self._cell_block is not None:
            self._place_cell()

    def _scrolled(self, rect, dy):
        if dy:
            self.times.scroll(0, dy)
        else:
            self.times.update(0, rect.y(), self.times.width(), rect.height())
        if self._cell is not None:
            self._place_cell()

    def line_rect(self, block: QTextBlock) -> QRect:
        """Where a line is, in the times column's coordinates (its first row)."""
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        top += self.viewport().y() - self.times.y()
        height = self.fontMetrics().height()
        return QRect(0, top, self.times.width(), height)

    def block_at(self, y: float) -> QTextBlock | None:
        block = self.firstVisibleBlock()
        while block.isValid():
            rect = self.line_rect(block)
            full = round(self.blockBoundingRect(block).height())
            if rect.top() <= y < rect.top() + max(full, rect.height()):
                return block
            if rect.top() > y:
                break
            block = block.next()
        return None

    # ---- Typing a time ------------------------------------------------------------------

    def edit_time(self, block: QTextBlock) -> None:
        """A cell to type this line's time in, over its place in the column."""
        self._close_cell(save=True)
        self.ensureCursorVisible()
        cell = QLineEdit(self.times)
        cell.setObjectName("lyricsTime")
        cell.setFrame(True)
        cell.setAlignment(Qt.AlignmentFlag.AlignRight)
        cell.setPlaceholderText("00:00")
        at = block.userState()
        cell.setText(lrc.format_time(at) if at >= 0 else "")
        cell.installEventFilter(self)
        cell.textChanged.connect(lambda text: cell.setStyleSheet(
            "" if not text.strip() or lrc.parse_time(text) is not None
            else "QLineEdit { color: #d9534f; }"))
        self._cell, self._cell_block = cell, block
        self._place_cell()
        cell.show()
        cell.setFocus()
        cell.selectAll()

    def _place_cell(self):
        rect = self.line_rect(self._cell_block)
        height = max(rect.height() + 6, self._cell.sizeHint().height())
        self._cell.setGeometry(1, rect.top() - (height - rect.height()) // 2,
                               self.times.width() - 2, height)

    def _close_cell(self, save: bool) -> bool:
        """Close the cell, keeping what it says when `save` (and it is a time).
        False if it says something that is not a time (the cell stays open)."""
        cell, block = self._cell, self._cell_block
        if cell is None:
            return True
        text = cell.text().strip()
        if save:
            if not text:
                block.setUserState(NO_TIME)
            elif (ms := lrc.parse_time(text)) is not None:
                block.setUserState(ms)
            else:
                return False
        self._cell, self._cell_block = None, None
        cell.removeEventFilter(self)
        cell.deleteLater()
        self.times.update()
        return True

    def eventFilter(self, watched, event):
        if watched is self._cell and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            block = self._cell_block
            if key == Qt.Key.Key_Escape:
                self._close_cell(save=False)
                self.setFocus()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab, Qt.Key.Key_Down):
                if self._close_cell(save=True) and block.next().isValid():
                    self.edit_time(block.next())
                return True
            if key in (Qt.Key.Key_Backtab, Qt.Key.Key_Up):
                if self._close_cell(save=True) and block.previous().isValid():
                    self.edit_time(block.previous())
                return True
        if watched is self._cell and event.type() == QEvent.Type.FocusOut:
            self._close_cell(save=True)
        return super().eventFilter(watched, event)
