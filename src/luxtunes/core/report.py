"""Help → Report a Problem…: LuxTunes' own logs gathered into one report, with
personal details taken out first, so it can be sent to the developer.

The logs (all in the Sync logs folder beside the library, or beside it):
"LuxTunes log.txt" (and its older half), crash.log, the newest sync logs,
and logs sent by paired TVs ("TV log - <name>.txt").

Cleaning (Cleaner) replaces, wherever they appear:
  * the home folder (with "~"), the user name, and the computer's name;
  * the library's name, the LuxTunes Media folder, and every file path in
    it (shown as "<media folder>/…" with the file's extension kept, so the
    kind of file is still known);
  * the names, serial numbers, and keys of iPods, phones, and TVs, also in a
    phone's desktop address ("mtp:host=<maker>_<model>_<serial>") and a
    Windows device path ("usb#vid_…&pid_…#<serial>");
  * song, artist, album, show, podcast, episode, and playlist names, when
    they appear in quotes (as the logs write them), as a folder or file name
    in a path, or as a tag line FFmpeg prints ("title : …");
  * e-mail addresses and network addresses.
What is left is what is needed to find a problem: times, steps, error
messages, file kinds, sizes, and LuxTunes' own names for things. No Qt in
here.
"""

from __future__ import annotations

import getpass
import ipaddress
import os
import re
import socket
import sqlite3
from datetime import datetime
from pathlib import Path

ADDRESS = "metric-ambient@mailbox.org"        # where reports go
SUBJECT = "LuxTunes problem report"
SYNC_LOGS = 3                                 # the newest sync logs included
MOST_CHARACTERS = 2_000_000                   # a log longer than this: only its end
SHORTEST_NAME = 3                             # shorter names are left (they match too much)

# Text in quotes, as the logs write names: 'Name', "Name", “Name”, ‘Name’.
QUOTED = re.compile(r"'([^'\n]{1,300})'|\"([^\"\n]{1,300})\"|“([^”\n]{1,300})”|‘([^’\n]{1,300})’")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
IPV4 = re.compile(r"(?<!version )(?<!LuxTunes )(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
IPV6 = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{1,4}:){2,7}[0-9A-Fa-f]{1,4}(?![\w:])")
# Where a path in a log line ends: a quote, a bracket, " (", ", ", " -> ", a tab, or the line's end.
PATH_END = r"(?=['\"”’)\]\t]| \(|, | -> |$)"
PATH = re.compile(r"(?:(?<![\w.])/|~/|\b[A-Za-z]:\\)[^\n]*?" + PATH_END, re.MULTILINE)
TAG_LINE = re.compile(r"^(\s+(?:title|artist|album_artist|album|composer|show|comment|"
                      r"description|synopsis|lyrics[^:]*)\s*:\s).+$", re.MULTILINE | re.IGNORECASE)
TRACK_NUMBER = re.compile(r"^\d{1,3}(?:-\d{1,3})?[ .]+")
MTP_HOST = re.compile(r"(mtp:host=)[^/\s'\"]+")
USB_PATH = re.compile(r"(usb#vid_[0-9a-f]{4}&pid_[0-9a-f]{4}#)[^#\\/\s'\"]+", re.IGNORECASE)
SERIAL = re.compile(r"\b(serial(?: number)?\s*[:=]?\s*)(?!<)[A-Za-z0-9]{6,}", re.IGNORECASE)
# Folder names of the system and of LuxTunes itself, written as they are
# (a song called "Run" is still a name; the folder /run is not).
SYSTEM_PARTS = {
    "run", "user", "home", "media", "mnt", "tmp", "var", "usr", "lib", "etc", "opt", "srv",
    "proc", "dev", "sys", "share", "local", "gvfs", "src", "storage", "emulated", "sdcard",
    ".local", ".config", ".cache", "Music", "Videos", "Movies", "TV Shows", "Podcasts",
    "Audiobooks", "Playlists", "iPod_Control", "LuxTunes", "LuxTunes Media",
    "Internal shared storage", "Downloads", "Documents", "Desktop", "Pictures", "Sync logs",
    "Backups", "Reports", "Users", "Volumes", "Android", "Applications",
}


class Cleaner:
    """Takes personal details out of log text (see the module's notes)."""

    def __init__(self, home: str = "", user: str = "", computer: str = "",
                 library_name: str = "", media_folder: str = "", devices=(),
                 names=()):
        self.media = media_folder.rstrip("/\\")
        self.home = home.rstrip("/\\")
        # (text, replacement), the longest first, so a longer name is not cut
        # by a shorter one inside it.
        swaps = [(name, "<device>") for name in devices]
        swaps += [(library_name, "<library>"), (computer, "<computer>"), (user, "<user>")]
        self.swaps = sorted(((t, r) for t, r in swaps if t and len(t) >= SHORTEST_NAME),
                            key=lambda pair: -len(pair[0]))
        self.names = {n.casefold() for n in names if n and len(n) >= SHORTEST_NAME}

    def clean(self, text: str) -> str:
        if self.media:
            pattern = re.escape(self.media) + r"[/\\][^\n]*?" + PATH_END
            text = re.sub(pattern, _media_path, text, flags=re.MULTILINE)
            text = text.replace(self.media, "<media folder>")
        if self.home:
            text = text.replace(self.home, "~")
        text = EMAIL.sub("<e-mail>", text)
        text = TAG_LINE.sub(lambda m: m.group(1) + "<tag>", text)
        text = MTP_HOST.sub(r"\1<device>", text)
        text = USB_PATH.sub(r"\1<device>", text)
        text = PATH.sub(self._path, text)
        text = QUOTED.sub(self._quoted, text)
        for found, replacement in self.swaps:
            # (An underscore separates too: "motorola_one_<serial>".)
            text = re.sub(r"(?<![A-Za-z0-9])" + re.escape(found) + r"(?![A-Za-z0-9])",
                          replacement, text, flags=re.IGNORECASE)
        text = SERIAL.sub(r"\1<device>", text)
        text = IPV4.sub(_address, text)
        text = IPV6.sub(_address, text)
        return text

    def _known(self, text: str) -> bool:
        text = text.strip().casefold()
        return text in self.names or TRACK_NUMBER.sub("", text) in self.names

    def _path(self, match: re.Match) -> str:
        """Each folder or file name in a path that is one of the library's names."""
        parts = re.split(r"([/\\])", match.group(0))
        for i, part in enumerate(parts):
            if part in ("/", "\\", "") or part.startswith("<") or part in SYSTEM_PARTS:
                continue
            stem, dot, suffix = part.rpartition(".")
            if dot and 1 <= len(suffix) <= 5 and self._known(stem):
                parts[i] = f"<name>.{suffix}"
            elif self._known(part):
                parts[i] = "<name>"
        return "".join(parts)

    def _quoted(self, match: re.Match) -> str:
        inner = next(group for group in match.groups() if group is not None)
        if self._known(inner):
            return match.group(0).replace(inner, "<name>")
        return match.group(0)


def _media_path(match: re.Match) -> str:
    """A file in the LuxTunes Media folder: only its kind (extension) stays."""
    suffix = Path(match.group(0)).suffix
    return f"<media folder>/…{suffix if 1 < len(suffix) <= 6 else ''}"


def _address(match: re.Match) -> str:
    text = match.group(0)
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return text                                # (a version number, say)
    return text if address.is_loopback or address.is_unspecified else "<network address>"


def cleaner_for(conn: sqlite3.Connection) -> Cleaner:
    """A Cleaner that knows this library's names, devices, and folders."""
    from luxtunes.core import library, organize, tv_streaming
    try:
        user = getpass.getuser()
    except Exception:
        user = os.environ.get("USER") or os.environ.get("USERNAME") or ""
    devices = set()
    for row in conn.execute("SELECT device_key, name, pending_name, serial FROM devices"):
        devices.update(v for v in row if v)
    for tv in tv_streaming.tvs(conn).values():
        devices.add(str(tv.get("name") or ""))
    names = set()
    for row in conn.execute("SELECT name, artist, album_artist, album, show, composer "
                            "FROM tracks"):
        names.update(v for v in row if isinstance(v, str))
    names.update(r[0] for r in conn.execute("SELECT name FROM playlists") if r[0])
    for table, column in (("podcast_feeds", "title"), ("podcast_feeds", "author"),
                          ("podcast_episodes", "title")):
        try:
            names.update(r[0] for r in conn.execute(f"SELECT {column} FROM {table}") if r[0])
        except sqlite3.Error:
            pass
    try:
        media = str(organize.media_folder(conn))
    except Exception:
        media = ""
    return Cleaner(home=str(Path.home()), user=user, computer=socket.gethostname(),
                   library_name=library.library_name(conn), media_folder=media,
                   devices=devices, names=names)


def log_files(conn: sqlite3.Connection) -> list[tuple[str, Path]]:
    """The logs there are, as (what it is, file): the LuxTunes log, the crash
    log, logs sent by TVs, and the newest sync logs."""
    from luxtunes.core import sync_log
    folder = sync_log.folder_of(conn)
    if folder is None:
        return []
    found = []
    for name, title in (("LuxTunes log.txt.1", "LuxTunes log (older)"),
                        ("LuxTunes log.txt", "LuxTunes log")):
        if (folder / name).is_file():
            found.append((title, folder / name))
    if (folder.parent / "crash.log").is_file():
        found.append(("Crash log", folder.parent / "crash.log"))
    for path in sorted(folder.glob("TV log - *.txt")):
        found.append((path.stem, path))
    syncs = sorted((p for p in [*folder.glob("*.log"), *folder.glob("*.txt")] if p.is_file()
                    and not p.name.startswith(("LuxTunes log", "TV log - "))),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    for path in syncs[:SYNC_LOGS]:
        # "<date> <device> (song check).log": a check of an iPod's songs, not a sync.
        task = path.stem.rsplit(" (", 1)[1].rstrip(")") if path.stem.endswith(")") else "sync"
        when = datetime.fromtimestamp(path.stat().st_mtime)
        found.append((f"{task[:1].upper()}{task[1:]} log ({when:%b %-d, %H:%M})", path))
    return found


def read_log(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return f"(could not be read: {error.strerror or error})\n"
    if len(text) > MOST_CHARACTERS:
        text = "(only the end of this log)\n" + text[-MOST_CHARACTERS:]
    return text


def build(logs: list[tuple[str, Path]], cleaner: Cleaner, about: str = "") -> str:
    """The report: a short header (LuxTunes' version and the system), then
    each log, all cleaned."""
    import platform
    from luxtunes import __version__
    parts = [f"LuxTunes {__version__} problem report, {datetime.now():%Y-%m-%d %H:%M}",
             f"System: {platform.system()} {platform.release()} ({platform.machine()}), "
             f"Python {platform.python_version()}"]
    if about.strip():
        parts += ["", "What happened:", about.strip()]
    for title, path in logs:
        parts += ["", f"===== {title} =====", read_log(path).rstrip()]
    return cleaner.clean("\n".join(parts)) + "\n"


def save_name() -> str:
    return f"LuxTunes report {datetime.now():%Y-%m-%d %H.%M.%S}.txt"


def save(text: str, folder: Path) -> Path:
    """The report as a file in `folder` (a new name each time), private."""
    from luxtunes.core.paths import make_private
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / save_name()
    path.write_text(text, encoding="utf-8")
    make_private(path)
    return path
