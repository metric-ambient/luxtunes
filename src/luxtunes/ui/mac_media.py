"""Media keys and Now Playing on a Mac.

macOS sends the keyboard's Play/Pause, Next and Previous keys (and the
buttons in Control Center's Now Playing, and on headphones) to the app that
last played sound and registered for them with MPRemoteCommandCenter. This
module registers LuxTunes there and keeps MPNowPlayingInfoCenter told what
is playing, so Control Center shows the song.

It offers what ui/mpris.py offers on Linux (active, changed(), close()), so
the window uses either the same way. The commands may arrive on another
thread; a queued Qt signal brings each one to the window's thread.

Uses PyObjC (the MediaPlayer framework); without it, LuxTunes runs without
media keys. No network access.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Qt, Signal

log = logging.getLogger(__name__)

SUCCESS = 0                       # MPRemoteCommandHandlerStatusSuccess
PLAYING, PAUSED, STOPPED = 1, 2, 3   # MPNowPlayingPlaybackState


class MacNowPlaying(QObject):
    """`controls` is the same dictionary ui/mpris.Mpris takes: play_pause, stop,
    next, previous, plus current() -> the song dict or None and playing() -> bool."""

    command = Signal(str)

    def __init__(self, controls: dict, parent=None):
        super().__init__(parent)
        self.controls = controls
        self._targets = []
        self._center = None
        self._info = None
        self.command.connect(self._run, Qt.ConnectionType.QueuedConnection)
        try:
            import MediaPlayer
        except ImportError:
            log.info("no PyObjC MediaPlayer framework: media keys won't reach LuxTunes")
            return
        self._mp = MediaPlayer
        center = MediaPlayer.MPRemoteCommandCenter.sharedCommandCenter()
        for name, action in (("togglePlayPauseCommand", "play_pause"),
                             ("playCommand", "play"), ("pauseCommand", "pause"),
                             ("nextTrackCommand", "next"),
                             ("previousTrackCommand", "previous"), ("stopCommand", "stop")):
            remote = getattr(center, name)()
            remote.setEnabled_(True)
            self._targets.append((remote, remote.addTargetWithHandler_(self._handler(action))))
        self._center = center
        self._info = MediaPlayer.MPNowPlayingInfoCenter.defaultCenter()
        log.info("media keys: registered with the system's Now Playing")

    def _handler(self, action: str):
        def handle(_event):
            self.command.emit(action)
            return SUCCESS
        return handle

    def _run(self, action: str):
        log.info("media key from the system (%s)", action)
        playing = self.controls["playing"]()
        if action == "play":
            if not playing:
                self.controls["play_pause"]()
        elif action == "pause":
            if playing:
                self.controls["play_pause"]()
        else:
            self.controls[action]()

    @property
    def active(self) -> bool:
        return self._center is not None

    def changed(self):
        """Tell the system the song or play/pause changed (call after each change)."""
        if self._info is None:
            return
        mp = self._mp
        track = self.controls["current"]()
        if track is None:
            self._info.setNowPlayingInfo_(None)
            self._info.setPlaybackState_(STOPPED)
            return
        info = {mp.MPMediaItemPropertyTitle: track.get("name") or "",
                mp.MPMediaItemPropertyArtist: track.get("artist") or "",
                mp.MPMediaItemPropertyAlbumTitle: track.get("album") or "",
                mp.MPNowPlayingInfoPropertyPlaybackRate: 1.0 if self.controls["playing"]() else 0.0}
        length = int(track.get("total_time") or 0)
        if length > 0:
            info[mp.MPMediaItemPropertyPlaybackDuration] = length / 1000
        self._info.setNowPlayingInfo_(info)
        self._info.setPlaybackState_(PLAYING if self.controls["playing"]() else PAUSED)

    def close(self):
        if self._center is None:
            return
        for remote, target in self._targets:
            try:
                remote.removeTarget_(target)
            except Exception:
                pass
        self._targets = []
        if self._info is not None:
            self._info.setNowPlayingInfo_(None)
        self._center = None
        self._info = None
