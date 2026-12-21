"""The Home tab's page (core/home_library.py): the Home Library's items,
browsed like the library here, with its own column of lists on the left.

  - A band across the top says it is the Home Library (in its own color, so
    it is never mistaken for the library here), with Sync Now and Copy to My
    Library.
  - The lists, set out like the sidebar (a heading, then its lists under
    it): HOME LIBRARY (All, Recently Added, Not in My Library), and the Home
    Library's SMART PLAYLISTS and PLAYLISTS. Items dragged onto a library tab
    at the top of the window are copied here (main_window.py).
  - Its own Music, Movies, TV Shows, Podcasts, and Audiobooks tabs, under
    the band, choose which kind of item is shown (set_section; a kind with
    nothing in it has no tab); the search box filters it. The library tabs
    at the top of the window go back to this computer's library.
  - A double-click (or Play, on the right-click menu) plays an item from the
    Home Library without copying it here (play_requested).
  - Right-click: Get Info, Get Track Info Online, Get Album Artwork, and Get
    Lyrics Online change the item on the Home Library (edit_requested);
    Delete from Home Library deletes it there (delete_requested).
  - The Home Library's RADIO MIXES are listed too. Right-click a playlist or
    mix: Copy to My Library (list_copy_requested) or Delete from Home Library
    (list_delete_requested).
  - Items, playlists, and mixes that are in the library here already are
    greyed (items with a check). An item whose file is damaged on the Home
    Library has a ⚠ instead and is not copied; HOME LIBRARY then also lists
    Damaged.
  - The totals at the bottom of the window are the Home Library's while its
    page is shown (summary, summary_changed).

Items are only listed and copied here: they are not played from the Home
Library.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import (
    QAbstractTableModel,
    QMimeData,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QSplitter,
    QTableView,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from luxtunes.ui import formatting

HOME_COLOR = "#3FB6C8"           # the Home Library's band
ITEMS_MIME = "application/x-luxtunes-home-items"
RECENT_DAYS = 30

COLUMNS = (("have", "✓", 28), ("name", "Name", 280), ("total_time", "Time", 55),
           ("artist", "Artist", 180), ("album", "Album", 230), ("genre", "Genre", 100),
           ("year", "Year", 50), ("kind", "Kind", 150), ("bit_rate", "Bit Rate", 75),
           ("size", "Size", 75), ("date_added", "Date Added", 130))
LIST_ALL, LIST_RECENT, LIST_MISSING, LIST_DAMAGED = "all", "recent", "missing", "damaged"
DAMAGED_TIP = "Damaged on the Home Library: its file is missing or holds no usable sound"
SECTIONS = (("music", "Music"), ("movie", "Movies"), ("tvshow", "TV Shows"),
            ("podcast", "Podcasts"), ("audiobook", "Audiobooks"))


class HomeModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[dict] = []
        self.have: set[str] = set()
        self._sort_keys: dict[int, list] = {}    # column -> each row's sort key (made once)

    def set_items(self, items: list[dict], have: set[str]):
        self.beginResetModel()
        self.items = items
        self.have = {h.upper() for h in have}
        self._sort_keys = {}
        self.endResetModel()

    def changed_rows(self, rows):
        """These rows' details changed: their sort keys are made again."""
        for keys in self._sort_keys.values():
            for row in rows:
                keys[row] = None

    def set_have(self, have: set[str]) -> bool:
        """The items here. Returns False if that is what it was already."""
        have = {h.upper() for h in have}
        if have == self.have:
            return False
        self.have = have
        self._sort_keys.pop(0, None)                # (the ✓ column sorts by it)
        if self.items:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.items) - 1,
                                                               len(COLUMNS) - 1))
        return True

    def has(self, item: dict) -> bool:
        return item["id"].upper() in self.have

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section][1]
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.ToolTipRole \
                and section == 0:
            return "In My Library"
        return None

    def flags(self, index):
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | \
            Qt.ItemFlag.ItemIsDragEnabled

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        item = self.items[index.row()]
        key = COLUMNS[index.column()][0]
        damaged = bool(item.get("damaged"))
        if role == Qt.ItemDataRole.DisplayRole:
            if key == "have":
                return "⚠" if damaged else "✓" if self.has(item) else ""
            if key == "name":
                return item.get("name") or ""
            if key == "total_time":
                return formatting.format_duration(item.get("total_time"))
            if key == "date_added":
                return formatting.format_date(item.get("date_added"))
            if key == "bit_rate":
                return formatting.format_bit_rate(item.get("bit_rate"))
            if key == "size":
                return formatting.format_size(item.get("size"))
            value = item.get(key)
            return "" if value is None else str(value)
        if role == Qt.ItemDataRole.ForegroundRole and self.has(item):
            color = QColor(self.parent().palette().color(self.parent().foregroundRole())) \
                if self.parent() is not None else QColor("#888888")
            color.setAlpha(120)
            return color
        if role == Qt.ItemDataRole.ForegroundRole and key == "have":
            if damaged:
                from luxtunes.ui import theme
                return QColor(theme.current["warning"])
            return QColor(HOME_COLOR)
        if role == Qt.ItemDataRole.TextAlignmentRole and key in ("total_time", "year",
                                                                 "bit_rate", "size"):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole and key == "have" and damaged:
            return DAMAGED_TIP
        if role == Qt.ItemDataRole.ToolTipRole and key == "have" and self.has(item):
            return "In My Library"
        if role == Qt.ItemDataRole.UserRole:
            return item
        return None

    def sort_value(self, row: int, column: int):
        keys = self._sort_keys.get(column)
        if keys is None:
            keys = self._sort_keys[column] = [None] * len(self.items)
        value = keys[row]
        if value is None:
            value = keys[row] = self._sort_value(row, column)
        return value

    def _sort_value(self, row: int, column: int):
        item = self.items[row]
        key = COLUMNS[column][0]
        if key == "have":
            return (0 if self.has(item) else 1,) + formatting.sort_key("artist")(item)
        return formatting.sort_key(key)(item)

    def mimeTypes(self):
        return [ITEMS_MIME]

    def mimeData(self, indexes):
        rows = sorted({i.row() for i in indexes})
        data = QMimeData()
        data.setData(ITEMS_MIME, json.dumps([{"id": self.items[r]["id"],
                                              "name": self.items[r].get("name")}
                                             for r in rows]).encode("utf-8"))
        return data


class HomeFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.section = "music"
        self.listing = LIST_ALL
        self.playlist: set[str] | None = None
        self.text = ""
        self.recent_since = ""

    def set_rules(self, **rules):
        for key, value in rules.items():
            setattr(self, key, value)
        self.invalidate()

    def filterAcceptsRow(self, row, parent):
        model: HomeModel = self.sourceModel()
        item = model.items[row]
        if self.playlist is not None:
            if item["id"] not in self.playlist:
                return False
        elif (item.get("media_kind") or "music") != self.section:
            return False
        if self.listing == LIST_MISSING and model.has(item):
            return False
        if self.listing == LIST_DAMAGED and not item.get("damaged"):
            return False
        if self.listing == LIST_RECENT and (item.get("date_added") or "") < self.recent_since:
            return False
        if self.text:
            words = self.text.casefold().split()
            found = " ".join(str(item.get(k) or "") for k in formatting.SEARCH_FIELDS).casefold()
            if not all(w in found for w in words):
                return False
        return True

    def lessThan(self, left, right):
        model: HomeModel = self.sourceModel()
        return model.sort_value(left.row(), left.column()) < \
            model.sort_value(right.row(), right.column())


def items_from_mime(data) -> list[dict]:
    """Home Library items dragged from the Home page: [{"id", "name"}]."""
    if not data.hasFormat(ITEMS_MIME):
        return []
    try:
        items = json.loads(bytes(data.data(ITEMS_MIME)).decode("utf-8"))
    except ValueError:
        return []
    return [i for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)]


class _Lists(QTreeWidget):
    """The Home page's lists, drawn as the sidebar is (its style and indents)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from luxtunes.ui.widgets import SidebarDelegate
        self.setObjectName("sidebar")
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setIndentation(0)              # (SidebarDelegate indents)
        self.setItemDelegate(SidebarDelegate(self))
        self.setItemsExpandable(False)

    def is_busy(self, key) -> bool:         # (asked by SidebarDelegate for devices only)
        return False


class HomePage(QWidget):
    """See the module's docstring."""

    copy_requested = Signal(list)           # [{"id", "name"}]
    sync_requested = Signal()
    reload_requested = Signal()
    show_requested = Signal(str)            # an item that is in My Library already
    edit_requested = Signal(str, list)      # "info", "online", "artwork", or "lyrics"; items
    delete_requested = Signal(list)         # items
    play_requested = Signal(dict)           # an item, to listen to (not copied here)
    list_copy_requested = Signal(str, dict)     # "playlist" or "mix"; its entry
    list_delete_requested = Signal(str, dict)   # "playlist" or "mix"; its entry
    summary_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.version = ""
        self.playlists: list[dict] = []
        self.mixes: list[dict] = []
        self.lists_here: set[str] = set()   # playlists and mixes here (their ids)
        self._refilter_pending = False
        self.loaded = False
        self.name, self.state = "", ""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.band = QWidget()
        self.band.setObjectName("homeBand")
        self.band.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.band.setStyleSheet(
            f"QWidget#homeBand {{ background: rgba(63, 182, 200, 56); "
            f"border-bottom: 1px solid {HOME_COLOR}; }}")
        band = QHBoxLayout(self.band)
        band.setContentsMargins(12, 6, 12, 6)
        band.setSpacing(12)
        self.title = QLabel("⌂ Home Library")
        font = self.title.font()
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.1)
        self.title.setFont(font)
        self.detail = QLabel()
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.sync_button = QPushButton("Sync Now")
        self.sync_button.setToolTip("Send what waits to be sent, and bring back edits made on "
                                    "other computers.")
        self.sync_button.clicked.connect(self.sync_requested)
        self.copy_button = QPushButton("Copy to My Library")
        self.copy_button.setToolTip("Copy the selected items to this computer.")
        self.copy_button.clicked.connect(self._copy_selected)
        band.addWidget(self.title)
        band.addWidget(self.detail, 1)
        band.addWidget(self.sync_button)
        band.addWidget(self.copy_button)
        outer.addWidget(self.band)
        # The Home Library's own sections (the window's tabs are this computer's).
        self.section_bar = QWidget()
        self.section_bar.setObjectName("gridTabs")             # (theme.py)
        self.section_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        sections = QHBoxLayout(self.section_bar)
        sections.setContentsMargins(8, 4, 8, 4)
        sections.setSpacing(4)
        sections.addStretch(1)
        self.section_tabs: dict[str, QToolButton] = {}
        for kind, label in SECTIONS:
            tab = QToolButton()
            tab.setObjectName("gridTab")
            tab.setText(label)
            tab.setCheckable(True)
            tab.setToolTip(f"{label} on the Home Library")
            tab.clicked.connect(lambda _=False, k=kind: self.set_section(k))
            sections.addWidget(tab)
            self.section_tabs[kind] = tab
        sections.addStretch(1)
        outer.addWidget(self.section_bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(1)
        self.lists = _Lists()
        self.lists.itemClicked.connect(self._list_chosen)
        self.lists.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.lists.customContextMenuRequested.connect(self._list_menu)
        split.addWidget(self.lists)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        self.model = HomeModel(self)
        self.filter = HomeFilter(self)
        self.filter.setSourceModel(self.model)
        # Sorted and filtered again only when asked (_refilter): sorting all the
        # items again at each change to one of them makes a batch of changes slow.
        self.filter.setDynamicSortFilter(False)
        self.table = QTableView()
        self.table.setObjectName("tracks")
        self.table.setModel(self.filter)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setDragEnabled(True)
        self.table.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(19)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for i, (_key, _title, width) in enumerate(COLUMNS):
            self.table.setColumnWidth(i, width)
        header.setSortIndicator(3, Qt.SortOrder.AscendingOrder)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.doubleClicked.connect(self._play_row)
        self.table.selectionModel().selectionChanged.connect(
            lambda *_: self.summary_changed.emit())
        right_layout.addWidget(self.table, 1)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.note.setContentsMargins(40, 40, 40, 40)
        self.note.hide()
        right_layout.addWidget(self.note)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([215, 1000])
        outer.addWidget(split, 1)
        self._build_lists()

    # ---- What is shown ---------------------------------------------------------------

    def _heading(self, title: str) -> QTreeWidgetItem:
        """A heading, as the sidebar's: bold, smaller, in the section color."""
        from luxtunes.ui import theme
        heading = QTreeWidgetItem(self.lists, [title])
        heading.setFlags(Qt.ItemFlag.ItemIsEnabled)            # (not selectable)
        font = heading.font(0)
        font.setBold(True)
        font.setPointSizeF(max(6.0, self.lists.font().pointSizeF() - 1))
        heading.setFont(0, font)
        heading.setForeground(0, theme.section_color())
        return heading

    def _build_lists(self, chosen: str | None = None):
        from luxtunes.ui import line_icons, theme, widgets
        text, accent = theme.current["text"], theme.current["highlight"]
        self.lists.clear()
        rows = [(None, "HOME LIBRARY")]
        rows += [(key, label, line_icons.icon(shape, text, 16)) for key, label, shape in (
            (LIST_ALL, "All", "music"), (LIST_RECENT, "Recently Added", "plus"),
            (LIST_MISSING, "Not in My Library", "download_circle"))]
        if any(i.get("damaged") for i in self.model.items):
            rows.append((LIST_DAMAGED, "Damaged", line_icons.icon("warning", text, 16)))
        for title, smart in (("SMART PLAYLISTS", True), ("PLAYLISTS", False)):
            lists = [p for p in self.playlists if bool(p.get("smart")) == smart]
            if lists:
                rows.append((None, title))
                icon = line_icons.icon("bolt", accent, 16) if smart else \
                    line_icons.icon("queue_music", text, 16)
                rows += [(f"playlist:{p['id']}", p["name"], icon) for p in lists]
        if self.mixes:
            rows.append((None, "RADIO MIXES"))
            rows += [(f"mix:{m['id']}", m["name"], widgets.radio_icon()) for m in self.mixes]
        faded = QColor(text)
        faded.setAlpha(120)
        heading = None
        for row in rows:
            if row[0] is None:
                heading = self._heading(row[1])
                continue
            key, label, icon = row
            item = QTreeWidgetItem(heading, [label])
            item.setData(0, Qt.ItemDataRole.UserRole, key)
            item.setIcon(0, icon)
            if ":" in key and key.split(":", 1)[1].upper() in self.lists_here:
                item.setForeground(0, faded)
                item.setToolTip(0, "In My Library")
            if key == (chosen or LIST_ALL):
                self.lists.setCurrentItem(item)
                item.setSelected(True)
        self.lists.expandAll()

    def _list_chosen(self, item: QTreeWidgetItem):
        key = item.data(0, Qt.ItemDataRole.UserRole)
        if not key:
            return
        if key.startswith("playlist:"):
            found = next((p for p in self.playlists if p["id"] == key[9:]), None)
            self.filter.set_rules(listing=LIST_ALL,
                                  playlist=set(found["items"]) if found else set())
        elif key.startswith("mix:"):
            found = next((m for m in self.mixes if m["id"] == key[4:]), None)
            self.filter.set_rules(listing=LIST_ALL,
                                  playlist=set(found.get("tracks") or []) if found else set())
        else:
            since = (datetime.now(timezone.utc) - timedelta(days=RECENT_DAYS)).strftime(
                "%Y-%m-%dT%H:%M:%SZ")
            self.filter.set_rules(listing=key, playlist=None, recent_since=since)
        self._chosen = key
        self._show_count()

    def set_section(self, kind: str):
        """Which kind of item is shown: Music, Movies, ..."""
        for key, tab in self.section_tabs.items():
            tab.setChecked(key == kind)
        self.filter.set_rules(section=kind, playlist=None)
        if getattr(self, "_chosen", LIST_ALL).startswith(("playlist:", "mix:")):
            self._chosen = LIST_ALL
            self._build_lists(LIST_ALL)
        self._show_count()

    def set_filter(self, text: str):
        self.filter.set_rules(text=text or "")
        self._show_count()

    def select_item(self, item_id: str) -> bool:
        """Select and show an item (the one playing, say). If the list, section,
        or search shown leaves it out, its section's All list is shown instead,
        with no search. False if the Home Library does not have it."""
        wanted = (item_id or "").upper()
        row = next((n for n, i in enumerate(self.model.items)
                    if (i.get("id") or "").upper() == wanted), -1)
        if row < 0:
            return False
        source = self.model.index(row, 0)
        index = self.filter.mapFromSource(source)
        if not index.isValid():
            kind = self.model.items[row].get("media_kind") or "music"
            for key, tab in self.section_tabs.items():
                tab.setChecked(key == kind)
            self._chosen = LIST_ALL
            self._build_lists(LIST_ALL)
            self.filter.set_rules(section=kind, listing=LIST_ALL, playlist=None, text="")
            self._show_count()
            index = self.filter.mapFromSource(source)
            if not index.isValid():
                return False
        self.table.selectRow(index.row())
        self.table.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
        self.table.setFocus()
        return True

    def set_have(self, have: set[str], lists: set[str] | None = None):
        """have: the items here; lists: the playlists and mixes here (ids). The
        list is sorted and filtered again once, after a batch of these."""
        changed = self.model.set_have(have)
        if lists is not None and {i.upper() for i in lists} != self.lists_here:
            self.lists_here = {i.upper() for i in lists}
            self._build_lists(getattr(self, "_chosen", LIST_ALL))
        if changed and not self._refilter_pending:
            self._refilter_pending = True
            QTimer.singleShot(0, self._refilter)

    def set_library(self, data: dict, have: set[str], lists: set[str] | None = None):
        """The Home Library's list (as Client.library gives it)."""
        self.loaded = True
        self.note.hide()
        self.table.show()
        if data.get("unchanged"):
            self.set_have(have, lists)
            return
        self.version = data.get("version", "")
        self.playlists = data.get("playlists") or []
        self.mixes = data.get("mixes") or []
        if lists is not None:
            self.lists_here = {i.upper() for i in lists}
        chosen = getattr(self, "_chosen", LIST_ALL)
        self.model.set_items(data.get("items") or [], have)
        self._build_lists(chosen)
        kinds = {item.get("media_kind") or "music" for item in self.model.items}
        for key, tab in self.section_tabs.items():
            tab.setVisible(key in kinds or key == self.filter.section)
        self._show_count()

    def show_loading(self):
        if not self.loaded:
            self.table.hide()
            self.note.setText("Reading the Home Library's list…")
            self.note.show()

    def show_problem(self, text: str):
        if not self.loaded:
            self.table.hide()
            self.note.setText(text)
            self.note.show()
        self.state = "Cannot be reached right now"
        self._show_count()

    def set_state(self, name: str, state: str):
        """The Home Library's name, and what the last sync did (or "Sending…")."""
        self.name, self.state = name, state
        self._show_count()

    def _show_count(self):
        parts = [self.name] if self.name else []
        if self.loaded:
            parts.append(f"{len(self.model.items):,} items, {self.filter.rowCount():,} shown")
        if self.state:
            parts.append(self.state)
        self.detail.setText(" · ".join(parts))
        self.summary_changed.emit()

    def summary(self) -> str:
        """The totals for the bottom of the window: the items shown, or the
        selection if more than one is selected."""
        if not self.loaded:
            return ""
        selected = self.selected_items()
        if len(selected) > 1:
            items, of_total = selected, self.filter.rowCount()
        else:
            items = [self.model.items[self.filter.mapToSource(self.filter.index(r, 0)).row()]
                     for r in range(self.filter.rowCount())]
            of_total = None
        return formatting.library_summary(
            len(items), sum(i.get("total_time") or 0 for i in items),
            sum(i.get("size") or 0 for i in items), of_total)

    # ---- Copying ----------------------------------------------------------------------

    def selected_items(self) -> list[dict]:
        rows = sorted({self.filter.mapToSource(i).row()
                       for i in self.table.selectionModel().selectedRows()})
        return [self.model.items[r] for r in rows]

    def _copy_selected(self):
        wanted = [{"id": i["id"], "name": i.get("name")} for i in self.selected_items()
                  if not self.model.has(i) and not i.get("damaged")]
        if wanted:
            self.copy_requested.emit(wanted)

    def update_item(self, item_id: str, values: dict):
        """An item's details were changed from here: shown at once (the Home
        Library's list is read again afterwards)."""
        self.update_items({item_id: values})

    def update_items(self, changes: dict[str, dict]):
        """{item: details}, as update_item, for many at once."""
        wanted = {k.upper(): v for k, v in changes.items()}
        if not wanted:
            return
        shown = ("name", "artist", "album_artist", "album", "genre", "year", "media_kind")
        rows = []
        for row, item in enumerate(self.model.items):
            values = wanted.get(item["id"].upper())
            if values is None:
                continue
            item.update({k: v for k, v in values.items() if k in item or k in shown})
            rows.append(row)
        if not rows:
            return
        self.model.changed_rows(rows)
        self.model.dataChanged.emit(self.model.index(min(rows), 0),
                                    self.model.index(max(rows), len(COLUMNS) - 1))
        if not self._refilter_pending:          # (once, after a whole batch of changes)
            self._refilter_pending = True
            QTimer.singleShot(0, self._refilter)

    def _refilter(self):
        self._refilter_pending = False
        self.filter.invalidate()
        self._show_count()

    def _play_row(self, index):
        item = self.model.items[self.filter.mapToSource(index).row()]
        if not item.get("damaged"):
            self.play_requested.emit(dict(item))

    def _menu(self, pos):
        items = self.selected_items()
        if not items:
            return
        menu = QMenu(self)
        chosen = [dict(i) for i in items]
        play = menu.addAction("Play", lambda: self.play_requested.emit(dict(items[0])))
        play.setEnabled(len(items) == 1 and not items[0].get("damaged"))
        menu.addSeparator()
        for kind, label in (("info", "Get Info"), ("online", "Get Track Info Online…"),
                            ("artwork", "Get Album Artwork…"), ("lyrics", "Get Lyrics Online…")):
            menu.addAction(label, lambda k=kind: self.edit_requested.emit(k, chosen))
        menu.addSeparator()
        missing = [i for i in items if not self.model.has(i) and not i.get("damaged")]
        copy = menu.addAction(f"Copy to My Library ({len(missing)})" if len(missing) > 1
                              else "Copy to My Library", self._copy_selected)
        copy.setEnabled(bool(missing))
        if len(items) == 1 and self.model.has(items[0]):
            menu.addAction("Show in My Library",
                           lambda: self.show_requested.emit(items[0]["id"]))
        menu.addSeparator()
        menu.addAction("Delete from Home Library…", lambda: self.delete_requested.emit(chosen))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def list_entry(self, key: str) -> tuple[str, dict] | None:
        """("playlist" or "mix", its entry) for a list's key, or None."""
        kind, _, pid = (key or "").partition(":")
        found = self.playlists if kind == "playlist" else self.mixes if kind == "mix" else []
        entry = next((e for e in found if e["id"] == pid), None)
        return (kind, entry) if entry is not None else None

    def _list_menu(self, pos):
        row = self.lists.itemAt(pos)
        chosen = self.list_entry(row.data(0, Qt.ItemDataRole.UserRole)) if row else None
        if chosen is None:
            return
        kind, entry = chosen
        menu = QMenu(self)
        copy = menu.addAction("Copy to My Library",
                              lambda: self.list_copy_requested.emit(kind, dict(entry)))
        copy.setEnabled(entry["id"].upper() not in self.lists_here)
        menu.addSeparator()
        menu.addAction("Delete from Home Library…",
                       lambda: self.list_delete_requested.emit(kind, dict(entry)))
        menu.exec(self.lists.viewport().mapToGlobal(pos))
