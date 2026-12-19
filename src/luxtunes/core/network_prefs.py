"""Preferences → Network: what may go online without asking each time.

Everything is off until you turn it on, and turning one on asks you to
confirm first (ui/preferences.py). With a feature off, LuxTunes asks before
each use, as it always has; with it on, it goes ahead (the status bar still
says when it connects, and the request is logged).

  updates           check GitHub for a new LuxTunes when it starts (it never
                    installs one without asking)
  track_info        Get Track Info Online… without the question
  lyrics            Get Lyrics Online… without the question
  cd_names          look up an inserted CD's names without the question
  podcasts          Refresh podcasts without the question (shown in Podcast Settings)
  podcasts_startup  …and refresh them when LuxTunes starts (needs podcasts)
  wifi_sync         let phones paired by USB sync over the local network (LuxTunes
                    listens while it is open)
                    (it never reaches the internet: core/android/wifi.py)
  tv_streaming      let TVs paired with a one-time code play the library over the
                    local network (LuxTunes listens while it is open; only TVs,
                    never phones: core/tv_streaming.py)
  home_share        share this library as the Home Library: computers paired with a
                    one-time code send it the songs they add and the details they
                    edit, and get each other's edits (LuxTunes listens while it is
                    open: core/home_library.py)
  home_connect      connect this library to a Home Library on another computer
                    (paired with a one-time code): songs added here are sent there,
                    edits go both ways, and its songs can be copied here

Kept in the library's own settings, so they stay with your library.
"""

from __future__ import annotations

import sqlite3

from luxtunes.core.db import get_setting, set_setting

FEATURES = {
    "updates": "Check for updates when LuxTunes starts",
    "track_info": "Get Track Info Online without asking",
    "lyrics": "Get Lyrics Online without asking",
    "cd_names": "Look up CD track names without asking",
    "podcasts": "Refresh podcasts without asking",
    "podcasts_startup": "Refresh podcasts when LuxTunes starts",
    "wifi_sync": "Sync phones over Wi-Fi",
    "tv_streaming": "Stream to TVs on your network",
    "home_share": "Share This Library",
    "home_connect": "Connect to a Home Library",
}
LOCAL = {"wifi_sync", "tv_streaming", "home_share", "home_connect"}   # never the internet
# Only one of these at a time: a library is the Home Library, or connected to one.
EITHER = ("home_share", "home_connect")

# What each one sends, and to whom (shown when you turn it on).
SENDS = {
    "updates": "Checks GitHub for a new version when LuxTunes starts.\n"
               "You choose whether to install it.",
    "track_info": "The names, artists, and albums of the songs you choose are sent to "
                  "MusicBrainz, and covers come from the Cover Art Archive.",
    "lyrics": "The names, artists, albums, and lengths of the songs you choose are sent to "
              "LRCLIB.",
    "cd_names": "When you insert a CD, its layout (track lengths, not your music) is sent to "
                "MusicBrainz, and its cover comes from the Cover Art Archive.",
    "podcasts": "LuxTunes contacts the website of each podcast you subscribe to, and downloads "
                "new episodes from it. Those sites (and services they use to count listeners) "
                "see your IP address, as they would for any podcast app.",
    "podcasts_startup": "Each time LuxTunes starts, it checks your podcasts for new episodes "
                        "and downloads them.",
    "wifi_sync": "Lets a phone paired by cable sync over Wi-Fi from the LuxTunes app\n"
                 "while LuxTunes is open.",
    "tv_streaming": "Lets a TV paired with Pair a TV… play your library from the\n"
                    "LuxTunes TV app while LuxTunes is open.",
    "home_share": "This computer becomes the Home Library, the one that keeps every song. "
                  "Computers you pair with it send it the songs they add and the details they "
                  "edit, and can copy its songs. This works only on your home network, while "
                  "LuxTunes is open.",
    "home_connect": "This computer sends the songs you add and the details you edit to the "
                    "Home Library on another computer, and gets the edits made there. It "
                    "checks every 15 minutes while you are on your home network.",
}


def allowed(conn: sqlite3.Connection, feature: str) -> bool:
    if feature not in FEATURES:
        return False
    if feature == "podcasts_startup" and not allowed(conn, "podcasts"):
        return False
    return get_setting(conn, f"network.{feature}") == "1"


def set_allowed(conn: sqlite3.Connection, feature: str, on: bool) -> None:
    if feature not in FEATURES:
        raise ValueError(f"not a network feature: {feature}")
    set_setting(conn, f"network.{feature}", "1" if on else None)
    if on and feature in EITHER:
        for other in EITHER:
            if other != feature:
                set_setting(conn, f"network.{other}", None)
    if feature == "podcasts" and not on:
        set_setting(conn, "network.podcasts_startup", None)


def all_allowed(conn: sqlite3.Connection) -> dict[str, bool]:
    return {feature: allowed(conn, feature) for feature in FEATURES}
