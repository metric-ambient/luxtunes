"""The Mini Player (Controls > Mini Player): a small window with the playing
song and its controls, no artwork, while the main window is minimized.

⤢ (or closing it) brings the main window back.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from luxtunes.ui.formatting import format_duration, name_with_featured
from luxtunes.ui.widgets import JumpSlider, ScrollingLabel


class MiniPlayer(QWidget):
    play_clicked = Signal()
    next_clicked = Signal()
    previous_clicked = Signal()
    seek_requested = Signal(int)
    volume_changed = Signal(int)
    restore_requested = Signal()          # bring back the main window

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("LuxTunes Mini Player")
        self.setObjectName("miniPlayer")
        self.setMinimumWidth(380)
        QShortcut(QKeySequence("Ctrl+W"), self).activated.connect(self.close)
        QShortcut(QKeySequence("Space"), self).activated.connect(self.play_clicked)

        self.prev_button = self._button(None, "Previous")
        self.play_button = self._button(None, "Play")
        self.next_button = self._button(None, "Next")
        self.restore_button = self._button(None, "Show the LuxTunes window")
        self._playing = False
        self._icon_shapes = {self.prev_button: "skip_previous", self.next_button: "skip_next",
                             self.restore_button: "grow"}
        self._label_shapes = {}
        self._set_icons()

        # Names too long for the window scroll sideways.
        self.title = ScrollingLabel("LuxTunes")
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.subtitle = ScrollingLabel("")

        self.elapsed = QLabel("0:00")
        self.remaining = QLabel("-0:00")
        self.seek = JumpSlider(Qt.Orientation.Horizontal)
        self.seek.setObjectName("lcdSlider")
        self.volume = JumpSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(80)
        self.volume.setToolTip("Volume")

        buttons = QHBoxLayout()
        buttons.setSpacing(2)
        for button in (self.prev_button, self.play_button, self.next_button):
            buttons.addWidget(button)
        buttons.addSpacing(8)
        buttons.addWidget(self.volume)
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(self.title)
        text.addWidget(self.subtitle)
        top = QHBoxLayout()
        top.addLayout(buttons)
        top.addLayout(text, 1)
        top.addWidget(self.restore_button)
        bottom = QHBoxLayout()
        bottom.addWidget(self.elapsed)
        bottom.addWidget(self.seek, 1)
        bottom.addWidget(self.remaining)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        layout.addLayout(top)
        layout.addLayout(bottom)

        self.prev_button.clicked.connect(self.previous_clicked)
        self.play_button.clicked.connect(self.play_clicked)
        self.next_button.clicked.connect(self.next_clicked)
        self.restore_button.clicked.connect(self.close)
        self.volume.valueChanged.connect(self.volume_changed)
        self.seek.clicked_to.connect(self.seek_requested)
        self.seek.sliderReleased.connect(lambda: self.seek_requested.emit(self.seek.value()))
        self.resize(460, self.sizeHint().height())

    def set_on_top(self, on: bool):
        """Preferences → Playback → Keep the Mini Player on top of other windows."""
        if bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) != on:
            visible = self.isVisible()
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
            if visible:
                self.show()                  # changing the flag hides the window

    @staticmethod
    def _button(icon, tooltip) -> QToolButton:
        button = QToolButton()
        if icon is not None:
            button.setIcon(icon)
        button.setToolTip(tooltip)
        button.setAutoRaise(True)
        return button

    # ---- Updates from the main window ---------------------------------------

    def show_track(self, track: dict | None):
        if not track:
            self.title.setText("LuxTunes")
            self.subtitle.setText("")
            self.setWindowTitle("LuxTunes Mini Player")
            self.update_position(0, 0)
            return
        name = name_with_featured(track)
        self.title.setText(name)
        self.subtitle.setText(" — ".join(p for p in (track.get("artist"), track.get("album")) if p))
        self.setWindowTitle(" - ".join(p for p in (name, track.get("artist")) if p) or "LuxTunes")

    def update_position(self, position: int, duration: int):
        if self.seek.isSliderDown():
            return
        self.seek.setMaximum(max(0, duration))
        self.seek.setValue(position)
        self.elapsed.setText(format_duration(position))
        self.remaining.setText("-" + format_duration(max(0, duration - position)))

    def _set_icons(self):
        """The controls in the app's line icons, in the theme's colors."""
        from luxtunes.ui import line_icons, theme
        line_icons.set_media_icons(self._icon_shapes, self._label_shapes)
        color = theme.current["text"]
        self._play_icon = line_icons.icon("play", color, 20)
        self._pause_icon = line_icons.icon("pause", color, 20)
        self.play_button.setIcon(self._pause_icon if self._playing else self._play_icon)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange and hasattr(self, "_icon_shapes"):
            self._set_icons()                    # a new look: its colors

    def set_playing(self, playing: bool):
        self._playing = playing
        self.play_button.setIcon(self._pause_icon if playing else self._play_icon)
        self.play_button.setToolTip("Pause" if playing else "Play")

    def set_volume(self, value: int):
        self.volume.blockSignals(True)          # don't echo the change back
        self.volume.setValue(value)
        self.volume.blockSignals(False)

    def closeEvent(self, event):
        self.restore_requested.emit()
        super().closeEvent(event)
