"""Smoke test for the real Qt window.

Builds the actual LuxTunes main window invisibly (Qt's "offscreen" platform)
using a fake library, then exercises the main features. It catches crashes
such as a wrong import or a misspelled Qt method before you launch the app.

Skipped automatically where PySide6 isn't installed.
"""

import importlib
import os
import pkgutil
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # no window on screen

FIXTURE = Path(__file__).parent / "fixtures" / "small_library.xml"


def test_every_ui_module_imports():
    import luxtunes.ui
    for module in pkgutil.iter_modules(luxtunes.ui.__path__):
        importlib.import_module(f"luxtunes.ui.{module.name}")


@pytest.fixture
def window(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    # Keep the test's settings away from your real LuxTunes settings.
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    for settings_format in (QSettings.Format.NativeFormat, QSettings.Format.IniFormat):
        QSettings.setPath(settings_format, QSettings.Scope.UserScope, str(tmp_path / "config"))
    # The window at its usual size (it starts maximized for a new user), as the tests expect.
    QSettings("LuxTunes", "LuxTunes").setValue("start_maximized", False)

    app = QApplication.instance() or QApplication([])
    # A real CD in this computer's drive mustn't pop up "Import this CD?" mid-test.
    monkeypatch.setattr("luxtunes.core.cd.drives", lambda: [])
    # Nor may an iPod plugged into this computer show up (or be mounted) in a test:
    # the window's own device checks see no drives. Tests add fake iPods themselves.
    from luxtunes.core.ipod import device as ipod_device
    real_mounts = ipod_device.mounted_filesystems
    monkeypatch.setattr(ipod_device, "mounted_filesystems",
                        lambda mounts_file=None: [] if mounts_file is None else real_mounts(mounts_file))
    monkeypatch.setattr(ipod_device, "apple_usb_connected", lambda *a, **k: False)
    # Nor the iPod details helper set up on this computer (or its offer).
    from luxtunes.core.ipod import ipod_info
    monkeypatch.setattr(ipod_info, "supported", lambda: False)
    monkeypatch.setattr(ipod_info, "published", lambda guid: {})
    from luxtunes.core.android import device as android_device       # nor a phone
    monkeypatch.setattr(android_device, "mounted_names", lambda folder=None: set())
    monkeypatch.setattr(android_device, "find_phones", lambda folder=None: [])
    monkeypatch.setattr(android_device, "unmounted_phones", lambda: [])
    # The test library's songs aren't real files: no "Library from Another Computer" question.
    from luxtunes.core import organize
    monkeypatch.setattr(organize, "media_folder_elsewhere", lambda conn: None)
    from luxtunes.core import db
    from luxtunes.importer.itunes_xml import import_library
    from luxtunes.ui.main_window import MainWindow

    conn = db.connect(tmp_path / "library.db")
    import_library(conn, FIXTURE, tmp_path / "media")
    win = MainWindow(conn)
    win.show()
    app.processEvents()
    yield win
    win.close()                  # closing stops its device checks (no CD questions later)
    app.processEvents()


def test_views_and_features(window):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    for mode in ("album", "grid", "coverflow", "list"):
        window._set_view_mode(mode)
        app.processEvents()
        window.grab()                         # forces a real paint of every widget
    window._set_view_mode("grid")
    for grouping in ("artists", "genres", "composers", "albums"):
        window.grid.set_grouping(grouping)
    group = window.grid.model.groups[0]
    # Right-clicking a tile gives the same menu as the song list, for its songs.
    menu = window._song_menu(group["tracks"], group["tracks"][0], group["title"], lambda: None)
    texts = [a.text() for a in menu.actions() if a.text()]
    for expected in ("Get Info", "Get Track Info Online…", "Rating", "Add to Playlist", "Delete"):
        assert expected in texts
    menu.deleteLater()
    window._grid_group = group
    assert window._info_targets()[0] == list(group["tracks"])
    window._open_grid_group(group)
    app.processEvents()
    window.grab()
    window._close_grid_group()
    window._set_view_mode("list")

    window._on_search("opening")
    window._on_search("")
    from dataclasses import replace
    for style in ("dark", "material", "light"):
        window._set_look(replace(window.look, style=style))
        window.grab()
    window._set_column_shown(14, True)
    window._auto_size_all()
    window._on_column_dropped_off(14)
    window._new_playlist()
    window._open_art_window()
    window.player.add_to_up_next(window.model.visible_tracks()[:1])
    window.show_source(("queue", "up_next"))
    window.show_source(("library", "music"))
    app.processEvents()
    assert window.model.rowCount() == 3


PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
       b"\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x35\x81\x84"
       b"\x00\x00\x00\x00IEND\xaeB`\x82")


def test_get_info(window, tmp_path, monkeypatch):
    pytest.importorskip("mutagen")
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import library, tags
    from luxtunes.ui import get_info

    # Warnings would wait for a click; just let them through.
    monkeypatch.setattr(get_info.QMessageBox, "warning", lambda *a, **k: None)
    app = QApplication.instance()
    conn = window.conn
    tracks = window.model.visible_tracks()
    first = tracks[0]["id"]
    song = tmp_path / "song.mp3"
    song.write_bytes((b"\xff\xfb\x90\x64" + b"\x00" * 413) * 30)   # silent MP3
    library.set_location(conn, first, str(song))
    window._after_edit(first)

    # One song: every tab paints; Previous/Next work; OK saves and writes the file.
    window.table.selectRow(0)
    dialog = get_info.InfoDialog(conn, window.model.visible_tracks(), 0, window._apply_info, window)
    dialog.show()
    for tab in range(dialog.tabs.count()):
        dialog.tabs.setCurrentIndex(tab)
        app.processEvents()
        dialog.grab()
    dialog._step(1)
    dialog._step(-1)
    dialog.edits["name"].setText("Edited Name")
    dialog.start_on.setChecked(True)
    dialog.start_time.setText("0:01.500")
    dialog.rating.setValue(80)
    dialog.artwork.set_images([PNG])
    # Lyrics: the words, and a time typed beside a line.
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    dialog.lyrics.set_lyrics("First line\nSecond line")
    dialog.lyrics.set_time(0, 1000)
    dialog.lyrics.edit_time(dialog.lyrics.document().findBlockByNumber(1))
    QTest.keyClicks(dialog.lyrics._cell, "0:07.5")
    QTest.keyClick(dialog.lyrics._cell, Qt.Key.Key_Return)
    dialog._ok()
    saved = library.load_track(conn, first)
    assert saved["name"] == "Edited Name" and saved["start_time"] == 1500 and saved["rating"] == 80
    assert saved["lyrics"] == "First line\nSecond line"
    assert saved["synced_lyrics"] == "[00:01.00]First line\n[00:07.50]Second line"
    assert saved["artwork_count"] == 1 and not saved["tags_dirty"]
    assert tags.read_details(str(song))["artworks"] == [PNG]
    assert window.model.track_at(window.model.row_of(first))["name"] == "Edited Name"

    # Several songs: only ticked fields change.
    window.settings.setValue("confirm_multi_info", False)
    assert window._confirm_multi_info()
    multi = get_info.MultiInfoDialog(conn, tracks[:2], window._apply_info, window)
    multi.show()
    app.processEvents()
    multi.grab()
    multi.checks["genre"].setChecked(True)
    multi.getters["genre"] = lambda: "Ambient"
    multi._ok()
    for t in tracks[:2]:
        edited = library.load_track(conn, t["id"])
        assert edited["genre"] == "Ambient"
    assert library.load_track(conn, first)["name"] == "Edited Name"     # untouched


def test_keep_media_organized(window, tmp_path):
    pytest.importorskip("mutagen")
    from luxtunes.core import library, organize
    from luxtunes.ui.preferences import PreferencesDialog

    conn = window.conn
    root = organize.media_folder(conn)
    track = window.model.visible_tracks()[0]
    folder = root / "Music" / "Old Artist" / "Old Album"
    folder.mkdir(parents=True)
    song = folder / "song.mp3"
    song.write_bytes((b"\xff\xfb\x90\x64" + b"\x00" * 413) * 30)   # silent MP3
    library.set_location(conn, track["id"], str(song))
    window._after_edit(track["id"])

    window._on_field_edited(track["id"], "album", "The 1980")       # edit in the list
    saved = library.load_track(conn, track["id"])
    assert "/The 1980/" in saved["location"] and (root / saved["location"]).exists()
    assert not folder.exists()                                       # old empty folder removed
    assert window.model.track_at(window.model.row_of(track["id"]))["location"] == saved["location"]

    prefs = PreferencesDialog(conn, window)
    assert prefs.move_files.isEnabled()
    prefs.keep_organized.setChecked(False)
    assert not prefs.move_files.isEnabled()           # nothing is copied, so nothing to move
    prefs._save()
    assert not organize.is_enabled(conn)


def test_menus_duplicates_recent_and_adding(window, tmp_path):
    pytest.importorskip("mutagen")
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import library
    from luxtunes.ui.view_options import ViewOptionsDialog

    app = QApplication.instance()
    window.show_source(("library", "music"))
    for mode, action in window.view_actions.items():          # View → as List ... as Carousel
        action.trigger()
        app.processEvents()
        assert window.view_mode == mode
    window.view_actions["list"].trigger()

    from PySide6.QtCore import Qt
    header = window.table.horizontalHeader()
    window.table.sortByColumn(window.table.model().columnCount() - 1, Qt.SortOrder.DescendingOrder)
    yours = (header.sortIndicatorSection(), header.sortIndicatorOrder())
    window._display_duplicates()
    assert window.dup_bar.isVisibleTo(window)
    assert window.screen_bar.isVisibleTo(window)             # Display All, under the list
    assert window.exact_button.isVisibleTo(window)
    window.exact_button.click()                               # exact duplicates only
    assert window.filter_label.text() == "Displaying Exact Duplicates"
    assert window.exact_button.text() == "Display All Duplicates"
    window.exact_button.click()                               # and back
    assert window.filter_label.text() == "Displaying Duplicates"
    window._display_all()
    assert not window.dup_bar.isVisibleTo(window) and window.model.rowCount() == 3
    assert (header.sortIndicatorSection(), header.sortIndicatorOrder()) == yours
    # Ctrl+L to a song Display Duplicates hides: back to all of them, on it.
    window._display_duplicates()
    hidden = next(t for t in window.model.all_tracks() if t["id"] not in window._dup_ids)
    window.player._current, window._playing_source = hidden, window._current_source
    try:
        window._go_to_current_song()
        assert window._dup_ids is None and not window.dup_bar.isVisibleTo(window)
        assert window.model.row_of(hidden["id"]) >= 0
    finally:
        window.player._current, window._playing_source = None, None

    window.table.selectRow(0)
    window._update_file_menu()
    window._file_menu_closed()
    first = window.model.track_at(0)
    window._remember_recent(first["id"])
    window._fill_recent_menu()
    assert window.recent_menu.actions()[0].text() == first["name"]

    dialog = ViewOptionsDialog("Music", None, {2, 3}, window)
    dialog.grab()
    assert dialog.shown_columns() == {2, 3}

    window._new_folder()
    window.show_source(("library", "music"))
    window.table.selectRow(0)
    window._new_playlist_from_selection()

    window.show_source(("library", "music"))
    folder = tmp_path / "new music"
    folder.mkdir()
    (folder / "song.mp3").write_bytes((b"\xff\xfb\x90\x64" + b"\x00" * 413) * 30)
    before = library.count_tracks(window.conn, "music")
    window._add_paths([str(folder)])
    _wait_for_adding(window)
    assert library.count_tracks(window.conn, "music") == before + 1
    assert window.model.rowCount() == before + 1


def test_edited_song_moves_to_its_sorted_place(window):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from luxtunes.ui.track_model import NAME_COLUMN

    window.show_source(("library", "music"))
    window.table.sortByColumn(NAME_COLUMN, Qt.SortOrder.AscendingOrder)
    first = window.model.track_at(0)
    window.table.selectRow(0)
    window._on_field_edited(first["id"], "name", "zzz Last")
    QApplication.instance().processEvents()
    last = window.model.rowCount() - 1
    assert window.model.track_at(last)["id"] == first["id"]
    assert window._selected_rows() == [last]                # the selection moved with it


def test_create_mp3_version(window, tmp_path):
    import shutil
    import subprocess
    pytest.importorskip("mutagen")
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    from luxtunes.core import library

    conn = window.conn
    track = window.model.visible_tracks()[0]
    flac = tmp_path / "song.flac"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=1", str(flac)], check=True)
    library.set_location(conn, track["id"], str(flac))
    before = library.count_tracks(conn, "music")
    window._create_mp3_versions([library.load_track(conn, track["id"])])
    assert library.count_tracks(conn, "music") == before + 1
    assert (tmp_path / "song.mp3").exists() and flac.exists()


def test_create_ipod_version_of_a_video(window, tmp_path, monkeypatch):
    import shutil
    import subprocess
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    from PySide6.QtWidgets import QMessageBox

    from luxtunes.core import library

    conn = window.conn
    clip = tmp_path / "Big Film.mkv"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=s=1280x720:r=50:d=1", "-f", "lavfi", "-i", "sine=d=1", "-shortest",
                    "-c:v", "libx264", "-c:a", "aac", str(clip)], check=True)
    track = window.model.visible_tracks()[0]
    library.set_location(conn, track["id"], str(clip))
    conn.execute("UPDATE tracks SET media_kind = 'tvshow', show = 'Show', season = 2, "
                 "total_time = 1000 WHERE id = ?", (track["id"],))
    conn.commit()
    problems = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: problems.append(a[2])))
    source = library.load_track(conn, track["id"])
    menu = window._song_menu([source], source, "x", lambda: None)
    assert "Create iPod Version" in [a.text() for a in menu.actions()]
    menu.deleteLater()
    window._create_ipod_versions([source])
    assert not problems, problems
    made = tmp_path / "Big Film (iPod).m4v"
    assert made.exists() and clip.exists()
    copy = conn.execute("SELECT * FROM tracks WHERE location = ?", (str(made),)).fetchone()
    assert copy["media_kind"] == "tvshow" and copy["show"] == "Show" and copy["season"] == 2
    assert copy["name"] == source["name"]
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height,profile", "-of", "csv=p=0", str(made)],
                           capture_output=True, text=True).stdout
    assert probe.startswith("Constrained Baseline,640,360")


def test_about_and_icon(window):
    from luxtunes.ui.about import AboutDialog, app_icon

    assert not app_icon().isNull()
    dialog = AboutDialog(window.conn, window)
    dialog.grab()
    text = dialog.info_text()
    assert "LuxTunes: " in text and "Library database: " in text


def test_ipod_device_page(window, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QToolButton

    from luxtunes.core.ipod import device
    from test_ipod_core import make_ipod

    app = QApplication.instance()
    mount, mounts = make_ipod(tmp_path)
    [ipod] = device.find_ipods(mounts)
    window._ipods[ipod.key] = ipod
    window.reload_library()
    assert window.sidebar.select_source(("device", ipod.key))
    app.processEvents()
    page = window.device_page
    assert window.views.currentWidget() is page
    # Devices (top left) shows while something is plugged in. Beside it, a
    # button for each device when all of them fit (the one on show lit);
    # otherwise Devices is lit and opens a menu of them. The device's own
    # buttons and ⋯ (Sync, Rename…, Eject) are in the top bar, beside the tabs.
    assert not window.devices_button.isHidden() and window.devices_button.count == 1
    strip = window.device_strip
    window.resize(1400, 800)
    window.show()
    app.processEvents()
    assert strip.items_shown and strip.buttons[ipod.key].isChecked()
    assert not window.devices_button.isChecked()
    # Too many to fit (made-up ones beside it): none of their buttons.
    many = [(ipod.key, window._device_name(ipod), "ipod")] + [
        (f"cd:{n}", f"Sample Disc {n}", "disc") for n in range(8)]
    strip.set_devices(many, ipod.key)
    app.processEvents()
    assert not strip.items_shown and window.devices_button.isChecked()
    menu = window._devices_menu()
    entries = [a for a in menu.actions()]
    assert [a.text() for a in entries] == [window._device_name(ipod)] and entries[0].isChecked()
    # While it syncs, the menu says so.
    window.sidebar.set_syncing(ipod.key)
    assert "Syncing" in window._devices_menu().actions()[0].text()
    window.sidebar.set_syncing(None)
    window.reload_library()                          # (the real devices again)
    app.processEvents()
    assert strip.items_shown
    # The mouse over its button: an eject button at its top right.
    from PySide6.QtCore import QEvent
    eject = strip.eject_buttons[ipod.key]
    assert eject.isHidden()
    app.sendEvent(strip.buttons[ipod.key], QEvent(QEvent.Type.Enter))
    assert not eject.isHidden() and eject.x() > strip.buttons[ipod.key].width() // 2
    asked = []
    strip.device_eject.disconnect(window._eject_device)        # (not ejected for real here)
    strip.device_eject.connect(asked.append)
    eject.click()
    assert asked == [ipod.key]
    strip.device_eject.disconnect(asked.append)
    strip.device_eject.connect(window._eject_device)
    app.sendEvent(strip.buttons[ipod.key], QEvent(QEvent.Type.Leave))
    assert eject.isHidden()
    # With Network Device (Wi-Fi sync on), Devices opens a menu, Network Device last.
    from luxtunes.core import network_prefs
    from luxtunes.ui.widgets import NETWORK_DEVICE
    network_prefs.set_allowed(window.conn, "wifi_sync", True)
    window.reload_library()
    assert NETWORK_DEVICE not in strip.buttons
    shown = []
    real_menu = window._devices_menu

    class Shown:                                   # (the menu, not opened)
        def __init__(self, menu):
            self.menu = menu

        def exec(self, *where):
            shown.append([x.text() for x in self.menu.actions()])
    window._devices_menu = lambda: Shown(real_menu())
    try:
        window._open_devices()
    finally:
        del window._devices_menu
    assert shown and shown[0][0] == window._device_name(ipod) and shown[0][-1] == \
        "Network Device" and shown[0][1] == ""
    network_prefs.set_allowed(window.conn, "wifi_sync", False)
    window.reload_library()
    # Its own buttons and ⋯ are at the bottom of its page, beside how full it is.
    assert page.isAncestorOf(page.actions) and page.more_button.isVisibleTo(page)
    assert not window.screen_bar.isVisibleTo(window)
    page.more_menu.aboutToShow.emit()
    labels = [a.text() for a in page.more_menu.actions()]
    assert "Sync" in labels and "Rename…" in labels and "Eject" in labels
    # Music in Carousel, then the device's page, then back: its covers are back too.
    window._pick_library_tab(("library", "music"))
    window._set_view_mode("coverflow")
    window._pick_library_tab(("device", ipod.key))
    app.processEvents()
    window._pick_library_tab(("library", "music"))
    app.processEvents()
    assert window.view_mode == "coverflow" and window.cover_flow.isVisibleTo(window)
    window._set_view_mode("list")
    window._pick_library_tab(("device", ipod.key))
    # Back on Music, Devices opens on the device last shown.
    window._pick_library_tab(("library", "music"))
    window.devices_button.click()
    app.processEvents()
    assert window._current_source == ("device", ipod.key)
    for i in range(page.pages.count()):              # every tab paints
        page.tab_group.button(i).click()
        app.processEvents()
        window.grab()
    # Photos: ticking the box turns the rest of the tab on.
    assert page.sync_photos.isEnabled() and not page.photos_all.isEnabled()
    page.sync_photos.setChecked(True)
    app.processEvents()
    assert page.photos_all.isEnabled() and page.photo_source.isEnabled()
    page.photos_selected.setChecked(True)
    assert page.photo_folder_list.isEnabled()
    page.revert()
    page.music_selected.setChecked(True)
    if page.playlist_list.count():
        page.playlist_list.item(0).setCheckState(Qt.CheckState.Checked)
    app.processEvents()
    assert page.dirty and not page.apply_button.isHidden()
    assert page.actions.isVisible()                  # its buttons are in the header
    page.revert()
    assert not page.dirty and not page.sync_button.isHidden()
    window._on_device_renamed(ipod.key, "Alex's iPod")
    app.processEvents()
    assert window._device_name(ipod) == "Alex's iPod"
    window.sidebar.select_source(("library", "music"))
    app.processEvents()
    assert window.views.currentWidget() is not page


def test_a_progress_box_widens_on_both_sides(window):
    from PySide6.QtWidgets import QApplication, QProgressDialog

    from luxtunes.ui.main_window import _set_progress_text
    progress = QProgressDialog("“A”…", "Stop", 0, 2, window)
    progress.setMinimumDuration(0)
    progress.show()
    QApplication.processEvents()
    before = progress.frameGeometry().center()
    _set_progress_text(progress, "“" + "A much longer name for a made-up song " * 3 + "”…")
    QApplication.processEvents()
    after = progress.frameGeometry().center()
    assert abs(after.x() - before.x()) <= 1                     # still centered where it was
    progress.close()


def test_lyrics_already_there_are_always_asked_about(window, monkeypatch):
    songs = window.model.visible_tracks()[:2]
    asked, online = [], []
    monkeypatch.setattr(window, "_songs_with_lyrics", lambda tracks: {songs[0]["id"]})
    monkeypatch.setattr(window, "_approve_internet", lambda *a, **k: online.append(a) or False)
    # Cancel: nothing goes online, even with lookups allowed without asking.
    monkeypatch.setattr(window, "_ask_replace_lyrics",
                        lambda tracks, have: asked.append((len(tracks), set(have))) or "")
    window._get_lyrics_online(songs)
    assert asked == [(2, {songs[0]["id"]})] and online == []
    # Skip Those Songs: only the song without lyrics is looked up.
    monkeypatch.setattr(window, "_ask_replace_lyrics", lambda tracks, have: "skip")
    window._get_lyrics_online(songs)
    assert "“" + songs[1]["name"] + "”" in online[-1][1]
    # No lyrics anywhere: no question.
    asked.clear()
    monkeypatch.setattr(window, "_songs_with_lyrics", lambda tracks: set())
    monkeypatch.setattr(window, "_ask_replace_lyrics",
                        lambda tracks, have: asked.append(1) or "")
    window._get_lyrics_online(songs)
    assert asked == []


def test_recent_messages_at_the_bottom_right(window):
    hub = window.activity
    hub.history.clear()
    window.statusBar().showMessage("Checked 3 podcasts.", 1000)
    window.statusBar().showMessage("Checked 3 podcasts.", 1000)       # (once)
    hub.start_task("tags", "Saving changes", "Writing…", "Stop")
    hub.finish_task("tags", "Saved changes into 2 files.")
    hub.start_task("sync", "Syncing", "…", "Stop")
    hub.finish_task("sync", "iPod sync is complete.")                 # (a device's: top left)
    assert [text for _, text in hub.history] == ["Checked 3 podcasts.",
                                                 "Saved changes into 2 files."]
    hub.start_task("add", "Adding to Library", "Copying a very long file name that the line "
                   "at the bottom right cuts short.mp3", "Stop")
    popup = window.messages_popup
    popup.chosen_size = None
    popup.open_above(window.messages_button)
    items = [popup.list.item(i).text() for i in range(popup.list.count())]
    # What is running now comes first, in full, then the newest message.
    assert items[0] == ("Now  Adding to Library: Copying a very long file name that the line at "
                        "the bottom right cuts short.mp3")
    assert items[1].endswith("Saved changes into 2 files.")
    screen = window.messages_button.screen().availableGeometry()
    assert abs(popup.width() - max(popup.MIN_WIDTH, screen.width() // 4)) <= 2
    assert popup.grip.isVisible()
    popup.hide()
    # A size chosen with the grip is kept for the next time.
    from PySide6.QtCore import QSize
    popup.chosen_size = QSize(500, 300)
    popup.open_above(window.messages_button)
    assert (popup.width(), popup.height()) == (min(500, screen.width()),
                                               min(300, screen.height()))
    popup.hide()
    popup.chosen_size = None
    for key in ("tags", "sync", "add"):
        hub.end_task(key)
    window.statusBar().clearMessage()
    # A short message shows for a few seconds; a click on it shows the totals again.
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    from luxtunes.ui import activity
    line = window.status_line
    hub.show_message("Up to date with the Home Library.")
    assert line.currentWidget() is line.message and hub._message_timer.isActive()
    assert hub._message_timer.interval() == activity.MESSAGE_SECONDS * 1000
    click = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(2, 2), QPointF(2, 2),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(line.message, click)
    assert hub.message == "" and line.currentWidget() is line.stats
    assert hub.history[-1][1] == "Up to date with the Home Library."   # (still in the list)
    hub.show_message("Saved.", seconds=0)
    QApplication.processEvents()
    hub._message_timer.timeout.emit()
    assert hub.message == ""
    # Earlier edits that still cannot be written into their files: each one named.
    window._tag_run_quiet = True
    window._on_tags_done(0, ["Night Swim: file not found", "Low Tide: read-only"])
    window._tag_run_quiet = False
    noted = [text for _when, text in hub.history]
    assert "Not updated with earlier edits: Night Swim: file not found" in noted
    assert "Not updated with earlier edits: Low Tide: read-only" in noted


def test_a_device_task_shows_at_the_top_left(window):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    hub, strip = window.activity, window.device_strip
    window.resize(1400, 800)
    window.show()
    strip.set_devices([("ipod-1", "Test iPod", "ipod"), ("android:1", "Test Phone", "smartphone")],
                      None)
    app.processEvents()
    assert strip.items_shown                            # room for both: their buttons
    clicked = []
    hub.task_clicked.connect(clicked.append)
    hub.start_task("sync", "Syncing “Test iPod”", "Preparing to sync…", "Stop syncing",
                   link="Show “Test iPod”")
    app.processEvents()
    assert not strip.items_shown and list(strip._rows) == ["sync"]   # the sync in their place
    hub.update_count("sync", "Copying “Rovers”", 0, 3)
    row = strip._rows["sync"]
    assert "Copying “Rovers” (1 of 3)" in row.toolTip()
    stopped = []
    hub.stop_requested.connect(stopped.append)
    row.stop.click()
    assert stopped == ["sync"]
    hub.set_stopping("sync", "Stopping…")
    assert not row.stop.isEnabled()
    # A second device task: each gets a short line.
    hub.start_task("import", "Importing “The Quay”", "Starting…", "Stop importing")
    app.processEvents()
    assert set(strip._rows) == {"sync", "import"} and all(r.compact for r in strip._rows.values())
    assert window.status_line.currentWidget() is window.summary_label   # (not at the bottom)
    hub.end_task("import")
    hub.finish_task("sync", "iPod sync is complete.")
    assert "complete" in strip._rows["sync"].detail.text()
    hub.end_task("sync")
    app.processEvents()
    assert strip.items_shown and not strip._rows
    # A short message about a device shows there too, for a while.
    window._device_message("“Test iPod” is connected.", 5000)
    app.processEvents()
    assert list(strip._rows) == ["note"] and not strip._rows["note"].stop.isVisible()
    assert window.status_line.currentWidget() is window.summary_label
    hub.clear_note()
    app.processEvents()
    assert strip.items_shown
    window.reload_library()                              # (the real devices again)


def test_other_tasks_and_messages_show_at_the_bottom_right(window):
    hub, line = window.activity, window.status_line
    assert line.currentWidget() is window.summary_label  # the library stats
    hub.start_task("tags", "Saving changes", "Writing them into the files…", "Stop")
    assert line.currentWidget() is not window.summary_label and line.row.key == "tags"
    hub.start_task("add", "Adding to Library", "Looking for music…", "Stop adding")
    assert line.row.key == "add"                          # the newest
    assert hub.is_visible("add") and not hub.is_visible("tags")
    assert window.device_strip._rows == {}               # (not at the top)
    window.statusBar().showMessage("Saved.", 1000)
    assert line.currentWidget() is line.message and line.message.toolTip().startswith("Saved.")
    window.statusBar().clearMessage()
    assert line.row.key == "add"
    hub.end_task("add")
    assert line.row.key == "tags"
    hub.end_task("tags")
    assert line.currentWidget() is window.summary_label and line.row is None


def test_one_ipod_syncs_at_a_time(window, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    shown = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: shown.append(a[2])))
    monkeypatch.setattr(window, "_device_name", lambda ipod: ipod.name)
    window._sync_worker = object()                            # "Red iPod" is syncing
    window._sync_ipod = SimpleNamespace(key="red", name="Red iPod")
    window._sync_name = "Red iPod"
    try:
        window._sync_device(SimpleNamespace(key="blue", name="Blue iPod"))
        window._sync_device(SimpleNamespace(key="red", name="Red iPod"))
    finally:
        window._sync_worker = None
    assert shown == ["“Red iPod” has to finish syncing before you can sync “Blue iPod”.",
                     "“Red iPod” is already syncing."]


def test_ipods_the_engine_cant_write_say_so(window, monkeypatch):
    """LuxTunes' own engine syncs every iPod it can write; any other says why."""
    from types import SimpleNamespace

    from luxtunes.core.ipod import models
    from luxtunes.core.ipod.itdb import database

    def ipod(family_key, name):
        family = SimpleNamespace(signature=models.NO_SIGNATURE)
        return SimpleNamespace(identity=SimpleNamespace(family_key=family_key, name=name,
                                                        family=family))

    assert window._cant_sync_ipod_here(ipod("video", "iPod with video")) is None
    assert window._cant_sync_ipod_here(ipod("shuffle_2", "iPod shuffle")) is None
    # A model the engine couldn't write (none today) would say why.
    monkeypatch.setattr(database, "supports", lambda family_key, signature: False)
    assert window._cant_sync_ipod_here(ipod("future", "iPod of the future")) == \
        "LuxTunes cannot sync the iPod of the future yet."


def test_format_and_restore_on_the_ipods_summary(window, tmp_path):
    from PySide6.QtWidgets import QApplication, QLabel

    from luxtunes.core.ipod import device, firmware
    from luxtunes.ui.firmware_dialog import FirmwareDialog
    from test_ipod_core import make_ipod

    mount, mounts = make_ipod(tmp_path)
    [ipod] = device.find_ipods(mounts)
    window._ipods[ipod.key] = ipod
    window.reload_library()
    window.sidebar.select_source(("device", ipod.key))
    QApplication.instance().processEvents()
    page = window.device_page
    assert page.format_button.text() == "Format iPod…" and page.format_button.isEnabled()
    assert page.restore_button.isEnabled()
    assert page.eject_button.text() == "Eject" and page.eject_button.isEnabled()
    page.set_formatting(ipod.key)                       # while it's formatted: nothing else
    assert not (page.format_button.isEnabled() or page.restore_button.isEnabled()
                or page.sync_button.isEnabled() or page.eject_button.isEnabled())
    page.set_formatting(None)
    assert page.format_button.isEnabled() and page.sync_button.isEnabled()
    assert page.eject_button.isEnabled()
    # A 2009 or 2012 classic that doesn't say which: the newest of each.
    dialog = FirmwareDialog(ipod, "IPOD", window)
    shown = [label.text() for label in dialog.findChildren(QLabel)]
    assert [t for t in shown if t.startswith("<b>")] == [
        "<b>iPod classic (160 GB, 2009) 2.0.4</b>",
        "<b>iPod classic (160 GB, 2012) 2.0.5</b>"]
    newest = firmware.firmware_for(ipod)[0]
    dialog._copy_link(newest.url)
    assert QApplication.clipboard().text() == newest.url
    dialog.close()


def test_ticking_a_video_the_ipod_cannot_play_says_so(window, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    from luxtunes.core.ipod import device
    from luxtunes.ui.device_page import WARN_ROLE
    from test_ipod_core import make_ipod
    from test_ipod_video import make_video

    with window.conn:
        for pid, name, width in (("F11F0000000000A1", "Big Film", 1920),
                                 ("F11F0000000000A2", "Small Film", 640)):
            window.conn.execute(
                "INSERT INTO tracks (persistent_id, name, media_kind, location) "
                "VALUES (?, ?, 'movie', ?)",
                (pid, name, make_video(tmp_path / f"{name}.m4v", width, 480 if width == 640
                                       else 1080)))
    shown = []
    monkeypatch.setattr(QMessageBox, "information",
                        staticmethod(lambda *a, **k: shown.append((a[1], a[2]))))
    mount, mounts = make_ipod(tmp_path)
    [ipod] = device.find_ipods(mounts)
    window._ipods[ipod.key] = ipod
    window.reload_library()
    window.sidebar.select_source(("device", ipod.key))
    QApplication.instance().processEvents()
    page = window.device_page
    page._show_tab(2)                                   # the Movies tab
    items = {page.movie_list.item(i).text().split("\n")[0]: page.movie_list.item(i)
             for i in range(page.movie_list.count())}
    items["Small Film"].setCheckState(Qt.CheckState.Checked)
    assert shown == []                                  # it plays: no message
    items["Big Film"].setCheckState(Qt.CheckState.Checked)
    assert len(shown) == 1 and shown[0][0] == "Video Too Large for This iPod"
    assert "1920×1080" in shown[0][1] and "Create iPod Version" in shown[0][1]
    items["Big Film"].setText(items["Big Film"].text())   # (e.g. its cover arrives)
    assert len(shown) == 1                              # only a new tick says so
    # The yellow ! is beside the ticked video the iPod cannot play, and only while ticked.
    assert items["Big Film"].data(WARN_ROLE) and not items["Small Film"].data(WARN_ROLE)
    assert "Create iPod Version" in items["Big Film"].toolTip()
    items["Big Film"].setCheckState(Qt.CheckState.Unchecked)
    assert not items["Big Film"].data(WARN_ROLE)
    # Ticking every movie at once: one short message that points to the marks.
    page._list_headers[page.movie_list]._tick_all()
    assert len(shown) == 2 and shown[1][0] == "Some Videos Cannot Play on This iPod"
    assert "One or more of the movies you selected" in shown[1][1]
    assert items["Big Film"].data(WARN_ROLE)


def test_movie_list_hides_when_syncing_all_movies(window, tmp_path):
    from PySide6.QtWidgets import QApplication

    from luxtunes.core.ipod import device
    from test_ipod_core import make_ipod

    mount, mounts = make_ipod(tmp_path)
    [ipod] = device.find_ipods(mounts)
    window._ipods[ipod.key] = ipod
    window.reload_library()
    window.sidebar.select_source(("device", ipod.key))
    QApplication.instance().processEvents()
    page = window.device_page
    page._show_tab(2)                                   # the Movies tab
    QApplication.instance().processEvents()
    rule_box = page.movies_auto.parentWidget()
    page.sync_movies.setChecked(True)
    QApplication.instance().processEvents()
    size = rule_box.size()
    page.movies_auto.setChecked(True)
    page.movies_rule.setCurrentText("all")
    QApplication.instance().processEvents()
    assert not page.movie_list.isVisibleTo(page) and not page.movies_heading.isVisibleTo(page)
    assert rule_box.size() == size                      # only the list hides; the box stays put
    page.movies_auto.setChecked(False)
    QApplication.instance().processEvents()
    assert page.movie_list.isVisibleTo(page) and page.movies_heading.isVisibleTo(page)
    assert rule_box.size() == size


def test_sync_page_lists_tick_anywhere_and_follow_the_search(window, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from luxtunes.core.ipod import device
    from luxtunes.ui.device_page import TABS
    from luxtunes.ui.widgets import SOURCE_MUSIC
    from test_ipod_core import make_ipod

    mount, mounts = make_ipod(tmp_path)
    [ipod] = device.find_ipods(mounts)
    window._ipods[ipod.key] = ipod
    window.reload_library()
    window.sidebar.select_source(("device", ipod.key))
    QApplication.instance().processEvents()
    page = window.device_page
    assert "Audiobooks" in TABS and "Books" not in TABS
    assert window.search.isVisibleTo(window)
    assert not window.search.isEnabled()                 # Summary: nothing to search
    page._show_tab(TABS.index("Music"))
    assert window.search.isEnabled() and window.search.placeholderText() == "Search Music"

    lists = page.artist_list
    assert lists.count() >= 2
    item = lists.item(0)
    before = item.checkState()
    lists.itemClicked.emit(item)                         # a click anywhere on the row
    assert item.checkState() != before
    lists.itemClicked.emit(item)
    assert item.checkState() == before

    name = item.text()
    window.search.setText(name.upper())                  # capitals don't matter
    shown = [lists.item(i).text() for i in range(lists.count()) if not lists.item(i).isHidden()]
    assert name in shown and len(shown) < lists.count()
    window.search.clear()
    assert not any(lists.item(i).isHidden() for i in range(lists.count()))

    page._show_tab(TABS.index("Audiobooks"))
    assert window.search.placeholderText() == "Search Audiobooks"
    window.sidebar.select_source(SOURCE_MUSIC)
    QApplication.instance().processEvents()
    assert window.search.isEnabled() and window.model.rowCount() > 0


def test_sync_page_lists_tick_all_and_show_selected(window, tmp_path):
    """The box beside a list's title ticks all of it, then unticks all of it;
    "Show selected" shows only the ticked rows, and "Show all" all of them."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from luxtunes.core.ipod import device
    from luxtunes.ui.device_page import TABS
    from test_ipod_core import make_ipod

    mount, mounts = make_ipod(tmp_path)
    [ipod] = device.find_ipods(mounts)
    window._ipods[ipod.key] = ipod
    window.reload_library()
    window.sidebar.select_source(("device", ipod.key))
    QApplication.instance().processEvents()
    page = window.device_page
    page._show_tab(TABS.index("Music"))
    artists = page.artist_list
    header = page._list_headers[artists]
    assert artists.count() >= 2

    def ticked():
        return [artists.item(i).checkState() == Qt.CheckState.Checked
                for i in range(artists.count())]

    header.box.click()
    assert all(ticked()) and header.box.checkState() == Qt.CheckState.Checked
    assert page.dirty                                    # the settings changed
    header.box.click()
    assert not any(ticked()) and header.box.checkState() == Qt.CheckState.Unchecked

    artists.itemClicked.emit(artists.item(0))            # one ticked: "some"
    QApplication.instance().processEvents()
    assert header.box.checkState() == Qt.CheckState.PartiallyChecked
    header.link.linkActivated.emit("toggle")             # Show selected
    shown = [artists.item(i).text() for i in range(artists.count())
             if not artists.item(i).isHidden()]
    assert shown == [artists.item(0).text()] and "Show all" in header.link.text()
    header.link.linkActivated.emit("toggle")             # Show all
    assert not any(artists.item(i).isHidden() for i in range(artists.count()))

    # With a search, the box ticks only what the search leaves showing.
    artists.itemClicked.emit(artists.item(0))            # (none ticked again)
    name = artists.item(1).text()
    window.search.setText(name)
    left = [artists.item(i).text() for i in range(artists.count())
            if not artists.item(i).isHidden()]
    assert name in left and len(left) < artists.count()
    header.box.click()
    assert [artists.item(i).text() for i in range(artists.count())
            if artists.item(i).checkState() == Qt.CheckState.Checked] == left
    window.search.clear()


def test_background_work_never_touches_qt_from_its_thread(window):
    import threading
    import time

    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication

    from luxtunes.ui import background

    app = QApplication.instance()
    got, threads = [], []

    def work(i):
        threads.append(threading.current_thread() is threading.main_thread())
        if i == 3:
            raise OSError("disk asleep")
        return i

    gone = QObject()
    for i in range(20):
        background.run(lambda i=i: work(i), lambda result: got.append(result), window)
    background.run(lambda: 99, lambda result: got.append(("late", result)), gone)
    import shiboken6
    shiboken6.delete(gone)                # its owner is gone before the result comes back
    deadline = time.monotonic() + 10
    while len(got) < 20 and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    for _ in range(10):
        app.processEvents()
        time.sleep(0.01)
    assert sorted(r for r in got if isinstance(r, int)) == [i for i in range(20) if i != 3]
    assert any(isinstance(r, OSError) for r in got)     # an error is handed to `done`
    assert not any(isinstance(r, tuple) for r in got)   # dropped: the owner was gone
    assert not any(threads)                             # the work ran off the window's thread


def test_network_preferences_and_podcasts_window(window, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox

    from luxtunes.core import net, network_prefs, podcasts
    from luxtunes.ui.preferences import PreferencesDialog
    from test_podcasts import RSS

    app = QApplication.instance()
    conn = window.conn
    # Nothing is allowed at first: going online asks (here: "no").
    assert not any(network_prefs.all_allowed(conn).values())
    asked = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: asked.append(box.text()) or 0)
    assert not window._approve_internet("T", "Go?", "details", "Go", feature="lyrics")
    assert asked == ["Go?"]
    # Preferences → Network: turning one on asks to confirm; Cancel leaves it off.
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answers.pop(0))
    dialog = PreferencesDialog(conn, window, window.settings)
    lyrics = dialog.network_boxes["lyrics"]
    lyrics.setChecked(True)
    assert not lyrics.isChecked()
    lyrics.setChecked(True)
    assert lyrics.isChecked()
    assert "podcasts" not in dialog.network_boxes          # in Podcast Settings instead
    assert "asks first" in dialog.podcast_network_note.text()
    dialog._save()
    assert network_prefs.allowed(conn, "lyrics") and not network_prefs.allowed(conn, "updates")
    asked.clear()
    assert window._approve_internet("T", "Go?", "details", "Go", feature="lyrics")
    assert asked == []                                                # no question now
    # Every connection shows in the status bar.
    net._tell("https://feeds.example.org/rss")
    app.processEvents()
    assert "feeds.example.org" in window.statusBar().currentMessage()
    # File → Podcasts…: a subscription's episodes, to download by hand.
    feed_id, _ = podcasts.save_feed(conn, podcasts.parse_feed(RSS, "https://example.org/feed.xml"))
    window._show_podcast_window()
    app.processEvents()
    pods = window._podcast_window
    assert pods.feed_list.count() == 1 and pods.episode_list.topLevelItemCount() == 2
    first = pods.episode_list.topLevelItem(0)
    assert not first.icon(0).isNull() and pods.episode_list.headerItem().text(1) == "Episode"
    assert pods.unsubscribe_button.isEnabled()
    assert [a.text() for a in pods.feed_menu().actions() if a.text()] == [
        "Copy RSS Link", "Download All", "Unsubscribe…"]
    pods._copy_link()
    assert QApplication.clipboard().text() == "https://example.org/feed.xml"
    started = []
    monkeypatch.setattr(window, "_download_podcast_episodes", started.append)
    monkeypatch.setattr(window, "_approve_podcasts", lambda question: True)
    pods._clicked(first, 1)                                  # not on the circle: nothing
    assert started == []
    pods._clicked(first, 0)                                  # the circle: that episode
    assert started == [[podcasts.episodes(conn, feed_id)[0]["id"]]]
    asked = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(
        lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.Cancel))
    pods.unsubscribe_button.click()                          # asks first; Cancel keeps it
    assert asked and pods.feed_list.count() == 1
    pods.close()
    # The Podcasts section has the same three buttons along its bottom.
    from luxtunes.ui.widgets import SOURCE_MUSIC, SOURCE_PODCASTS
    window.show_source(SOURCE_PODCASTS)
    app.processEvents()
    bar = window.podcast_bar
    assert bar.isVisibleTo(window) and bar.label.text() == "1 podcast subscription"
    assert window.screen_bar.isAncestorOf(bar) and window.screen_bar.isVisibleTo(window)
    window.statusBar().clearMessage()                          # ("Connecting to…" above)
    assert window.summary_label.text().startswith("1 podcast subscription")
    assert bar.refresh.isEnabled() and bar.subscribe.isEnabled()
    window.show_source(SOURCE_MUSIC)
    assert not bar.isVisibleTo(window) and not window.screen_bar.isVisibleTo(window)


def test_sync_page_boxes_keep_their_size_and_tv_has_lists(window, tmp_path):
    from PySide6.QtWidgets import QApplication

    from luxtunes.core.ipod import device
    from luxtunes.ui.device_page import TABS
    from test_ipod_core import make_ipod

    app = QApplication.instance()
    mount, mounts = make_ipod(tmp_path)
    [ipod] = device.find_ipods(mounts)
    window._ipods[ipod.key] = ipod
    window.reload_library()
    window.sidebar.select_source(("device", ipod.key))
    app.processEvents()
    page = window.device_page
    # "All" and "Selected" leave the option boxes the same size (the lists keep their place).
    for tab, everything, chosen in (("Music", page.music_all, page.music_selected),
                                    ("Audiobooks", page.books_all, page.books_selected),
                                    ("Photos", page.photos_all, page.photos_selected)):
        page._show_tab(TABS.index(tab))
        if tab == "Photos":
            page.sync_photos.setChecked(True)
        frame = everything.parentWidget()
        chosen.setChecked(True)
        app.processEvents()
        size = frame.height()
        everything.setChecked(True)
        app.processEvents()
        assert frame.height() == size, tab
    # TV Shows: shows on the left, episodes on the right, and the search box works there.
    page._show_tab(TABS.index("TV Shows"))
    assert window.search.isEnabled() and window.search.placeholderText() == "Search TV Shows"
    page.sync_tv.setChecked(True)
    page.tv_scope.setCurrentText("selected shows")
    assert page.tv_shows.isEnabled() and page.settings.tv_scope == "selected shows"


def test_ipod_page_lossless_choice(window, tmp_path):
    from PySide6.QtWidgets import QApplication

    from luxtunes.core.ipod import device
    from test_ipod_core import make_ipod

    mount, mounts = make_ipod(tmp_path)
    [ipod] = device.find_ipods(mounts)
    window._ipods[ipod.key] = ipod
    window.reload_library()
    window.sidebar.select_source(("device", ipod.key))
    QApplication.instance().processEvents()
    page = window.device_page
    assert not page.lossless_format.isHidden() and not page.convert_note.isHidden()
    assert page.lossless_format.currentData() == "aac"            # as before, by default
    page.lossless_format.setCurrentIndex(page.lossless_format.findData("alac"))
    assert page.settings.lossless_format == "alac" and page.dirty


def test_ipod_page_shows_rockbox_and_repriseos(window, tmp_path):
    from PySide6.QtWidgets import QApplication

    from luxtunes.core.ipod import device
    from test_ipod_core import make_ipod

    mount, mounts = make_ipod(tmp_path)
    [plain] = device.find_ipods(mounts)
    window._ipods[plain.key] = plain
    window.reload_library()
    window.sidebar.select_source(("device", plain.key))
    QApplication.instance().processEvents()
    page = window.device_page
    assert page.summary_labels["Also Runs"].isHidden() and page.rockbox.isHidden()
    assert page.rockbox_originals.isHidden()
    (mount / ".rockbox").mkdir()
    (mount / "osos-cfw.bin").write_bytes(b"x")
    [both] = device.find_ipods(mounts)
    assert both.other_firmware == ["Rockbox", "RepriseOS"]
    window._ipods[both.key] = both
    window.sidebar.select_source(("device", both.key))
    QApplication.instance().processEvents()
    page.set_device(window.conn, both, page.record)
    assert page.summary_values["Also Runs"].text() == "Rockbox, RepriseOS"
    assert not page.summary_labels["Also Runs"].isHidden() and not page.rockbox.isHidden()
    assert page.rockbox.isChecked()                     # on by default
    # FLAC, Ogg, and Opus as they are, for Rockbox only: off by default, and
    # only with Rockbox's own option on.
    assert not page.rockbox_originals.isHidden() and not page.rockbox_originals.isChecked()
    page.rockbox_originals.setChecked(True)
    assert page.settings.rockbox_originals and "copied as they are" in page.convert_note.text()
    page.rockbox.setChecked(False)
    assert page.dirty and not page.settings.rockbox
    assert not page.rockbox_originals.isEnabled() and "converted" in page.convert_note.text()


def test_background_sync(window, tmp_path, monkeypatch):
    import time

    from PySide6.QtWidgets import QApplication, QMessageBox

    # The test library's songs have no files, so the sync lists them as problems;
    # don't let that message wait for a click.
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    from luxtunes.core import sounds
    played = []
    monkeypatch.setattr(sounds, "play_done_sound", lambda: played.append(True))

    from luxtunes.core.ipod import device
    pytest.importorskip("mutagen")
    from test_itdb import fake_ipod

    app = QApplication.instance()
    mount = fake_ipod(tmp_path)
    ipod = device.read_ipod(str(mount), "", "vfat")
    window._ipods[ipod.key] = ipod
    window.reload_library()
    window.sidebar.select_source(("device", ipod.key))
    app.processEvents()
    window._sync_device()
    assert "sync" in window.activity.tasks and "sync" in window.device_strip._rows
    deadline = time.time() + 60
    while window._sync_worker is not None and time.time() < deadline:
        app.processEvents()                 # the window stays usable while it syncs
        time.sleep(0.02)
    assert window._sync_worker is None
    detail = window.activity.tasks["sync"]["detail"] if "sync" in window.activity.tasks else ""
    assert "complete" in detail or "Sync" in detail
    assert played == [True]                                  # the "done" sound


def test_sync_symbol_draws_its_ring(window):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    from luxtunes.ui.widgets import draw_sync_arrows

    image = QImage(30, 30, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setPen(Qt.PenStyle.NoPen)          # as the sidebar leaves it
    draw_sync_arrows(painter, QColor("black"), 15, 15, 0)
    painter.end()
    assert image.pixelColor(15, 9).alpha() > 0       # top of the ring (an arc, not an arrowhead)
    assert image.pixelColor(15, 21).alpha() > 0      # bottom of the ring
    assert image.pixelColor(15, 15).alpha() == 0     # the middle stays empty


def test_display_missing(window, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import library
    from luxtunes.ui.track_model import NAME_COLUMN

    conn = window.conn
    ids = [r[0] for r in conn.execute("SELECT id FROM tracks ORDER BY id")]
    present = tmp_path / "here.mp3"
    present.write_bytes(b"x")
    library.set_location(conn, ids[0], str(present))            # this one's file exists
    with conn:
        conn.execute("UPDATE tracks SET tags_dirty = 1 WHERE id = ?", (ids[0],))   # but has unsaved edits
    window._broken_ids.add(ids[1])
    problems = window.library_problems()
    assert problems[ids[0]] == "Edits not saved to the file"
    assert problems[ids[1]] == "File not found"                 # a missing file wins over "didn't play"
    assert len(problems) == len(ids)

    window._display_missing()
    QApplication.instance().processEvents()
    assert window.dup_bar.isVisibleTo(window) and window.filter_label.text() == "Displaying Missing"
    assert window.model.rowCount() == len(ids)
    row = window.model.row_of(ids[0])
    tip = window.model.data(window.model.index(row, NAME_COLUMN), Qt.ItemDataRole.ToolTipRole)
    assert tip.startswith("Edits not saved")
    window._display_all()
    QApplication.instance().processEvents()
    assert not window.dup_bar.isVisibleTo(window) and window._current_source == ("library", "music")


def test_locate_one_then_find_the_rest(window, tmp_path, monkeypatch):
    import os

    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from luxtunes.core import library

    conn = window.conn
    tracks = library.load_tracks(conn)
    moved = tmp_path / "moved"
    moved.mkdir()
    for t in tracks:                                  # every file now lives in one new folder
        (moved / os.path.basename(t["location"])).write_bytes(b"x")
    first = tracks[0]
    target = str(moved / os.path.basename(first["location"]))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (target, ""))
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    assert window._locate_track(first)
    assert asked and "search for the remaining files in this location" in asked[0]
    for t in library.load_tracks(conn):
        assert t["location"] == str(moved / os.path.basename(t["location"])), t["name"]
        assert os.path.exists(t["location"])


def test_video_plays_inside_the_window(window):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    movie = {"id": 999, "name": "Film", "media_kind": "movie", "total_time": 60000}
    window._show_video(movie)
    app.processEvents()
    panel = window.video_panel
    assert window.showing_video() and not window.splitter.isVisible()
    assert window.toolbar.isVisible() and window.media_bar.isVisible()     # bars stay
    assert panel.controls.isVisible() and panel.close_button.isVisible()
    window._on_position(5000, 60000)
    assert panel.elapsed.text() == "0:05" and panel.remaining.text() == "-0:55"
    # The controls float over the picture, centered near the bottom.
    geo = panel.controls.geometry()
    assert abs(geo.center().x() - panel.width() // 2) <= 1 and geo.bottom() < panel.height()

    window._toggle_video_full_screen()
    app.processEvents()
    assert not window.toolbar.isVisible() and not window.menuBar().isVisible()
    panel._escape()                          # Esc leaves full screen first...
    app.processEvents()
    assert window.toolbar.isVisible() and window.showing_video()
    seen = []
    panel.close_requested.connect(lambda: seen.append(True))
    panel._escape()                          # ...then closes the video
    assert seen
    window._hide_video()
    app.processEvents()
    assert not window.showing_video() and window.splitter.isVisible()


def test_video_surface_paints_frames(window):
    from PySide6.QtGui import QColor, QImage

    surface = window.video_panel.surface
    surface.resize(200, 100)
    image = QImage(40, 40, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    surface.image = image
    shot = surface.grab().toImage()
    assert shot.pixelColor(100, 50) == QColor("red")        # picture, letterboxed in the middle
    assert shot.pixelColor(5, 50) == QColor("black")


def test_tv_shows_in_the_sidebar(window):
    from luxtunes.ui.widgets import SOURCE_TV_SHOWS

    window.conn.execute("UPDATE tracks SET media_kind = 'tvshow', show = 'Show' WHERE id = "
                        "(SELECT MIN(id) FROM tracks)")
    window.conn.commit()
    window.reload_library()
    window.show_source(SOURCE_TV_SHOWS)
    assert window.model.rowCount() == 1


def test_audio_cd_import(window, tmp_path, monkeypatch):
    import shutil

    from PySide6.QtWidgets import QApplication, QMessageBox

    from luxtunes.core import cd, library, organize
    from test_cd import fake_cdparanoia, musicbrainz_answer

    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    app = QApplication.instance()
    # A message box would wait forever for a click: record it and fail instead.
    popups = []
    for kind in ("warning", "information", "question"):
        monkeypatch.setattr(QMessageBox, kind,
                            staticmethod(lambda *args, **kw: popups.append(args[2:3]) or 0))
    organize.set_media_folder(window.conn, tmp_path / "Media")
    cd.set_insert_action(window.conn, "show")              # no question pops up in the test
    toc = cd.Toc(1, 2, [150, 300], 375)
    fake_cdparanoia(tmp_path, monkeypatch, [150, 75])
    monkeypatch.setattr(cd, "drives", lambda: ["/dev/sr9"])
    monkeypatch.setattr(cd, "audio_disc_present", lambda device: True)
    monkeypatch.setattr(cd, "read_toc", lambda device: toc)
    looked_up = []

    def fake_lookup(disc, *, approved, artwork=True):
        assert approved is True
        looked_up.append(disc.key)
        cd.apply_release(disc, musicbrainz_answer(disc.toc.disc_id()))
        return disc

    monkeypatch.setattr(cd, "lookup", fake_lookup)
    approvals = []
    monkeypatch.setattr(window, "_approve_internet", lambda *a, **k: approvals.append(a[0]) or True)
    before = library.count_tracks(window.conn, "music")

    window._scan_cds()                                      # the CD goes in
    key = "cd:/dev/sr9"
    assert key in window._discs and window._current_source == ("device", key)
    assert not looked_up and key not in window._lookups     # nothing online before you say so
    app.processEvents()                                     # "Look it up online?" (yes)
    assert approvals == ["Get Track Names"]
    window._lookups[key].wait(10_000)                       # the lookup runs in the background
    app.processEvents()
    assert not popups, popups
    assert window.views.currentWidget() is window.cd_page and looked_up == [key]
    assert not window.view_buttons[0].isVisible()           # no List/Grid/... on a CD's page
    page = window.cd_page
    assert page.table.rowCount() == 2 and page.table.item(0, 3).text() == "The Quay"
    assert window.sidebar.currentItem().text(0) == "The 1987"

    page.table.item(1, 3).setText("Money")                  # a correction before importing
    from luxtunes.core import sounds
    played = []
    monkeypatch.setattr(sounds, "play_done_sound", lambda: played.append(True))
    window._start_import(key)
    assert "import" in window.activity.tasks and window.sidebar.is_busy(key)
    assert page.import_button.text() == "Stop Importing"
    worker = window._import_worker
    assert worker.wait(60_000), "the import didn't finish"  # runs in the background
    app.processEvents()
    assert not popups, popups
    assert library.count_tracks(window.conn, "music") == before + 2
    names = {r[0] for r in window.conn.execute("SELECT name FROM tracks WHERE album = 'The 1987'")}
    assert names == {"The Quay", "Money"}
    assert played == [True]                                  # "done" sound, once
    assert not window.sidebar.is_busy(key) and page.import_button.text() == "Import CD"
    assert page.table.item(0, 1).icon().isNull() is False            # the green tick

    monkeypatch.setattr(cd, "audio_disc_present", lambda device: False)
    window._scan_cds()                                      # the CD comes out
    assert key not in window._discs and window._current_source[0] != "device"


def test_closed_window_stops_looking_for_devices(window):
    assert window._device_timer.isActive()
    window._cd_pending["cd:/dev/sr9"] = "ask"
    window.close()
    assert not window._device_timer.isActive() and not window._cd_pending
    window._discs["cd:/dev/sr9"] = object()  # a disc it still knew about...
    window._ask_import("cd:/dev/sr9")        # ...but a closed window never asks (no hang here)
    del window._discs["cd:/dev/sr9"]


def test_nothing_goes_online_when_you_say_no(window, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import cd, musicbrainz

    def no_network(*args, **kwargs):
        raise AssertionError("went online without asking")

    monkeypatch.setattr(cd, "_get", no_network)
    monkeypatch.setattr(musicbrainz, "_get", no_network)
    monkeypatch.setattr(window, "_approve_internet", lambda *a, **k: False)
    cd.set_insert_action(window.conn, "show")
    monkeypatch.setattr(cd, "drives", lambda: ["/dev/sr9"])
    monkeypatch.setattr(cd, "audio_disc_present", lambda device: True)
    monkeypatch.setattr(cd, "read_toc", lambda device: cd.Toc(1, 1, [150], 300))
    window._scan_cds()
    QApplication.instance().processEvents()
    assert not window._lookups and "cd:/dev/sr9" not in window._cd_pending
    assert window.cd_page.table.item(0, 3).text() == "Track 01"
    window.cd_page.lookup_button.click()                    # Get Track Names: asked again, no
    assert not window._lookups
    window._get_track_info_online([window.model.track_at(0)])
    assert window._song_lookup is None
    window.show_source(("library", "music"))
    QApplication.instance().processEvents()
    assert window.view_buttons[0].isVisible()               # back on a song list


def test_get_track_info_online(window, monkeypatch):
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

    from luxtunes.core import library, musicbrainz
    from luxtunes.ui import track_info_dialog

    track = window.model.track_at(0)
    asked = []
    monkeypatch.setattr(window, "_approve_internet", lambda *a, **k: asked.append(a[0]) or True)
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: 0))

    def fake_lookup(tracks, *, approved, progress=None, stop=None, artwork=True,
                    artwork_only=False):
        assert approved is True and tracks[0]["id"] == track["id"] and not artwork_only
        album = musicbrainz.AlbumProposal("Someone — Somewhere (2001)")
        album.songs.append(musicbrainz.SongProposal(tracks[0], [
            musicbrainz.Change("year", None, 2001),                    # a blank: ticked
            musicbrainz.Change("name", tracks[0]["name"], "Renamed")]))   # a replacement: not
        return musicbrainz.LookupResult(albums=[album])

    monkeypatch.setattr(musicbrainz, "lookup_songs", fake_lookup)
    shown = []

    def accept(dialog):
        shown.append(dialog.tree.topLevelItemCount())
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(track_info_dialog.TrackInfoDialog, "exec", accept)
    window._get_track_info_online([track])
    assert asked == ["Get Track Info Online"]
    window._song_lookup.wait(10_000)
    QApplication.instance().processEvents()
    assert shown == [1]
    saved = library.load_track(window.conn, track["id"])
    assert saved["year"] == 2001 and saved["name"] == track["name"]    # only the ticked change

    # Get Album Artwork: only covers are asked for, and only for songs without one.
    looked_up = []

    def fake_covers(tracks, *, approved, progress=None, stop=None, artwork=True,
                    artwork_only=False):
        looked_up.append((artwork_only, [t["id"] for t in tracks]))
        return musicbrainz.LookupResult()

    monkeypatch.setattr(musicbrainz, "lookup_songs", fake_covers)
    told = []
    monkeypatch.setattr(QMessageBox, "information",
                        staticmethod(lambda parent, title, text, *a: told.append(text)))
    window._get_album_artwork([dict(track, artwork_count=1)])
    assert told == ["This song already has artwork."] and not looked_up
    window._get_album_artwork([dict(track, artwork_count=0, album="Somewhere")])
    window._song_lookup.wait(10_000)
    QApplication.instance().processEvents()
    assert looked_up == [(True, [track["id"]])] and asked[-1] == "Get Album Artwork"
    assert told[-1] == "No covers were found for these albums."
    # The same three are in the File menu, for the songs selected.
    window.table.selectRow(0)
    window._update_file_menu()
    file_menu = window.menuBar().actions()[0].menu()
    for action in (window.track_info_action, window.album_artwork_action, window.lyrics_action):
        assert action.isEnabled() and action in file_menu.actions()


def test_track_info_boxes_tick_a_change_for_every_song(window):
    """Get Track Info Online: the Name box above the list ticks every song's
    new name at once (and back); it shows a dash while only some are ticked."""
    from PySide6.QtCore import Qt

    from luxtunes.core import musicbrainz
    from luxtunes.ui.track_info_dialog import TrackInfoDialog
    songs = [{"id": 1, "name": "Paper Kite"}, {"id": 2, "name": "Glass Harbor"}]
    album = musicbrainz.AlbumProposal("Example Band — Small Hours (2020)")
    for song in songs:
        album.songs.append(musicbrainz.SongProposal(song, [
            musicbrainz.Change("name", song["name"], song["name"].upper()),   # unticked
            musicbrainz.Change("genre", None, "Indie")]))                      # ticked
    dialog = TrackInfoDialog(musicbrainz.LookupResult(albums=[album]), window)
    names, genres = dialog.all_boxes["name"], dialog.all_boxes["genre"]
    assert names.checkState() == Qt.CheckState.Unchecked
    assert genres.checkState() == Qt.CheckState.Checked
    names.click()                                       # every new name
    assert dialog.chosen()[0] == {1: {"name": "PAPER KITE", "genre": "Indie"},
                                  2: {"name": "GLASS HARBOR", "genre": "Indie"}}
    genres.click()                                      # no genres
    assert all("genre" not in fields for fields in dialog.chosen()[0].values())
    dialog._by_kind["genre"][0].setCheckState(0, Qt.CheckState.Checked)
    assert genres.checkState() == Qt.CheckState.PartiallyChecked    # some: a dash
    genres.click()                                      # from a dash: all of them
    assert genres.checkState() == Qt.CheckState.Checked
    dialog.deleteLater()


def test_import_settings_dialogs(window):
    from luxtunes.core import encoders
    from luxtunes.ui.import_settings import CustomEncoderDialog, ImportSettingsDialog

    dialog = ImportSettingsDialog(encoders.ImportSettings(), window)
    assert dialog.setting.currentText() == "Custom..." and "320 kbps" in dialog.details.text()
    dialog.encoder.setCurrentIndex(dialog.encoder.findData(encoders.AAC))
    assert dialog.setting.currentText() == "Higher Quality (256 kbps)"
    assert [dialog.setting.itemText(i) for i in range(dialog.setting.count())][-1] == "Custom..."
    dialog.encoder.setCurrentIndex(dialog.encoder.findData(encoders.ALAC))
    assert dialog.setting.count() == 1
    dialog.error_correction.setChecked(True)
    result = dialog.result_settings()
    assert result.encoder == encoders.ALAC and result.error_correction

    custom = CustomEncoderDialog(encoders.ImportSettings(), window)
    custom.vbr.setChecked(True)
    assert custom.quality.isEnabled()
    custom.quality.setCurrentIndex(custom.quality.findData("Highest"))
    s = custom.result_settings()
    assert s.mp3_vbr and s.mp3_quality == "Highest" and s.setting == "Custom..."
    custom._defaults()
    assert not custom.vbr.isChecked() and custom.bit_rate.currentData() == 320


def test_smart_playlist_editor_reads_and_writes_itunes_rules(window):
    import json
    from pathlib import Path

    from luxtunes.core import smart
    from luxtunes.ui.smart_playlist_dialog import GroupBox, RuleRow, SmartPlaylistDialog

    blobs = json.loads((Path(__file__).parent / "fixtures" / "itunes_smart_playlists.json").read_text())
    nineties = smart.decode(bytes.fromhex(blobs["nineties"]["info"]),
                            bytes.fromhex(blobs["nineties"]["criteria"]))
    dialog = SmartPlaylistDialog(nineties, "90's Music", [], window)
    top = dialog.rules
    assert isinstance(top.items[0], RuleRow) and isinstance(top.items[1], GroupBox)
    assert top.items[0].field.currentText() == "Year" and top.items[0].op.currentText() == "is in the range"
    assert top.items[1].match.currentText() == "any"
    assert dialog.playlist() == nineties                     # unchanged when nothing was edited

    row = top.items[0]
    row.field.setCurrentIndex(row.field.findText("Artist"))   # the value box follows the field
    row.op.setCurrentIndex(row.op.findText("starts with"))
    row.editor.first.setText("The")
    top.add_group_after(row)
    assert len(top.items) == 3
    edited = dialog.playlist()
    assert edited.rules.rules[0] == smart.Rule(0x04, smart.S_STARTS, "The")
    assert isinstance(edited.rules.rules[1], smart.Group)
    top.remove(top.items[1])
    top.remove(top.items[1])
    assert not top.items[0].minus.isEnabled()                # the last rule can't be removed

    top25 = smart.decode(bytes.fromhex(blobs["top25"]["info"]), bytes.fromhex(blobs["top25"]["criteria"]))
    limited = SmartPlaylistDialog(top25, "Top 25 Most Played", [], window)
    assert limited.limit.isChecked() and limited.limit_value.value() == 25
    assert limited.limit_sort.currentText() == "most often played"
    assert limited.playlist() == top25

    dates = SmartPlaylistDialog(smart.SmartPlaylist(rules=smart.Group(False, [
        smart.Rule(0x10, smart.IN_LAST, amount=2, units=smart.WEEK)])), "x", [], window)
    editor = dates.rules.items[0].editor
    assert editor.first.value() == 2 and editor.units.currentText() == "weeks"


def test_new_and_edited_smart_playlists(window, monkeypatch):
    from PySide6.QtWidgets import QApplication, QDialog

    from luxtunes.core import library, smart
    from luxtunes.ui import smart_playlist_dialog

    app = QApplication.instance()
    every_song = smart.SmartPlaylist(rules=smart.Group(False, [smart.Rule(0x02, smart.S_CONTAINS, "")]))
    monkeypatch.setattr(smart_playlist_dialog.SmartPlaylistDialog, "exec",
                        lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(smart_playlist_dialog.SmartPlaylistDialog, "playlist", lambda self: every_song)
    window._new_smart_playlist()
    app.processEvents()
    source = window._current_source
    playlist = window._playlist_by_id(source[1])
    assert playlist["is_smart"] and window._current_smart_id() == playlist["id"]
    from PySide6.QtCore import Qt
    assert window.sidebar.currentItem().flags() & Qt.ItemFlag.ItemIsEditable      # renameable
    everything = library.load_tracks(window.conn)
    assert len(library.playlist_track_ids(window.conn, playlist["id"])) == len(everything)

    first = everything[0]
    only_one = smart.SmartPlaylist(rules=smart.Group(False, [smart.Rule(0x02, smart.S_IS, first["name"])]))
    monkeypatch.setattr(smart_playlist_dialog.SmartPlaylistDialog, "playlist", lambda self: only_one)
    window._edit_smart_playlist(playlist["id"])
    app.processEvents()
    assert [window.model.track_at(r)["name"] for r in range(window.model.rowCount())] == [first["name"]]

    # Live updating: a song renamed to match joins the list on show.
    other = everything[1]
    window._apply_info(other["id"], {"name": first["name"]}, None)
    QApplication.processEvents()
    window._refresh_shown_smart_playlist()
    assert window.model.rowCount() == 2


def test_things_that_cant_be_done_are_greyed_out(window):
    # Without opening any menu: Sync, Eject and playback items are already greyed.
    assert not window.sync_action.isEnabled()                 # no iPod plugged in
    assert not window.eject_action.isEnabled()                # nothing to eject
    assert not window.next_action.isEnabled()                 # nothing playing
    window._update_file_menu()
    assert not window.edit_smart_action.isEnabled()           # not on a smart playlist
    window._update_controls_menu()
    window._file_menu_closed()
    assert not window.sync_action.isEnabled() and not window.eject_action.isEnabled()
    window._discs["cd:/dev/sr0"] = object()                   # a CD goes in
    window._update_device_actions()
    assert window.eject_action.isEnabled() and window.eject_action.text() == "Eject Disc"
    del window._discs["cd:/dev/sr0"]
    window._update_device_actions()
    assert not window.eject_action.isEnabled()


def test_general_preferences_apply(window, monkeypatch):
    from PySide6.QtWidgets import QDialog

    from luxtunes.core import library
    from luxtunes.ui import preferences, theme
    from luxtunes.ui.track_model import ENABLED_COLUMN

    window.conn.execute("UPDATE tracks SET media_kind = 'movie' WHERE id = (SELECT MIN(id) FROM tracks)")
    window.conn.commit()
    dialog = preferences.PreferencesDialog(window.conn, window, window.settings)
    dialog.library_name.setText("Test Library")
    dialog.show_movies.setChecked(False)
    dialog.list_text.setCurrentIndex(1)                      # Large
    dialog.grid_view.setCurrentIndex(1)                      # Light
    dialog.list_checkboxes.setChecked(False)
    dialog.source_icons.setChecked(False)
    dialog._save()
    window._apply_appearance()
    assert library.library_name(window.conn) == "Test Library"
    assert window.windowTitle() == "LuxTunes — Test Library"
    labels = []
    stack = [window.sidebar.topLevelItem(i) for i in range(window.sidebar.topLevelItemCount())]
    while stack:
        item = stack.pop()
        labels.append(item.text(0))
        assert item.icon(0).isNull()                         # no source icons
        stack.extend(item.child(i) for i in range(item.childCount()))
    assert "Movies" not in labels
    assert "TV Shows" in labels                              # shown even with no TV shows
    assert window.table.isColumnHidden(ENABLED_COLUMN)
    assert window.table.verticalHeader().defaultSectionSize() == 23
    assert theme.grid_colors["grid_title"] == theme.GRID_LIGHT["grid_title"]


def test_check_for_updates(window, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox

    from luxtunes.core import updater

    calls = []
    monkeypatch.setattr(updater, "latest_release", lambda *, approved: calls.append(approved) or
                        updater.Release("0.0.1", "v0.0.1", "", "p",
                                        [updater.Asset("luxtunes-0.0.1-py3-none-any.whl", "u", 1)]))
    monkeypatch.setattr(window, "_approve_internet", lambda *a, **k: False)
    window._check_for_updates()
    assert calls == [] and window._update_worker is None     # said no: nothing went online
    shown = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: shown.append(a[2])))
    monkeypatch.setattr(window, "_approve_internet", lambda *a, **k: True)
    window._check_for_updates()
    window._update_worker.wait(10_000)
    QApplication.instance().processEvents()
    assert calls == [True] and "latest version" in shown[0]
    # A newer version, for a copy running from its source folder: points to git pull.
    window._on_update_found(updater.Release("99.0.0", "v99.0.0", "", "p", []))
    assert "git pull" in shown[-1]


def test_rating_takes_a_second_click(window, monkeypatch):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from luxtunes.ui.track_model import RATING_COLUMN, TrackRole

    table = window.table
    table.setColumnHidden(RATING_COLUMN, False)
    table.clearSelection()
    QApplication.processEvents()
    delegate = table.itemDelegateForColumn(RATING_COLUMN)
    index = table.model().index(0, RATING_COLUMN)
    rect = table.visualRect(index)
    star = table.fontMetrics().horizontalAdvance(delegate.STAR)
    third_star = QPoint(rect.left() + delegate.PADDING + int(star * 2.5), rect.center().y())

    def rating():
        return (table.model().data(index, TrackRole) or {}).get("rating") or 0

    def click(pos):
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=pos, delay=600)

    before = rating()
    # The click that brings the window to the front changes nothing.
    monkeypatch.setattr(delegate, "_window_was_in_front", lambda widget: False)
    click(third_star)
    assert rating() == before
    monkeypatch.setattr(delegate, "_window_was_in_front", lambda widget: True)
    table.clearSelection()
    click(third_star)                                   # first click: selects the song
    assert rating() == before and table.selectionModel().isRowSelected(0, index.parent())
    click(third_star)                                   # second click: sets the rating
    assert rating() == 60
    click(QPoint(rect.left() + 1, rect.center().y()))
    assert rating() == 0


def test_sync_warning_lists_the_songs_it_removes(window):
    from luxtunes.core.ipod.sync import Removal
    from luxtunes.ui.sync_confirm_dialog import SyncConfirmDialog

    removals = [Removal("Song B", "Artist B", "Album B", "Not in your sync settings"),
                Removal("Song A", "Artist A", "Album A", "Not in your LuxTunes library")]
    from PySide6.QtWidgets import QApplication

    dialog = SyncConfirmDialog("Test iPod", 5, removals, window)
    assert dialog.table.isHidden()
    dialog.show()
    QApplication.instance().processEvents()
    text = dialog.text                                   # all of it shows before expanding
    assert text.height() >= text.heightForWidth(text.width())
    dialog.details.setChecked(True)                      # Show Details
    assert not dialog.table.isHidden() and dialog.table.rowCount() == 2
    assert dialog.table.item(0, 1).text() == "Artist A"  # sorted by artist
    assert dialog.list_text().splitlines()[1] == \
        "Song A\tArtist A\tAlbum A\tNot in your LuxTunes library"
    dialog.details.setChecked(False)
    assert dialog.table.isHidden()
    QApplication.instance().processEvents()
    assert text.height() >= text.heightForWidth(text.width())
    dialog.deleteLater()


def test_eject_waits_while_the_ipod_is_busy(window, monkeypatch):
    import time
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication, QMessageBox

    from luxtunes.core.ipod import device

    ipod = SimpleNamespace(key="ipod", name="Test iPod", device="/dev/sdz1", mountpoint="/nowhere")
    window._ipods["ipod"] = ipod
    answers = ["DeviceBusy: target is busy", "DeviceBusy: target is busy", None]
    monkeypatch.setattr(device, "eject", lambda i: answers.pop(0))
    monkeypatch.setattr(window, "EJECT_WAIT_MS", 10)
    monkeypatch.setattr(window, "_scan_devices", lambda: None)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a[2])))
    window._eject_device("ipod")
    deadline = time.time() + 5
    while answers and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert not answers and not warnings                  # third try worked, no error shown
    assert "/dev/sdz1" in window._mount_ejected

    # Still busy after every try: the message names who's using it.
    monkeypatch.setattr(device, "eject", lambda i: "DeviceBusy: target is busy")
    monkeypatch.setattr(device, "users_of", lambda m: [(4242, "nemo", "/nowhere/iPod_Control")])
    window._eject_device("ipod")
    deadline = time.time() + 5
    while not warnings and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert "nemo (process 4242)" in warnings[0]
    del window._ipods["ipod"]


def test_starting_luxtunes_again_shows_the_open_window(window, tmp_path):
    import time

    from PySide6.QtWidgets import QApplication

    from luxtunes.ui import app as app_module

    name = app_module.server_name(tmp_path / "library.db")
    assert not app_module.tell_running_copy(name)              # nothing running yet
    app_module.listen_for_others(name, window)
    window.showMinimized()
    QApplication.processEvents()
    assert app_module.tell_running_copy(name)                  # the second start stops here
    deadline = time.time() + 5
    while window.isMinimized() and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert not window.isMinimized()
    window._stop_single_instance()                             # e.g. restarting after an update
    assert not app_module.tell_running_copy(name)


def test_unusable_menu_items_look_greyed_out(window):
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QApplication

    from dataclasses import replace
    palette = QApplication.instance().palette()
    for style in ("light", "dark", "material"):
        window._set_look(replace(window.look, style=style))
        palette = QApplication.instance().palette()
        for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                     QPalette.ColorRole.ButtonText):
            assert palette.color(QPalette.ColorGroup.Disabled, role) != \
                palette.color(QPalette.ColorGroup.Active, role)
    window._set_look(replace(window.look, style="light"))
    assert not window.eject_action.isEnabled()               # and Eject is one of them


def test_media_keys(window, monkeypatch):
    from PySide6.QtWidgets import QApplication

    calls = []
    monkeypatch.setattr(window.player, "next", lambda: calls.append("next"))
    monkeypatch.setattr(window, "_start_in_current_list", lambda: calls.append("start"))
    window._media_play_pause()                               # nothing playing: starts the list
    assert calls == ["start"]
    window._media_action("next")
    window._media_action("next")                             # the same press by a second route
    assert calls == ["start", "next"]
    window._last_media_action = ("", 0.0)

    volume = window.volume.value()
    window._toggle_mute()
    assert window.volume.value() == 0
    window._toggle_mute()
    assert window.volume.value() == volume

    # The desktop's side (MPRIS): what it reads, and its requests.
    mpris = window._mpris
    assert mpris is not None, "the MPRIS player couldn't be created"
    assert mpris.status() == "Stopped"
    song = {"id": 7, "name": "Rovers", "artist": "The 1987", "album": "The 1987",
            "total_time": 254000}
    monkeypatch.setattr(type(window.player), "current", property(lambda self: song))
    data = mpris.metadata()
    assert data["xesam:title"] == "Rovers" and data["xesam:artist"] == ["The 1987"]
    assert data["mpris:length"] == 254_000_000
    if mpris.active:                                         # a desktop session is running
        from PySide6.QtDBus import QDBusConnection, QDBusInterface
        from luxtunes.ui import mpris as mpris_module
        player = QDBusInterface(mpris.service, mpris_module.PATH,
                                mpris_module.PLAYER_INTERFACE, QDBusConnection.sessionBus())
        player.call("Next")
        QApplication.processEvents()
        assert calls[-1] == "next"
        mpris.changed()                                      # mustn't raise


def test_podcasts_and_audiobooks(window):
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import library
    from luxtunes.ui import get_info
    from luxtunes.ui.widgets import SOURCE_AUDIOBOOKS, SOURCE_MUSIC, SOURCE_PODCASTS

    tracks = window.model.visible_tracks()
    # Get Info → Options → Media Kind offers both; picking one ticks their defaults.
    dialog = get_info.InfoDialog(window.conn, tracks, 0, window._apply_info, window)
    kinds = [dialog.media_kind.itemData(i) for i in range(dialog.media_kind.count())]
    assert "podcast" in kinds and "audiobook" in kinds
    dialog.media_kind.setCurrentIndex(kinds.index("podcast"))
    dialog._kind_picked(0)
    assert dialog.bookmarkable.isChecked() and dialog.skip_shuffle.isChecked()
    # A movie remembers its position but still shuffles.
    dialog.bookmarkable.setChecked(False)
    dialog.skip_shuffle.setChecked(False)
    dialog.media_kind.setCurrentIndex(kinds.index("movie"))
    dialog._kind_picked(0)
    assert dialog.bookmarkable.isChecked() and not dialog.skip_shuffle.isChecked()
    # Music never remembers its position: the box is unticked and greyed.
    dialog.media_kind.setCurrentIndex(kinds.index("music"))
    dialog._kind_picked(0)
    assert not dialog.bookmarkable.isChecked() and not dialog.bookmarkable.isEnabled()
    dialog.reject()

    library.update_track_fields(window.conn, tracks[0]["id"], {"media_kind": "podcast"})
    library.update_track_fields(window.conn, tracks[1]["id"], {"media_kind": "audiobook"})
    window.reload_library()
    labels = [window.sidebar.topLevelItem(0).child(i).text(0)
              for i in range(window.sidebar.topLevelItem(0).childCount())]
    assert "Podcasts" in labels and "Audiobooks" in labels
    window._set_view_mode("grid")
    window.show_source(SOURCE_PODCASTS)
    QApplication.processEvents()
    assert window.model.rowCount() == 1
    assert window.grid.tab_keys() == ["podcasts", "podcast_categories", "unplayed"]
    window.show_source(SOURCE_AUDIOBOOKS)
    window._refresh_views()
    assert window.grid.tab_keys() == ["books", "authors", "book_categories"]
    window.grid.set_grouping("authors")
    window._update_summary()
    assert "author" in window.summary_label.text()
    window.show_source(SOURCE_MUSIC)
    assert window.grid.tab_keys() == ["albums", "artists", "genres", "composers"]
    window.show_source(SOURCE_AUDIOBOOKS)
    assert window.grid.grouping == "authors"                 # the tab you picked last
    from luxtunes.ui.widgets import SOURCE_MOVIES, SOURCE_TV_SHOWS
    window.show_source(SOURCE_MOVIES)
    assert window.grid.tab_keys() == ["movies", "movie_genres"]
    window.show_source(SOURCE_TV_SHOWS)
    assert window.grid.tab_keys() == ["shows", "tv_genres"]
    window._set_view_mode("list")


def test_cd_do_nothing_and_no_lookup_question(window, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import cd

    asked = []
    monkeypatch.setattr(window, "_approve_internet", lambda *a, **k: asked.append(a[0]) or False)
    monkeypatch.setattr(window, "_ask_import", lambda key: asked.append("import?"))
    monkeypatch.setattr(cd, "drives", lambda: ["/dev/sr9"])
    monkeypatch.setattr(cd, "audio_disc_present", lambda device: True)
    monkeypatch.setattr(cd, "read_toc", lambda device: cd.Toc(1, 1, [150], 300))
    before = window._current_source
    cd.set_insert_action(window.conn, "nothing")
    window._scan_cds()
    QApplication.processEvents()
    assert "cd:/dev/sr9" in window._discs                     # in the sidebar under Devices
    assert window._current_source == before and asked == []  # but no jump and no questions
    # "Don't ask again" for the lookup: the next CD skips straight to the import question.
    del window._discs["cd:/dev/sr9"]
    cd.set_insert_action(window.conn, "ask")
    cd.set_ask_lookup(window.conn, False)
    window._scan_cds()
    QApplication.processEvents()
    assert asked == ["import?"]
    window.cd_page.lookup_button.click()                     # the button still asks
    assert asked[-1] == "Get Track Names"
    cd.set_ask_lookup(window.conn, True)
    del window._discs["cd:/dev/sr9"]


def test_checkboxes_are_easy_to_see_in_both_themes(window):
    from PySide6.QtWidgets import QApplication

    from luxtunes.ui import theme

    app = QApplication.instance()
    from dataclasses import replace
    for style in theme.STYLES:
        window._set_look(replace(window.look, style=style, auto_accent=False))
        colors = theme.build_colors(style, *window.look.of(style))
        sheet = app.styleSheet()
        assert f"border: 1px solid {colors['indicator_border']}" in sheet
        assert ("check-dark.svg" if colors["light"] else "check-light.svg") in sheet
        window.grab()                                       # draws with the new style
    window._set_look(replace(window.look, style="light"))


def _fake_phone(tmp_path):
    from luxtunes.core.android.device import Phone

    storage = tmp_path / "phone" / "Internal shared storage"
    storage.mkdir(parents=True)
    return Phone(str(tmp_path / "phone"), "Google", "Pixel 7", "TESTSERIAL",
                 {"Internal shared storage": str(storage)})


def test_a_phone_shows_up_and_syncs(window, tmp_path, monkeypatch):
    import time

    from PySide6.QtWidgets import QApplication

    from luxtunes.core.android import device as android_device
    from luxtunes.ui.widgets import SOURCE_MUSIC

    from PySide6.QtWidgets import QMessageBox

    from luxtunes.core import sounds

    # The test library's songs aren't real files: the sync lists them as problems.
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a[2])))
    monkeypatch.setattr(sounds, "play_done_sound", lambda: False)
    phone = _fake_phone(tmp_path)
    monkeypatch.setattr(android_device, "mounted_names", lambda folder=None: {"mtp:host=x"})
    monkeypatch.setattr(android_device, "find_phones", lambda folder=None: [phone])
    window._scan_devices()
    assert phone.key in window._phones
    assert window.sidebar.select_source(("device", phone.key))
    QApplication.processEvents()
    page = window.device_page
    assert page.is_android and not page.picture.isVisible() and page.storage.isVisible()
    assert page.delete_unselected.isVisible() and page.delete_unselected.isChecked()
    space, page._space = page._space, None               # while the phone is being measured
    page._refresh_plan()
    assert page.warning.text() == "Measuring what is on the phone…"
    page._space = space
    page._refresh_plan()
    assert window.sync_action.isEnabled() and "Pixel 7" in window.sync_action.text()
    assert window.eject_action.text() == "Eject Phone"

    window._sync_device(phone)
    deadline = time.time() + 30
    while window._sync_worker is not None and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.02)
    assert window._sync_worker is None
    root = tmp_path / "phone" / "Internal shared storage" / "LuxTunes"
    assert (root / "library.db").is_file()
    assert (root / "LuxTunes Media").is_dir()

    # A rename in the sidebar sticks, even after the phone is seen again.
    window._on_device_renamed(phone.key, "My Phone")
    window._phones.clear()
    window._phone_names = set()
    window._scan_devices()
    assert window._device_name(window._phones[phone.key]) == "My Phone"

    # Unplugged: it leaves the sidebar, and the music library is shown.
    monkeypatch.setattr(android_device, "mounted_names", lambda folder=None: set())
    monkeypatch.setattr(android_device, "find_phones", lambda folder=None: [])
    window._scan_devices()
    QApplication.processEvents()
    assert not window._phones and window._current_source == SOURCE_MUSIC


def test_ejecting_a_phone_doesnt_open_it_again(window, tmp_path, monkeypatch):
    from luxtunes.core.android import device as android_device

    phone = _fake_phone(tmp_path)
    window._phones[phone.key] = phone
    ejected, opened = [], []
    monkeypatch.setattr(android_device, "eject", lambda p: ejected.append(p) or None)
    monkeypatch.setattr(android_device, "unmounted_phones", lambda: [phone.uri])
    monkeypatch.setattr(android_device, "mount", lambda uri: opened.append(uri))
    monkeypatch.setattr(window, "_scan_devices", lambda: None)
    window._eject_device(phone.key)
    assert ejected == [phone]
    window._auto_mount_phones()
    assert opened == []


def _wait_for_adding(window, seconds=30):
    import time

    from PySide6.QtWidgets import QApplication

    deadline = time.time() + seconds
    while window._add_worker is not None and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.02)
    assert window._add_worker is None


def test_adding_a_folder_runs_in_the_background_and_can_be_stopped(window, tmp_path, monkeypatch):
    import threading

    from luxtunes.core import add_files, library

    folder = tmp_path / "lots"
    for i in range(5):
        song = folder / f"Artist {i}" / f"{i:02d} song.mp3"
        song.parent.mkdir(parents=True)
        song.write_bytes((b"\xff\xfb\x90\x64" + b"\x00" * 413) * 30)
    before = library.count_tracks(window.conn, "music")
    # The third file is slow (e.g. a drive that stalls): stopping still works.
    real_add_file = add_files.add_file
    reached = threading.Event()

    def slow(conn, path, *a, **k):
        if "02 song" in path:
            reached.set()
            stop = k.get("stop") or a[-1]
            stop.wait(10)
            raise add_files.AddStopped()
        return real_add_file(conn, path, *a, **k)

    monkeypatch.setattr(add_files, "add_file", slow)
    window._add_paths([str(folder)])
    assert reached.wait(10)
    assert window.status_line.row.key == "add"           # the window stays usable meanwhile
    window._stop_task("add")
    _wait_for_adding(window)
    assert library.count_tracks(window.conn, "music") == before + 2      # the first two stay
    monkeypatch.setattr(add_files, "add_file", real_add_file)
    from PySide6.QtWidgets import QMessageBox
    told = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: told.append(a[2])))
    window._add_paths([str(folder)])                     # again: carries on from there
    _wait_for_adding(window)
    assert library.count_tracks(window.conn, "music") == before + 5
    assert told == ["Added 3 items to your library. 2 files were skipped because they are "
                    "already in your library."]


def test_playlist_deletions_from_a_phone_are_asked_about(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    answers = []

    class FakeWorker:
        def answer(self, ok):
            answers.append(ok)

    window._sync_worker = FakeWorker()
    window._sync_name = "Pixel 7"
    shown = []

    chosen = []

    def fake_exec(box):
        shown.append(box.text())
        chosen.append(next(b for b in box.buttons() if b.text() == "Keep Playlists"))
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: chosen[-1])
    window._confirm_phone_deletions(["Road Trip"])
    window._sync_worker = None
    assert answers == [False] and "Road Trip" in shown[0]


def test_playlists_a_sync_deleted_leave_the_sidebar(window):
    """A phone sync deletes playlists from its own connection: the sidebar
    drops them however the sync ends, and a leftover row is never a dead end."""
    from luxtunes.core import db, library
    from luxtunes.core.ipod.sync import SyncReport
    names = lambda: {window.sidebar.topLevelItem(i).child(j).text(0)
                     for i in range(window.sidebar.topLevelItemCount())
                     for j in range(window.sidebar.topLevelItem(i).childCount())}
    first = library.create_playlist(window.conn, "On-The-Go 1")
    second = library.create_playlist(window.conn, "On-The-Go 2")
    window.reload_library()
    window.sidebar.select_source(("playlist", first))
    db_path = window.conn.execute("PRAGMA database_list").fetchone()[2]
    other = db.connect(db_path)                         # as the sync's own connection
    library.delete_playlist(other, first)
    other.close()
    window._sync_ipod, window._sync_name = None, "Pixel 7"
    window._sync_finished(SyncReport(cancelled=True))   # e.g. "Don't Sync" after the question
    assert "On-The-Go 1" not in names() and window._current_source != ("playlist", first)
    # A row left from before still goes away when it's clicked or right-clicked.
    other = db.connect(db_path)
    library.delete_playlist(other, second)
    other.close()
    assert "On-The-Go 2" in names()
    window._show_sidebar_menu(("playlist", second), window.mapToGlobal(window.rect().center()))
    assert "On-The-Go 2" not in names()


def test_each_screen_keeps_its_sort_and_scroll_position(window):
    import time

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import library
    from luxtunes.ui.track_model import NAME_COLUMN
    from luxtunes.ui.widgets import SOURCE_MUSIC
    with window.conn:
        window.conn.executemany(
            "INSERT INTO tracks (persistent_id, name, artist, album, media_kind) "
            "VALUES (?, ?, 'Many', 'Songs', 'music')",
            [(f"FEED{i:012X}", f"Song {i:03d}") for i in range(300)])
    mix = library.create_playlist(window.conn, "Mix")
    library.add_to_playlist(window.conn, mix, [1, 2])
    window.reload_library()
    window.sidebar.select_source(SOURCE_MUSIC)
    window._set_view_mode("list")
    header = window.table.horizontalHeader()
    header.setSortIndicator(NAME_COLUMN, Qt.SortOrder.DescendingOrder)   # a click on Name
    assert window.model.sort_state() == (NAME_COLUMN, Qt.SortOrder.DescendingOrder)

    def settle():
        end = time.time() + 1.2
        while time.time() < end:
            QApplication.processEvents()

    settle()                                                   # the list is laid out
    window.table.verticalScrollBar().setValue(120)
    assert window.table.verticalScrollBar().value() == 120

    window.sidebar.select_source(("playlist", mix))
    settle()
    assert window.model.sort_state()[0] == -1                 # the playlist keeps its own order
    window.sidebar.select_source(SOURCE_MUSIC)
    settle()
    assert window.model.sort_state() == (NAME_COLUMN, Qt.SortOrder.DescendingOrder)
    assert header.sortIndicatorSection() == NAME_COLUMN
    assert window.table.verticalScrollBar().value() == 120
    # The sort is kept for next time LuxTunes opens too.
    assert window.settings.value("sort/list/library/music") == "name desc"


def test_a_phone_remembers_where_it_syncs_to(window, tmp_path):
    from PySide6.QtWidgets import QApplication

    from luxtunes.core.android import sync as android_sync
    from luxtunes.core.android.device import Phone

    for name in ("Internal shared storage", "SD card"):
        (tmp_path / "p" / name).mkdir(parents=True)
    phone = Phone(str(tmp_path / "p"), "Moto", "One", "SER2",
                  {n: str(tmp_path / "p" / n) for n in ("Internal shared storage", "SD card")})
    window._phones[phone.key] = phone
    window.reload_library()
    assert window.sidebar.select_source(("device", phone.key))
    QApplication.processEvents()
    page = window.device_page
    assert page.storage.currentData() == "Internal shared storage"     # new phone: its own
    assert not (page.sync_movies.isChecked() or page.sync_books.isChecked())   # music only
    page.storage.setCurrentIndex(page.storage.findData("SD card"))
    record = android_sync.load_record(window.conn, phone)
    assert (record.settings.android_storage, record.settings.android_storage_kind) == \
        ("SD card", "removable")                                        # saved, no Apply
    assert not page.dirty
    page.set_device(window.conn, phone, record)                         # seen again later
    assert page.storage.currentData() == "SD card"
    del window._phones[phone.key]


def test_closing_during_a_sync_asks_then_stops_safely_first(window, monkeypatch):
    from PySide6.QtGui import QCloseEvent
    from PySide6.QtWidgets import QApplication, QMessageBox

    stops, closes = [], []

    class FakeWorker:
        def stop(self):
            stops.append(True)

        def deleteLater(self):
            pass

    window._sync_worker = FakeWorker()
    window._sync_name = "Pixel 7"
    window.activity.start_task("sync", "Syncing", "…", "Stop syncing")
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    asked = []
    monkeypatch.setattr(QMessageBox, "warning",
                        staticmethod(lambda *a, **k: asked.append(a[2]) or answers.pop(0)))
    # No: nothing happens, the sync carries on.
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted() and not stops and "sync" in asked[0].lower()
    # Yes: the sync is told to stop; the window waits for it.
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted() and stops == [True] and window._closing_after_sync
    # The sync has stopped and saved: now LuxTunes closes.
    monkeypatch.setattr(window, "close", lambda: closes.append(True))
    window._sync_thread_done()
    QApplication.processEvents()
    assert closes == [True] and window._sync_worker is None
    window._closing_after_sync = False


def test_paste_artwork_into_several_songs(window, monkeypatch):
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication, QMessageBox

    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    QApplication.clipboard().setImage(image)
    window.show_source(("library", "music"))
    tracks = [window.model.track_at(r) for r in range(min(2, window.model.rowCount()))]
    calls = []
    monkeypatch.setattr(window, "_start_tag_writes", lambda: None)   # files: not here
    monkeypatch.setattr(QMessageBox, "question",
                        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    menu = window._song_menu(tracks, tracks[0], "x", lambda: None)
    paste = next(a for a in menu.actions() if a.text() == "Paste Artwork")
    assert paste.isEnabled()
    window._paste_artwork(tracks)
    calls = window._tag_jobs                     # queued for writing in the background
    assert [c[0] for c in calls] == [t["id"] for t in tracks]
    assert len(calls[0][1]) == 1 and calls[0][1] == calls[-1][1]       # the same picture
    window._tag_jobs = []


def test_get_info_writes_files_in_the_background(window, tmp_path, monkeypatch):
    pytest.importorskip("mutagen")
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import library
    from luxtunes.core.tags import UNCHANGED

    conn = window.conn
    tracks = window.model.visible_tracks()[:2]
    for n, t in enumerate(tracks):
        song = tmp_path / f"s{n}.mp3"
        song.write_bytes((b"\xff\xfb\x90\x64" + b"\x00" * 413) * 30)
        library.set_location(conn, t["id"], str(song))
    for t in tracks:                              # what Multiple Item Information's OK does
        assert window._queue_info(t["id"], {"genre": "Ambient"}, None, UNCHANGED) is None
    assert library.load_track(conn, tracks[0]["id"])["genre"] == "Ambient"   # saved at once
    window._start_tag_writes()
    worker = window._tag_worker
    assert worker is not None
    worker.wait(20_000)
    for _ in range(50):
        QApplication.instance().processEvents()
        if window._tag_worker is None:
            break
    assert window._tag_worker is None
    assert not library.load_track(conn, tracks[0]["id"])["tags_dirty"]      # written


def test_the_ipod_page_shows_only_what_the_model_can_do(window, tmp_path):
    from PySide6.QtWidgets import QApplication

    from luxtunes.core.ipod import device, models
    from test_ipod_core import make_ipod

    mount, mounts = make_ipod(tmp_path)
    [ipod] = device.find_ipods(mounts)
    ipod.identity = models.identify("", "120a")                  # iPod nano (1st generation)
    ipod.model_name = ipod.identity.name
    window._ipods[ipod.key] = ipod
    window.reload_library()
    assert window.sidebar.select_source(("device", ipod.key))
    QApplication.processEvents()
    page = window.device_page
    assert page.hidden_tabs() == {"Movies", "TV Shows"}
    assert page.picture.family == "nano_1" and page.picture.shape["body"][2] < 60   # a slim nano
    page.picture.grab()                                                            # draws
    assert page.model_note.text().startswith("This iPod does not play videos")
    assert page.sync_button.isEnabled()
    page.set_syncing(ipod.key)                                   # while it syncs: Stop Sync
    assert page.sync_button.text() == "Stop Sync" and page.sync_button.isEnabled()
    stops = []
    page.stop_requested.connect(lambda: stops.append(True))
    page.sync_button.click()
    assert stops and page.sync_button.text() == "Stopping…" and not page.sync_button.isEnabled()
    page.set_syncing(None)
    assert page.sync_button.text() == "Sync" and page.sync_button.isEnabled()
    ipod.identity = models.Identity("touch", models.FAMILIES["touch"])   # can't be synced
    page.set_device(window.conn, ipod, page.record)
    assert not page.sync_button.isEnabled() and "cannot sync" in page.model_note.text()
    del window._ipods[ipod.key]


def test_equalizer_window_and_song_presets(window, monkeypatch):
    from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

    from luxtunes.core import equalizer, library
    from luxtunes.ui import equalizer_window, get_info

    app = QApplication.instance()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window._toggle_equalizer()                            # View > Show Equalizer
    eq = window._eq_window
    assert eq.isVisible() and window.equalizer_action.shortcut().toString() == "Ctrl+T"
    app.processEvents()
    eq.grab()
    eq.on.setChecked(True)
    assert window.eq_settings.on
    eq._picked(eq.presets.findData("Rock"))
    assert eq.bands[0].value() == 5.0 and window.eq_settings.preset == "Rock"
    eq.bands[9].slider.setValue(-30)                      # -3 dB: now Manual
    assert window.eq_settings.preset == equalizer.MANUAL
    assert eq.presets.currentText() == equalizer.MANUAL
    assert window.eq_settings.current.bands[9] == -3.0

    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("My Rock", True))
    eq._picked(eq.presets.findData(eq.MAKE))
    assert window.eq_settings.preset == "My Rock" and eq.presets.currentText() == "My Rock"

    # A song with its own preset; renaming and deleting the preset follow through.
    track_id = window.model.visible_tracks()[0]["id"]
    window._apply_info(track_id, {"equalizer": "My Rock"}, None, get_info.UNCHANGED)
    assert library.load_track(window.conn, track_id)["equalizer"] == "My Rock"
    edit = equalizer_window.EditPresetsDialog(eq)
    edit.list.setCurrentRow(window.eq_settings.names().index("My Rock"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Loud Rock", True))
    edit._rename()
    assert library.load_track(window.conn, track_id)["equalizer"] == "Loud Rock"
    edit._delete()
    assert library.load_track(window.conn, track_id)["equalizer"] is None
    assert "Loud Rock" not in window.eq_settings.names()
    edit.accept()

    # Get Info offers the presets, for one song and for several.
    tracks = window.model.visible_tracks()
    dialog = get_info.InfoDialog(window.conn, tracks, 0, window._apply_info, window,
                                 presets=window.eq_settings.names())
    dialog.equalizer.setCurrentIndex(dialog.equalizer.findData("Jazz"))
    dialog._ok()
    assert library.load_track(window.conn, tracks[0]["id"])["equalizer"] == "Jazz"
    multi = get_info.MultiInfoDialog(window.conn, tracks[:2], window._apply_info, window,
                                     presets=window.eq_settings.names())
    multi.checks["equalizer"].setChecked(True)
    multi.getters["equalizer"] = lambda: "Pop"
    multi.checks["volume_adjustment"].setChecked(True)
    multi.getters["volume_adjustment"] = lambda: 40
    multi._ok()
    for t in tracks[:2]:
        saved = library.load_track(window.conn, t["id"])
        assert saved["equalizer"] == "Pop" and saved["volume_adjustment"] == 40

    window._toggle_equalizer()                            # Ctrl+T again hides it
    assert not eq.isVisible()

    # Volume Adjustment snaps to None when dragged near the middle.
    slider = get_info.VolumeSlider()
    slider.slider.setValue(4)
    slider.slider.sliderMoved.emit(4)
    assert slider.value() == 0
    slider.slider.setValue(30)
    slider.slider.sliderMoved.emit(30)
    assert slider.value() == 30

    window._eq_save_timer.timeout.emit()                  # saves the settings
    assert equalizer.load(window.conn).on


def test_equalizer_reads_audio_buffers():
    from PySide6.QtCore import QByteArray
    from PySide6.QtMultimedia import QAudioBuffer, QAudioFormat

    import numpy as np

    from luxtunes.ui import eq_output

    fmt = QAudioFormat()
    fmt.setSampleRate(44100)
    fmt.setChannelCount(1)
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    raw = np.array([0, 16384, -32768, 32767], dtype=np.int16).tobytes()
    buffer = QAudioBuffer(QByteArray(raw), fmt)
    block = eq_output.samples(buffer)
    assert block.shape == (4, 2) and block.dtype == np.float32
    assert block[1, 0] == 0.5 and block[2, 1] == -1.0


def test_now_playing_bar_and_mini_player(window):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from luxtunes.ui import theme

    app = QApplication.instance()
    model = window.model
    first = model.visible_tracks()[0]
    model.set_now_playing(first["id"])
    row = model.row_of(first["id"])
    for column in (1, 3):                                 # the whole row, not just the name
        assert model.index(row, column).data(Qt.ItemDataRole.ForegroundRole) == \
            theme.now_playing_color()                     # the accent, as in the app
    assert model.index(row + 1, 1).data(Qt.ItemDataRole.ForegroundRole) is None
    window.grab()
    model.set_now_playing(None)

    from PySide6.QtGui import QAction
    texts = [a.text() for a in window.findChildren(QAction)]    # the menu items
    assert "Pop-Out Player" in texts and "Mini Player" in texts
    window._open_mini_player()
    mini = window._mini_player
    app.processEvents()
    assert mini.isVisible()
    mini.grab()
    window._on_volume(40)
    assert mini.volume.value() == 40
    # A long artist/album line scrolls; a short one stays still.
    mini.subtitle.setText("An Artist With A Long Name — An Album Title Far Too Long To Fit " * 3)
    app.processEvents()
    assert mini.subtitle._overflows() and mini.subtitle._timer.isActive()
    mini.subtitle._step()
    mini.subtitle._step()
    assert mini.subtitle._offset == 2
    mini.grab()
    mini.subtitle.setText("Short")
    assert not mini.subtitle._timer.isActive()
    mini.restore_button.click()                            # back to the full window
    app.processEvents()
    assert window._mini_player is None and window.isVisible()
    assert window.isMaximized()                            # the whole screen, not its old size


def test_shuffle_and_repeat_are_remembered(window):
    from luxtunes.ui.player import REPEAT_OFF, REPEAT_ONE

    window._set_shuffle(True)
    window._set_repeat(REPEAT_ONE)
    window.player.shuffle = False                     # as a fresh start would be
    window.player.repeat = REPEAT_OFF
    window._restore_settings()                        # what a restart does
    assert window.player.shuffle and window.shuffle_button.isChecked()
    assert window.shuffle_action.isChecked()
    assert window.player.repeat == REPEAT_ONE and window.repeat_actions[REPEAT_ONE].isChecked()
    window.settings.setValue("repeat", "nonsense")    # a bad stored value: back to off
    window._restore_settings()
    assert window.player.repeat == REPEAT_OFF


def test_trash_failures_say_why(window, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    from luxtunes.core import library, trash

    tracks = window.model.visible_tracks()[:2]
    library.set_location(window.conn, tracks[0]["id"], str(tmp_path / "gone.avi"))
    tracks[0]["location"] = str(tmp_path / "gone.avi")
    calls = iter([QMessageBox.StandardButton.Yes])
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: next(calls))
    shown = []

    def fake_exec(box):
        shown.append(box.text() + "\n" + box.informativeText())
        for button in box.buttons():                   # choose "Move to Trash"
            if button.text() == "Move to Trash":
                box.clickedButton = lambda b=button: b
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(trash, "move_to_trash", lambda location: (
        (trash.MISSING, "") if "gone" in location else (trash.NO_TRASH, "Trashing not supported")))
    window._delete_tracks(tracks)
    report = shown[-1]
    assert "could not be found at" in report and "gone.avi" in report
    assert "has no Trash LuxTunes can use" in report
    for t in tracks:
        assert library.load_track(window.conn, t["id"]) is None



def test_edit_menu_cut_copy_paste_and_undo(window, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    import os

    from luxtunes.core import library, organize, trash
    from luxtunes.ui.widgets import SOURCE_MUSIC, SOURCE_PODCASTS

    conn = window.conn
    warnings = []
    # Undoing a pasted copy trashes the file LuxTunes made; here it's just removed.
    monkeypatch.setattr(trash, "move_to_trash", lambda location: os.remove(location))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warnings.append(a[2]))
    organize.set_media_folder(conn, tmp_path / "Media")
    playlists = {p["name"]: p for p in library.load_playlists(conn)}
    empty, smart_list = playlists["Empty Playlist"], playlists["My Top Rated"]

    window.show_source(SOURCE_MUSIC)
    song = window.model.visible_tracks()[0]
    real = tmp_path / "song.mp3"
    real.write_bytes(b"\xff\xfb\x90\x64" + b"\x00" * 413)
    library.set_location(conn, song["id"], str(real))
    window.reload_library()
    window.show_source(SOURCE_MUSIC)
    row = window.model.row_of(song["id"])
    window.table.selectRow(row)

    # Copy, then Paste into Music: nothing happens (no message either).
    window._copy_songs()
    count = library.count_tracks(conn, "music")
    window._paste_songs()
    assert library.count_tracks(conn, "music") == count and not warnings

    # Paste into a playlist; Undo / Redo name it.
    window.show_source(("playlist", empty["id"]))
    window._paste_songs()
    assert library.playlist_track_ids(conn, empty["id"]) == {song["id"]}
    window._update_edit_menu()
    assert window.undo_action.text() == f"Undo Copy “{song['name']}”"
    window._undo()
    assert library.playlist_track_ids(conn, empty["id"]) == set()
    window._update_edit_menu()
    assert window.redo_action.text() == f"Redo Copy “{song['name']}”"
    window._redo()
    assert library.playlist_track_ids(conn, empty["id"]) == {song["id"]}

    # Smart playlists take nothing.
    window.show_source(("playlist", smart_list["id"]))
    before = library.playlist_track_ids(conn, smart_list["id"])
    window._paste_songs()
    assert library.playlist_track_ids(conn, smart_list["id"]) == before and not warnings

    # Copy into Podcasts: a new podcast copy of the file; the original stays in Music.
    window.show_source(SOURCE_PODCASTS)
    window._paste_songs()
    podcasts = library.load_tracks(conn, media_kind="podcast")
    assert len(podcasts) == 1 and podcasts[0]["location"] != str(real)
    assert library.load_track(conn, song["id"])["media_kind"] == "music"
    window._undo()                                           # the copy goes again
    assert library.load_tracks(conn, media_kind="podcast") == []

    # Cut (or drag) into Podcasts: the song itself becomes a podcast.
    window.show_source(SOURCE_MUSIC)
    window.table.selectRow(window.model.row_of(song["id"]))
    window._copy_songs(cut=True)
    window.show_source(SOURCE_PODCASTS)
    window._paste_songs()
    assert library.load_track(conn, song["id"])["media_kind"] == "podcast"
    window._undo()
    assert library.load_track(conn, song["id"])["media_kind"] == "music"

    # Dragged to Audiobooks and back onto Music.
    window._on_tracks_dropped(("library", "audiobook"), [song["id"]])
    assert library.load_track(conn, song["id"])["media_kind"] == "audiobook"
    window._on_tracks_dropped(SOURCE_MUSIC, [song["id"]])
    assert library.load_track(conn, song["id"])["media_kind"] == "music"
    assert library.load_tracks(conn, media_kind="audiobook") == []

    # A song can't go into TV Shows (not a video): it says why.
    window._put_songs(("library", "tvshow"), [library.load_track(conn, song["id"])], move=True)
    assert warnings and "is not a video file" in warnings[-1]

    # Deleting from the library (keeping the file) can be undone.
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)

    def keep_files(box):
        for button in box.buttons():
            if button.text() == "Keep Files":
                box.clickedButton = lambda b=button: b
        return 0

    monkeypatch.setattr(QMessageBox, "exec", keep_files)
    window.show_source(SOURCE_MUSIC)
    window._delete_tracks([library.load_track(conn, song["id"])])
    assert library.load_track(conn, song["id"]) is None
    window._undo()
    assert library.load_track(conn, song["id"]) is not None
    assert song["id"] in library.playlist_track_ids(conn, empty["id"])

    # Select All / Select None.
    window.table.setFocus()
    window._select_all()
    assert len(window._selected_rows()) == window.model.rowCount()
    window.table_clear_selection()
    assert window._selected_rows() == []


def test_help_guides(window):
    from PySide6.QtWidgets import QApplication

    from luxtunes.ui.help_topics import GUIDES

    window._show_help()
    help_window = window._help_window
    QApplication.instance().processEvents()
    assert help_window.isVisible() and help_window.topics.count() == len(GUIDES)
    help_window.show_topic("Equalizer")
    assert "Show Equalizer" in help_window.page.toPlainText()
    help_window.search.setText("trash")                   # narrows the list
    shown = [help_window.topics.item(i).text() for i in range(help_window.topics.count())
             if not help_window.topics.item(i).isHidden()]
    assert "Deleting songs" in shown and "Equalizer" not in shown
    help_window.search.setText("zzzz nothing")
    assert "No help topics" in help_window.page.toPlainText()
    help_window.close()


def test_sleep_timer(window, monkeypatch):
    from datetime import datetime, timedelta

    from PySide6.QtWidgets import QApplication

    from luxtunes.ui import sleep_timer

    popup = sleep_timer.SleepTimerPopup(60, window)
    assert popup.minutes == 60 and len(popup.choices) == 6
    expected = sleep_timer.clock(datetime.now() + timedelta(minutes=240))
    assert popup.choices[4].end_text() == expected
    popup.deleteLater()

    window._sleep_timer_dialog()                         # grows up from above the moon
    QApplication.instance().processEvents()
    popup = window._sleep_popup
    moon_top = window.sleep_button.mapToGlobal(window.sleep_button.rect().topLeft()).y()
    assert popup.isVisible() and popup.geometry().bottom() < moon_top   # just above the moon
    popup.choices[1].click()                             # 30 minutes; the pop-up closes
    QApplication.instance().processEvents()
    assert not popup.isVisible()
    assert window.sleep_timer.active and window.sleep_button.isChecked()   # lit while it runs
    assert "30m" in window.sleep_button.toolTip() or "29m" in window.sleep_button.toolTip()
    assert window.sleep_off_action.isVisible()
    window._sleep_popup_closed_at = 0.0
    window.sleep_button.click()                          # clicking it turns it off
    assert not window.sleep_timer.active and not window.sleep_button.isChecked()
    assert not window.sleep_button.isHidden()            # the moon is always there
    assert sleep_timer.left_text(30) == "1m" and sleep_timer.left_text(3900) == "1:05"


def test_each_library_section_remembers_its_view(window):
    from luxtunes.ui.widgets import SOURCE_MOVIES, SOURCE_MUSIC

    window.show_source(SOURCE_MUSIC)
    assert window.view_mode == "list"                     # Music: List by default
    window.show_source(SOURCE_MOVIES)
    assert window.view_mode == "grid"                     # the others: Grid
    window._set_view_mode("album")
    window.show_source(SOURCE_MUSIC)
    assert window.view_mode == "list"
    window.show_source(SOURCE_MOVIES)
    assert window.view_mode == "album"
    window.show_source(SOURCE_MUSIC)


def test_popout_lyrics_and_playback_preferences(window, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from luxtunes.ui.preferences import PreferencesDialog, appearance

    track = window.model.visible_tracks()[0]
    window.table.selectRow(0)
    monkeypatch.setattr(window, "_lyrics_for", lambda t: "First line\nSecond line")
    window._open_art_window()
    art = window._art_window
    art.lyrics_button.click()                             # lyrics over the art
    QApplication.instance().processEvents()
    assert art.lyrics_view.isVisible() and "Second line" in art.lyrics_view.toPlainText()
    assert window.settings.value("popout_lyrics", type=bool)
    art.set_lyrics("")
    assert "No lyrics" in art.lyrics_view.toPlainText()
    art.close()
    assert track

    dialog = PreferencesDialog(window.conn, window, window.settings)
    assert not dialog.crossfade.isChecked() and not dialog.sound_check.isChecked()   # off
    dialog.crossfade.setChecked(True)
    dialog.crossfade_seconds.setValue(15)
    assert not hasattr(dialog, "gapless")                 # always gapless, unless crossfading
    from PySide6.QtWidgets import QGroupBox, QLabel
    groups = {box.title() for box in dialog.findChildren(QGroupBox)
              if box.objectName() == "prefsGroup"}
    assert {"Sound", "While Playing", "LuxTunes Media folder location", "Adding Files",
            "Converting"} <= groups
    hints = {label.text() for label in dialog.findChildren(QLabel)
             if label.objectName() == "hintNote"}
    assert "Plays songs at about the same volume." in hints
    dialog._save()
    look = appearance(window.settings)
    assert look["crossfade"] and look["crossfade_seconds"] == 15
    window._apply_appearance()
    assert window.player.crossfade_seconds == 15 and window.player.gapless


def test_the_next_song_is_known_in_advance(window):
    from luxtunes.ui.player import REPEAT_ALL, REPEAT_OFF

    player = window.player
    tracks = window.model.visible_tracks()
    for t in tracks:
        t.setdefault("location", "/nowhere")
    import luxtunes.ui.player as player_module
    real = player_module.find_file
    player_module.find_file = lambda location: location
    try:
        player._context = list(tracks)
        player._order = list(range(len(tracks)))
        player._pos = len(tracks) - 1                       # the last song
        player._shuffle = False
        player._repeat = REPEAT_OFF
        assert player._peek_next() is None                  # the end
        player._repeat = REPEAT_ALL
        assert player._peek_next() == ("order", 0, tracks[0])
        player.up_next = [tracks[1]]
        assert player._peek_next() == ("queue", 0, tracks[1])
    finally:
        player_module.find_file = real
        player.up_next = []
        player._repeat = REPEAT_OFF
        player._context, player._order, player._pos = [], [], -1


def test_gapless_album_songs_are_never_crossfaded(window, monkeypatch):
    """With crossfade on, the next song of the same album, both marked "Part of
    a gapless album", is readied with no fade: it starts as this one ends."""
    from luxtunes.ui import player as player_module
    from luxtunes.ui.player import gapless_pair
    one = {"id": 1, "album": "Live Set", "artist": "Example Band", "part_of_gapless_album": 1,
           "location": "/one.mp3"}
    two = dict(one, id=2, location="/two.mp3")
    assert gapless_pair(one, two)
    assert not gapless_pair(one, dict(two, part_of_gapless_album=0))
    assert not gapless_pair(one, dict(two, album="Another Album"))
    assert not gapless_pair(one, dict(two, artist="Other Band"))
    assert not gapless_pair(dict(one, album=""), dict(two, album=""))
    player = window.player
    monkeypatch.setattr(player, "crossfade_seconds", 6)
    monkeypatch.setattr(player, "_current", one)
    monkeypatch.setattr(player, "_transition", None)
    monkeypatch.setattr(player, "_ended", False)
    for following, fade_at in ((two, None), (dict(two, album="Another Album"), 300_000 - 6000)):
        player._transition = None
        monkeypatch.setattr(player, "_peek_next", lambda f=following: ("order", 1, f))
        player._maybe_prepare_next(299_000, 300_000)
        assert player._transition["fade_at"] == fade_at
        player._drop_transition()
    player._transition = None


def test_report_a_problem(window, monkeypatch, tmp_path):
    """Help → Report a Problem…: the report shows with the library's names taken
    out; Copy copies it; E-mail… saves it and hands it to the e-mail program."""
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication, QMessageBox

    from luxtunes.core import report, sync_log
    from luxtunes.ui import report_dialog
    from luxtunes.ui.report_dialog import ReportDialog
    folder = tmp_path / "Sync logs"
    folder.mkdir()
    name = window.model.visible_tracks()[0]["name"]
    (folder / "LuxTunes log.txt").write_text(f"starting '{name}'\n")
    monkeypatch.setattr(sync_log, "folder_of", lambda conn: folder)
    assert any(item.text() == "Report a Problem…" for menu in window.menuBar().actions()
               if menu.menu() for item in menu.menu().actions())
    dialog = ReportDialog(window.conn, window)
    shown = dialog.preview.toPlainText()
    assert "starting '<name>'" in shown and name not in shown.split("=====", 1)[1]
    dialog._copy()
    assert QApplication.clipboard().text() == dialog.text()
    sent, opened, told = [], [], []
    monkeypatch.setattr(report_dialog.shutil, "which", lambda name: "/usr/bin/xdg-email")
    monkeypatch.setattr(report_dialog.sys, "platform", "linux")
    monkeypatch.setattr(report_dialog.subprocess, "Popen", lambda args: sent.append(args))
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url)))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a: told.append(a[2])))
    dialog._email()
    [args] = sent
    attached = args[args.index("--attach") + 1]
    assert args[-1] == report.ADDRESS and open(attached).read() == dialog.text()
    assert "attached" in told[0]
    dialog.close()


def test_the_sidebar_scrolls_while_a_drag_is_held_at_its_edge(window):
    """Dragging songs or a playlist: held near the bottom the sidebar scrolls
    down, near the top up, faster nearer the edge; in the middle it stays."""
    from PySide6.QtCore import QPoint

    from luxtunes.ui.widgets import DRAG_SCROLL_EDGE, Sidebar
    sidebar = Sidebar()
    sidebar.populate([{"id": n, "persistent_id": f"{n:016X}", "name": f"Playlist {n}",
                       "is_smart": 0, "is_folder": 0, "is_master": 0, "distinguished_kind": None,
                       "parent_persistent_id": None} for n in range(1, 80)], False, None)
    sidebar.resize(200, 300)
    sidebar.show()
    bar = sidebar.verticalScrollBar()
    assert bar.maximum() > 0
    height = sidebar.viewport().height()
    sidebar._follow_drag(QPoint(50, height // 2))                 # the middle: nothing
    assert not sidebar._drag_scroll_timer.isActive()
    sidebar._follow_drag(QPoint(50, height - 2))                  # at the bottom
    assert sidebar._drag_scroll_timer.isActive()
    sidebar._drag_scroll()
    sidebar._drag_scroll()
    assert bar.value() > 0
    fast = sidebar._drag_speed(QPoint(50, height - 1))
    slow = sidebar._drag_speed(QPoint(50, height - DRAG_SCROLL_EDGE + 5))
    assert fast > slow > 0
    down = bar.value()
    sidebar._follow_drag(QPoint(50, 1))                           # at the top
    sidebar._drag_scroll()
    assert bar.value() < down
    sidebar._stop_drag_scroll()                                   # dropped, or left
    assert not sidebar._drag_scroll_timer.isActive()
    sidebar.close()


def test_restore_from_backup(window, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from luxtunes.core import backup, library

    conn = window.conn
    saved = backup.weekly(conn)
    before = library.count_tracks(conn, "music")
    first = window.model.visible_tracks()[0]
    library.delete_tracks(conn, [first["id"]])
    opened_in = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda parent, title, folder, kinds:
                        (opened_in.append(folder) or str(saved), kinds))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window._restore_backup()
    assert opened_in == [str(backup.folder_for(conn))]       # starts in the Backups folder
    assert library.count_tracks(conn, "music") == before     # the song is back
    kept = [p.name for p in backup.folder_for(conn).iterdir() if "before restore" in p.name]
    assert len(kept) == 1


def test_search_menu_queue_menu_and_short_column_titles(window):
    from luxtunes.core import library
    from luxtunes.ui.track_model import COLUMN_INDEX
    from luxtunes.ui.widgets import SOURCE_MUSIC
    with window.conn:
        window.conn.executemany(
            "INSERT INTO tracks (persistent_id, name, artist, album, media_kind) "
            "VALUES (?, ?, ?, ?, 'music')",
            [("BEEF000000000001", "Silk Threads Glowing", "Bright Harbor", "Dear Entropy"),
             ("BEEF000000000002", "Midnight Errands", "Paper Coast", "Bright Paper Eyes")])
    window.reload_library()
    window.sidebar.select_source(SOURCE_MUSIC)
    window.show_source(SOURCE_MUSIC)
    window.search.setText("bright")
    names = lambda: {t["name"] for t in window.model.visible_tracks()}
    assert {"Silk Threads Glowing", "Midnight Errands"} <= names()      # All: either tag
    window._search_scope_actions["artist"].trigger()
    assert names() == {"Silk Threads Glowing"}                         # Artist: Bright Harbor only
    window._search_scope_actions["album"].trigger()
    assert names() == {"Midnight Errands"}
    assert window.settings.value("search_scope") is None             # not kept after closing
    window._set_search_scope("all")
    window.search.clear()

    # Add to Queue plays next; Add to End of Queue after what's queued.
    a, b, c = window.model.visible_tracks()[:3]
    window.player.add_to_up_next([a])
    window.player.add_to_up_next([b], first=True)
    window.player.add_to_up_next([c])
    assert [t["id"] for t in window.player.up_next] == [b["id"], a["id"], c["id"]]
    window.player.remove_from_up_next([0, 1, 2])

    header = lambda key: window.model.headerData(COLUMN_INDEX[key], Qt_horizontal())
    assert (header("bpm"), header("disc_number"), header("track_number"),
            header("episode_number")) == ("BPM", "Disc #", "Track #", "Episode #")
    assert library.EDITABLE_TEXT_FIELDS >= {"show", "episode_id", "description"}


def Qt_horizontal():
    from PySide6.QtCore import Qt
    return Qt.Orientation.Horizontal


def test_video_tab_columns_per_section_art_viewer_and_mini_on_top(window, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import library
    from luxtunes.ui import get_info
    from luxtunes.ui.art_viewer import ArtViewer
    from luxtunes.ui.track_model import COLUMN_INDEX
    from luxtunes.ui.widgets import SOURCE_MOVIES, SOURCE_MUSIC
    with window.conn:
        window.conn.execute(
            "INSERT INTO tracks (persistent_id, name, media_kind, show, season, location) "
            "VALUES ('F11F000000000001', 'Pilot', 'tvshow', 'Narnia', 1, ?)",
            (str(tmp_path / "pilot.m4v"),))
    episode = library.load_tracks(window.conn, media_kind="tvshow")[0]
    song = window.model.visible_tracks()[0]
    # Saved the way Get Info saves: the library now, the file in the background.
    dialog = get_info.InfoDialog(window.conn, [episode, song], 0, window._queue_info, window)
    assert dialog.tabs.isTabVisible(dialog.video_tab)
    assert dialog.edits["show"].text() == "Narnia" and dialog.edits["season"].text() == "1"
    dialog.edits["episode_number"].setText("3")
    dialog.description.setPlainText("The beginning.")
    dialog._step(1)                                       # saves, then shows the song
    assert not dialog.tabs.isTabVisible(dialog.video_tab)
    dialog.reject()
    window._tag_jobs.clear()                              # (the test episode has no file)
    saved = library.load_track(window.conn, episode["id"])
    assert saved["episode_number"] == 3 and saved["description"] == "The beginning."

    # Each Library section keeps its own columns; Movies starts with the usual ones.
    window.show_source(SOURCE_MUSIC)
    genre = COLUMN_INDEX["genre"]
    window.table.setColumnHidden(genre, True)
    window.show_source(SOURCE_MOVIES)
    assert not window.table.isColumnHidden(genre)
    window.show_source(SOURCE_MUSIC)
    assert window.table.isColumnHidden(genre)
    window.table.setColumnHidden(genre, False)

    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage
    image = QImage(40, 30, QImage.Format.Format_RGB32)          # a real picture, made here
    image.fill(QColor("darkred"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    png = bytes(data)
    viewer = ArtViewer(png, "Album — Artist")
    assert viewer.has_image() and viewer.windowTitle() == "Album — Artist"
    viewer.grab()
    viewer.close()
    window.art.set_image(png, caption="Album — Artist")
    assert window.art.data == png
    window._view_full_size_art()
    QApplication.processEvents()
    assert any(isinstance(w, ArtViewer) for w in window.findChildren(ArtViewer))

    window._open_mini_player()                            # on top of other windows by default
    assert window._mini_player.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    window._mini_player.set_on_top(False)
    assert not window._mini_player.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    window._mini_player.restore_button.click()
    QApplication.processEvents()


def test_dragging_several_songs_shows_a_small_icon_with_a_count(window):
    from luxtunes.ui.album_view import drag_icon
    for count in (2, 48, 12000):
        icon = drag_icon(count)
        assert not icon.isNull() and icon.width() <= 64 and icon.height() <= 64
    sharp = drag_icon(5, 2.0)
    assert sharp.width() == 112 and sharp.devicePixelRatio() == 2.0


def test_lyrics_from_lrclib_are_saved_and_the_sung_line_is_highlighted(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from luxtunes.core import library, lrc, lyrics_online
    from luxtunes.ui.artwork_window import ArtworkWindow
    timed = "[00:01.00]Hello there\n[00:05.00]Second line\n[00:09.00]Last line\n"
    song = window.model.visible_tracks()[0]
    library.update_track_fields(window.conn, song["id"], {"lyrics": ""})
    told = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: told.append(a[2])))
    result = lyrics_online.LyricsResult(
        found={song["id"]: lyrics_online.Found(plain=lrc.plain(timed), timed=timed)},
        not_found=["Another"])
    monkeypatch.setattr(window, "_start_tag_writes", lambda: None)    # (test songs have no files)
    window._save_found_lyrics(result, {song["id"]: ""})
    assert window._tag_jobs == [(song["id"], window_unchanged())]
    window._tag_jobs.clear()
    saved = library.load_track(window.conn, song["id"])
    assert saved["lyrics"] == lrc.plain(timed) and saved["synced_lyrics"] == timed
    assert "added to 1 song" in told[0] and "no lyrics for 1 of the 2" in told[0]

    art = ArtworkWindow()
    art.resize(400, 400)
    art.show()
    art.set_lyrics_shown(True)
    art.set_lyrics(saved["lyrics"], saved["synced_lyrics"])
    art.update_position(6000, 12000)
    assert art._line == 1                                   # "Second line" is lit
    assert "Second line" in art.lyrics_view.toPlainText()
    art.update_position(9500, 12000)
    assert art._line == 2
    art.set_follow(False)                                   # Preferences: highlighting off
    assert art._timed == [] and "[00:" not in art.lyrics_view.toPlainText()
    assert "Second line" in art.lyrics_view.toPlainText()
    art.set_follow(True)
    assert art._line == 2
    art.set_lyrics("Plain words only")                      # untimed: shown as before
    assert art._timed == [] and "Plain words only" in art.lyrics_view.toPlainText()
    art.close()


def test_the_playing_songs_file_is_written_when_it_stops(window, monkeypatch):
    from luxtunes.core.tags import UNCHANGED
    song = window.model.visible_tracks()[0]
    window.player._current = song                         # as if it were playing
    try:
        assert window.player.busy_track_ids() == {song["id"]}
        window._tag_jobs = [(song["id"], UNCHANGED)]
        window._start_tag_writes()
        assert window._tag_jobs == [] and window._tag_worker is None    # not written under the player
        assert window._deferred_tag_jobs == [(song["id"], UNCHANGED)]
    finally:
        window.player._current = None
    started = []
    monkeypatch.setattr(window, "_start_tag_writes", lambda: started.append(list(window._tag_jobs)))
    window._release_deferred_tags()                        # it stopped: now it's written
    assert started == [[(song["id"], UNCHANGED)]] and window._deferred_tag_jobs == []
    window._tag_jobs = []


def test_changing_the_search_changes_what_plays_next(window):
    """With Preferences → Playback → Playback follows search on (it is off at
    first: a search then leaves what plays next alone)."""
    from luxtunes.ui.widgets import SOURCE_MUSIC
    player = window.player
    window.sidebar.select_source(SOURCE_MUSIC)
    window.show_source(SOURCE_MUSIC)
    everything = window.model.visible_tracks()
    assert len(everything) >= 3
    song = everything[1]
    window.search.setText(song["name"])
    filtered = window.model.visible_tracks()
    assert len(filtered) < len(everything)
    # Playing from the filtered list (set up by hand: the test songs have no files).
    player._context, player._order, player._pos = list(filtered), list(range(len(filtered))), 0
    player._current = filtered[0]
    window._playing_source, window._play_follows_search = window._current_source, True
    try:
        window.search.setText("")
        window.search.setText(song["name"])
        assert not window._search_follow_timer.isActive()  # off: what plays next stays
        window.settings.setValue("prefs/follow_search", True)
        window.search.clear()
        assert window._search_follow_timer.isActive()      # waits until you stop typing
        window._follow_search()
        assert len(player._context) == len(everything)     # the whole list again
        assert player._context[player._order[player._pos]]["id"] == filtered[0]["id"]
        player._shuffle = True
        window.search.setText(song["name"])
        window._follow_search()                            # narrowed again, reshuffled
        assert player._order[player._pos] == player._order[0]
        assert sorted(player._order) == list(range(len(player._context)))
        assert player._context[player._order[0]]["id"] == filtered[0]["id"]
    finally:
        player._shuffle = False
        player._current = None
        player._context, player._order, player._pos = [], [], -1
        window._play_follows_search = False
        window.settings.remove("prefs/follow_search")
        window.search.clear()


def test_the_selection_follows_the_playing_song_until_you_select_another(window):
    from luxtunes.ui.widgets import SOURCE_MUSIC
    player = window.player
    window.sidebar.select_source(SOURCE_MUSIC)
    window.show_source(SOURCE_MUSIC)
    songs = window.model.visible_tracks()
    assert len(songs) >= 3
    window._playing_source = window._current_source
    try:
        # Playing the first song, selected: the next song takes the selection along.
        player._current = songs[0]
        window.table.selectRow(0)
        assert window._focus_on_playing
        player._current = songs[1]
        window._on_track_started(songs[1])
        assert window.table.currentIndex().row() == window.model.row_of(songs[1]["id"])
        # You select another song: a new song leaves the selection where it is.
        window.table.selectRow(window.model.row_of(songs[0]["id"]))
        assert not window._focus_on_playing
        player._current = songs[2]
        window._on_track_started(songs[2])
        assert window.table.currentIndex().row() == window.model.row_of(songs[0]["id"])
        # Ctrl+L (or play) goes back to following it.
        window._go_to_current_song()
        assert window._focus_on_playing
    finally:
        player._current = None
        window._playing_source = None
        window.model.set_now_playing(None)


def test_pop_out_scales_quickly_while_resizing(window):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage

    from luxtunes.ui.artwork_window import ArtworkWindow
    from PySide6.QtWidgets import QApplication
    screen = QApplication.primaryScreen().geometry().size() * QApplication.primaryScreen().devicePixelRatio()
    side = max(screen.width(), screen.height()) * 2          # bigger than the screen
    image = QImage(side, side, QImage.Format.Format_RGB32)
    image.fill(QColor("navy"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    art = ArtworkWindow()
    art.resize(300, 300)
    art.show()
    art.show_track({"name": "Song"}, bytes(data))
    assert art._pixmap.width() < side                        # shrunk once to the screen
    art.resize(500, 500)
    QApplication.processEvents()
    assert art._shown_size[1] is False and art._smooth_timer.isActive()
    art._smooth_timer.stop()
    art._layout_children()                                   # settled: smooth
    assert art._shown_size[1] is True
    art.close()


def test_songs_on_an_ipod_from_another_computer_can_be_added(window, tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication, QMessageBox

    from luxtunes.core import library, tags
    from luxtunes.core.db import get_setting
    from luxtunes.core.ipod import import_songs
    path = tmp_path / "IPOD" / "iPod_Control" / "Music" / "F00" / "ABCD.mp3"
    path.parent.mkdir(parents=True)
    path.write_bytes((b"\xff\xfb\x90\x64" + b"\x00" * 413) * 40)
    tags.write_tags(str(path), {"name": "From Elsewhere", "artist": "Someone", "album": "Away"})
    song = import_songs.IPodSong(str(path), 0x1234, {"name": "From Elsewhere"},
                                 {"media_kind": "music", "play_count": 5, "rating": 100})
    ipod = SimpleNamespace(key="ipod:test", name="Other iPod", model_number="", serial="",
                           mountpoint=str(tmp_path / "IPOD"))
    window._ipods[ipod.key] = ipod
    from luxtunes.core import organize
    organize.set_media_folder(window.conn, tmp_path / "Media")       # never your real folder
    try:
        # Plugged in: offered; "Do Not Ask Again" is remembered for this iPod.
        monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: next(
            b for b in self.buttons() if b.text() == "Do Not Ask Again"))
        window._on_ipod_songs_found(ipod.key, [song], 0, asked=False)
        assert get_setting(window.conn, window._ipod_offer_key(ipod.key)) == "1"

        # From the menu, it's added: copied, with the iPod's plays and rating.
        window._import_ipod_songs(ipod, [song])
        assert window._ipod_import_key == ipod.key
        deadline = time.time() + 30
        while window._add_worker is not None and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.02)
        assert window._add_worker is None and window._ipod_import_key is None
        # It said so at the top left (a device's), not in the stats' place.
        assert "Added 1 song" in window.activity.tasks["device_add"]["detail"]
        assert "Added" not in window.activity.message
        window.activity.end_task("device_add")
        row = window.conn.execute("SELECT id FROM tracks WHERE persistent_id = ?",
                                  ("0000000000001234",)).fetchone()
        track = library.load_track(window.conn, row[0])
        assert track["name"] == "From Elsewhere" and track["play_count"] == 5
        assert track["rating"] == 100 and path.exists()
        assert track["location"].startswith(str(tmp_path / "Media"))

        # Checking an iPod and adding its songs each write a log. The iPod has no
        # song list, so its file is found as one it does not list, and left out
        # as a copy of the song just added; the log says so.
        from luxtunes.core import sync_log
        from luxtunes.ui.add_worker import IPodCheckWorker
        folder = sync_log.folder_of(window.conn)
        assert list(folder.glob("* Other iPod (adding songs).log"))
        found = []
        worker = IPodCheckWorker(window.conn.execute("PRAGMA database_list").fetchone()[2],
                                 ipod, name="Other iPod")
        worker.found.connect(lambda *args: found.append(args))
        worker.run()
        assert found == [(ipod.key, [], 0)]
        checks = list(folder.glob("* Other iPod (song check).log"))
        text = checks[0].read_text(encoding="utf-8") if checks else ""
        assert "1 a copy of a library song" in text
        assert "ABCD.mp3 (0:01, not in the database)" in text
    finally:
        del window._ipods[ipod.key]


def window_unchanged():
    from luxtunes.core.tags import UNCHANGED
    return UNCHANGED


def test_radio_screens(window, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from luxtunes.core import radio
    from luxtunes.ui.track_model import RADIO_FROM_COLUMN, RADIO_OPINION_COLUMN
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMenu
    from luxtunes.ui.widgets import SOURCE_MUSIC, SOURCE_RADIO, SOURCE_RADIO_LIKES
    app = QApplication.instance()
    monkeypatch.setattr(window.player, "play_queue", lambda tracks, start: None)   # no sound
    window._set_view_mode("list")
    window.show_source(SOURCE_RADIO)                         # before any radio: empty, bar shown
    app.processEvents()
    assert window.radio_bar.isVisible() and not window.radio_bar.save.isEnabled()
    track = window.conn.execute("SELECT id FROM tracks WHERE media_kind = 'music' LIMIT 1").fetchone()
    from luxtunes.core import library
    seed = library.load_track(window.conn, track[0])
    menu = window._song_menu([seed], seed, seed["name"], lambda: None)
    assert "Start Radio Mix" in [a.text() for a in menu.actions()]
    menu.deleteLater()
    window._start_radio("artist", seed)
    app.processEvents()
    assert window._current_source == SOURCE_RADIO and radio.current(window.conn) is not None
    assert not window.table.isColumnHidden(RADIO_OPINION_COLUMN)
    assert window.table.isColumnHidden(RADIO_FROM_COLUMN)
    window.grab()
    first = window.model.track_at(0)
    window._on_radio_opinion(first, "like")
    assert window.model.track_at(0)["radio_opinion"] == 1
    window._refresh_radio(discover=True)
    assert window.radio_bar.discover.isChecked()
    assert window.radio_bar.likes.text() == "Likes && Dislikes…"      # shows as "Likes & Dislikes…"
    removed = window.model.track_at(window.model.rowCount() - 1)
    if removed["id"] != first["id"]:
        window._remove_from_radio([removed["id"]])               # counts as not interested
    window._save_radio()                                     # Save Mix: under RADIO MIXES
    app.processEvents()
    assert window._current_source == SOURCE_RADIO
    assert window.radio_bar.save.text() == "Saved" and not window.radio_bar.save.isEnabled()
    window._save_radio()                                     # (once only)
    [mix] = radio.saved_mixes(window.conn)
    item = window.sidebar._item_for(("radio_mix", mix["id"]))
    assert item is not None and item.text(0) == radio.shown_name(mix["name"])
    window._on_mix_renamed(mix["id"], "Night Drive Radio")
    window._after_mix_renamed()
    assert radio.load_mix(window.conn, mix["id"])["name"] == "Night Drive"
    assert window.sidebar._item_for(("radio_mix", mix["id"])).text(0) == "Night Drive Radio"
    menu = QMenu()
    assert window._fill_source_menu(menu, ("radio_mix", mix["id"]))
    assert [a.text() for a in menu.actions()] == ["Rename…", "Delete"]
    menu.deleteLater()
    window.show_source(SOURCE_MUSIC)
    songs = radio.current(window.conn).track_ids
    window._start_radio("song", seed)                        # another radio meanwhile
    window.show_source(SOURCE_MUSIC)
    window.show_source(("radio_mix", mix["id"]))             # back to the saved mix's songs
    app.processEvents()
    assert window._current_source == SOURCE_RADIO
    assert radio.current(window.conn).title == "Night Drive Radio"
    assert radio.current(window.conn).track_ids == songs
    assert window.radio_bar.save.text() == "Saved"
    chosen = window.sidebar.currentItem()                    # highlighted, as a playlist is
    assert chosen.data(0, Qt.ItemDataRole.UserRole) == ("radio_mix", mix["id"])
    window.show_source(SOURCE_MUSIC)
    window.show_source(("radio_mix", mix["id"]))             # again: the same mix, not reset
    assert radio.current(window.conn).track_ids == songs
    window._show_radio_likes()
    app.processEvents()
    liked_or_not = 1 if removed["id"] == first["id"] else 2
    assert window._current_source == SOURCE_RADIO_LIKES and window.model.rowCount() == liked_or_not
    assert not window.table.isColumnHidden(RADIO_FROM_COLUMN)
    assert window.radio_bar.back.isVisible() and not window.radio_bar.likes.isVisible()
    window.grab()
    window.radio_bar.back.click()                            # Back to Radio Mix
    app.processEvents()
    assert window._current_source == SOURCE_RADIO
    assert window.radio_bar.likes.isVisible() and not window.radio_bar.back.isVisible()
    window._show_radio_likes()
    app.processEvents()
    window.table.selectAll()
    window._delete_selection()                               # back to neutral, not deleted
    assert window.model.rowCount() == 0 and library.load_track(window.conn, first["id"])
    window.show_source(("library", "music"))
    app.processEvents()
    assert not window.radio_bar.isVisible() and window.table.isColumnHidden(RADIO_OPINION_COLUMN)


def test_go_to_artist_and_album(window):
    """A song's right-click Go To opens its artist or album in Music's Grid view,
    without changing the view Music is set to."""
    from PySide6.QtWidgets import QApplication
    from luxtunes.core import library
    from luxtunes.ui.widgets import SOURCE_MUSIC, SOURCE_UP_NEXT
    app = QApplication.instance()
    window.sidebar.select_source(SOURCE_MUSIC)
    window._set_view_mode("list")
    window.show_source(SOURCE_UP_NEXT)
    app.processEvents()
    row = window.conn.execute("SELECT id FROM tracks WHERE media_kind = 'music' LIMIT 1").fetchone()
    seed = library.load_track(window.conn, row[0])
    for wanted, grouping in (("Go To Album", "albums"), ("Go To Artist", "artists")):
        menu = window._song_menu([seed], seed, seed["name"], lambda: None)
        go = next(a.menu() for a in menu.actions() if a.text() == "Go To")
        action = next(a for a in go.actions() if a.text().startswith(wanted))
        action.trigger()
        app.processEvents()
        menu.deleteLater()
        assert window._current_source == SOURCE_MUSIC and window.view_mode == "grid"
        assert window._drilled and window.grid.grouping == grouping
        assert window.model.row_of(seed["id"]) >= 0
    assert window.settings.value("view_mode/" + window._view_key()) == "list"
    window.grab()


def test_cancelling_podcasts(window, monkeypatch):
    """Cancel stops a refresh: the episodes it found are not downloaded."""
    class Stand_in:
        stopped = False

        def stop(self):
            self.stopped = True

        def deleteLater(self):
            pass
    worker = Stand_in()
    window._podcast_silent = True
    window._podcast_report = {"new": 1, "added": 0, "problems": [], "subscribed": None}
    window._podcast_downloads = [(1, "Example Show")]
    window._podcast_worker = worker
    window.podcast_bar.update_state(window.conn)
    assert window.podcast_bar.refresh.text() == "Cancel"          # Refresh becomes Cancel while downloading
    window._update_file_menu()
    assert window.refresh_podcasts_action.text() == "Cancel"
    started = []
    monkeypatch.setattr(window, "_download_podcast_episodes", lambda ids: started.append(ids))
    window.cancel_podcasts()
    assert worker.stopped
    window._feeds_done()                                     # the refresh thread ends
    assert not started and not window.podcasts_busy()
    assert "cancelled" in window.statusBar().currentMessage()
    assert window.podcast_bar.refresh.text() == "Refresh"


def test_devices_hides_with_nothing_plugged_in(window):
    """Devices goes with nothing plugged in, unless Wi-Fi sync is on: then it's
    there with no number, and opens Network Device."""
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import network_prefs
    from luxtunes.ui.widgets import NETWORK_DEVICE
    window.reload_library()
    assert window.devices_button.isHidden()                  # (the test window has none)
    network_prefs.set_allowed(window.conn, "wifi_sync", True)
    window.reload_library()
    assert not window.devices_button.isHidden() and window.devices_button.count == 0
    window.devices_button.click()
    QApplication.processEvents()
    assert window._current_source == ("device", NETWORK_DEVICE)
    assert window.views.currentWidget() is window.network_page
    network_prefs.set_allowed(window.conn, "wifi_sync", False)


def test_album_list_keeps_an_album_together_and_progress_shows(window):
    """Album List sorted by a column (Release Date, say) keeps each album's
    songs together; the Progress column says how far into an episode you are."""
    from PySide6.QtCore import Qt

    from luxtunes.ui.track_model import COLUMN_INDEX
    tracks = [
        {"id": 901, "name": "Show A 3", "album": "Show A", "artist": "A", "release_date": "2026-03-03",
         "media_kind": "podcast", "bookmarkable": 1, "bookmark_time": 300, "total_time": 1000},
        {"id": 902, "name": "Show B 2", "album": "Show B", "artist": "B", "release_date": "2026-03-02",
         "media_kind": "podcast", "play_count": 1, "total_time": 1000},
        {"id": 903, "name": "Show A 1", "album": "Show A", "artist": "A", "release_date": "2026-03-01",
         "media_kind": "podcast", "total_time": 1000},
    ]
    model = window.model
    model.set_tracks([dict(t) for t in tracks], COLUMN_INDEX["release_date"],
                     Qt.SortOrder.DescendingOrder)
    names = lambda: [model.track_at(i)["name"] for i in range(model.rowCount())]
    assert names() == ["Show A 3", "Show B 2", "Show A 1"]          # List: by date only
    model.set_group_albums(True)
    assert names() == ["Show A 3", "Show A 1", "Show B 2"]          # Album List: A together
    progress = COLUMN_INDEX["progress"]
    assert model.data(model.index(0, progress)) == "30%"
    assert model.data(model.index(2, progress)) == "Played"
    # Short albums get a taller last row in Album List, so their art fits. When
    # the list is sorted again, or goes back to List, every other row stays the
    # usual height (none picks up a tall height).
    table = window.table
    ROW_HEIGHT = table.normal_row_height()      # (Qt keeps rows at least as tall as the font needs)
    header = table.verticalHeader()
    table.set_album_mode(True)
    assert any(header.sectionSize(r) > ROW_HEIGHT for r in range(model.rowCount()))
    from PySide6.QtWidgets import QApplication
    for column in ("name", "release_date", "artist"):
        model.sort(COLUMN_INDEX[column], Qt.SortOrder.DescendingOrder)
        QApplication.processEvents()                    # (the heights are looked at again)
        tall = [r for r in range(model.rowCount()) if header.sectionSize(r) > ROW_HEIGHT]
        assert sorted(tall) == sorted(table._tall_rows)
    table.set_album_mode(False)
    model.set_group_albums(False)
    model.sort(COLUMN_INDEX["name"], Qt.SortOrder.AscendingOrder)
    QApplication.processEvents()
    assert all(header.sectionSize(r) == ROW_HEIGHT for r in range(model.rowCount()))


def test_podcast_settings_and_download_all(window, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import podcasts
    from luxtunes.ui.podcast_window import PodcastSettingsDialog
    dialog = PodcastSettingsDialog(window.conn, window)
    assert dialog.values() == (None, None)                       # off at first…
    assert dialog.unplayed_days.value() == 30 and dialog.played_days.value() == 7
    dialog.played_box.setChecked(True)                           # …with 30 and 7 offered
    dialog.played_days.setValue(3)
    dialog.accept()
    assert podcasts.removal_days(window.conn) == (None, 3)
    # Refreshing is here too: turning it on asks first (Cancel leaves it off).
    from luxtunes.core import network_prefs
    from PySide6.QtWidgets import QMessageBox
    from luxtunes.ui.main_window import SOURCE_PODCASTS
    replies = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: replies.pop(0))
    dialog = PodcastSettingsDialog(window.conn, window)
    assert not dialog.startup_box.isEnabled()                    # needs the first one
    dialog.refresh_box.setChecked(True)
    assert not dialog.refresh_box.isChecked()
    dialog.refresh_box.setChecked(True)
    assert dialog.refresh_box.isChecked() and dialog.startup_box.isEnabled()
    dialog.accept()
    assert network_prefs.allowed(window.conn, "podcasts")
    assert not network_prefs.allowed(window.conn, "podcasts_startup")
    network_prefs.set_allowed(window.conn, "podcasts", False)
    # The Podcasts section's buttons: Subscribe…, Refresh, All Episodes…, Settings…
    bar = window.podcast_bar
    assert [b.text() for b in (bar.subscribe, bar.refresh, bar.episodes, bar.settings)] == \
        ["Subscribe…", "Refresh", "All Episodes…", "Settings…"]
    assert window.screen_bar.isAncestorOf(bar)              # under the list, not the top bar
    # Download All: every episode of the shown podcast not in the library yet.
    feed = podcasts.Feed(url="https://example.org/feed.xml", title="Example Show")
    feed.episodes = [podcasts.Episode(guid=f"g{i}", title=f"Episode {i}",
                                      url=f"https://example.org/{i}.mp3", size=50_000_000,
                                      published=f"2026-01-0{i}T00:00:00Z") for i in (1, 2, 3)]
    podcasts.save_feed(window.conn, feed)
    asked, told = [], []
    monkeypatch.setattr(window, "download_episodes", asked.append)
    from PySide6.QtWidgets import QMessageBox
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *args, **kwargs: (told.append(args[2]), answers.pop(0))[1])
    window._show_podcast_window()
    QApplication.processEvents()
    pods = window._podcast_window
    assert pods.download_all_button.isEnabled()
    pods.download_all_button.click()                    # it says how much room, first
    assert "3 episodes" in told[0] and "150" in told[0] and asked == []
    pods.download_all_button.click()
    assert len(asked) == 1 and len(asked[0]) == 3
    refreshed = []                                      # Refresh: only the podcast shown
    monkeypatch.setattr(window, "refresh_podcasts", lambda **kw: refreshed.append(kw))
    pods.refresh_button.click()
    assert refreshed == [{"feed_ids": [pods._current_feed()]}]
    pods.close()


def test_episode_downloads_queue_and_cancel_one_at_a_time(window, monkeypatch):
    """All Episodes: circles clicked while one downloads join the line (asked
    once); clicking a waiting or downloading episode takes just that one off."""
    import threading
    import time

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import podcasts
    feed = podcasts.Feed(url="https://example.org/queue.xml", title="Queue Show")
    feed.episodes = [podcasts.Episode(guid=f"q{i}", title=f"Part {i}",
                                      url=f"https://example.org/q{i}.mp3",
                                      published=f"2026-02-0{i}T00:00:00Z") for i in (1, 2, 3)]
    feed_id, _ = podcasts.save_feed(window.conn, feed)
    gate = threading.Event()

    def download(url, target, approved=False, stop=None, progress=None):
        while not gate.is_set():
            if stop.is_set():
                raise InterruptedError
            time.sleep(0.01)
        return target
    added, approvals = [], []
    monkeypatch.setattr(podcasts, "download_episode", download)
    monkeypatch.setattr(podcasts, "add_downloaded",
                        lambda conn, episode_id, path, cover=None: added.append(episode_id) or 1)
    monkeypatch.setattr(window, "_approve_podcasts", lambda q: approvals.append(q) or True)
    monkeypatch.setattr(window, "_find_sponsor_segments", lambda: None)

    def wait_for(test):
        end = time.monotonic() + 10
        while not test() and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        assert test()
    window._show_podcast_window()
    QApplication.processEvents()
    pods = window._podcast_window
    pods.feed_list.setCurrentRow([pods.feed_list.item(i).data(Qt.ItemDataRole.UserRole)
                                  for i in range(pods.feed_list.count())].index(feed_id))
    rows = {pods.episode_list.topLevelItem(i).text(1): pods.episode_list.topLevelItem(i)
            for i in range(pods.episode_list.topLevelItemCount())}
    ids = {name: row.data(0, Qt.ItemDataRole.UserRole) for name, row in rows.items()}
    pods._clicked(rows["Part 1"], 0)
    wait_for(lambda: window.episode_downloading() == ids["Part 1"])
    pods._clicked(rows["Part 2"], 0)                     # these join the line
    pods._clicked(rows["Part 3"], 0)
    assert len(approvals) == 1
    assert window.queued_episodes() == set(ids.values())
    assert rows["Part 1"].toolTip(0) == "Downloading. Click to cancel."
    assert rows["Part 2"].toolTip(0) == "Waiting to download. Click to cancel."
    assert pods._spinner.isActive() and not pods.download_all_button.isEnabled()
    pods._clicked(rows["Part 2"], 0)                     # waiting: taken off
    assert ids["Part 2"] not in window.queued_episodes()
    assert rows["Part 2"].toolTip(0).startswith("Download this episode")
    pods._clicked(rows["Part 1"], 0)                     # downloading: stopped, next one starts
    wait_for(lambda: window.episode_downloading() == ids["Part 3"])
    gate.set()
    wait_for(lambda: not window.podcasts_busy())
    assert added == [ids["Part 3"]]
    assert not pods._spinner.isActive()
    pods.close()


def test_a_phone_connecting_over_wifi_shows_its_page(window, tmp_path, monkeypatch):
    """Connect Only or Sync Now on the phone: its page shows here at once."""
    from PySide6.QtWidgets import QApplication

    from luxtunes.core.android.device import Phone
    from luxtunes.ui.widgets import SOURCE_MUSIC

    (tmp_path / "p" / "Internal shared storage").mkdir(parents=True)
    phone = Phone(str(tmp_path / "p"), "Example", "Phone", "SER9",
                  {"Internal shared storage": str(tmp_path / "p" / "Internal shared storage")})
    window._phones[phone.key] = phone
    window.reload_library()
    window._pick_library_tab(SOURCE_MUSIC)
    QApplication.processEvents()
    window._wifi_phone_connected(phone.key)                  # Connect Only
    QApplication.processEvents()
    assert window._current_source == ("device", phone.key)
    assert window.views.currentWidget() is window.device_page
    button = window.device_strip.buttons.get(phone.key)      # its own button, or Devices, lit
    assert window.devices_button.isChecked() or (button is not None and button.isChecked())
    window._pick_library_tab(SOURCE_MUSIC)
    started = []
    monkeypatch.setattr(window, "_sync_device", lambda ipod, request: started.append(ipod))

    class Request:
        device_key = phone.key
    window._remote_sync(Request())                           # Sync Now
    QApplication.processEvents()
    assert window._current_source == ("device", phone.key) and started == [phone]
    del window._phones[phone.key]


def test_garbage_is_collected_on_the_window_thread():
    """Background threads mustn't run Python's collector (it can delete Qt objects
    from the wrong thread and crash): the window's thread does it on a timer."""
    import gc
    from PySide6.QtWidgets import QApplication
    from luxtunes.ui.app import _collect_garbage_on_main_thread
    app = QApplication.instance() or QApplication([])
    try:
        _collect_garbage_on_main_thread(app)
        assert not gc.isenabled()
    finally:
        gc.enable()


def test_pill_boxes_for_several_artists_and_genres(window, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from luxtunes.core import library
    from luxtunes.ui import get_info
    from luxtunes.ui.pill_box import PillBox

    # The test songs have no files, so saving warns that they couldn't be updated;
    # a warning would wait for a click.
    monkeypatch.setattr(get_info.QMessageBox, "warning", lambda *a, **k: None)
    app = QApplication.instance()
    box = PillBox("artists", ["Lümen", "Grayfield", "Tyler, the Creator"])
    box.show()
    edited = []
    box.textEdited.connect(edited.append)
    box.setText("Lümen; Grayfield")
    assert [p.value for p in box.pills] == ["Lümen", "Grayfield"] and not edited
    box.edit.setFocus()
    QTest.keyClicks(box.edit, "Tyler, the Creator")          # a comma is part of a name
    QTest.keyClick(box.edit, Qt.Key.Key_Return)
    assert box.text() == "Lümen; Grayfield; Tyler, the Creator" and edited
    QTest.keyClicks(box.edit, "Ann;Bo")                       # ";" makes a pill
    assert box.values() == ["Lümen", "Grayfield", "Tyler, the Creator", "Ann", "Bo"]
    QTest.keyClick(box.edit, Qt.Key.Key_Return)
    assert box.edit.text() == "" and box.pills[-1].value == "Bo"
    QTest.keyClick(box.edit, Qt.Key.Key_Backspace)            # Bo comes back to edit
    assert box.edit.text() == "Bo" and box.pills[-1].value == "Ann"
    QTest.keyClick(box.edit, Qt.Key.Key_Backspace)            # ...and loses a letter
    assert box.text().endswith("; Ann; B")
    box.pills[0].remove_clicked.emit(box.pills[0])
    assert box.values()[0] == "Grayfield"
    box._show_all()
    app.processEvents()
    box.grab()
    # A row of pills is added as needed, up to three; more than that scrolls.
    box.resize(320, box.height())
    box.setText("Ann")
    app.processEvents()
    one_row = box.scroll.height()
    box.setText("; ".join(f"Artist number {i}" for i in range(4)))
    app.processEvents()
    assert box.scroll.height() > one_row
    box.setText("; ".join(f"Artist number {i}" for i in range(40)))
    app.processEvents()
    assert box.scroll.height() < 5 * one_row
    assert box.scroll.verticalScrollBar().maximum() > 0
    genre = PillBox("genre", ["Metalcore"])
    genre.setText("Metalcore; Post-hardcore")
    QTest.keyClicks(genre.edit, "Pop,")                       # genres: a comma separates
    assert genre.text() == "Metalcore, Post-hardcore, Pop"

    # Get Info: a song by "Lümen & Grayfield", when both have songs, gets them suggested.
    conn = window.conn
    tracks = window.model.visible_tracks()
    ids = [t["id"] for t in tracks[:3]]
    for track_id, artist in zip(ids, ["Lümen", "Grayfield", "Lümen & Grayfield"]):
        # Plain songs: the test library's have an Album Artist or are a compilation,
        # which Grid → Artists files them under instead.
        library.update_track_fields(conn, track_id, {"artist": artist, "album_artist": None,
                                                     "compilation": 0})
        window._after_edit(track_id)
    tracks = [library.load_track(conn, i) for i in ids]
    dialog = get_info.InfoDialog(conn, tracks, 2, window._apply_info, window)
    dialog.show()
    app.processEvents()
    dialog.grab()
    assert dialog.edits["artists"].values() == ["Lümen", "Grayfield"]
    # Shown on the Info tab (the dialog may open on another tab: it reopens the last one used).
    assert not dialog.artists_note.isHidden()
    dialog.edits["featured_artist"].setText("Ann; Bo")
    dialog._ok()
    saved = library.load_track(conn, ids[2])
    assert saved["artists"] == "Lümen; Grayfield" and saved["featured_artist"] == "Ann; Bo"
    # Opened again, the saved Artists are shown (not wiped), and only the current
    # pills are on screen (removed ones are hidden at once, not left behind).
    again = get_info.InfoDialog(conn, [library.load_track(conn, i) for i in ids], 2,
                                window._apply_info, window)
    again.show()
    app.processEvents()
    assert again.edits["artists"].values() == ["Lümen", "Grayfield"]
    assert again.artists_note.isHidden()
    again._step(-1)                        # a song with no Artists: the box empties
    assert again.edits["artists"].values() == []
    from luxtunes.ui.pill_box import Pill
    shown = [p for p in again.edits["artists"].findChildren(Pill) if not p.isHidden()]
    assert shown == []
    again.reject()
    groups = {g["title"] for g in __import__("luxtunes.core.albums", fromlist=["x"]).grid_groups(
        [library.load_track(conn, i) for i in ids], "artists")}
    assert groups == {"Lümen", "Grayfield"}

    multi = get_info.MultiInfoDialog(conn, tracks[:2], window._apply_info, window)
    multi.show()
    app.processEvents()
    multi.grab()
    assert {"artists", "featured_artist", "genre"} <= set(multi.getters)


def test_help_shows_the_sync_logs_and_stop_says_stopping(window, tmp_path, monkeypatch):
    from luxtunes.ui import main_window
    opened = []
    monkeypatch.setattr(main_window.QDesktopServices, "openUrl",
                        lambda url: opened.append(url.toLocalFile()))
    window._show_sync_logs()
    assert opened and opened[0].endswith("Sync logs")

    class Worker:
        def stop(self):
            self.stopped = True
    worker = Worker()
    window._sync_worker = worker
    window._sync_name = "Phone"
    window.activity.start_task("sync", "Syncing “Phone”", "Copying…", "Stop syncing")
    window._stop_sync()
    assert worker.stopped
    window._sync_worker = None
    window._sync_still_stopping(worker)           # the sync ended meanwhile: no message


def test_phone_rename_question(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    class Worker:
        answers = []

        def answer(self, ok):
            self.answers.append(ok)
    window._sync_worker = Worker()
    window._sync_name = "Pixel 7"
    shown = []

    def pick(label):
        def exec_(box):
            shown.append(box.text())
            for button in box.buttons():
                if button.text().startswith(label):
                    box._clicked = button
            return 0
        return exec_
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: getattr(box, "_clicked", None))
    monkeypatch.setattr(QMessageBox, "exec", pick("Use"))
    window._confirm_phone_rename("My Library", "Lantern Valley")
    monkeypatch.setattr(QMessageBox, "exec", pick("Keep"))
    window._confirm_phone_rename("My Library", "Lantern Valley")
    window._sync_worker = None
    assert Worker.answers == [True, False]
    assert "Lantern Valley" in shown[0] and "My Library" in shown[0]


def test_view_appearance_styles_colors_and_auto_accent(window, tmp_path):
    """View → Appearance…: three styles, each with its own colors, applied at
    once and kept; Material's chosen tab is filled with the accent; Auto Accent
    from the art."""
    from dataclasses import replace

    from PySide6.QtCore import QSettings
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication

    from luxtunes.ui import theme
    app = QApplication.instance()
    window._show_appearance()
    dialog = window._appearance_window
    dialog._use_style("material")
    assert window.look.style == "material"
    material = theme.build_colors("material", *theme.DEFAULTS["material"])
    assert f"background: {theme.LUX_BLUE}" in material["tab_checked"]    # the accent box
    assert f"background: {material['play_bg']}" in app.styleSheet()
    dialog.grab()
    # A style's own colors, kept per style.
    look = window.look.with_colors("light", ("#FFFFFF", "#212121", "#43A047"))
    dialog._changed(replace(look, style="light"))
    assert window.look.of("light")[2] == "#43A047" and window.look.of("dark") == theme.DEFAULTS["dark"]
    dialog._reset_style("light")
    assert window.look.of("light") == theme.DEFAULTS["light"]
    dialog.close()
    # Kept in the settings; the old Dark Mode becomes the Dark style.
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    settings.setValue("dark_mode", True)
    assert theme.load_look(settings).style == "dark"
    theme.save_look(settings, theme.Look("material", (), False))
    again = theme.load_look(settings)
    assert (again.style, again.auto_accent, again.of("light")) == \
        ("material", False, theme.DEFAULTS["light"])
    # Auto Accent: a colorful cover gives its color; a grey one gives none.
    red = QImage(40, 40, QImage.Format.Format_RGB32)
    red.fill(QColor("#E53935"))
    assert QColor(theme.accent_from_image(red, "#000000")).red() > 200
    grey = QImage(40, 40, QImage.Format.Format_RGB32)
    grey.fill(QColor("#808080"))
    assert theme.accent_from_image(grey, "#000000") is None
    dark_on_dark = QImage(40, 40, QImage.Format.Format_RGB32)
    dark_on_dark.fill(QColor("#1A0A40"))                  # can't be read on black
    assert theme.accent_from_image(dark_on_dark, "#000000") is None
    window._set_look(replace(window.look, style="light", auto_accent=True))


def test_every_style_stays_readable():
    from luxtunes.ui import theme
    for style in theme.STYLES:
        c = theme.build_colors(style, *theme.DEFAULTS[style])
        assert theme.contrast(c["text"], c["base"]) > 7
        assert theme.contrast(c["text_dim"], c["base"]) > 3
        assert theme.contrast(c["highlight_text"], c["highlight"]) > 2.5
        assert theme.contrast(c["toolbar_text"], c["toolbar_top"]) > 2.5
    # A pale accent gets dark text on it.
    assert theme.on_color("#FDD835") == "#000000" and theme.on_color("#0099CC") == "#FFFFFF"


def test_new_layout_tabs_media_bar_and_art_corner(window):
    """The playlists button and Devices at the top left, the library tabs
    exactly centered, short messages in the stats' place, the media bar along the
    bottom (the art and the playing song, playback, position, Up Next, Radio
    Mix, sleep, equalizer, volume, stats), the screen's header, and the album
    art that opens over the bottom-left corner."""
    from PySide6.QtWidgets import QApplication

    from luxtunes.ui.widgets import SOURCE_MUSIC, SOURCE_RADIO, SOURCE_UP_NEXT
    app = QApplication.instance()
    window.resize(1280, 800)
    window.show()
    app.processEvents()
    window._pick_library_tab(SOURCE_MUSIC)
    app.processEvents()
    assert window._current_source == SOURCE_MUSIC
    assert window.library_tabs[SOURCE_MUSIC].isChecked()
    tabs = [tab for tab in window.library_tabs.values() if not tab.isHidden()]
    left = tabs[0].mapTo(window, tabs[0].rect().topLeft()).x()
    right = tabs[-1].mapTo(window, tabs[-1].rect().topRight()).x()
    assert abs((left + right) / 2 - window.width() / 2) <= 3        # the tabs in the middle
    assert window.media_bar.isVisible() and not window.statusBar().isVisible()
    assert window.summary_label.text()                              # the library stats
    window.statusBar().showMessage("Saved.", 1000)
    assert window.activity.message == "Saved."             # messages in the stats' place
    assert window.status_line.currentWidget() is window.status_line.message
    assert window.summary_label.text() == window._summary_text      # …which come back after
    window.statusBar().clearMessage()
    assert window.activity.message == ""
    assert window.status_line.currentWidget() is window.summary_label
    assert not hasattr(window, "screen_header")                    # no header above the list
    # The devices are in Devices, Up Next and Radio Mix are buttons: the
    # sidebar shows only the playlists.
    shown = [window.sidebar.topLevelItem(i).text(0) for i in range(window.sidebar.topLevelItemCount())
             if not window.sidebar.topLevelItem(i).isHidden()]
    assert shown[:2] == ["SMART PLAYLISTS", "PLAYLISTS"] and set(shown) <= {
        "SMART PLAYLISTS", "PLAYLISTS", "RADIO MIXES"}
    window.up_next_button.click()
    app.processEvents()
    assert window._current_source == SOURCE_UP_NEXT and window.up_next_button.isChecked()
    if window.model.rowCount() == 0:                                # empty: how to fill it
        assert window.empty_note.isVisibleTo(window) and "Add to Queue" in window.empty_note.text()
        assert not window.up_next_bar.isVisibleTo(window)
    else:
        assert window.up_next_bar.isVisibleTo(window)              # Clear Up Next, under it
    window.radio_button.click()
    app.processEvents()
    assert window._current_source == SOURCE_RADIO and window.radio_button.isChecked()
    assert window.screen_bar.isVisibleTo(window) and window.radio_bar.isVisibleTo(window)
    if window.model.rowCount() == 0:
        assert "Start Radio Mix" in window.empty_note.text()
    assert not window.up_next_button.isChecked()
    window._pick_library_tab(SOURCE_MUSIC)
    app.processEvents()
    assert not window.empty_note.isVisibleTo(window)
    # The playing song beside the art: its artist and album go to them.
    track = window.model.track_at(0)
    window._show_now_playing(track)
    assert window.now_title.text() and window.now_artist.text() == (track.get("artist") or "")
    # The icons beside the volume share its row: the stats can't move them.
    y = window.volume.mapTo(window, window.volume.rect().center()).y()
    for button in (window.up_next_button, window.radio_button, window.sleep_button,
                   window.equalizer_button):
        assert abs(button.mapTo(window, button.rect().center()).y() - y) <= 4
    window._toggle_artwork(False)
    app.processEvents()
    assert window.art_thumb.isVisible() and not window.art.isVisible()
    assert window.art_thumb.height() == window.media_bar.height()   # the bar's full height
    window.art_thumb.resize_clicked.emit()                          # its corner arrow
    app.processEvents()
    assert window.art.isVisible() and not window.art_thumb.isVisible()
    art = window.art.geometry()
    bar = window.media_bar.geometry()
    assert art.left() == 0 and art.bottom() == bar.bottom()          # over the bar's corner…
    assert art.top() < bar.top()                                    # …and up into the sidebar
    assert window.art_room.height() == art.height() - bar.height()
    # The names start just right of the art, whichever size it is.
    assert window.now_title.mapTo(window, window.now_title.rect().topLeft()).x() > art.right()
    window.grab()
    window.art.shrink_clicked.emit()                                # the big art's arrow
    app.processEvents()
    assert window.art_thumb.isVisible() and not window.art.isVisible()


def test_sidebar_arrow_hides_and_shows_the_sidebar(window):
    """The playlists button (top left) folds the playlists away and back.
    The big art needs them: folded, it's the thumbnail; back, it's big again
    if it was; and opening it big brings them back."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    window.show()
    window._toggle_artwork(True)
    app.processEvents()
    assert not window.left_panel.isHidden() and "Hide" in window.sidebar_toggle.toolTip()
    assert window.sidebar_toggle.isChecked() and window.art.isVisible()
    window.sidebar_toggle.click()                         # the playlists go
    app.processEvents()
    assert window.left_panel.isHidden() and "Show" in window.sidebar_toggle.toolTip()
    assert not window.show_sidebar_action.isChecked() and not window.sidebar_toggle.isChecked()
    assert not window.art_thumb.isHidden() and not window.art.isVisible()   # the art is small
    window.sidebar_toggle.click()                         # they come back…
    app.processEvents()
    assert not window.left_panel.isHidden() and window.show_sidebar_action.isChecked()
    assert window.art.isVisible()                         # …and so does the big art
    assert window.settings.value("sidebar_visible", type=bool)
    window._toggle_artwork(False)
    window.sidebar_toggle.click()
    app.processEvents()
    window.art_thumb.resize_clicked.emit()                # the big art brings them back
    app.processEvents()
    assert not window.left_panel.isHidden() and window.art.isVisible()


def test_network_device(window, monkeypatch):
    """Wi-Fi sync: DEVICES → Network Device only while Preferences → Network
    allows it; its page lists the paired phones, and LuxTunes listens only
    while Wi-Fi sync is on, a phone is paired, and this computer is on the
    network where it was paired."""
    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

    from luxtunes.core import network_prefs
    from luxtunes.core.android import pairing, wifi
    from luxtunes.ui.widgets import NETWORK_DEVICE

    # Turned off: asked whether to turn it on, with where it is in Preferences.
    told, answer = [], ["Cancel"]
    monkeypatch.setattr(QMessageBox, "exec", lambda self: told.append(
        (self.text(), self.informativeText())) or 0)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: next(
        b for b in self.buttons() if b.text().replace("&", "") == answer[0]))
    window._wifi_sync()
    assert told and "turned off" in told[0][0] and "Edit → Preferences… → Network" in told[0][1]
    assert not network_prefs.allowed(window.conn, "wifi_sync")
    assert not window.sidebar.select_source(("device", NETWORK_DEVICE))

    answer[0] = "Turn On"                                  # Turn On: on, and the page shows
    window._wifi_sync()
    assert network_prefs.allowed(window.conn, "wifi_sync")
    QApplication.instance().processEvents()
    page = window.network_page
    assert window.views.currentWidget() is page
    assert page.server is None and "No phone is paired" in page.status.text()
    pairing.set_on(window.conn, "android:SERIAL1", True, "Phone 1")   # ticked, not paired yet
    page.refresh()
    assert page.server is None
    assert any(b.text() == "Forget" for b in page.findChildren(QPushButton))

    class Server:
        stopped = 0

        def __init__(self, phones, port, address, on_connected, library):
            self.port, self.address = port, address

        def stop(self):
            Server.stopped += 1
    monkeypatch.setattr(wifi, "Server", Server)
    monkeypatch.setattr(wifi, "local_address", lambda: "192.168.1.20")
    monkeypatch.setattr(pairing, "paired", lambda conn: {"android:SERIAL1": {
        "name": "Phone 1", "cert": "PEM", "fingerprint": "ab" * 32, "secret": b"x" * 32,
        "network": "192.168.1.0/24"}})
    page.update_listening()
    assert page.server is not None and "listening on 192.168.1.20" in page.status.text()
    monkeypatch.setattr(wifi, "local_address", lambda: "10.0.0.7")     # another network
    page.update_listening()
    assert page.server is None and Server.stopped == 1
    assert "not on the network where" in page.status.text()
    monkeypatch.setattr(wifi, "local_address", lambda: "192.168.1.20")
    page.update_listening()
    network_prefs.set_allowed(window.conn, "wifi_sync", False)          # turned off: stops
    page.update_listening()
    assert page.server is None and Server.stopped == 2
    page._connected(type("C", (), {"start": "connect", "device_key": "android:SERIAL1"})())
    QApplication.instance().processEvents()
    assert window._select_when_seen == "android:SERIAL1"
    # Music chosen while Network Device shows (the Music tab, or the sidebar falling
    # back to Music) shows the songs again, even if Music was the source already.
    from luxtunes.ui.widgets import SOURCE_MUSIC
    window.views.setCurrentWidget(page)
    window._current_source = SOURCE_MUSIC
    window.show_source(SOURCE_MUSIC)
    assert window.views.currentWidget() is not page


def test_playlist_folders_shortcuts_and_equalizer_button(window):
    """Playlists dragged into folders; Ctrl+N opens the hidden playlists; Ctrl+P;
    Large Artwork; the equalizer button lit while the equalizer is on."""
    from PySide6.QtGui import QKeySequence

    from luxtunes.core import library
    from luxtunes.ui import theme
    road = library.create_playlist(window.conn, "Road Trip")
    folder = library.create_folder(window.conn)
    window.reload_library()
    window.sidebar.playlist_moved.emit(road, folder)          # (as a drop does)
    assert window.sidebar.select_source(("playlist", road))
    item = window.sidebar.currentItem()
    assert item.parent().data(0, 256) == ("playlist", folder)  # inside the folder now
    folder_item = item.parent()                               # its icon folds it shut
    window.sidebar.toggle_folder(folder_item)
    assert not folder_item.isExpanded() and folder in window.sidebar.collapsed_folders
    import json
    assert folder in json.loads(window.settings.value("folded_folders"))   # for next time
    window.reload_library()                                   # and it stays shut
    assert window.sidebar.select_source(("playlist", folder))
    assert not window.sidebar.currentItem().isExpanded()
    from PySide6.QtCore import Qt as _Qt
    assert not window.sidebar.currentItem().flags() & _Qt.ItemFlag.ItemIsSelectable
    window.show_source(("playlist", folder))                  # never a screen of its own
    assert window._current_source != ("playlist", folder)
    # Ctrl+L to a song playing from a playlist in a folded folder: it opens.
    assert window.sidebar.reveal_source(("playlist", road))
    assert window.sidebar.currentItem().isExpanded() and folder not in window.sidebar.collapsed_folders
    assert not window.sidebar.reveal_source(("playlist", road))   # (open already)
    window.sidebar.flash_source(("playlist", road))
    from PySide6.QtWidgets import QMenu
    menu = QMenu()                                            # right-clicking a folder
    assert window._fill_source_menu(menu, ("playlist", folder))
    assert [a.text() for a in menu.actions() if a.text()] == ["Rename…", "Delete"]
    window._move_playlist(road, None)
    assert window.sidebar.select_source(("playlist", road))
    assert window.sidebar.currentItem().parent() is window.sidebar._playlists_section
    # A heading folds its list shut, remembered, and opens again for Ctrl+L.
    heading = window.sidebar._playlists_section
    window.sidebar.toggle_section(heading)
    assert not heading.isExpanded() and heading.text(0) == "PLAYLISTS ▸"
    assert "PLAYLISTS" in json.loads(window.settings.value("folded_sections"))
    window.reload_library()
    heading = window.sidebar._playlists_section
    assert not heading.isExpanded() and heading.text(0).endswith("▸")
    assert window.sidebar.reveal_source(("playlist", road))
    heading = window.sidebar._playlists_section
    assert heading.isExpanded() and heading.text(0) == "PLAYLISTS"
    assert json.loads(window.settings.value("folded_sections")) == []
    assert window.show_sidebar_action.shortcut() == QKeySequence("Ctrl+P")
    assert window.show_art_action.text() == "Large Artwork"
    window._set_sidebar_visible(False)
    window._new_playlist()
    assert not window.left_panel.isHidden()                   # Ctrl+N brings them back
    window.eq_settings.on = True
    window._equalizer_changed()
    assert window.equalizer_button.toolTip() == "Equalizer (on)"
    window.eq_settings.on = False
    window._equalizer_changed()
    assert window.equalizer_button.toolTip() == "Equalizer"
    assert theme.current["library_tab_checked"]


def test_up_next_button_shows_how_many_are_queued(window):
    """The Up Next button carries a number, as Devices does, while songs are queued."""
    window.player.remove_from_up_next(list(range(len(window.player.up_next))))
    assert window.up_next_button.count == 0
    tracks = [window.model.track_at(i) for i in range(min(2, window.model.rowCount()))]
    window.player.add_to_up_next(tracks)
    assert window.up_next_button.count == len(tracks) == len(window.player.up_next)
    window.up_next_button.repaint()                       # draws the badge without trouble
    window.player.remove_from_up_next(list(range(len(window.player.up_next))))
    assert window.up_next_button.count == 0


def test_pairing_a_tv_and_streaming(window, monkeypatch, tmp_path):
    """Preferences → Network → Pair a TV…: a code to type on the TV; a TV that
    pairs is listed (with Forget), and LuxTunes then streams to it."""
    pytest.importorskip("cryptography")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from luxtunes.core import network_prefs, tv_streaming
    from luxtunes.core.android import wifi
    from luxtunes.ui.preferences import PreferencesDialog
    from luxtunes.ui.tv_ui import PairTvDialog

    app = QApplication.instance()
    conn = window.conn
    computer = wifi.identity(tmp_path / "computer")
    monkeypatch.setattr(wifi, "identity", lambda folder=None: computer)
    monkeypatch.setattr(wifi, "is_local", lambda address: True)
    monkeypatch.setattr(wifi, "local_address", lambda: "127.0.0.1")
    monkeypatch.setattr(wifi, "local_network", lambda address: "127.0.0.0/8")
    monkeypatch.setattr(wifi, "ask_firewall", lambda port: None)
    import socket
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setattr(tv_streaming, "port", lambda conn: port)
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: QMessageBox.StandardButton.Yes)
    dialog = PreferencesDialog(conn, window, window.settings)
    tv_box = dialog.network_boxes["tv_streaming"]
    assert not dialog.pair_tv.isEnabled()                  # only with TV streaming ticked
    tv_box.setChecked(True)
    assert dialog.pair_tv.isEnabled()
    from luxtunes.ui import network_device_page
    monkeypatch.setattr(network_device_page, "firewall_on", lambda: True)
    pairing = PairTvDialog(conn, window.tv_streaming, window)
    try:
        code = pairing.code.text()
        assert len(code) == 11 and code[5] == "-" and "127.0.0.1" in pairing.where.text()
        assert not pairing.firewall.isHidden()             # the command, whole, with Copy
        assert pairing.firewall_command.text() == (
            f"sudo ufw allow from 127.0.0.0/8 to any port {port}:{port + 1} proto tcp")
        pairing.copy_command.click()
        assert app.clipboard().text() == pairing.firewall_command.text()
        tv = wifi.identity(tmp_path / "tv")
        pairing.session.on_paired({"id": "ab" * 16, "name": "Living Room TV", "cert": tv[2],
                                   "fingerprint": wifi.fingerprint(tv[2])})
        app.processEvents()
        assert "Paired with “Living Room TV”" in pairing.status.text()
    finally:
        pairing.reject()
    assert list(tv_streaming.tvs(conn)) == ["ab" * 16]
    network_prefs.set_allowed(conn, "tv_streaming", True)
    window.tv_streaming.update_listening()
    assert window.tv_streaming.server is not None          # streaming to the paired TV
    strip = window.device_strip
    assert not strip.tv_buttons
    window.tv_streaming._tv_playing("ab" * 16, "AAAA000000000001")   # the TV asks for a song
    window.tv_streaming._take_inbox()
    [shown] = strip.tv_buttons                              # beside Devices, with its name
    assert shown.property("full_name") == "Living Room TV"
    assert shown.toolTip() == "Streaming to “Living Room TV” over your home network"
    # (A note about a device, such as "is now paired", has the space while it lasts.)
    window.activity.clear_note()
    assert shown.isVisibleTo(strip) == strip.tvs_fit()
    assert "tv" not in window.activity.tasks                # (not at the bottom right)
    from luxtunes.core import library
    told = []
    window.tv_streaming.playlists_changed.connect(lambda: told.append(True))
    window.tv_streaming._events_arrived("ab" * 16, [tv_streaming.check_event(
        {"type": "playlist_create", "at": "2026-12-06T20:15:00Z",
         "event": "AAAAAAAAAAAAAAAAAAAAAA==", "playlist": "9F8E7D6C5B4A3921",
         "name": "From the Couch", "items": []})])
    window.tv_streaming._take_inbox()                       # a playlist made on the TV
    assert told and any(p["name"] == "From the Couch" for p in library.load_playlists(conn))
    dialog.paired_tvs.refresh()
    window.tv_streaming.forget("ab" * 16)
    assert window.tv_streaming.server is None and not tv_streaming.tvs(conn)
    assert not strip.tv_buttons
    dialog.reject()


def test_new_podcast_episodes_show_on_the_podcasts_tab(window, monkeypatch):
    """Episodes downloaded while another screen is on show put a number on the
    Podcasts tab; opening the tab takes it away and puts a dot by each new
    episode, until another screen is shown."""
    from luxtunes.core import podcasts
    from luxtunes.ui.main_window import NEW_EPISODES_KEY, SOURCE_MUSIC, SOURCE_PODCASTS

    monkeypatch.setattr(podcasts, "add_downloaded",
                        lambda conn, episode_id, *a, **k: 100 + episode_id)   # its track id
    tab = window.library_tabs[SOURCE_PODCASTS]
    window._podcast_report = {"added": 0, "problems": []}
    window.show_source(SOURCE_MUSIC)
    window._on_episode_downloaded(1, "/podcasts/one.mp3", None, "")
    window._on_episode_downloaded(2, "/podcasts/two.mp3", None, "")
    window._on_episode_downloaded(3, "", None, "could not download")     # (not counted)
    assert tab.count == 2 and window.settings.value(NEW_EPISODES_KEY, 0, type=int) == 2
    assert "2 new" in tab.toolTip()
    window.show_source(SOURCE_PODCASTS)
    assert tab.count == 0 and window.settings.value(NEW_EPISODES_KEY, 0, type=int) == 0
    assert window.model.new_ids == {101, 102}
    window._on_episode_downloaded(4, "/podcasts/three.mp3", None, "")   # seen as it comes
    assert tab.count == 0 and window.model.new_ids == {101, 102, 104}
    window.show_source(SOURCE_PODCASTS)                 # shown again: the dots stay
    assert window.model.new_ids == {101, 102, 104}
    window._episode_seen(102)                           # played: its dot goes
    assert window.model.new_ids == {101, 104}
    # Grid view: the podcast's art has a badge with its number of new episodes.
    grid = window.grid.model
    assert grid.new_ids == {101, 104}
    show = {"title": "A Show", "tracks": [{"id": 101}, {"id": 103}, {"id": 104}]}
    assert grid.new_count(show) == 2 and grid.new_count({"tracks": [{"id": 9}]}) == 0
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage, QPainter
    from luxtunes.ui import grid_view
    image = QImage(160, 160, QImage.Format.Format_ARGB32)
    image.fill(QColor("black"))
    painter = QPainter(image)
    grid_view.new_badge(painter, QRect(0, 0, 150, 150), 2, window.font())
    painter.end()
    assert image.pixelColor(130, 132) != QColor("black")       # bottom right: the badge
    assert image.pixelColor(20, 132) == QColor("black")
    window.show_source(SOURCE_MUSIC)                    # another screen: gone
    assert window.model.new_ids == set() and grid.new_ids == set()
    window.show_source(SOURCE_PODCASTS)
    assert window.model.new_ids == set()
    window.show_source(SOURCE_MUSIC)                    # played before Podcasts is shown:
    window._on_episode_downloaded(5, "/podcasts/four.mp3", None, "")   # not counted any more
    window._on_episode_downloaded(6, "/podcasts/five.mp3", None, "")
    window._episode_seen(105)
    assert tab.count == 1
    window.show_source(SOURCE_PODCASTS)
    assert window.model.new_ids == {106}


def test_the_position_bar_jumps_only_when_let_go(window, monkeypatch):
    """Holding the position bar at the end of a song changes nothing until it is
    let go: then the song ends once (one play) and the next one starts. If the
    song ended while it was held, letting go doesn't skip the next one too."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    sought = []
    monkeypatch.setattr(window.player, "seek", sought.append)
    bar = window.seek_slider
    bar.setRange(0, 200_000)
    bar.resize(300, bar.sizeHint().height())
    end = QPoint(bar.width() - 2, bar.height() // 2)
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    QApplication.processEvents()
    assert sought == [] and bar.value() > 190_000             # held: shown, not jumped
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    assert sought == [bar.value()]                           # let go: one jump
    window._seek_pressed()                                   # held again...
    monkeypatch.setattr(type(window.player), "current",
                        property(lambda self: {"id": -12345}))   # ...and the song ended
    window._seek(199_000)
    assert sought == [bar.value()]                           # not applied to the next song
    window._seek(5_000)                                      # (later jumps work as before)
    assert sought[-1] == 5_000


def test_dragging_one_song_in_album_view_shows_just_its_row(window):
    """In Album view, the first song of an album drags as its own row: not with
    the album's cell (art and name) that sits beside the whole album."""
    from PySide6.QtWidgets import QApplication
    from luxtunes.ui.track_model import ALBUM_GROUP_COLUMN
    from luxtunes.ui.widgets import SOURCE_MUSIC
    window.show_source(SOURCE_MUSIC)
    window._set_view_mode("album")
    window.resize(1200, 800)
    window.show()
    QApplication.processEvents()
    table = window.table
    assert table.album_mode and table.model().rowCount()
    table.selectRow(0)
    indexes = table.selectionModel().selectedIndexes()
    album_cell = table.visualRect(table.model().index(0, ALBUM_GROUP_COLUMN))
    picture = table._song_row_picture(indexes)
    assert picture is not None
    pixmap, hot = picture
    size = pixmap.deviceIndependentSize()
    assert size.height() <= table.normal_row_height()
    assert size.width() <= table.viewport().width() - album_cell.width()
    assert 0 <= hot.x() < size.width() and 0 <= hot.y() < size.height()
    window._set_view_mode("list")


def test_playing_again_after_a_long_pause_restarts_the_audio(window, monkeypatch):
    """After a long pause the sound system may have put the audio to sleep:
    pressing play then also jumps to the same place, which starts it afresh.
    A short pause just resumes."""
    import time
    from luxtunes.ui import player as player_module
    player = window.player
    jumps, plays = [], []
    monkeypatch.setattr(type(player), "is_playing", property(lambda self: False))
    monkeypatch.setattr(player, "_current", {"id": 1, "name": "Harbor Lights"})
    monkeypatch.setattr(player._player, "play", lambda: plays.append(True))
    monkeypatch.setattr(player._player, "position", lambda: 61_000)
    monkeypatch.setattr(player, "_jump", jumps.append)
    player._paused_at = time.monotonic() - 5                      # a short pause
    player.toggle()
    assert plays == [True] and jumps == []
    player._paused_at = time.monotonic() - player_module.LONG_PAUSE_SECONDS - 1
    player.toggle()                                               # a long one
    assert plays == [True, True] and jumps == [61_000]
    assert player._paused_at is None


def test_burn_playlist_to_disc(window, monkeypatch):
    """Burn Playlist to Disc: it says what is missing; while burning, the
    drive is left out of the device check and closing waits; the end is told."""
    from PySide6.QtWidgets import QMessageBox

    from luxtunes.core import burn, cd, convert, library

    playlist_id = library.create_playlist(window.conn, "Road Trip")
    window.reload_library()
    playlist = window._playlist_by_id(playlist_id)
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: shown.append(a[2])))
    monkeypatch.setattr(QMessageBox, "information",
                        staticmethod(lambda *a, **k: shown.append(a[2])))
    monkeypatch.setattr(burn, "burner_path", lambda: None)
    monkeypatch.setattr(convert, "ffmpeg_path", lambda: "/usr/bin/ffmpeg")
    window._burn_playlist(playlist)
    assert "cdrskin" in shown[-1] and "sudo apt install cdrskin" in shown[-1]

    monkeypatch.setattr(burn, "burner_path", lambda: "/usr/bin/cdrskin")
    monkeypatch.setattr(cd, "drives", lambda: ["/dev/sr0"])
    window._burn_playlist(playlist)                     # an empty playlist
    assert "no songs that can be burned" in shown[-1]
    assert window._burn_worker is None

    window._burn_device = "/dev/sr0"                    # as while burning
    assert window._probe_state()["busy_drives"] == {"/dev/sr0"}
    window.activity.start_task("burn", "Burning “Road Trip”", "Preparing the songs…", "Stop")
    window._burn_done("Road Trip", "", False)
    assert window._burn_device is None and window._probe_state()["busy_drives"] == set()
    assert window.activity.tasks["burn"]["detail"] == "“Road Trip” is burned."


def test_the_ipod_details_helper_is_offered_once(window, monkeypatch):
    """The first time an iPod without its details is plugged in, the details
    helper is offered, once; Get Details… offers it again on purpose."""
    from PySide6.QtWidgets import QMessageBox

    from luxtunes.core.ipod import ipod_info

    asked = []
    monkeypatch.setattr(ipod_info, "supported", lambda: True)
    monkeypatch.setattr(ipod_info, "installed", lambda: False)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: asked.append(box.informativeText()))
    window._offer_ipod_details()
    assert len(asked) == 1 and "optional" in asked[0] and "wrong firmware" in asked[0]
    window._offer_ipod_details()                        # never offered again by itself
    assert len(asked) == 1
    window.device_page.details_requested.emit()          # Get Details…: asked again
    assert len(asked) == 2


def test_sponsor_segments_are_skipped_once(window, monkeypatch):
    """A podcast episode's sponsor segment is jumped past once; one you go
    into yourself plays; music and the setting turned off skip nothing."""
    from luxtunes.ui.preferences import PreferencesDialog, appearance

    player = window.player
    jumps, said = [], []
    monkeypatch.setattr(player, "_jump", lambda ms: jumps.append(ms))
    player.segment_skipped.connect(lambda track, start, end: said.append((start, end)))
    player.skips_for = lambda track: [(10_000, 40_000), (90_000, 120_000)]
    player.skip_sponsors = True
    player._current = {"id": 777, "media_kind": "podcast", "name": "Episode"}
    assert player.segments() == [(10_000, 40_000), (90_000, 120_000)]
    assert player._skip_segment(12_000) and jumps == [40_000] and said == [(10_000, 40_000)]
    assert not player._skip_segment(15_000)                  # once per play
    player.seek(95_000)                                      # gone into on purpose
    assert not player._skip_segment(96_000)
    # Back to 0:00 (the position bar, or Previous): the episode starts over, so
    # a segment at its very start is skipped again.
    player.skips_for = lambda track: [(0, 40_000), (90_000, 120_000)]
    player.forget_segments()
    assert player._skip_segment(500)
    jumps.clear()
    player.seek(0)
    assert player._skip_segment(0) and jumps == [0, 40_000]
    assert not player._skip_segment(300)
    jumps.clear()
    player._pos = -1                                         # (first in its list)
    player.previous()                                        # Previous: back to the start
    assert player._skip_segment(0) and jumps == [0, 40_000]
    player._current = {"id": 778, "media_kind": "music", "name": "Song"}
    assert player.segments() == [] and not player._skip_segment(12_000)
    player._current = {"id": 779, "media_kind": "podcast", "name": "Other"}
    player.skip_sponsors = False
    assert not player._skip_segment(12_000)
    player._current = None

    dialog = PreferencesDialog(window.conn, window, window.settings)
    assert dialog.skip_sponsors.isChecked()                  # on at first
    dialog.skip_sponsors.setChecked(False)
    dialog._save()
    assert appearance(window.settings)["skip_sponsors"] is False
    # Turned off: a search under way stops, and no new one starts.
    class Search:
        stopped = False

        def stop(self):
            self.stopped = True
    search = Search()
    window._skip_worker = search
    window.activity.start_task("skips", "Analyzing podcast sponsor segments", "Starting…", "Stop")
    window._apply_appearance()
    assert window.player.skip_sponsors is False and search.stopped
    window._on_sponsor_segments_found(-1, True)
    assert window._skip_worker is None
    from luxtunes.core import podcast_skips
    from luxtunes.ui import skip_worker
    started = []
    monkeypatch.setattr(podcast_skips, "needs_work", lambda conn: True)
    monkeypatch.setattr(skip_worker.SkipWorker, "start", lambda self: started.append(self))
    window._find_sponsor_segments()
    assert started == []
    # Turned on again: the episodes not looked through yet are.
    dialog = PreferencesDialog(window.conn, window, window.settings)
    dialog.skip_sponsors.setChecked(True)
    dialog._save()
    window._apply_appearance()
    window._find_sponsor_segments()                          # (what the timer calls)
    assert len(started) == 1
    window._skip_worker = None


def test_album_art_is_made_for_the_screens_scaling(window, tmp_path, monkeypatch):
    """On a screen at 200%, a 90-point picture is 180 real pixels, so Qt does
    not stretch it (stretched art looks grainy)."""
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage

    from luxtunes.core import tags
    from luxtunes.ui.art_cache import ArtCache
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    image = QImage(600, 600, QImage.Format.Format_RGB32)
    image.fill(QColor("#3366aa"))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    path = tmp_path / "song.mp3"
    path.write_bytes((b"\xff\xfb\x90\x64" + b"\x00" * 413) * 40)
    tags.write_tags(str(path), {"name": "Painted"}, artworks=[bytes(buffer.data())])
    cache = ArtCache()
    track = {"location": str(path)}
    sharp = cache.get(track, 90, ratio=2.0)
    assert (sharp.width(), sharp.deviceIndependentSize().width()) == (180, 90)
    plain = cache.get(track, 90)
    assert (plain.width(), plain.deviceIndependentSize().width()) == (90, 90)
    assert cache.get(track, 180).devicePixelRatio() == 1.0       # shares the 180-pixel picture


def test_lyrics_editor_times_beside_each_line(window):
    """Get Info → Lyrics: timed lyrics show as plain lines with a time beside
    each; a cell takes a time, Enter goes on to the next line, a wrong time
    keeps the cell open, Esc leaves it as it was, and a line added without
    a time is left out of the timed lyrics."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from luxtunes.ui.lyrics_editor import LyricsEditor
    editor = LyricsEditor()
    editor.resize(400, 300)
    editor.show()
    QApplication.processEvents()
    editor.set_lyrics("Verse one\n\nChorus here\nThe end",
                      "[00:02.00]Verse one\n[00:10.00]Chorus here")
    assert editor.line_times() == [2000, None, 10000, None]
    editor.edit_time(editor.document().findBlockByNumber(2))
    cell = editor._cell
    cell.selectAll()
    QTest.keyClicks(cell, "0:11")
    QTest.keyClick(cell, Qt.Key.Key_Return)                 # on to "The end"
    assert editor.line_times()[2] == 11000 and editor._cell is not None
    QTest.keyClicks(editor._cell, "not a time")
    QTest.keyClick(editor._cell, Qt.Key.Key_Return)         # stays open
    assert editor._cell is not None and editor.line_times()[3] is None
    QTest.keyClick(editor._cell, Qt.Key.Key_Escape)         # as it was
    assert editor._cell is None and editor.line_times()[3] is None
    cursor = editor.textCursor()
    cursor.movePosition(cursor.MoveOperation.End)
    cursor.insertText("\nAn extra line")                  # (no time yet: left out)
    assert editor.timed_lyrics() == "[00:02.00]Verse one\n[00:11.00]Chorus here"
    editor.set_lyrics("[00:01.50]Timed in the file\n[00:04.00]Second")   # LRC as the words
    assert editor.lyrics() == "Timed in the file\nSecond"
    assert editor.line_times() == [1500, 4000]
    editor.grab()                                           # (paints)
    editor.close()


def test_home_library_tab_and_page(window, monkeypatch, tmp_path):
    """Home Library (core/home_library.py): nothing shows until this library
    is connected to one; then the Home tab (left of Devices), its page with
    the Home Library's items, the ⌂ column, and the menus."""
    from PySide6.QtWidgets import QApplication, QMessageBox

    from luxtunes.core import home_library, library, network_prefs
    from luxtunes.ui.home_page import LIST_MISSING
    from luxtunes.ui.preferences import PreferencesDialog
    from luxtunes.ui.track_model import COLUMN_INDEX

    app = QApplication.instance()
    conn = window.conn
    home = COLUMN_INDEX["home"]
    assert window.home_button.isHidden() and window.table.isColumnHidden(home)
    left = window.home_button.parentWidget().layout()
    assert left.indexOf(window.home_button) < left.indexOf(window.devices_button)

    # Preferences → Network: sharing and connecting, one or the other.
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: QMessageBox.StandardButton.Yes)
    dialog = PreferencesDialog(conn, window, window.settings)
    share, connect = dialog.network_boxes["home_share"], dialog.network_boxes["home_connect"]
    share.setChecked(True)
    assert not dialog.home_settings.pair_button.isHidden()
    connect.setChecked(True)
    assert not share.isChecked() and dialog.home_settings.pair_button.isHidden()
    assert not dialog.home_settings.connect_button.isHidden()
    # Two buttons side by side, the last option on the tab; the chosen one clicked again: neither.
    from PySide6.QtWidgets import QTabWidget
    tabs = dialog.findChild(QTabWidget)
    tabs.setCurrentWidget(share.parentWidget())
    dialog.show()
    app.processEvents()
    dialog.grab()
    assert share.parentWidget() is connect.parentWidget()
    assert share.y() == connect.y() and share.x() < connect.x()
    assert connect.mapTo(dialog, connect.rect().topLeft()).y() > \
        dialog.pair_tv.mapTo(dialog, dialog.pair_tv.rect().topLeft()).y()
    connect.click()
    assert not connect.isChecked() and not share.isChecked()
    connect.click()
    assert connect.isChecked()
    dialog._save()
    assert network_prefs.allowed(conn, "home_connect")
    assert not network_prefs.allowed(conn, "home_share")
    dialog.close()

    # The code is typed as it is shown: capitals, with the dash.
    from PySide6.QtTest import QTest
    from luxtunes.ui.home_ui import ConnectDialog
    connecting = ConnectDialog(conn, None, window)
    QTest.keyClicks(connecting.code, "7k3qdxm9 2aZZ")
    assert connecting.code.text() == "7K3QD-XM92A"
    connecting.code.clear()
    QTest.keyClicks(connecting.code, "oil0")
    assert connecting.code.text() == "0110"
    connecting.close()

    # Connected and linked: Home and the ⌂ column appear.
    home_library.set_server(conn, {"name": "Example Server", "address": "192.168.1.20",
                                   "port": home_library.PORT, "cert": "x", "fingerprint": "f"})
    mine = [t["id"] for t in library.load_tracks(conn, media_kind="music")]
    pid = conn.execute("SELECT persistent_id FROM tracks WHERE id = ?", (mine[0],)).fetchone()[0]
    home_library.link(conn, {mine[0]: "1111111111111111"}, mine[1:2], send=False, keep="",
                      newest=0)
    window._refresh_home_tab()
    window._refresh_home_column()
    app.processEvents()
    assert not window.home_button.isHidden() and not window.table.isColumnHidden(home)
    shown = {window.model.data(window.model.index(r, home)) for r in range(window.model.rowCount())}
    assert "⌂" in shown and "○" in shown

    # The Home tab's page: the Home Library's items, by section, searchable.
    data = {"version": "v1", "unchanged": False,
            "items": [{"id": "1111111111111111", "name": "Already Here", "media_kind": "music",
                       "artist": "Example Band", "date_added": "2026-01-01T00:00:00Z"},
                      {"id": "2222222222222222", "name": "Only at Home", "media_kind": "music",
                       "artist": "Example Band", "date_added": "2026-01-02T00:00:00Z"},
                      {"id": "3333333333333333", "name": "A Film", "media_kind": "movie"}],
            "playlists": [{"id": "4444444444444444", "name": "Dinner", "smart": False,
                           "items": ["2222222222222222"]}],
            "mixes": [{"id": "5555555555555555", "name": "Already Here", "kind": "song",
                       "seed": "1111111111111111", "discover": False, "title": "Already Here",
                       "genres": [], "tracks": ["1111111111111111", "2222222222222222"]}]}
    monkeypatch.setattr(window.home_sync, "load_library",
                        lambda version="": window.home_sync.library_loaded.emit(data))
    monkeypatch.setattr(window.home_sync, "tick", lambda: None)
    copied = []
    monkeypatch.setattr(window.home_sync, "copy_here", copied.append)
    window.home_button.click()
    app.processEvents()
    page = window.home_page
    assert window.body.currentWidget() is page and window.home_button.isChecked()
    # The Home page has its own section tabs; the window's are not chosen there.
    assert not any(tab.isChecked() for tab in window.library_tabs.values())
    assert page.section_tabs["music"].isChecked()
    assert not page.section_tabs["movie"].isHidden() and page.section_tabs["podcast"].isHidden()
    assert all(b.isHidden() for b in window.view_buttons)
    assert page.filter.rowCount() == 2 and "Example Server" in page.detail.text()
    # Changes still being sent stay shown when the Home Library's list is read again.
    import copy as copying
    window.home_sync.unsent["2222222222222222"] = {"media_kind": "audiobook"}
    window._home_library_loaded(copying.deepcopy(data))
    app.processEvents()
    assert page.filter.rowCount() == 1
    window.home_sync.unsent.clear()
    window._home_library_loaded(copying.deepcopy(data))
    assert page.filter.rowCount() == 2
    # An item damaged on the Home Library: ⚠, listed under Damaged, and not copied.
    hurt = copying.deepcopy(data)
    hurt["version"] = "v-damaged"
    hurt["items"][1]["damaged"] = True
    window._home_library_loaded(hurt)
    row = next(r for r, i in enumerate(page.model.items) if i["id"] == "2222222222222222")
    assert page.model.data(page.model.index(row, 0)) == "⚠"
    top = page.lists.topLevelItem(0)
    assert "Damaged" in [top.child(i).text(0) for i in range(top.childCount())]
    before = len(copied)
    page.table.selectAll()
    page._copy_selected()
    assert len(copied) == before or all(i["id"] != "2222222222222222" for i in copied[-1])
    page.table.clearSelection()
    window._home_library_loaded(copying.deepcopy(data))
    window.grab()
    page.section_tabs["movie"].click()
    assert window.body.currentWidget() is page and page.filter.rowCount() == 1
    assert page.section_tabs["movie"].isChecked() and not page.section_tabs["music"].isChecked()
    page.section_tabs["music"].click()
    # Right-click: Get Info and the online lookups change the item on the Home Library.
    page.table.selectRow(0)
    sent = []
    monkeypatch.setattr(window.home_sync, "edit_home", lambda *a, **k: sent.append(a))
    window._apply_home_info("2222222222222222", {"genre": "Folk", "rating": 100,
                                                 "volume_adjustment": 5}, 80)
    assert sent == [("2222222222222222", {"genre": "Folk"}, None)]
    with pytest.raises(ValueError):
        window._apply_home_info("2222222222222222", {"year": "soon"})
    from luxtunes.ui.get_info import InfoDialog
    remote = dict(data["items"][1], genre="Folk", lyrics="", _home_item=True,
                  _details={"artworks": [], "lyrics": ""})
    info = InfoDialog(conn, [remote], 0, window._apply_home_info, window)
    assert info.summary_where.text() == "On the Home Library" and not info.rating.isEnabled()
    info.genre.setText("Chamber Folk")
    info._ok()
    assert sent[-1] == ("2222222222222222", {"genre": "Chamber Folk"}, None)
    from luxtunes.core import lyrics_online
    window._home_lookup = {"2222222222222222": dict(remote, lyrics="")}
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    window._save_found_lyrics(lyrics_online.LyricsResult(found={"2222222222222222": (
        lyrics_online.Found(plain="A line", timed="[00:01.00]A line"))}), {})
    assert sent[-1] == ("2222222222222222", {"lyrics": "A line",
                                             "synced_lyrics": "[00:01.00]A line"}, None)
    window.search.setText("only at")
    assert page.filter.rowCount() == 1
    window.search.setText("")
    # The lists are set out as the sidebar: headings, with their lists under them.
    headings = [page.lists.topLevelItem(i) for i in range(page.lists.topLevelItemCount())]
    assert [h.text(0) for h in headings] == ["HOME LIBRARY", "PLAYLISTS", "RADIO MIXES"]
    assert [headings[0].child(i).text(0) for i in range(headings[0].childCount())] == [
        "All", "Recently Added", "Not in My Library"]
    assert headings[1].child(0).text(0) == "Dinner"
    missing = next(headings[0].child(i) for i in range(headings[0].childCount())
                   if headings[0].child(i).data(0, 256) == LIST_MISSING)
    page._list_chosen(missing)
    assert page.filter.rowCount() == 1
    # The totals at the bottom are the Home Library's.
    assert page.summary().startswith("1 song,")
    window._update_summary()
    page._list_chosen(headings[2].child(0))
    assert page.filter.rowCount() == 2 and page.summary().startswith("2 songs,")
    page._list_chosen(missing)
    page.table.selectAll()
    page._copy_selected()
    assert copied == [[{"id": "2222222222222222", "name": "Only at Home"}]]
    # A double-click plays it (copying is the right-click menu, the button, or a drag).
    asked_play = []
    monkeypatch.setattr(window, "_play_home_item", asked_play.append)
    page.play_requested.disconnect()
    page.play_requested.connect(window._play_home_item)
    page._play_row(page.filter.index(0, 1))
    assert asked_play and asked_play[0]["id"] == "2222222222222222" and len(copied) == 1
    from luxtunes.ui.mpris import _track_path
    assert _track_path({"id": "2A74FA8CE71D1A63"}) == "2A74FA8CE71D1A63"
    assert _track_path({"id": 12}) == "12" and _track_path({}) == "0"
    # Dragged onto a library tab at the top: copied too.
    window.library_tabs[("library", "music")].items_dropped.emit([{"id": "3333333333333333"}])
    assert copied[-1] == [{"id": "3333333333333333"}]
    window.grab()
    # Ctrl+L with a song from the Home tab playing: on it there, even from a
    # list that leaves it out; with a song of this library playing: back to it.
    page._list_chosen(missing)
    assert page.filter.rowCount() == 1
    window.player._current = dict(data["items"][0], persistent_id="1111111111111111",
                                  location="/x.mp3", _home_item=True)
    try:
        window._go_to_current_song()
        assert window.body.currentWidget() is page and page.filter.rowCount() == 2
        chosen = page.table.selectionModel().selectedRows()
        assert len(chosen) == 1 and page.model.items[page.filter.mapToSource(
            chosen[0]).row()]["id"] == "1111111111111111"
        here = window.model.all_tracks()[0]
        window.player._current, window._playing_source = here, window._current_source
        window._go_to_current_song()
        assert window.body.currentWidget() is window.splitter and not window._home_shown
        assert window.model.row_of(here["id"]) >= 0
        window._show_home()
        app.processEvents()
        window._go_to_group("artists", "example band")        # (the playing artist, clicked)
        assert window.body.currentWidget() is window.splitter and not window._home_shown
        window._show_home()
        app.processEvents()
    finally:
        window.player._current, window._playing_source = None, None
    # Home again (or My Library on the page, or a library tab at the top) goes back.
    window.home_button.click()
    app.processEvents()
    assert window.body.currentWidget() is window.splitter and not window.home_button.isChecked()
    assert not window.view_buttons[0].isHidden()
    window.home_button.click()
    window._pick_library_tab(("library", "movie"))
    app.processEvents()
    assert window.body.currentWidget() is window.splitter and not window.home_button.isChecked()
    assert window.library_tabs[("library", "movie")].isChecked()
    window._pick_library_tab(("library", "music"))

    # Right-click: send a song that is only here; delete one from the Home Library.
    tracks = library.load_tracks(conn, media_kind="music")
    menu = window._song_menu(tracks, tracks[0], "x", lambda: None)
    texts = [a.text() for a in menu.actions() if a.text()]
    assert "Send to Home Library" in texts and "Delete from Home Library…" in texts
    assert "Send Details to Home Library" in texts
    menu.deleteLater()
    monkeypatch.setattr(window.home_sync, "sync_now", lambda: None)
    window._send_details_home([mine[0]])
    assert "artwork" in library.load_track(conn, mine[0])["home_pending"]
    conn.execute("UPDATE tracks SET home_pending = NULL WHERE id = ?", (mine[0],))
    conn.commit()
    from luxtunes.ui.home_page import COLUMNS
    assert {"kind", "bit_rate", "size"} <= {key for key, _title, _width in COLUMNS}
    synced = []
    monkeypatch.setattr(window.home_sync, "sync_now", lambda: synced.append(1))
    window._send_to_home([mine[1]], then_delete=True)
    assert library.load_track(conn, mine[1])["home_send"] == 2 and synced
    window._refresh_home_column([mine[1]])
    assert window.model.data(window.model.index(window.model.row_of(mine[1]), home)) == "↑"

    # A playlist or mix of the Home Library's: greyed if it is here; copied here
    # (its songs that are not here first); deleted there, and so here too.
    from luxtunes.core import trash
    page = window.home_page
    dinner = page.playlists[0]
    calls = []

    def copy_here(items, then=None):
        calls.append(items)
        if then is not None:
            then()
    monkeypatch.setattr(window.home_sync, "copy_here", copy_here)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window._copy_home_list("playlist", dinner)
    assert calls[-1] == [{"id": "2222222222222222", "name": "Only at Home"}]
    made = conn.execute("SELECT id FROM playlists WHERE persistent_id = ?",
                        (dinner["id"],)).fetchone()
    assert made is not None
    window._refresh_home_have()
    item = page.lists.topLevelItem(1).child(0)
    assert item.text(0) == "Dinner" and item.toolTip(0) == "In My Library"
    assert item.foreground(0).color().alpha() == 120
    deleting = []

    def delete_from_home(items, lists=(), then=None):
        deleting.append((items, list(lists)))
        then(items, list(lists), [])
    monkeypatch.setattr(window.home_sync, "delete_from_home", delete_from_home)
    monkeypatch.setattr(trash, "move_to_trash", lambda path: None)
    asked = []

    def answer(box):
        asked.append(box.informativeText())
        return next(b for b in box.buttons()
                    if box.buttonRole(b) == QMessageBox.ButtonRole.DestructiveRole)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: None)
    monkeypatch.setattr(QMessageBox, "clickedButton", answer)
    window._delete_home_list("playlist", dinner)
    assert deleting[-1] == ([], [("playlist", dinner["id"])]) and "also deleted" in asked[-1]
    assert conn.execute("SELECT 1 FROM playlists WHERE id = ?", made).fetchone() is None
    other = mine[2]
    conn.execute("UPDATE tracks SET home_id = '6666666666666666' WHERE id = ?", (other,))
    conn.commit()
    window._delete_home_items([{"id": "6666666666666666", "name": "Linked"},
                               {"id": "2222222222222222", "name": "Only at Home"}])
    assert deleting[-1][0] == ["6666666666666666", "2222222222222222"]
    assert "One of them is also deleted" in asked[-1] and "keeps" not in asked[-1]
    assert library.load_track(conn, other) is None

    # Forgetting the Home Library: everything about it goes again.
    window.home_sync.forget()
    app.processEvents()
    assert window.home_button.isHidden() and window.table.isColumnHidden(home)
    assert library.load_track(conn, mine[0])["home_id"] is None
    assert pid


def test_home_library_sync_with_a_real_home(window, monkeypatch, tmp_path):
    """The window connected to a real Home Library (core/home_library.py's
    server, on this computer): Sync Now sends a new song and an edit, brings
    back an edit made there, and Copy to My Library copies a song here."""
    import time

    from PySide6.QtWidgets import QApplication

    from luxtunes.core import home_library, library, network_prefs
    from luxtunes.core.android import wifi
    from luxtunes.ui import home_ui
    from test_home_library import Window as Host, _song, free_ports, mp3

    app = QApplication.instance()
    conn = window.conn
    monkeypatch.setattr(wifi, "is_local", lambda address: True)
    monkeypatch.setattr(home_ui, "_on_home_network", lambda found: True)
    mine = home_library.identity(tmp_path / "id-here")
    monkeypatch.setattr(home_library, "identity", lambda folder=None: mine)
    host_identity = wifi.identity(tmp_path / "id-home")
    host = Host(tmp_path / "home.db", tmp_path / "HomeMedia", "home_share")
    shared = mp3(tmp_path / "HomeMedia" / "Music" / "s1.mp3", name="Night Swim",
                 artist="Example Band", album="Tides")
    only_home = mp3(tmp_path / "HomeMedia" / "Music" / "s2.mp3", audio=b"\x02" * 417,
                    name="Morning", artist="Example Band", album="Tides")
    host.call(lambda c: (_song(c, "1111111111111111", shared),
                         _song(c, "2222222222222222", only_home, name="Morning")))
    here = mp3(tmp_path / "here" / "a.mp3", name="Night Swim", artist="Example Band",
               album="Tides")
    new = mp3(tmp_path / "here" / "b.mp3", audio=b"\x03" * 417, name="First Snow",
              artist="Example Band", album="Winter")
    a = _song(conn, "AAAAAAAAAAAAAAAA", here)
    b = _song(conn, "BBBBBBBBBBBBBBBB", new, name="First Snow", album="Winter")

    paired = {}
    number = free_ports()
    session = home_library.pairing_session(wifi.fingerprint(host_identity[2]), rounds=1000,
                                           on_paired=lambda c: paired.update({c["id"]: c}))
    pairing = home_library.pairing_server(session, "127.0.0.1", number, host_identity)
    try:
        found = home_library.pair("127.0.0.1", number, session.code, "c" * 32, "Desk", mine,
                                  min_rounds=1000)
    finally:
        pairing.stop()
    server = home_library.HomeServer(host.path, lambda: paired, "127.0.0.1", number, host.call,
                                     lambda: str(tmp_path / "HomeMedia"),
                                     identity_files=host_identity)
    try:
        network_prefs.set_allowed(conn, "home_connect", True)
        home_library.set_server(conn, found)
        home_library.link(conn, {a: "1111111111111111"}, [b], send=True, keep="",
                          newest=home_library.Client(found).hello()["seq"])
        library.update_track_fields(conn, a, {"genre": "Dream Pop"})          # sent there
        host.call(lambda c: library.update_track_fields(c, 1, {"comments": "From home"}))
        window._refresh_home_tab()

        def wait(done):
            deadline = time.monotonic() + 30
            while not done() and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            assert done()

        window.home_sync.sync_now()
        wait(lambda: not window.home_sync.busy)
        assert library.load_track(conn, b)["home_id"] == "BBBBBBBBBBBBBBBB"
        assert host.call(lambda c: c.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]) == 3
        assert host.call(lambda c: library.load_track(c, 1)["genre"]) == "Dream Pop"
        track = library.load_track(conn, a)
        assert track["comments"] == "From home" and track["home_pending"] is None
        assert "sent" in window.home_sync.last_result
        app.processEvents()
        noted = [text for _when, text in window.activity.history]
        assert "“First Snow” sent to the Home Library." in noted        # (each, in recent messages)
        # The playlists here went to the Home Library too.
        here = {p["name"] for p in library.load_playlists(conn)
                if not p["is_folder"] and not p["is_master"]
                and (p["distinguished_kind"] or 200) >= 200}
        theirs = {p["name"] for p in host.call(library.load_playlists)}
        assert here and here <= theirs

        window.home_sync.copy_here([{"id": "2222222222222222", "name": "Morning"}])
        wait(lambda: not window.home_sync.copying)
        copy = conn.execute("SELECT * FROM tracks WHERE home_id = '2222222222222222'").fetchone()
        assert copy is not None and Path(copy["location"]).is_file()
        assert window._home_have() >= {"1111111111111111", "2222222222222222"}

        # A Home Library that cannot take playlists (an older LuxTunes), and an item
        # whose artwork it cannot read: the sync still catches up, and it is reachable.
        monkeypatch.setattr(home_library.HomeServer, "post_lists",
                            lambda self, body, computer: (404, {"error": "unknown"}))
        monkeypatch.setattr(home_library.HomeServer, "artwork", lambda self, item: None)
        library.create_playlist(conn, "Brand New")
        newest = host.call(lambda c: home_library.record_change(c, "1111111111111111",
                                                                {"artwork", "genre"}))
        window.home_sync.sync_now()
        wait(lambda: not window.home_sync.busy)
        assert window.home_sync.reachable and home_library.since(conn) == newest
        assert "update LuxTunes" in window.home_sync.last_result
        # A song whose file on the Home Library is damaged: the copy here replaces
        # it at the next sync, then is deleted here when that was asked.
        from luxtunes.core import trash
        monkeypatch.setattr(trash, "move_to_trash",
                            lambda location: (Path(location).unlink(), None)[1])
        broken = tmp_path / "HomeMedia" / "Music" / "s3.mp3"
        broken.write_bytes(bytes(200_000))
        host.call(lambda c: _song(c, "3333333333333333", str(broken), name="Low Tide"))
        host.call(lambda c: home_library.check_files(
            host.path, lambda new: home_library.save_keys(c, new)))
        good = mp3(tmp_path / "here" / "c.mp3", audio=b"\x04" * 417, name="Low Tide")
        c3 = _song(conn, "CCCCCCCCCCCCCCCC", good, name="Low Tide", home_id="3333333333333333")
        window.home_sync.delete_after_repair.add(c3)
        window.home_sync.sync_now()
        wait(lambda: not window.home_sync.busy)
        wait(lambda: library.load_track(conn, c3) is None)
        fixed = host.call(lambda c: c.execute("SELECT location FROM tracks WHERE persistent_id "
                                              "= '3333333333333333'").fetchone()[0])
        assert not home_library.file_damaged(fixed)
        assert "1 damaged song replaced" in window.home_sync.last_result
        assert window.home_sync.damaged == set()
        # A damaged song there with a working twin (sent from here): merged there,
        # and the song here is linked to the older one.
        older = tmp_path / "HomeMedia" / "Music" / "s5.mp3"
        older.write_bytes(bytes(200_000))
        twin = mp3(tmp_path / "HomeMedia" / "Music" / "s6.mp3", audio=b"\x06" * 417,
                   name="Snowfall")
        host.call(lambda c: (_song(c, "5555555555555555", str(older), name="Snowfall",
                                   total_time=60_000, date_added="2021-01-01T00:00:00Z",
                                   audio_key=home_library.DAMAGED),
                             _song(c, "6666666666666666", twin, name="Snowfall",
                                   total_time=60_000, date_added="2026-12-19T00:00:00Z")))
        snow = _song(conn, "DDDDDDDDDDDDDDDD", mp3(tmp_path / "here" / "d.mp3",
                                                    audio=b"\x06" * 417, name="Snowfall"),
                     name="Snowfall", home_id="6666666666666666")
        assert host.call(home_library.merge_duplicates) == 1
        window.home_sync._last_catch_up = 0.0
        window.home_sync.sync_now()
        wait(lambda: not window.home_sync.busy)
        app.processEvents()
        assert library.load_track(conn, snow)["home_id"] == "5555555555555555"
        # A damaged item that is a song here by its own id, while that song is
        # linked to the copy it sent (renamed here, so not matched): merged there.
        renamed_old = tmp_path / "HomeMedia" / "Music" / "s7.mp3"
        renamed_old.write_bytes(bytes(200_000))
        sent = mp3(tmp_path / "HomeMedia" / "Music" / "s8.mp3", audio=b"\x08" * 417, name="Ember")
        host.call(lambda c: (_song(c, "7777777777777777", str(renamed_old),
                                   name="Ember (ft. Example Singer)", total_time=70_000,
                                   date_added="2021-01-01T00:00:00Z", play_count=9,
                                   audio_key=home_library.DAMAGED),
                             _song(c, "8888888888888888", sent, name="Ember",
                                   total_time=70_000, date_added="2026-12-19T00:00:00Z")))
        ember = _song(conn, "7777777777777777", mp3(tmp_path / "here" / "e.mp3",
                                                    audio=b"\x08" * 417, name="Ember"),
                      name="Ember", home_id="8888888888888888")
        window.home_sync.sync_now()
        wait(lambda: not window.home_sync.busy)
        app.processEvents()
        assert library.load_track(conn, ember)["home_id"] == "7777777777777777"
        kept = host.call(lambda c: c.execute("SELECT name, play_count, location FROM tracks "
                                             "WHERE persistent_id = '7777777777777777'").fetchone())
        assert (kept[0], kept[1], kept[2]) == ("Ember", 9, sent)
        assert "1 duplicate merged" in window.home_sync.last_result
        # Two songs here wrongly linked to one item, one of them a damaged item
        # there by its own id: that one is linked to its own item and replaces it.
        wrong_old = tmp_path / "HomeMedia" / "Music" / "s9.mp3"
        wrong_old.write_bytes(bytes(200_000))
        host.call(lambda c: _song(c, "9999999999999998", str(wrong_old), name="Come Home",
                                  audio_key=home_library.DAMAGED))
        right = mp3(tmp_path / "here" / "f.mp3", audio=b"\x09" * 417, name="Come Home")
        wrongly = _song(conn, "9999999999999998", right, name="Come Home",
                        home_id="2222222222222222")         # (the copied song's item)
        window.home_sync.sync_now()
        wait(lambda: not window.home_sync.busy)
        app.processEvents()
        assert library.load_track(conn, wrongly)["home_id"] == "9999999999999998"
        fixed = host.call(lambda c: c.execute("SELECT location FROM tracks WHERE persistent_id "
                                              "= '9999999999999998'").fetchone()[0])
        assert not home_library.file_damaged(fixed)
        # A song here linked by mistake to an item another song here is linked
        # to, while its own id is an item there: linked to that one.
        twin_file = mp3(tmp_path / "HomeMedia" / "Music" / "s10.mp3", audio=b"\x0a" * 417,
                        name="Blue Hour")
        host.call(lambda c: _song(c, "ABCDEF0000000001", twin_file, name="Blue Hour"))
        mistaken = _song(conn, "ABCDEF0000000001", mp3(tmp_path / "here" / "g.mp3",
                                                         audio=b"\x0a" * 417, name="Blue Hour"),
                         name="Blue Hour", home_id="2222222222222222")
        window.home_sync.sync_now()
        wait(lambda: not window.home_sync.busy)
        app.processEvents()
        assert library.load_track(conn, mistaken)["home_id"] == "ABCDEF0000000001"
        # The same file as a song here that is linked already (a single and its
        # album, say): sent as a song of its own; a Home Library that cannot do
        # that leaves it unsent, with a message.
        import shutil
        second = tmp_path / "here" / "a-again.mp3"
        shutil.copy(library.load_track(conn, a)["location"], second)
        again = _song(conn, "ABCDEF0000000002", str(second), name="Night Swim",
                      album="Another Album", home_send=1)
        real_post = home_library.HomeServer.post_songs
        monkeypatch.setattr(home_library.HomeServer, "post_songs",
                            lambda self, body, computer: real_post(
                                self, {k: v for k, v in body.items() if k != "new"}, computer))
        window.home_sync.sync_now()
        wait(lambda: not window.home_sync.busy)
        app.processEvents()
        row = library.load_track(conn, again)
        assert row["home_id"] is None and row["home_send"] == 0
        assert "Update LuxTunes" in window.home_sync.last_result
        monkeypatch.setattr(home_library.HomeServer, "post_songs", real_post)
        window._send_to_home([again])
        wait(lambda: not window.home_sync.busy and library.load_track(conn, again)["home_id"])
        assert library.load_track(conn, again)["home_id"] not in (None, "1111111111111111")
        # A double-click on the Home tab plays an item from the Home Library,
        # brought into a cache: not added here, and its play not counted.
        from luxtunes.core import paths
        monkeypatch.setattr(paths, "cache_home", lambda: tmp_path / "cache")
        heard = []
        window.home_sync.preview("2222222222222222", lambda path, problem: heard.append(path))
        wait(lambda: heard)
        assert heard[0] is not None and heard[0].parent == home_ui.preview_folder()
        before = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
        played = []
        monkeypatch.setattr(window.player, "play_queue", lambda tracks, start: played.extend(tracks))
        window._play_home_item({"id": "2222222222222222", "name": "Morning"})
        assert played and played[0]["_home_item"] and played[0]["location"] == str(heard[0])
        window._on_track_finished(played[0])
        window._on_track_started(played[0])
        assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == before
        # An item changed from the Home tab (Get Info): saved there.
        # Each one shows in a progress bar at the bottom right; Stop leaves the rest unsent.
        window.home_sync.edit_home("2222222222222222", {"media_kind": "audiobook"},
                                   name="Morning")
        assert "home_edit" in window.activity.tasks
        wait(lambda: not window.home_sync._editing)
        assert host.call(lambda c: c.execute(
            "SELECT media_kind FROM tracks WHERE persistent_id = '2222222222222222'"
        ).fetchone()[0]) == "audiobook"
        assert window.activity.tasks["home_edit"]["detail"] == \
            "1 change saved on the Home Library."
        assert window.home_sync.unsent == {}
        window.home_sync.edit_home("2222222222222222", {"genre": "Folk"}, name="Morning")
        window.home_sync._stop_requested("home_edit")
        window.home_sync.edit_home("2222222222222222", {"genre": "Jazz"}, name="Morning")
        wait(lambda: not window.home_sync._editing)
        assert "stopped before" in window.activity.tasks["home_edit"]["detail"]
    finally:
        server.stop()


def test_import_itunes_library_moves_leaves_or_copies_its_files(window, tmp_path, monkeypatch):
    import time

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton

    from luxtunes.core import add_files, organize
    app = QApplication.instance()
    itunes = tmp_path / "iTunes Media"
    album = itunes / "Music" / "Fake Band" / "first album"
    album.mkdir(parents=True)
    for name in ("01 Opening Song.mp3", "02 Second Song.mp3"):
        (album / name).write_bytes(b"\x01" * 1000)
    lux = tmp_path / "Lux Media"
    organize.set_media_folder(window.conn, lux)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(FIXTURE), ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(itunes))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)

    def choose(label):
        def click():
            box = QApplication.activeModalWidget()
            assert isinstance(box, QMessageBox)
            assert {b.text() for b in box.findChildren(QPushButton)} >= {
                "Move to LuxTunes Media Folder", "Leave in iTunes Media Folder",
                "Copy to LuxTunes Media Folder"}
            next(b for b in box.findChildren(QPushButton) if b.text() == label).click()
        QTimer.singleShot(0, click)

    def finish():
        deadline = time.monotonic() + 20
        while window._transfer_worker is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert window._transfer_worker is None

    def where():
        return {r[0]: r[1] for r in window.conn.execute(
            "SELECT name, location FROM tracks WHERE name IN ('Opening Song', 'Second Song')")}

    # Leave: nothing moves; Keep organized (and Move) turned off.
    choose("Leave in iTunes Media Folder")
    window.import_itunes_library()
    assert window._transfer_worker is None
    assert not organize.is_enabled(window.conn) and not add_files.move_when_adding(window.conn)
    assert all(organize.is_inside(p, itunes) for p in where().values())
    assert organize.media_folder(window.conn) == lux          # (still the LuxTunes one)
    # Copy: copied in, originals kept; Keep organized on, Move off.
    choose("Copy to LuxTunes Media Folder")
    window.import_itunes_library()
    finish()
    assert organize.is_enabled(window.conn) and not add_files.move_when_adding(window.conn)
    assert all(organize.is_inside(p, lux) for p in where().values())
    assert (album / "01 Opening Song.mp3").is_file()
    # Move: Keep organized and Move both on; the iTunes folder's copies go.
    choose("Move to LuxTunes Media Folder")
    window.import_itunes_library()                 # (imported again: back in the iTunes folder)
    finish()
    assert organize.is_enabled(window.conn) and add_files.move_when_adding(window.conn)
    assert all(organize.is_inside(p, lux) and Path(p).is_file() for p in where().values())
    assert not album.exists()
    row = window.model.row_of(window.conn.execute(
        "SELECT id FROM tracks WHERE name = 'Opening Song'").fetchone()[0])
    assert organize.is_inside(window.model.track_at(row)["location"], lux)
