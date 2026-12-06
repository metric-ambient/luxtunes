"""Edit → Preferences (Ctrl+,).

General: the library's name, which sources show in the sidebar, text sizes,
the Grid view's color, source icons and list checkboxes, and what happens
when you insert a CD (plus Import Settings…) and the sounds when an import
or an iPod sync ends.
Advanced: the LuxTunes Media folder and keeping it organized.
Network: what may go online without asking each time (core/network_prefs.py).
All of it is off at first; turning one on asks you to confirm.

Otherwise LuxTunes asks every time before going online (see
MainWindow._approve_internet).
"""

from __future__ import annotations

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from luxtunes.core import add_files, cd, convert, encoders, library, network_prefs, organize
from luxtunes.ui.tab_memory import remember_tab

# Look-and-feel choices, kept in the app's settings (QSettings), with their defaults.
APPEARANCE = {
    "show_movies": True,            # Sources: Movies
    "show_tv_shows": True,          # Sources: TV Shows
    "show_podcasts": True,          # Sources: Podcasts
    "show_audiobooks": True,        # Sources: Audiobooks
    "source_text": "small",         # sidebar text: small / large
    "list_text": "small",           # song list text: small / large
    "grid_dark": True,              # Grid View: dark / light
    "show_source_icons": True,
    "show_list_checkboxes": True,
    "group_compilations": True,     # a compilation's songs stay together when sorting/browsing by artist
    "import_done_sound": True,      # play the desktop's notification sound after a CD import
    "sync_done_sound": True,        # ... and after a device sync
    # Playback tab
    "crossfade": False,
    "crossfade_seconds": 6,         # 1-15
    "gapless": False,
    "sound_check": False,
    "mini_on_top": True,            # the Mini Player stays above other windows
    "follow_lyrics": True,          # Pop-Out Player: highlight the line being sung
    "follow_search": False,         # a search changes what plays next (in the list it started from)
}


def appearance(settings: QSettings) -> dict:
    """The look-and-feel choices (defaults for anything not set yet)."""
    out = {}
    for key, default in APPEARANCE.items():
        value = settings.value(f"prefs/{key}", default)
        if isinstance(default, bool):
            value = value if isinstance(value, bool) else str(value).lower() in ("true", "1")
        elif isinstance(default, int):
            try:
                value = int(value)
            except (TypeError, ValueError):
                value = default
        out[key] = value
    return out


def _hint(text: str) -> QLabel:
    """A short line of explanation under an option, in the dimmed tip color."""
    label = QLabel(text)
    label.setWordWrap(True)
    label.setContentsMargins(24, 0, 0, 4)
    label.setObjectName("hintNote")         # (theme.py)
    return label


def _line() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFrameShadow(QFrame.Shadow.Sunken)
    return line


def ask_windows_firewall(conn, feature: str = "wifi_sync") -> None:
    """Wi-Fi sync or TV streaming just turned on: on Windows and on a Mac, the
    firewall asks now whether LuxTunes may accept connections
    (core/android/wifi.py, ask_firewall)."""
    from luxtunes.core import tv_streaming
    from luxtunes.core.android import pairing, wifi
    try:
        if feature == "tv_streaming":
            wifi.ask_firewall(tv_streaming.port(conn))
        else:
            wifi.ask_firewall(pairing.port(conn))
    except OSError:
        pass


# Shown in Podcast Settings, with the rest of podcasts, not on the Network tab.
PODCAST_FEATURES = ("podcasts", "podcasts_startup")


def confirm_going_online(parent, feature: str) -> bool:
    """Before something may go online (or on the local network) without asking:
    say plainly what it means and what it sends. True after a yes."""
    if feature in network_prefs.LOCAL:
        title = "Allow TV Streaming" if feature == "tv_streaming" else "Allow Wi-Fi Sync"
        first = (f"You are choosing to allow “{network_prefs.FEATURES[feature]}” on your "
                 "local network.")
    else:
        title = "Allow LuxTunes to Go Online"
        first = (f"You are choosing to let LuxTunes connect to the internet for “"
                 f"{network_prefs.FEATURES[feature]}” without asking each time.")
    answer = QMessageBox.question(
        parent, title,
        f"{first}\n\n{network_prefs.SENDS[feature]}\n\nYou can turn this off again at any "
        "time.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel)
    return answer == QMessageBox.StandardButton.Yes


class PreferencesDialog(QDialog):
    def __init__(self, conn, parent=None, settings: QSettings | None = None):
        super().__init__(parent)
        self.conn = conn
        self.settings = settings if settings is not None else QSettings("LuxTunes", "LuxTunes")
        self.setWindowTitle("Preferences")
        self.resize(540, 460)
        self._folder = str(organize.media_folder(conn))
        self.old_folder = self._folder           # to point songs at a moved folder after OK
        self._import_settings = encoders.load(conn)

        tabs = QTabWidget()
        tabs.addTab(self._general_tab(), "General")
        tabs.addTab(self._playback_tab(), "Playback")
        tabs.addTab(self._advanced_tab(), "Advanced")
        tabs.addTab(self._network_tab(), "Network")
        remember_tab(tabs, "preferences", "General")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(tabs, 1)
        layout.addWidget(buttons)

    def _general_tab(self) -> QWidget:
        page = QWidget()
        look = appearance(self.settings)
        self.library_name = QLineEdit(library.library_name(self.conn))
        name_form = QFormLayout()
        name_form.addRow("Library Name:", self.library_name)

        self.show_movies = QCheckBox("Movies")
        self.show_movies.setChecked(look["show_movies"])
        self.show_tv_shows = QCheckBox("TV Shows")
        self.show_tv_shows.setChecked(look["show_tv_shows"])
        self.show_podcasts = QCheckBox("Podcasts")
        self.show_podcasts.setChecked(look["show_podcasts"])
        self.show_audiobooks = QCheckBox("Audiobooks")
        self.show_audiobooks.setChecked(look["show_audiobooks"])
        sources = QHBoxLayout()
        for box in (self.show_movies, self.show_tv_shows, self.show_podcasts, self.show_audiobooks):
            sources.addWidget(box)
        sources.addStretch(1)
        name_form.addRow("Sources:", sources)

        def size_combo(value):
            combo = QComboBox()
            combo.addItem("Small", "small")
            combo.addItem("Large", "large")
            combo.setCurrentIndex(1 if value == "large" else 0)
            return combo

        self.source_text = size_combo(look["source_text"])
        self.list_text = size_combo(look["list_text"])
        self.grid_view = QComboBox()
        self.grid_view.addItem("Dark", True)
        self.grid_view.addItem("Light", False)
        self.grid_view.setCurrentIndex(0 if look["grid_dark"] else 1)
        self.source_icons = QCheckBox("Show source icons")
        self.source_icons.setChecked(look["show_source_icons"])
        self.list_checkboxes = QCheckBox("Show list checkboxes")
        self.list_checkboxes.setChecked(look["show_list_checkboxes"])
        grid = QGridLayout()
        grid.addWidget(QLabel("Source Text:"), 0, 0, Qt.AlignmentFlag.AlignRight)
        grid.addWidget(self.source_text, 0, 1)
        grid.addWidget(self.source_icons, 0, 2)
        grid.addWidget(QLabel("List Text:"), 1, 0, Qt.AlignmentFlag.AlignRight)
        grid.addWidget(self.list_text, 1, 1)
        grid.addWidget(self.list_checkboxes, 1, 2)
        grid.addWidget(QLabel("Grid View:"), 2, 0, Qt.AlignmentFlag.AlignRight)
        grid.addWidget(self.grid_view, 2, 1)
        self.group_compilations = QCheckBox("Group compilations when browsing")
        self.group_compilations.setChecked(look["group_compilations"])
        self.group_compilations.setToolTip(
            "On: a compilation's songs stay together under its Album Artist (or Various "
            "Artists) when you sort or browse by artist. In Grid → Artists each song also "
            "shows under its artists who have songs outside compilations.\nOff: each song "
            "is listed under its own artist.")
        grid.addWidget(self.group_compilations, 2, 2)
        grid.setColumnStretch(3, 1)

        self.insert_action = QComboBox()
        for value, label in cd.INSERT_ACTIONS:
            self.insert_action.addItem(label, value)
        self.insert_action.setCurrentIndex(max(0, self.insert_action.findData(cd.insert_action(self.conn))))
        settings_button = QPushButton("Import Settings…")
        settings_button.clicked.connect(self._edit_import_settings)
        row = QHBoxLayout()
        row.addWidget(QLabel("When you insert a CD:"))
        row.addWidget(self.insert_action)
        row.addWidget(settings_button)
        row.addStretch(1)
        self.import_sound = QCheckBox("Play a sound when a CD finishes importing")
        self.import_sound.setChecked(look["import_done_sound"])
        self.sync_sound = QCheckBox("Play a sound when a device finishes syncing")
        test_sound = QPushButton("Test Sound")
        test_sound.setToolTip("Play the sound now, and say what happened if it can't")
        test_sound.clicked.connect(self._test_sound)
        sound_row = QHBoxLayout()
        sound_row.addWidget(self.sync_sound)
        sound_row.addStretch(1)
        sound_row.addWidget(test_sound)
        self.sync_sound.setChecked(look["sync_done_sound"])
        self.ask_lookup = QCheckBox("Ask to look up track names online when a CD is inserted")
        self.ask_lookup.setChecked(cd.ask_lookup(self.conn))
        online = QLabel("Looking up CD track names or artwork online always asks first. With "
                        "this off, use Get Track Names on the CD's page, or Get Track Info "
                        "Online… on imported songs.")
        online.setWordWrap(True)
        online.setObjectName("hintNote")    # a tip: the dimmed text color (theme.py)
        layout = QVBoxLayout(page)
        layout.addLayout(name_form)
        layout.addWidget(_line())
        layout.addLayout(grid)
        layout.addWidget(_line())
        layout.addLayout(row)
        layout.addWidget(self.import_sound)
        layout.addLayout(sound_row)
        layout.addWidget(self.ask_lookup)
        layout.addWidget(online)
        layout.addStretch(1)
        return page

    def _test_sound(self):
        """Play the "done" sound now; if it can't, show each step that failed."""
        from luxtunes.core import sounds
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            played, steps = sounds.play_now()
        finally:
            QApplication.restoreOverrideCursor()
        if not played:
            QMessageBox.warning(self, "Test Sound", "The sound couldn't be played:\n\n"
                                + "\n".join(steps[-8:]))

    def _edit_import_settings(self):
        from luxtunes.ui.import_settings import ImportSettingsDialog
        dialog = ImportSettingsDialog(self._import_settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._import_settings = dialog.result_settings()

    def _playback_tab(self) -> QWidget:
        page = QWidget()
        look = appearance(self.settings)
        self.crossfade = QCheckBox("Crossfade songs")
        self.crossfade.setChecked(look["crossfade"])
        self.crossfade_seconds = QSlider(Qt.Orientation.Horizontal)
        self.crossfade_seconds.setRange(1, 15)
        self.crossfade_seconds.setValue(max(1, min(15, look["crossfade_seconds"])))
        self.crossfade_seconds.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.crossfade_seconds.setTickInterval(1)
        seconds = QLabel()
        update = lambda v: seconds.setText(f"{v} second{'s' if v != 1 else ''}")
        self.crossfade_seconds.valueChanged.connect(update)
        update(self.crossfade_seconds.value())
        self.crossfade.toggled.connect(self.crossfade_seconds.setEnabled)
        self.crossfade_seconds.setEnabled(self.crossfade.isChecked())
        fade_row = QHBoxLayout()
        fade_row.setContentsMargins(24, 0, 0, 0)
        fade_row.addWidget(QLabel("1 s"))
        fade_row.addWidget(self.crossfade_seconds, 1)
        fade_row.addWidget(QLabel("15 s"))
        fade_row.addSpacing(10)
        fade_row.addWidget(seconds)
        self.crossfade.setToolTip("The next song fades in as the current one fades out.")
        self.gapless = QCheckBox("Gapless playback")
        self.gapless.setChecked(look["gapless"])
        self.gapless.setToolTip("The next song is made ready early and starts as soon as the "
                                "current one ends, for live albums and continuous mixes. "
                                "(With crossfade on, songs overlap instead.)")
        self.sound_check = QCheckBox("Sound Check")
        self.sound_check.setChecked(look["sound_check"])
        self.sound_check.setToolTip(
            "LuxTunes uses each song's volume tags, and measures songs without them in the "
            "background (this needs FFmpeg, and takes a while for a big library the first "
            "time). The levels also go to iPods and phones.")
        self.follow_search = QCheckBox("Playback follows search")
        self.follow_search.setChecked(look["follow_search"])
        self.follow_search.setToolTip(
            "On: while songs play from a list, searching that list changes what plays next to "
            "the songs that match.\nOff: what plays next stays the list it was started from, "
            "so you can search and edit while the music plays, until you start something new.")
        self.follow_lyrics = QCheckBox("Highlight lyrics as they are sung")
        self.follow_lyrics.setChecked(look["follow_lyrics"])
        self.follow_lyrics.setToolTip("For songs with timed lyrics (Get Lyrics Online… adds them "
                                      "where it can), the line being sung is lit up and kept in "
                                      "the middle.")
        self.mini_on_top = QCheckBox("Keep the Mini Player on top of other windows")
        self.mini_on_top.setChecked(look["mini_on_top"])

        # Two groups, each option with one short line under it; the full
        # explanation is in each option's tooltip.
        sound = QGroupBox("Sound")
        sound_layout = QVBoxLayout(sound)
        sound_layout.addWidget(self.crossfade)
        sound_layout.addLayout(fade_row)
        for widget, text in (
                (self.gapless, "Songs play one after another with no pause."),
                (self.sound_check, "Plays songs at about the same volume.")):
            sound_layout.addWidget(widget)
            sound_layout.addWidget(_hint(text))
        playing = QGroupBox("While Playing")
        playing_layout = QVBoxLayout(playing)
        for widget, text in (
                (self.follow_search, "Searching the playing list changes what plays next."),
                (self.follow_lyrics, "In the Pop-Out Player's lyrics."),
                (self.mini_on_top, "")):
            playing_layout.addWidget(widget)
            if text:
                playing_layout.addWidget(_hint(text))
        layout = QVBoxLayout(page)
        layout.addWidget(sound)
        layout.addWidget(playing)
        layout.addStretch(1)
        return page

    def _advanced_tab(self) -> QWidget:
        page = QWidget()
        box = QGroupBox("LuxTunes Media folder location")
        self.folder_label = QLabel(self._folder)
        self.folder_label.setWordWrap(True)
        self.folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        change = QPushButton("Change…")
        change.clicked.connect(self._change_folder)
        row = QHBoxLayout()
        row.addWidget(self.folder_label, 1)
        row.addWidget(change, 0, Qt.AlignmentFlag.AlignTop)
        box.setLayout(row)

        self.keep_organized = QCheckBox("Keep LuxTunes Media folder organized")
        self.keep_organized.setChecked(organize.is_enabled(self.conn))
        note = QLabel("Copies songs you add into the LuxTunes Media folder, places files into "
                      "album and artist folders, and names the files based on the disc number, "
                      "track number, and the song title. Turn it off to use any folder as it is "
                      "(e.g. a shared drive): songs you add stay where they are, and nothing "
                      "is renamed or moved.")
        note.setWordWrap(True)
        note.setContentsMargins(24, 0, 0, 0)
        note.setObjectName("hintNote")      # a tip: the dimmed text color (theme.py)

        self.move_files = QCheckBox("Move original files on import")
        self.move_files.setChecked(add_files.move_when_adding(self.conn))
        self.move_files.setEnabled(self.keep_organized.isChecked())     # only when copying
        self.keep_organized.toggled.connect(self.move_files.setEnabled)
        move_note = QLabel("With the folder kept organized, songs you add are copied into it. "
                           "With this on, they're moved there instead, so the originals "
                           "don't stay behind.")
        move_note.setWordWrap(True)
        move_note.setContentsMargins(24, 0, 0, 0)
        move_note.setObjectName("hintNote")      # a tip: the dimmed text color (theme.py)

        self.delete_original = QCheckBox("Delete original after conversion")
        self.delete_original.setChecked(convert.delete_original(self.conn))
        delete_note = QLabel("After Create MP3, AAC or iPod Version works, the "
                             "original file (FLAC, AVI…) goes to the Trash and the new version "
                             "takes its place in your library, keeping its plays, rating and "
                             "playlists.")
        delete_note.setWordWrap(True)
        delete_note.setContentsMargins(24, 0, 0, 0)
        delete_note.setObjectName("hintNote")      # a tip: the dimmed text color (theme.py)

        layout = QVBoxLayout(page)
        layout.addWidget(box)
        layout.addWidget(self.keep_organized)
        layout.addWidget(note)
        layout.addWidget(self.move_files)
        layout.addWidget(move_note)
        layout.addWidget(self.delete_original)
        layout.addWidget(delete_note)
        layout.addStretch(1)
        return page

    def _network_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        intro = QLabel("LuxTunes only goes online when you ask it to, and asks you first each "
                       "time. Tick what may go ahead without asking. The bottom bar shows "
                       "whenever LuxTunes connects, and each connection is only as long as that "
                       "one request: nothing stays connected or runs in the background. "
                       "LuxTunes accepts no connections, except a phone you pair for Wi-Fi "
                       "sync and a TV you pair for streaming, if you allow those below.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        layout.addSpacing(6)
        self.network_boxes: dict[str, QCheckBox] = {}
        allowed = network_prefs.all_allowed(self.conn)
        for feature, text in network_prefs.FEATURES.items():
            if feature in PODCAST_FEATURES:
                continue                    # in Podcast Settings, with the rest of podcasts
            box = QCheckBox(text)
            box.setChecked(allowed[feature])
            box.setToolTip(network_prefs.SENDS[feature])
            box.toggled.connect(lambda on, f=feature, b=box: self._network_toggled(f, b, on))
            layout.addWidget(box)
            self.network_boxes[feature] = box
        # Podcasts: refreshing without asking (and at startup) is set in Podcast Settings.
        podcast_row = QHBoxLayout()
        self.podcast_network_note = QLabel()
        self._show_podcast_network()
        podcast_settings = QPushButton("Podcast Settings…")
        podcast_settings.clicked.connect(self._open_podcast_settings)
        podcast_row.addWidget(self.podcast_network_note)
        podcast_row.addWidget(podcast_settings)
        podcast_row.addStretch(1)
        layout.addLayout(podcast_row)
        # TVs: paired with a one-time code (only while TV streaming is allowed).
        from luxtunes.ui.tv_ui import PairedTvs
        streaming = getattr(self.parent(), "tv_streaming", None)
        tv_row = QHBoxLayout()
        tv_row.addWidget(QLabel("Paired TVs:"))
        self.pair_tv = QPushButton("Pair a TV…")
        self.pair_tv.clicked.connect(self._pair_tv)
        tv_row.addStretch(1)
        tv_row.addWidget(self.pair_tv)
        layout.addSpacing(6)
        layout.addLayout(tv_row)
        self.paired_tvs = PairedTvs(self.conn, streaming)
        layout.addWidget(self.paired_tvs)
        tv_box = self.network_boxes.get("tv_streaming")
        if tv_box is not None:
            self.pair_tv.setEnabled(tv_box.isChecked())
            tv_box.toggled.connect(lambda _=False: self.pair_tv.setEnabled(tv_box.isChecked()))
        note = QLabel("Song info and lyrics still only look up the songs you choose (right-click "
                      "→ Get Track Info Online… or Get Lyrics Online…); ticking them just skips the "
                      "question. Updates are never installed without asking.")
        note.setWordWrap(True)
        note.setObjectName("hintNote")      # a tip: the dimmed text color (theme.py)
        layout.addSpacing(6)
        layout.addWidget(note)
        layout.addStretch(1)
        return page

    def _network_toggled(self, feature: str, box: QCheckBox, on: bool):
        """Turning one on: say plainly what it means, and only keep it on after a yes."""
        if on and not confirm_going_online(self, feature):
            box.blockSignals(True)
            box.setChecked(False)
            box.blockSignals(False)

    def _pair_tv(self):
        """Pair a TV…: TV streaming (already confirmed by its box) is turned on
        now, so the TV can connect once it is paired."""
        from luxtunes.ui.tv_ui import PairTvDialog
        if not network_prefs.allowed(self.conn, "tv_streaming"):
            network_prefs.set_allowed(self.conn, "tv_streaming", True)
            ask_windows_firewall(self.conn, "tv_streaming")
        streaming = getattr(self.parent(), "tv_streaming", None)
        PairTvDialog(self.conn, streaming, self.parent() or self).exec()
        self.paired_tvs.refresh()

    def _show_podcast_network(self):
        refresh = network_prefs.allowed(self.conn, "podcasts")
        startup = network_prefs.allowed(self.conn, "podcasts_startup")
        self.podcast_network_note.setText(
            "Podcasts: " + ("refreshed without asking, and when LuxTunes starts" if startup
                            else "refreshed without asking" if refresh
                            else "refreshing asks first") + ".")

    def _open_podcast_settings(self):
        from luxtunes.ui.podcast_window import PodcastSettingsDialog
        PodcastSettingsDialog(self.conn, self).exec()
        self._show_podcast_network()

    def _change_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Change LuxTunes Media Folder Location",
                                                  self._folder)
        if folder:
            self._folder = folder
            self.folder_label.setText(folder)

    def _save(self):
        organize.set_enabled(self.conn, self.keep_organized.isChecked())
        organize.set_media_folder(self.conn, self._folder)
        add_files.set_move_when_adding(self.conn, self.move_files.isChecked())
        convert.set_delete_original(self.conn, self.delete_original.isChecked())
        wifi_before = network_prefs.allowed(self.conn, "wifi_sync")
        tv_before = network_prefs.allowed(self.conn, "tv_streaming")
        for feature, box in self.network_boxes.items():
            network_prefs.set_allowed(self.conn, feature, box.isChecked() and box.isEnabled())
        if not wifi_before and network_prefs.allowed(self.conn, "wifi_sync"):
            ask_windows_firewall(self.conn)
        if not tv_before and network_prefs.allowed(self.conn, "tv_streaming"):
            ask_windows_firewall(self.conn, "tv_streaming")
        cd.set_insert_action(self.conn, self.insert_action.currentData())
        cd.set_ask_lookup(self.conn, self.ask_lookup.isChecked())
        encoders.save(self.conn, self._import_settings)
        if self.library_name.text().strip():
            library.set_library_name(self.conn, self.library_name.text())
        s = self.settings
        s.setValue("prefs/show_movies", self.show_movies.isChecked())
        s.setValue("prefs/show_tv_shows", self.show_tv_shows.isChecked())
        s.setValue("prefs/show_podcasts", self.show_podcasts.isChecked())
        s.setValue("prefs/show_audiobooks", self.show_audiobooks.isChecked())
        s.setValue("prefs/import_done_sound", self.import_sound.isChecked())
        s.setValue("prefs/sync_done_sound", self.sync_sound.isChecked())
        s.setValue("prefs/crossfade", self.crossfade.isChecked())
        s.setValue("prefs/crossfade_seconds", self.crossfade_seconds.value())
        s.setValue("prefs/gapless", self.gapless.isChecked())
        s.setValue("prefs/sound_check", self.sound_check.isChecked())
        s.setValue("prefs/mini_on_top", self.mini_on_top.isChecked())
        s.setValue("prefs/follow_lyrics", self.follow_lyrics.isChecked())
        s.setValue("prefs/source_text", self.source_text.currentData())
        s.setValue("prefs/list_text", self.list_text.currentData())
        s.setValue("prefs/grid_dark", bool(self.grid_view.currentData()))
        s.setValue("prefs/show_source_icons", self.source_icons.isChecked())
        s.setValue("prefs/show_list_checkboxes", self.list_checkboxes.isChecked())
        s.setValue("prefs/group_compilations", self.group_compilations.isChecked())
        s.setValue("prefs/follow_search", self.follow_search.isChecked())
        self.accept()
