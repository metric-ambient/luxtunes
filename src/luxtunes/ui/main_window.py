"""The LuxTunes main window:

    +----------------------------------------------------------------------+
    | [▯] Music Movies … Devices |  [ activity display ]  | views  search   |
    +------------+---------------------------------------------------------+
    | PLAYLISTS  |  Screen title                 [its buttons]  ⋯          |
    |   ...      |  ✓ Name   Time  Artist  Album  Genre  Rating ...        |
    |            |                song list                                |
    +------+-----+---------------------------------------------------------+
    | art  | Song      ⇄  |◀  ▶  ▶|  ↻     Up Next Radio Sleep EQ  volume   |
    |      | Artist       ----- seek bar -----     5,000 songs, 14.2 days  |
    +------+---------------------------------------------------------------+
"""

from __future__ import annotations

import json
import logging
import os
import random
from collections import Counter
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPainter, QPalette, QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QCheckBox,
    QDialog,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QSplitter,
    QButtonGroup,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from luxtunes import __version__
from luxtunes.core import (add_files, artwork, cd, convert, encoders, equalizer, library, organize,
                           smart, tag_sync, trash)
from luxtunes.core import edits
from luxtunes.core import radio
from luxtunes.core.tags import UNCHANGED, TagError
from luxtunes.core.paths import file_uri, find_file, nearest_existing_folder
from luxtunes.importer.itunes_xml import import_library
from luxtunes.ui import formatting, theme
from luxtunes.ui.player import REPEAT_ALL, REPEAT_OFF, REPEAT_ONE, Player
from luxtunes.core.albums import album_key, albums_in_order, featured_on, grid_artists
from luxtunes.ui.about import AboutDialog
from luxtunes.ui.album_view import TrackTableView
from luxtunes.ui.art_cache import ART_CACHE
from luxtunes.ui.artwork_window import ArtworkWindow
from luxtunes.ui.mini_player import MiniPlayer
from luxtunes.ui.sleep_timer import SleepTimer, SleepTimerPopup, clock, left_text
from luxtunes.ui.cover_flow import CoverFlow
from luxtunes.ui.cd_page import CdPage
from luxtunes.ui.device_page import DevicePage
from luxtunes.ui.video_panel import VideoPanel
from luxtunes.core.android import device as android_device
from luxtunes.core.android import sync as android_sync
from luxtunes.core.ipod import device as ipod_device
from luxtunes.core.ipod import settings as ipod_settings
from luxtunes.ui.equalizer_window import EqualizerWindow
from luxtunes.ui.get_info import InfoDialog, MultiInfoDialog
from luxtunes.ui.featured_panel import FeaturedPanel
from luxtunes.ui.radio_ui import OpinionDelegate, RadioBar
from luxtunes.ui.genre_completer import FIELDS as SUGGESTED, FieldDelegate
from luxtunes.ui.grid_view import GridView
from luxtunes.ui import line_icons
from luxtunes.ui.media_bar import (
    ArtCorner,
    ArtThumb,
    ClickLabel,
    DevicesButton,
    ElidedLabel,
    Follow,
    LibraryTab,
    MediaBarSizer,
    SearchButton,
    TopBar,
    TopBarSizer,
)
from luxtunes.ui.playlist_window import PlaylistWindow
from luxtunes.ui import album_view
from luxtunes.ui.preferences import PreferencesDialog, appearance
from luxtunes.ui.view_options import ViewOptionsDialog
from luxtunes.ui.track_model import (
    ALBUM_GROUP_COLUMN,
    ALBUM_RATING_COLUMN,
    ALBUM_TRACK_COLUMN,
    ARTIST_COLUMN,
    COLUMN_INDEX,
    FIXED_COLUMNS,
    NAME_COLUMN,
    RADIO_FROM_COLUMN,
    RADIO_OPINION_COLUMN,
    COLUMNS,
    ENABLED_COLUMN,
    RATING_COLUMN,
    TrackTableModel,
)
from luxtunes.ui.widgets import (
    SOURCE_MOVIES,
    SOURCE_MUSIC,
    SOURCE_AUDIOBOOKS,
    SOURCE_PODCASTS,
    SOURCE_RADIO,
    SOURCE_RADIO_LIKES,
    SOURCE_TV_SHOWS,
    SOURCE_UP_NEXT,
    NETWORK_DEVICE,
    NETWORK_PREFIX,
    cd_icon,
    device_icon,
    phone_icon,
    playlist_icon,
    ArtworkPane,
    JumpSlider,
    RatingDelegate,
    Sidebar,
)
from luxtunes.ui.activity import ActivityHub, DeviceStrip, MessagesPopup, StatusLine

VIDEO_KINDS = ("movie", "tvshow")
log = logging.getLogger(__name__)

NEW_EPISODES_KEY = "podcasts/new_episodes"   # the number on the Podcasts tab
NEW_EPISODE_IDS_KEY = "podcasts/new_episode_ids"   # those episodes' track ids, "12,15"

# Bump if COLUMNS changes, so column layouts saved for another order are ignored.
HEADER_LAYOUT_VERSION = 3  # 2: all columns added; 3: Album List columns
# Columns added since layout version 3. They go at the end of COLUMNS (so a
# layout saved before still lines up) and start hidden in such a layout.
NEW_COLUMNS = ("featured_artist", "radio_opinion", "radio_from", "artists", "progress", "home")
PROGRESS_GROUPS = ("podcast", "audiobook")          # where Progress shows unless hidden

VIEW_MODES = ("list", "album", "grid", "coverflow")
VIEW_TIPS = ("List", "Album", "Grid", "Carousel")
VIEW_LABELS = ("List", "Album", "Grid", "Carousel")       # under the view buttons
VIEW_SHAPES = ("list", "album", "grid", "carousel")
MEDIA_MARGIN = 0                                        # the art fills the bar's corner
# The library's sections, as tabs at the top left (their Library entries in the
# sidebar are hidden; Preferences → General → Sources chooses which show).
LIBRARY_TABS = ((SOURCE_MUSIC, "Music", "music"), (SOURCE_MOVIES, "Movies", "movie"),
                (SOURCE_TV_SHOWS, "TV Shows", "tv_filled"), (SOURCE_PODCASTS, "Podcasts", "mic"),
                (SOURCE_AUDIOBOOKS, "Audiobooks", "audiobooks"))
# Columns shown in a fresh Album List layout, in order.
ALBUM_LAYOUT = ("album_group", "album_track", "enabled", "name", "total_time",
                "artist", "genre", "rating", "play_count")


class _NetRelay(QObject):
    """Brings "connecting to <host>" from any thread to the status bar."""
    connecting = Signal(str)



def _set_progress_text(progress, text: str):
    """A progress box's text, the box staying where it is centered: a longer
    text widens it on both sides (Qt alone widens it to the right only)."""
    if not progress.isVisible():
        progress.setLabelText(text)
        return
    center = progress.frameGeometry().center()     # (move() places the frame too)
    width = progress.width()
    progress.setLabelText(text)
    if progress.width() != width:
        frame = progress.frameGeometry()
        frame.moveCenter(center)
        progress.move(frame.topLeft())

class MainWindow(QMainWindow):
    # ---- LuxTunes' own title bar (window_frame.py) -------------------------------------

    def menuBar(self):
        """The menus: in LuxTunes' own title bar when it has one."""
        frame = getattr(self, "frame", None)
        return frame.title_bar.menu_bar if frame is not None else super().menuBar()

    def mouseMoveEvent(self, event):
        if getattr(self, "frame", None) is not None:
            self.frame.mouse_move(event)
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if getattr(self, "frame", None) is not None and self.frame.mouse_press(event):
            event.accept()
            return
        super().mousePressEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange and getattr(self, "frame", None):
            self.frame.update_margins()
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "art") \
                and event.oldState() & Qt.WindowState.WindowMinimized and not self.isMinimized():
            # Back from minimized: the art again, at its size (songs may have
            # changed meanwhile, while the art was hidden).
            QTimer.singleShot(0, self._refresh_artwork)
        super().changeEvent(event)

    def __init__(self, conn: sqlite3.Connection):
        super().__init__()
        self.conn = conn
        radio.forget(conn)                      # the Radio Mix starts empty, as Up Next does
        self.settings = QSettings("LuxTunes", "LuxTunes")
        self.setWindowTitle("LuxTunes")
        self.setMinimumSize(800, 450)

        self.model = TrackTableModel(self)
        self.player = Player(self)
        self.sleep_timer = SleepTimer(self.player, self)
        self.sleep_timer.changed.connect(self._show_sleep_timer)
        if equalizer.has_saved(conn):
            self.eq_settings = equalizer.load(conn)
        else:                           # a preset kept in the app's settings (older format)
            self.eq_settings = equalizer.Settings.from_json(self.settings.value("equalizer"))
        self.player.set_equalizer(self.eq_settings)
        self._eq_window = None
        self._eq_save_timer = QTimer(self)
        self._eq_save_timer.setSingleShot(True)
        self._eq_save_timer.setInterval(500)            # once a slider stops moving
        self._eq_save_timer.timeout.connect(
            lambda: equalizer.save(self.conn, self.eq_settings))
        # Movies and TV shows play inside the main window, in place of the
        # sidebar and song list (built in _build_ui).
        self.video_panel = VideoPanel()
        self.player.set_video_output(self.video_panel.sink)
        self.video_panel.play_clicked.connect(self.player.toggle)       # pause / resume
        self.video_panel.seek_requested.connect(self._seek)
        self.video_panel.seek.sliderPressed.connect(self._seek_pressed)
        self.video_panel.next_clicked.connect(self.player.next)
        self.video_panel.previous_clicked.connect(self.player.previous)
        self.video_panel.close_requested.connect(self.player.stop)
        self.video_panel.full_screen_requested.connect(self._toggle_video_full_screen)
        self.video_panel.volume_changed.connect(lambda value: self.volume.setValue(value))
        self._video_full_screen = False
        self._was_maximized = False
        self._art_mode = "selected"      # or "playing"
        self._art_window: ArtworkWindow | None = None
        self._mini_player: MiniPlayer | None = None
        self._tag_jobs: list = []                # Get Info edits waiting to go into files
        self._quiet_tag_ids: set[int] = set()    # retried at startup: problems in the status bar
        self._tag_worker = None
        self._loudness_worker = None             # Sound Check measuring songs
        self._skip_worker = None                 # finding sponsor segments in podcasts
        self._burn_worker = None                 # Burn Playlist to Disc
        self._burn_device = None                 # the drive it burns in (left alone meanwhile)
        self._comments_worker = None             # reading files' comments in, once
        # Edit → Cut / Copy / Paste: the songs on LuxTunes' own clipboard.
        self._song_clipboard: dict | None = None
        # Edit → Undo / Redo: (label, undo, redo), most recent last.
        self._undo_stack: list[tuple[str, object, object]] = []
        self._redo_stack: list[tuple[str, object, object]] = []
        self._playing_source = None      # the list the current song was started from
        self._play_follows_search = False   # it was started from that list's rows: a new search re-scopes it
        # The selection is on the playing song (pressing play, Ctrl+L, a click on
        # its name or its row): it moves along when the next song starts. Selecting
        # another song stops that, and a new song then leaves the list alone.
        self._focus_on_playing = True
        self._search_follow_timer = QTimer(self)
        self._search_follow_timer.setSingleShot(True)
        self._search_follow_timer.setInterval(400)     # once you've stopped typing
        self._search_follow_timer.timeout.connect(self._follow_search)
        self.view_mode = "list"
        self._table_layout = "list"      # which column layout the song table has now
        # Column layouts (which columns, their order, widths) for each Library
        # section and List / Album List: "music/list", "movie/album"... Playlists
        # and Up Next use Music's.
        self._header_states: dict[str, object] = {}
        self._known_columns = {c.key for c in COLUMNS}   # what the saved layouts knew about
        self._layouts_updated: set[str] = set()
        self._deferred_tag_jobs: list = []      # edits for songs playing now (see _start_tag_writes)
        self._column_group = "music"
        self._scroll_memory: dict[str, tuple[int, int]] = {}   # screen -> (list, grid) scroll
        self._automatic_sort = False
        self._drilled = False            # a Grid tile is open
        self._drill_key = None           # which one: (grouping, group key)
        self._grid_source = None         # the screen the Grid tiles were made for
        self._syncing = False            # Cover Flow <-> song list update in progress
        self._views_refresh_pending = False
        self._playlist_windows: list[PlaylistWindow] = []
        self._current_source = None
        self._grid_group = None          # the Grid tile last clicked
        self._info_changed = self._kind_changed = False   # set while Get Info is open
        self._dup_ids: set[int] | None = None   # File → Display Duplicates is on
        self._exact_duplicates = False          # ...showing exact duplicates only
        self._showing_missing = False           # File → Display Missing is on
        self._broken_ids: set[int] = set()      # songs that failed to play this session
        self._resort_pending = False            # songs were edited: re-sort the list soon
        self._ipods: dict[str, ipod_device.IPod] = {}   # plugged-in iPods by key
        self._ipod_mounts: set[str] = set()
        self._phones: dict[str, android_device.Phone] = {}   # Android devices by key
        self._phone_names: set[str] = set()
        self._phone_tries: dict[str, int] = {}  # phone address -> times we tried to open it
        self._mount_tries: dict[str, int] = {}  # iPod partition -> times we tried to mount it
        self.look = theme.Look()                 # View → Appearance… (read with the settings)
        self._auto_accent: str | None = None     # Auto Accent's color from the playing song's art
        self._accent_token = None
        self._mount_ejected: set[str] = set()   # ejected here: left alone until replugged
        self._mounting: set[str] = set()        # iPods and phones being opened right now
        self._probing = False                   # a device check is running in the background
        self._looked_now = 0                    # counts checks done on the spot (not in the background)
        self._sync_worker = None                # the iPod sync running in the background
        self._format_worker = None              # Format iPod, while it runs
        self._format_ipod = None
        self._closing_after_sync = False        # closing was asked for during a sync
        self._discs: dict[str, cd.Disc] = {}    # audio CDs in the drives, by "cd:/dev/sr0"
        self._cd_unreadable: set[str] = set()   # drives that couldn't be opened (reported once)
        self._lookups: dict[str, object] = {}   # MusicBrainz lookups running, by disc key
        self._cd_pending: dict[str, str] = {}   # what to do once a new CD's names are in
        self._asking_import = False             # "Import this CD?" is showing
        self._import_worker = None              # the CD import running in the background
        self._add_worker = None                 # File → Add to Library running in the background
        self._transfer_worker = None            # an imported library's files being brought in
        self._transfer_move = False
        self._add_playlist = None               # the playlist shown when it started
        self._ipod_import_key: str | None = None    # the iPod whose songs are being added
        self._ipod_import_name = ""
        self._closing = False                   # past the point of no return in closeEvent
        self._ipod_check = None                 # reading an iPod's songs in the background
        self._ipod_check_queue: list = []       # (iPod, asked) waiting for that
        self._ipods_checked: set[str] = set()   # offered once per plug-in
        self._import_key: str | None = None
        self._import_eject = False
        self._import_failures: list[str] = []
        self._song_lookup = None                # Get Track Info Online… running in the background
        self._smart_refresh_pending = False     # a live smart playlist on show may need updating
        self._update_worker = None              # Help → Check for Updates… in the background
        self._update_silent = False             # …started by itself at startup (Preferences → Network)
        self._podcast_worker = None             # reading podcast feeds or downloading episodes
        self._waiting_episodes = []             # clicked during a refresh: downloaded after it
        self._podcast_window = None             # All Episodes…
        self._podcast_downloads: list = []      # (episode id, title) waiting after the feeds are read
        self._podcast_report = {"new": 0, "added": 0, "problems": []}
        self._podcast_silent = False
        self._recent: list[int] = []            # Controls → Play Recent (newest first)

        # LuxTunes' own title bar with the menus in it (Linux; see window_frame.py).
        from luxtunes.ui import window_frame
        self.frame = window_frame.Frame(self) if window_frame.wanted(self.settings) else None
        if self.frame is not None:
            self.frame.install()
        self._build_ui()
        self._build_menus()
        self._connect()
        self._restore_settings()
        self.reload_library()
        # Song edits whose files couldn't be updated last time (file missing,
        # drive not mounted, ...): try again shortly after the window appears.
        QTimer.singleShot(2000, self._write_pending_tags)
        # Look for iPods, phones and CDs now and every 2 seconds. The looking
        # happens on another thread (a sleeping disk can take a while to answer);
        # what's found is acted on here.
        self._device_timer = QTimer(self)
        self._device_timer.timeout.connect(self._device_tick)
        self._device_timer.timeout.connect(self._update_device_actions)
        self._device_timer.start(2000)
        QTimer.singleShot(0, self._device_tick)
        self._update_device_actions()
        QTimer.singleShot(800, self._offer_desktop_integration)
        # TV streaming: serves paired TVs while it is allowed (core/tv_streaming.py).
        from luxtunes.ui.tv_ui import TvStreaming
        self.tv_streaming = TvStreaming(self.conn, self.activity, self)
        self.tv_streaming.tracks_changed.connect(self.model.update_track)
        self.tv_streaming.streaming_to.connect(self.device_strip.set_tvs)    # beside Devices
        self.tv_streaming.playlists_changed.connect(self.reload_library)
        # Home Library: this library shared as one, or connected to one on another
        # computer (core/home_library.py); nothing runs unless Preferences → Network says so.
        from luxtunes.ui.home_ui import HomeSharing, HomeSync
        self.home_sharing = HomeSharing(self.conn, self, self)
        self.home_sync = HomeSync(self.conn, self.activity, self, self)
        self.home_sync.changed.connect(self._refresh_home_tab)
        self.home_sync.library_loaded.connect(self._home_library_loaded)
        self.home_sync.library_failed.connect(self.home_page.show_problem)
        self.home_sync.copied.connect(self._refresh_home_have)
        self._refresh_home_tab()
        # Every connection to the internet shows in the status bar (core/net.py).
        from luxtunes.core import net
        self._net_relay = _NetRelay(self)
        self._net_relay.connecting.connect(
            lambda host: self.statusBar().showMessage(f"Connecting to {host}…", 3000))
        self._net_listener = self._net_relay.connecting.emit
        net.listeners.append(self._net_listener)
        # What Preferences → Network allows at startup (all off unless you turned it on).
        QTimer.singleShot(4000, self._startup_online)
        # Old podcast episodes go on their own (Podcast Settings): soon after
        # starting, then every hour.
        self._episode_timer = QTimer(self)
        self._episode_timer.setInterval(60 * 60 * 1000)
        self._episode_timer.timeout.connect(self._remove_old_episodes)
        self._episode_timer.start()
        QTimer.singleShot(20_000, self._remove_old_episodes)
        QTimer.singleShot(5000, self._read_old_comments)
        # A library brought from another computer: where its music is now.
        QTimer.singleShot(1500, self._offer_move_library)

    # ======================================================================
    # Building the window
    # ======================================================================

    def _build_ui(self):
        # ---- Top bar: playlists button, Devices, and the device buttons (or a
        # device's sync), the screen's own buttons · the library tabs, in the
        # middle · views, search -----------------------------------------------
        # The two sides are always the same width (TopBarSizer), so the tabs stay
        # in the middle of the window whatever is on either side.
        toolbar = TopBar()
        toolbar.setObjectName("toolbar")
        self.top_bar = toolbar
        bar = QHBoxLayout(toolbar)
        # The window's edge, the playlists button and each tab are the same
        # distance apart (TopBarSizer.TAB_GAP); the right side matches.
        bar.setContentsMargins(TopBarSizer.TAB_GAP, 5, TopBarSizer.TAB_GAP, 5)
        bar.setSpacing(16)
        top_left, top_middle, top_right = QWidget(), QWidget(), QWidget()
        for side in (top_left, top_right):
            side.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        left_row = QHBoxLayout(top_left)
        left_row.setContentsMargins(0, 0, 0, 0)
        left_row.setSpacing(TopBarSizer.TAB_GAP)
        # Show or hide the playlists column (View → Show Playlists).
        self.sidebar_toggle = self._tool_button("sidebarToggle", None, "Hide the playlists")
        self.sidebar_toggle.setCheckable(True)
        self.sidebar_toggle.setChecked(True)
        self.sidebar_toggle.setFixedSize(30, TopBarSizer.TAB_HEIGHT)   # as tall as the tabs
        left_row.addWidget(self.sidebar_toggle)
        # Home: the Home Library on another computer (there only while this library
        # is connected to one: Preferences → Network), left of Devices.
        self._home_shown = False
        self.home_button = LibraryTab(None, "Home")
        self.home_button.setAcceptDrops(False)
        self.home_button.setToolTip("Home Library: the songs kept on the computer at home")
        self.home_button.clicked.connect(self._toggle_home)
        self.home_button.hide()
        left_row.addWidget(self.home_button)
        # Devices: the Devices screen (there while something is plugged in, or
        # Wi-Fi sync is on), then a button for each device when all of them
        # fit, or a device's sync or CD import in their place (activity.py).
        self.devices_button = DevicesButton()
        self.devices_button.clicked.connect(self._open_devices)
        self.devices_button.hide()
        left_row.addWidget(self.devices_button)
        self._last_device: str | None = None      # the device Devices opens on
        self._device_list: list[tuple[str, str]] = []
        self.activity = ActivityHub(self)
        self.device_strip = DeviceStrip(self.activity)
        self.device_strip.device_clicked.connect(lambda key: self._pick_library_tab(("device", key)))
        self.device_strip.device_menu.connect(self._device_item_menu)
        self.device_strip.device_eject.connect(self._eject_device)
        self.device_strip.items_shown_changed.connect(lambda _shown: self._update_library_tabs())
        left_row.addWidget(self.device_strip, 1)
        bar.addWidget(top_left)

        tabs = QHBoxLayout(top_middle)
        tabs.setContentsMargins(0, 0, 0, 0)
        tabs.setSpacing(TopBarSizer.TAB_GAP)
        self.library_tabs = {}
        for source, label, shape in LIBRARY_TABS:
            tab = LibraryTab(source, label)
            tab.setProperty("shape", shape)
            tab.clicked.connect(lambda checked=False, s=source: self._pick_library_tab(s))
            # Items dragged from the Home tab's page onto a tab are copied here.
            tab.items_dropped.connect(lambda items: self.home_sync.copy_here(items))
            tabs.addWidget(tab)
            self.library_tabs[source] = tab
        # Podcast episodes downloaded since the Podcasts tab was last opened: a
        # number on its tab, kept until it is opened (also across restarts).
        self.library_tabs[SOURCE_PODCASTS].set_count(
            self.settings.value(NEW_EPISODES_KEY, 0, type=int))
        bar.addWidget(top_middle, 1, Qt.AlignmentFlag.AlignHCenter)

        right_row = QHBoxLayout(top_right)
        right_row.setContentsMargins(0, 0, 0, 0)
        right_row.setSpacing(10)
        # The side may be wider than the views and search need: the spare room
        # stays at their left (TopBarSizer gives the search a set width).
        right_row.addStretch(1)
        # The four views, named, smaller than the tabs.
        self.view_group = QButtonGroup(self)
        self.view_buttons = []
        views_box = QHBoxLayout()
        views_box.setSpacing(2)
        for mode, tip, label in zip(VIEW_MODES, VIEW_TIPS, VIEW_LABELS):
            button = self._tool_button("viewTab", None, tip, label)
            button.setCheckable(True)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(16, 16))
            button.setFixedSize(54, 46)
            button.setAccessibleName(tip)
            button.clicked.connect(lambda checked=False, m=mode: self._set_view_mode(m))
            self.view_group.addButton(button)
            policy = button.sizePolicy()
            policy.setRetainSizeWhenHidden(True)      # hiding them doesn't shift anything
            button.setSizePolicy(policy)
            self.view_buttons.append(button)
            views_box.addWidget(button)
        self.view_buttons[0].setChecked(True)
        right_row.addLayout(views_box)

        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search Music")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(130)
        self.search.setMaximumWidth(240)
        self.search.setFixedHeight(34)
        self.search.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        # The magnifier opens a menu: search everything, or only one kind of tag.
        self._search_menu = QMenu(self)
        heading = self._search_menu.addAction("Search")
        heading.setEnabled(False)
        scope_group = QActionGroup(self)
        self._search_scope_actions = {}
        for key, label in (("all", "All"), ("artist", "Artist"), ("album", "Album"),
                           ("composer", "Composer"), ("name", "Song")):
            action = self._search_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(key == "all")
            scope_group.addAction(action)
            action.triggered.connect(lambda checked=False, k=key: self._set_search_scope(k))
            self._search_scope_actions[key] = action
        self._search_icon = self.search.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
        self._search_icon.triggered.connect(
            lambda: self._search_menu.exec(self.search.mapToGlobal(QPoint(0, self.search.height()))))
        # Hidden on an iPod's, phone's or CD's page; keeps its room so the bar doesn't shift.
        policy = self.search.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.search.setSizePolicy(policy)
        right_row.addWidget(self.search)
        # In a narrow window the search box becomes this button (TopBarSizer).
        self.search_button = SearchButton(self.search, self._search_menu, self._search_icon)
        self.search_button.hide()
        right_row.addWidget(self.search_button)
        bar.addWidget(top_right)
        # In a narrow window the search shrinks first, then becomes a button, and
        # the tabs and views get narrower (icons only), so all of them stay in
        # the window.
        self.top_sizer = TopBarSizer(toolbar, top_left, top_middle, top_right, bar,
                                     list(self.library_tabs.values()), self.view_buttons,
                                     self.search, self.search_button,
                                     matching=[self.devices_button, self.home_button])

        # ---- Media bar along the bottom: the art and the playing song's name,
        # artist and album · playback and position · Up Next, Radio Mix, sleep,
        # equalizer and volume in one row, with the stats under them ------------
        self.media_bar = QWidget()
        self.media_bar.setObjectName("mediaBar")
        self.media_bar.setFixedHeight(76)
        media = QHBoxLayout(self.media_bar)
        media.setContentsMargins(MEDIA_MARGIN, 0, 16, 0)
        media.setSpacing(16)
        corner, sound = QWidget(), QWidget()
        for side in (corner, sound):
            policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            policy.setHorizontalStretch(1)
            side.setSizePolicy(policy)
        corner_row = QHBoxLayout(corner)
        corner_row.setContentsMargins(0, 0, 0, 0)
        corner_row.setSpacing(12)
        # The art fills the bar's corner (click: the Pop-Out Player; the arrow
        # in its corner, under the pointer: larger, up into the playlists column).
        self.art_thumb = ArtThumb()
        self.art_corner_spacer = QWidget()
        self.art_corner_spacer.setFixedWidth(0)
        corner_row.addWidget(self.art_thumb)
        corner_row.addWidget(self.art_corner_spacer)
        # The playing song, left-aligned to the art: its name, then its artist
        # and album (click them to go to that artist or album).
        playing = QVBoxLayout()
        playing.setContentsMargins(0, 0, 0, 0)
        playing.setSpacing(0)
        playing.addStretch(1)
        self.now_title = ClickLabel()
        self.now_title.setObjectName("nowTitle")
        self.now_artist = ClickLabel()
        self.now_artist.setObjectName("nowArtist")
        self.now_album = ClickLabel()
        self.now_album.setObjectName("nowAlbum")
        for label in (self.now_title, self.now_artist, self.now_album):
            playing.addWidget(label)
        playing.addStretch(1)
        corner_row.addLayout(playing, 1)
        media.addWidget(corner, 1)

        center = QWidget()
        center.setFixedWidth(520)                # (narrower in a narrow window: MediaBarSizer)
        center_column = QVBoxLayout(center)
        center_column.setContentsMargins(0, 10, 0, 4)     # room above the buttons
        center_column.setSpacing(0)
        controls = QHBoxLayout()
        controls.setSpacing(18)
        self.shuffle_button = self._tool_button("barToggle", None, "Shuffle")
        self.shuffle_button.setCheckable(True)
        self.prev_button = self._tool_button("transport", None, "Previous")
        self.play_button = self._tool_button("playButton", None, "Play")
        self.next_button = self._tool_button("transport", None, "Next")
        self.repeat_button = self._tool_button("barToggle", None, "Repeat: off")
        self.repeat_button.setCheckable(True)
        self._play_icon = self._pause_icon = self._stop_icon = QIcon()   # drawn with the theme
        for button, size in ((self.prev_button, QSize(28, 28)), (self.next_button, QSize(28, 28)),
                             (self.play_button, QSize(24, 24)),
                             (self.shuffle_button, QSize(24, 24 + 2 * line_icons.DOT_ROOM)),
                             (self.repeat_button, QSize(24, 24 + 2 * line_icons.DOT_ROOM))):
            button.setIconSize(size)
        for button in (self.shuffle_button, self.repeat_button):
            button.setFixedSize(40, 40)
        controls.addStretch(1)
        for button in (self.shuffle_button, self.prev_button, self.play_button,
                       self.next_button, self.repeat_button):
            button.setAccessibleName(button.toolTip())
            controls.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        controls.addStretch(1)
        center_column.addLayout(controls)
        position = QHBoxLayout()
        position.setSpacing(10)
        self.seek_slider = JumpSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setObjectName("seekSlider")
        self.seek_slider.setAccessibleName("Position")
        self.elapsed_label, self.remaining_label = QLabel("0:00"), QLabel("-0:00")
        for label in (self.elapsed_label, self.remaining_label):
            label.setObjectName("seekTime")
            label.setMinimumWidth(38)
        self.elapsed_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        position.addWidget(self.elapsed_label)
        position.addWidget(self.seek_slider, 1)
        position.addWidget(self.remaining_label)
        center_column.addLayout(position)
        media.addWidget(center, 0)

        sound_row = QHBoxLayout(sound)
        sound_row.setContentsMargins(0, 0, 0, 0)
        sound_row.setSpacing(18)
        sound_row.addStretch(1)
        volume_column = QVBoxLayout()
        volume_column.setSpacing(2)
        volume_column.addStretch(1)
        volume_row = QHBoxLayout()
        volume_row.setSpacing(2)
        # Up Next (songs can be dropped on it), Radio Mix, the sleep timer and
        # the equalizer, in one row with the volume: the stats line under them
        # can never move them.
        self.up_next_button = LibraryTab(SOURCE_UP_NEXT, "Up Next")
        self.radio_button = self._tool_button("barToggle", None, "Radio Mix")
        self.radio_button.setCheckable(True)
        self.radio_button.clicked.connect(lambda: self._pick_library_tab(SOURCE_RADIO))
        self.up_next_button.clicked.connect(lambda: self._pick_library_tab(SOURCE_UP_NEXT))
        # The sleep timer: click to set it, or (while it runs) to turn it off;
        # as on the phone, a solid moon, and the time left under it while it runs.
        self.sleep_button = self._tool_button("sleepToggle", None, "Sleep Timer…")
        self.sleep_button.setCheckable(True)
        # The time left is drawn in the icon, under the moon, so the moon stays
        # in line with the icons beside it.
        self.sleep_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.sleep_button.setIconSize(self.SLEEP_ICON)
        self.sleep_button.setFixedSize(self.SLEEP_ICON.width(), 42)
        self.sleep_button.setAccessibleName("Sleep Timer")
        self.sleep_button.clicked.connect(self._sleep_button_clicked)
        self.equalizer_button = self._tool_button("barToggle", None, "Equalizer")
        self.equalizer_button.clicked.connect(self._toggle_equalizer)
        for button in (self.up_next_button, self.radio_button, self.equalizer_button):
            button.setObjectName("barToggle")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setIconSize(QSize(20, 20))
            button.setFixedSize(38, 38)
            button.setAccessibleName(button.toolTip())
        self.up_next_button.setCheckable(True)
        for button in (self.up_next_button, self.radio_button, self.sleep_button,
                       self.equalizer_button):
            volume_row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        volume_row.addSpacing(10)
        self.volume_icon = QLabel()
        self.volume_icon.setObjectName("volumeIcon")
        self.volume = JumpSlider(Qt.Orientation.Horizontal)
        self.volume.setObjectName("volumeSlider")
        self.volume.setAccessibleName("Volume")
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(120)
        volume_row.insertStretch(0, 1)
        volume_row.addWidget(self.volume_icon)
        volume_row.addSpacing(6)
        volume_row.addWidget(self.volume)
        volume_column.addLayout(volume_row)
        self.summary_label = ElidedLabel()           # the library stats
        self.summary_label.setObjectName("libraryStats")
        self.summary_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.summary_label.setMinimumWidth(120)
        # The stats, or in their place a task that is not a device's (adding
        # songs, saving changes into files, Sound Check) or a short message.
        self.status_line = StatusLine(self.activity, self.summary_label)
        self.status_line.setMinimumWidth(120)
        # ↑: the messages that showed here lately (some go by too fast to read).
        self.messages_button = QToolButton()
        self.messages_button.setObjectName("messagesButton")
        self.messages_button.setToolTip("Recent messages")
        self.messages_button.setAccessibleName("Recent messages")
        self.messages_button.setFixedSize(18, 18)
        self.messages_button.setIconSize(QSize(12, 12))
        self.messages_popup = MessagesPopup(self.activity, self)
        self.messages_button.clicked.connect(
            lambda: self.messages_popup.open_above(self.messages_button))
        status_row = QHBoxLayout()
        status_row.setSpacing(4)
        status_row.addWidget(self.status_line, 1)
        status_row.addWidget(self.messages_button, 0, Qt.AlignmentFlag.AlignVCenter)
        volume_column.addLayout(status_row)
        volume_column.addStretch(1)
        sound_row.addLayout(volume_column)
        media.addWidget(sound, 1)
        self.media_sizer = MediaBarSizer(self.media_bar, corner, center)

        # ---- Left panel: the sidebar, and room for the opened album art ----
        left = QWidget()
        left.setObjectName("leftPanel")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)

        self.sidebar = Sidebar()
        # Folders you folded shut stay shut the next time LuxTunes opens.
        try:
            folded = json.loads(self.settings.value("folded_folders", "[]") or "[]")
            self.sidebar.collapsed_folders = {int(i) for i in folded}
        except (TypeError, ValueError):
            pass
        try:                                     # (and headings folded shut)
            sections = json.loads(self.settings.value("folded_sections", "[]") or "[]")
            self.sidebar.collapsed_sections = {str(s) for s in sections}
        except (TypeError, ValueError):
            pass
        left_layout.addWidget(self.sidebar, 1)
        self.art = ArtworkPane()                 # placed over the bottom-left corner (ArtCorner)
        self.art_room = QWidget()                # keeps the list clear of the opened art
        self.art_room.setFixedHeight(0)
        left_layout.addWidget(self.art_room)

        # ---- Song list -----------------------------------------------------
        self.table = TrackTableView()
        self.table.setObjectName("tracks")
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(RATING_COLUMN, RatingDelegate(self.table))
        self.table.setItemDelegateForColumn(
            ALBUM_RATING_COLUMN, RatingDelegate(self.table, key="album_rating", editable=False))
        self.opinion_delegate = OpinionDelegate(self.table)  # Radio: ♥ and ⊘ in front of each song
        self.table.setItemDelegateForColumn(RADIO_OPINION_COLUMN, self.opinion_delegate)
        for field in SUGGESTED:                              # suggestions while editing a cell
            self.table.setItemDelegateForColumn(COLUMN_INDEX[field], FieldDelegate(
                field, lambda f=field: library.field_values(self.conn, f), self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Sideways by pixels: only the strip that comes into view is drawn, instead of
        # the whole list again for every column it jumps.
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.horizontalScrollBar().setSingleStep(24)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.SelectedClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed)
        # Songs can be dragged onto playlists (and Up Next) in the sidebar.
        self.table.setDragEnabled(True)
        self.table.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.table.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(19)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsMovable(True)
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for i, column in enumerate(COLUMNS):
            self.table.setColumnWidth(i, column.width)
            self.table.setColumnHidden(i, not column.shown)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_header_menu)
        header.column_dropped_off.connect(self._on_column_dropped_off)
        header.can_hide = lambda section: section not in FIXED_COLUMNS
        header.setSectionResizeMode(ENABLED_COLUMN, QHeaderView.ResizeMode.Fixed)
        header.setSortIndicator(ARTIST_COLUMN, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        header.sortIndicatorChanged.connect(self._remember_sort)

        # ---- The other views --------------------------------------------------
        self.cover_flow = CoverFlow()
        self.cover_flow.hide()
        self.songs_split = QSplitter(Qt.Orientation.Vertical)   # Cover Flow above the list
        self.songs_split.setObjectName("songsSplit")
        self.songs_split.addWidget(self.cover_flow)
        self.songs_split.addWidget(self.table)
        self.songs_split.setStretchFactor(1, 1)
        self.songs_split.setCollapsible(1, False)
        self.songs_split.setSizes([320, 400])

        # Shown above the songs of an opened Grid tile: "◀ All Albums   STARFALL".
        self.drill_bar = QWidget()
        self.drill_bar.setObjectName("drillBar")
        drill = QHBoxLayout(self.drill_bar)
        drill.setContentsMargins(4, 2, 4, 2)
        self.drill_back = self._tool_button("drillBack", None, "Back to the grid", "◀ All Albums")
        self.drill_title = QLabel()
        self.drill_title.setObjectName("drillTitle")
        self.drill_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        drill.addWidget(self.drill_back)
        drill.addWidget(self.drill_title, 1)
        drill.addSpacing(self.drill_back.sizeHint().width())   # keeps the title centered
        self.drill_bar.hide()

        songs_page = QWidget()
        songs_layout = QVBoxLayout(songs_page)
        songs_layout.setContentsMargins(0, 0, 0, 0)
        songs_layout.setSpacing(0)
        songs_layout.addWidget(self.drill_bar)
        songs_layout.addWidget(self.songs_split, 1)
        self.featured = FeaturedPanel()          # an opened artist: songs it's featured on
        self.featured.play.connect(self._play_featured)
        songs_layout.addWidget(self.featured)

        self.grid = GridView()
        # New podcast episodes: a dot by the name in the list, a badge in the Grid.
        self.model.new_ids_changed.connect(lambda: self.grid.set_new_ids(self.model.new_ids))
        self.views = QStackedWidget()
        self.views.addWidget(songs_page)    # 0: List / Album List / Cover Flow
        self.views.addWidget(self.grid)     # 1: Grid
        self.device_page = DevicePage()
        self.views.addWidget(self.device_page)   # 2: an iPod's sync settings
        self.cd_page = CdPage()
        self.views.addWidget(self.cd_page)       # 3: an audio CD
        from luxtunes.ui.network_device_page import NetworkDevicePage
        self.network_page = NetworkDevicePage()
        self.network_page.set_conn(self.conn)
        self.views.addWidget(self.network_page)  # 4: DEVICES → Network Device (Wi-Fi sync)
        self.network_page.phone_connected.connect(self._wifi_phone_connected)
        self.network_page.forgotten.connect(self._wifi_phone_forgotten)
        self.network_page.sync_requested.connect(self._remote_sync)
        self._select_when_seen: str | None = None     # a phone that just connected over Wi-Fi

        # File → Display Duplicates / Missing: "Displaying Duplicates" and
        # [Display All], in the middle of the bar under the list, so it is plain
        # that not everything is shown.
        self.dup_bar = QWidget()
        self.dup_bar.setObjectName("barGroup")
        bar = QHBoxLayout(self.dup_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(12)
        self.filter_label = QLabel("Displaying Duplicates", self.dup_bar)
        self.filter_label.setObjectName("screenBarLabel")
        bar.addWidget(self.filter_label)
        self.dup_button = QToolButton()
        self.dup_button.setObjectName("dupButton")
        self.dup_button.setText("Display All")
        bar.addWidget(self.dup_button)
        # While duplicates show: switch between every duplicate and exact ones only.
        self.exact_button = QToolButton()
        self.exact_button.setObjectName("dupButton")
        self.exact_button.setText("Display Exact Duplicates")
        self.exact_button.setToolTip("Show only songs with the same name, artist, and album, "
                                     "and the same length (within 2 seconds).")
        bar.addWidget(self.exact_button)
        self.dup_bar.hide()
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        right_layout.addWidget(self.views, 1)
        # Under the list, while a screen has buttons of its own: Display All in
        # the middle; Radio Mix's and the podcasts' at the right.
        self.screen_bar = QWidget()
        self.screen_bar.setObjectName("screenBar")
        screen_row = QGridLayout(self.screen_bar)
        screen_row.setContentsMargins(12, 5, 12, 5)
        screen_row.setColumnStretch(0, 1)
        screen_row.setColumnStretch(2, 1)
        screen_row.addWidget(self.dup_bar, 0, 1)
        self.screen_bar_right = QHBoxLayout()
        self.screen_bar_right.setSpacing(6)
        self.screen_bar_right.addStretch(1)
        screen_row.addLayout(self.screen_bar_right, 0, 2)
        self.screen_bar.hide()
        right_layout.addWidget(self.screen_bar)
        # An empty Up Next or Radio Mix: how to fill it, in the middle of the list.
        self.empty_note = QLabel(self.views)
        self.empty_note.setObjectName("emptyNote")
        self.empty_note.setWordWrap(True)
        self.empty_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_note.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.empty_note.hide()
        self.views.installEventFilter(self)
        self.radio_bar = RadioBar()              # Radio Mix: Save Mix, Refresh...
        from luxtunes.ui.podcast_window import PodcastBar
        self.podcast_bar = PodcastBar(self)      # Podcasts: Subscribe…, Refresh, All Episodes…, Settings…
        # Up Next: Clear Up Next, while songs are queued.
        self.up_next_bar = QWidget()
        self.up_next_bar.setObjectName("barGroup")
        up_next_row = QHBoxLayout(self.up_next_bar)
        up_next_row.setContentsMargins(0, 0, 0, 0)
        self.clear_up_next_button = QToolButton()
        self.clear_up_next_button.setObjectName("dupButton")
        self.clear_up_next_button.setText("Clear Up Next")
        self.clear_up_next_button.clicked.connect(
            lambda: self.player.remove_from_up_next(list(range(len(self.player.up_next)))))
        up_next_row.addWidget(self.clear_up_next_button)
        self.up_next_bar.hide()
        # Their buttons sit in the bar under the list; the stats line under the
        # volume says what's shown (the radio's name…).
        self._bar_watch = Follow(self, self._on_screen_buttons_changed)
        # (An iPod's or phone's own buttons, and its ⋯, are at the bottom of its
        # page, beside how full it is.)
        for group in (self.radio_bar, self.podcast_bar, self.up_next_bar, self.cd_page.actions):
            self.screen_bar_right.addWidget(group)
        for group in (self.dup_bar, self.radio_bar, self.podcast_bar, self.up_next_bar):
            self._bar_watch.watch(group)
        self._bar_watch.watch(self.cd_page, self.cd_page.actions)
        self.device_page.more_requested.connect(
            lambda menu: self._current_source is not None
            and self._fill_source_menu(menu, self._current_source))
        self.radio_bar.changed.connect(self._refresh_stats)
        self.podcast_bar.changed.connect(self._refresh_stats)
        self.cd_page.status_changed.connect(lambda _text: self._refresh_stats())

        # ---- Put it together ------------------------------------------------
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(left)
        self.splitter.addWidget(right)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setCollapsible(0, False)
        self.splitter.setHandleWidth(1)
        self.splitter.setSizes([215, 1000])
        left.setMinimumWidth(150)
        # The sidebar can't grow past the biggest the album art is allowed to be.
        left.setMaximumWidth(max(150, self.art.screen_limit()))
        self.left_panel = left

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(toolbar)
        # The body is the sidebar + list, or a playing movie / TV show.
        self.body = QStackedWidget()
        self.body.addWidget(self.splitter)          # 0
        self.body.addWidget(self.video_panel)       # 1
        from luxtunes.ui.home_page import HomePage
        self.home_page = HomePage()
        self.body.addWidget(self.home_page)         # 2: the Home Library (Home, top left)
        self.home_page.copy_requested.connect(lambda items: self.home_sync.copy_here(items))
        self.home_page.sync_requested.connect(lambda: self.home_sync.sync_now())
        self.home_page.show_requested.connect(self._show_home_item)
        self.home_page.edit_requested.connect(self._edit_home_items)
        self.home_page.delete_requested.connect(self._delete_home_items)
        self.home_page.play_requested.connect(self._play_home_item)
        self.home_page.list_copy_requested.connect(self._copy_home_list)
        self.home_page.list_delete_requested.connect(self._delete_home_list)
        self.home_page.summary_changed.connect(
            lambda: self._home_shown and self._update_summary())
        self._home_lookup: dict[str, dict] = {}     # Home Library items being looked up online
        layout.addWidget(self.body, 1)
        layout.addWidget(self.media_bar)
        self.toolbar = toolbar
        self.setCentralWidget(central)
        self.art.setParent(central)
        self.art_corner = ArtCorner(self.art, central, left, self.art_room, self.media_bar,
                                    self.art_corner_spacer, MEDIA_MARGIN)
        self.splitter.splitterMoved.connect(lambda *_: self.art_corner.place())
        self.art_corner.after_place = self.media_sizer.fit

        # No status bar: its short messages show for a moment in the display at the top.
        self.statusBar().hide()
        self._summary_text = ""
        self.statusBar().messageChanged.connect(self._show_status_message)

    @staticmethod
    def _tool_button(name, icon=None, tooltip="", text="") -> QToolButton:
        button = QToolButton()
        button.setObjectName(name)
        if icon is not None:
            button.setIcon(icon)
        if text:
            button.setText(text)
        button.setToolTip(tooltip)
        button.setAutoRaise(False)
        return button

    def _build_menus(self):
        menus = self.menuBar()

        file_menu = menus.addMenu("&File")
        self._action(file_menu, "New Playlist", self._new_playlist, QKeySequence.StandardKey.New)
        self.from_selection_action = self._action(
            file_menu, "New Playlist from Selection", self._new_playlist_from_selection, "Ctrl+Shift+N")
        self._action(file_menu, "New Smart Playlist…", self._new_smart_playlist, "Ctrl+Alt+N")
        self._action(file_menu, "New Playlist Folder", self._new_folder)
        self.edit_smart_action = self._action(file_menu, "Edit Smart Playlist…",
                                              lambda: self._edit_smart_playlist(self._current_smart_id()))
        file_menu.addSeparator()
        self._action(file_menu, "Add File to Library…", self._add_file, "Ctrl+O")
        self._action(file_menu, "Add Folder to Library…", self._add_folder)
        # Podcasts ▸ the same four as the Podcasts section's buttons.
        podcasts_menu = file_menu.addMenu("Podcasts")
        self._action(podcasts_menu, "Subscribe…", self.subscribe_to_podcast)
        self.refresh_podcasts_action = self._action(podcasts_menu, "Refresh",
                                                    self.refresh_or_cancel_podcasts)
        podcasts_menu.addSeparator()
        self._action(podcasts_menu, "All Episodes…", self._show_podcast_window)
        self._action(podcasts_menu, "Podcast Settings…", self.show_podcast_settings)
        library_menu = file_menu.addMenu("Library")
        self.organize_action = self._action(library_menu, "Organize Library…", self._organize_library)
        self.organize_action.setEnabled(organize.is_enabled(self.conn))   # never rearranges a folder you keep as it is
        self._action(library_menu, "Import iTunes Library…", self.import_itunes_library, "Ctrl+Shift+O")
        self._action(library_menu, "Import LuxTunes Library…", self._import_luxtunes_library)
        library_menu.addSeparator()
        self._action(library_menu, "Restore from Backup…", self._restore_backup)
        file_menu.addSeparator()
        self.info_action = self._action(file_menu, "Get Info", self._get_info, "Ctrl+I")
        self.track_info_action = self._action(
            file_menu, "Get Track Info Online…",
            lambda: self._get_track_info_online(self._info_targets()[0]))
        self.album_artwork_action = self._action(file_menu, "Get Album Artwork…",
                                                 self._get_album_artwork)
        self.lyrics_action = self._action(
            file_menu, "Get Lyrics Online…",
            lambda: self._get_lyrics_online(self._info_targets()[0]))
        self.file_rating_menu = file_menu.addMenu("Rating")
        self.reveal_action = self._action(file_menu, "Show in File Manager",
                                          self._reveal_selected, "Ctrl+Shift+R")
        self.duplicates_action = self._action(file_menu, "Display Duplicates", self._display_duplicates)
        self.missing_action = self._action(file_menu, "Display Missing", self._display_missing)
        file_menu.addSeparator()
        self.sync_action = self._action(file_menu, "Sync Device", self._sync_device)
        self._action(file_menu, "Sync Phone over Wi-Fi…", self._wifi_sync)
        file_menu.addSeparator()
        quit_action = self._action(file_menu, "Quit", self.close)
        quit_action.setShortcuts([QKeySequence(QKeySequence.StandardKey.Quit), QKeySequence("Ctrl+W")])
        file_menu.aboutToShow.connect(self._update_file_menu)
        file_menu.aboutToHide.connect(self._file_menu_closed)

        edit_menu = menus.addMenu("&Edit")
        self.undo_action = self._action(edit_menu, "Undo", self._undo, "Ctrl+Z")
        self.redo_action = self._action(edit_menu, "Redo", self._redo, "Ctrl+Shift+Z")
        edit_menu.addSeparator()
        self.cut_action = self._action(edit_menu, "Cut", lambda: self._copy_songs(cut=True), "Ctrl+X")
        self.copy_action = self._action(edit_menu, "Copy", self._copy_songs, "Ctrl+C")
        self.paste_action = self._action(edit_menu, "Paste", self._paste_songs, "Ctrl+V")
        self.delete_action = self._action(edit_menu, "Delete", self._delete_selection)
        self._action(edit_menu, "Select All", self._select_all, "Ctrl+A")
        self._action(edit_menu, "Select None", self.table_clear_selection, "Ctrl+Shift+A")
        edit_menu.addSeparator()
        self._action(edit_menu, "Preferences…", self._show_preferences, "Ctrl+,")
        edit_menu.aboutToShow.connect(self._update_edit_menu)
        edit_menu.aboutToHide.connect(self._edit_menu_closed)

        view_menu = menus.addMenu("&View")
        group = QActionGroup(self)
        self.view_actions = {}
        for n, (mode, label) in enumerate(zip(VIEW_MODES, ("as List", "as Album", "as Grid",
                                                           "as Carousel"))):
            action = self._action(view_menu, label, lambda checked=False, m=mode: self._set_view_mode(m),
                                  f"Ctrl+Shift+{n + 3}")
            action.setCheckable(True)
            group.addAction(action)
            self.view_actions[mode] = action
        self._action(view_menu, "View Options…", self._show_view_options, "Ctrl+J")
        view_menu.addSeparator()
        self.show_art_action = self._action(view_menu, "Large Artwork", self._toggle_artwork, "Ctrl+G")
        self.show_art_action.setCheckable(True)
        self.show_sidebar_action = self._action(view_menu, "Show Playlists",
                                                self._set_sidebar_visible, "Ctrl+P")
        self.show_sidebar_action.setCheckable(True)
        self.show_sidebar_action.setChecked(True)
        self.equalizer_action = self._action(view_menu, "Show Equalizer", self._toggle_equalizer,
                                             "Ctrl+T")
        view_menu.aboutToShow.connect(lambda: self.equalizer_action.setText(
            "Hide Equalizer" if self._eq_window is not None and self._eq_window.isVisible()
            else "Show Equalizer"))
        view_menu.addSeparator()
        self._action(view_menu, "Radio Mix Likes && Dislikes", self._show_radio_likes)   # && shows "&"
        view_menu.addSeparator()
        self._action(view_menu, "Pop-Out Player", self._open_art_window)
        self._action(view_menu, "Mini Player", self._open_mini_player, "Ctrl+Shift+M")
        view_menu.addSeparator()
        self._action(view_menu, "Appearance…", self._show_appearance)

        controls = menus.addMenu("&Controls")
        self.play_action = self._action(controls, "Play / Pause", self._on_play_clicked)  # Space: see _connect
        self.next_action = self._action(controls, "Next", self.player.next, "Ctrl+Right")
        self.previous_action = self._action(controls, "Previous", self.player.previous, "Ctrl+Left")
        self.current_song_action = self._action(controls, "Go to Current Song",
                                                self._go_to_current_song, "Ctrl+L")
        self.sleep_action = self._action(controls, "Sleep Timer…", self._sleep_timer_dialog,
                                         "Ctrl+Shift+S")
        self.sleep_off_action = self._action(controls, "Turn Off Sleep Timer",
                                             self._sleep_timer_off)
        self.sleep_off_action.setVisible(False)
        controls.aboutToShow.connect(self._update_controls_menu)
        self.recent_menu = controls.addMenu("Play Recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        controls.addSeparator()
        self.eject_action = self._action(controls, "Eject Disc", self._eject_current_device, "Ctrl+E")
        controls.addSeparator()
        self.shuffle_action = self._action(controls, "Shuffle", None)
        self.shuffle_action.setCheckable(True)
        repeat_menu = controls.addMenu("Repeat")
        group = QActionGroup(self)
        self.repeat_actions = {}
        for mode, label in ((REPEAT_OFF, "Off"), (REPEAT_ALL, "All"), (REPEAT_ONE, "One")):
            action = self._action(repeat_menu, label, lambda checked=False, m=mode: self._set_repeat(m))
            action.setCheckable(True)
            group.addAction(action)
            self.repeat_actions[mode] = action
        self.repeat_actions[REPEAT_OFF].setChecked(True)

        help_menu = menus.addMenu("&Help")
        self._action(help_menu, "LuxTunes Help", self._show_help, "F1")
        help_menu.addSeparator()
        self._action(help_menu, "Check for Updates…", self._check_for_updates)
        self._action(help_menu, "Show Sync Logs", self._show_sync_logs)
        self._action(help_menu, "Report a Problem…", self._report_problem)
        from luxtunes.core import updater
        if updater.running_appimage():
            self._action(help_menu, "Remove LuxTunes from This Computer…", self._remove_appimage)
        help_menu.addSeparator()
        self._action(help_menu, "About LuxTunes", self._about)

    def _action(self, menu, text, slot, shortcut=None) -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        if slot is not None:
            action.triggered.connect(slot)
        menu.addAction(action)
        return action

    def _connect(self):
        self.sidebar.source_selected.connect(self.show_source)
        self.sidebar.tracks_dropped.connect(self._on_tracks_dropped)
        self.search.textChanged.connect(self._on_search)
        self.settings.remove("search_scope")      # not kept between runs: every start is All
        self._set_search_scope("all")
        # Double-clicking the stars rates the song (a quick second click); it doesn't play it.
        self.table.doubleClicked.connect(
            lambda index: index.column() == RATING_COLUMN or self._play_row(index.row()))
        enter = QShortcut(QKeySequence(Qt.Key.Key_Return), self.table)
        enter.setContext(Qt.ShortcutContext.WidgetShortcut)  # only when the song list has focus
        enter.activated.connect(self._play_selected)
        space = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        space.activated.connect(self._on_play_clicked)
        delete = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.table)
        delete.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete.activated.connect(self._delete_selection)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_song_menu)
        self.table.selectionModel().currentRowChanged.connect(self._on_current_row_changed)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._update_summary())

        self.play_button.clicked.connect(self._on_play_clicked)
        self.next_button.clicked.connect(self.player.next)
        self.prev_button.clicked.connect(self.player.previous)
        self.volume.valueChanged.connect(self._on_volume)
        self.seek_slider.sliderPressed.connect(self._seek_pressed)
        self.seek_slider.clicked_to.connect(self._seek)
        self.seek_slider.sliderReleased.connect(lambda: self._seek(self.seek_slider.value()))
        self.activity.task_clicked.connect(self._activity_task_clicked)

        self.shuffle_button.toggled.connect(self._set_shuffle)
        self.shuffle_action.toggled.connect(self._set_shuffle)
        self.repeat_button.clicked.connect(self._cycle_repeat)
        self.sidebar_toggle.clicked.connect(
            lambda: self._set_sidebar_visible(self.left_panel.isHidden()))
        self.art_thumb.clicked.connect(self._open_art_window)
        self.art_thumb.view_requested.connect(self._view_full_size_art)
        self.art_thumb.resize_clicked.connect(lambda: self._toggle_artwork(True))
        self.art.shrink_clicked.connect(lambda: self._toggle_artwork(False))
        self.now_title.clicked.connect(self._go_to_current_song)     # as Ctrl+L
        self.now_artist.clicked.connect(lambda: self._go_to_playing("artists"))
        self.now_album.clicked.connect(lambda: self._go_to_playing("albums"))
        self.up_next_button.tracks_dropped.connect(self.sidebar.tracks_dropped)
        self.art.image_clicked.connect(self._open_art_window)
        self.art.view_requested.connect(self._view_full_size_art)
        self.sidebar.new_playlist_requested.connect(self._new_playlist)
        self.sidebar.new_smart_playlist_requested.connect(self._new_smart_playlist)
        self.sidebar.new_folder_requested.connect(self._new_folder)
        self.sidebar.folders_folded.connect(lambda: self.settings.setValue(
            "folded_folders", json.dumps(sorted(self.sidebar.collapsed_folders))))
        self.sidebar.sections_folded.connect(lambda: self.settings.setValue(
            "folded_sections", json.dumps(sorted(self.sidebar.collapsed_sections))))
        self.sidebar.playlist_moved.connect(self._move_playlist)
        for tab in self.library_tabs.values():
            tab.tracks_dropped.connect(self.sidebar.tracks_dropped)
        self.sidebar.playlist_renamed.connect(self._on_playlist_renamed)
        self.sidebar.mix_renamed.connect(self._on_mix_renamed)
        self.sidebar.menu_requested.connect(self._show_sidebar_menu)
        self.sidebar.delete_requested.connect(self._delete_source)
        self.model.field_edited.connect(self._on_field_edited)

        # Keep Cover Flow / Grid in step with the song list's contents and order.
        self.model.modelReset.connect(self._schedule_views_refresh)
        self.model.layoutChanged.connect(self._schedule_views_refresh)
        self.cover_flow.album_centered.connect(self._on_cover_flow_album)
        self.cover_flow.album_activated.connect(lambda album: self._play_tracks(album["tracks"]))
        self.grid.group_selected.connect(self._on_grid_selected)
        self.grid.group_opened.connect(self._open_grid_group)
        self.grid.group_play.connect(lambda group: self._play_tracks(group["tracks"]))
        self.grid.menu_requested.connect(self._show_grid_menu)
        self.drill_back.clicked.connect(self._close_grid_group)
        self.grid.grouping_changed.connect(self._update_summary)

        self.player.track_started.connect(self._on_track_started)
        self.player.track_started.connect(lambda *_: self._top_up_radio())
        from luxtunes.core import podcast_skips
        self.player.skips_for = lambda track: podcast_skips.segments(self.conn, track["id"])
        self.player.segment_skipped.connect(self._on_segment_skipped)
        self.opinion_delegate.clicked.connect(self._on_radio_opinion)
        self.radio_bar.save_clicked.connect(self._save_radio)
        self.radio_bar.refresh_clicked.connect(lambda: self._refresh_radio())
        self.radio_bar.discover_toggled.connect(lambda on: self._refresh_radio(discover=on))
        self.radio_bar.likes_clicked.connect(self._show_radio_likes)
        self.radio_bar.back_clicked.connect(self._back_to_radio)
        self.player.track_finished.connect(self._on_track_finished)
        self.player.track_skipped.connect(self._on_track_skipped)
        self.player.playing_changed.connect(self._on_playing_changed)
        self.player.position_changed.connect(self._on_position)
        self.player.stopped.connect(self._on_stopped)
        self.player.track_started.connect(lambda *_: self._update_device_actions())
        self.player.stopped.connect(lambda *_: self._update_device_actions())
        self._setup_media_keys()
        self.player.file_missing.connect(self._on_file_missing)
        self.player.track_unavailable.connect(lambda t: self.model.set_missing(t["id"], True))
        self.player.relocated.connect(self._save_location)
        self.player.queue_changed.connect(self._on_queue_changed)
        self.player.bookmark_changed.connect(self._on_bookmark)
        self.dup_button.clicked.connect(self._display_all)
        self.exact_button.clicked.connect(self._toggle_exact_duplicates)
        self.sidebar.device_renamed.connect(self._on_device_renamed)
        self.sidebar.eject_requested.connect(self._eject_device)
        self.device_page.sync_requested.connect(self._sync_device)
        self.device_page.eject_requested.connect(
            lambda: self.device_page.ipod is not None
            and self._eject_device(self.device_page.ipod.key))
        self.device_page.stop_requested.connect(self._stop_sync)
        self.device_page.wifi_unpaired.connect(self._wifi_phone_forgotten)
        self.device_page.wifi_allowed.connect(self._wifi_allowed)
        self.device_page.format_requested.connect(self._format_device)
        self.device_page.restore_requested.connect(self._restore_from_firmware)
        self.device_page.details_requested.connect(self._ask_ipod_details)
        self.device_page.search_hint_changed.connect(self._device_search_hint)
        self.activity.stop_requested.connect(self._stop_task)
        self.cd_page.import_clicked.connect(self._cd_import_clicked)
        self.cd_page.settings_clicked.connect(self._edit_import_settings)
        self.cd_page.eject_clicked.connect(
            lambda: self.cd_page.disc is not None and self._eject_device(self.cd_page.disc.key))
        self.cd_page.lookup_clicked.connect(
            lambda: self.cd_page.disc and self._offer_cd_lookup(self.cd_page.disc.key,
                                                                then_continue=False))
        self.views.currentChanged.connect(self._update_view_buttons)
        self.cd_page.edited.connect(self._on_cd_edited)
        self.player.problem.connect(self._on_play_problem)

        self.model.rating_edited.connect(lambda tid, r: library.set_rating(self.conn, tid, r))
        self.model.enabled_edited.connect(lambda tid, on: library.set_enabled(self.conn, tid, on))

    # ======================================================================
    # Library & sources
    # ======================================================================

    def reload_library(self):
        playlists = library.load_playlists(self.conn)
        look = appearance(self.settings)            # Preferences → General → Sources
        has_movies = look["show_movies"]            # shown even while empty
        has_tv = look["show_tv_shows"]
        devices = [(key, self._device_name(ipod)) for key, ipod in self._players.items()]
        devices += [(key, disc.name) for key, disc in self._discs.items()]
        # Network Device (Wi-Fi sync's search page), while it is allowed and no
        # phone is connected over Wi-Fi: that phone takes its place.
        from luxtunes.core import network_prefs
        from luxtunes.core.android import wifi
        if network_prefs.allowed(self.conn, "wifi_sync") and \
                not any(wifi.is_wifi(p) for p in self._phones.values()):
            devices.append((NETWORK_DEVICE, "Network Device"))
        self._device_list = list(devices)           # the Devices screen's buttons
        plugged_in = sum(1 for key, _ in devices if key != NETWORK_DEVICE)
        # Beside Devices: a button for each device plugged in (Network Device is
        # reached through Devices itself).
        current = self._current_source
        self.device_strip.set_devices(
            [(key, name, self._device_shape(key)) for key, name in devices
             if key != NETWORK_DEVICE],
            current[1] if current and current[0] == "device" else None)
        self.devices_button.set_count(plugged_in)
        # Devices is there while something is plugged in, and while Wi-Fi sync is
        # on (with no number: it opens Network Device, which a phone connecting
        # over Wi-Fi takes the place of).
        self.devices_button.setVisible(bool(devices) or (
            bool(self._current_source) and self._current_source[0] == "device"))
        for source, shown in ((SOURCE_MOVIES, has_movies), (SOURCE_TV_SHOWS, has_tv),
                              (SOURCE_PODCASTS, look["show_podcasts"]),
                              (SOURCE_AUDIOBOOKS, look["show_audiobooks"])):
            self.library_tabs[source].setVisible(shown)
        self.top_sizer.fit()                        # (the tabs share the room shown)
        self.sidebar.populate(playlists, has_movies, theme.section_color(),
                              len(self.player.up_next), devices, has_tv,
                              look["show_podcasts"], look["show_audiobooks"],
                              radio_mixes=radio.saved_mixes(self.conn))
        if self._current_source == SOURCE_RADIO_LIKES:
            self.show_source(SOURCE_RADIO_LIKES)        # it has no sidebar item: shown again
        elif not self.sidebar.select_source(self._current_source or SOURCE_MUSIC):
            self.sidebar.select_source(SOURCE_MUSIC)
        if library.count_tracks(self.conn, "music") == 0:
            self.statusBar().showMessage(
                "Your library is empty. Use File → Add Folder to Library… to add your music, or "
                "File → Library → Import iTunes Library… to bring in an iTunes library."
            )

    def show_source(self, source):
        if source and source[0] == "radio_mix":      # a saved Radio Mix: start it
            self._open_mix(source[1])
            return
        if source and source[0] == "playlist":
            playlist = self._playlist_by_id(source[1])
            if playlist is not None and playlist["is_folder"]:
                # A folder is never a screen of its own (one remembered in the
                # settings, say): Music instead.
                source = SOURCE_MUSIC
        # Showing the same screen again (after an edit, a sync, a new
        # playlist...) keeps its search and the open Grid tile; only moving
        # to another screen starts fresh.
        again = source == self._current_source and source[0] != "device"
        keep_search = self.search.text() if again else ""
        keep_drill = self._drill_key if again and self._drilled else None
        drill_scroll = self.table.verticalScrollBar().value()
        self._remember_scroll()
        self._current_source = source
        self.empty_note.hide()                  # (shown again once the list is in, if empty)
        self._update_library_tabs()
        self._end_duplicates()
        self.radio_bar.hide()
        self.up_next_bar.hide()
        self.podcast_bar.setVisible(source == SOURCE_PODCASTS)
        if source == SOURCE_PODCASTS:
            self.podcast_bar.update_state(self.conn)
            if not again:                            # the new episodes get a dot until
                self.model.set_new_ids(self._take_new_episodes())   # another screen is shown
            self._set_new_episodes(0)                # seen: the number on the tab goes
        else:
            self.model.set_new_ids(())
        if source[0] == "device":
            self._show_device(source[1])
            self._update_play_button()
            return
        if self._showing_device_page():     # back from a device's, a CD's, or Network Device's page
            self.views.setCurrentIndex(1 if self.view_mode == "grid" else 0)
            # A device's page hid Carousel's covers: back with them (the view
            # is set again below only when this screen's own view is another).
            self.cover_flow.setVisible(self.view_mode == "coverflow")
            self.search.setEnabled(True)
            self.search.show()
        if self._drilled:
            self._leave_drill(show_grid=self.view_mode == "grid")
        kind, value = source
        if kind == "library":
            tracks = library.load_tracks(self.conn, media_kind=value)
            sort_column = ARTIST_COLUMN
            self.search.setPlaceholderText({"music": "Search Music", "movie": "Search Movies",
                                            "tvshow": "Search TV Shows",
                                            "podcast": "Search Podcasts",
                                            "audiobook": "Search Audiobooks"}.get(value, "Search"))
            self.grid.set_section(value)
        elif kind == "queue":
            tracks = []
            for i, track in enumerate(self.player.up_next):
                row = dict(track)            # a copy: the same song can be queued twice
                row["_queue_index"] = i
                tracks.append(row)
            sort_column = -1  # queue order
            self.search.setPlaceholderText("Search Up Next")
            self.grid.set_section("music")
        elif kind == "radio":
            tracks = radio.tracks(self.conn)
            sort_column = -1  # the radio's order
            self.search.setPlaceholderText("Search Radio Mix")
            self.grid.set_section("music")
            current = radio.current(self.conn)
            mix = radio.current_mix(self.conn)
            self.radio_bar.show_radio(current.title if current else None, len(tracks),
                                      bool(current and current.discover), saved=mix is not None)
            if mix is not None:
                # A saved mix on show is highlighted under RADIO MIXES, as a
                # playlist is (choosing it again does nothing more).
                self.sidebar.blockSignals(True)
                self.sidebar.select_source(("radio_mix", mix["id"]))
                self.sidebar.blockSignals(False)
        elif source == SOURCE_RADIO_LIKES:
            tracks = radio.feedback_tracks(self.conn)
            sort_column = ARTIST_COLUMN
            self.search.setPlaceholderText("Search Likes & Dislikes")
            self.grid.set_section("music")
            self.radio_bar.show_likes(len(tracks))
        else:
            if not self.conn.execute("SELECT 1 FROM playlists WHERE id = ?", (value,)).fetchone():
                self.reload_library()                  # deleted meanwhile (e.g. by a sync)
                return
            smart.refresh(self.conn, value)            # a live smart playlist: up to date now
            tracks = library.load_tracks(self.conn, playlist_id=value)
            sort_column = -1  # playlist order
            self.search.setPlaceholderText("Search Playlist")
            self.grid.set_section("music")
        self.model.set_tracks(tracks, sort_column)
        self._use_column_group(source)                      # this section's own columns
        wanted = self._remembered_view(self._view_key(source))
        if wanted != self.view_mode:
            self._set_view_mode(wanted, remember=False)     # this section's own view
        order = Qt.SortOrder.AscendingOrder
        remembered = self._remembered_sort(source)          # this screen's own sort
        if remembered is not None:
            sort_column, order = remembered
        if self.model.sort_state() != (sort_column, order):
            self.model.sort(sort_column, order)
        header = self.table.horizontalHeader()
        header.blockSignals(True)   # don't make the view re-sort; the model already did
        header.setSortIndicator(sort_column, order)
        header.blockSignals(False)
        header.viewport().update()
        self.model.set_now_playing(self.player.current["id"] if self.player.current else None)
        self.search.blockSignals(True)
        self.search.setText(keep_search)
        self.search.blockSignals(False)
        if keep_search:
            self.model.set_filter(keep_search)
        self.table.scrollToTop()
        self._restore_scroll()
        if keep_drill is not None:
            self._reopen_grid_group(keep_drill, drill_scroll)
        if self._home_shown:
            self.search.setPlaceholderText("Search Home Library")
        self._update_summary()
        self._update_play_button()

    def _reopen_grid_group(self, drill_key, scroll: int):
        """Open the same Grid tile again after its screen was reloaded."""
        grouping, key = drill_key
        if self.view_mode != "grid" or self.grid.grouping != grouping:
            return
        self.grid.set_tracks(self.model.visible_tracks(), keep_place=True)
        self._grid_source = self._current_source
        group = next((g for g in self.grid.model.groups if g["key"] == key), None)
        if group is not None:
            self._open_grid_group(group)
            self.table.verticalScrollBar().setValue(scroll)

    # ---- Each screen remembers its sort and where it was scrolled to ----------------
    # A screen is a Library section, a playlist or Up Next. Sorts are kept in the
    # settings (per screen, and per List / Album List layout); scroll positions
    # while LuxTunes is open.

    def _screen_key(self, source=None) -> str | None:
        source = source or self._current_source
        if not source:
            return None
        kind, value = source
        if kind == "library":
            return f"library/{value}"
        if kind == "queue":
            return "queue"
        if source == SOURCE_RADIO:
            return "radio"
        if source == SOURCE_RADIO_LIKES:
            return "radio_likes"
        if kind == "playlist":
            row = self.conn.execute("SELECT persistent_id FROM playlists WHERE id = ?",
                                    (value,)).fetchone()
            return f"playlist/{row[0]}" if row and row[0] else f"playlist/{value}"
        return None

    def _remembered_sort(self, source) -> tuple[int, Qt.SortOrder] | None:
        key = self._screen_key(source)
        text = self.settings.value(f"sort/{self._table_layout}/{key}") if key else None
        if not text:
            return None
        name, _, direction = str(text).partition(" ")
        order = Qt.SortOrder.DescendingOrder if direction == "desc" else Qt.SortOrder.AscendingOrder
        if name == "-":
            return -1, Qt.SortOrder.AscendingOrder              # the playlist's own order
        column = next((i for i, c in enumerate(COLUMNS) if c.key == name), None)
        return (column, order) if column is not None else None

    def _remember_sort(self, column: int, order):
        """A column header was clicked: this screen keeps that sort."""
        if self._automatic_sort or self._drilled or self._showing_device_page() \
                or self._dup_ids is not None:     # (Duplicates' sorts are its own)
            return
        key = self._screen_key()
        if key is None:
            return
        name = COLUMNS[column].key if 0 <= column < len(COLUMNS) else "-"
        direction = "desc" if order == Qt.SortOrder.DescendingOrder else "asc"
        self.settings.setValue(f"sort/{self._table_layout}/{key}", f"{name} {direction}")

    def _remember_scroll(self):
        key = self._screen_key()
        if key is None or self._drilled or self._showing_device_page():
            return
        self._scroll_memory[key] = (self.table.verticalScrollBar().value(),
                                    self.grid.list.verticalScrollBar().value())

    def _restore_scroll(self):
        key = self._screen_key()
        if key not in self._scroll_memory:
            return
        targets = list(zip((self.table.verticalScrollBar(),
                            self.grid.list.verticalScrollBar()), self._scroll_memory[key]))

        landed: list[int | None] = [None] * len(targets)    # where each bar ended up

        def restore(tries_left: int):
            # The lists lay out their rows a moment after they're filled; until then
            # a scroll bar can't reach far enough, so this tries again briefly.
            if self._screen_key() != key:
                return                                  # moved on meanwhile
            if self._views_refresh_pending:
                self._refresh_views()                   # the grid is filled first
            short = False
            for i, (bar, value) in enumerate(targets):
                if landed[i] is not None and bar.value() != landed[i]:
                    landed[i] = value                   # you scrolled it: left alone
                    continue
                if landed[i] != value:
                    bar.setValue(value)
                    landed[i] = bar.value()
                    short = short or landed[i] != value
            if short and tries_left:
                QTimer.singleShot(25, lambda: restore(tries_left - 1))

        QTimer.singleShot(0, lambda: restore(40))       # up to about a second

    def _on_search(self, text):
        if self._home_shown:
            self.home_page.set_filter(text)       # filters the Home Library's items
            return
        if self.views.currentWidget() is self.device_page:
            self.device_page.set_filter(text)    # filters the device tab shown
            return
        self.model.set_filter(text)
        self._update_summary()
        # Preferences → Playback → Playback follows search (off: what plays next
        # stays the list it was started from, so you can search while it plays).
        if self._play_follows_search and appearance(self.settings)["follow_search"]:
            self._search_follow_timer.start()

    def _follow_search(self):
        """Like a shuffle of the whole list: changing or clearing the search
        changes what plays after the current song."""
        if (self._play_follows_search and self.player.current is not None
                and self._current_source == self._playing_source):
            self.player.rescope(self.model.visible_tracks())

    def _update_summary(self):
        if getattr(self, "_home_shown", False):
            self._set_summary(self.home_page.summary())     # (the Home Library's totals)
            return
        self._refresh_empty_note()
        if self.view_mode == "grid" and not self._drilled:
            # Grid counts tiles: "3 albums, 54.8 minutes, 127.7 MB".
            groups = self.grid.model.groups
            tracks = [t for g in groups for t in g["tracks"]]
            self._set_summary(formatting.library_summary(
                len(groups), sum(t.get("total_time") or 0 for t in tracks),
                sum(t.get("size") or 0 for t in tracks), noun=self.grid.grouping_noun()))
            return
        self._set_summary(self.model.summary(self._selected_rows()))

    IMPORT_MOVE, IMPORT_LEAVE, IMPORT_COPY = "move", "leave", "copy"

    def import_itunes_library(self):
        xml_path, _ = QFileDialog.getOpenFileName(
            self, "Choose your iTunes Music Library.xml", os.path.expanduser("~"),
            "iTunes library (*.xml)",
        )
        if not xml_path:
            return
        media = QFileDialog.getExistingDirectory(
            self, "Choose your iTunes Media folder (it contains a 'Music' folder)",
            os.path.dirname(xml_path),
        )
        if not media:
            return
        choice = self._ask_import_files()
        if choice is None:
            return
        move = choice == self.IMPORT_MOVE
        if choice != self.IMPORT_LEAVE:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                from luxtunes.importer.itunes_xml import file_locations
                needed, free = organize.space_needed(
                    self.conn, file_locations(xml_path, media), move)
            except Exception:
                needed, free = 0, 1
            finally:
                QApplication.restoreOverrideCursor()
            if needed > free:
                QMessageBox.warning(
                    self, "Import iTunes Library",
                    f"There is not enough free space in the LuxTunes Media folder. "
                    f"{formatting.format_size(needed)} is needed, and "
                    f"{formatting.format_size(free)} is free.")
                return
        # The choice sets "Keep LuxTunes Media folder organized" and "Move files
        # instead of copying them" (Preferences → Advanced) to match.
        organize.set_enabled(self.conn, choice != self.IMPORT_LEAVE)
        add_files.set_move_when_adding(self.conn, move)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = import_library(self.conn, xml_path, media, set_media_folder=False)
        except Exception as error:  # show any failure instead of crashing
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Import failed", str(error))
            return
        QApplication.restoreOverrideCursor()
        self.reload_library()
        missing = len(result.missing_files)
        QMessageBox.information(
            self, "Import complete",
            f"Imported {result.tracks:,} songs and {result.playlists} playlists."
            + (f"\n\n{missing:,} files could not be found on disk." if missing else ""),
        )
        if choice != self.IMPORT_LEAVE:
            self._bring_in_files(result.track_ids, move, media)

    def _ask_import_files(self) -> str | None:
        """Move, leave, or copy the iTunes library's files (None: cancelled)."""
        box = QMessageBox(self)
        box.setWindowTitle("Import iTunes Library")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("What should happen to your iTunes media files?")
        box.setInformativeText(f"LuxTunes Media folder: {organize.media_folder(self.conn)}")
        buttons = {}
        for choice, label, tip in (
                (self.IMPORT_MOVE, "Move to LuxTunes Media Folder",
                 "Moves the files into the LuxTunes Media folder, sorted by artist and album. "
                 "Turns on Keep LuxTunes Media folder organized and Move files instead of "
                 "copying them."),
                (self.IMPORT_LEAVE, "Leave in iTunes Media Folder",
                 "Leaves the files where they are. Turns off Keep LuxTunes Media folder "
                 "organized."),
                (self.IMPORT_COPY, "Copy to LuxTunes Media Folder",
                 "Copies the files into the LuxTunes Media folder, sorted by artist and album, "
                 "and leaves the originals. Turns on Keep LuxTunes Media folder organized.")):
            button = box.addButton(label, QMessageBox.ButtonRole.AcceptRole)
            button.setToolTip(tip)
            buttons[button] = choice
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(next(b for b, c in buttons.items() if c == self.IMPORT_COPY))
        box.exec()
        return buttons.get(box.clickedButton())

    def _bring_in_files(self, track_ids: list[int], move: bool, source_root: str):
        """The imported songs' files into the LuxTunes Media folder, in the
        background (progress at the bottom right, ✕ to stop)."""
        from luxtunes.ui.add_worker import TransferWorker
        if not track_ids:
            return
        db_path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        worker = TransferWorker(db_path, track_ids, move, source_root, self)
        self._transfer_worker = worker
        self._transfer_move = move
        verb = "Moving" if move else "Copying"
        worker.progress.connect(lambda done, total, name: self.activity.update_count(
            "transfer", f"“{name}”", done, total))
        worker.done.connect(self._on_transfer_done)
        worker.finished.connect(worker.deleteLater)
        self.activity.start_task("transfer", f"{verb} to LuxTunes Media Folder",
                                 f"{verb} files…", f"Stop {verb.lower()} files")
        worker.start()

    def _on_transfer_done(self, result):
        self._transfer_worker = None
        if result.locations:
            self.player.update_locations(result.locations)
            self.reload_library()
            self.show_source(self._current_source or SOURCE_MUSIC)
        count = len(result.locations)
        files = f"{count:,} file{'s' if count != 1 else ''}"
        verb = "Moved" if self._transfer_move else "Copied"
        if result.stopped:
            message = f"{'Moving' if self._transfer_move else 'Copying'} stopped: " \
                      f"{files} {verb.lower()}."
        else:
            message = f"{verb} {files} to the LuxTunes Media folder."
        self._task_finished("transfer", message)
        if result.problems:
            QMessageBox.warning(
                self, "Import iTunes Library",
                f"{message}\n\n{len(result.problems):,} file(s) could not be "
                f"{verb.lower()}:\n\n" + "\n".join(result.problems[:20])
                + ("\n…" if len(result.problems) > 20 else ""))

    # ======================================================================
    # Playback
    # ======================================================================

    def _play_row(self, row: int):
        if not 0 <= row < self.model.rowCount():
            return
        self._focus_on_playing = True
        if self._current_source == SOURCE_UP_NEXT:
            self.player.play_from_up_next(self.model.track_at(row)["_queue_index"])
        else:
            self._playing_source = self._current_source
            self._play_follows_search = True
            self.player.play_queue(self.model.visible_tracks(), row)

    def _play_selected(self):
        index = self.table.currentIndex()
        self._play_row(index.row() if index.isValid() else 0)

    def _stop_mode(self) -> bool:
        """Show Stop (not Pause) while you look at a different list
        from the one that's playing. A device's or CD's page is no list to
        play from: Pause there, so play carries on where it was."""
        current = self._current_source
        return (self.player.is_playing and self._playing_source is not None
                and current not in (self._playing_source, SOURCE_UP_NEXT)
                and not (current and current[0] == "device"))

    def _update_play_button(self):
        if self._stop_mode():
            icon = self._stop_icon
        else:
            icon = self._pause_icon if self.player.is_playing else self._play_icon
        self.play_button.setIcon(icon)
        # Nothing to start from on a device's or CD's page (pause and resume work).
        self.play_button.setEnabled(self.player.current is not None
                                    or not self._showing_device_page())

    # ---- Media keys (Play/Pause, Next, Previous, Stop, Mute) ------------------------------

    def _setup_media_keys(self):
        """The keyboard's media keys. On a desktop like Cinnamon they're caught by
        the desktop and passed on over MPRIS (ui/mpris.py), which also works
        while LuxTunes is in the background. Only without that (no desktop bus)
        does the window handle them itself, so one press never acts twice."""
        self._volume_before_mute = None
        self._last_media_action = ("", 0.0)
        self._mpris = None
        try:
            if sys.platform == "darwin":
                from luxtunes.ui.mac_media import MacNowPlaying as Mpris
            else:
                from luxtunes.ui.mpris import Mpris
            self._mpris = Mpris({
                "play_pause": lambda: self._media_action("play_pause"),
                "stop": lambda: self._media_action("stop"),
                "next": lambda: self._media_action("next"),
                "previous": lambda: self._media_action("previous"),
                "raise": self._bring_to_front, "quit": self.close,
                "current": lambda: self.player.current,
                "playing": lambda: self.player.is_playing,
                "volume": self.volume.value}, self)
        except Exception as error:           # media keys are a nicety; never stop the app
            log.warning("media keys unavailable: %s", error)
            self._mpris = None
        keys = [(Qt.Key.Key_VolumeMute, self._toggle_mute)]
        if self._mpris is None or not self._mpris.active:
            keys += [(Qt.Key.Key_MediaTogglePlayPause, lambda: self._media_action("play_pause")),
                     (Qt.Key.Key_MediaPlay, lambda: self._media_action("play_pause")),
                     (Qt.Key.Key_MediaPause, lambda: self._media_action("play_pause")),
                     (Qt.Key.Key_MediaNext, lambda: self._media_action("next")),
                     (Qt.Key.Key_MediaPrevious, lambda: self._media_action("previous")),
                     (Qt.Key.Key_MediaStop, lambda: self._media_action("stop"))]
        for key, slot in keys:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
            shortcut.activated.connect(slot)
        if self._mpris is not None:
            for signal in (self.player.track_started, self.player.playing_changed,
                           self.player.stopped):
                signal.connect(lambda *_: self._mpris and self._mpris.changed())

    def _media_action(self, action: str):
        """One media key press. The same key arriving twice within a moment (by
        two routes) only counts once."""
        now = time.monotonic()
        last, when = self._last_media_action
        if action == last and now - when < 0.3:
            log.info("media key %s: ignored a second copy", action)
            return
        self._last_media_action = (action, now)
        log.info("media key: %s", action)
        if action == "play_pause":
            self._media_play_pause()
        elif action == "next":
            self.player.next()
        elif action == "previous":
            self.player.previous()
        elif action == "stop":
            self.player.stop()

    def _media_play_pause(self):
        """Play/Pause key: pause or resume, or start the list on screen."""
        if self.player.current is not None:
            self.player.toggle()
        else:
            self._start_in_current_list()

    def _toggle_mute(self):
        if self._volume_before_mute is None:
            self._volume_before_mute = self.volume.value()
            self.volume.setValue(0)
        else:
            self.volume.setValue(self._volume_before_mute or 50)
            self._volume_before_mute = None

    def _bring_to_front(self):
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_play_clicked(self):
        if self._stop_mode():
            self.player.stop()                 # Stop: everything stops
        elif self.player.current is not None:
            self.player.toggle()               # Pause / resume
            self._focus_on_playing = True      # …and the selection goes back to it
            if self._current_source == self._playing_source:
                self._refocus_on_playing()
        else:
            self._start_in_current_list()

    def _refocus_on_playing(self):
        """Select the playing song in the list on screen, and scroll to it
        (and Carousel's covers to its album)."""
        track = self.player.current
        if track is None or self.table.state() == QAbstractItemView.State.EditingState:
            return                             # (never in the middle of typing a change)
        row = self.model.row_of(track["id"])
        if row < 0:
            return
        self.table.selectRow(row)
        self.table.scrollTo(self.model.index(row, NAME_COLUMN),
                            QAbstractItemView.ScrollHint.PositionAtCenter)
        if self.cover_flow.isVisible():
            self.cover_flow.center_on_track(self.model.track_at(row))

    def _start_in_current_list(self):
        """Play from the list on screen: the selected song if there is one,
        otherwise a random song (Shuffle on) or the top of the list. A
        device's or CD's page is no list: nothing starts there (the list
        behind it is one you are not looking at)."""
        if self._showing_device_page():
            return
        count = self.model.rowCount()
        if count == 0:
            return
        index = self.table.currentIndex()
        if index.isValid() and self.table.selectionModel().isRowSelected(index.row()):
            row = index.row()
        elif self.player.shuffle:
            row = random.randrange(count)
        else:
            row = 0
        self._play_row(row)

    def _on_file_missing(self, track: dict):
        """Say the file is gone and offer to find it."""
        self.model.set_missing(track["id"], True)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("LuxTunes")
        box.setText(
            f"The song “{track.get('name')}” could not be used because the original "
            "file could not be found. Would you like to locate it?"
        )
        box.setInformativeText(f"LuxTunes looked for it at:\n{track.get('location') or '(no location)'}")
        locate = box.addButton("Locate", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(locate)
        box.exec()
        if box.clickedButton() is not locate:
            return

        if not self._locate_track(track):
            return
        # Play it now, from the row it's shown in.
        row = self.model.row_of(track["id"], self.table.currentIndex().row())
        if row >= 0:
            self._play_row(row)

    def _locate_track(self, track: dict) -> bool:
        """Ask where a missing song's file is, save it, then offer to look for
        the library's other missing files in the same place.
        Returns False if you cancelled."""
        located = self._locate_and_search(track)
        if located and self._showing_missing:
            self._refresh_missing_view()
        return located

    def _locate_and_search(self, track: dict) -> bool:
        from luxtunes.core import relink
        path, _ = QFileDialog.getOpenFileName(
            self, f"Locate “{track.get('name')}”",
            self.settings.value("locate_folder") or nearest_existing_folder(track.get("location")),
            "Music and videos (*.mp3 *.m4a *.m4b *.aac *.flac *.wav *.aif *.aiff *.ogg *.opus "
            "*.m4v *.mp4 *.mov);;All files (*)",
        )
        if not path:
            return False
        self.settings.setValue("locate_folder", os.path.dirname(path))
        old_location = track.get("location") or ""
        self._save_location(track, path)

        missing = [t for t in library.load_tracks(self.conn)
                   if t["id"] != track["id"] and find_file(t.get("location")) is None]
        if not missing:
            return True
        same_album = sum(1 for t in missing if t.get("album") and t.get("album") == track.get("album"))
        detail = (f"{same_album:,} other song{'s' if same_album != 1 else ''} from “{track.get('album')}” "
                  f"{'are' if same_album != 1 else 'is'} also missing. " if same_album else "")
        answer = QMessageBox.question(
            self, "LuxTunes",
            f"{detail}{len(missing):,} item{'s' if len(missing) != 1 else ''} in your library "
            f"cannot be found.\n\nWould you like to search for the remaining files in this location?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return True
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            found = relink.find_others(old_location, path, missing)
            for track_id, new_path in found.items():
                library.set_location(self.conn, track_id, new_path)
                self.model.update_track(track_id, {"location": new_path})
                self.model.set_missing(track_id, False)
                self.player.refresh_track(track_id, {"location": new_path})
        finally:
            QApplication.restoreOverrideCursor()
        if found:
            QMessageBox.information(
                self, "LuxTunes",
                f"Found {len(found):,} of the {len(missing):,} missing items. "
                + ("" if len(found) == len(missing) else
                   "Use File → Display Missing to see the ones that are still missing."))
        else:
            QMessageBox.information(self, "LuxTunes",
                                    "None of the other missing files were found in this location.")
        return True

    def _refresh_missing_view(self):
        """Display Missing is showing: rebuild it after files were found."""
        self._showing_missing = False
        if not self.library_problems():
            self._end_duplicates()
            self._current_source = None
            if not self.sidebar.select_source(SOURCE_MUSIC):
                self.show_source(SOURCE_MUSIC)
            self.statusBar().showMessage("Every item in your library now has its file.", 6000)
            return
        self._display_missing()

    def _locate_selected(self, track: dict):
        self._locate_track(track)

    def _save_location(self, track: dict, path: str):
        library.set_location(self.conn, track["id"], path)
        self.model.update_track(track["id"], {"location": path})
        self.model.set_missing(track["id"], False)

    def _release_deferred_tags(self):
        """Edits waiting for their song to stop playing: write those now free."""
        if not self._deferred_tag_jobs:
            return
        waiting, self._deferred_tag_jobs = self._deferred_tag_jobs, []
        self._tag_jobs.extend(waiting)
        self._start_tag_writes()            # still-busy ones go back to waiting

    def _on_track_started(self, track: dict):
        self._release_deferred_tags()
        if self._deferred_tag_jobs:                         # e.g. the last song is still fading out
            QTimer.singleShot(int(self.player.crossfade_seconds + 1) * 1000, self._release_deferred_tags)
        if not track.get("_home_item"):          # (played from the Home tab: not in the library)
            self._remember_recent(track["id"])
            self.model.set_missing(track["id"], False)  # it's back, if it was ever missing
            self._episode_seen(track["id"])
        if self._eq_window is not None:
            self._eq_window.show_song(track)
        self._update_position_widgets(0, track.get("total_time") or 0)
        self._show_now_playing(track)
        self._find_auto_accent(track)
        self.model.set_now_playing(track["id"])
        # The art shows whatever happened last: a song starting, or you clicking one.
        self._art_mode = "playing"
        self._refresh_artwork()
        self._update_play_button()
        if self._focus_on_playing and self._current_source == self._playing_source:
            # The selection was on the song that played: it moves to this one
            # (and the list scrolls to it). Selected elsewhere, the list stays put.
            self._refocus_on_playing()
        if self._art_window is not None:
            self._art_window.show_track(track, self._artwork_for(track))
            self._art_window.set_lyrics(self._lyrics_for(track),
                                        (track or {}).get("synced_lyrics"))
        if self._mini_player is not None:
            self._mini_player.show_track(track)
        # Movies and TV shows play in the video window; music closes it.
        if track.get("media_kind") in VIDEO_KINDS:
            self._show_video(track)
        else:
            self._hide_video()

    def _on_playing_changed(self, playing: bool):
        self._update_play_button()
        self.video_panel.set_playing(playing)
        if self._art_window is not None:
            self._art_window.set_playing(playing)
        if self._mini_player is not None:
            self._mini_player.set_playing(playing)

    def _on_position(self, position: int, duration: int):
        self._update_position_widgets(position, duration)
        if self.showing_video():
            self.video_panel.update_position(position, duration)
        if self._art_window is not None:
            self._art_window.update_position(position, duration)
        if self._mini_player is not None:
            self._mini_player.update_position(position, duration)

    # A position bar jumps when you let go of it (widgets.JumpSlider). If the
    # song changed while it was held (it ended), the place you let go at was
    # in the song before: it is not applied to the new one, which would skip
    # it and count it as played too.
    _seek_track = None
    _seek_held = False

    def _seek_pressed(self):
        self._seek_held = True
        self._seek_track = (self.player.current or {}).get("id")

    def _seek(self, ms: int):
        held, self._seek_held = self._seek_held, False
        if held and (self.player.current or {}).get("id") != self._seek_track:
            return
        self.player.seek(ms)

    def _on_track_finished(self, track: dict):
        if track.get("_home_item"):              # (played from the Home tab: not in the library)
            return
        self.model.update_track(track["id"], library.record_play(self.conn, track["id"]))
        self._schedule_smart_refresh()

    def _on_track_skipped(self, track: dict):
        if track.get("_home_item"):
            return
        self.model.update_track(track["id"], library.record_skip(self.conn, track["id"]))
        self._schedule_smart_refresh()

    def _schedule_smart_refresh(self):
        """A play or an edit can change what a live smart playlist holds (e.g.
        "Unplayed"): update the one on show shortly (once for a batch)."""
        if not self._smart_refresh_pending:
            self._smart_refresh_pending = True
            QTimer.singleShot(400, self._refresh_shown_smart_playlist)

    def _refresh_shown_smart_playlist(self):
        self._smart_refresh_pending = False
        source = self._current_source
        if not source or source[0] != "playlist" or self._dup_ids is not None or self._showing_missing:
            return
        playlist = self._playlist_by_id(source[1])
        if playlist and playlist["is_smart"] and smart.refresh(self.conn, source[1]):
            self._reload_list_in_place()

    def _reload_list_in_place(self):
        """Reload the songs on show, keeping the sort, search and scroll position."""
        source = self._current_source
        scroll = self.table.verticalScrollBar().value()
        search = self.search.text()
        sort = self.table.horizontalHeader().sortIndicatorSection()
        order = self.table.horizontalHeader().sortIndicatorOrder()
        self.show_source(source)
        if sort >= 0 and sort != self.table.horizontalHeader().sortIndicatorSection():
            self.table.sortByColumn(sort, order)
        if search:
            self.search.setText(search)
        self.table.verticalScrollBar().setValue(scroll)

    def _on_stopped(self):
        QTimer.singleShot(0, self._release_deferred_tags)    # once the player has let go
        self._hide_video()
        self._update_position_widgets(0, 0)
        self._show_now_playing(None)
        self.model.set_now_playing(None)
        self._playing_source = None
        self._play_follows_search = False
        self._art_mode = "selected"
        self._refresh_artwork()
        self._update_play_button()

    def _on_volume(self, value: int):
        self.player.set_volume(value)
        self.settings.setValue("volume", value)
        if self._art_window is not None:
            self._art_window.set_volume(value)
        if self._mini_player is not None:
            self._mini_player.set_volume(value)
        self.video_panel.set_volume(value)

    # ---- Movies and TV shows ------------------------------------------------------

    def showing_video(self) -> bool:
        return self.body.currentWidget() is self.video_panel

    def _show_video(self, track: dict):
        self.video_panel.set_volume(self.volume.value())
        self.body.setCurrentWidget(self.video_panel)
        self.video_panel.show_track(track)

    def _hide_video(self):
        """Back to the sidebar and list (the video ended, was closed, or music started)."""
        if self._video_full_screen:
            self._toggle_video_full_screen()
        if self.showing_video():
            self.body.setCurrentWidget(self.home_page if self._home_shown else self.splitter)
            self.table.setFocus()

    def _toggle_video_full_screen(self):
        """Full screen hides the menus and the top and bottom bars too."""
        full = not self._video_full_screen
        if full and not self.showing_video():
            return
        self._video_full_screen = full
        for bar in (self.menuWidget(), self.toolbar, self.media_bar):
            bar.setVisible(not full)
        if full:
            self._was_maximized = self.isMaximized()
            self.showFullScreen()
        elif self._was_maximized:
            self.showMaximized()
        else:
            self.showNormal()
        self.video_panel.set_full_screen(full)

    def _set_shuffle(self, on: bool):
        self.player.shuffle = on
        self.settings.setValue("shuffle", on)         # remembered for next time
        for widget in (self.shuffle_button, self.shuffle_action):
            if widget.isChecked() != on:
                widget.setChecked(on)

    def _cycle_repeat(self):
        order = [REPEAT_OFF, REPEAT_ALL, REPEAT_ONE]
        self._set_repeat(order[(order.index(self.player.repeat) + 1) % 3])

    def _set_repeat(self, mode: str, remember: bool = True):
        self.player.repeat = mode
        if remember:
            self.settings.setValue("repeat", mode)    # remembered for next time
        self.repeat_actions[mode].setChecked(True)
        colors = theme.current
        self.repeat_button.setIcon(line_icons.toggle_icon(
            "repeat_one" if mode == REPEAT_ONE else "repeat", colors["text_dim"],
            colors["highlight"], 24, on_width=2.4))
        self.repeat_button.setChecked(mode != REPEAT_OFF)
        self.repeat_button.setToolTip(f"Repeat: {mode}")
        self.repeat_button.setAccessibleName(f"Repeat, {mode}")

    # ---- The four views: List, Album List, Grid, Carousel (mode "coverflow") -----

    def _refresh_view_icons(self):
        color = theme.text_color()
        colors = theme.current
        dim, chosen = colors["text_dim"], colors["tab_on_text"]
        for button, shape in zip(self.view_buttons, VIEW_SHAPES):
            button.setIcon(line_icons.tab_icon(shape, dim, chosen, 16))
        for tab in self.library_tabs.values():
            tab.setIcon(line_icons.tab_icon(tab.property("shape"), dim, chosen, 20))
        self._search_icon.setIcon(self._magnifier_icon(QColor(color)))
        self.search_button.setIcon(self._magnifier_icon(QColor(color), menu=False))
        accent = colors["highlight"]
        self.shuffle_button.setIcon(line_icons.toggle_icon("shuffle", dim, accent, 24,
                                                           on_width=2.4))
        self._set_sleep_icon()
        self.devices_button.setIcon(line_icons.tab_icon("smartphone", dim, chosen, 20))
        self.home_button.setIcon(line_icons.tab_icon("home", dim, chosen, 20))
        self.device_strip.refresh_icons()
        self.messages_button.setIcon(line_icons.icon("up", dim, 12))
        self.up_next_button.setIcon(line_icons.toggle_icon("queue_music", dim, accent, 20,
                                                           dot_when_on=False))
        self.radio_button.setIcon(line_icons.toggle_icon("radio", dim, accent, 20,
                                                         dot_when_on=False))
        self._refresh_eq_icon()
        self._set_repeat(self.player.repeat, remember=False)
        self.volume_icon.setPixmap(line_icons.icon("volume", dim, 18).pixmap(18, 18))
        self._refresh_art_arrow()
        self._refresh_sidebar_arrow()
        self._refresh_transport_icons()

    def _refresh_transport_icons(self):
        """Previous, play/pause/stop and next, drawn in the theme's colors."""
        colors = theme.current
        plain = colors["text"]
        self.prev_button.setIcon(line_icons.icon("skip_previous", plain, 28))
        self.next_button.setIcon(line_icons.icon("skip_next", plain, 28))
        self._play_icon = line_icons.icon("play", colors["play_fg"], 24)
        self._pause_icon = line_icons.icon("pause", colors["play_fg"], 24)
        self._stop_icon = line_icons.icon("stop", colors["play_fg"], 24)
        self._update_play_button()

    @staticmethod
    def _magnifier_icon(color: QColor, menu: bool = True) -> QIcon:
        """A magnifying glass with a small down arrow beside it: the
        search box's menu (menu=False: without the arrow, for the search
        button). Square, so it's never stretched to fit."""
        icon = QIcon()
        for ratio in (1, 2):                     # sharp on normal and high-DPI screens
            pixmap = QPixmap(16 * ratio, 16 * ratio)
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = painter.pen()
            pen.setColor(color)
            pen.setWidthF(1.5)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawEllipse(QPointF(5.75, 6), 3.9, 3.9)
            painter.drawLine(QPointF(8.6, 8.9), QPointF(11, 11.3))
            if menu:
                painter.setBrush(color)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawPolygon([QPointF(12, 7), QPointF(16, 7), QPointF(14, 9.5)])
            painter.end()
            icon.addPixmap(pixmap)
        return icon

    def _set_search_scope(self, scope: str):
        """The search box's menu: All, Artist, Album, Composer or Song (until LuxTunes closes)."""
        self._search_scope_actions[scope].setChecked(True)
        label = self._search_scope_actions[scope].text()
        self._search_icon.setToolTip(f"Search: {label}")
        self.model.set_search_scope(scope)
        if self._current_source is not None:
            self._update_summary()

    # Each Library section remembers its own view (Music: List; Movies, TV
    # Shows, Podcasts and Audiobooks: Grid); playlists and Up Next share one.
    VIEW_DEFAULTS = {"music": "list", "playlists": "list"}

    def _view_key(self, source=None) -> str:
        source = source or self._current_source or SOURCE_MUSIC
        return source[1] if source[0] == "library" else "playlists"

    def _remembered_view(self, key: str) -> str:
        mode = self.settings.value(f"view_mode/{key}", self.VIEW_DEFAULTS.get(key, "grid"))
        return mode if mode in VIEW_MODES else self.VIEW_DEFAULTS.get(key, "grid")

    def _set_view_mode(self, mode: str, remember: bool = True):
        self.view_mode = mode
        if remember:
            self.settings.setValue(f"view_mode/{self._view_key()}", mode)
        self.view_buttons[VIEW_MODES.index(mode)].setChecked(True)
        self.view_actions[mode].setChecked(True)
        if self._showing_device_page():
            return      # an iPod's or CD's page is showing; the new view applies when you leave it
        if self._drilled:
            self._leave_drill(show_grid=False)
        if mode == "grid":
            self.views.setCurrentIndex(1)
        else:
            self.views.setCurrentIndex(0)
            self.cover_flow.setVisible(mode == "coverflow")
            self._apply_table_layout("album" if mode == "album" else "list")
        self._refresh_views()
        if mode == "coverflow":
            index = self.table.currentIndex()
            self.cover_flow.center_on_track(self.model.track_at(index.row()) if index.isValid() else None)
            self.cover_flow.setFocus()
            QTimer.singleShot(0, self._tighten_carousel_once)

    def _tighten_carousel_once(self):
        """A divider position saved for the previous carousel layout leaves a
        wide empty strip under the album's name. The first time the carousel
        shows, it gets just as tall as its covers (at the same size), its name
        and its scrollbar need, and the song list below gets the rest. Once
        only: after that the divider stays where it is put."""
        if self.settings.value("carousel_tight", False, type=bool):
            return
        sizes = self.songs_split.sizes()
        if len(sizes) < 2 or sizes[0] <= 0:
            return                                   # not laid out yet: next time
        old = sizes[0]
        new = self.cover_flow.height_for(self.cover_flow.old_cover_size(old))
        if 0 < new < old:
            self.songs_split.setSizes([new, sizes[1] + old - new])
        self.settings.setValue("carousel_tight", True)

    def _header_key(self) -> str:
        return f"{self._column_group}/{self._table_layout}"

    def _apply_table_layout(self, layout: str):
        """Switch the song table between the List and Album List column sets.
        Each keeps its own columns, widths and sort."""
        if layout == self._table_layout:
            return
        self._header_states[self._header_key()] = self.table.horizontalHeader().saveState()
        self._table_layout = layout
        self._restore_columns()
        self.model.set_group_albums(layout == "album")

    def _use_column_group(self, source):
        """Each Library section has its own columns; playlists and Up Next use Music's,
        Radio and its Likes & Dislikes have their own (with the ♥ ⊘ column)."""
        group = source[1] if source and source[0] == "library" else \
            "radio" if source == SOURCE_RADIO else \
            "radio_likes" if source == SOURCE_RADIO_LIKES else "music"
        if group == self._column_group:
            return
        self._header_states[self._header_key()] = self.table.horizontalHeader().saveState()
        self._column_group = group
        self._restore_columns()

    def _restore_columns(self):
        header = self.table.horizontalHeader()
        layout = self._table_layout
        saved = self._header_states.get(self._header_key())
        self._automatic_sort = True          # not a sort you chose for this screen
        try:
            if saved is not None:
                header.restoreState(saved)
                self._hide_new_columns(self._header_key())
            elif layout == "album":
                self._default_album_layout()
            else:
                for i, column in enumerate(COLUMNS):
                    self.table.setColumnHidden(i, not column.shown)
                if self._column_group in PROGRESS_GROUPS:
                    self.table.setColumnHidden(COLUMN_INDEX["progress"], False)
                for position, key in enumerate(c.key for c in COLUMNS):     # the usual order
                    header.moveSection(header.visualIndex(COLUMN_INDEX[key]), position)
                for i, column in enumerate(COLUMNS):
                    self.table.setColumnWidth(i, column.width)
        finally:
            self._automatic_sort = False
        for i in (ALBUM_GROUP_COLUMN, ALBUM_TRACK_COLUMN):   # album columns only in Album List
            self.table.setColumnHidden(i, layout != "album")
        # ♥ ⊘ only on Radio and its Likes & Dislikes (first, after the checkbox), and
        # From Radio only on Likes & Dislikes.
        radio_screen = self._column_group in ("radio", "radio_likes")
        for i, shown in ((RADIO_OPINION_COLUMN, radio_screen),
                         (RADIO_FROM_COLUMN, self._column_group == "radio_likes")):
            if shown and self.table.isColumnHidden(i):
                self.table.setColumnWidth(i, COLUMNS[i].width)
                if saved is None and i == RADIO_OPINION_COLUMN:
                    header.moveSection(header.visualIndex(i),
                                       header.visualIndex(ENABLED_COLUMN) + 1)
            self.table.setColumnHidden(i, not shown)
        self.table.setColumnHidden(ENABLED_COLUMN, not appearance(self.settings)["show_list_checkboxes"])
        home = getattr(self, "home_sync", None)
        if home is None or not home.linked():          # (⌂: only when linked with a Home Library)
            self.table.setColumnHidden(COLUMN_INDEX["home"], True)
        self.table.set_album_mode(layout == "album")

    def _hide_new_columns(self, layout_key: str):
        """A column layout saved before a column existed: that column starts
        hidden (once; after that the layout remembers it like any other)."""
        if layout_key in self._layouts_updated:
            return
        self._layouts_updated.add(layout_key)
        for key in NEW_COLUMNS:
            if key not in self._known_columns:
                index = COLUMN_INDEX[key]
                # (Progress starts shown in Podcasts and Audiobooks.)
                shown = key == "progress" and self._column_group in PROGRESS_GROUPS
                self.table.setColumnHidden(index, not shown)
                self.table.setColumnWidth(index, COLUMNS[index].width)

    def _default_album_layout(self):
        header = self.table.horizontalHeader()
        keys = [c.key for c in COLUMNS]
        for i, column in enumerate(COLUMNS):
            self.table.setColumnHidden(i, column.key not in ALBUM_LAYOUT and not (
                column.key == "progress" and self._column_group in PROGRESS_GROUPS))
        for position, key in enumerate(ALBUM_LAYOUT):
            header.moveSection(header.visualIndex(keys.index(key)), position)
        self.table.setColumnWidth(ALBUM_GROUP_COLUMN, COLUMNS[ALBUM_GROUP_COLUMN].width)
        header.setSortIndicator(ALBUM_GROUP_COLUMN, Qt.SortOrder.AscendingOrder)

    def _schedule_views_refresh(self):
        # Several model changes can arrive together; refresh once afterwards.
        if not self._views_refresh_pending:
            self._views_refresh_pending = True
            QTimer.singleShot(0, self._refresh_views)

    def _refresh_views(self):
        self._views_refresh_pending = False
        if self.view_mode == "coverflow" and self.cover_flow.isVisible():
            self.cover_flow.set_albums(albums_in_order(self.model.visible_tracks()))
        if self.view_mode == "grid" and not self._drilled:
            # The same screen keeps its scroll position and selected tile.
            same = self._grid_source == self._current_source
            self.grid.set_tracks(self.model.visible_tracks(), keep_place=same)
            self._grid_source = self._current_source
        self._update_summary()

    def _play_featured(self, tracks: list[dict], index: int):
        """Double-clicked a song under "Featured On"."""
        if tracks:
            self._playing_source = self._current_source
            self._play_follows_search = False
            self.player.play_queue(list(tracks), max(0, index))

    def _play_tracks(self, tracks: list[dict]):
        """Play a whole album / artist / genre from the top (Grid, Cover Flow)."""
        if tracks:
            self._playing_source = self._current_source
            self._play_follows_search = False       # an album, not the list
            self.player.play_queue(list(tracks), 0)

    def _select_track(self, track: dict, scroll_hint=QAbstractItemView.ScrollHint.PositionAtTop):
        row = self.model.row_of(track["id"])
        if row >= 0:
            self._syncing = True
            self.table.selectRow(row)
            self.table.scrollTo(self.model.index(row, NAME_COLUMN), scroll_hint)
            self._syncing = False

    def _on_cover_flow_album(self, album: dict):
        # Cover Flow moved to an album: highlight its first song in the list below.
        self._select_track(album["first_track"])

    def _on_grid_selected(self, group: dict):
        self._grid_group = group
        self._select_track(group["tracks"][0])   # the art pane shows it

    def _open_grid_group(self, group: dict):
        """Double-clicked a Grid tile: show just its songs, Album List style."""
        self._drilled = True
        self._drill_key = (self.grid.grouping, group["key"])
        self.model.set_id_filter({t["id"] for t in group["tracks"]})
        self.drill_back.setText(f"◀ {self.grid.all_label()}")
        self.drill_title.setText(group["title"])
        self.drill_bar.show()
        featured = []
        if self.grid.grouping == "artists":
            featured = featured_on(self.grid.tracks, group["title"],
                                   {t["id"] for t in group["tracks"]})
        self.featured.show_songs(featured)
        self.cover_flow.hide()
        self.views.setCurrentIndex(0)
        self._apply_table_layout("album")
        self.table.scrollToTop()

    def _close_grid_group(self):
        self._leave_drill(show_grid=True)

    def _leave_drill(self, show_grid: bool):
        self._drilled = False
        self.drill_bar.hide()
        self.featured.show_songs([])
        self.model.set_id_filter(self._dup_ids)     # back to all (or all duplicates)
        if show_grid:
            self.views.setCurrentIndex(1)
            self._refresh_views()

    # ---- Go To → Artist / Album (a song's right-click menu) ------------------------

    def _go_to_menu(self, parent: QMenu, track: dict) -> QMenu:
        """Go To: the song's artist (each of them, for a song with several) or
        its album, opened in Music's Grid view."""
        menu = QMenu("Go To", parent)
        artists = [name for name in grid_artists(track) if name] or [""]
        if len(artists) == 1:
            menu.addAction("Go To Artist", lambda: self._go_to_group("artists", artists[0].casefold()))
        else:
            for name in artists:
                menu.addAction(f"Go To Artist: {name}".replace("&", "&&"),
                               lambda key=name.casefold(): self._go_to_group("artists", key))
        menu.addAction("Go To Album", lambda: self._go_to_group("albums", album_key(track)))
        return menu

    def _go_to_group(self, grouping: str, key):
        """Show Music in Grid view with this artist's or album's tile open.
        Your chosen view for Music is not changed: it comes back next time."""
        if self._home_shown:
            self._leave_home()
        if self._current_source != SOURCE_MUSIC:
            self.sidebar.select_source(SOURCE_MUSIC)
        if self._current_source != SOURCE_MUSIC:
            self.show_source(SOURCE_MUSIC)
        if self.search.text():
            self.search.clear()                  # a search could hide some of its songs
        if self.view_mode != "grid" or self._drilled:
            self._set_view_mode("grid", remember=False)
        if self.grid.grouping != grouping:
            self.grid.set_grouping(grouping)
        self.grid.set_tracks(self.model.visible_tracks())
        self._grid_source = self._current_source
        group = next((g for g in self.grid.model.groups if g["key"] == key), None)
        if group is None:
            self.statusBar().showMessage("That is not in Music.", 5000)
            return
        self._open_grid_group(group)

    # ---- Go to Current Song (Ctrl+L) -------------------------------------------

    def _go_to_current_song(self):
        """Jump to the list the song was started from, select it, and flash it.
        (Ctrl+L, or a click on the playing song's name.) A playlist inside a
        folded folder: the folder opens, and the playlist flashes too."""
        track = self.player.current
        if track is None:
            return
        if track.get("_home_item"):              # played from the Home tab: shown there
            self._go_to_home_item(track["persistent_id"])
            return
        if self._home_shown:
            self._leave_home()
        source = self._playing_source or SOURCE_MUSIC
        if source[0] == "device":
            source = SOURCE_MUSIC                # (never a list to go back to)
        if source[0] == "playlist" and self.sidebar.reveal_source(source):
            self.sidebar.flash_source(source)
        if self._current_source != source:
            if not self.sidebar.select_source(source):
                self.sidebar.select_source(SOURCE_MUSIC)
        row = self.model.row_of(track["id"])
        if row < 0 and (self._dup_ids is not None or self._showing_missing):
            self._display_all()                  # Display Duplicates / Missing was hiding it
            if self._current_source != source and not self.sidebar.select_source(source):
                self.sidebar.select_source(SOURCE_MUSIC)
            row = self.model.row_of(track["id"])
        if row < 0 and self.search.text():
            self.search.clear()                  # a search was hiding it
            row = self.model.row_of(track["id"])
        if row < 0 and self._current_source != SOURCE_MUSIC:
            self.sidebar.select_source(SOURCE_MUSIC)  # e.g. played from Up Next
            row = self.model.row_of(track["id"])
        if row < 0:
            return
        self._focus_on_playing = True
        self.table.scrollTo(self.model.index(row, NAME_COLUMN),
                            QAbstractItemView.ScrollHint.PositionAtCenter)
        self.table.setFocus()
        self._flash_row(row)

    def _flash_row(self, row: int, times: int = 3, interval_ms: int = 110):
        """Blink the row's highlight a few times so you can spot it, ending selected."""
        steps = [False, True] * times
        for n, selected in enumerate(steps):
            QTimer.singleShot(interval_ms * n, lambda sel=selected: (
                self.table.selectRow(row) if sel else self.table.clearSelection()))

    # ---- Editing song details in the list ---------------------------------------

    def _on_field_edited(self, track_id: int, key: str, value):
        try:
            library.update_track_fields(self.conn, track_id, {key: value})
        except ValueError:
            title = next(c.title for c in COLUMNS if c.key == key)
            QMessageBox.warning(self, "LuxTunes", f"“{value}” isn't a valid {title}.")
            return
        error = self._update_file(track_id)
        self._after_edit(track_id)
        if error:
            self.statusBar().showMessage(
                f"Saved in the library, but the file could not be updated: {error}.", 8000)
        self._update_summary()

    def _after_edit(self, track_id: int):
        """Show a song's saved details everywhere: list, display, player."""
        track = library.load_track(self.conn, track_id)
        if track is None:
            return
        self.model.update_track(track_id, track)
        for window in self._playlist_windows:
            window.model.update_track(track_id, track)
        if not self._resort_pending:        # once, after a whole batch of edits
            self._resort_pending = True
            QTimer.singleShot(0, self._resort_after_edit)
        self._schedule_smart_refresh()
        self.player.refresh_track(track_id, track)   # e.g. the file's new location
        current = self.player.current
        if current is not None and current["id"] == track_id:
            self._show_now_playing(current)     # the media bar shows the new name
            self.player.apply_volume()          # a new Volume Adjustment applies right away
            self.player.apply_equalizer()       # and a new Equalizer Preset
            if self._eq_window is not None:
                self._eq_window.show_song(current)
            if self._art_window is not None:        # edited lyrics and times show at once
                self._art_window.set_lyrics(self._lyrics_for(track), track.get("synced_lyrics"))

    def _resort_after_edit(self):
        """Edited songs jump to their new place in the sorted list,
        staying selected, and the list scrolls to follow them."""
        self._resort_pending = False
        self.model.resort()
        for window in self._playlist_windows:
            window.model.resort()
        current = self.table.currentIndex()
        if current.isValid():
            self.table.scrollTo(current, QAbstractItemView.ScrollHint.EnsureVisible)

    # ---- Get Info (Ctrl+I) ------------------------------------------------------

    def _info_targets(self) -> tuple[list[dict], int]:
        """The songs Get Info is for, plus (for one song) its row in the list."""
        if self.view_mode == "grid" and not self._drilled:
            group = self._grid_group
            return (list(group["tracks"]), -1) if group else ([], -1)
        rows = self._selected_rows()
        if len(rows) == 1:
            return [self.model.track_at(rows[0])], rows[0]
        return [self.model.track_at(r) for r in rows], -1

    def _get_info(self):
        tracks, row = self._info_targets()
        tracks = [t for t in tracks if t is not None]
        if not tracks:
            return
        self._info_changed = self._kind_changed = False
        if len(tracks) == 1:
            if row < 0:                 # e.g. a one-song album in Grid view
                dialog = InfoDialog(self.conn, tracks, 0, self._queue_info, self,
                                    presets=self.eq_settings.names())
            else:                       # Previous/Next walk through the list
                dialog = InfoDialog(self.conn, self.model.visible_tracks(), row, self._queue_info,
                                    self, presets=self.eq_settings.names())
        else:
            if not self._confirm_multi_info():
                return
            dialog = MultiInfoDialog(self.conn, tracks, self._queue_info, self,
                                     presets=self.eq_settings.names())
        dialog.exec()
        self._start_tag_writes()                 # the files, in the background
        if self._kind_changed:
            self.reload_library()            # moved between Music and Movies
        elif self._info_changed:
            self._update_summary()
            self._refresh_artwork()
            self._schedule_views_refresh()   # album names/art may have changed

    def _confirm_multi_info(self) -> bool:
        """The warning before editing several songs at once."""
        if not self.settings.value("confirm_multi_info", True, type=bool):
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("LuxTunes")
        box.setText("Are you sure you want to edit information for multiple items?")
        check = QCheckBox("Do not ask me again")
        box.setCheckBox(check)
        edit = box.addButton("Edit Items", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(edit)
        box.exec()
        if box.clickedButton() is not edit:
            return False
        if check.isChecked():
            self.settings.setValue("confirm_multi_info", False)
        return True

    def _queue_info(self, track_id: int, fields: dict, rating, artworks=UNCHANGED) -> None:
        """Get Info's OK: save the details in the library now; their files are
        written in the background afterwards (_start_tag_writes), so big files
        (videos on a USB drive) don't freeze the window. Raises ValueError for
        a bad value."""
        if isinstance(track_id, str):               # an item on the Home Library
            return self._apply_home_info(track_id, fields, rating, artworks)
        if fields:
            library.update_track_fields(self.conn, track_id, fields)
            self._kind_changed |= "media_kind" in fields
        if rating is not None:
            library.set_rating(self.conn, track_id, rating)
        self._tag_jobs.append((track_id, artworks))
        self._after_edit(track_id)
        self._info_changed = True
        return None

    def _start_tag_writes(self):
        # A file that's being played is never rewritten under the player (its
        # reader can crash when the file changes size); it waits for the song to end.
        busy = self.player.busy_track_ids()
        waiting = [job for job in self._tag_jobs if job[0] in busy]
        if waiting:
            self._tag_jobs = [job for job in self._tag_jobs if job[0] not in busy]
            for track_id, artworks in waiting:
                self._deferred_tag_jobs.append((track_id, artworks))
            self.statusBar().showMessage(
                "Saved. The playing song's file is updated when it stops playing.", 6000)
        if self._tag_worker is not None or not self._tag_jobs:
            return
        db_path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        jobs, self._tag_jobs = self._tag_jobs, []
        self._tag_run_quiet = all(track_id in self._quiet_tag_ids for track_id, _ in jobs)
        self._quiet_tag_ids.clear()
        if not db_path:                          # (an in-memory library: write here)
            for track_id, artworks in jobs:
                self._update_file(track_id, artworks)
                self._after_edit(track_id)
            return
        from luxtunes.ui.tag_worker import TagWriteWorker
        worker = TagWriteWorker(db_path, jobs, self)
        self._tag_worker = worker
        worker.progress.connect(lambda done, total, name: self.activity.update_count(
            "tags", f"“{name}”", done, total))
        worker.item_done.connect(self._on_tag_written)
        worker.done.connect(self._on_tags_done)
        worker.finished.connect(worker.deleteLater)
        self.activity.start_task("tags", "Saving changes", "Writing them into the files…",
                                 "Saving cannot be stopped part-way")
        worker.start()

    def _on_tag_written(self, track_id: int, problem: str):
        track = library.load_track(self.conn, track_id)
        ART_CACHE.forget(track and track.get("location"))
        self._after_edit(track_id)

    def _on_tags_done(self, written: int, problems: list):
        self._tag_worker = None
        self._task_finished("tags", f"Saved changes into {written:,} file"
                                   f"{'s' if written != 1 else ''}.")
        self._refresh_artwork()
        self._update_summary()
        if problems and getattr(self, "_tag_run_quiet", False):
            for problem in problems:                # (each in the recent messages, ↑)
                log.warning("tags not written: %s", problem)
                self.activity.remember(f"Not updated with earlier edits: {problem}")
            self.statusBar().showMessage(
                f"“{problems[0].split(': ', 1)[0]}” still cannot be updated with your earlier "
                f"edits: {problems[0].split(': ', 1)[-1]}." if len(problems) == 1 else
                f"{len(problems):,} files still cannot be updated with your earlier edits. "
                "The recent messages (↑) list them.", 8000)
        elif problems and getattr(self, "_closing_with_tags", False):
            log.info("closing: %d file(s) not updated yet; tried again next start", len(problems))
        elif problems:
            QMessageBox.warning(
                self, "LuxTunes",
                "The changes were saved in your library, but some files couldn't be "
                "updated (LuxTunes tries again next time it starts):\n\n"
                + "\n".join(problems[:20]) + ("\n…" if len(problems) > 20 else ""))
        self._start_tag_writes()                 # anything saved meanwhile

    def _apply_info(self, track_id: int, fields: dict, rating, artworks=UNCHANGED) -> str | None:
        """Save one song's Get Info changes, then write them into its file.
        Returns None, or why the file couldn't be updated (the edit stays
        pending and is retried later). Raises ValueError for a bad value."""
        if isinstance(track_id, str):               # an item on the Home Library
            return self._apply_home_info(track_id, fields, rating, artworks)
        if fields:
            library.update_track_fields(self.conn, track_id, fields)
            self._kind_changed |= "media_kind" in fields
        if rating is not None:
            library.set_rating(self.conn, track_id, rating)
        error = self._update_file(track_id, artworks)
        self._after_edit(track_id)
        self._info_changed = True
        return error

    def _update_file(self, track_id: int, artworks=UNCHANGED,
                     from_home: bool = False) -> str | None:
        """After an edit: write the changes into the file's tags, then (with
        "Keep LuxTunes Media folder organized" on) move/rename the file to
        match. Returns None, or what went wrong. The playing song's file waits
        until it stops playing (see _start_tag_writes). from_home: the change
        came from the Home Library (a new artwork is then not sent back)."""
        if artworks is not UNCHANGED and not from_home:
            from luxtunes.core import home_library
            home_library.edited(self.conn, track_id, {home_library.ARTWORK})
        if track_id in self.player.busy_track_ids():
            self._deferred_tag_jobs.append((track_id, artworks))
            return None
        error = tag_sync.write_pending(self.conn, track_id, artworks)
        if error:
            error = f"{error} (LuxTunes will try writing the tags again next time it starts)"
        elif artworks is not UNCHANGED:
            library.set_artwork_count(self.conn, track_id, len(artworks))
            track = library.load_track(self.conn, track_id)
            ART_CACHE.forget(track and track.get("location"))
        move_error = organize.organize_track(self.conn, track_id)
        if move_error:
            move_error = f"could not move it to its new folder ({move_error})"
        return "; ".join(e for e in (error, move_error) if e) or None

    # ---- Get Track Info Online… (right-click) ------------------------------------

    def _get_album_artwork(self, tracks: list[dict] | None = None):
        """Get Album Artwork…: covers from the Cover Art Archive for the songs
        that have none (the selected songs, or with none selected, every song
        in the library), shown for you to tick before anything is saved."""
        if tracks is None:
            tracks = [t for t in self._info_targets()[0] if t]
            if not tracks:
                tracks = [t for t in library.load_tracks(self.conn)
                          if (t.get("media_kind") or "music") == "music"]
        missing = [t for t in tracks if t and not t.get("artwork_count")]
        if not missing:
            QMessageBox.information(self, "Get Album Artwork",
                                    "These songs already have artwork." if len(tracks) > 1
                                    else "This song already has artwork.")
            return
        self._get_track_info_online(tracks, artwork_only=True)

    def _get_track_info_online(self, tracks: list[dict], artwork_only: bool = False):
        """Look the selected songs up on MusicBrainz (after you say yes), then
        show every suggested change for you to tick before anything is saved.
        artwork_only: Get Album Artwork… (missing covers only)."""
        tracks = [{k: v for k, v in t.items() if not k.startswith("_")} for t in tracks if t]
        if not tracks or self._song_lookup is not None:
            return
        from luxtunes.core import musicbrainz
        albums, loose = musicbrainz.group_by_album(tracks)
        if artwork_only:
            lookups = sum(1 for songs in albums.values()
                          if any(not s.get("artwork_count") for s in songs))
            if not lookups:
                QMessageBox.information(self, "Get Album Artwork",
                                        "Covers are found by album name. The songs without "
                                        "artwork have no album name.")
                return
        else:
            lookups = len(albums) + len(loose)
        count = len(tracks)
        title = "Get Album Artwork" if artwork_only else "Get Track Info Online"
        what = (f"{lookups:,} album{'s' if lookups != 1 else ''}" if artwork_only else
                '“' + tracks[0].get('name', '') + '”' if count == 1 else f'{count:,} songs')
        approved = self._approve_internet(
            title,
            f"Look up {what} on the internet?",
            ("LuxTunes will send the album names and artists to MusicBrainz, a free online "
             "music database, and download covers for albums that have songs without artwork "
             "from the Cover Art Archive. You will see every cover before anything is saved."
             if artwork_only else
             "LuxTunes will send the song names, artists, and album names to MusicBrainz, a free "
             "online music database, and download suggested corrections, plus missing album "
             "covers from the Cover Art Archive. You will see every change before anything is "
             "saved.")
            + (f"\n\nThis takes about {max(1, lookups * 2 // 60)} minute(s): MusicBrainz allows "
               "about one question a second." if lookups > 20 else ""),
            "Look Up Online", feature="track_info")
        if not approved:
            return
        from luxtunes.ui.cd_worker import SongLookupWorker
        worker = SongLookupWorker(tracks, approved=True, parent=self, artwork_only=artwork_only)
        self._song_lookup = worker
        progress = QProgressDialog("Looking up…", "Stop", 0, lookups, self)
        progress.setWindowTitle(title)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.canceled.connect(worker.stop)

        def on_progress(done, total, text):
            progress.setMaximum(max(total, 1))
            progress.setValue(min(done, total))
            _set_progress_text(progress, text + "…" if text != "Done" else text)

        def on_done(result):
            progress.close()
            self._review_track_info(result, title)

        def on_failed(message):
            progress.close()
            QMessageBox.warning(self, title, f"The lookup did not work:\n\n{message}")

        def on_finished():
            self._song_lookup = None
            worker.deleteLater()

        worker.progress.connect(on_progress)
        worker.done.connect(on_done)
        worker.failed.connect(on_failed)
        worker.finished.connect(on_finished)
        worker.start()

    def _songs_with_lyrics(self, tracks: list[dict]) -> set[int]:
        """The songs that already have lyrics, in the library or in their files."""
        from luxtunes.core.tags import TagError, read_details
        have = set()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for track in tracks:
                words = track.get("lyrics") or ""
                if not words.strip():
                    path = find_file(track.get("location"))
                    try:
                        words = (read_details(path).get("lyrics") or "") if path else ""
                    except (TagError, OSError):
                        words = ""
                if words.strip():
                    have.add(track["id"])
        finally:
            QApplication.restoreOverrideCursor()
        return have

    def _ask_replace_lyrics(self, tracks: list[dict], have: set[int]) -> str:
        """Some of the songs already have lyrics: always asked, even when
        looking up lyrics goes ahead without asking. "replace", "skip" (look
        up only the songs without lyrics), or "" (Cancel)."""
        count = len(have)
        if len(tracks) == 1:
            text = f"“{tracks[0].get('name') or 'This song'}” already has lyrics."
        elif count == 1:
            text = "One of the selected songs already has lyrics."
        else:
            text = f"{count:,} of the selected songs already have lyrics."
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Get Lyrics Online")
        box.setText(text)
        box.setInformativeText(
            "Do you want to look up lyrics for "
            + ("it" if count == 1 else "them")
            + " too, and replace the lyrics "
            + ("it has" if count == 1 else "they have")
            + "? The new lyrics are saved in the library and in the song files. Songs "
            "LRCLIB has no lyrics for keep the ones they have.")
        replace = box.addButton("Replace Lyrics", QMessageBox.ButtonRole.AcceptRole)
        skip = None
        if count < len(tracks):
            skip = box.addButton("Skip Those Songs", QMessageBox.ButtonRole.ActionRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(skip or cancel)
        box.exec()
        clicked = box.clickedButton()
        return "replace" if clicked is replace else "skip" if skip is not None and clicked is skip \
            else ""

    def _get_lyrics_online(self, tracks: list[dict]):
        """Right-click → Get Lyrics Online…: lyrics from LRCLIB (after you say yes)
        for songs that have none, plus timed lyrics for highlighting the line
        being sung in the Pop-Out Player. Songs that already have lyrics are
        always asked about first: replace them, or skip those songs."""
        tracks = [{k: v for k, v in t.items() if not k.startswith("_")} for t in tracks if t]
        if not tracks or self._song_lookup is not None:
            return
        replacing: set[int] = set()
        have = self._songs_with_lyrics(tracks)
        if have:
            choice = self._ask_replace_lyrics(tracks, have)
            if not choice:
                return
            if choice == "skip":
                tracks = [t for t in tracks if t["id"] not in have]
            else:
                replacing = have
        count = len(tracks)
        approved = self._approve_internet(
            "Get Lyrics Online",
            f"Look up lyrics for {'“' + tracks[0].get('name', '') + '”' if count == 1 else f'{count:,} songs'} "
            "on the internet?",
            "LuxTunes will send the song names, artists, albums, and lengths to LRCLIB, a free "
            "online lyrics library, and download the lyrics it has. Where LRCLIB knows when "
            "each line is sung, the Pop-Out Player highlights it as the song plays.",
            "Look Up Lyrics", feature="lyrics")
        if not approved:
            return
        from luxtunes.ui.cd_worker import LyricsLookupWorker
        worker = LyricsLookupWorker(tracks, approved=True, parent=self)
        self._song_lookup = worker
        progress = QProgressDialog("Looking up lyrics…", "Stop", 0, count, self)
        progress.setWindowTitle("Get Lyrics Online")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.canceled.connect(worker.stop)

        def on_progress(done, total, name):
            progress.setMaximum(max(total, 1))
            progress.setValue(min(done, total))
            _set_progress_text(progress, f"“{name}”…" if name != "Done" else name)

        def on_done(result, existing):
            progress.close()
            # Lyrics you chose to replace count as none (kept where none are found).
            existing = {k: ("" if k in replacing else v) for k, v in existing.items()}
            self._save_found_lyrics(result, existing)

        def on_failed(message):
            progress.close()
            QMessageBox.warning(self, "Get Lyrics Online", f"The lookup didn't work:\n\n{message}")

        def on_finished():
            self._song_lookup = None
            worker.deleteLater()

        worker.progress.connect(on_progress)
        worker.done.connect(on_done)
        worker.failed.connect(on_failed)
        worker.finished.connect(on_finished)
        worker.start()

    def _save_found_lyrics(self, result, existing: dict):
        """Lyrics into the library (and, in the background, the files); timed
        lyrics into the library only."""
        from luxtunes.core import lyrics_online
        added = timed = 0
        for track_id, found in result.found.items():
            if isinstance(track_id, str):           # an item on the Home Library
                item = self._home_lookup.get(track_id)
                changes = lyrics_online.to_save(item, existing.get(track_id, ""), found) \
                    if item is not None else {}
                if changes:
                    self._apply_home_info(track_id, changes, None, UNCHANGED)
                    added += "lyrics" in changes
                    timed += "synced_lyrics" in changes
                continue
            track = library.load_track(self.conn, track_id)
            if track is None:
                continue
            changes = lyrics_online.to_save(track, existing.get(track_id, ""), found)
            if "lyrics" in changes:
                library.update_track_fields(self.conn, track_id, {"lyrics": changes["lyrics"]})
                self._tag_jobs.append((track_id, UNCHANGED))
                added += 1
            if "synced_lyrics" in changes:
                library.set_synced_lyrics(self.conn, track_id, changes["synced_lyrics"])
                timed += 1
            if changes:
                self.model.update_track(track_id, changes)
                current = self.player.current
                if current is not None and current.get("id") == track_id:
                    current.update(changes)
                    if self._art_window is not None:
                        self._art_window.set_lyrics(self._lyrics_for(current),
                                                    current.get("synced_lyrics"))
        self._start_tag_writes()
        looked = len(result.found) + len(result.not_found)
        parts = [f"Lyrics were added to {added:,} song{'s' if added != 1 else ''}."]
        if timed:
            parts.append(f"{timed:,} can highlight the line being sung in the Pop-Out Player.")
        missing = len(result.not_found)
        if missing:
            parts.append(f"LRCLIB has no lyrics for {missing:,} of the {looked:,} songs.")
        if result.stopped:
            parts.append("The lookup was stopped before the end.")
        if result.problems:
            parts.append("\n" + "\n".join(dict.fromkeys(result.problems[:5])))
        QMessageBox.information(self, "Get Lyrics Online", " ".join(parts))

    def _review_track_info(self, result, title: str = "Get Track Info Online"):
        from luxtunes.ui.track_info_dialog import TrackInfoDialog
        if not result.albums:
            # A lookup that failed isn't "nothing new": say which ones didn't work.
            nothing = ("No covers were found for these albums." if title == "Get Album Artwork"
                       else "MusicBrainz had nothing new for these songs.")
            text = ("Some of these songs could not be looked up:" if result.problems
                    else nothing)
            if result.problems:
                text += "\n\n" + "\n".join(result.problems[:5])
            QMessageBox.information(self, title, text)
            return
        dialog = TrackInfoDialog(result, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        fields, artwork = dialog.chosen()
        problems = []
        changed = sorted(set(fields) | set(artwork))
        for track_id in changed:
            try:
                error = self._apply_info(track_id, fields.get(track_id, {}), None,
                                         [artwork[track_id]] if track_id in artwork else UNCHANGED)
            except ValueError as bad:
                error = str(bad)
            if error:
                track = library.load_track(self.conn, track_id) or {}
                problems.append(f"{track.get('name', track_id)}: {error}")
        self._refresh_artwork()
        self.statusBar().showMessage(f"Updated {len(changed)} song{'s' if len(changed) != 1 else ''}.",
                                     6000)
        if problems:
            QMessageBox.warning(self, title,
                                "Some files could not be updated:\n\n" + "\n".join(problems[:20]))

    # ---- Preferences and Organize Library ---------------------------------------

    def _show_preferences(self):
        dialog = PreferencesDialog(self.conn, self, self.settings)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        self.home_sharing.update_listening()         # (pairing happens in the dialog)
        self._refresh_home_tab()
        if accepted:
            self._apply_appearance()
            self.tv_streaming.update_listening()
            self.organize_action.setEnabled(organize.is_enabled(self.conn))
            new_folder = str(organize.media_folder(self.conn))
            if os.path.normpath(new_folder) != os.path.normpath(dialog.old_folder):
                self._relocate_media_folder(dialog.old_folder, new_folder)

    def _relocate_media_folder(self, old: str, new: str):
        """The media folder moved: songs in the old folder point to the new one
        (those whose files are there)."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = organize.relocate_media_folder(self.conn, old, new)
        finally:
            QApplication.restoreOverrideCursor()
        if not result.updated:
            return          # nothing was moved there: another folder, not the same one moved
        if result.updated:
            self.reload_library()
            self.player.update_locations(dict(self.conn.execute("SELECT id, location FROM tracks")))
        lines = []
        if result.updated:
            lines.append(f"{result.updated:,} songs now play from “{new}”.")
        if result.not_found:
            lines.append(f"{result.not_found:,} songs from “{old}” were not found in the new "
                         "folder, so they still point to the old one. Copy them over and choose "
                         "the folder again, or use File → Display Missing to find them.")
        QMessageBox.information(self, "LuxTunes Media Folder", "\n\n".join(lines))

    def _apply_appearance(self):
        """Preferences → General: text sizes, icons, checkboxes, Grid color,
        which sources show, and the library's name in the title bar."""
        look = appearance(self.settings)
        self._apply_colors(look["grid_dark"])
        base = QApplication.font()
        bigger = 2 if look["source_text"] == "large" else 0
        font = QFont(base)
        font.setPointSizeF(base.pointSizeF() + bigger)
        self.sidebar.setFont(font)
        self.sidebar.setIconSize(QSize(16 + bigger * 2, 16 + bigger * 2))
        self.sidebar.show_icons = look["show_source_icons"]
        large_list = look["list_text"] == "large"
        font = QFont(base)
        font.setPointSizeF(base.pointSizeF() + (2 if large_list else 0))
        self.table.setFont(font)
        album_view.ROW_HEIGHT = 23 if large_list else 19
        self.table.verticalHeader().setDefaultSectionSize(album_view.ROW_HEIGHT)
        self.table.setColumnHidden(ENABLED_COLUMN, not look["show_list_checkboxes"])
        formatting.set_group_compilations(look["group_compilations"])
        if self._table_layout == "album":
            self.table.refresh_album_layout()
        for part in [self.grid, *self.grid.findChildren(QWidget)]:   # repaint in the new colors
            part.update()
        self._refresh_view_icons()
        self.setWindowTitle(f"LuxTunes — {library.library_name(self.conn)}")
        self._apply_playback_prefs(look)
        self.reload_library()

    def _apply_playback_prefs(self, look: dict):
        """Preferences → Playback: crossfade (otherwise gapless), Sound Check."""
        self.player.crossfade_seconds = look["crossfade_seconds"] if look["crossfade"] else 0
        self.player.sound_check = look["sound_check"]
        self.player.apply_volume()
        if getattr(self, "_mini_player", None) is not None:
            self._mini_player.set_on_top(look["mini_on_top"])
        if getattr(self, "_art_window", None) is not None:
            self._art_window.set_follow(look["follow_lyrics"])
        if look["sound_check"]:
            QTimer.singleShot(3000, self._measure_loudness)   # after the window is up
        self.player.skip_sponsors = look["skip_sponsors"]
        self.player.forget_segments()
        if look["skip_sponsors"]:              # (episodes not looked through yet)
            QTimer.singleShot(5000, self._find_sponsor_segments)
        elif self._skip_worker is not None:    # turned off: stop looking (what is found stays)
            self.activity.set_stopping("skips", "Stopping…")
            self._skip_worker.stop()

    def _find_sponsor_segments(self):
        """Skip sponsored podcast segments: look through new episodes, in the
        background (core/podcast_skips.py)."""
        from luxtunes.core import podcast_skips
        if self._skip_worker is not None or self._closing \
                or not appearance(self.settings)["skip_sponsors"]:
            return
        if not podcast_skips.needs_work(self.conn):
            return
        db_path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        if not db_path:
            return
        from luxtunes.ui.skip_worker import SkipWorker
        worker = SkipWorker(db_path, self)
        self._skip_worker = worker
        worker.progress.connect(lambda done, total, stage: self.activity.update_count(
            "skips", "Reading episodes" if stage == "read" else "Comparing episodes",
            done, total))
        worker.done.connect(self._on_sponsor_segments_found)
        worker.finished.connect(worker.deleteLater)
        self.activity.start_task("skips", "Analyzing podcast sponsor segments", "Starting…",
                                 "Stop (carries on next time)")
        worker.start()

    def _on_sponsor_segments_found(self, count: int, stopped: bool):
        self._skip_worker = None
        self.player.forget_segments()
        if stopped and not appearance(self.settings)["skip_sponsors"]:
            self._task_finished("skips", "Stopped looking for sponsor segments.")
        elif stopped:
            self._task_finished("skips", "Stopped looking for sponsor segments; it carries on "
                                "next time.")
        else:
            self._task_finished("skips", f"Podcast sponsor segments: {count:,} found.")

    def _on_segment_skipped(self, track: dict, start: int, end: int):
        self.statusBar().showMessage(
            f"Skipped a sponsor segment ({formatting.format_duration(end - start)}).", 5000)

    def _measure_loudness(self):
        """Sound Check: give songs without a loudness correction one, in the background."""
        if self._loudness_worker is not None or not appearance(self.settings)["sound_check"]:
            return
        missing = self.conn.execute(
            "SELECT COUNT(*) FROM tracks WHERE loudness IS NULL AND "
            "media_kind IN ('music', 'podcast', 'audiobook')").fetchone()[0]
        if not missing:
            return
        from luxtunes.ui.loudness_worker import LoudnessWorker
        db_path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        if not db_path:
            return
        worker = LoudnessWorker(db_path, self)
        self._loudness_worker = worker
        worker.progress.connect(lambda done, total, name: self.activity.update_count(
            "loudness", f"“{name}”", done, total))
        worker.measured.connect(self._on_loudness_measured)
        worker.done.connect(self._on_loudness_done)
        worker.finished.connect(worker.deleteLater)
        self.activity.start_task("loudness", "Sound Check", "Checking song volumes…",
                                 "Stop (carries on next time)")
        worker.start()

    def _read_old_comments(self):
        """Songs with no comment in the library get their file's (of any kind),
        once, in the background (comments_worker)."""
        from luxtunes.ui import comments_worker
        if self._comments_worker is not None or not comments_worker.needed(self.conn):
            return
        db_path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        if not db_path:
            return
        worker = comments_worker.CommentsWorker(db_path, self)
        self._comments_worker = worker
        worker.found.connect(lambda track_id, comment: self.model.update_track(
            track_id, {"comments": comment}))
        worker.finished.connect(self._on_old_comments_read)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_old_comments_read(self):
        self._comments_worker = None

    def _on_loudness_measured(self, track_id: int, gain: float):
        self.model.update_track(track_id, {"loudness": gain})
        self.player.refresh_track(track_id, {"loudness": gain})
        current = self.player.current
        if current is not None and current.get("id") == track_id:
            self.player.apply_volume()

    def _on_loudness_done(self, count: int, stopped: bool, no_ffmpeg: bool):
        self._loudness_worker = None
        if stopped:
            message = f"Sound Check paused after {count:,} songs; it carries on next time."
        else:
            message = f"Sound Check is ready ({count:,} songs checked)."
        self._task_finished("loudness", message)
        if no_ffmpeg:
            QMessageBox.information(
                self, "Sound Check",
                "Some songs have no volume information in their tags, and measuring them "
                "needs FFmpeg, which is not installed. Install it with:\n\n"
                "    sudo apt install ffmpeg\n\nSound Check carries on with them next time.")

    def _restore_backup(self):
        """File → Library → Restore from Backup…: pick one of the weekly backups
        (the chooser opens in the Backups folder) and put it back. The library as
        it is now is kept beside the backups first."""
        self._replace_library(importing=False)

    def _import_luxtunes_library(self):
        """File → Library → Import LuxTunes Library…: a library.db from another
        computer (Windows or Linux) replaces this one, as a backup would; then
        LuxTunes asks where that library's LuxTunes Media folder is here."""
        self._replace_library(importing=True)

    def _replace_library(self, importing: bool):
        from luxtunes.core import backup
        title = "Import LuxTunes Library" if importing else "Restore from Backup"
        busy = [what for what, worker in (("a sync", self._sync_worker),
                                          ("adding files", self._add_worker),
                                          ("Sound Check", self._loudness_worker)) if worker]
        if busy:
            QMessageBox.information(self, title,
                                    f"Wait until {busy[0]} has finished, then try again.")
            return
        folder = backup.folder_for(self.conn)
        if folder is None:
            return
        folder.mkdir(parents=True, exist_ok=True)
        path, _ = QFileDialog.getOpenFileName(self, title, str(Path.home() if importing else folder),
                                              "LuxTunes libraries (*.db)")
        if not path:
            return
        try:
            songs = backup.check(Path(path))
        except backup.RestoreError as error:
            QMessageBox.warning(self, title, str(error))
            return
        if Path(path).resolve() == backup.library_path(self.conn).resolve():
            return                                   # that's the library itself
        if importing:
            question = (f"Replace your library with “{Path(path).name}” ({songs:,} items)?\n\n"
                        "Its songs, playlists, ratings, and play counts replace the ones here. "
                        "Your library as it is now is kept in the Backups folder first, so you "
                        "can go back to it with Restore from Backup.")
        else:
            question = (f"Replace your library with “{Path(path).name}” ({songs:,} items)?\n\n"
                        "Ratings, play counts, playlists, and edits made since that backup will "
                        "be replaced by the backup's. Your library as it is now is kept in the "
                        "Backups folder first, so you can go back to it the same way.")
        answer = QMessageBox.warning(
            self, title, question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.player.stop()
        self.player.up_next = []
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._song_clipboard = None
        try:
            kept = backup.restore(self.conn, Path(path))
        except (backup.RestoreError, sqlite3.Error, OSError) as error:
            QMessageBox.warning(self, title, f"The library could not be replaced: {error}. "
                                "Your library was not changed.")
            return
        self.eq_settings.copy_from(equalizer.load(self.conn))
        self._refresh_eq_icon()
        if self._eq_window is not None:
            self._eq_window.refresh()
        self._current_source = SOURCE_MUSIC
        self.reload_library()
        self.show_source(SOURCE_MUSIC)
        self.statusBar().showMessage(
            f"{'Imported' if importing else 'Restored from'} “{Path(path).name}”. Your library "
            f"before that is kept as “{kept.name}”.", 12000)
        self._offer_move_library()

    def _offer_move_library(self):
        """A library from another computer (organize.media_folder_elsewhere): ask
        where its LuxTunes Media folder is now, and point every song there."""
        old = organize.media_folder_elsewhere(self.conn)
        if old is None or getattr(self, "_asking_move", False):
            return
        self._asking_move = True
        try:
            box = QMessageBox(QMessageBox.Icon.Question, "Library from Another Computer",
                              f"This library's songs are in “{old}”, which is not on this "
                              "computer.", parent=self)
            box.setInformativeText(
                "If you copied that LuxTunes Media folder to this computer, choose where it is "
                "now. LuxTunes then plays every song from there, and adds new songs there.")
            choose = box.addButton("Choose Folder…", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Not Now", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is not choose:
                return
            guess = os.path.expanduser(organize.DEFAULT_MEDIA_FOLDER)
            folder = QFileDialog.getExistingDirectory(
                self, "Choose the LuxTunes Media Folder",
                guess if os.path.isdir(guess) else str(Path.home()))
            if not folder:
                return
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                result = organize.move_library_here(self.conn, folder)
                if not result.updated:
                    organize.set_media_folder(self.conn, old)      # not that folder: as it was
            finally:
                QApplication.restoreOverrideCursor()
        finally:
            self._asking_move = False
        if not result.updated:
            QMessageBox.warning(
                self, "Library from Another Computer",
                f"None of this library's songs are in “{folder}”. Choose the folder named "
                "LuxTunes Media (the one that holds the Music folder).")
            return
        self.reload_library()
        self.player.update_locations(dict(self.conn.execute("SELECT id, location FROM tracks")))
        message = f"{result.updated:,} songs now play from “{folder}”."
        if result.not_found:
            message += (f"\n\n{result.not_found:,} songs were not found there. To see them, "
                        "choose File → Display Missing.")
        QMessageBox.information(self, "Library from Another Computer", message)

    def _organize_library(self):
        """File → Library → Organize Library…: put every file in the LuxTunes
        Media folder where "Keep … organized" would have put it."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            plan = organize.plan_library(self.conn)
        finally:
            QApplication.restoreOverrideCursor()
        if not plan:
            QMessageBox.information(self, "Organize Library",
                                    "Your LuxTunes Media folder is already organized.")
            return
        root = organize.media_folder(self.conn)
        box = QMessageBox(self)
        box.setWindowTitle("Organize Library")
        box.setIcon(QMessageBox.Icon.Question)
        count = len(plan)
        box.setText(f"{count:,} file{'s' if count != 1 else ''} in your LuxTunes Media folder "
                    f"{'are' if count != 1 else 'is'} not where LuxTunes would put "
                    f"{'them' if count != 1 else 'it'}. Rename and move "
                    f"{'them' if count != 1 else 'it'} into "
                    "the right artist and album folders?")
        box.setInformativeText("Click Show Details to see every change.")
        details = [f"{os.path.relpath(m.source, root)}\n    → {os.path.relpath(m.target, root)}"
                   for m in plan[:1000]]
        if count > 1000:
            details.append(f"… and {count - 1000:,} more")
        box.setDetailedText("\n".join(details))
        go = box.addButton("Organize", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(go)
        box.exec()
        if box.clickedButton() is not go:
            return

        progress = QProgressDialog("Organizing files…", "Stop", 0, count, self)
        progress.setWindowTitle("Organize Library")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(300)

        def step(done, total):
            progress.setValue(done)
            QApplication.processEvents()
            return not progress.wasCanceled()

        moved, problems = organize.organize_library(self.conn, [m.track_id for m in plan], step)
        progress.setValue(count)
        for track_id in moved:
            self._after_edit(track_id)
        message = f"Moved {len(moved):,} file{'s' if len(moved) != 1 else ''}."
        if problems:
            message += f" {len(problems):,} could not be moved:\n\n" + "\n".join(problems[:20])
        QMessageBox.information(self, "Organize Library", message)

    def _write_pending_tags(self):
        """Edits whose files couldn't be written last time (or were still being
        written when LuxTunes closed): try again, in the background."""
        pending = library.tracks_with_pending_tags(self.conn)
        if pending:
            self._quiet_tag_ids.update(pending)     # retries: a note, not a warning
            self._tag_jobs.extend((track_id, UNCHANGED) for track_id in pending)
            self._start_tag_writes()

    def _on_bookmark(self, track: dict, position: int):
        if track.get("_home_item"):
            return
        library.save_bookmark(self.conn, track["id"], position)
        self.model.update_track(track["id"], {"bookmark_time": position})

    # ---- Playlist right-click menu ----------------------------------------------

    def _playlist_by_id(self, playlist_id: int) -> dict | None:
        return next((p for p in library.load_playlists(self.conn) if p["id"] == playlist_id), None)

    def _show_sidebar_menu(self, source, global_pos):
        menu = QMenu(self)
        if self._fill_source_menu(menu, source):
            menu.exec(global_pos)

    def _fill_source_menu(self, menu: QMenu, source) -> bool:
        """What can be done with a screen: right-clicking a playlist, or ⋯ in
        the header (Up Next, Radio Mix, a device). False if there's nothing."""
        if source == SOURCE_UP_NEXT:
            clear = menu.addAction("Clear Up Next", lambda: self.player.remove_from_up_next(
                list(range(len(self.player.up_next)))))
            clear.setEnabled(bool(self.player.up_next))
        elif source == SOURCE_RADIO:
            current = radio.current(self.conn)
            saved = current is not None and radio.current_mix(self.conn) is not None
            menu.addAction("Saved" if saved else "Save Mix", self._save_radio).setEnabled(
                current is not None and not saved)
            menu.addAction("Refresh", lambda: self._refresh_radio()).setEnabled(
                current is not None)
            menu.addAction("Radio Mix Likes && Dislikes", self._show_radio_likes)
        elif source[0] == "radio_mix":
            menu.addAction("Rename…", lambda: self.sidebar.rename_source(source))
            menu.addAction("Delete", lambda: self._delete_source(source))
        elif source[0] == "device" and source[1].startswith(NETWORK_PREFIX):
            return False                        # (nothing to do from a menu)
        elif source[0] == "device" and source[1].startswith("cd:"):
            key = source[1]
            busy = self._import_key == key
            importing = menu.addAction("Stop Importing" if busy else "Import CD",
                                       lambda: (self._stop_import() if busy else self._start_import(key)))
            importing.setEnabled(busy or self._import_worker is None)
            names = menu.addAction("Get Track Names",
                                   lambda: self._offer_cd_lookup(key, then_continue=False))
            names.setEnabled(not busy and key not in self._lookups)
            menu.addSeparator()
            eject = menu.addAction("Eject", lambda: self._eject_device(key))
            eject.setEnabled(not busy)
        elif source[0] == "device":
            syncing = self._sync_worker is not None
            sync = menu.addAction("Sync", lambda: self._sync_source(source))
            sync.setEnabled(not (syncing and self._sync_ipod.key == source[1]))
            if source[1] in self._ipods:
                adding = menu.addAction("Add Songs to Library…",
                                        lambda: self._check_ipod_songs(self._ipods.get(source[1]),
                                                                       asked=True))
                adding.setEnabled(self._ipod_import_key is None)
            menu.addAction("Rename…", lambda: self._rename_device(source))
            menu.addSeparator()
            eject = menu.addAction("Eject", lambda: self._eject_device(source[1]))
            eject.setEnabled(not (syncing and self._sync_ipod.key == source[1]))
        elif source[0] == "playlist":
            playlist = self._playlist_by_id(source[1])
            if playlist is None:
                self.reload_library()                  # deleted meanwhile (e.g. by a sync)
                return False
            if playlist["is_folder"]:                   # a folder: Rename… and Delete
                menu.addAction("Rename…", lambda: self.sidebar.rename_source(source))
                menu.addSeparator()
                menu.addAction("Delete", lambda: self._delete_source(source))
                return True
            menu.addAction("Open in New Window", lambda: self._open_playlist_window(playlist))
            if playlist["is_smart"]:
                menu.addAction("Edit Smart Playlist", lambda: self._edit_smart_playlist(playlist["id"]))
            menu.addSeparator()
            menu.addAction("Export…", lambda: self._export_playlist(playlist))
            from luxtunes.core import burn as burning
            burn = menu.addAction("Burn Playlist to Disc", lambda: self._burn_playlist(playlist))
            burn.setEnabled(burning.supported() and self._burn_worker is None)
            if not burning.supported():
                burn.setToolTip("Burning discs works on Linux only.")
            order = menu.addAction("Copy To Play Order", lambda: self._copy_to_play_order(playlist))
            # Only useful for the playlist on show, sorted by a column other than its own order.
            order.setEnabled(self._current_source == source and self.model.sorted_by_column)
            menu.addSeparator()
            menu.addAction("Duplicate", lambda: self._duplicate_playlist(playlist))
            menu.addAction("Delete", lambda: self._delete_source(source))
        else:
            return False
        return True

    # ======================================================================
    # Burn Playlist to Disc (Linux)
    # ======================================================================

    def _burn_playlist(self, playlist: dict):
        from luxtunes.core import burn
        from luxtunes.ui.burn_worker import BurnWorker
        title = "Burn Playlist to Disc"
        if self._burn_worker is not None:
            return
        missing = [name for name, found in (("cdrskin", burn.burner_path()),
                                            ("ffmpeg", convert.ffmpeg_path())) if not found]
        if missing:
            QMessageBox.warning(
                self, title,
                "Burning discs needs " + " and ".join(missing) + ", which "
                + ("is not" if len(missing) == 1 else "are not") + " installed.\n\n"
                "Install from a terminal with:\n    sudo apt install " + " ".join(missing))
            return
        drives = cd.drives()
        if not drives:
            QMessageBox.information(self, title, "No CD drive was found.")
            return
        device = drives[0]
        if self._import_key == f"cd:{device}":
            QMessageBox.information(self, title, "A CD is being imported. Wait for it to "
                                    "finish, then burn the playlist.")
            return
        tracks = library.load_tracks(self.conn, playlist_id=playlist["id"])
        plan = burn.plan(tracks)
        if not plan.tracks:
            QMessageBox.information(self, title, "This playlist has no songs that can be "
                                    "burned (unchecked songs, videos, and missing files "
                                    "are left out).")
            return

        def songs(n):
            return f"{n:,} song{'s' if n != 1 else ''}"
        minutes = max(1, round(plan.seconds / 60))
        text = (f"Burn “{playlist['name']}” to an audio CD?\n\n"
                f"{songs(len(plan.tracks))}, {minutes} minutes.")
        if plan.left_out:
            text += f" {songs(plan.left_out)} more do not fit on one CD and are left out."
        if plan.skipped:
            text += (f" {songs(plan.skipped)} cannot be burned (unchecked songs, videos, and "
                     "missing files).")
        text += "\n\nPut a blank CD-R in the drive first."
        box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=self)
        go = box.addButton("Burn", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(go)
        box.exec()
        if box.clickedButton() is not go:
            return
        worker = BurnWorker(plan.tracks, plan.seconds, burn.burner_path(), device, self)
        self._burn_worker, self._burn_device = worker, device
        name = playlist["name"]
        worker.preparing.connect(lambda done, total, song: self.activity.update_count(
            "burn", f"Preparing “{song}”", done, total))
        worker.writing.connect(lambda: self.activity.set_stopping("burn", "Writing the CD…"))
        worker.written.connect(lambda fraction: self._burn_progress(fraction))
        worker.done.connect(lambda problem, stopped: self._burn_done(name, problem, stopped))
        worker.finished.connect(worker.deleteLater)
        self.activity.start_task("burn", f"Burning “{name}”", "Preparing the songs…",
                                 "Stop burning")
        worker.start()

    def _burn_progress(self, fraction: float):
        task = self.activity.tasks.get("burn")
        if task is not None and not task["stoppable"]:          # writing
            self.activity.update_task("burn", None, f"Writing the CD… {fraction:.0%}", fraction)

    def _burn_done(self, name: str, problem: str, stopped: bool):
        self._burn_worker = self._burn_device = None
        if stopped:
            self.activity.finish_task("burn", "Burning stopped.")
        elif problem:
            self.activity.finish_task("burn", "The CD could not be burned.")
            QMessageBox.warning(self, "Burn Playlist to Disc", problem)
        else:
            self.activity.finish_task("burn", f"“{name}” is burned.", 10)

    def _open_playlist_window(self, playlist: dict):
        tracks = library.load_tracks(self.conn, playlist_id=playlist["id"])
        window = PlaylistWindow(playlist["name"], tracks,
                                self.table.horizontalHeader().saveState(), self)
        window.play_requested.connect(lambda t, r, pid=playlist["id"]: self._play_from_window(pid, t, r))
        window.destroyed.connect(lambda *_: self._playlist_windows.remove(window)
                                 if window in self._playlist_windows else None)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._playlist_windows.append(window)
        window.show()

    def _play_from_window(self, playlist_id: int, tracks: list, row: int):
        self._playing_source = ("playlist", playlist_id)
        self._play_follows_search = False
        self.player.play_queue(tracks, row)

    def _duplicate_playlist(self, playlist: dict):
        library.duplicate_playlist(self.conn, playlist["id"])
        self.reload_library()

    def _delete_source(self, source):
        """Delete a playlist or a saved Radio Mix (Delete key or right-click),
        after asking."""
        if source[0] == "radio_mix":
            mix = radio.load_mix(self.conn, source[1])
            if mix is None:
                return
            shown = radio.shown_name(mix["name"])
            answer = QMessageBox.question(
                self, "LuxTunes", f"Are you sure you want to delete the Radio Mix “{shown}”?"
                "\n\nThe songs stay in your library.")
            if answer != QMessageBox.StandardButton.Yes:
                return
            radio.delete_mix(self.conn, mix["id"])
            self.reload_library()
            if self._current_source == SOURCE_RADIO:
                self.show_source(SOURCE_RADIO)       # (Saved becomes Save Mix again)
            return
        if source[0] != "playlist":
            return
        playlist = self._playlist_by_id(source[1])
        if playlist is None:
            return
        folder = bool(playlist["is_folder"])
        if self.settings.value("confirm_delete_playlist", True, type=bool):
            box = QMessageBox(self)
            box.setWindowTitle("LuxTunes")
            box.setIcon(QMessageBox.Icon.Question)
            kind = "folder" if folder else "playlist"
            box.setText(f"Are you sure you want to delete the {kind} “{playlist['name']}”?")
            box.setInformativeText("The playlists in it are kept, and move out of the folder."
                                   if folder else "The songs stay in your library.")
            dont_ask = QCheckBox("Do not ask me again")
            box.setCheckBox(dont_ask)
            delete = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(delete)
            box.exec()
            if box.clickedButton() is not delete:
                return
            if dont_ask.isChecked():
                self.settings.setValue("confirm_delete_playlist", False)
        library.delete_playlist(self.conn, playlist["id"])
        if self._playing_source == source:
            self._playing_source = None        # keeps playing; Ctrl+L goes to Music
        if self._current_source == source:
            self._current_source = SOURCE_MUSIC
        self.reload_library()

    # ---- Equalizer ---------------------------------------------------------------------

    def _update_position_widgets(self, position: int, duration: int):
        """The position slider and times under the playback buttons."""
        if self.seek_slider.isSliderDown():
            return
        self.seek_slider.setMaximum(max(0, duration))
        self.seek_slider.setValue(position)
        self.seek_slider.set_marks(self.player.segments())
        self.elapsed_label.setText(formatting.format_duration(position))
        self.remaining_label.setText("-" + formatting.format_duration(max(0, duration - position)))

    def _activity_task_clicked(self, key: str):
        """A click on a sync or a CD import (top left): that device's screen."""
        if key == "sync" and self._sync_worker is not None:
            self._pick_library_tab(("device", self._sync_ipod.key))
        elif key == "import" and self._import_key is not None:
            self._pick_library_tab(("device", self._import_key))
        elif key == "device_add" and self._ipod_import_key is not None:
            self._pick_library_tab(("device", self._ipod_import_key))

    def _toggle_equalizer(self):
        """View > Show Equalizer (Ctrl+T); hides it when it's already showing."""
        if self._eq_window is not None and self._eq_window.isVisible():
            self._eq_window.hide()
        else:
            self._show_equalizer()

    def _show_equalizer(self):
        if self._eq_window is None:
            self._eq_window = EqualizerWindow(self.eq_settings, self)
            self._eq_window.changed.connect(self._equalizer_changed)
            self._eq_window.preset_renamed.connect(self._equalizer_preset_renamed)
            self._eq_window.preset_deleted.connect(lambda name: self._equalizer_preset_renamed(name, None))
        self._eq_window.show_song(self.player.current)
        self._eq_window.show()
        self._eq_window.raise_()
        self._eq_window.activateWindow()

    def _refresh_eq_icon(self):
        """The equalizer button: in the accent while the equalizer is on."""
        colors = theme.current
        self.equalizer_button.setIcon(line_icons.icon(
            "equalizer", colors["highlight"] if self.eq_settings.on else colors["text_dim"], 20))
        self.equalizer_button.setToolTip("Equalizer (on)" if self.eq_settings.on else "Equalizer")

    def _equalizer_changed(self):
        self._refresh_eq_icon()
        self.player.apply_equalizer()
        self._eq_save_timer.start()

    def _equalizer_preset_renamed(self, old: str, new: str | None):
        """Songs with this preset follow the rename (or lose the deleted preset)."""
        for track_id in library.rename_equalizer_preset(self.conn, old, new):
            self._after_edit(track_id)

    # ---- Pop-out artwork player ------------------------------------------------

    def _artwork_for(self, track: dict | None) -> bytes | None:
        path = find_file(track.get("location")) if track else None
        return artwork.read_embedded_artwork(path) if path else None

    def _lyrics_for(self, track: dict | None) -> str:
        """The song's lyrics: from the library, or else from the file's tags."""
        if not track:
            return ""
        if track.get("lyrics"):
            return track["lyrics"]
        path = find_file(track.get("location"))
        if not path:
            return ""
        try:
            from luxtunes.core.tags import read_details
            return read_details(path).get("lyrics") or ""
        except (TagError, OSError):
            return ""

    def _open_art_window(self):
        """Clicking the album art opens (or brings back) the pop-out player.
        It shows the playing song; if nothing is playing, the selected one."""
        if self._art_window is None:
            w = ArtworkWindow(self)
            w.set_follow(appearance(self.settings)["follow_lyrics"])
            w.play_clicked.connect(self._on_play_clicked)
            w.next_clicked.connect(self.player.next)
            w.previous_clicked.connect(self.player.previous)
            w.seek_requested.connect(self._seek)
            w.seek.sliderPressed.connect(self._seek_pressed)
            w.volume_changed.connect(self.volume.setValue)
            w.set_lyrics_shown(self.settings.value("popout_lyrics", False, type=bool))
            w.lyrics_toggled.connect(lambda shown: self.settings.setValue("popout_lyrics", shown))
            self._art_window = w
        w = self._art_window
        track = self.player.current or self.model.track_at(self.table.currentIndex().row())
        w.show_track(track, self._artwork_for(track))
        w.set_lyrics(self._lyrics_for(track), (track or {}).get("synced_lyrics"))
        w.set_volume(self.volume.value())
        w.set_playing(self.player.is_playing)
        if not w.isVisible():
            w.open_at_art_size()
        w.show()
        w.raise_()
        w.activateWindow()

    def _open_mini_player(self):
        """Controls > Mini Player: the main window is minimized and a small
        player takes its place; closing that brings the window back."""
        if self._mini_player is None:
            w = MiniPlayer()                 # its own window: it stays when this one is minimized
            w.play_clicked.connect(self._on_play_clicked)
            w.next_clicked.connect(self.player.next)
            w.previous_clicked.connect(self.player.previous)
            w.seek_requested.connect(self._seek)
            w.seek.sliderPressed.connect(self._seek_pressed)
            w.volume_changed.connect(self.volume.setValue)
            w.restore_requested.connect(self._close_mini_player)
            self._mini_player = w
        w = self._mini_player
        w.set_on_top(appearance(self.settings)["mini_on_top"])
        w.show_track(self.player.current)
        w.set_volume(self.volume.value())
        w.set_playing(self.player.is_playing)
        w.update_position(*self._mini_position())
        w.show()
        w.raise_()
        w.activateWindow()
        self._full_screen_before_mini = self.isFullScreen()
        self.showMinimized()

    def _mini_position(self) -> tuple[int, int]:
        player = self.player._player
        return (player.position(), player.duration()) if self.player.current else (0, 0)

    def _close_mini_player(self):
        """The mini player was closed (or ⤢): back to the window, filling the
        screen (full screen again if it was). Not showNormal(): that brings
        back the window's last "normal" size, e.g. snapped to half the screen."""
        w, self._mini_player = self._mini_player, None
        if w is not None:
            w.deleteLater()
        if getattr(self, "_full_screen_before_mini", False):
            self.showFullScreen()
        else:
            self.showMaximized()
        self.raise_()
        self.activateWindow()

    # ---- New / renamed playlists -----------------------------------------------

    # ---- Smart playlists ------------------------------------------------------------

    def _current_smart_id(self) -> int | None:
        source = self._current_source
        if source and source[0] == "playlist":
            playlist = self._playlist_by_id(source[1])
            if playlist and playlist["is_smart"] and not playlist["distinguished_kind"]:
                return playlist["id"]
        return None

    def _rule_playlists(self, exclude: int | None = None) -> list[tuple[str, str]]:
        """What a "Playlist is …" rule can name: (persistent id, name)."""
        return [(p["persistent_id"].upper(), p["name"]) for p in library.load_playlists(self.conn)
                if p["id"] != exclude and not p["is_master"] and p["persistent_id"]
                and p["distinguished_kind"] not in library.UNSUPPORTED_KINDS]

    def _new_smart_playlist(self):
        """File → New Smart Playlist…: the rules first, then its name."""
        from luxtunes.ui.smart_playlist_dialog import SmartPlaylistDialog
        dialog = SmartPlaylistDialog(smart.default_playlist(), "Smart Playlist",
                                     self._rule_playlists(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._show_playlists()
        playlist_id = smart.create(self.conn, None, dialog.playlist())
        self._current_source = ("playlist", playlist_id)
        self.reload_library()
        self.sidebar.rename_source(("playlist", playlist_id))

    def _edit_smart_playlist(self, playlist_id: int | None):
        from luxtunes.ui.smart_playlist_dialog import SmartPlaylistDialog
        if playlist_id is None:
            return
        current = smart.load(self.conn, playlist_id)
        playlist = self._playlist_by_id(playlist_id)
        if current is None or playlist is None:
            QMessageBox.warning(self, "Edit Smart Playlist", "This smart playlist's rules couldn't "
                                "be read, so it can't be edited.")
            return
        dialog = SmartPlaylistDialog(current, playlist["name"], self._rule_playlists(playlist_id), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        smart.save(self.conn, playlist_id, dialog.playlist())
        if self._current_source == ("playlist", playlist_id):
            self.show_source(self._current_source)

    def _export_playlist(self, playlist: dict):
        """Export…: the playlist as an M3U8/M3U playlist file or a tab-separated text file."""
        if playlist["is_smart"]:
            smart.refresh(self.conn, playlist["id"])
        path, chosen = QFileDialog.getSaveFileName(
            self, "Export Playlist", str(Path.home() / f"{playlist['name']}.m3u8"),
            "M3U8 playlist (*.m3u8);;M3U playlist (*.m3u);;Text file (*.txt)")
        if not path:
            return
        tracks = library.load_tracks(self.conn, playlist_id=playlist["id"])
        try:
            library.export_playlist(tracks, path, "txt" if chosen.startswith("Text") else
                                    "m3u" if chosen.startswith("M3U playlist") else "m3u8")
        except OSError as error:
            QMessageBox.warning(self, "Export", f"The playlist couldn't be saved:\n\n{error}")
            return
        self.statusBar().showMessage(f"Exported “{playlist['name']}” ({len(tracks)} songs).", 6000)

    def _copy_to_play_order(self, playlist: dict):
        """Make the list's current sort its own order (the "#" order)."""
        if self._current_source != ("playlist", playlist["id"]):
            return
        library.set_playlist_order(self.conn, playlist["id"],
                                   [t["id"] for t in self.model.all_in_view_order()])
        self.show_source(self._current_source)

    def _show_playlists(self):
        """New playlists and folders are named in the playlists column: it opens
        if it was hidden."""
        if self.left_panel.isHidden():
            self._set_sidebar_visible(True)

    def _new_playlist(self):
        """Make "untitled playlist" and start editing its name."""
        self._show_playlists()
        playlist_id = library.create_playlist(self.conn)
        self._current_source = ("playlist", playlist_id)
        self.reload_library()
        self.sidebar.rename_source(("playlist", playlist_id))

    def _on_mix_renamed(self, mix_id: int, typed: str):
        radio.rename_mix(self.conn, mix_id, typed)
        QTimer.singleShot(0, self._after_mix_renamed)

    def _after_mix_renamed(self):
        """Once the name editor has closed: the sidebar re-sorted, and the radio's
        name on screen if it is that mix."""
        self.reload_library()
        if self._current_source == SOURCE_RADIO:
            self.show_source(SOURCE_RADIO)

    def _on_playlist_renamed(self, playlist_id: int, name: str):
        library.rename_playlist(self.conn, playlist_id, name)
        # Rebuild the sidebar (to re-sort A-Z) once the name editor has closed.
        QTimer.singleShot(0, self.reload_library)

    # ---- Column header menu ----------------------------------------------------

    def _show_header_menu(self, pos):
        header = self.table.horizontalHeader()
        section = header.logicalIndexAt(pos)
        menu = QMenu(self)
        auto = menu.addAction("Auto Size Column", lambda: self._auto_size(section))
        auto.setEnabled(section >= 0 and section != ENABLED_COLUMN)
        menu.addAction("Auto Size All Columns", self._auto_size_all)
        menu.addSeparator()
        for i, column in sorted(enumerate(COLUMNS), key=lambda c: c[1].title.casefold()):
            if i in FIXED_COLUMNS or (column.key == "home" and not self.home_sync.linked()):
                continue
            action = menu.addAction(column.title)
            action.setCheckable(True)
            action.setChecked(not self.table.isColumnHidden(i))
            action.toggled.connect(lambda on, i=i: self._set_column_shown(i, on))
        menu.exec(header.mapToGlobal(pos))

    def _on_column_dropped_off(self, index: int):
        """A column header was dragged down into the songs: hide that column
        (like unchecking it in the header menu). Fixed columns just snap back."""
        if index not in FIXED_COLUMNS:
            self._set_column_shown(index, False)

    def _set_column_shown(self, index: int, shown: bool):
        self.table.setColumnHidden(index, not shown)
        if shown and self.table.columnWidth(index) < 20:
            self.table.setColumnWidth(index, COLUMNS[index].width)

    def _auto_size(self, index: int):
        if index >= 0 and index != ENABLED_COLUMN:
            self.table.resizeColumnToContents(index)

    def _auto_size_all(self):
        for i in range(len(COLUMNS)):
            if not self.table.isColumnHidden(i):
                self._auto_size(i)

    def _on_queue_changed(self):
        self.sidebar.set_queue_length(len(self.player.up_next))
        self.up_next_button.set_count(len(self.player.up_next))    # its badge
        self._refresh_up_next_tip()
        if self._current_source == SOURCE_UP_NEXT:
            self.show_source(SOURCE_UP_NEXT)

    # ======================================================================
    # Right-click menu on songs
    # ======================================================================

    def _selected_rows(self) -> list[int]:
        return sorted(i.row() for i in self.table.selectionModel().selectedRows())

    def _selected_tracks(self) -> list[dict]:
        return [self.model.track_at(r) for r in self._selected_rows()]

    def _current_playlist(self) -> dict | None:
        """The playlist being shown, if the current source is a playlist."""
        if not self._current_source or self._current_source[0] != "playlist":
            return None
        return next((p for p in library.load_playlists(self.conn)
                     if p["id"] == self._current_source[1]), None)

    def _show_song_menu(self, pos):
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        tracks = self._selected_tracks()
        if not tracks:
            return
        clicked = self.model.track_at(index.row())
        menu = self._song_menu(tracks, clicked, clicked.get("name") or "",
                               lambda: self._play_row(index.row()))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _show_grid_menu(self, group: dict, global_pos):
        """Right-click a Grid tile: the song menu, for all of its songs."""
        tracks = [t for t in group.get("tracks") or [] if t]
        if not tracks:
            return
        self._grid_group = group                  # Get Info works on this tile
        menu = self._song_menu(tracks, tracks[0], group.get("title") or "",
                               lambda: self._play_tracks(tracks))
        menu.exec(global_pos)

    def _song_menu(self, tracks: list[dict], clicked: dict, play_label: str, play) -> QMenu:
        """The right-click menu for some songs (a selection, or a Grid tile's)."""
        menu = QMenu(self)
        menu.addAction(f"Play “{play_label}”", play)
        if self._current_source == SOURCE_UP_NEXT:
            menu.addAction("Remove from Queue", lambda: self._delete_tracks(tracks))
        elif self._current_source == SOURCE_RADIO:
            menu.addAction("Remove from Radio Mix", lambda: self._delete_tracks(tracks))
        elif self._current_source == SOURCE_RADIO_LIKES:
            menu.addAction("Set Back to Neutral", lambda: self._delete_tracks(tracks))
        if self._current_source != SOURCE_UP_NEXT:
            plain = lambda: [{k: v for k, v in t.items() if not k.startswith("_")} for t in tracks]
            # Add to Queue: these play next; Add to End of Queue: after everything queued.
            menu.addAction("Add to Queue", lambda: self.player.add_to_up_next(plain(), first=True))
            menu.addAction("Add to End of Queue", lambda: self.player.add_to_up_next(plain()))
        if (clicked.get("media_kind") or "music") == "music" and clicked.get("id") is not None:
            start = menu.addMenu("Start Radio Mix")
            start.addAction("From This Song", lambda: self._start_radio("song", clicked))
            start.addAction("From This Album", lambda: self._start_radio("album", clicked))
            start.addAction("From This Artist", lambda: self._start_radio("artist", clicked))
        if (clicked.get("media_kind") or "music") == "music" and clicked.get("id") is not None:
            menu.addMenu(self._go_to_menu(menu, clicked))
        menu.addSeparator()

        menu.addAction("Get Info", self._get_info)
        menu.addAction("Get Track Info Online…", lambda: self._get_track_info_online(tracks))
        menu.addAction("Get Album Artwork…", lambda: self._get_album_artwork(tracks))
        menu.addAction("Get Lyrics Online…", lambda: self._get_lyrics_online(tracks))
        paste = menu.addAction("Paste Artwork", lambda: self._paste_artwork(tracks))
        mime = QApplication.clipboard().mimeData()
        paste.setEnabled(bool(mime) and (mime.hasImage() or mime.hasUrls()))
        menu.addMenu(self._rating_menu(menu, tracks))
        reveal = menu.addAction("Show in File Manager", lambda: self._show_in_file_manager(clicked))
        reveal.setEnabled(find_file(clicked.get("location")) is not None)
        if find_file(clicked.get("location")) is None:
            menu.addAction("Locate File…", lambda: self._locate_selected(clicked))
        menu.addSeparator()

        menu.addAction("Reset Plays", lambda: self._reset_plays(tracks))
        for to, label in (("mp3", "Create MP3 Version"), ("aac", "Create AAC Version")):
            convertible = [t for t in tracks if convert.can_convert(t, to)]
            if convertible:
                menu.addAction(label, lambda songs=convertible, to=to:
                               self._create_audio_versions(songs, to))
        videos = [t for t in tracks if convert.can_make_ipod_video(t)]
        if videos:
            menu.addAction("Create iPod Version", lambda: self._create_ipod_versions(videos))
        menu.addSeparator()

        menu.addMenu(self._add_to_playlist_menu(menu, tracks))
        menu.addMenu(self._show_in_playlist_menu(menu, clicked))
        menu.addSeparator()

        if self.home_sync.linked() and self._current_source not in (SOURCE_RADIO,
                                                                    SOURCE_RADIO_LIKES):
            states = self._home_states([t.get("id") for t in tracks])
            unsent = [i for i, state in states.items() if state == "here"]
            on_home = [t for t in tracks if states.get(t.get("id")) == "home"]
            if unsent:
                menu.addAction("Send to Home Library", lambda: self._send_to_home(unsent))
            if on_home:
                menu.addAction("Send Details to Home Library",
                               lambda: self._send_details_home([t["id"] for t in on_home]))
                menu.addAction("Delete from Home Library…",
                               lambda: self._delete_from_home(on_home))
            if unsent or on_home:
                menu.addSeparator()
        if self._current_source not in (SOURCE_RADIO, SOURCE_RADIO_LIKES):
            delete = menu.addAction("Delete", lambda: self._delete_tracks(tracks))
            playlist = self._current_playlist()
            delete.setEnabled(not (playlist and playlist["is_smart"]))  # smart lists fill themselves
        all_unchecked = all(not t.get("enabled", 1) for t in tracks)
        menu.addAction("Check Selection" if all_unchecked else "Uncheck Selection",
                       lambda: self._set_checked(tracks, all_unchecked))
        return menu

    def _paste_artwork(self, tracks: list[dict]):
        """Right-click → Paste Artwork: the copied picture becomes the artwork
        of every selected song (written into each file, replacing its art)."""
        from luxtunes.ui.get_info import images_from_mime
        images = images_from_mime(QApplication.clipboard().mimeData())
        tracks = [t for t in tracks if t.get("id") is not None]
        if not images or not tracks:
            QMessageBox.information(self, "Paste Artwork",
                                    "Copy a picture (or a picture file) first, then paste it.")
            return
        if len(tracks) > 1 and QMessageBox.question(
                self, "Paste Artwork",
                f"Replace the artwork of these {len(tracks):,} songs with the copied picture?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes) != QMessageBox.StandardButton.Yes:
            return
        for track in tracks:                     # written into the files in the background
            self._queue_info(track["id"], {}, None, [images[0]])
        self._start_tag_writes()
        self.statusBar().showMessage(
            f"Pasting artwork into {len(tracks):,} song{'s' if len(tracks) != 1 else ''}…", 6000)

    def _rating_menu(self, parent, tracks) -> QMenu:
        menu = QMenu("Rating", parent)
        self._fill_rating_menu(menu, tracks)
        return menu

    def _fill_rating_menu(self, menu: QMenu, tracks):
        menu.clear()
        ratings = {(t.get("rating") or 0) if not t.get("rating_computed") else 0 for t in tracks}
        current = ratings.pop() if len(ratings) == 1 else None
        for stars in range(6):
            action = menu.addAction("None" if stars == 0 else "★" * stars,
                                    lambda s=stars: self._rate(tracks, s * 20))
            action.setCheckable(True)
            action.setChecked(current is not None and round(current / 20) == stars)

    def _rate(self, tracks, rating: int):
        for t in tracks:
            self.model.update_track(t["id"], library.set_rating(self.conn, t["id"], rating))

    def _add_to_playlist_menu(self, parent, tracks) -> QMenu:
        menu = QMenu("Add to Playlist", parent)
        playlists = [p for p in library.load_playlists(self.conn) if library.is_user_playlist(p)]
        for p in playlists:
            menu.addAction(playlist_icon(p), p["name"],
                           lambda pid=p["id"], name=p["name"]: self._add_to_playlist(pid, name, tracks))
        menu.setEnabled(bool(playlists))
        return menu

    def _add_to_playlist(self, playlist_id: int, name: str, tracks, verb: str = "Copy",
                         also=None, also_playlists=()) -> bool:
        """Add songs to a playlist (asking about duplicates), undoably. also():
        more changes made in the same step (e.g. removing the songs from the
        playlist they were cut from), in also_playlists."""
        ids = [t["id"] for t in tracks]
        already = library.playlist_track_ids(self.conn, playlist_id)
        if any(i in already for i in ids):
            box = QMessageBox(self)
            box.setWindowTitle("LuxTunes")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText("There are duplicates being added to the playlist. "
                        "Would you like to add the duplicates or skip them?")
            skip = box.addButton("Skip", QMessageBox.ButtonRole.RejectRole)
            add = box.addButton("Add", QMessageBox.ButtonRole.AcceptRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(add)
            box.exec()
            if box.clickedButton() is skip:
                tracks = [t for t in tracks if t["id"] not in already]
            elif box.clickedButton() is not add:
                return False
        if not tracks:
            return False

        def change():
            library.add_to_playlist(self.conn, playlist_id, [t["id"] for t in tracks])
            if also is not None:
                also()

        self._record_playlist_edit(self._edit_label(verb, tracks),
                                   [playlist_id, *also_playlists], change)
        count = len(tracks)
        self.statusBar().showMessage(
            f"Added {count} song{'s' if count != 1 else ''} to “{name}”", 4000)
        if self._current_source == ("playlist", playlist_id) or \
                self._current_source in [("playlist", p) for p in also_playlists]:
            self.show_source(self._current_source)
        return True

    def _show_help(self):
        """Help → LuxTunes Help (F1): the short guides."""
        if getattr(self, "_help_window", None) is None:
            from luxtunes.ui.help_window import HelpWindow
            self._help_window = HelpWindow(self)
        self._help_window.show()
        self._help_window.raise_()
        self._help_window.activateWindow()

    # ---- Edit: Cut / Copy / Paste, Select All / None --------------------------------

    def _song_list_has_focus(self) -> bool:
        focus = QApplication.focusWidget()
        return focus is None or focus is self.table or self.table.isAncestorOf(focus) \
            or not isinstance(focus, QLineEdit)

    def _copy_songs(self, cut: bool = False):
        """Edit → Copy / Cut: the selected songs go on LuxTunes' clipboard (and
        their names on the system clipboard, to paste as text elsewhere)."""
        tracks = [t for t in self._selected_tracks() if t]
        if not tracks or self._showing_device_page():
            return
        source = self._current_source
        self._song_clipboard = {
            "ids": [t["id"] for t in tracks], "cut": cut, "source": source,
            "positions": [t.get("playlist_position") for t in tracks]}
        QApplication.clipboard().setText("\n".join(
            " - ".join(p for p in (t.get("name"), t.get("artist")) if p) for t in tracks))
        count = len(tracks)
        self.statusBar().showMessage(
            f"{'Cut' if cut else 'Copied'} {count:,} item{'s' if count != 1 else ''}", 3000)

    def _paste_songs(self):
        """Edit → Paste into what's shown: a playlist, Up Next, or a Library
        section (songs already in that section, smart playlists and folders:
        nothing happens)."""
        clip = self._song_clipboard
        if not clip or self._current_source is None:
            return
        tracks = library.load_tracks_by_ids(self.conn, clip["ids"])
        if not tracks:
            return
        done = self._put_songs(self._current_source, tracks, move=clip["cut"],
                               from_source=clip["source"],
                               cut_entries=list(zip(clip["positions"], clip["ids"])))
        if done and clip["cut"]:
            self._song_clipboard = None            # a cut is pasted once

    def _put_songs(self, target, tracks: list[dict], move: bool, from_source=None,
                   cut_entries=()) -> bool:
        """Songs pasted or dropped on `target`. move: cut (or dragged).
        cut_entries: (position, track id) in the playlist they were cut from."""
        if target == SOURCE_UP_NEXT:
            self.player.add_to_up_next(tracks)
            return True
        if target[0] == "library":
            if target[1] not in edits.PASTE_SECTIONS:
                return False
            return self._put_in_section(target[1], tracks, move)
        if target[0] != "playlist":
            return False
        playlist = next((p for p in library.load_playlists(self.conn) if p["id"] == target[1]), None)
        if playlist is None or not library.is_user_playlist(playlist):
            return False                          # smart playlists and folders: nothing
        cut_from = from_source[1] if move and from_source and from_source[0] == "playlist" \
            and from_source != target else None
        if cut_from is None:
            return self._add_to_playlist(playlist["id"], playlist["name"], tracks)
        wanted = [(p, track_id) for p, track_id in cut_entries if p is not None]

        def take_out():
            # Only entries still holding the song that was cut (the playlist may
            # have changed since).
            order = edits.playlist_order(self.conn, cut_from)
            library.remove_from_playlist(self.conn, cut_from, [
                p for p, track_id in wanted if p < len(order) and order[p] == track_id])

        return self._add_to_playlist(playlist["id"], playlist["name"], tracks, verb="Move",
                                     also=take_out, also_playlists=[cut_from])

    def _put_in_section(self, kind: str, tracks: list[dict], move: bool) -> bool:
        """Into a Library section (Music, Podcasts, Audiobooks, Movies, TV Shows).
        Cut (or drag): the song
        itself changes media kind (its file moves to that folder). Copy: a copy
        of the file with the new kind, beside the original in the library."""
        problems, going = [], []
        for t in tracks:
            verdict = edits.can_go(t, kind)
            if verdict == edits.OK:
                going.append(t)
            elif verdict != edits.SAME:
                problems.append(verdict)
        title = edits.SECTION_NAMES[kind]
        if going:
            if move:
                self._move_to_section(kind, going, problems)
            else:
                self._copy_to_section(kind, going, problems)
        if problems:
            QMessageBox.warning(self, title, "\n\n".join(problems[:10]) + (
                f"\n\n… and {len(problems) - 10:,} more." if len(problems) > 10 else ""))
        return bool(going)

    def _set_kinds(self, kinds: dict[int, str], problems: list[str]):
        for track_id, kind in kinds.items():
            try:
                error = self._apply_info(track_id, {"media_kind": kind}, None)
            except ValueError as error_value:
                error = str(error_value)
            if error:
                name = (library.load_track(self.conn, track_id) or {}).get("name") or "A song"
                problems.append(f"“{name}” moved to {edits.SECTION_NAMES[kind]}, but its file "
                                f"could not be moved: {error}.")
        self._refresh_after_edit()

    def _move_to_section(self, kind: str, tracks: list[dict], problems: list[str]):
        before = {t["id"]: t.get("media_kind") or "music" for t in tracks}
        after = {t["id"]: kind for t in tracks}
        self._set_kinds(after, problems)
        self._push_undo(self._edit_label("Move", tracks),
                        lambda: self._set_kinds(before, []), lambda: self._set_kinds(after, []))
        self.statusBar().showMessage(
            f"Moved {len(tracks):,} item{'s' if len(tracks) != 1 else ''} to "
            f"{edits.SECTION_NAMES[kind]}", 4000)

    def _make_copies(self, kind: str, originals: list[int], made: list[int], problems: list[str]):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for track_id in originals:
                try:
                    made.append(edits.duplicate_as(self.conn, track_id, kind))
                except (OSError, KeyError) as error:
                    problems.append(str(error) if isinstance(error, FileNotFoundError)
                                    else f"A copy could not be made: {error}")
        finally:
            QApplication.restoreOverrideCursor()
        self._refresh_after_edit()

    def _remove_copies(self, made: list[int]):
        """Undo a pasted copy: its library entry, and the file LuxTunes made for it."""
        copies = library.load_tracks_by_ids(self.conn, made)
        self.player.forget_tracks(set(made))
        failures = []
        for t in copies:
            failure = trash.move_to_trash(t.get("location"))
            if failure is not None and failure[0] != trash.MISSING:
                failures.append((t, *failure))
        library.delete_tracks(self.conn, list(made))
        made.clear()
        self._refresh_after_edit()
        if failures:
            self._report_trash_failures(failures, "Undo",
                                        "The copies were taken out of your library, but some "
                                        "of their files could not be moved to the Trash.")

    def _copy_to_section(self, kind: str, tracks: list[dict], problems: list[str]):
        originals = [t["id"] for t in tracks]
        made: list[int] = []
        self._make_copies(kind, originals, made, problems)
        if made:
            self._push_undo(self._edit_label("Copy", tracks), lambda: self._remove_copies(made),
                            lambda: self._make_copies(kind, originals, made, []))
            self.statusBar().showMessage(
                f"Copied {len(made):,} item{'s' if len(made) != 1 else ''} to "
                f"{edits.SECTION_NAMES[kind]}", 4000)

    def _select_all(self):
        if self._song_list_has_focus():
            self.table.selectAll()

    def table_clear_selection(self):
        self.table.clearSelection()

    # ---- Edit: Undo / Redo -----------------------------------------------------------

    UNDO_LIMIT = 50

    @staticmethod
    def _edit_label(verb: str, tracks: list[dict]) -> str:
        """'Copy “Praise Him”' or 'Copy 3 Items'."""
        if len(tracks) == 1:
            return f"{verb} “{tracks[0].get('name') or 'Untitled'}”"
        return f"{verb} {len(tracks):,} Items"

    def _push_undo(self, label: str, undo, redo):
        self._undo_stack.append((label, undo, redo))
        del self._undo_stack[:-self.UNDO_LIMIT]
        self._redo_stack.clear()

    def _record_playlist_edit(self, label: str, playlist_ids: list[int], change):
        """Make a change to playlists so Undo can put their songs back as they were."""
        playlist_ids = list(dict.fromkeys(playlist_ids))
        before = {p: edits.playlist_order(self.conn, p) for p in playlist_ids}
        change()
        after = {p: edits.playlist_order(self.conn, p) for p in playlist_ids}
        self._push_undo(label, lambda: self._restore_playlists(before),
                        lambda: self._restore_playlists(after))

    def _restore_playlists(self, orders: dict[int, list[int]]):
        for playlist_id, order in orders.items():
            edits.set_playlist_order(self.conn, playlist_id, order)
        self._schedule_smart_refresh()
        if self._current_source and self._current_source[0] == "playlist" \
                and self._current_source[1] in orders:
            self.show_source(self._current_source)

    def _refresh_after_edit(self):
        """Songs changed sections or came and went: redraw the sidebar and list."""
        self.reload_library()
        if self._current_source and self._current_source[0] != "device":
            self.show_source(self._current_source)

    def _undo(self):
        if not self._undo_stack:
            return
        label, undo, redo = self._undo_stack.pop()
        undo()
        self._redo_stack.append((label, undo, redo))
        self._refresh_after_edit()
        self.statusBar().showMessage(f"Undid {label}", 3000)

    def _redo(self):
        if not self._redo_stack:
            return
        label, undo, redo = self._redo_stack.pop()
        redo()
        self._undo_stack.append((label, undo, redo))
        self._refresh_after_edit()
        self.statusBar().showMessage(f"Redid {label}", 3000)

    def _update_edit_menu(self):
        """Undo/Redo say what they'd do; items that can't do anything are greyed."""
        self.undo_action.setText(f"Undo {self._undo_stack[-1][0]}" if self._undo_stack else "Undo")
        self.redo_action.setText(f"Redo {self._redo_stack[-1][0]}" if self._redo_stack else "Redo")
        self.undo_action.setEnabled(bool(self._undo_stack))
        self.redo_action.setEnabled(bool(self._redo_stack))
        songs = bool(self._selected_rows()) and not self._showing_device_page()
        for action in (self.cut_action, self.copy_action, self.delete_action):
            action.setEnabled(songs)
        self.paste_action.setEnabled(self._paste_possible())

    def _edit_menu_closed(self):
        # The shortcuts work whenever there's something to do; each one checks.
        for action in (self.undo_action, self.redo_action, self.cut_action, self.copy_action,
                       self.paste_action, self.delete_action):
            action.setEnabled(True)

    def _paste_possible(self) -> bool:
        source = self._current_source
        if not self._song_clipboard or source is None:
            return False
        if source == SOURCE_UP_NEXT:
            return True
        if source[0] == "library":
            return source[1] in edits.PASTE_SECTIONS
        if source[0] == "playlist":
            playlist = self._current_playlist()
            return playlist is not None and library.is_user_playlist(playlist)
        return False

    def _on_tracks_dropped(self, target, track_ids: list[int]):
        """Songs were dragged from the song list onto a sidebar item."""
        tracks = library.load_tracks_by_ids(self.conn, track_ids)
        if not tracks:
            return
        # Dragging onto a Library section moves the songs there, like Cut and Paste.
        self._put_songs(target, tracks, move=True)

    def _show_in_playlist_menu(self, parent, track) -> QMenu:
        menu = QMenu("Show in Playlist", parent)
        playlists = library.playlists_containing(self.conn, track["id"])
        for p in playlists:
            menu.addAction(playlist_icon(p), p["name"],
                           lambda pid=p["id"]: self._jump_to_playlist(pid, track["id"]))
        menu.setEnabled(bool(playlists))
        return menu

    def _jump_to_playlist(self, playlist_id: int, track_id: int):
        """Select the playlist in the sidebar, then highlight the song in it."""
        self.sidebar.select_source(("playlist", playlist_id))
        row = self.model.row_of(track_id)
        if row >= 0:
            self.table.selectRow(row)
            self.table.scrollTo(self.model.index(row, 0), QAbstractItemView.ScrollHint.PositionAtCenter)

    def _show_in_file_manager(self, track):
        path = find_file(track.get("location"))
        if path is None:
            return
        if sys.platform == "darwin":
            from luxtunes.core import mac_devices
            if not mac_devices.reveal(path):
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))
            return
        # Ask the file manager (Nemo on Mint) to open the folder with the file selected.
        uri = file_uri(path)
        try:
            shown = subprocess.run(
                ["dbus-send", "--session", "--type=method_call",
                 "--dest=org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                 "org.freedesktop.FileManager1.ShowItems", f"array:string:{uri}", "string:"],
                timeout=5,
            ).returncode == 0
        except (OSError, subprocess.SubprocessError):
            shown = False
        if not shown:  # fall back to just opening the folder
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    def _reset_plays(self, tracks):
        # Ask first, so a slip of the mouse can't wipe play counts.
        if len(tracks) == 1:
            what = f"the song “{tracks[0].get('name')}”"
        else:
            what = f"the {len(tracks)} selected songs"
        box = QMessageBox(self)
        box.setWindowTitle("LuxTunes")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Are you sure you want to reset the number of plays and skips of {what}?")
        reset = box.addButton("Reset", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(reset)
        box.exec()
        if box.clickedButton() is not reset:
            return
        fields = library.reset_plays(self.conn, [t["id"] for t in tracks])
        for t in tracks:
            self.model.update_track(t["id"], fields)

    def _set_checked(self, tracks, checked: bool):
        for t in tracks:
            self.model.update_track(t["id"], library.set_enabled(self.conn, t["id"], checked))

    def _delete_selection(self):
        self._delete_tracks(self._selected_tracks())

    def _delete_tracks(self, tracks: list[dict]):
        tracks = [t for t in tracks if t]
        if not tracks:
            return
        count = len(tracks)
        noun = "song" if count == 1 else "songs"

        if self._current_source == SOURCE_UP_NEXT:
            self.player.remove_from_up_next([t["_queue_index"] for t in tracks])
            return
        if self._current_source == SOURCE_RADIO:          # off the radio, not out of the library
            self._remove_from_radio([t["id"] for t in tracks])
            return
        if self._current_source == SOURCE_RADIO_LIKES:    # back to neutral
            for track in tracks:
                radio.set_opinion(self.conn, track["id"], 0)
            self.show_source(SOURCE_RADIO_LIKES)
            return

        playlist = self._current_playlist()
        if playlist is not None:
            if playlist["is_smart"]:
                return
            answer = QMessageBox.question(
                self, "LuxTunes",
                f"Are you sure you want to remove the selected {noun} from the list?")
            if answer == QMessageBox.StandardButton.Yes:
                self._record_playlist_edit(
                    self._edit_label("Delete", tracks), [playlist["id"]],
                    lambda: library.remove_from_playlist(
                        self.conn, playlist["id"], [t["playlist_position"] for t in tracks]))
                self.show_source(self._current_source)
            return

        # Connected to a Home Library: songs not on it yet can be sent first.
        if self.home_sync.linked():
            states = self._home_states([t["id"] for t in tracks])
            unsent = [t for t in tracks if states.get(t["id"]) in ("here", "sending")]
            if unsent:
                n = len(unsent)
                box = QMessageBox(self)
                box.setWindowTitle("LuxTunes")
                box.setIcon(QMessageBox.Icon.Warning)
                box.setText(f"{'One' if n == 1 else f'{n:,}'} of the selected items "
                            f"{'is' if n == 1 else 'are'} not on the Home Library yet, only on "
                            "this computer.")
                box.setInformativeText("Send First sends them to the Home Library, then deletes "
                                       "them here (their files go to the Trash).")
                send_first = box.addButton("Send First", QMessageBox.ButtonRole.AcceptRole)
                delete_now = box.addButton("Delete Now", QMessageBox.ButtonRole.DestructiveRole)
                box.addButton(QMessageBox.StandardButton.Cancel)
                box.setDefaultButton(send_first)
                box.exec()
                if box.clickedButton() is send_first:
                    self._send_to_home([t["id"] for t in unsent], then_delete=True)
                    left = {t["id"] for t in unsent}
                    tracks = [t for t in tracks if t["id"] not in left]
                    if not tracks:
                        return
                    count = len(tracks)
                    noun = "song" if count == 1 else "songs"
                elif box.clickedButton() is not delete_now:
                    return
            # Songs whose copy on the Home Library is damaged: replaced there first.
            damaged = self.home_sync.damaged
            broken = [t for t in tracks if damaged and (self.conn.execute(
                "SELECT upper(home_id) FROM tracks WHERE id = ?", (t["id"],)).fetchone()
                or [None])[0] in damaged]
            if broken:
                n = len(broken)
                box = QMessageBox(self)
                box.setWindowTitle("LuxTunes")
                box.setIcon(QMessageBox.Icon.Warning)
                box.setText(f"{'One' if n == 1 else f'{n:,}'} of the selected items "
                            f"{'is' if n == 1 else 'are'} damaged on the Home Library.")
                box.setInformativeText("Replace First sends the copies here to the Home Library, "
                                       "then deletes them here (their files go to the Trash).")
                replace_first = box.addButton("Replace First", QMessageBox.ButtonRole.AcceptRole)
                delete_now = box.addButton("Delete Now", QMessageBox.ButtonRole.DestructiveRole)
                box.addButton(QMessageBox.StandardButton.Cancel)
                box.setDefaultButton(replace_first)
                box.exec()
                if box.clickedButton() is replace_first:
                    left = {t["id"] for t in broken}
                    self.home_sync.delete_after_repair |= left
                    self.home_sync.sync_now()
                    tracks = [t for t in tracks if t["id"] not in left]
                    if not tracks:
                        return
                    count = len(tracks)
                    noun = "song" if count == 1 else "songs"
                elif box.clickedButton() is not delete_now:
                    return

        # Deleting from the library itself: confirm, then ask about the files.
        answer = QMessageBox.question(
            self, "LuxTunes",
            f"Are you sure you want to delete the selected {noun} from your LuxTunes library?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        box = QMessageBox(self)
        box.setWindowTitle("LuxTunes")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Do you want to move the selected {noun} to the Trash, "
                    "or keep the files in your LuxTunes Media folder?")
        to_trash = box.addButton("Move to Trash", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("Keep Files", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(keep)
        box.exec()
        if box.clickedButton() not in (to_trash, keep):
            return

        ids = {t["id"] for t in tracks}
        self.player.forget_tracks(ids)
        snapshot = edits.snapshot_tracks(self.conn, list(ids))
        failures = []
        if box.clickedButton() is to_trash:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                for t in tracks:
                    failure = trash.move_to_trash(t.get("location"))
                    if failure is not None:
                        failures.append((t, *failure))
            finally:
                QApplication.restoreOverrideCursor()
        library.delete_tracks(self.conn, list(ids))
        if box.clickedButton() is keep:
            # Only the library entries went: Undo can bring them back.
            self._push_undo(self._edit_label("Delete", tracks),
                            lambda: edits.restore_tracks(self.conn, snapshot),
                            lambda: library.delete_tracks(self.conn, list(ids)))
        else:
            # Files went to the Trash (or are gone): that can't be undone here,
            # and earlier steps may refer to these songs.
            self._undo_stack.clear()
            self._redo_stack.clear()
        self.show_source(self._current_source)
        if failures:
            self._report_trash_failures(
                failures, "LuxTunes",
                f"{len(failures):,} of the {count:,} deleted {noun} still "
                f"{'has its file' if len(failures) == 1 else 'have their files'} on disk. "
                "They are no longer in your library.")

    def _report_trash_failures(self, failures: list, title: str, summary: str) -> list[dict]:
        """Say which files couldn't go to the Trash, and why. Files on a drive
        without a usable Trash can be deleted for good instead, if you say so.
        Returns the songs whose files were deleted that way."""
        lines = [f"• {t.get('name') or 'Untitled'}: {trash.explain(t.get('location'), kind, message)}"
                 for t, kind, message in failures]
        no_trash = [t for t, kind, _ in failures if kind == trash.NO_TRASH]
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(summary)
        box.setInformativeText("\n".join(lines[:12]) + (f"\n… and {len(lines) - 12:,} more "
                                                        "(Show Details)." if len(lines) > 12 else ""))
        if len(lines) > 12:
            box.setDetailedText("\n".join(lines))
        delete = None
        if no_trash:
            delete = box.addButton(f"Delete {len(no_trash):,} File{'s' if len(no_trash) != 1 else ''} "
                                   "Permanently…", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if delete is None or box.clickedButton() is not delete:
            return []
        if QMessageBox.warning(
                self, title,
                f"Delete {len(no_trash):,} file{'s' if len(no_trash) != 1 else ''} for good? "
                "They don't go to the Trash and can't be recovered.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return []
        deleted, problems = [], []
        for t in no_trash:
            error = trash.delete_permanently(t.get("location"))
            if error is None:
                deleted.append(t)
            else:
                problems.append(f"• {t.get('name') or 'Untitled'}: {error}")
        if problems:
            QMessageBox.warning(self, title, "These files couldn't be deleted:\n\n"
                                + "\n".join(problems[:12]))
        return deleted

    # ======================================================================
    # iPods (the DEVICES section)
    # ======================================================================

    def _showing_device_page(self) -> bool:
        """An iPod's or phone's page, a CD's, or Network Device (Wi-Fi sync):
        not a song list, so leaving it means switching the view back."""
        return self.views.currentWidget() in (self.device_page, self.cd_page, self.network_page)

    def _update_view_buttons(self, *_):
        """List / Album List / Grid / Cover Flow do nothing on an iPod's or a
        CD's page, so they're hidden there (and their menu items greyed out)."""
        on_songs = not self._showing_device_page() and not getattr(self, "_home_shown", False)
        for button in self.view_buttons:
            button.setVisible(on_songs)
        for action in self.view_actions.values():
            action.setEnabled(on_songs)

    def _probe_state(self) -> dict:
        """What the background device check needs to know (a copy: it runs on
        another thread)."""
        return {"known_discs": set(self._discs), "seen_as_ipods": set(self._ipod_mounts),
                "known_mountpoints": {ipod.mountpoint for ipod in self._ipods.values()},
                "phone_names": set(self._phone_names),
                "phones_waiting": any(not p.storages for p in self._phones.values()),
                "busy_drives": {self._burn_device} if self._burn_device else set()}

    def _device_tick(self):
        """Every 2 seconds: look for devices on another thread, then act on what
        was found (_probe_done). A check still running (a slow disk) is let finish."""
        if self._probing:
            return
        from luxtunes.core import device_probe
        from luxtunes.ui import background
        self._probing = True
        state, started = self._probe_state(), self._looked_now
        background.run(lambda: device_probe.everything(**state),
                       lambda snapshot: self._probe_done(snapshot, started), self)

    def _probe_done(self, snapshot, started: int):
        self._probing = False
        if not self._device_timer.isActive():
            return                                  # closing: nothing more to do
        if started != self._looked_now:
            return          # looked again meanwhile (e.g. after an eject): this answer is older
        if isinstance(snapshot, Exception):
            log.warning("device check failed: %s", snapshot)
            return
        self._scan_devices(snapshot)

    def _scan_devices(self, snapshot=None):
        """Notice iPods, phones and CDs being plugged in or removed. With a
        snapshot (device_probe.Snapshot, from the background check), act on it;
        without one, look now."""
        from luxtunes.core import device_probe
        if snapshot is None:
            self._looked_now += 1
        self._scan_cds(snapshot)
        self._auto_mount(snapshot)
        phones_changed = self._scan_phones(snapshot)
        if snapshot is None:
            state = self._probe_state()
            mounted, ipod_mounts, new_ipods = device_probe.ipods(state["seen_as_ipods"],
                                                                 state["known_mountpoints"])
        else:
            mounted, ipod_mounts, new_ipods = (snapshot.mounted, snapshot.ipod_mounts,
                                               snapshot.new_ipods)
        if ipod_mounts == self._ipod_mounts:
            if phones_changed:
                self._forget_missing_source()
                self.reload_library()
                self._update_device_actions()
            self._select_seen_phone()           # (also one that was already listed)
            return
        self._ipod_mounts = ipod_mounts
        known = {ipod.mountpoint: key for key, ipod in self._ipods.items()}
        for mountpoint, key in known.items():
            if mountpoint not in ipod_mounts:       # unplugged / ejected
                del self._ipods[key]
                self.device_page.forget_space(key)
                self._ipods_checked.discard(key)     # plugged in again: offered again
        for mountpoint in ipod_mounts - set(known):
            if mountpoint in new_ipods:
                ipod = new_ipods[mountpoint]        # read on the background thread
            else:                                   # (known when it was read; gone since)
                dev, fs = mounted[mountpoint]
                try:
                    ipod = ipod_device.read_ipod(mountpoint, dev, fs)
                except OSError:
                    ipod = None
            if ipod is None:
                continue
            self._ipods[ipod.key] = ipod
            ipod_settings.load_device(self.conn, ipod.key, ipod.name, ipod.model_number, ipod.serial)
            self._device_message(f"“{ipod.name}” is connected.", 5000)
            # Read its songs on its own only if it's an Apple device (its USB says so):
            # any drive with an iPod_Control folder would otherwise be read as one.
            if ipod.key not in self._ipods_checked and ipod.usb_product:
                self._ipods_checked.add(ipod.key)
                self._check_ipod_songs(ipod)
            if not ipod.serial and ipod.usb_product:
                QTimer.singleShot(1500, self._offer_ipod_details)
        self._forget_missing_source()
        self.reload_library()
        self._update_device_actions()       # Sync and Eject right away, not at the next check
        self._select_seen_phone()

    def _forget_missing_source(self):
        if self._current_source and self._current_source[0] == "device" \
                and not self._current_source[1].startswith(("cd:", NETWORK_PREFIX)) \
                and self._current_source[1] not in self._players:
            self._current_source = SOURCE_MUSIC

    @property
    def _players(self) -> dict:
        """iPods and phones, by key."""
        return {**self._ipods, **self._phones}

    def _scan_phones(self, snapshot=None) -> bool:
        """Notice Android devices (unlocked, in File transfer mode). True if the
        list changed. A phone's storage shows up only once it's unlocked, so a
        phone without one is looked at again each time."""
        self._auto_mount_phones(snapshot)
        self._tell_phone_problems()
        waiting = any(not p.storages for p in self._phones.values())
        if snapshot is None:
            names = android_device.mounted_names()
            found = None
        else:
            names, found = snapshot.phone_names, snapshot.phones
        if names == self._phone_names and not waiting:
            return False
        if found is None:                   # (the background check didn't read them)
            found = android_device.find_phones()
        self._phone_names = names
        before = {k: sorted(p.storages) for k, p in self._phones.items()}
        # A phone both plugged in and connected over Wi-Fi shows once: by cable
        # (faster). find_phones lists the cable's first. (A sync the phone started
        # over Wi-Fi then copies by cable too; its progress and questions still go
        # to the phone over Wi-Fi.)
        phones = {}
        for p in found:
            phones.setdefault(p.key, p)
        if self._sync_worker is not None and self._sync_ipod.key in self._phones \
                and self._sync_ipod.key in phones:
            phones[self._sync_ipod.key] = self._sync_ipod      # keep the one syncing
        for key, phone in phones.items():
            if key not in self._phones:
                android_sync.load_record(self.conn, phone)
                self._device_message(f"“{self._device_name(phone)}” is connected.", 5000)
        for key in set(self._phones) - set(phones):
            self.device_page.forget_space(key)     # unplugged: measured again next time
        self._phones = phones
        return before != {k: sorted(p.storages) for k, p in phones.items()}

    def _tell_phone_problems(self):
        """A phone plugged in that could not be opened (on a Mac, another app may
        hold it): said once, until it is unplugged."""
        problems = set(android_device.problems())
        told = getattr(self, "_phone_problems_told", set())
        for problem in sorted(problems - told):
            self._device_message(problem, 20000)
        self._phone_problems_told = problems

    def _auto_mount_phones(self, snapshot=None):
        """Open a phone the desktop knows about but didn't open by itself, a few
        times (it may still be asking whether to allow access). From the
        background check, the opening happens in the background too."""
        waiting = android_device.unmounted_phones() if snapshot is None else snapshot.phones_waiting
        for uri in list(self._phone_tries):
            if uri not in waiting:
                del self._phone_tries[uri]       # unplugged (or open): start afresh next time
        for uri in waiting:
            tries = self._phone_tries.get(uri, 0)
            if tries < 0 or tries >= self.MOUNT_TRIES or uri in self._mounting:
                continue                         # ejected here, given up, or being opened
            self._phone_tries[uri] = tries + 1
            if snapshot is None:
                android_device.mount(uri)
            else:
                self._mount_in_background(uri, lambda u=uri: android_device.mount(u),
                                          lambda result: None)

    MOUNT_TRIES = 5

    def _auto_mount(self, snapshot=None):
        """Mount a plugged-in iPod that the desktop didn't mount by itself (like
        clicking it in the file manager). Right after it's plugged in the system
        may still be busy with it, so it's tried a few times, one device check
        (2 s) apart. From the background check, mounting happens in the background too."""
        if snapshot is None:
            from luxtunes.core import device_probe
            apple, partitions = device_probe.ipod_candidates()
        else:
            apple, partitions = snapshot.apple_usb, snapshot.ipod_partitions
        if not apple:
            self._mount_tries.clear()
            self._mount_ejected.clear()
            return
        for partition in partitions:
            tries = self._mount_tries.get(partition, 0)
            if partition in self._mount_ejected or tries >= self.MOUNT_TRIES \
                    or partition in self._mounting:
                continue
            self._mount_tries[partition] = tries + 1

            def mounted(result, partition=partition, last=tries + 1 == self.MOUNT_TRIES):
                error = result if isinstance(result, Exception) else result[1]
                if error is None:
                    # Mounted: if it's later unmounted elsewhere, leave it that way.
                    self._mount_tries[partition] = self.MOUNT_TRIES
                elif last:
                    self._device_message(
                        f"Could not open the iPod: {error}. Try clicking it in the file manager.",
                        20000)
            if snapshot is None:
                mounted(ipod_device.mount(partition))
            else:
                self._mount_in_background(partition, lambda p=partition: ipod_device.mount(p),
                                          mounted)

    def _mount_in_background(self, key: str, work, done):
        """Open an iPod or phone (udisksctl / gio, up to 30 s) off the window's thread."""
        from luxtunes.ui import background
        self._mounting.add(key)

        def finished(result):
            self._mounting.discard(key)
            done(result)
        background.run(work, finished, self)

    def _device_name(self, ipod) -> str:
        if ipod.key.startswith("android:"):
            return android_sync.load_record(self.conn, ipod).name or ipod.name
        record = ipod_settings.load_device(self.conn, ipod.key, ipod.name)
        return record.name or ipod.name

    def _record(self, device):
        if device.key.startswith("android:"):
            return android_sync.load_record(self.conn, device)
        return ipod_settings.load_device(self.conn, device.key, device.name, device.model_number,
                                         device.serial)

    def _show_device(self, key: str):
        if key.startswith("cd:"):
            self._show_cd(key)
            return
        if key == NETWORK_DEVICE:
            self._show_network_page()
            return
        ipod = self._players.get(key)
        if ipod is None:
            self.sidebar.select_source(SOURCE_MUSIC)
            return
        record = self._record(ipod)
        if self._drilled:
            self._leave_drill(show_grid=False)
        self.cover_flow.hide()
        self.device_page.set_device(self.conn, ipod, record)
        self.views.setCurrentWidget(self.device_page)
        # The search box filters the lists on the tab shown (Music, Movies,
        # Podcasts, Audiobooks, Photos); it starts empty on each device.
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.device_page.set_filter("")
        self._device_search_hint(self.device_page.search_hint())
        self.search.show()
        self._set_summary(f"{record.name} — {ipod.model_name or 'iPod'}")
        self._update_device_actions()

    def _device_search_hint(self, hint: str):
        """The device page's tab changed: "Search Audiobooks", or greyed out on
        a tab with nothing to search."""
        if self.views.currentWidget() is not self.device_page:
            return
        self.search.setPlaceholderText(hint or "Search")
        self.search.setEnabled(bool(hint))

    def _on_device_renamed(self, key: str, name: str):
        ipod = self._players.get(key)
        if ipod is None or not name.strip():
            QTimer.singleShot(0, self.reload_library)
            return
        record = self._record(ipod)
        ipod_settings.rename_device(self.conn, record.id, name)
        if key in self._ipods:
            self._device_message("The new name is written to the iPod at the next sync.",
                                 6000)
        QTimer.singleShot(0, self.reload_library)

    def _current_device(self):
        """The iPod or phone on show, or the only one plugged in."""
        players = self._players
        if self._current_source and self._current_source[0] == "device":
            return players.get(self._current_source[1])
        return next(iter(players.values()), None) if len(players) == 1 else None

    def _sync_source(self, source):
        """Sidebar → Sync: sync that iPod (the one right-clicked, not the one on show)."""
        self._sync_device(self._players.get(source[1]))

    def _wifi_sync(self):
        """File → Sync Phone over Wi-Fi…: DEVICES → Network Device, if
        Preferences → Network allows Wi-Fi sync."""
        from luxtunes.core import network_prefs
        if not network_prefs.allowed(self.conn, "wifi_sync"):
            box = QMessageBox(QMessageBox.Icon.Question, "Sync Phone over Wi-Fi",
                              "Wi-Fi sync is turned off. Turn it on now?", parent=self)
            box.setInformativeText(
                f"{network_prefs.SENDS['wifi_sync']}\n\nYou can turn it off at any time in "
                "Edit → Preferences… → Network.")
            turn_on = box.addButton("Turn On", QMessageBox.ButtonRole.AcceptRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(turn_on)
            box.exec()
            if box.clickedButton() is not turn_on:
                return
            network_prefs.set_allowed(self.conn, "wifi_sync", True)
            from luxtunes.ui.preferences import ask_windows_firewall
            ask_windows_firewall(self.conn)
            self.network_page.update_listening()
        self.reload_library()
        if not self.sidebar.select_source(("device", NETWORK_DEVICE)):
            # A phone is connected over Wi-Fi already: show it.
            from luxtunes.core.android import wifi
            phone = next((p for p in self._phones.values() if wifi.is_wifi(p)), None)
            if phone is not None:
                self.sidebar.select_source(("device", phone.key))

    def _show_network_page(self):
        if self._drilled:
            self._leave_drill(show_grid=False)
        self.cover_flow.hide()
        self.network_page.refresh()
        self.views.setCurrentWidget(self.network_page)
        self.search.hide()                  # nothing to search here
        self._set_summary("Network Device")
        self._update_device_actions()

    def _wifi_phone_connected(self, key: str):
        """A phone tapped Connect Only: it shows in Devices at the next look
        (right away), and its page is shown."""
        self._select_when_seen = key
        if not self._select_seen_phone():           # (not seen yet: once it is)
            self._device_tick()

    def _select_seen_phone(self) -> bool:
        """Show the page of the phone that just connected over Wi-Fi, once it
        is in Devices. True if it was shown."""
        key = self._select_when_seen
        if key is not None and key in self._players:
            self._select_when_seen = None
            self._pick_library_tab(("device", key))
            return True
        return False

    def _wifi_allowed(self):
        """Wi-Fi sync turned on from a phone's Summary: Network Device appears,
        and LuxTunes listens once a phone is paired."""
        self.reload_library()
        self.network_page.update_listening()

    def _wifi_phone_forgotten(self, key: str):
        """Forgotten on Network Device, or "Sync this phone over Wi-Fi" unticked:
        a Wi-Fi connection still open ends now."""
        from luxtunes.core.android import wifi
        wifi.disconnect_device(key)
        QTimer.singleShot(0, self._device_tick)

    def _remote_sync(self, request):
        """Sync Now on a phone connected over Wi-Fi (core/android/remote.py): sync
        it here, with its progress and questions going to the phone."""
        phone = self._phones.get(request.device_key)
        if phone is None:
            self._scan_devices()                    # (it connected a moment ago)
            phone = self._phones.get(request.device_key)
        if phone is None:
            request.finish(problems=["LuxTunes could not see this phone yet. Try again."])
            return
        self._select_when_seen = request.device_key   # its page shows, as for Connect Only
        if not self._select_seen_phone():
            self.reload_library()                   # (just seen: into Devices first)
            self._select_seen_phone()
        self._sync_device(phone, request)

    def _sync_device(self, ipod=None, request=None):
        """Sync the iPod or phone in the background; progress shows in the Now Playing display.
        request: a remote.SyncRequest, for a sync started on the phone."""
        ipod = ipod or self._current_device()
        if ipod is None:
            return

        def say(text, warning=False):
            if request is not None:                 # (on the phone, not here)
                request.finish(problems=[text])
            elif warning:
                QMessageBox.warning(self, "Sync", text)
            else:
                QMessageBox.information(self, "Sync", text)

        if self._formatting(ipod):
            say(f"“{self._device_name(ipod)}” is being formatted. Sync once that is finished.")
            return
        if self._sync_worker is not None:
            # One sync at a time: libgpod and the library's play counts are
            # handled by one sync, start to finish.
            busy = self._sync_name
            if self._sync_ipod.key == ipod.key:
                text = f"“{busy}” is already syncing."
            else:
                text = (f"“{busy}” has to finish syncing before you can sync "
                        f"“{self._device_name(ipod)}”.")
            say(text)
            return
        if ipod.key == self._ipod_import_key:
            say(f"Songs are still being added from “{self._device_name(ipod)}”. Sync once "
                "that is finished.")
            return
        phone = ipod.key.startswith("android:")
        if phone and not ipod.storages:
            say(f"Cannot see “{self._device_name(ipod)}”'s storage yet. Unlock it, and in its "
                "USB notification choose “File transfer”.")
            return
        problem = None if phone else self._cant_sync_ipod_here(ipod)
        if problem:
            say(problem, warning=True)
            return
        from luxtunes.ui.sync_worker import SyncWorker
        record = self._record(ipod)
        db_path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        worker = SyncWorker(db_path, ipod, ipod.key, self,
                            remote=request.remote if request is not None else None,
                            first_time=record.last_sync is None)
        self._sync_worker = worker
        self._sync_request = request
        self._sync_ipod = ipod
        self._update_device_actions()
        self._sync_first_time = record.last_sync is None
        self._sync_name = record.name or ipod.name
        worker.progress.connect(self._on_sync_progress)
        worker.confirm_needed.connect(self._confirm_sync)
        worker.playlists_confirm_needed.connect(self._confirm_phone_deletions)
        worker.rename_confirm_needed.connect(self._confirm_phone_rename)
        worker.succeeded.connect(self._sync_finished)
        worker.failed.connect(self._sync_failed)
        worker.finished.connect(self._sync_thread_done)
        self.activity.start_task("sync", f"Syncing “{self._sync_name}”", "Preparing to sync…",
                                 "Stop syncing", link=f"Show “{self._sync_name}”",
                                 icon=phone_icon() if ipod.key.startswith("android:")
                                 else device_icon())
        self.device_page.set_syncing(ipod.key)
        self.sidebar.set_syncing(ipod.key)
        worker.start()

    def _on_sync_progress(self, text: str, done: int, total: int):
        self.activity.update_count("sync", text, done, total)

    def _task_finished(self, task: str, message: str, seconds: int = 6):
        """A task ended: it says how for a few seconds. If it can't be seen
        (another one at the bottom right is newer), the message shows too."""
        if not self.activity.is_visible(task):
            self.statusBar().showMessage(message, 8000)
        self.activity.finish_task(task, message, seconds)

    def _stop_task(self, key: str):
        """A task's ✕: stops it."""
        if key == "burn" and self._burn_worker is not None:
            self.activity.set_stopping("burn", "Stopping…")
            self._burn_worker.stop()
        elif key == "import":
            self._stop_import()
        elif key == "sync":
            self._stop_sync()
        elif key in ("add", "device_add"):
            self._stop_adding()
        elif key == "transfer" and getattr(self, "_transfer_worker", None) is not None:
            self.activity.set_stopping("transfer", "Stopping…")
            self._transfer_worker.stop()
        elif key == "skips" and self._skip_worker is not None:
            self.activity.set_stopping("skips", "Stopping…")
            self._skip_worker.stop()
        elif key == "loudness" and self._loudness_worker is not None:
            self.activity.set_stopping("loudness", "Stopping…")
            self._loudness_worker.stop()

    def _stop_sync(self):
        if self._sync_worker is not None:
            # Even a copy in progress is cut short (core/android/copier.py).
            self.activity.set_stopping("sync", "Stopping…")
            self._sync_worker.stop()
            worker = self._sync_worker
            QTimer.singleShot(90_000, lambda: self._sync_still_stopping(worker))

    def _sync_still_stopping(self, worker):
        """Stop was pressed a minute and a half ago and the sync still hasn't
        ended: the device itself has stopped answering. Say so, rather than
        leaving "Stopping…" up with no explanation."""
        if worker is not self._sync_worker or self._closing_after_sync:
            return
        log.warning("sync still stopping after 90 s: the device isn't answering")
        QMessageBox.warning(
            self, "Sync",
            f"“{self._sync_name}” isn't answering, so the sync can't finish stopping.\n\n"
            "LuxTunes isn't copying anything to it any more. Unlock the phone and wait a "
            "minute. If it stays stuck, unplug it: then restart the phone before plugging it "
            "in again.\n\nThe sync log has the details (Help → Show Sync Logs).")

    def _show_sync_logs(self):
        """Help → Show Sync Logs: the folder with a log of each sync."""
        from luxtunes.core import sync_log
        folder = sync_log.folder_of(self.conn)
        if folder is None:
            return
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _report_problem(self):
        """Help → Report a Problem…: the logs, with personal details taken out,
        to copy, save, or e-mail (ui/report_dialog.py)."""
        from luxtunes.ui.report_dialog import ReportDialog
        ReportDialog(self.conn, self).exec()

    def _finish_request(self, **result) -> bool:
        """A sync the phone started ended: tell the phone (remote.SyncRequest).
        True if there was one (then nothing is shown in a dialog here)."""
        request = getattr(self, "_sync_request", None)
        self._sync_request = None
        if request is None:
            return False
        request.finish(**result)
        return True

    def _confirm_sync(self, adding: int, removing: int, removals=()):
        """Asked by the sync before it changes the iPod. Only the first LuxTunes
        sync that takes songs off an iPod (or a very big removal) needs a yes.
        Show Details lists each song that would come off, and why."""
        worker = self._sync_worker
        if worker is None:
            return
        from luxtunes.ui.sync_worker import needs_confirm
        if not needs_confirm(self._sync_first_time, removing):
            worker.answer(True)
            return
        from luxtunes.ui.sync_confirm_dialog import SyncConfirmDialog
        dialog = SyncConfirmDialog(self._sync_name, adding, list(removals), self)
        worker.answer(dialog.exec() == QDialog.DialogCode.Accepted)

    def _confirm_phone_deletions(self, names):
        """The phone deleted some playlists: delete them here too? Asked every
        time (a tap on the phone mustn't remove a long-kept playlist unseen).
        No keeps them, and they go back to the phone."""
        worker = self._sync_worker
        if worker is None:
            return
        shown = "\n".join(f"• {n}" for n in names[:15]) + ("\n…" if len(names) > 15 else "")
        box = QMessageBox(QMessageBox.Icon.Question, "Sync",
                          f"These playlists were deleted on “{self._sync_name}”:\n\n{shown}\n\n"
                          "Delete them from your library too? Their songs stay in the library. "
                          "Keep them, and they go back to the phone.", parent=self)
        delete = box.addButton("Delete Playlists", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("Keep Playlists", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        worker.answer(box.clickedButton() is delete)

    def _confirm_phone_rename(self, current: str, new: str):
        """The library was renamed on the phone: use that name here too? Asked
        each time a new name comes (No keeps this one, and it goes back to the
        phone, which then drops its rename)."""
        worker = self._sync_worker
        if worker is None:
            return
        box = QMessageBox(QMessageBox.Icon.Question, "Sync",
                          f"The library was renamed on “{self._sync_name}”.\n\n"
                          f"On the phone: “{new}”\nOn this computer: “{current}”\n\n"
                          "Use the phone's name? If you keep this computer's name, it goes back "
                          "to the phone.", parent=self)
        use = box.addButton(f"Use “{new}”", QMessageBox.ButtonRole.AcceptRole)
        keep = box.addButton(f"Keep “{current}”", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        worker.answer(box.clickedButton() is use)

    def _sync_finished(self, report):
        ipod = self._sync_ipod
        edited = getattr(report, "edited", None) or []
        if edited:
            # Details edited on the phone: into the files now, in the background.
            self._tag_jobs.extend((track_id, UNCHANGED) for track_id in edited)
            self._start_tag_writes()
        if report.cancelled and not (report.added or report.removed or report.imported):
            self._task_finished("sync", "Sync cancelled.", 3)
            self._finish_request(cancelled=True, problems=report.problems)
            # The phone's playlist changes and plays may be in the library already.
            self.reload_library()
            return
        # Plays and ratings from the iPod show up in the song list right away.
        if report.stats:
            for track_id in report.stats.changed:
                self._after_edit(track_id)
        phone = ipod.key.startswith("android:")
        if phone:          # episodes now on the phone that still need their sponsor segments
            QTimer.singleShot(2000, self._find_sponsor_segments)
        if phone:
            refreshed = ipod
        else:
            try:
                refreshed = ipod_device.read_ipod(ipod.mountpoint, ipod.device, ipod.filesystem)
            except OSError:
                refreshed = ipod
            self._ipods[ipod.key] = refreshed
        self.reload_library()
        if report.cancelled:
            self._task_finished("sync", f"Sync stopped: {report.added:,} copied, {report.removed:,} removed.")
        else:
            self._task_finished("sync", f"{'Phone' if phone else 'iPod'} sync is complete. "
                                 f"{report.added:,} added, {report.removed:,} removed.")
            if appearance(self.settings)["sync_done_sound"]:
                from luxtunes.core import sounds
                sounds.play_done_sound()            # the desktop's "done" sound
        if getattr(report, "library_renamed", None):
            # Renamed on the phone (Settings → Library & Sync → Rename Library…).
            self.setWindowTitle(f"LuxTunes — {library.library_name(self.conn)}")
            self._device_message(
                f"The library was renamed on “{self._sync_name}”: it is now "
                f"“{report.library_renamed}”.", 8000)
        if getattr(report, "equalizer_from_phone", False):
            # The phone's equalizer is LuxTunes' now: show and play it.
            self.eq_settings.copy_from(equalizer.load(self.conn))
            self._refresh_eq_icon()
            self.player.apply_equalizer()
            if self._eq_window is not None:
                self._eq_window.refresh()
        changes = getattr(report, "phone_playlists", None)
        if changes is not None and (changes.created or changes.updated or changes.deleted):
            parts = [f"{len(v)} {w}" for v, w in ((changes.created, "new"),
                                                  (changes.updated, "changed"),
                                                  (changes.deleted, "deleted")) if v]
            self._device_message(f"Playlists from “{self._sync_name}”: "
                                 + ", ".join(parts) + ".", 8000)
        if report.stats and report.stats.plays:
            rockbox_plays = getattr(report, "rockbox_plays", 0)
            self._device_message(
                f"{report.stats.plays:,} plays were read from “{self._sync_name}”"
                + (f" ({rockbox_plays:,} of them from Rockbox)" if rockbox_plays
                   else "") + ".", 8000)
        fixed = getattr(report, "rockbox_fixed", 0)
        if fixed:
            self._device_message(
                f"{fixed:,} song{'s' if fixed != 1 else ''} on “{self._sync_name}” got details "
                "or a cover Rockbox can show.", 8000)
        restored = getattr(report, "artwork_restored", 0)
        if restored:
            self._device_message(
                f"Album artwork was missing on “{self._sync_name}” for {restored:,} "
                f"song{'s' if restored != 1 else ''}; it is back now.", 8000)
        imported = len(getattr(report, "imported", None) or [])
        if imported:
            self._device_message(
                f"{imported:,} song{'s' if imported != 1 else ''} added on “{self._sync_name}” "
                f"{'were' if imported != 1 else 'was'} added to your library.", 8000)
        by_phone = self._finish_request(added=report.added, removed=report.removed,
                                        cancelled=bool(report.cancelled),
                                        problems=report.problems)
        if report.problems and not self._closing_after_sync and not by_phone:
            QMessageBox.warning(self, "Sync", "Some items couldn't be synced:\n\n"
                                + "\n".join(report.problems[:20])
                                + "\n\nThe sync log has the details (Help → Show Sync Logs).")

    def _sync_failed(self, message: str):
        self._task_finished("sync", "The sync did not finish.", 4)
        self.reload_library()             # what the phone sent before it stopped is in
        if self._finish_request(problems=[f"The sync did not finish: {message}"]):
            return
        if self._closing_after_sync:
            log.warning("sync didn't finish while closing: %s", message)
            return
        QMessageBox.warning(self, "Sync", f"“{self._sync_name}” couldn't be synced:\n\n{message}"
                            "\n\nThe sync log has the details (Help → Show Sync Logs).")

    def _sync_thread_done(self):
        self._finish_request(cancelled=True)          # (if nothing said how it ended)
        if self._sync_worker is not None:
            self._sync_worker.deleteLater()
        self._sync_worker = None
        self.device_page.set_syncing(None)
        self.sidebar.set_syncing(None)
        self._update_device_actions()
        if self._closing_after_sync:
            QTimer.singleShot(0, self.close)      # stopped safely: now close

    # ---- Format iPod and Restore from Firmware (the Summary's Version box) -------------------

    def _formatting(self, ipod) -> bool:
        return (self._format_worker is not None and ipod is not None
                and self._format_ipod.key == ipod.key)

    def _format_device(self):
        """Format iPod…: erase what's on the iPod on show (core/ipod/format_ipod.py)."""
        from luxtunes.core.ipod import format_ipod
        ipod = self._current_device()
        if ipod is None or ipod.key.startswith("android:") or self._format_worker is not None:
            return
        name = self._device_name(ipod)
        why_not = format_ipod.can_format(ipod)
        if why_not:
            QMessageBox.information(self, "Format iPod", why_not)
            return
        if self._sync_worker is not None or ipod.key == self._ipod_import_key:
            QMessageBox.information(self, "Format iPod", "Wait for the sync or the songs being "
                                    "added to finish, then format the iPod.")
            return
        box = QMessageBox(QMessageBox.Icon.Warning, "Format iPod", f"Format “{name}”?",
                          parent=self)
        box.setInformativeText(
            "This erases its songs, videos, playlists, photos, and play counts, and cannot be "
            "undone. The next sync puts your music back.\n\nRockbox, games, and your own files "
            "from disk mode stay, and so does Apple's iPod software.")
        erase = box.addButton("Format", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not erase:
            return
        from luxtunes.ui.sync_worker import FormatWorker
        worker = FormatWorker(ipod, self)
        self._format_worker, self._format_ipod = worker, ipod
        worker.progress.connect(lambda text: self._device_message(text))
        worker.succeeded.connect(self._format_finished)
        worker.failed.connect(self._format_failed)
        worker.finished.connect(self._format_thread_done)
        self.device_page.set_formatting(ipod.key)       # (its buttons wait meanwhile)
        self._device_message(f"Formatting “{name}”…")
        QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        worker.start()

    def _format_finished(self, report):
        ipod = self._format_ipod
        self.device_page.forget_space(ipod.key)
        try:
            refreshed = ipod_device.read_ipod(ipod.mountpoint, ipod.device, ipod.filesystem)
        except OSError:
            refreshed = ipod
        self._ipods[ipod.key] = refreshed
        from luxtunes.ui import formatting
        freed = formatting.format_size(report.bytes_freed) or "no space"
        text = (f"“{self._device_name(refreshed)}” is formatted: {report.files_removed:,} "
                f"files erased, {freed} freed.")
        if report.problems:
            text += ("\n\nSome files could not be erased:\n" + "\n".join(report.problems[:8]))
        self._device_message(text.split("\n")[0], 8000)
        QApplication.restoreOverrideCursor()
        self._format_cursor_restored = True
        QMessageBox.information(self, "Format iPod", text)

    def _format_failed(self, message: str):
        QApplication.restoreOverrideCursor()
        self._format_cursor_restored = True
        self.activity.clear_note()
        QMessageBox.warning(self, "Format iPod", f"The iPod couldn't be formatted.\n\n{message}")

    def _format_thread_done(self):
        if not getattr(self, "_format_cursor_restored", False):
            QApplication.restoreOverrideCursor()
        self._format_cursor_restored = False
        key = self._format_ipod.key if self._format_ipod is not None else None
        if self._format_worker is not None:
            self._format_worker.deleteLater()
        self._format_worker = self._format_ipod = None
        self.device_page.set_formatting(None)
        self.reload_library()
        if key is not None and self._current_source == ("device", key):
            self._show_device(key)                      # its counts and capacity, fresh
        self._update_device_actions()

    # ---- iPod details helper (Linux): serial number, software version, model ------------------

    IPOD_DETAILS_OFFERED = "ipod/details_helper_offered"

    def _offer_ipod_details(self, tries: int = 0):
        """The first time an iPod that doesn't give its details is plugged in:
        offer the details helper (once; later from Get Details…)."""
        from luxtunes.core.ipod import ipod_info
        if not ipod_info.supported() or ipod_info.installed() or self._closing \
                or self.settings.value(self.IPOD_DETAILS_OFFERED, False, type=bool):
            return
        if QApplication.activeModalWidget() is not None or self._sync_worker is not None:
            if tries < 40:                       # another question (or a sync) first
                QTimer.singleShot(3000, lambda: self._offer_ipod_details(tries + 1))
            return
        self.settings.setValue(self.IPOD_DETAILS_OFFERED, True)
        self._ask_ipod_details()

    def _ask_ipod_details(self):
        box = QMessageBox(QMessageBox.Icon.Question, "iPod Details",
                          "Set up the iPod details helper?", parent=self)
        box.setInformativeText(
            "When an iPod is plugged in, it reads the iPod's serial number, software version, "
            "and exact model. It only reads these details. It is set up once, with your "
            "administrator password.\n\n"
            "This is optional. Without it, LuxTunes may not know which generation an iPod "
            "is, and Restore from Firmware may recommend the wrong firmware. You can set it "
            "up later with Get Details… on the iPod's Summary.")
        go = box.addButton("Set Up…", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Not Now", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(go)
        box.exec()
        if box.clickedButton() is not go:
            return
        from luxtunes.core.ipod import ipod_info
        from luxtunes.ui import background
        self._device_message("Setting up the iPod details helper…")
        background.run(ipod_info.install, self._ipod_details_set_up, self)

    def _ipod_details_set_up(self, result):
        from luxtunes.core.ipod import ipod_info
        if isinstance(result, Exception):
            self.activity.clear_note()
            QMessageBox.warning(self, "iPod Details", str(result) if isinstance(
                result, ipod_info.SetupError) else f"The helper could not be set up. ({result})")
            return
        if result is False:                       # the password was not given
            self.activity.clear_note()
            return
        self.device_page.details_button.hide()
        self._device_message("Reading the iPod's details…")
        QTimer.singleShot(1000, lambda: self._reread_ipod_details(0))

    def _reread_ipod_details(self, tries: int):
        """After the helper is set up, it reads the iPods already plugged in:
        show what each one said (it takes a moment)."""
        waiting = False
        for key, ipod in list(self._ipods.items()):
            if ipod.serial:
                continue
            try:
                refreshed = ipod_device.read_ipod(ipod.mountpoint, ipod.device, ipod.filesystem)
            except OSError:
                continue
            if not refreshed.serial:
                waiting = True
                continue
            self._ipods[key] = refreshed
            if self._current_source == ("device", key):
                self._show_device(key)
        if waiting and tries < 8:
            QTimer.singleShot(1000, lambda: self._reread_ipod_details(tries + 1))
        elif waiting:
            self._device_message("To read an iPod's details, unplug it and plug it in again.",
                                 10000)
        else:
            self._device_message("The iPod's details are shown on its Summary.", 6000)

    def _restore_from_firmware(self):
        """Restore from Firmware…: which file this iPod takes, a check of the one you got,
        and writing it to the iPod (core/ipod/restore.py)."""
        ipod = self._current_device()
        if ipod is None or ipod.key.startswith("android:") or self._formatting(ipod):
            return
        if self._sync_worker is not None or ipod.key == self._ipod_import_key:
            QMessageBox.information(self, "Restore from Firmware", "Wait for the sync or the "
                                    "songs being added to finish, then restore the iPod.")
            return
        from luxtunes.ui.firmware_dialog import FirmwareDialog
        FirmwareDialog(ipod, self._device_name(ipod), self).exec()

    # ---- Songs on an iPod that aren't in the library ----------------------------------------

    def _ipod_offer_key(self, key: str) -> str:
        return f"ipod_import_declined:{key}"

    def _cant_sync_ipod_here(self, ipod) -> str | None:
        """Why LuxTunes can't sync this iPod, or None if it can."""
        from luxtunes.core.ipod.itdb import database
        if database.supports(ipod.identity.family_key, ipod.identity.family.signature):
            return None
        return f"LuxTunes cannot sync the {ipod.identity.name} yet."

    def _check_ipod_songs(self, ipod, asked: bool = False):
        """Read the iPod's songs in the background; then offer to add those that
        aren't in the library (an iPod synced with another computer). asked:
        chosen from the menu (always answers), rather than on plugging in."""
        from luxtunes.core.db import get_setting
        if ipod is None:
            return
        if not asked and get_setting(self.conn, self._ipod_offer_key(ipod.key)) == "1":
            return
        if self._ipod_check is not None:
            self._ipod_check_queue.append((ipod, asked))
            return
        from luxtunes.ui.add_worker import IPodCheckWorker
        db_path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        worker = IPodCheckWorker(db_path, ipod, parent=self, name=self._device_name(ipod))
        self._ipod_check = worker
        worker.found.connect(lambda key, songs, protected: self._on_ipod_songs_found(
            key, songs, protected, asked))
        worker.finished.connect(self._ipod_check_done)
        if asked:
            self._device_message(f"Reading the songs on “{self._device_name(ipod)}”…")
        worker.start()

    def _ipod_check_done(self):
        if self._ipod_check is not None:
            self._ipod_check.deleteLater()
        self._ipod_check = None
        if self._ipod_check_queue and not self._closing:
            self._check_ipod_songs(*self._ipod_check_queue.pop(0))

    def _on_ipod_songs_found(self, key: str, songs: list, protected: int, asked: bool):
        ipod = self._ipods.get(key)
        if ipod is None or self._closing:
            return                                   # unplugged meanwhile
        name = self._device_name(ipod)
        if asked:
            self.activity.clear_note()
        left_out = (f"\n\n{protected:,} song{'s' if protected != 1 else ''} from the iTunes Store "
                    f"{'are' if protected != 1 else 'is'} copy-protected and cannot be played "
                    "here, so " + ("they are" if protected != 1 else "it is") + " left out."
                    if protected else "")
        if not songs:
            if asked:
                QMessageBox.information(self, "Add Songs to Library",
                                        f"Every song on “{name}” is already in your library."
                                        + left_out)
            return
        if self._sync_worker is not None and self._sync_ipod.key == key:
            return                                   # syncing it already: not now
        count = len(songs)
        box = QMessageBox(QMessageBox.Icon.Question, "Add Songs to Library",
                          f"“{name}” has {count:,} song{'s' if count != 1 else ''} that "
                          f"{'aren' if count != 1 else 'isn'}'t in your library. It was probably "
                          "last synced with another computer.\n\n"
                          f"Add {'them' if count != 1 else 'it'} to your library now?", parent=self)
        box.setInformativeText(
            "They are copied into your LuxTunes Media folder with their details, play counts, "
            "and ratings. Add them before syncing: a sync removes songs that are not in your "
            "library." + left_out)
        add = box.addButton("Add to Library", QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton("Not Now", QMessageBox.ButtonRole.RejectRole)
        never = None
        if not asked:
            never = box.addButton("Do Not Ask Again", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(add)
        box.setEscapeButton(later)
        box.exec()
        if box.clickedButton() is never:
            from luxtunes.core.db import set_setting
            set_setting(self.conn, self._ipod_offer_key(key), "1")
            self.statusBar().showMessage(f"Right-click “{name}” → Add Songs to Library… to add "
                                         "them later.", 8000)
        elif box.clickedButton() is add:
            self._import_ipod_songs(ipod, songs)

    def _import_ipod_songs(self, ipod, songs: list):
        if self._add_worker is not None:
            QMessageBox.information(self, "Add Songs to Library",
                                    "LuxTunes is still adding files. Wait for it to finish, "
                                    "then right-click the iPod → Add Songs to Library….")
            return
        if self._sync_worker is not None and self._sync_ipod.key == ipod.key:
            QMessageBox.information(self, "Add Songs to Library",
                                    f"“{self._device_name(ipod)}” is syncing. Add its songs once "
                                    "the sync has finished.")
            return
        from luxtunes.ui.add_worker import IPodImportWorker
        name = self._device_name(ipod)
        db_path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        worker = IPodImportWorker(db_path, songs, self, name=name)
        self._add_worker = worker                # one add at a time; ✕ and closing stop it
        self._add_playlist = None
        self._ipod_import_key = ipod.key
        self._ipod_import_name = name
        worker.progress.connect(lambda done, total, song: self.activity.update_count(
            "device_add", f"“{song}”", done, total))
        worker.done.connect(self._on_ipod_import_done)
        worker.finished.connect(worker.deleteLater)
        self.activity.start_task("device_add", f"Adding songs from “{name}”", "Copying…",
                                 "Stop adding", link=f"Show “{name}”", icon=device_icon())
        self._update_device_actions()
        worker.start()

    def _on_ipod_import_done(self, result):
        self._add_worker = None
        self._ipod_import_key = None
        name = self._ipod_import_name
        self.reload_library()
        self.show_source(self._current_source or SOURCE_MUSIC)
        self._update_device_actions()
        added = len(result.added)
        songs = f"{added:,} song{'s' if added != 1 else ''}"
        if result.stopped:
            message = (f"Stopped: {songs} added from “{name}”. Right-click it → Add Songs to "
                       "Library… to add the rest.")
        elif added:
            message = f"Added {songs} from “{name}” to your library."
        else:
            message = "Nothing was added."
        self._task_finished("device_add", message)
        if result.failed:
            QMessageBox.warning(self, "Add Songs to Library",
                                f"{message}\n\n{len(result.failed):,} song(s) couldn't be added:\n\n"
                                + "\n".join(result.failed[:20])
                                + ("\n…" if len(result.failed) > 20 else ""))

    def _eject_current_device(self):
        if self._current_source and self._current_source[0] == "device" \
                and self._current_source[1].startswith("cd:"):
            self._eject_device(self._current_source[1])
            return
        if len(self._discs) == 1 and not self._players:
            self._eject_device(next(iter(self._discs)))
            return
        ipod = self._current_device()
        if ipod is not None:
            self._eject_device(ipod.key)

    def _eject_device(self, key: str):
        if key.startswith("cd:"):
            self._eject_cd(key)
            return
        ipod = self._players.get(key)
        if ipod is None:
            return
        if self._formatting(ipod):
            QMessageBox.information(self, "Eject", f"“{self._device_name(ipod)}” is being "
                                    "formatted. Eject it once that is finished.")
            return
        if self._sync_worker is not None and self._sync_ipod.key == key:
            QMessageBox.information(self, "Eject", f"“{self._device_name(ipod)}” is syncing. "
                                    "Stop the sync (✕ in the display) or let it finish, then eject.")
            return
        if key == self._ipod_import_key:
            QMessageBox.information(self, "Eject", f"Songs are being added from "
                                    f"“{self._device_name(ipod)}”. Stop that (✕ in the display) "
                                    "or let it finish, then eject.")
            return
        if key.startswith("android:"):
            self._eject_phone(ipod)
            return
        self._try_eject(ipod, 1)

    def _eject_phone(self, phone):
        name = self._device_name(phone)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            error = android_device.eject(phone)
        except (OSError, subprocess.SubprocessError) as problem:
            error = str(problem)
        finally:
            QApplication.restoreOverrideCursor()
        if error:
            QMessageBox.warning(self, "Eject", f"“{name}” couldn't be ejected.\n\n{error}")
            return
        self._phone_tries[phone.uri] = -1        # don't open it again until it's replugged
        self._device_message(f"“{name}” can now be disconnected.", 6000)
        self._scan_devices()

    EJECT_TRIES, EJECT_WAIT_MS = 5, 1500

    def _try_eject(self, ipod, attempt: int):
        """Eject, and if something still has the iPod open (often the system
        finishing up just after a sync), wait a moment and try again."""
        if self._ipods.get(ipod.key) is not ipod:
            return                                  # gone meanwhile (ejected elsewhere)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            error = ipod_device.eject(ipod)
        finally:
            QApplication.restoreOverrideCursor()
        if error and ipod_device.is_busy_error(error) and attempt < self.EJECT_TRIES:
            self._device_message(f"Waiting for “{ipod.name}” to be free…")
            QTimer.singleShot(self.EJECT_WAIT_MS, lambda: self._try_eject(ipod, attempt + 1))
            return
        self.activity.clear_note()
        if error:
            QMessageBox.warning(self, "Eject", self._eject_problem(ipod, error))
            return
        self._mount_ejected.add(ipod.device)    # don't mount it again until it's replugged
        self._device_message(f"“{ipod.name}” can now be disconnected.", 6000)
        self._scan_devices()

    def _eject_problem(self, ipod, error: str) -> str:
        text = f"“{ipod.name}” could not be ejected."
        if not ipod_device.is_busy_error(error):
            return f"{text}\n\n{error}"
        users = ipod_device.users_of(ipod.mountpoint)
        if not users:
            return (f"{text} The system says it is still in use, but no program of yours has "
                    "files open on it. Wait a few seconds and eject again.\n\n" + error)
        lines = []
        for pid, name, path in users:
            who = "LuxTunes" if pid == os.getpid() else name
            lines.append(f"• {who} (process {pid}): {path}")
        return (f"{text} These programs are still using it:\n\n" + "\n".join(lines)
                + "\n\nClose them (for a file manager, close its windows showing the iPod) "
                "and eject again.")

    # ======================================================================
    # Audio CDs: Import CD
    # ======================================================================

    def _scan_cds(self, snapshot=None):
        """Notice audio CDs going in and out of the drives (a quick question to
        each drive), then look up a new disc's names in the background. With a
        snapshot, use what the background check found."""
        from luxtunes.core import device_probe
        busy = {self._burn_device} if self._burn_device else set()
        drives = device_probe.cds(set(self._discs), busy) if snapshot is None else snapshot.cds
        changed = False
        for device, drive in drives.items():
            key = f"cd:{device}"
            present = drive.present
            if not present and key in self._discs and key != self._import_key:
                del self._discs[key]                     # ejected (or taken out)
                self._cd_pending.pop(key, None)
                self._cd_unreadable.discard(device)
                changed = True
                continue
            if not present and not drive.readable:
                if device not in self._cd_unreadable:
                    self._cd_unreadable.add(device)
                    self._device_message(
                        f"LuxTunes cannot read the CD drive {device}. Add yourself to the "
                        "“cdrom” group (sudo usermod -aG cdrom $USER), then log out and back in.",
                        15000)
                continue
            if present and key not in self._discs:
                try:
                    if drive.error is not None:
                        raise drive.error
                    toc = drive.toc if drive.toc is not None else cd.read_toc(device)
                    disc = cd.blank_disc(device, toc)
                except cd.CdError as error:
                    if device not in self._cd_unreadable:
                        self._cd_unreadable.add(device)
                        self._device_message(str(error), 8000)
                    continue
                self._cd_unreadable.discard(device)
                self._discs[key] = disc
                action = cd.insert_action(self.conn)
                if action != "nothing":             # "Do Nothing": it just appears in the sidebar
                    self._cd_pending[key] = action
                    self._current_source = ("device", key)      # show it straight away
                    # Going online needs your OK: ask once the CD is showing.
                    QTimer.singleShot(0, lambda k=key: self._offer_cd_lookup(k))
                changed = True
        if changed:
            if self._current_source and self._current_source[0] == "device" \
                    and self._current_source[1].startswith("cd:") \
                    and self._current_source[1] not in self._discs:
                self._current_source = SOURCE_MUSIC
            self.reload_library()

    def _approve_internet(self, title: str, question: str, details: str, go: str,
                          dont_ask_again=None, feature: str | None = None) -> bool:
        """Ask before anything goes online. Nothing does without a yes here,
        unless you turned `feature` on in Preferences → Network or Podcast Settings (then it goes
        ahead without the question; the status bar still says when it connects).
        With dont_ask_again (a function), the question has a "Don't ask again"
        box; ticking it calls that function (the question stops coming up by
        itself; it never turns into going online without asking)."""
        if not self.isVisible():
            return False
        from luxtunes.core import network_prefs
        if feature is not None and network_prefs.allowed(self.conn, feature):
            return True
        box = QMessageBox(QMessageBox.Icon.Question, title, question, parent=self)
        box.setInformativeText(details)
        yes = box.addButton(go, QMessageBox.ButtonRole.AcceptRole)
        no = box.addButton("Do Not Look Up", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        check = None
        if dont_ask_again is not None:
            check = QCheckBox("Do not ask again when a CD is inserted")
            box.setCheckBox(check)
        box.exec()
        if check is not None and check.isChecked():
            dont_ask_again()
        return box.clickedButton() is yes

    def _offer_cd_lookup(self, key: str, then_continue: bool = True):
        """Ask to look up a CD's names online; afterwards (or if you say no) do
        what "When you insert a CD" says."""
        disc = self._discs.get(key)
        if disc is None or key in self._lookups:
            return
        automatic = then_continue                 # asked because a CD was found, not a button
        if automatic and not cd.ask_lookup(self.conn):
            self._run_cd_pending(key)              # turned off in Preferences (or "Don't ask again")
            return
        approved = self._approve_internet(
            "Get Track Names", f"Look up the names of the songs on “{disc.name}” on the internet?",
            "LuxTunes will send the CD's layout (how long each track is, not your music) to "
            "MusicBrainz, a free online music database, and download the song names, and the "
            "album cover from the Cover Art Archive.", "Look Up Online",
            dont_ask_again=(lambda: cd.set_ask_lookup(self.conn, False)) if automatic else None,
            feature="cd_names")
        if approved and key in self._discs:
            self._start_lookup(self._discs[key], approved=True)
        elif then_continue:
            self._run_cd_pending(key)

    def _start_lookup(self, disc: cd.Disc, approved: bool):
        from luxtunes.ui.cd_worker import LookupWorker
        worker = LookupWorker(disc, approved, self)
        self._lookups[disc.key] = worker
        worker.found.connect(self._on_cd_looked_up)
        worker.finished.connect(worker.deleteLater)
        if self.cd_page.disc is not None and self.cd_page.disc.key == disc.key:
            self.cd_page.set_status("Looking up track names…")
            self.cd_page.lookup_button.setEnabled(False)
        worker.start()

    def _on_cd_looked_up(self, key: str, found, problem: str):
        self._lookups.pop(key, None)
        disc = self._discs.get(key)
        if disc is None:
            return                                   # ejected meanwhile
        if found is not None and found.toc.disc_id() == disc.toc.disc_id():
            for new, old in zip(found.tracks, disc.tracks):
                new.checked = old.checked
            self._discs[key] = disc = found
            if not found.looked_up:
                problem = ("MusicBrainz does not know this CD, so the tracks keep their "
                           "numbers. You can type the names in the list.")
        if problem:
            log.info("CD track names for %s: %s", disc.toc.disc_id(), problem)
            self._device_message(f"Track names: {problem}", 8000)
        self.reload_library()                         # the sidebar shows the album's name
        if self._current_source == ("device", key):
            self._show_cd(key)
        self._run_cd_pending(key)
        if problem and self.cd_page.disc is not None and self.cd_page.disc.key == key \
                and self._import_key != key:
            self.cd_page.set_status(f"Track names: {problem}")      # (stays until the next step)

    def _run_cd_pending(self, key: str):
        """What "When you insert a CD" says to do, once (after the names lookup)."""
        if self.cd_page.disc is not None and self.cd_page.disc.key == key \
                and key not in self._lookups and self._import_key != key:
            self.cd_page.set_status("")
        action = self._cd_pending.pop(key, None)
        if action == "ask":
            self._ask_import(key)
        elif action in ("import", "import_eject"):
            self._start_import(key, eject_after=action == "import_eject")

    def _ask_import(self, key: str):
        disc = self._discs.get(key)
        if disc is None or self._import_worker is not None or self._asking_import \
                or not self.isVisible():
            return
        self._asking_import = True           # one question at a time
        try:
            self._ask_import_now(key, disc)
        finally:
            self._asking_import = False

    def _ask_import_now(self, key: str, disc: cd.Disc):
        box = QMessageBox(QMessageBox.Icon.Question, "LuxTunes",
                          f"Would you like to import the CD “{disc.name}” into your LuxTunes library?",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        box.setDefaultButton(QMessageBox.StandardButton.Yes)
        dont_ask = QCheckBox("Do not ask me again")
        box.setCheckBox(dont_ask)
        yes = box.exec() == QMessageBox.StandardButton.Yes
        if dont_ask.isChecked():      # your answer becomes the setting
            cd.set_insert_action(self.conn, "import" if yes else "show")
        if yes and key in self._discs:
            self._start_import(key)

    def _show_cd(self, key: str):
        disc = self._discs.get(key)
        if disc is None:
            self.sidebar.select_source(SOURCE_MUSIC)
            return
        if self._drilled:
            self._leave_drill(show_grid=False)
        self.cover_flow.hide()
        self.cd_page.set_disc(disc)
        self.cd_page.set_importing(self._import_key == key)
        self.cd_page.lookup_button.setEnabled(key not in self._lookups and self._import_key != key)
        if key in self._lookups:
            self.cd_page.set_status("Looking up track names…")
        elif self._import_key == key:
            self.cd_page.set_status("Importing…")
        else:
            self.cd_page.set_status("")
        self.views.setCurrentWidget(self.cd_page)
        self.search.hide()          # nothing to search on a device's page
        total = sum(t.total_time for t in disc.tracks)
        count = len(disc.tracks)
        self._set_summary(f"{count} song{'s' if count != 1 else ''}, "
                                   f"{formatting.format_duration(total)} total time")

    def _on_cd_edited(self):
        """Your corrections show in the sidebar too (the album name)."""
        disc = self.cd_page.disc
        if disc is not None:
            QTimer.singleShot(0, self.reload_library)

    def _edit_import_settings(self):
        from luxtunes.ui.import_settings import ImportSettingsDialog
        dialog = ImportSettingsDialog(encoders.load(self.conn), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            encoders.save(self.conn, dialog.result_settings())

    def _cd_import_clicked(self):
        disc = self.cd_page.disc
        if disc is None:
            return
        if self._import_key == disc.key:
            self._stop_import()
        elif self._import_worker is not None:
            QMessageBox.information(self, "Import CD", "Another CD is being imported. "
                                    "Wait for it to finish, then import this one.")
        else:
            self._start_import(disc.key)

    def _start_import(self, key: str, eject_after: bool = False):
        disc = self._discs.get(key)
        if disc is None or self._import_worker is not None:
            return
        missing = [name for name, found in (("cdparanoia", cd.ripper_ready()),
                                            ("ffmpeg", convert.ffmpeg_path())) if not found]
        if missing:
            how = ("Install from a terminal with:\n    sudo apt install " + " ".join(missing)
                   if sys.platform.startswith("linux") else
                   "It comes with LuxTunes; reinstalling LuxTunes brings it back.")
            QMessageBox.warning(
                self, "Import CD",
                "Importing CDs needs " + " and ".join(missing) + ", which "
                + ("isn't" if len(missing) == 1 else "aren't") + " installed.\n\n" + how)
            return
        numbers = [t.number for t in disc.tracks if t.checked]
        if not numbers:
            QMessageBox.information(self, "Import CD", "No songs are checked. Check the songs "
                                    "you want to import.")
            return
        from luxtunes.ui.cd_worker import ImportWorker
        db_path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        worker = ImportWorker(db_path, disc, numbers, self)
        self._import_worker = worker
        self._import_key = key
        self._import_eject = eject_after
        self._update_device_actions()
        self._import_failures = []
        worker.track_started.connect(self._on_import_track_started)
        worker.progress.connect(self._on_import_progress)
        worker.track_done.connect(self._on_import_track_done)
        worker.track_failed.connect(self._on_import_track_failed)
        worker.all_done.connect(self._on_import_done)
        worker.finished.connect(worker.deleteLater)
        first = next(t.name for t in disc.tracks if t.checked)
        self.activity.start_task("import", f"Importing “{first}”", "Starting…", "Stop importing",
                                 link="Show the CD", icon=cd_icon())
        self.sidebar.set_busy(key, True)
        if self.cd_page.disc is not None and self.cd_page.disc.key == key:
            for number in numbers:
                self.cd_page.set_track_state(number, None)
            self.cd_page.set_importing(True)
            self.cd_page.set_status("Importing…")
        worker.start()

    def _stop_import(self):
        if self._import_worker is not None:
            self.activity.set_stopping("import", "Stopping…")
            self._import_worker.stop()

    def _import_page_shows(self) -> bool:
        return self.cd_page.disc is not None and self.cd_page.disc.key == self._import_key

    def _on_import_track_started(self, number: int, name: str):
        if self._import_page_shows():
            self.cd_page.set_track_state(number, "importing")
        self.activity.update_task("import", f"Importing “{name}”", "Time remaining: calculating…", 0.0)

    def _on_import_progress(self, number: int, name: str, fraction: float, remaining: float,
                            speed: float):
        left = formatting.format_duration(int(remaining * 1000))
        self.activity.update_task("import", f"Importing “{name}”",
                                  f"Time remaining: {left} ({speed:.1f}x)", fraction)

    def _on_import_track_done(self, number: int, track_id: int):
        if self._import_page_shows():
            self.cd_page.set_track_state(number, "done")

    def _on_import_track_failed(self, number: int, message: str):
        if self._import_page_shows():
            self.cd_page.set_track_state(number, "failed" if message else None)
        if message:
            self._import_failures.append(f"Track {number}: {message}" if number else message)

    def _on_import_done(self, imported: int, stopped: bool):
        key = self._import_key
        failures = self._import_failures
        self._import_worker = None
        self._import_key = None
        self.sidebar.set_busy(key, False)
        self._update_device_actions()
        disc = self._discs.get(key)
        if self.cd_page.disc is not None and self.cd_page.disc.key == key:
            self.cd_page.set_importing(False)
            self.cd_page.set_status(f"Imported {imported} song{'s' if imported != 1 else ''}."
                                    if imported else "")
        songs = f"{imported} song{'s' if imported != 1 else ''}"
        if stopped:
            message = f"Import stopped: {songs} imported."
        elif failures:
            message = f"Imported {songs}; {len(failures)} could not be imported."
        else:
            message = f"Import complete: {songs} added to your library."
        self._task_finished("import", message)
        if not stopped and imported and appearance(self.settings)["import_done_sound"]:
            from luxtunes.core import sounds
            sounds.play_done_sound()            # the desktop's "done" sound
        self.reload_library()
        if failures:
            QMessageBox.warning(self, "Import CD", "Some songs couldn't be imported:\n\n"
                                + "\n".join(failures[:20]))
        elif self._import_eject and not stopped and disc is not None:
            self._eject_cd(key)

    def _eject_cd(self, key: str):
        disc = self._discs.get(key)
        if disc is None:
            return
        if self._import_key == key:
            QMessageBox.information(self, "Eject", "This CD is being imported. Stop the import "
                                    "(✕ in the display) or let it finish, then eject.")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            error = cd.eject(disc.device)
        finally:
            QApplication.restoreOverrideCursor()
        if error:
            QMessageBox.warning(self, "Eject", f"The CD couldn't be ejected:\n\n{error}")
            return
        del self._discs[key]
        self._cd_pending.pop(key, None)
        if self._current_source == ("device", key):
            self._current_source = SOURCE_MUSIC
        self.reload_library()

    # ======================================================================
    # Menu bar: File, View and Controls items
    # ======================================================================

    def _update_file_menu(self):
        """Grey out the song items when no song is selected."""
        tracks = [t for t in self._selected_tracks() if t is not None]
        for action in (self.info_action, self.reveal_action, self.from_selection_action):
            action.setEnabled(bool(tracks))
        targets = [t for t in self._info_targets()[0] if t]
        for action in (self.track_info_action, self.lyrics_action):
            action.setEnabled(bool(targets) and self._song_lookup is None)
        # With nothing selected, Get Album Artwork looks for every song without a cover.
        self.album_artwork_action.setEnabled(self._song_lookup is None)
        self.file_rating_menu.setEnabled(bool(tracks))
        self._fill_rating_menu(self.file_rating_menu, tracks)
        self.duplicates_action.setEnabled(self._dup_ids is None and not self._showing_missing)
        self.missing_action.setEnabled(not self._showing_missing)
        if tracks:
            self.reveal_action.setEnabled(find_file(tracks[0].get("location")) is not None)
        self.edit_smart_action.setEnabled(self._current_smart_id() is not None)
        # Refresh is Cancel while podcasts are being checked or downloaded.
        self.refresh_podcasts_action.setText("Cancel" if self.podcasts_busy() else "Refresh")
        self._update_device_actions()

    # ---- Sleep timer ---------------------------------------------------------------

    def _sleep_timer_dialog(self):
        """Controls → Sleep Timer… (or the moon): a little pop-up grows up from
        just above the moon; click a time to start, or anywhere else to close it."""
        old = getattr(self, "_sleep_popup", None)
        if old is not None:
            old.deleteLater()
        popup = SleepTimerPopup(self.sleep_timer.minutes, self)
        popup.chosen.connect(self._start_sleep_timer)
        popup.closed.connect(self._sleep_popup_closed)
        self._sleep_popup = popup
        popup.open_above(self.sleep_button if self.media_bar.isVisible() else None, self)

    def _sleep_popup_closed(self):
        self._sleep_popup_closed_at = time.monotonic()
        self._show_sleep_timer()           # the moon goes back to how the timer is

    def _start_sleep_timer(self, minutes: int):
        self.sleep_timer.start(minutes)
        self.statusBar().showMessage(
            f"Sleep timer: the music stops at {clock(self.sleep_timer.end)}.", 5000)

    def _sleep_timer_off(self):
        if self.sleep_timer.active:
            self.sleep_timer.stop()
            self.statusBar().showMessage("Sleep timer turned off.", 4000)

    def _sleep_button_clicked(self):
        """The moon in the media bar: set the sleep timer, or turn it off while it runs."""
        # A click on the moon while the pop-up is open closes it (Qt does that
        # for any click outside it); it mustn't open it again straight away.
        if time.monotonic() - getattr(self, "_sleep_popup_closed_at", 0.0) < 0.3:
            self._show_sleep_timer()
            return
        if self.sleep_timer.active:
            self._sleep_timer_off()
        else:
            self._sleep_timer_dialog()
        self._show_sleep_timer()

    SLEEP_ICON = QSize(44, 20 + 2 * 11)       # the moon, and line_icons.LABEL_ROOM under it

    def _set_sleep_icon(self):
        """The moon, lit while the sleep timer runs, with the time left under it."""
        timer = getattr(self, "sleep_timer", None)
        text = left_text(timer.seconds_left()) if timer is not None and timer.active else ""
        colors = theme.current
        self.sleep_button.setIcon(line_icons.labeled_icon(
            "bedtime", colors["text_dim"], colors["highlight"], 20, text,
            self.SLEEP_ICON.width()))

    def _show_sleep_timer(self):
        timer = self.sleep_timer
        self.sleep_off_action.setVisible(timer.active)
        self.sleep_button.setChecked(timer.active)          # lit, with a dot, while it runs
        self._set_sleep_icon()
        if timer.active:
            self.sleep_button.setToolTip(f"Sleep timer: {left_text(timer.seconds_left())} left; "
                                         f"the music stops at {clock(timer.end)}. "
                                         "Click to turn it off.")
            self.sleep_action.setText(f"Sleep Timer… (stops at {clock(timer.end)})")
        else:
            self.sleep_button.setToolTip("Sleep Timer…")
            self.sleep_action.setText("Sleep Timer…")

    def _update_controls_menu(self):
        self.recent_menu.setEnabled(bool(self._recent))
        self._update_device_actions()

    def _update_device_actions(self):
        """Keep Sync, Eject and the playback items greyed out whenever they can't
        be used (in the menus and for their shortcuts). Runs on every device
        check, when playback starts or stops, and when a sync or import ends."""
        try:
            ipod = self._current_device() or next(iter(self._players.values()), None)
        except Exception:
            ipod = None
        self.sync_action.setText(f"Sync “{self._device_name(ipod)}”" if ipod else "Sync Device")
        syncing_this = self._sync_worker is not None and ipod is not None \
            and self._sync_ipod.key == ipod.key
        self.sync_action.setEnabled(ipod is not None and not syncing_this)
        busy_ipod = self._sync_ipod.key if self._sync_worker is not None else None
        ejectable = [k for k in self._players if k != busy_ipod] + \
                    [k for k in self._discs if k != self._import_key]
        self.eject_action.setEnabled(bool(ejectable))
        disc = any(k.startswith("cd:") for k in ejectable)
        self.eject_action.setText("Eject Disc" if disc or not ejectable else
                                  "Eject Phone" if ejectable[0].startswith("android:") else
                                  "Eject iPod")
        playing = self.player.current is not None
        for action in (self.next_action, self.previous_action, self.current_song_action):
            action.setEnabled(playing)
        on_list = self.views.currentWidget() not in (self.device_page, self.cd_page)
        self.play_action.setEnabled(playing or (on_list and self.model.rowCount() > 0))

    def _file_menu_closed(self):
        # Re-enable after the menu closes so the keyboard shortcuts always work
        # (each one checks for a selection itself).
        for action in (self.info_action, self.reveal_action, self.from_selection_action,
                       self.duplicates_action, self.missing_action, self.edit_smart_action):
            action.setEnabled(True)

    def _reveal_selected(self):
        tracks = [t for t in self._selected_tracks() if t is not None]
        if tracks and find_file(tracks[0].get("location")):
            self._show_in_file_manager(tracks[0])

    def _new_playlist_from_selection(self):
        """A new playlist holding the selected songs, named "Artist - Album" if
        they're all from one album, then its name editor opens."""
        tracks = [t for t in self._selected_tracks() if t is not None]
        if not tracks:
            return
        self._show_playlists()
        playlist_id = library.create_playlist(self.conn, library.playlist_name_for(tracks))
        library.add_to_playlist(self.conn, playlist_id, [t["id"] for t in tracks])
        self._current_source = ("playlist", playlist_id)
        self.reload_library()
        self.sidebar.rename_source(("playlist", playlist_id))

    def _move_playlist(self, playlist_id: int, folder_id):
        """A playlist dragged onto a folder (or out of one, onto PLAYLISTS)."""
        if library.move_playlist(self.conn, playlist_id, folder_id):
            self.reload_library()

    def _new_folder(self):
        self._show_playlists()
        folder_id = library.create_folder(self.conn)
        self.reload_library()                   # (a folder is never a screen of its own)
        self.sidebar.rename_source(("playlist", folder_id))

    # ---- Add File / Add Folder ----------------------------------------------------

    def _add_file(self):
        patterns = " ".join(f"*{e}" for e in sorted(add_files.SUPPORTED))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add To Library", self.settings.value("add_folder", os.path.expanduser("~")),
            f"Music and videos ({patterns});;All files (*)")
        if paths:
            self.settings.setValue("add_folder", os.path.dirname(paths[0]))
            self._add_paths(paths)

    def _add_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Add To Library", self.settings.value("add_folder", os.path.expanduser("~")))
        if folder:
            self.settings.setValue("add_folder", os.path.dirname(folder))
            self._add_paths([folder])

    def _add_paths(self, paths: list[str]):
        """Add files and folders in the background; progress (and the file it's
        on) shows in the Now Playing display, with ✕ to stop. What's added so
        far is kept, and adding the same folder again carries on from there."""
        if self._add_worker is not None:
            QMessageBox.information(self, "Add To Library",
                                    "LuxTunes is still adding files. Wait for it to finish, "
                                    "or stop it with ✕ in the display.")
            return
        from luxtunes.ui.add_worker import AddWorker
        # Adding while one of your playlists is shown adds to it too.
        playlist = self._current_playlist()
        self._add_playlist = playlist["id"] if playlist and library.is_user_playlist(playlist) \
            else None
        db_path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        worker = AddWorker(db_path, paths, self)
        self._add_worker = worker
        worker.searching.connect(
            lambda count: self.activity.update_task("add", None, f"Looking for music… {count:,} found",
                                                    None))
        worker.progress.connect(self._on_add_progress)
        worker.done.connect(self._on_add_done)
        worker.finished.connect(worker.deleteLater)
        self.activity.start_task("add", "Adding to Library", "Looking for music…", "Stop adding")
        worker.start()

    def _on_add_progress(self, done: int, total: int, path: str):
        from luxtunes.ui.add_worker import AddWorker
        self.activity.update_count("add", f"“{AddWorker.short_name(path)}”", done, total)

    def _stop_adding(self):
        if self._add_worker is not None:
            self.activity.set_stopping("device_add" if self._ipod_import_key else "add",
                                       "Stopping…")
            self._add_worker.stop()

    def _on_add_done(self, result):
        self._add_worker = None
        if self._add_playlist is not None and result.added:
            library.add_to_playlist(self.conn, self._add_playlist, result.added)
        self._add_playlist = None
        self.reload_library()
        self.show_source(self._current_source or SOURCE_MUSIC)
        added = len(result.added)
        items = f"{added:,} item{'s' if added != 1 else ''}"
        skipped = len(result.already)
        skipped_text = (f"{skipped:,} file{'s were' if skipped != 1 else ' was'} skipped because "
                        f"{'they are' if skipped != 1 else 'it is'} already in your library.")
        if result.stopped:
            message = f"Adding stopped: {items} added. Add the folder again to carry on."
        elif added:
            message = f"Added {items} to your library."
        elif skipped and not result.failed:
            message = "Those items are already in your library."
        else:
            message = "Nothing was added."
        self._task_finished("add", message)
        self.statusBar().showMessage(message, 8000)
        if result.failed:
            QMessageBox.warning(
                self, "Add To Library",
                (f"{message} {skipped_text}\n\n" if skipped else "")
                + f"{len(result.failed):,} file(s) couldn't be added:\n\n"
                + "\n".join(result.failed[:20])
                + ("\n…" if len(result.failed) > 20 else ""))
        elif skipped:
            QMessageBox.information(self, "Add To Library",
                                    (f"Added {items} to your library. " if added else "")
                                    + skipped_text)

    # ---- Create MP3 / AAC Version ------------------------------------------------------

    def _create_mp3_versions(self, tracks: list[dict]):
        self._create_audio_versions(tracks, "mp3")

    def _create_audio_versions(self, tracks: list[dict], to: str = "mp3"):
        name = {"mp3": "MP3", "aac": "AAC"}[to]
        title = f"Create {name} Version"
        ffmpeg = convert.ffmpeg_path()
        if ffmpeg is None:
            QMessageBox.warning(
                self, title,
                f"Creating {name} versions needs FFmpeg, which isn't installed.\n\n"
                "Install it from a terminal with:\n    sudo apt install ffmpeg\n\n"
                "then try again.")
            return
        progress = QProgressDialog("", "Stop", 0, len(tracks), self)
        progress.setWindowTitle(title)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        made, problems, converted = 0, [], []
        for done, track in enumerate(tracks):
            progress.setValue(done)
            _set_progress_text(progress, f"Converting “{track.get('name')}”…")
            source = find_file(track.get("location"))
            if source is None:
                problems.append(f"{track.get('name')}: file not found")
                continue
            source_track = library.load_track(self.conn, track["id"]) or track
            target = str(convert.target_for(source, to))
            process = subprocess.Popen(
                convert.command(ffmpeg, source, target, source_track.get("sample_rate"), to,
                                convert.bit_rate_for(source_track, to)),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            while process.poll() is None:        # keep the window responsive meanwhile
                QApplication.processEvents()
                if progress.wasCanceled():
                    process.kill()
                    process.wait()
                    break
                time.sleep(0.03)
            if progress.wasCanceled():
                convert.remove_partial(target)
                break
            error = process.stderr.read().decode(errors="replace").strip()
            if process.returncode != 0:
                convert.remove_partial(target)
                problems.append(f"{track.get('name')}: {error.splitlines()[-1] if error else 'FFmpeg failed'}")
                continue
            try:
                converted.append((source_track, convert.finish(self.conn, source_track, source,
                                                               target)))
                made += 1
            except (OSError, ValueError, TagError) as problem:
                problems.append(f"{track.get('name')}: {problem}")
        progress.setValue(len(tracks))
        self._delete_originals(converted, title)
        if made:
            self.reload_library()
            self.show_source(self._current_source or SOURCE_MUSIC)
            self.statusBar().showMessage(
                f"Created {made} {name} version{'s' if made != 1 else ''}.", 6000)
        if problems:
            QMessageBox.warning(self, title,
                                "Some files couldn't be converted:\n\n" + "\n".join(problems[:20]))

    def _create_ipod_versions(self, tracks: list[dict]):
        """Right-click → Create iPod Version: an .m4v copy of each movie or
        episode that the iPod can play, added to the library beside it."""
        ffmpeg = convert.ffmpeg_path()
        if ffmpeg is None:
            QMessageBox.warning(
                self, "Create iPod Version",
                "Creating iPod versions needs FFmpeg, which isn't installed.\n\n"
                "Install it from a terminal with:\n    sudo apt install ffmpeg\n\n"
                "then try again.")
            return
        import threading
        progress = QProgressDialog("", "Stop", 0, 100 * len(tracks), self)
        progress.setWindowTitle("Create iPod Version")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        made, problems, converted = 0, [], []
        for done, track in enumerate(tracks):
            source = find_file(track.get("location"))
            if source is None:
                problems.append(f"{track.get('name')}: file not found")
                continue
            source_track = library.load_track(self.conn, track["id"]) or track
            target = str(convert.ipod_video_target(source))
            process = subprocess.Popen(convert.ipod_video_command(ffmpeg, source, target),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True)
            position = [0]                       # ms converted so far, from FFmpeg's -progress

            def read_progress(out=process.stdout, at=position):
                for line in out:
                    if line.startswith("out_time_ms="):
                        try:
                            at[0] = int(line.split("=", 1)[1]) // 1000
                        except ValueError:
                            pass

            threading.Thread(target=read_progress, daemon=True).start()
            length = source_track.get("total_time") or 0
            label = f"Converting “{track.get('name')}”"
            if len(tracks) > 1:
                label += f" ({done + 1} of {len(tracks)})"
            while process.poll() is None:            # the window stays responsive
                share = min(99, position[0] * 100 // length) if length else 0
                _set_progress_text(progress, f"{label}… {share}%" if length else f"{label}…")
                progress.setValue(100 * done + share)
                QApplication.processEvents()
                if progress.wasCanceled():
                    process.kill()
                    process.wait()
                    break
                time.sleep(0.05)
            if progress.wasCanceled():
                convert.remove_partial(target)
                break
            error = process.stderr.read().strip()
            if process.returncode != 0:
                convert.remove_partial(target)
                problems.append(f"{track.get('name')}: "
                                f"{error.splitlines()[-1] if error else 'FFmpeg failed'}")
                continue
            try:
                converted.append((source_track, convert.finish_video(self.conn, source_track,
                                                                     target)))
                made += 1
            except (OSError, ValueError, TagError) as problem:
                problems.append(f"{track.get('name')}: {problem}")
        progress.setValue(100 * len(tracks))
        self._delete_originals(converted, "Create iPod Version")
        if made:
            self.reload_library()
            self.show_source(self._current_source or SOURCE_MUSIC)
            self.statusBar().showMessage(
                f"Created {made} iPod version{'s' if made != 1 else ''}.", 6000)
        if problems:
            QMessageBox.warning(self, "Create iPod Version",
                                "Some videos couldn't be converted:\n\n" + "\n".join(problems[:20]))

    def _delete_originals(self, converted: list[tuple[dict, int]], title: str):
        """Preferences → Advanced → Delete original after conversion: each
        original's file goes to the Trash and its converted copy takes its
        place in the library. If the file can't go to the Trash, the original
        stays (both are kept) and you're told why."""
        if not converted or not convert.delete_original(self.conn):
            return
        copies = {original["id"]: copy_id for original, copy_id in converted}
        kept = []
        for original, copy_id in converted:
            failure = trash.move_to_trash(original.get("location"))
            if failure is None:
                self.player.forget_tracks({original["id"]})
                convert.replace_original(self.conn, original["id"], copy_id)
            else:
                kept.append((original, *failure))
        if kept:
            deleted = self._report_trash_failures(
                kept, title,
                f"The converted copies were made, but {len(kept):,} original"
                f"{'s' if len(kept) != 1 else ''} could not be deleted, so "
                f"{'they stay' if len(kept) != 1 else 'it stays'} in your library too.")
            for original in deleted:
                self.player.forget_tracks({original["id"]})
                convert.replace_original(self.conn, original["id"], copies[original["id"]])

    # ---- Radio (PLAYING → Radio; core/radio.py picks the songs) -------------------------

    def _start_radio(self, kind: str, track: dict):
        """Right-click → Start Radio → From This Song / Album / Artist: a new radio
        replaces the old one, is shown, and starts playing."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            started = radio.start(self.conn, kind, track)
        finally:
            QApplication.restoreOverrideCursor()
        self._play_new_radio(started)

    def _open_mix(self, mix_id: int):
        """RADIO MIXES → a saved mix: it becomes the current radio, with its own
        songs as they were (it keeps growing as it plays), shown under PLAYING →
        Radio Mix. A mix whose song is gone only says so."""
        mix = radio.load_mix(self.conn, mix_id)
        playing = radio.current_mix(self.conn)
        if mix is not None and playing is not None and playing["id"] == mix_id:
            self._show_new_radio()                   # it is the current radio: just shown
            return
        if mix is None or mix["seed"] is None:
            if mix is not None:
                self.statusBar().showMessage("Its song is no longer in the library.", 6000)
            self.sidebar.blockSignals(True)
            if not self.sidebar.select_source(self._current_source or SOURCE_MUSIC):
                self.sidebar.clearSelection()
            self.sidebar.blockSignals(False)
            if mix is None:
                self.reload_library()
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            started = radio.start_mix(self.conn, mix_id)
        finally:
            QApplication.restoreOverrideCursor()
        if started is None:
            return
        if self._playing_source == SOURCE_RADIO:
            self._playing_source = None              # (the old mix's song plays on)
        self._show_new_radio()

    def _show_new_radio(self):
        """Another radio is the current one: shown under PLAYING → Radio Mix,
        from the top."""
        self._current_source = None                  # a new radio: no search, from the top
        self.sidebar.select_source(SOURCE_RADIO)
        if self._current_source != SOURCE_RADIO:     # (Radio was already selected)
            self.show_source(SOURCE_RADIO)

    def _play_new_radio(self, started):
        """A radio just started: shown under PLAYING → Radio Mix, playing from the top."""
        self._show_new_radio()
        if len(started.track_ids) <= 1:
            self.statusBar().showMessage(
                "Not many related songs were found. Giving songs a genre helps Radio Mix find more.", 8000)
        if self.model.rowCount():
            self._play_row(0)

    def _radio_changed(self):
        """The radio's songs changed: what plays next follows, and the list on show."""
        if self._playing_source == SOURCE_RADIO and self.player.current is not None:
            self.player.rescope(radio.tracks(self.conn))
        if self._current_source == SOURCE_RADIO:
            self.show_source(SOURCE_RADIO)

    def _top_up_radio(self):
        """Near the end of the radio: more related songs are added, so it keeps going."""
        if self._playing_source != SOURCE_RADIO or self.player.remaining() > radio.TOP_UP_WHEN:
            return
        if radio.extend(self.conn):
            self._radio_changed()

    def _remove_from_radio(self, track_ids: list[int]):
        """Off the radio (Delete, Remove from Radio, or ⊘): counts as not
        interested (a dislike). The song playing is skipped first."""
        playing = self.player.current
        for track_id in track_ids:
            radio.set_opinion(self.conn, track_id, -1)
        radio.remove(self.conn, track_ids)
        if playing is not None and playing["id"] in track_ids and self._playing_source == SOURCE_RADIO:
            self.player.next()                       # counts as a skip
        self._radio_changed()

    def _on_radio_opinion(self, track: dict, which: str):
        """♥ or ⊘ clicked. Clicking the one already chosen sets the song back to neutral."""
        now = track.get("radio_opinion") or 0
        if which == "like":
            opinion = 0 if now > 0 else 1
        else:
            opinion = 0 if now < 0 else -1
        radio.set_opinion(self.conn, track["id"], opinion)
        if self._current_source == SOURCE_RADIO_LIKES:
            self.show_source(SOURCE_RADIO_LIKES)
        elif opinion < 0:
            self._remove_from_radio([track["id"]])   # not interested: skip it, take it off
        else:
            self.model.update_track(track["id"], {"radio_opinion": opinion})

    def _save_radio(self):
        """Save Mix: the current radio is kept under RADIO MIXES (once: saving it
        again only says it is saved)."""
        mix_id, created = radio.save_mix(self.conn)
        if mix_id is None:
            return
        if not created:
            self.statusBar().showMessage("This Radio Mix is already saved.", 6000)
        self.reload_library()
        self.radio_bar.set_saved(True)

    def _refresh_radio(self, discover: bool | None = None):
        """Refresh (a new mix from the same start), or Discover turned on or off.
        The song playing carries on."""
        if radio.current(self.conn) is None:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            radio.refresh(self.conn, discover)
        finally:
            QApplication.restoreOverrideCursor()
        if discover is not None:
            radio.set_mix_discover(self.conn, discover)    # a saved mix keeps Discover
        self._radio_changed()

    def _show_radio_likes(self):
        """View → Radio Likes & Dislikes (it has no sidebar item)."""
        self.sidebar.blockSignals(True)
        self.sidebar.clearSelection()
        self.sidebar.blockSignals(False)
        self.show_source(SOURCE_RADIO_LIKES)

    def _back_to_radio(self):
        """Likes & Dislikes → Back to Radio Mix."""
        self.sidebar.select_source(SOURCE_RADIO)
        if self._current_source != SOURCE_RADIO:     # (the sidebar already had it selected)
            self.show_source(SOURCE_RADIO)

    # ---- Display Duplicates -------------------------------------------------------

    @staticmethod
    def _duplicate_key(track: dict) -> tuple:
        return ((track.get("name") or "").strip().casefold(),
                (track.get("artist") or "").strip().casefold())

    EXACT_SECONDS = 2        # Exact duplicates: lengths at most this far apart

    @classmethod
    def exact_duplicate_ids(cls, tracks: list[dict]) -> set[int]:
        """Songs that share their name, artist, and album with another song whose
        length is within EXACT_SECONDS of theirs (or either length is unknown)."""
        groups: dict[tuple, list[dict]] = {}
        for t in tracks:
            key = cls._duplicate_key(t) + ((t.get("album") or "").strip().casefold(),)
            groups.setdefault(key, []).append(t)
        found = set()
        limit = cls.EXACT_SECONDS * 1000
        for group in groups.values():
            for i, a in enumerate(group):
                for b in group[i + 1:]:
                    length_a, length_b = a.get("total_time") or 0, b.get("total_time") or 0
                    if not length_a or not length_b or abs(length_a - length_b) <= limit:
                        found.update((a["id"], b["id"]))
        return found

    def _display_duplicates(self, exact: bool = False):
        """Show only songs that share their name and artist with another song
        in this list (or exact duplicates only), until Display All is clicked
        (or another list is chosen)."""
        if self._dup_ids is not None or self._showing_missing:
            return
        if self._drilled:
            self._leave_drill(show_grid=self.view_mode == "grid")
        header = self.table.horizontalHeader()
        # Display All puts your own sort back (Duplicates' by-name sort is its own).
        self._sort_before_duplicates = (header.sortIndicatorSection(), header.sortIndicatorOrder())
        self._show_duplicates(exact)
        if self.view_mode != "grid":
            self._automatic_sort = True               # not a sort you chose for this screen
            self.table.sortByColumn(NAME_COLUMN, Qt.SortOrder.AscendingOrder)   # pairs side by side
            self._automatic_sort = False
        self.dup_bar.show()
        self._update_summary()

    def _show_duplicates(self, exact: bool):
        self._exact_duplicates = exact
        self.filter_label.setText("Displaying Exact Duplicates" if exact
                                  else "Displaying Duplicates")
        self.exact_button.setText("Display All Duplicates" if exact
                                  else "Display Exact Duplicates")
        self.exact_button.show()
        tracks = self.model.all_tracks()
        if exact:
            self._dup_ids = self.exact_duplicate_ids(tracks)
        else:
            counts = Counter(self._duplicate_key(t) for t in tracks)
            self._dup_ids = {t["id"] for t in tracks if counts[self._duplicate_key(t)] > 1}
        self.model.set_id_filter(self._dup_ids)

    def _toggle_exact_duplicates(self):
        """Display Exact Duplicates / Display All Duplicates, under the list."""
        if self._dup_ids is None:
            return
        if self._drilled:
            self._leave_drill(show_grid=self.view_mode == "grid")
        self._show_duplicates(not self._exact_duplicates)
        self._update_summary()

    def _display_all(self):
        if self._showing_missing:
            self._end_duplicates()
            self._current_source = None
            if not self.sidebar.select_source(SOURCE_MUSIC):
                self.show_source(SOURCE_MUSIC)
            return
        if self._dup_ids is None:
            return
        self._end_duplicates()
        if self._drilled:
            self._leave_drill(show_grid=self.view_mode == "grid")
        else:
            self.model.set_id_filter(None)
        before = getattr(self, "_sort_before_duplicates", None)
        if before is not None and self.view_mode != "grid":
            column, order = before
            self._automatic_sort = True               # (not a new sort you chose)
            self.table.sortByColumn(column, order)
            self._automatic_sort = False
        self._sort_before_duplicates = None
        self._update_summary()

    def _end_duplicates(self):
        """Turn off Display Duplicates / Display Missing (hides the banner)."""
        self._dup_ids = None
        self._showing_missing = False
        self.dup_bar.hide()

    # ---- Display Missing ------------------------------------------------------------

    def _on_play_problem(self, track: dict, message: str):
        if not track.get("_home_item"):
            self._broken_ids.add(track["id"])
        self.statusBar().showMessage(f"Could not play “{track.get('name')}”: {message}", 5000)

    def library_problems(self) -> dict[int, str]:
        """Every song or movie with a problem, and what it is: its file can't be
        found, its edits couldn't be saved into the file, or it wouldn't play."""
        problems = {}
        for track in library.load_tracks(self.conn):
            if find_file(track.get("location")) is None:
                problems[track["id"]] = "File not found"
            elif track["id"] in self._broken_ids:
                problems[track["id"]] = "Could not be played"
            elif track.get("tags_dirty"):
                problems[track["id"]] = "Edits not saved to the file"
        return problems

    def _display_missing(self):
        """Show every song and movie whose file is missing or has a problem,
        with the banner at the bottom; Display All goes back to Music."""
        if self._showing_missing:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            problems = self.library_problems()
        finally:
            QApplication.restoreOverrideCursor()
        if not problems:
            QMessageBox.information(self, "Display Missing",
                                    "Every song and movie in your library has its file, "
                                    "and none have problems.")
            return
        if self._drilled:
            self._leave_drill(show_grid=False)
        if self._showing_device_page():
            self.views.setCurrentIndex(1 if self.view_mode == "grid" else 0)
            self.search.show()
        self._end_duplicates()
        tracks = library.load_tracks_by_ids(self.conn, list(problems))
        for track in tracks:
            track["_problem"] = problems[track["id"]]
        self.sidebar.blockSignals(True)
        self.sidebar.clearSelection()
        self.sidebar.blockSignals(False)
        self._current_source = ("view", "missing")
        self.model.set_tracks(tracks, ARTIST_COLUMN)
        for track_id, problem in problems.items():
            if problem == "File not found":
                self.model.set_missing(track_id, True)          # the "!" marker
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.search.setPlaceholderText("Search Missing")
        self._showing_missing = True
        self.radio_bar.hide()
        self.podcast_bar.hide()
        self.filter_label.setText("Displaying Missing")
        self.exact_button.hide()
        self.dup_bar.show()
        missing = sum(1 for p in problems.values() if p == "File not found")
        others = len(problems) - missing
        message = f"{missing:,} item{'s' if missing != 1 else ''} with no file"
        if others:
            message += f", {others:,} with other problems"
        self.statusBar().showMessage(message + ". Hover over a song's name to see what is wrong.", 10000)
        self._update_summary()

    # ---- View Options (Ctrl+J) ----------------------------------------------------

    def _show_view_options(self):
        item = self.sidebar.currentItem()
        name = item.text(0) if item is not None else "Music"
        icon = item.icon(0) if item is not None else None
        shown = {i for i in range(len(COLUMNS)) if not self.table.isColumnHidden(i)}
        dialog = ViewOptionsDialog(name, icon, shown, self)
        if dialog.exec():
            chosen = dialog.shown_columns()
            for index in dialog.boxes:
                if (index in chosen) != (index in shown):
                    self._set_column_shown(index, index in chosen)

    # ---- Play Recent ----------------------------------------------------------------

    def _remember_recent(self, track_id: int):
        self._recent = [track_id] + [i for i in self._recent if i != track_id][:9]
        self.settings.setValue("recent_tracks", self._recent)

    def _media_icon(self, movie: bool) -> QIcon:
        """A small music note or film strip, drawn in the menu's text color."""
        color = self.palette().color(QPalette.ColorRole.Text)
        pixmap = QPixmap(16, 16)
        pixmap.fill(QColor(0, 0, 0, 0))
        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if movie:
                painter.setPen(color)
                painter.setBrush(color)
                painter.drawRect(2, 2, 11, 11)
                painter.setBrush(self.palette().color(QPalette.ColorRole.Base))
                for y in (3, 6, 9, 12):
                    painter.drawRect(3, y, 1, 1)
                    painter.drawRect(11, y, 1, 1)
            else:
                font = painter.font()
                font.setPixelSize(15)
                painter.setFont(font)
                painter.setPen(color)
                painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "♫")
        finally:
            painter.end()
        return QIcon(pixmap)

    def _fill_recent_menu(self):
        self.recent_menu.clear()
        tracks = library.load_tracks_by_ids(self.conn, self._recent)
        if not tracks:
            self.recent_menu.addAction("No Recent Songs").setEnabled(False)
            return
        icons = {False: self._media_icon(False), True: self._media_icon(True)}
        for track in tracks:
            self.recent_menu.addAction(icons[track.get("media_kind") in VIDEO_KINDS],
                                       track.get("name") or "Untitled",
                                       lambda t=track: self._play_recent(t))

    def _play_recent(self, track: dict):
        """Play a recent song: from the list on screen if it's in it (so play
        carries on from there), otherwise on its own."""
        row = self.model.row_of(track["id"])
        if row >= 0 and self._current_source != SOURCE_UP_NEXT:
            self._play_row(row)
        else:
            self._playing_source = None
            self._play_follows_search = False
            self.player.play_queue([track], 0)

    # ======================================================================
    # Artwork & appearance
    # ======================================================================

    def _refresh_artwork(self):
        selected = self.model.track_at(self.table.currentIndex().row())
        if self.player.current is not None and (self._art_mode == "playing" or selected is None):
            track = self.player.current
        else:
            track = selected
        if track is None:
            self.art.set_image(None)
        elif find_file(track.get("location")) is None:
            self.art.set_image(None, "Artwork Not\nAvailable")  # the file is missing
        else:
            caption = " — ".join(t for t in (track.get("album") or track.get("name"),
                                              track.get("album_artist") or track.get("artist")) if t)
            self.art.set_image(artwork.read_embedded_artwork(find_file(track.get("location"))),
                               caption=caption)
        self.art_thumb.set_picture(self.art.picture())
        self.art_corner.place()                  # the picture's size can change the art's

    def _set_sidebar_visible(self, visible: bool, remember: bool = True):
        """The playlists button at the top left (and View → Show Playlists):
        hide the playlists column so the list gets the room, or bring it back.
        The opened art lives in that column, so while it's hidden the art is
        the thumbnail (which still opens the Pop-Out Player); shown again, the
        art is as large as it was."""
        visible = bool(visible)
        self.left_panel.setVisible(visible)
        if remember:
            self.settings.setValue("sidebar_visible", visible)
        if self.show_sidebar_action.isChecked() != visible:
            self.show_sidebar_action.setChecked(visible)
        self.art_corner.place()
        self._update_art_thumb()
        self._refresh_sidebar_arrow()

    def _update_art_thumb(self):
        """The thumbnail shows unless the opened art is showing in its place."""
        self.art_thumb.setVisible(not (self.art_corner.open and not self.left_panel.isHidden()))

    def _refresh_sidebar_arrow(self):
        shown = not self.left_panel.isHidden()
        colors = theme.current
        self.sidebar_toggle.setIcon(line_icons.tab_icon("sidebar", colors["text_dim"],
                                                        colors["tab_on_text"], 20))
        self.sidebar_toggle.setChecked(shown)
        tip = "Hide the playlists" if shown else "Show the playlists"
        self.sidebar_toggle.setToolTip(tip)
        self.sidebar_toggle.setAccessibleName(tip)

    def _refresh_art_arrow(self):
        """The arrows that show in the art's corner under the pointer."""
        self.art_thumb.resize_button.setIcon(line_icons.icon("grow", "#FFFFFF", 14))
        self.art.shrink_button.setIcon(line_icons.icon("shrink", "#FFFFFF", 14))

    # ---- The playing song, beside the art (bottom left) -------------------------------

    def _show_now_playing(self, track: dict | None):
        """Its name, then its artist and album: those two go to that artist or
        album (Music, Grid view) when clicked, for songs in Music."""
        from luxtunes.ui.formatting import name_with_featured
        music = track is not None and (track.get("media_kind") or "music") == "music" \
            and track.get("id") is not None
        self.now_title.setText(name_with_featured(track) if track else "")
        self.now_artist.setText((track.get("artist") or "") if track else "")
        self.now_album.setText((track.get("album") or "") if track else "")
        self.now_title.set_link("Go to Current Song" if track else None)
        self.now_artist.set_link("Go To Artist" if music and track.get("artist") else None)
        self.now_album.set_link("Go To Album" if music and track.get("album") else None)

    def _go_to_playing(self, grouping: str):
        """The playing song's artist or album, clicked: open it as Go To does."""
        track = self.player.current
        if track is None or (track.get("media_kind") or "music") != "music":
            return
        if grouping == "artists":
            names = [name for name in grid_artists(track) if name]
            if not names:
                return
            self._go_to_group("artists", names[0].casefold())
        else:
            self._go_to_group("albums", album_key(track))

    # ---- Up Next and Radio Mix (bottom right), Devices (top left) ----------------------

    def _refresh_up_next_tip(self):
        count = len(self.player.up_next)
        tip = f"Up Next ({count})" if count else "Up Next"
        self.up_next_button.setToolTip(tip)
        self.up_next_button.setAccessibleName(tip)

    def _open_devices(self):
        """Devices (top left): the device last shown, or the first one. A menu
        of them instead when there is more than one and either there is no
        room for a button for each beside Devices, or Network Device is one of
        them (it never has a button of its own)."""
        keys = [key for key, _ in self._device_list]
        if len(keys) > 1 and (not self.device_strip.items_shown or NETWORK_DEVICE in keys):
            self._update_library_tabs()          # (a click toggled it: as it was)
            menu = self._devices_menu()
            menu.exec(self.devices_button.mapToGlobal(QPoint(0, self.devices_button.height())))
            return
        key = self._last_device if self._last_device in keys else (keys[0] if keys else None)
        if key is None:
            self._update_library_tabs()
            return
        self._pick_library_tab(("device", key))

    @staticmethod
    def _device_shape(key: str) -> str:
        """The line icon for a device: an iPod, a phone, or a CD."""
        if key.startswith("cd:"):
            return "disc"
        if key.startswith("android:") or key.startswith(NETWORK_PREFIX):
            return "smartphone"
        return "ipod"

    def _device_item_menu(self, key: str, where):
        """Right-click a device's button at the top left: what its screen's ⋯ has."""
        menu = QMenu(self)
        if self._fill_source_menu(menu, ("device", key)):
            menu.exec(where)

    def _devices_menu(self) -> QMenu:
        """Devices, when the top bar has no room for a button for each device,
        or with Network Device: a menu of them (the one on show ticked,
        "Syncing…" beside a busy one; Network Device last)."""
        menu = QMenu(self)
        current = self._current_source
        for key, name in self._device_list:
            if key == NETWORK_DEVICE and not menu.isEmpty():
                menu.addSeparator()
            busy = self.sidebar.is_busy(key)
            text = name + (" (Importing…)" if busy and key.startswith("cd:") else
                           " (Syncing…)" if busy else "")
            action = menu.addAction(self._device_icon(key), text.replace("&", "&&"),
                                    lambda k=key: self._pick_library_tab(("device", k)))
            action.setCheckable(True)
            action.setChecked(current == ("device", key))
        return menu

    def _device_icon(self, key: str) -> QIcon:
        if key.startswith("cd:"):
            return cd_icon()
        if key.startswith("android:") or key.startswith(NETWORK_PREFIX):
            return phone_icon()
        return device_icon()

    def _on_screen_buttons_changed(self):
        """A screen's buttons were shown or hidden: the bar under the list is
        there while any are, and the stats say what is shown."""
        if hasattr(self, "screen_bar"):
            wanted = any(not group.isHidden()
                         for group in (self.dup_bar, self.radio_bar, self.podcast_bar,
                                       self.up_next_bar, self.cd_page.actions))
            if self.screen_bar.isHidden() == wanted:
                self.screen_bar.setVisible(wanted)
        self._refresh_stats()

    UP_NEXT_EMPTY = ("Up Next is empty.\n\nRight-click songs and choose Add to Queue to play "
                     "them next, or Add to End of Queue. You can also drag songs onto the Up Next "
                     "button.")
    RADIO_EMPTY = "No Radio Mix yet.\n\nRight-click a song and choose Start Radio Mix."

    def _refresh_empty_note(self):
        """Up Next or Radio Mix with nothing in it (and no search hiding it):
        how to fill it, in the middle of the list. (And Up Next's Clear button,
        while something is queued.)"""
        if not hasattr(self, "empty_note"):
            return
        source = self._current_source
        queued = source == SOURCE_UP_NEXT and bool(self.player.up_next)
        if self.up_next_bar.isHidden() == queued:
            self.up_next_bar.setVisible(queued)
        text = ""
        if self.model.rowCount() == 0 and not self.search.text() \
                and not self._showing_device_page():
            text = {SOURCE_UP_NEXT: self.UP_NEXT_EMPTY,
                    SOURCE_RADIO: self.RADIO_EMPTY}.get(source, "")
        self.empty_note.setText(text)
        self.empty_note.setVisible(bool(text))
        if text:
            self._place_empty_note()

    def _place_empty_note(self):
        width = min(420, max(200, self.views.width() - 80))
        height = self.empty_note.heightForWidth(width)
        self.empty_note.setGeometry((self.views.width() - width) // 2,
                                    max(0, (self.views.height() - height) // 2), width, height)
        self.empty_note.raise_()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "views", None) and event.type() == QEvent.Type.Resize \
                and self.empty_note.isVisible():
            self._place_empty_note()
        return super().eventFilter(obj, event)

    def _refresh_screen_header(self):
        """The top bar follows the screen: Devices, and the chosen tab."""
        source = self._current_source
        if source and source[0] == "device":
            self._last_device = source[1]
            if not self.devices_button.isVisible() and self._device_list:
                self.devices_button.show()
                self.top_sizer.fit()
        self.top_bar.update()              # (the chosen tab's accent is drawn by the bar)

    def _rename_device(self, source):
        """⋯ → Rename… for an iPod or phone."""
        from PySide6.QtWidgets import QInputDialog
        old = next((name for key, name in self._device_list if key == source[1]), "")
        name, ok = QInputDialog.getText(self, "Rename", "Name:", text=old)
        if ok and name.strip() and name.strip() != old:
            self._on_device_renamed(source[1], name.strip())

    # ---- The Home Library (Home, top left) -------------------------------------------
    # Only while this library is connected to a Home Library (Preferences → Network):
    # the Home tab, its page (home_page.py), and the ⌂ column.

    def _refresh_home_tab(self):
        wanted = self.home_sync.enabled()
        if self.home_button.isHidden() == wanted:
            self.home_button.setVisible(wanted)
            self.top_sizer.fit()
        if not wanted and self._home_shown:
            self._leave_home()
        self._restore_home_column()
        if self._home_shown:
            self._show_home_state()

    def _restore_home_column(self):
        """The ⌂ column: never there unless the songs here are linked with a
        Home Library; shown the first time they are."""
        index = COLUMN_INDEX["home"]
        if not self.home_sync.linked():
            self.table.setColumnHidden(index, True)
        elif not self.settings.value("home_column_offered", False, type=bool):
            self.settings.setValue("home_column_offered", True)
            self._set_column_shown(index, True)

    def _toggle_home(self):
        if self._home_shown:
            self._leave_home()
        else:
            self._show_home()

    def _show_home(self):
        if not self.home_sync.enabled() or self.showing_video():
            self._update_library_tabs()
            return
        source = self._current_source
        self._home_shown = True
        self.home_page.set_section(source[1] if source and source[0] == "library" else "music")
        self.body.setCurrentWidget(self.home_page)
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.search.setPlaceholderText("Search Home Library")
        self.search.setEnabled(True)
        self.search.show()
        self.home_page.set_filter("")
        self._update_view_buttons()
        self._update_library_tabs()
        self._show_home_state()
        self.home_page.show_loading()
        self.home_sync.load_library(self.home_page.version)
        self.home_sync.tick()

    def _leave_home(self, show: bool = True):
        if not self._home_shown:
            return
        self._home_shown = False
        self.body.setCurrentWidget(self.splitter)
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.model.set_filter("")
        self._update_view_buttons()
        if show:
            self.show_source(self._current_source or SOURCE_MUSIC)
        self._update_library_tabs()

    def _show_home_state(self):
        sync = self.home_sync
        state = "Sending…" if sync.busy else sync.last_result
        if sync.reachable is False:
            state = "Cannot be reached right now"
        if not sync.linked():
            state = "Not linked yet: Edit → Preferences… → Network → Connect Again…"
        self.home_page.set_state(sync.name(), state)

    def _home_have(self) -> set[str]:
        """The Home Library's items that are in the library here: those songs
        here are linked to (home_library.local_tracks_for)."""
        return {r[0] for r in self.conn.execute(
            "SELECT home_id FROM tracks WHERE home_id IS NOT NULL")}

    def _home_lists_have(self) -> set[str]:
        """The playlists and saved mixes here (their ids, the same on the Home
        Library for those sent to it or copied from it)."""
        return {r[0] for r in self.conn.execute(
            "SELECT persistent_id FROM playlists UNION SELECT persistent_id FROM radio_mixes")
            if r[0]}

    def _home_library_loaded(self, data: dict):
        self.home_page.set_library(data, self._home_have(), self._home_lists_have())
        self.home_page.update_items(self.home_sync.unsent)   # (being sent: shown as changed)
        self._show_home_state()
        pending, self._home_item_to_show = getattr(self, "_home_item_to_show", None), None
        if pending and self._home_shown:
            self._select_home_item(pending)

    def _go_to_home_item(self, item_id: str):
        """Ctrl+L for a song played from the Home tab: the Home tab, on it."""
        if not self._home_shown:
            self._home_item_to_show = item_id        # (once the Home Library's list is read)
            self._show_home()
            if not self._home_shown:
                self._home_item_to_show = None
            return
        self._select_home_item(item_id)

    def _select_home_item(self, item_id: str):
        searched = self.home_page.filter.text
        if self.home_page.select_item(item_id) and searched and not self.home_page.filter.text:
            self.search.blockSignals(True)           # (the search was left off to show it)
            self.search.clear()
            self.search.blockSignals(False)

    def _refresh_home_have(self):
        if self.home_page.loaded:
            self.home_page.set_have(self._home_have(), self._home_lists_have())

    def _refresh_home_column(self, track_ids=None):
        """Where songs are on the Home Library changed: the ⌂ column follows."""
        if track_ids is None:
            rows = self.conn.execute("SELECT id, home_id, home_send FROM tracks").fetchall()
        else:
            ids = list(track_ids)
            rows = []
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                rows += self.conn.execute(
                    f"SELECT id, home_id, home_send FROM tracks WHERE id IN "
                    f"({','.join('?' * len(chunk))})", chunk).fetchall()
        changes = {r[0]: {"home_id": r[1], "home_send": r[2], "_cells": None} for r in rows}
        self.model.update_many(changes)
        for window in self._playlist_windows:
            window.model.update_many(changes)
        self._refresh_home_have()
        if self._home_shown:
            self._show_home_state()

    def _home_states(self, track_ids) -> dict[int, str]:
        """{track id: "home", "sending", or "here"} (podcasts left out)."""
        from luxtunes.core import home_library
        found = {}
        ids = [i for i in track_ids if i is not None]
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            for row in self.conn.execute(
                    f"SELECT id, home_id, home_send, media_kind FROM tracks WHERE id IN "
                    f"({','.join('?' * len(chunk))})", chunk):
                if row["media_kind"] not in home_library.LEFT_OUT:
                    found[row["id"]] = home_library.status(dict(row))
        return found

    def _send_to_home(self, track_ids: list[int], then_delete: bool = False):
        with self.conn:
            self.conn.executemany("UPDATE tracks SET home_send = ? WHERE id = ? AND "
                                  "home_id IS NULL",
                                  [(2 if then_delete else 1, i) for i in track_ids])
        self._refresh_home_column(track_ids)
        self.home_sync.sync_now()

    def _send_details_home(self, track_ids: list[int]):
        """Right-click → Send Details to Home Library: every detail and the
        artwork of these songs go to the Home Library as they are here."""
        from luxtunes.core import home_library
        home_library.send_details(self.conn, track_ids)
        self.home_sync.sync_now()

    def _delete_from_home(self, tracks: list[dict]):
        """The library's right-click: songs here deleted from the Home Library
        (and so from here too)."""
        items = [r[0] for r in (self.conn.execute(
            "SELECT home_id FROM tracks WHERE id = ?", (t["id"],)).fetchone()
            for t in tracks) if r is not None and r[0]]
        self._delete_on_home(items, [], [t.get("name") for t in tracks])

    def _delete_home_items(self, items: list[dict]):
        """The Home tab's right-click: items deleted from the Home Library."""
        self._delete_on_home([i["id"] for i in items], [], [i.get("name") for i in items])

    def _delete_home_list(self, kind: str, entry: dict):
        self._delete_on_home([], [(kind, entry["id"])], [entry.get("name")])

    def _delete_on_home(self, items: list[str], lists: list, names: list):
        """Delete items and playlists or mixes (("playlist" or "mix", id)) from
        the Home Library, once asked. The Home Library keeps everything in the
        libraries linked to it, so those here are deleted here too, after."""
        if not (items or lists):
            return
        from luxtunes.core import home_library
        here = home_library.local_tracks_for(self.conn, items)
        lists_here = self._home_lists_have()
        lists_here = [entry for entry in lists if entry[1].upper() in
                      {i.upper() for i in lists_here}]
        name = names[0] if len(names) == 1 and names[0] else None
        if lists:
            kind = "playlist" if lists[0][0] == "playlist" else "Radio Mix"
            what = f"the {kind} “{name}”" if name else f"this {kind}"
            detail = ("It is also deleted from this computer. " if lists_here else "") + \
                "The songs in it stay."
        else:
            count = len(items)
            what = f"“{name}”" if count == 1 and name else \
                "this item" if count == 1 else f"these {count:,} items"
            detail = ("Its file goes" if count == 1 else "Their files go") + \
                " to the Trash on that computer."
            if here:
                n = len(here)
                detail += (" " + ("It is" if count == 1 else "They are" if n == count
                                  else "One of them is" if n == 1 else f"{n:,} of them are")
                           + " also deleted from this computer, and "
                           + ("its file goes" if n == 1 else "their files go") + " to the Trash.")
        box = QMessageBox(self)
        box.setWindowTitle("Delete from Home Library")
        box.setIcon(QMessageBox.Icon.Warning if here or lists_here else
                    QMessageBox.Icon.Question)
        box.setText(f"Delete {what} from the Home Library?")
        box.setInformativeText(detail)
        delete = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is not delete:
            return
        self.home_sync.delete_from_home(items, lists, then=self._deleted_on_home)

    def _deleted_on_home(self, gone: list[str], gone_lists: list, _problems: list[str]):
        """What the Home Library deleted is deleted here too (files to the Trash)."""
        from luxtunes.core import home_library
        ids = home_library.local_tracks_for(self.conn, gone)
        changed = False
        for kind, pid in gone_lists:
            table = "playlists" if kind == "playlist" else "radio_mixes"
            row = self.conn.execute(f"SELECT id FROM {table} WHERE upper(persistent_id) = ?",
                                    (pid.upper(),)).fetchone()
            if row is None:
                continue
            if kind == "playlist":
                library.delete_playlist(self.conn, row[0])
                if self._current_source == ("playlist", row[0]):
                    self._current_source = SOURCE_MUSIC
            else:
                radio.delete_mix(self.conn, row[0])
            changed = True
        failures = []
        if ids:
            tracks = [t for t in (library.load_track(self.conn, i) for i in ids) if t]
            self.player.forget_tracks(set(ids))
            for track in tracks:
                failure = trash.move_to_trash(track.get("location"))
                if failure is not None and failure[0] != trash.MISSING:
                    failures.append((track, *failure))
            library.delete_tracks(self.conn, ids)
            self._undo_stack.clear()             # (earlier steps may refer to these songs)
            self._redo_stack.clear()
            changed = True
        if changed:
            self.reload_library()
            self._refresh_home_have()
        if failures:
            self._report_trash_failures(
                failures, "Delete from Home Library",
                f"{len(failures):,} of the deleted items still "
                f"{'has its file' if len(failures) == 1 else 'have their files'} on this "
                "computer. They are no longer in your library.")

    def _copy_home_list(self, kind: str, entry: dict):
        """A Home Library playlist or Radio Mix copied here: its songs that are
        not here first (a smart playlist: its rules only)."""
        from luxtunes.core import home_library
        if kind == "mix":
            wanted = [entry.get("seed")] + list(entry.get("tracks") or [])
        else:
            wanted = [] if entry.get("smart") else list(entry.get("items") or [])
        have = {h.upper() for h in self._home_have()}
        names = {i["id"].upper(): i.get("name") for i in self.home_page.model.items}
        missing = [{"id": i, "name": names.get(i.upper())}
                   for i in dict.fromkeys(w for w in wanted if isinstance(w, str))
                   if i.upper() not in have]
        noun = "Radio Mix" if kind == "mix" else "playlist"
        if missing:
            n = len(missing)
            answer = QMessageBox.question(
                self, "Copy to My Library",
                f"Copy the {noun} “{entry.get('name')}” to My Library? "
                f"{'One of its songs is' if n == 1 else f'{n:,} of its songs are'} not on this "
                f"computer, and {'is' if n == 1 else 'are'} copied first.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes)
            if answer != QMessageBox.StandardButton.Yes:
                return

        def make():
            made = home_library.copy_mix_here(self.conn, entry) if kind == "mix" else \
                home_library.copy_playlist_here(self.conn, entry)
            if made is None:
                QMessageBox.warning(self, "Copy to My Library",
                                    f"The Radio Mix “{entry.get('name')}” was not copied: the "
                                    "song it starts from is not on this computer.")
                return
            self.reload_library()
            self._refresh_home_have()
            self._show_status_message(f"Copied the {noun} “{entry.get('name')}” to My Library.")
        self.home_sync.copy_here(missing, then=make)

    def _delete_after_sending(self, track_id: int):
        """A song marked Send First reached the Home Library: deleted here now
        (its file to the Trash)."""
        track = library.load_track(self.conn, track_id)
        if track is None:
            return
        self.player.forget_tracks({track_id})
        failure = trash.move_to_trash(track.get("location"))
        if failure is not None and failure[0] != trash.MISSING:
            log.warning("Home Library: kept %s here: %s", track.get("location"), failure)
            return
        library.delete_tracks(self.conn, [track_id])
        if not getattr(self, "_home_reload_pending", False):
            self._home_reload_pending = True

            def reload():
                self._home_reload_pending = False
                self.reload_library()
            QTimer.singleShot(1500, reload)

    def _play_home_item(self, item: dict):
        """The Home tab's double-click: an item played from the Home Library,
        brought into a cache first; it is not added here, and its plays are
        not counted."""
        name = item.get("name") or "Untitled"
        self._show_status_message(f"Getting “{name}” from the Home Library…")

        def ready(path, problem):
            if path is None:
                self._show_status_message(f"“{name}” could not be played: {problem}")
                return
            self.activity.clear_message()
            track = dict(item, location=str(path), persistent_id=item["id"], _home_item=True)
            self.player.play_queue([track], 0)
        self.home_sync.preview(item["id"], ready)

    def _show_home_item(self, item: str):
        """Show in My Library: the song here that is that Home Library item."""
        row = self.conn.execute("SELECT id FROM tracks WHERE upper(home_id) = ? OR "
                                "upper(persistent_id) = ? LIMIT 1",
                                (item.upper(), item.upper())).fetchone()
        self._leave_home(show=False)
        track = library.load_track(self.conn, row[0]) if row is not None else None
        if track is None:
            self.show_source(self._current_source or SOURCE_MUSIC)
            return
        self._pick_library_tab(("library", track.get("media_kind") or "music"))
        self._select_track(track, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _edit_home_items(self, kind: str, items: list[dict]):
        """The Home tab's right-click: Get Info ("info"), Get Track Info Online
        ("online"), Get Album Artwork ("artwork"), or Get Lyrics Online
        ("lyrics") for items on the Home Library. Their details are read from
        it first; what is changed goes back to it (_apply_home_info)."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            tracks = self.home_sync.home_tracks(items, artwork=kind == "info" and len(items) == 1)
        except Exception as error:
            tracks, problem = [], str(error)
        else:
            problem = ""
        finally:
            QApplication.restoreOverrideCursor()
        if not tracks:
            QMessageBox.warning(self, "Home Library", problem or
                                "The Home Library no longer has these items.")
            return
        self._home_lookup = {t["id"]: t for t in tracks}
        if kind == "info":
            if len(tracks) == 1:
                dialog = InfoDialog(self.conn, tracks, 0, self._apply_home_info, self,
                                    presets=self.eq_settings.names())
            else:
                if not self._confirm_multi_info():
                    return
                dialog = MultiInfoDialog(self.conn, tracks, self._apply_home_info, self,
                                         presets=self.eq_settings.names())
            dialog.exec()
        elif kind == "online":
            self._get_track_info_online(tracks)
        elif kind == "artwork":
            missing = [t for t in tracks if not t.get("artwork_count")]
            if not missing:
                QMessageBox.information(self, "Get Album Artwork",
                                        "These items already have artwork." if len(tracks) > 1
                                        else "This item already has artwork.")
                return
            self._get_track_info_online(missing, artwork_only=True)
        elif kind == "lyrics":
            self._get_lyrics_online(tracks)

    def _apply_home_info(self, item: str, fields: dict, rating=None, artworks=UNCHANGED):
        """Changes to an item on the Home Library: sent to it (only the details it
        keeps; ratings and the like stay on each computer). Raises ValueError for
        a bad value, as Get Info expects."""
        from luxtunes.core import home_library
        values = {k: v for k, v in fields.items() if k in home_library.SYNC_FIELDS}
        for key, value in values.items():
            library.clean_field_value(key, value)          # (ValueError for a bad value)
        images = None if artworks is UNCHANGED else list(artworks)
        if not values and images is None:
            return None
        name = (self._home_lookup.get(item) or {}).get("name") or next(
            (i.get("name") for i in self.home_page.model.items if i["id"] == item), "")
        self.home_sync.edit_home(item, values, images, name=values.get("name") or name or "")
        self.home_page.update_item(item, values)
        if item in self._home_lookup:
            self._home_lookup[item].update(values)
        return None

    # ---- The library tabs (top left) ------------------------------------------------

    def _pick_library_tab(self, source):
        if self._home_shown:                          # (the tabs are this computer's library)
            self._leave_home(show=False)
        if not self.sidebar.select_source(source):
            self.show_source(source)
        self._update_library_tabs()

    def _update_library_tabs(self):
        """The tabs, Devices, Up Next and Radio Mix show which screen is on show,
        and the header says what it is."""
        current = self._current_source
        if getattr(self, "_home_shown", False):
            for tab in self.library_tabs.values():      # (the Home page has its own)
                tab.setChecked(False)
            self.home_button.setChecked(True)
            self.device_strip.set_current(None)
            self.devices_button.setChecked(False)
            self.up_next_button.setChecked(False)
            self.radio_button.setChecked(False)
            self.top_bar.update()
            return
        if hasattr(self, "home_button"):
            self.home_button.setChecked(False)
        for source, tab in self.library_tabs.items():
            tab.setChecked(source == current)
        if hasattr(self, "devices_button"):
            device = current[1] if current and current[0] == "device" else None
            self.device_strip.set_current(device)
            # Devices is lit for a device whose own button isn't showing (all
            # of them didn't fit, or it is Network Device).
            self.devices_button.setChecked(device is not None and not (
                self.device_strip.items_shown and device in self.device_strip.buttons))
            self.up_next_button.setChecked(current == SOURCE_UP_NEXT)
            self.radio_button.setChecked(current in (SOURCE_RADIO, SOURCE_RADIO_LIKES))
            self._refresh_screen_header()

    # ---- The library stats (bottom right), and short messages in their place ------

    def _set_summary(self, text: str):
        self._summary_text = text
        self._refresh_stats()

    def _device_message(self, message: str, ms: int = 0):
        """A short message about a device (connected, synced, ejected, a CD),
        at the top left beside Devices, for ms milliseconds (0: until the next)."""
        self.activity.note(message, ms)

    def _show_status_message(self, message: str):
        """The window's short messages ("Saved…", a device plugged in, a CD
        imported) show at the bottom right, in the stats' place, while they last."""
        self.activity.show_message(message)

    def _bar_context(self) -> tuple[str, str]:
        """What the shown screen's buttons are about, for the stats line (the
        old bars' labels): text, and a tooltip with more."""
        if not self.dup_bar.isHidden():
            return "", ""                       # (it says so in the bar under the list)
        if not self.radio_bar.isHidden():
            return self.radio_bar.label.text(), self.radio_bar.label.toolTip()
        if not self.podcast_bar.isHidden():
            return self.podcast_bar.label.text(), ""
        if self.views.currentWidget() is self.cd_page:
            return self.cd_page.status.text(), ""
        return "", ""

    def _refresh_stats(self):
        """The line under the volume: the stats, after what the screen is
        ("Displaying Duplicates · 12 songs…"). (A task or a short message
        shows in their place while it lasts: StatusLine.)"""
        if not hasattr(self, "summary_label"):
            return
        summary = getattr(self, "_summary_text", "")
        context, tip = self._bar_context()
        text = " · ".join(part for part in (context, summary) if part)
        self.summary_label.setText(text)
        self.summary_label.setToolTip("\n".join(part for part in (text, tip) if part))

    def _view_full_size_art(self):
        """Right-click the art → View Full Size Album Art: just the picture, in a
        window of its own you can resize, while the music plays on."""
        if not self.art.data:
            return
        from luxtunes.ui.art_viewer import ArtViewer
        viewer = ArtViewer(self.art.data, self.art.caption, self)
        viewer.show()
        viewer.raise_()

    def _on_current_row_changed(self, current, previous):
        if current.isValid() and self.player.current is not None:
            # On the playing song (a click on it, Ctrl+L, a new song followed):
            # the selection follows from now on; on another song, it stays.
            track = self.model.track_at(current.row())
            self._focus_on_playing = bool(track) and track["id"] == self.player.current["id"]
        if current.isValid():            # you clicked (or moved to) a song
            self._art_mode = "selected"
            if self.cover_flow.isVisible() and not self._syncing:
                self.cover_flow.center_on_track(self.model.track_at(current.row()))
        self._refresh_artwork()

    def _toggle_artwork(self, visible: bool):
        """Open the album art (over the bottom-left corner, up into the
        playlists column, which is shown for it if it was hidden) or shrink it
        to the thumbnail in the media bar."""
        visible = bool(visible)
        if visible and self.left_panel.isHidden():
            self._set_sidebar_visible(True)
        self.art_corner.set_open(visible)
        self._update_art_thumb()
        self._refresh_art_arrow()
        if self.show_art_action.isChecked() != visible:
            self.show_art_action.setChecked(visible)
        self.settings.setValue("show_artwork", visible)
        self._refresh_artwork()

    # ---- View → Appearance… (as in the app) ---------------------------------------------

    def _apply_colors(self, grid_dark: bool | None = None):
        """The chosen style and colors, with Auto Accent's color when it has one."""
        if grid_dark is None:
            grid_dark = appearance(self.settings)["grid_dark"]
        accent = self._auto_accent if self.look.auto_accent else None
        theme.apply_theme(QApplication.instance(), self.look, grid_dark, accent)
        from luxtunes.ui import title_bar
        title_bar.set_dark(QApplication.instance(), not theme.current["light"])
        if self.frame is not None:
            self.frame.title_bar.refresh(theme.current)
        for part in [self.grid, *self.grid.findChildren(QWidget)]:   # repaint in the new colors
            part.update()
        self.table.viewport().update()

    def _set_look(self, look):
        """From the Appearance window: use and keep the new look at once."""
        style_changed = look.style != self.look.style or look.current != self.look.current
        self.look = look
        theme.save_look(self.settings, look)
        if look.auto_accent and self.player.current is not None and self._auto_accent is None:
            self._find_auto_accent(self.player.current)
        self._apply_colors()
        self._refresh_view_icons()
        if style_changed:
            self.reload_library()                  # re-color the sidebar section titles

    def _show_appearance(self):
        from luxtunes.ui.appearance_window import AppearanceWindow
        if getattr(self, "_appearance_window", None) is None:
            self._appearance_window = AppearanceWindow(self.look, self._set_look, self)
        self._appearance_window.show()
        self._appearance_window.raise_()
        self._appearance_window.activateWindow()

    def _find_auto_accent(self, track: dict | None):
        """Auto Accent: a color from the playing song's art, found off the window's thread."""
        if not self.look.auto_accent:
            return
        location = (track or {}).get("location")
        background_color = self.look.current[0]
        token = object()
        self._accent_token = token

        def work():
            from luxtunes.ui.art_cache import load_image
            image = load_image(location, 96) if location else None
            return theme.accent_from_image(image, background_color)

        def done(result):
            if self._accent_token is not token:
                return                             # another song started meanwhile
            accent = result if isinstance(result, str) else None
            if accent != self._auto_accent:
                self._auto_accent = accent
                self._apply_colors()
                self._refresh_view_icons()
        from luxtunes.ui import background
        background.run(work, done, self)

    # ---- Going online by itself (Preferences → Network) -------------------------------

    def _startup_online(self):
        """At startup, only what you turned on in Preferences → Network."""
        from luxtunes.core import network_prefs
        if self._closing or not self.isVisible():
            return
        if network_prefs.allowed(self.conn, "updates"):
            self._check_for_updates(silent=True)
        if network_prefs.allowed(self.conn, "podcasts_startup"):
            from luxtunes.core import podcasts
            if podcasts.feeds(self.conn):
                self.refresh_podcasts(silent=True)

    # ---- Podcasts (File → Podcasts ▸, and the Podcasts section's buttons and ⋯) ------------

    def podcasts_busy(self) -> bool:
        return self._podcast_worker is not None

    def downloading_episodes(self) -> bool:
        """Episodes are downloading (more can be added), not feeds being read."""
        from luxtunes.ui.podcast_worker import DownloadWorker
        return isinstance(self._podcast_worker, DownloadWorker)

    def queued_episodes(self) -> set[int]:
        """The episodes waiting to download or downloading now."""
        ids = set(self._waiting_episodes)
        if self.downloading_episodes():
            ids |= self._podcast_worker.queued_ids()
        return ids

    def episode_downloading(self) -> int | None:
        """The episode downloading this moment, if any."""
        return self._podcast_worker.downloading_id() if self.downloading_episodes() else None

    def cancel_episode(self, episode_id: int):
        """Take one episode off the downloads (All Episodes: clicking its spinner).
        The others carry on."""
        if episode_id in self._waiting_episodes:
            self._waiting_episodes.remove(episode_id)
        elif self.downloading_episodes():
            self._podcast_worker.cancel_episode(episode_id)
        self._episodes_changed()

    def _episodes_changed(self):
        if self._podcast_window is not None:
            self._podcast_window.update_queue()

    def refresh_or_cancel_podcasts(self):
        """Refresh, which is Cancel while podcasts are being checked or downloaded."""
        if self.podcasts_busy():
            self.cancel_podcasts()
        else:
            self.refresh_podcasts()

    def cancel_podcasts(self):
        """Stop a refresh or download: the episode being downloaded is removed,
        the ones already downloaded stay, and nothing else is started."""
        self._waiting_episodes = []
        if self._podcast_worker is None:
            self._episodes_changed()
            return
        self._podcast_report["cancelled"] = True
        self._podcast_status("Cancelling…")
        self._podcast_worker.stop()

    def _approve_podcasts(self, question: str) -> bool:
        return self._approve_internet(
            "Podcasts", question,
            "LuxTunes will download each podcast's episode list from its website, and new "
            "episodes into your LuxTunes Media folder. The podcasts' sites see your IP address, "
            "as with any podcast app. To skip this question, use Podcast Settings.",
            "Go Online", feature="podcasts")

    def subscribe_to_podcast(self):
        """Paste a podcast's feed address; its newest episode is downloaded."""
        from PySide6.QtWidgets import QInputDialog
        from luxtunes.core import podcasts
        if self.podcasts_busy():
            return
        parent = self._podcast_window if self._podcast_window is not None \
            and self._podcast_window.isVisible() else self
        text, ok = QInputDialog.getText(
            parent, "Subscribe to Podcast",
            "The podcast's feed address (its RSS link, from the podcast's website):")
        if not ok or not text.strip():
            return
        try:
            url = podcasts.normalize_url(text)
        except podcasts.FeedError as error:
            QMessageBox.warning(parent, "Subscribe to Podcast", str(error))
            return
        if podcasts.is_subscribed(self.conn, url):
            QMessageBox.information(parent, "Subscribe to Podcast",
                                    "You already subscribe to that podcast.")
            return
        if not self._approve_podcasts("Subscribe to this podcast?"):
            return
        self._read_feeds([(None, url)], silent=False)

    def refresh_podcasts(self, silent: bool = False, feed_ids: list | None = None):
        """Check every podcast for new episodes and download them, or only those
        in feed_ids (All Episodes' Refresh). silent: started at startup (Podcast
        Settings): no question, no dialogs."""
        from luxtunes.core import podcasts
        if self.podcasts_busy():
            return
        chosen = [f for f in podcasts.feeds(self.conn)
                  if feed_ids is None or f["id"] in feed_ids]
        feeds = [(f["id"], f["url"]) for f in chosen]
        if not feeds:
            if not silent:
                QMessageBox.information(self, "Refresh Podcasts",
                                        "You do not subscribe to any podcasts yet. Choose "
                                        "File → Podcasts → Subscribe… to add one.")
            return
        which = (f"“{chosen[0]['title'] or chosen[0]['url']}”" if feed_ids is not None
                 and len(chosen) == 1 else
                 f"{len(feeds)} podcast{'s' if len(feeds) != 1 else ''}")
        if not silent and not self._approve_podcasts(f"Check {which} for new episodes?"):
            return
        self._read_feeds(feeds, silent=silent)

    def _read_feeds(self, feeds: list, silent: bool):
        from luxtunes.ui.podcast_worker import FeedWorker
        self._podcast_silent = silent
        self._podcast_downloads = []
        self._podcast_report = {"new": 0, "added": 0, "problems": [], "subscribed": None}
        worker = FeedWorker(feeds, approved=True, parent=self)
        self._podcast_worker = worker
        worker.progress.connect(lambda done, total, url: self._podcast_status(
            f"Checking podcasts ({done + 1} of {total})…"))
        worker.read.connect(self._on_feed_read)
        worker.finished.connect(self._feeds_done)
        self._podcast_status("Checking podcasts…")
        worker.start()

    def _on_feed_read(self, feed_id, url: str, feed, problem: str):
        from luxtunes.core import podcasts
        report = self._podcast_report
        if feed is None:
            if feed_id is not None:
                podcasts.note_problem(self.conn, feed_id, problem)
            report["problems"].append(f"{url}: {problem}")
            return
        new_subscription = feed_id is None
        known = podcasts.feed(self.conn, feed_id) if feed_id is not None else None
        checked_before = bool(known and known["last_checked"])
        feed_id, new = podcasts.save_feed(self.conn, feed)
        if new_subscription:
            report["subscribed"] = (feed_id, feed.title)
            new = podcasts.newest(self.conn, new, 1)     # just the newest episode
        else:                                            # only what came out since you subscribed
            new = podcasts.to_download_automatically(self.conn, feed_id, new, checked_before)
        report["new"] += len(new)
        self._podcast_downloads += [(episode_id, feed.title) for episode_id in new]

    def _feeds_done(self):
        worker, self._podcast_worker = self._podcast_worker, None
        if worker is not None:
            worker.deleteLater()
        ids = [e for e, _ in self._podcast_downloads] + self._waiting_episodes
        self._waiting_episodes = []
        if ids and not self._closing and not self._podcast_report.get("cancelled"):
            self._download_podcast_episodes(ids)
        else:
            self._podcasts_finished()

    def download_episodes(self, episode_ids: list[int]):
        """All Episodes' download circles and Download All: these episodes, after
        a yes. While episodes are downloading they join the line (no question
        again); during a refresh they wait for it to finish."""
        if not episode_ids or self._closing:
            return
        queued = self.queued_episodes()
        episode_ids = [e for e in dict.fromkeys(episode_ids) if e not in queued]
        if not episode_ids:
            return
        if self.downloading_episodes():
            self._podcast_silent = False
            self._add_downloads(episode_ids)
        elif self.podcasts_busy():                       # a refresh, already said yes to
            self._podcast_silent = False
            self._waiting_episodes += episode_ids
        else:
            count = len(episode_ids)
            if not self._approve_podcasts(
                    f"Download {count} episode{'s' if count != 1 else ''}?"):
                return
            if self.podcasts_busy():      # (started while the question was up)
                self.download_episodes(episode_ids)
                return
            self._podcast_silent = False
            self._podcast_report = {"new": 0, "added": 0, "problems": [], "subscribed": None}
            self._download_podcast_episodes(episode_ids)
        self._episodes_changed()

    def _add_downloads(self, episode_ids: list[int]):
        from luxtunes.core import podcasts
        downloads = [d for d in (podcasts.plan_download(self.conn, e) for e in episode_ids) if d]
        if downloads and not self._podcast_worker.add(downloads):
            # It finished just now: these start when it has (_downloads_done).
            self._waiting_episodes += [d.episode_id for d in downloads]

    def _download_podcast_episodes(self, episode_ids: list[int]):
        from luxtunes.core import podcasts
        from luxtunes.ui.podcast_worker import DownloadWorker
        downloads = [d for d in (podcasts.plan_download(self.conn, e) for e in episode_ids) if d]
        if not downloads:
            self._podcasts_finished()
            return
        covers = {f["title"]: f["image_url"] for f in podcasts.feeds(self.conn)}
        worker = DownloadWorker(downloads, covers, approved=True, parent=self)
        self._podcast_worker = worker

        def tell(done, total, title, got, expected):
            size = (f" — {got / 1e6:,.0f} of {expected / 1e6:,.0f} MB" if expected
                    else f" — {got / 1e6:,.0f} MB" if got else "")
            self._podcast_status(f"Downloading “{title}” ({done + 1} of {total}){size}")
        worker.progress.connect(tell)
        worker.downloaded.connect(self._on_episode_downloaded)
        worker.started_episode.connect(lambda _: self._episodes_changed())
        worker.cancelled_episode.connect(self._on_episode_cancelled)
        worker.finished.connect(self._downloads_done)
        worker.start()
        self._episodes_changed()

    def _on_episode_cancelled(self, episode_id: int):
        self._podcast_report["skipped"] = self._podcast_report.get("skipped", 0) + 1
        self._episodes_changed()

    def _on_episode_downloaded(self, episode_id: int, path: str, cover, problem: str):
        try:
            self._add_episode(episode_id, path, cover, problem)
        finally:
            self._episodes_changed()

    def _add_episode(self, episode_id: int, path: str, cover, problem: str):
        from luxtunes.core import podcasts
        if not path:
            self._podcast_report["problems"].append(problem)
            return
        try:
            track_id = podcasts.add_downloaded(self.conn, episode_id, path, cover)
            self._podcast_report["added"] += 1
            if self._current_source != SOURCE_PODCASTS:
                self._set_new_episodes(self.library_tabs[SOURCE_PODCASTS].count + 1)
                self._remember_new_episode(track_id)
            else:                                    # on show: its dot straight away
                self.model.set_new_ids(self.model.new_ids | {track_id})
        except Exception as error:          # the file stays; it can be added by hand
            log.warning("couldn't add the episode %s: %s", path, error)
            self._podcast_report["problems"].append(f"{os.path.basename(path)}: {error}")

    def _remember_new_episode(self, track_id: int):
        """An episode downloaded while Podcasts isn't on show: dotted when it is."""
        ids = self.settings.value(NEW_EPISODE_IDS_KEY, "", type=str)
        self.settings.setValue(NEW_EPISODE_IDS_KEY, f"{ids},{track_id}" if ids else str(track_id))

    def _episode_seen(self, track_id: int):
        """A new episode that starts playing is not new any more: its dot goes,
        and if it was waiting for Podcasts to be shown, so does its count."""
        if track_id in self.model.new_ids:
            self.model.set_new_ids(self.model.new_ids - {track_id})
        ids = self.settings.value(NEW_EPISODE_IDS_KEY, "", type=str)
        waiting = [part for part in ids.split(",") if part.strip().isdigit()]
        if str(track_id) in waiting:
            waiting.remove(str(track_id))
            self.settings.setValue(NEW_EPISODE_IDS_KEY, ",".join(waiting))
            count = self.library_tabs[SOURCE_PODCASTS].count
            self._set_new_episodes(max(0, count - 1))

    def _take_new_episodes(self) -> set[int]:
        """The episodes downloaded since Podcasts was last shown (forgotten now)."""
        ids = self.settings.value(NEW_EPISODE_IDS_KEY, "", type=str)
        self.settings.remove(NEW_EPISODE_IDS_KEY)
        return {int(part) for part in ids.split(",") if part.strip().isdigit()}

    def _set_new_episodes(self, count: int):
        """The number on the Podcasts tab: episodes downloaded since it was last opened."""
        tab = self.library_tabs[SOURCE_PODCASTS]
        if tab.count == count:
            return
        tab.set_count(count)
        tab.setAccessibleName(f"Podcasts, {count} new" if count else "Podcasts")
        tab.setToolTip(f"Podcasts: {count} new episode{'s' if count != 1 else ''}" if count
                       else "Podcasts")
        self.settings.setValue(NEW_EPISODES_KEY, count)

    def _downloads_done(self):
        worker, self._podcast_worker = self._podcast_worker, None
        if worker is not None:
            worker.deleteLater()
        waiting, self._waiting_episodes = self._waiting_episodes, []
        if waiting and not self._closing and not self._podcast_report.get("cancelled"):
            self._download_podcast_episodes(waiting)    # added as it finished
            return
        self._podcasts_finished()
        QTimer.singleShot(2000, self._find_sponsor_segments)      # the new episodes too

    def _podcast_status(self, text: str):
        self.statusBar().showMessage(text)
        self.podcast_bar.update_state(self.conn)
        if self._podcast_window is not None:
            self._podcast_window.set_busy(True, text)

    def show_podcast_settings(self):
        """Podcast Settings (Settings… in the Podcasts section, File → Podcasts, or
        Preferences → Network): refreshing, and when old episodes go."""
        from luxtunes.ui.podcast_window import PodcastSettingsDialog
        dialog = PodcastSettingsDialog(self.conn, self)
        if dialog.exec():
            self._remove_old_episodes()

    def _remove_old_episodes(self):
        """Podcast episodes whose days are up (Podcast Settings) leave the library
        and the disk. Never the one playing or one in Up Next, and not while
        podcasts are downloading or a device is syncing."""
        from luxtunes.core import podcasts
        if self._closing or self.podcasts_busy() or self._sync_worker is not None:
            return
        keep = {t.get("id") for t in self.player.up_next}
        if self.player.current is not None:
            keep.add(self.player.current.get("id"))
        try:
            due = podcasts.due_for_removal(self.conn, keep=keep)
            count = podcasts.remove_episodes(self.conn, due)
        except Exception as error:              # never stop LuxTunes over this
            log.warning("removing old podcast episodes failed: %s", error)
            return
        if not count:
            return
        self.reload_library()
        if self._current_source is not None and self._current_source[0] != "device":
            self.show_source(self._current_source)        # (the same screen, as it was)
        if self._podcast_window is not None:
            self._podcast_window.reload()
        self.statusBar().showMessage(
            f"Removed {count:,} old podcast episode{'s' if count != 1 else ''} to save space "
            "(Podcast Settings).", 8000)

    def _podcasts_finished(self):
        report = self._podcast_report
        if report["added"]:
            self.reload_library()
        parts = []
        if report.get("cancelled"):
            parts.append("Podcasts cancelled.")
        if report.get("subscribed"):
            parts.append(f"Subscribed to “{report['subscribed'][1]}”.")
        if report["added"]:
            parts.append(f"{report['added']:,} new episode{'s' if report['added'] != 1 else ''} "
                         "added to your library.")
        elif report.get("skipped") and not report["problems"]:
            parts.append("Download cancelled.")
        elif not report.get("subscribed") and not report["problems"] \
                and not report.get("cancelled"):
            parts.append("No new podcast episodes.")
        if report["problems"]:
            parts.append(f"{len(report['problems'])} problem{'s' if len(report['problems']) != 1 else ''}"
                         " (see All Episodes…).")
        self.statusBar().showMessage(" ".join(parts), 10000)
        self.podcast_bar.update_state(self.conn)
        if self._podcast_window is not None:
            selected = report["subscribed"][0] if report.get("subscribed") else None
            self._podcast_window.reload(selected)
            self._podcast_window.set_busy(False)
        if report["problems"] and not self._podcast_silent and not self._closing:
            shown = report["problems"][:8]
            more = len(report["problems"]) - len(shown)
            QMessageBox.warning(self, "Podcasts", "Some podcasts couldn't be updated:\n\n"
                                + "\n".join(shown) + (f"\n…and {more} more" if more else ""))

    def _show_podcast_window(self):
        from luxtunes.ui.podcast_window import PodcastWindow
        if self._podcast_window is None:
            self._podcast_window = PodcastWindow(self.conn, self, self)
        else:
            self._podcast_window.reload()
        self._podcast_window.show()
        self._podcast_window.raise_()
        self._podcast_window.activateWindow()

    # ---- Help → Check for Updates… --------------------------------------------------

    def _check_for_updates(self, silent: bool = False):
        """Ask GitHub for the newest LuxTunes (after a yes), then offer to install it.
        silent: started by itself at startup (Preferences → Network): only a new
        version is mentioned, never "you're up to date" or a problem."""
        from luxtunes.core import updater
        if self._update_worker is not None:
            return
        approved = self._approve_internet(
            "Check for Updates", "Check GitHub for a newer version of LuxTunes?",
            f"LuxTunes will ask GitHub ({updater.RELEASES_PAGE.removeprefix('https://')}) for its "
            "latest release. Nothing about you or your library is sent. If there is a new version, "
            "you choose whether to install it.", "Check Now", feature="updates")
        if not approved:
            return
        from luxtunes.ui.update_worker import CheckWorker
        worker = CheckWorker(approved=True, parent=self)
        self._update_worker = worker
        self._update_silent = silent
        self.statusBar().showMessage("Checking for updates…")
        worker.found.connect(self._on_update_found)
        worker.failed.connect(lambda message: self._update_problem("Check for Updates", message))
        worker.finished.connect(self._update_worker_done)
        worker.start()

    def _update_worker_done(self):
        if self._update_worker is not None:
            self._update_worker.deleteLater()
        self._update_worker = None

    def _update_problem(self, title: str, message: str):
        log.warning("%s: %s", title, message)
        self.statusBar().clearMessage()
        if self._update_silent:
            self._update_silent = False
            self.statusBar().showMessage(f"Could not check for updates: {message}", 8000)
            return
        QMessageBox.warning(self, title, message)

    def _on_update_found(self, release):
        from luxtunes.core import updater
        self.statusBar().clearMessage()
        silent, self._update_silent = self._update_silent, False
        if silent and not updater.is_newer(release.version):
            return
        if not updater.is_newer(release.version):
            QMessageBox.information(self, "Check for Updates",
                                    f"You have the latest version of LuxTunes ({__version__}).")
            return
        notes = release.notes[:1500] + ("…" if len(release.notes) > 1500 else "")
        if updater.kind() == "source":
            QMessageBox.information(
                self, "Check for Updates",
                f"LuxTunes {release.version} is available (you have {__version__}).\n\n"
                "This copy runs from its source folder, so update it there with git pull.")
            return
        asset = release.asset()
        if asset is None:
            QMessageBox.information(
                self, "Check for Updates",
                f"LuxTunes {release.version} is available, but its download is still being "
                "built. Try again in a few minutes.")
            return
        box = QMessageBox(QMessageBox.Icon.Information, "Check for Updates",
                          f"LuxTunes {release.version} is available. You have {__version__}.",
                          parent=self)
        size = f"{asset.size / 1024 / 1024:.1f} MB" if asset.size else "the new version"
        box.setInformativeText(f"Installing downloads {size} from GitHub"
                               + (" (and, if the new version needs them, newer libraries it "
                                  "uses from PyPI, the Python package index)"
                                  if updater.kind() == "installed" else "")
                               + ". The new version starts the next time LuxTunes opens.")
        if notes:
            box.setDetailedText(notes)
        install = box.addButton("Install Update", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Not Now", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is install:          # your yes to the download
            self._install_update(release)

    def _install_update(self, release):
        from luxtunes.ui.update_worker import InstallWorker
        worker = InstallWorker(release, approved=True, parent=self)
        self._update_worker = worker
        progress = QProgressDialog(f"Downloading LuxTunes {release.version}…", None, 0, 0, self)
        progress.setWindowTitle("Updating LuxTunes")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)

        def on_progress(done, total):
            if total:
                progress.setMaximum(total)
                progress.setValue(min(done, total))

        def on_installing():
            progress.setMaximum(0)
            progress.setLabelText(f"Installing LuxTunes {release.version}…")

        def on_done():
            progress.close()
            self._offer_restart(release.version)

        def on_failed(message):
            progress.close()
            self._update_problem("Updating LuxTunes", message)

        worker.progress.connect(on_progress)
        worker.installing.connect(on_installing)
        worker.done.connect(on_done)
        worker.failed.connect(on_failed)
        worker.finished.connect(self._update_worker_done)
        worker.start()

    def _offer_restart(self, version: str):
        from luxtunes.core import updater
        text = (f"LuxTunes {version} is downloaded. Install it now? LuxTunes closes while it "
                "installs, then opens again." if updater.kind() == "windows" else
                f"LuxTunes {version} is installed. Restart LuxTunes now to use it?")
        answer = QMessageBox.question(
            self, "Updating LuxTunes", text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            command = updater.launcher()
            from PySide6.QtCore import QProcess
            self._stop_single_instance()
            if QProcess.startDetached(command[0], command[1:]):
                self.close()

    # ---- The AppImage and the applications menu ---------------------------------------

    def _offer_desktop_integration(self):
        """First run of the AppImage: offer to keep it in ~/Applications with a menu entry."""
        from luxtunes.core import desktop_integration, updater
        appimage = updater.running_appimage()
        if self.settings.value("appimage/dont_ask", False, type=bool) \
                or not desktop_integration.should_offer(appimage):
            return
        box = QMessageBox(QMessageBox.Icon.Question, "LuxTunes",
                          "Add LuxTunes to your applications menu?", parent=self)
        box.setInformativeText(
            "LuxTunes will keep itself in the Applications folder in your home folder and "
            "appear in the menu (Sound & Video) with its icon. Updates install there too.")
        add = box.addButton("Add to Menu", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Not Now", QMessageBox.ButtonRole.RejectRole)
        never = box.addButton("Do Not Ask Again", QMessageBox.ButtonRole.DestructiveRole)
        box.exec()
        if box.clickedButton() is never:
            self.settings.setValue("appimage/dont_ask", True)
        if box.clickedButton() is not add:
            return
        try:
            target = desktop_integration.integrate(appimage)
        except OSError as error:
            QMessageBox.warning(self, "LuxTunes", f"Couldn't add LuxTunes to the menu: {error}")
            return
        if target.resolve() == appimage.resolve():
            QMessageBox.information(self, "LuxTunes", "LuxTunes is now in your applications menu.")
            return
        QMessageBox.information(
            self, "LuxTunes",
            "LuxTunes is now in your applications menu. It will restart from its new place; "
            f"you can delete the file you downloaded ({appimage.name} in {appimage.parent}).")
        from PySide6.QtCore import QProcess
        self._stop_single_instance()
        if QProcess.startDetached(str(target), []):
            self.close()

    def _remove_appimage(self):
        """Help → Remove LuxTunes from This Computer…: the menu entry and ~/Applications copy."""
        from luxtunes.core import desktop_integration
        from luxtunes.core.ipod import ipod_info
        helper = ("\n\nThe iPod details helper is removed too, which asks for your "
                  "administrator password." if ipod_info.installed() else "")
        answer = QMessageBox.question(
            self, "Remove LuxTunes",
            "Remove LuxTunes from the applications menu and delete it from your Applications "
            "folder?\n\nYour library, settings, and music are kept." + helper,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            desktop_integration.remove()
        except OSError as error:
            QMessageBox.warning(self, "Remove LuxTunes", f"Couldn't remove everything: {error}")
            return
        if helper:
            try:
                if not ipod_info.remove():
                    QMessageBox.information(
                        self, "Remove LuxTunes", "The iPod details helper was kept. To remove "
                        "it later, run in a terminal:\n    sudo rm " + str(ipod_info.RULE_PATH)
                        + " " + str(ipod_info.HELPER_PATH))
            except ipod_info.SetupError as error:
                QMessageBox.warning(self, "Remove LuxTunes", str(error))
        QMessageBox.information(self, "Remove LuxTunes", "LuxTunes has been removed. "
                                "It will close now.")
        self.close()

    def _stop_single_instance(self):
        """Before restarting: let the new LuxTunes start instead of just
        bringing this window to the front (see ui/app.py), and hand it the
        media keys."""
        if self._mpris is not None:
            self._mpris.close()
        from PySide6.QtNetwork import QLocalServer
        server = self.findChild(QLocalServer)
        if server is not None:
            server.close()

    def _about(self):
        AboutDialog(self.conn, self).exec()

    # ======================================================================
    # Remembering window layout between runs
    # ======================================================================

    def _snapped(self) -> bool:
        """Snapped by the desktop to a half or a quarter of the screen: the
        window meets three of the screen's working area's edges (a window
        placed by hand hardly ever does)."""
        screen = self.screen()
        if screen is None or self.isMaximized() or self.isFullScreen():
            return False
        area, frame = screen.availableGeometry(), self.frameGeometry()
        near = lambda a, b: abs(a - b) <= 8
        touching = (near(frame.left(), area.left()), near(frame.right(), area.right()),
                    near(frame.top(), area.top()), near(frame.bottom(), area.bottom()))
        return sum(touching) >= 3

    def _restore_settings(self):
        s = self.settings
        if s.value("geometry") is not None:
            self.restoreGeometry(s.value("geometry"))
        else:
            self.resize(1280, 800)
        # Maximized the first time, and whenever it was maximized or snapped on closing.
        if s.value("start_maximized", True, type=bool):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)
        if s.value("splitter") is not None:
            self.splitter.restoreState(s.value("splitter"))
        self._set_sidebar_visible(s.value("sidebar_visible", True, type=bool), remember=False)
        if s.value("header_version", 0, type=int) == HEADER_LAYOUT_VERSION:
            known = s.value("column_keys")
            self._known_columns = set(str(known).split(",")) if known else \
                {c.key for c in COLUMNS} - set(NEW_COLUMNS)
            s.beginGroup("columns")
            for group in s.childGroups():
                for layout in ("list", "album"):
                    state = s.value(f"{group}/{layout}")
                    if state is not None:
                        self._header_states[f"{group}/{layout}"] = state
            s.endGroup()
            # Before each section had its own: the one layout becomes Music's.
            for layout in ("list", "album"):
                if f"music/{layout}" not in self._header_states \
                        and s.value(f"header_{layout}") is not None:
                    self._header_states[f"music/{layout}"] = s.value(f"header_{layout}")
            if self._header_states.get("music/list") is not None:
                self.table.horizontalHeader().restoreState(self._header_states["music/list"])
                self._hide_new_columns("music/list")
        if s.value("songs_split") is not None:
            self.songs_split.restoreState(s.value("songs_split"))

        self.look = theme.load_look(s)
        self._apply_appearance()            # also sets the theme

        show_art = s.value("show_artwork", True, type=bool)
        self._toggle_artwork(show_art)

        recent = s.value("recent_tracks", []) or []
        if isinstance(recent, str):         # QSettings returns one item as a plain string
            recent = [recent]
        self._recent = [int(i) for i in recent if str(i).isdigit()][:10]

        volume = s.value("volume", 80, type=int)
        self.volume.setValue(volume)
        self.player.set_volume(volume)

        # Shuffle and Repeat as you left them.
        self._set_shuffle(s.value("shuffle", False, type=bool))
        repeat = s.value("repeat", REPEAT_OFF)
        self._set_repeat(repeat if repeat in (REPEAT_OFF, REPEAT_ALL, REPEAT_ONE) else REPEAT_OFF)

        self._refresh_view_icons()
        self._set_view_mode(self._remembered_view("music"), remember=False)

    def closeEvent(self, event):
        if self._burn_worker is not None:
            event.ignore()                      # a half-written CD is spoiled
            QMessageBox.information(self, "Burning", "A CD is being burned. "
                                    "LuxTunes can close once that is finished.")
            return
        if self._format_worker is not None:
            event.ignore()                      # half-formatted is worse than either
            QMessageBox.information(self, "Formatting", "An iPod is being formatted. "
                                    "LuxTunes can close once that is finished.")
            return
        if self._sync_worker is not None:
            # Never close in the middle of a sync: ask, then stop it safely and
            # close once it has (see _sync_thread_done).
            event.ignore()
            if self._closing_after_sync:
                self._device_message(
                    "LuxTunes will close as soon as the sync has stopped safely.", 8000)
                return
            answer = QMessageBox.warning(
                self, "Sync in Progress",
                f"A sync with “{self._sync_name}” is ongoing. Closing LuxTunes during a sync "
                "could result in sync progress loss or other irregularities.\n\n"
                "Are you sure you want to close LuxTunes?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes or self._sync_worker is None:
                if self._sync_worker is None and answer == QMessageBox.StandardButton.Yes:
                    QTimer.singleShot(0, self.close)        # it ended while you were asked
                return
            # The quickest safe stop: the copy in progress is cut short (its
            # half-copied file removed), then what's there is saved.
            self._closing_after_sync = True
            self.activity.set_stopping("sync", "Stopping safely, then closing…")
            self._device_message(
                "Stopping the sync safely; LuxTunes closes when it is done.")
            self._sync_worker.stop()
            return
        self._closing = True
        self._device_timer.stop()            # no more looking for iPods and CDs
        self.network_page.shut_down()             # no more searching for phones
        self.tv_streaming.shut_down()             # TVs: no more streaming
        self.home_sharing.shut_down()             # the Home Library: no more listening
        self.home_sync.shut_down()                # nor sending to one
        from luxtunes.core.android import wifi
        wifi.disconnect_all()                # phones over Wi-Fi: goodbye
        self._ipod_check_queue.clear()
        if self._ipod_check is not None:
            self._ipod_check.wait(30_000)    # reading an iPod's song list: a few seconds
        if self._mpris is not None:
            self._mpris.close()              # media keys go to other players now
        self._cd_pending.clear()             # and no "Import this CD?" after closing
        if self._import_worker is not None:
            # Stop the CD import (the half-imported song's file is removed).
            worker = self._import_worker
            worker.stop()
            worker.wait(30_000)
        if self._add_worker is not None:
            # Stop adding (a half-copied file is removed; what's added is kept).
            worker = self._add_worker
            worker.stop()
            worker.wait(30_000)
        if self._song_lookup is not None:
            self._song_lookup.stop()
            self._song_lookup.wait(20_000)
        if self._update_worker is not None:
            self._update_worker.wait()       # never stop an update half-installed
        if self._podcast_worker is not None:
            self._podcast_worker.stop()      # a half-downloaded episode is removed
            self._podcast_worker.wait(20_000)
        from luxtunes.core import net
        if self._net_listener in net.listeners:
            net.listeners.remove(self._net_listener)
        if self._deferred_tag_jobs:
            self.player.stop()                   # its file is free now: write the edits waiting
            self._tag_jobs.extend(self._deferred_tag_jobs)
            self._deferred_tag_jobs = []
            self._start_tag_writes()
        if self._tag_worker is not None:
            self.statusBar().showMessage("Finishing writing your changes into the files…")
            QApplication.processEvents()
            self._closing_with_tags = True       # no warning now: they're tried again next start
            self._tag_worker.wait()              # never stop half-way through a file
        if self._loudness_worker is not None:
            self._loudness_worker.stop()
            self._loudness_worker.wait(15_000)   # finishes the song it's measuring
        if self._skip_worker is not None:
            self._skip_worker.stop()
            self._skip_worker.wait(60_000)       # finishes the episode it's reading
        if self._comments_worker is not None:
            self._comments_worker.stop()
            self._comments_worker.wait(5000)
        for lookup in list(self._lookups.values()):
            lookup.wait(20_000)          # a MusicBrainz lookup gives up within ~15 s
        s = self.settings
        s.setValue("geometry", self.saveGeometry())
        # Snapped to half (or a quarter) of the screen counts as filling it: the
        # next start is maximized, not a half-screen window floating on its own.
        s.setValue("start_maximized", self.isMaximized() or self._snapped())
        s.setValue("splitter", self.splitter.saveState())
        self._header_states[self._header_key()] = self.table.horizontalHeader().saveState()
        for key, state in self._header_states.items():
            if state is not None:
                s.setValue(f"columns/{key}", state)
        s.setValue("header_version", HEADER_LAYOUT_VERSION)
        s.setValue("column_keys", ",".join(c.key for c in COLUMNS))
        s.setValue("songs_split", self.songs_split.saveState())
        equalizer.save(self.conn, self.eq_settings)
        if self._mini_player is not None:
            self._mini_player.restore_requested.disconnect()
            self._mini_player.close()
        self.player.shutdown()
        super().closeEvent(event)
