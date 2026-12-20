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
    QToolButton,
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
    "crossfade_seconds": 6,         # 1-15 (without crossfade, songs play gapless)
    "sound_check": False,
    "mini_on_top": True,            # the Mini Player stays above other windows
    "follow_lyrics": True,          # Pop-Out Player: highlight the line being sung
    "follow_search": False,         # a search changes what plays next (in the list it started from)
    "skip_sponsors": True,          # podcasts: skip sponsor segments (core/podcast_skips.py)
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
    """A short line of explanation under an option, in the dimmed text color."""
    label = QLabel(text)
    label.setWordWrap(True)
    label.setContentsMargins(24, 0, 0, 4)
    label.setObjectName("hintNote")         # (theme.py)
    return label


def _group(title: str) -> QGroupBox:
    """A titled box around related options, drawn a step apart from the page."""
    box = QGroupBox(title)
    box.setObjectName("prefsGroup")         # (theme.py)
    return box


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
        title = {"tv_streaming": "Allow TV Streaming", "home_share": "Share as the Home Library",
                 "home_connect": "Connect to a Home Library"}.get(feature, "Allow Wi-Fi Sync")
        first = (f"You are choosing to allow “{network_prefs.FEATURES[feature]}” on your "
                 "local network.")
    else:
        title = "Allow LuxTunes to Go Online"
        first = (f"You are choosing to let LuxTunes connect to the internet for “"
                 f"{network_prefs.FEATURES[feature]}” without asking each time.")
    answer = QMessageBox.question(
        parent, title, f"{first}\n\n{network_prefs.SENDS[feature]}",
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
            "Lists a compilation's songs together under its album artist,\n"
            "instead of under each song's artist.")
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
        self.sync_sound.setChecked(look["sync_done_sound"])
        self.ask_lookup = QCheckBox("Ask to look up track names online when a CD is inserted")
        self.ask_lookup.setChecked(cd.ask_lookup(self.conn))
        self.ask_lookup.setToolTip("When this is off, use Get Track Names on the CD's page.")
        layout = QVBoxLayout(page)
        layout.addLayout(name_form)
        layout.addWidget(_line())
        layout.addLayout(grid)
        layout.addWidget(_line())
        layout.addLayout(row)
        layout.addWidget(self.import_sound)
        layout.addWidget(self.sync_sound)
        layout.addWidget(self.ask_lookup)
        layout.addStretch(1)
        return page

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
        self.crossfade.setToolTip("When this is off, songs play one after another with no gap.")
        self.sound_check = QCheckBox("Sound Check")
        self.sound_check.setChecked(look["sound_check"])
        self.sound_check.setToolTip("Songs without volume information are measured in the "
                                    "background.")
        self.follow_search = QCheckBox("Playback follows search")
        self.follow_search.setChecked(look["follow_search"])
        self.follow_lyrics = QCheckBox("Highlight lyrics as they are sung")
        self.follow_lyrics.setChecked(look["follow_lyrics"])
        self.mini_on_top = QCheckBox("Keep the Mini Player on top of other windows")
        self.mini_on_top.setChecked(look["mini_on_top"])
        self.skip_sponsors = QCheckBox("Skip sponsored podcast segments")
        self.skip_sponsors.setChecked(look["skip_sponsors"])
        self.skip_sponsors.setToolTip("Skipped parts are shaded on the position bar.\n"
                                      "Click inside one to hear it.")

        sound = _group("Sound")
        sound_layout = QVBoxLayout(sound)
        sound_layout.addWidget(self.crossfade)
        sound_layout.addWidget(_hint("The next song fades in as the current one fades out."))
        sound_layout.addLayout(fade_row)
        sound_layout.addSpacing(6)
        sound_layout.addWidget(self.sound_check)
        sound_layout.addWidget(_hint("Plays songs at about the same volume."))
        playing = _group("While Playing")
        playing_layout = QVBoxLayout(playing)
        playing_layout.addWidget(self.follow_search)
        playing_layout.addWidget(_hint("Searching the playing list changes what plays next."))
        playing_layout.addWidget(self.follow_lyrics)
        playing_layout.addWidget(_hint("For songs with timed lyrics, in the Pop-Out Player."))
        playing_layout.addWidget(self.mini_on_top)
        playing_layout.addWidget(self.skip_sponsors)
        playing_layout.addWidget(_hint("Skips chapters marked as ads, and ads that repeat "
                                       "across your episodes."))
        layout = QVBoxLayout(page)
        layout.addWidget(sound)
        layout.addWidget(playing)
        layout.addStretch(1)
        return page

    def _advanced_tab(self) -> QWidget:
        page = QWidget()
        box = _group("LuxTunes Media folder location")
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

        self.move_files = QCheckBox("Move files instead of copying them")
        self.move_files.setChecked(add_files.move_when_adding(self.conn))
        self.move_files.setEnabled(self.keep_organized.isChecked())     # only when copying
        self.keep_organized.toggled.connect(self.move_files.setEnabled)

        self.delete_original = QCheckBox("Delete original after conversion")
        self.delete_original.setChecked(convert.delete_original(self.conn))

        adding = _group("Adding Files")
        adding_layout = QVBoxLayout(adding)
        adding_layout.addWidget(self.keep_organized)
        adding_layout.addWidget(_hint("Copies files you add into the LuxTunes Media folder, "
                                      "sorted by artist and album."))
        adding_layout.addWidget(self.move_files)
        converting = _group("Converting")
        converting_layout = QVBoxLayout(converting)
        converting_layout.addWidget(self.delete_original)
        converting_layout.addWidget(_hint("Moves the original file to the Trash after it is "
                                          "converted."))

        layout = QVBoxLayout(page)
        layout.addWidget(box)
        layout.addWidget(adding)
        layout.addWidget(converting)
        layout.addStretch(1)
        return page

    def _network_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        intro = QLabel("Choose what LuxTunes may do online without asking first.")
        intro.setWordWrap(True)
        intro.setToolTip("How LuxTunes uses the network: Help → LuxTunes Help → "
                         "Network and privacy.")
        layout.addWidget(intro)
        layout.addSpacing(6)
        self.network_boxes: dict[str, QCheckBox] = {}
        allowed = network_prefs.all_allowed(self.conn)
        for feature, text in network_prefs.FEATURES.items():
            if feature in PODCAST_FEATURES:
                continue                    # in Podcast Settings, with the rest of podcasts
            if feature in network_prefs.EITHER:
                continue                    # the Home Library's choice, last (below)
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
        # The Home Library, last: this library shared as the Home Library, or
        # connected to one, as two buttons side by side (one or the other, or
        # neither: a click on the chosen one turns it off); then the paired
        # computers, or the Home Library, under them.
        from luxtunes.ui.home_ui import HomeSettings
        layout.addSpacing(10)
        home_row = QHBoxLayout()
        home_row.addWidget(QLabel("Home Library:"))
        home_row.addSpacing(6)
        pair = QHBoxLayout()
        pair.setSpacing(0)
        for feature, text, segment in (("home_share", "Share This Library", "first"),
                                       ("home_connect", "Connect to a Home Library", "last")):
            button = QToolButton()
            button.setObjectName("viewButton")           # (theme.py: joined, as one control)
            button.setProperty("segment", segment)
            button.setText(text)
            button.setCheckable(True)
            button.setChecked(allowed[feature])
            button.setStyleSheet("padding: 3px 12px;")
            button.setToolTip(network_prefs.SENDS[feature] + "\n\nClick it again to turn it off.")
            button.toggled.connect(lambda on, f=feature, b=button: self._network_toggled(f, b, on))
            pair.addWidget(button)
            self.network_boxes[feature] = button
        home_row.addLayout(pair)
        home_row.addStretch(1)
        layout.addLayout(home_row)
        choice = QLabel("One or the other: share the library of the computer that keeps every "
                        "song, and connect each other computer to it.")
        choice.setWordWrap(True)
        choice.setObjectName("hintNote")
        layout.addWidget(choice)
        self.home_settings = HomeSettings(self.conn, self.parent())
        layout.addWidget(self.home_settings)
        share_box = self.network_boxes["home_share"]
        connect_box = self.network_boxes["home_connect"]

        def follow(box, other):
            if box.isChecked() and other.isChecked():
                other.setChecked(False)
            self.home_settings.set_modes(share_box.isChecked(), connect_box.isChecked())
        share_box.toggled.connect(lambda _=False: follow(share_box, connect_box))
        connect_box.toggled.connect(lambda _=False: follow(connect_box, share_box))
        self.home_settings.set_modes(share_box.isChecked(), connect_box.isChecked())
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
        home_before = network_prefs.allowed(self.conn, "home_share")
        for feature, box in sorted(self.network_boxes.items(), key=lambda e: e[1].isChecked()):
            # (the boxes turned off first: of the two Home Library ones, only one is on)
            network_prefs.set_allowed(self.conn, feature, box.isChecked() and box.isEnabled())
        if not home_before and network_prefs.allowed(self.conn, "home_share"):
            from luxtunes.core import home_library
            from luxtunes.core.android import wifi
            try:
                wifi.ask_firewall(home_library.port(self.conn))
            except OSError:
                pass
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
        s.setValue("prefs/skip_sponsors", self.skip_sponsors.isChecked())
        self.accept()
