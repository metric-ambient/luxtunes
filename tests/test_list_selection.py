"""Exact duplicates, scroll-wheel steps, and selecting several albums."""

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QItemSelectionModel, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from luxtunes.ui.album_view import TrackTableView
from luxtunes.ui.grid_view import GridView
from luxtunes.ui.main_window import MainWindow
from luxtunes.ui.track_model import ALBUM_GROUP_COLUMN, ARTIST_COLUMN, TrackTableModel


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def song(track_id, name, album, seconds, artist="Grayfield", number=1):
    return {"id": track_id, "name": name, "artist": artist, "album": album,
            "album_artist": artist, "total_time": seconds * 1000, "track_number": number,
            "media_kind": "music"}


def test_exact_duplicates_need_the_same_album_and_length():
    tracks = [
        song(1, "Untitled", "Harbor Lights", 200),
        song(2, "Untitled", "Harbor Lights", 320),      # same album, other length
        song(3, "Northbound", "Harbor Lights", 180),
        song(4, "Northbound", "Best Of", 180),          # a compilation's copy
        song(5, "Tidewater", "Harbor Lights", 240),
        song(6, "tidewater ", "harbor lights", 241),    # a true duplicate
        song(7, "Lanterns", "Harbor Lights", 0),
        song(8, "Lanterns", "Harbor Lights", 150),      # one length unknown: counted
    ]
    assert MainWindow.exact_duplicate_ids(tracks) == {5, 6, 7, 8}


def album_table(app, count_per_album=3, albums=4):
    tracks = [song(a * 10 + n, f"Song {n}", f"Album {a}", 100, number=n)
              for a in range(albums) for n in range(1, count_per_album + 1)]
    model = TrackTableModel()
    model.set_tracks(tracks, ARTIST_COLUMN)
    table = TrackTableView()
    table.setModel(model)
    table.set_album_mode(True)
    return table, model


def click_album(table, row, modifiers, monkeypatch):
    monkeypatch.setattr(QApplication, "keyboardModifiers", staticmethod(lambda: modifiers))
    group = table.group_at(row)
    start, count = group
    table._album_was_selected = all(table.selectionModel().isRowSelected(r)
                                    for r in range(start, start + count))
    table._on_clicked(table.model().index(row, ALBUM_GROUP_COLUMN))


def selected_rows(table):
    return sorted({i.row() for i in table.selectionModel().selectedRows()})


def test_ctrl_and_shift_clicks_on_album_cells(app, monkeypatch):
    table, _ = album_table(app)
    no, ctrl, shift = (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier,
                       Qt.KeyboardModifier.ShiftModifier)
    click_album(table, 0, no, monkeypatch)
    assert selected_rows(table) == [0, 1, 2]
    click_album(table, 6, ctrl, monkeypatch)                  # adds the third album
    assert selected_rows(table) == [0, 1, 2, 6, 7, 8]
    click_album(table, 6, ctrl, monkeypatch)                  # and takes it out again
    assert selected_rows(table) == [0, 1, 2]
    click_album(table, 9, shift, monkeypatch)                 # from the last album clicked
    assert selected_rows(table) == list(range(6, 12))
    click_album(table, 0, no, monkeypatch)
    click_album(table, 9, shift, monkeypatch)                 # every album from the first
    assert selected_rows(table) == list(range(12))
    click_album(table, 3, no, monkeypatch)                    # a plain click: just that one
    assert selected_rows(table) == [3, 4, 5]


def wheel(table, notches):
    event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120 * notches),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    table.wheelEvent(event)


@pytest.mark.parametrize("rows, step", [(300, 2), (2000, 3), (6000, 4)])
def test_the_wheel_moves_more_rows_in_longer_lists(app, rows, step):
    table, _ = album_table(app, count_per_album=1, albums=rows)
    table.set_album_mode(False)
    table.resize(400, 300)
    table.show()
    app.processEvents()
    table.verticalScrollBar().setValue(50)
    wheel(table, -1)                                          # one notch down
    assert table.verticalScrollBar().value() == 50 + step
    wheel(table, 2)                                           # two notches up
    assert table.verticalScrollBar().value() == 50 - step
    table.hide()


def test_grid_selects_several_tiles(app):
    grid = GridView()
    tracks = [song(a * 10 + n, f"Song {n}", f"Album {a}", 100, number=n)
              for a in range(3) for n in range(1, 3)]
    grid.set_tracks(tracks)
    selection = grid.list.selectionModel()
    selection.select(grid.model.index(0), QItemSelectionModel.SelectionFlag.Select)
    assert len(grid.selected_group()["tracks"]) == 2
    selection.select(grid.model.index(2), QItemSelectionModel.SelectionFlag.Select)
    group = grid.selected_group()
    assert group["key"] is None and group["title"] == "2 Albums"
    assert len(group["tracks"]) == 4
    grid.set_tracks(tracks, keep_place=True)                  # a refresh keeps both
    assert len(selection.selectedIndexes()) == 2


def test_a_new_sort_keeps_the_selection_on_the_same_songs(app):
    from luxtunes.ui.track_model import NAME_COLUMN
    tracks = [song(n, f"Song {chr(90 - n % 26)}{n:03}", f"Album {n:03}", 100) for n in range(1, 301)]
    model = TrackTableModel()
    model.set_tracks(tracks, ARTIST_COLUMN)
    table = TrackTableView()
    table.setModel(model)
    table.setSortingEnabled(True)
    table.setSelectionBehavior(TrackTableView.SelectionBehavior.SelectRows)
    table.resize(500, 300)
    table.show()
    app.processEvents()
    table.selectRow(5)
    table.setCurrentIndex(model.index(5, NAME_COLUMN))
    chosen = model.track_at(5)["id"]
    table.sortByColumn(NAME_COLUMN, Qt.SortOrder.DescendingOrder)
    app.processEvents()
    rows = [i.row() for i in table.selectionModel().selectedRows()]
    assert len(rows) == 1 and model.track_at(rows[0])["id"] == chosen and rows[0] != 5
    assert table.currentIndex().row() == rows[0]
    shown = table.viewport().rect()
    assert shown.intersects(table.visualRect(model.index(rows[0], NAME_COLUMN)))
    table.hide()
