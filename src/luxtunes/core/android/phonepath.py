"""Paths on a phone that is not a folder on the computer.

On Linux the desktop (gvfs) shows a phone as an ordinary folder, and the sync
(sync.py) uses ordinary paths. Windows has no such folder: a phone is reached
through Windows Portable Devices (wpd.py), which works with objects, not
paths. PhonePath lets the same sync code run on both: it is a path, like
pathlib's, whose reading and writing go to a Backend instead of the disk.

A PhonePath looks like /wpd-phone/<device>/<storage>/LuxTunes/..., where
<device> names a Backend registered with register(). The joining, parents,
names, and suffixes are pathlib's own (PurePosixPath); exists, stat, read,
write, mkdir, unlink, rmdir, and iterdir go to the backend.

The helpers below (phone_root, listdir, walk_files, disk_usage, copy_in,
copy_out) take either kind of path, so sync.py calls them once for both.
No Qt in here.
"""

from __future__ import annotations

import os
import shutil
import stat as stat_module
from pathlib import Path, PurePosixPath

PREFIX = "/wpd-phone/"
CHUNK = 1024 * 1024


class Backend:
    """What a phone needs to offer. Paths are tuples of names under the device
    (the first is the storage: ("Internal shared storage", "LuxTunes", ...)).
    Missing things raise FileNotFoundError; other problems OSError."""

    def entries(self, parts: tuple[str, ...]) -> list[tuple[str, bool, int, float]]:
        """(name, is a folder, size, modified time) for everything in a folder."""
        raise NotImplementedError

    def info(self, parts: tuple[str, ...]) -> tuple[bool, int, float]:
        """(is a folder, size, modified time)."""
        raise NotImplementedError

    def read(self, parts: tuple[str, ...]) -> bytes:
        raise NotImplementedError

    def write(self, parts: tuple[str, ...], source, size: int, stop=None, progress=None) -> None:
        """A new file from `source` (a file open for reading), `size` bytes. The
        folder must exist and the file must not. progress(wrote, size, finishing)."""
        raise NotImplementedError

    def make_folder(self, parts: tuple[str, ...]) -> None:
        raise NotImplementedError

    def remove(self, parts: tuple[str, ...]) -> None:
        """A file, or an empty folder (OSError if it is not empty)."""
        raise NotImplementedError

    def usage(self, storage: str) -> tuple[int, int]:
        """(capacity, free) of a storage, in bytes."""
        raise NotImplementedError

    def remove_many(self, many: list[tuple[str, ...]]) -> dict:
        """Several files (missing ones count as removed). Returns {parts: error}
        for those that could not be removed. A backend that can remove them in
        one request to the phone does so."""
        errors = {}
        for parts in many:
            try:
                self.remove(parts)
            except FileNotFoundError:
                pass
            except OSError as error:
                errors[parts] = error
        return errors


_BACKENDS: dict[str, Backend] = {}


def register(device: str, backend: Backend) -> None:
    _BACKENDS[device] = backend


def unregister(device: str) -> None:
    _BACKENDS.pop(device, None)


class _Stat:
    def __init__(self, folder: bool, size: int, mtime: float):
        self.st_mode = stat_module.S_IFDIR if folder else stat_module.S_IFREG
        self.st_size = size
        self.st_mtime = mtime
        self.st_mtime_ns = int(mtime * 1e9)


class PhonePath(PurePosixPath):
    """A path on a phone reached through a Backend (see the module's docstring)."""

    def _split(self) -> tuple[Backend, tuple[str, ...]]:
        parts = self.parts
        if len(parts) < 3 or parts[1] != PREFIX.strip("/"):
            raise FileNotFoundError(2, "not a phone path", str(self))
        backend = _BACKENDS.get(parts[2])
        if backend is None:
            raise FileNotFoundError(2, "the phone is not connected", str(self))
        return backend, tuple(parts[3:])

    # -- what pathlib.Path offers, as used by the sync --
    def stat(self):
        backend, parts = self._split()
        if not parts:
            return _Stat(True, 0, 0.0)
        return _Stat(*backend.info(parts))

    def exists(self) -> bool:
        try:
            self.stat()
            return True
        except OSError:
            return False

    def is_dir(self) -> bool:
        try:
            return stat_module.S_ISDIR(self.stat().st_mode)
        except OSError:
            return False

    def is_file(self) -> bool:
        try:
            return stat_module.S_ISREG(self.stat().st_mode)
        except OSError:
            return False

    def iterdir(self):
        backend, parts = self._split()
        for name, *_ in backend.entries(parts):
            yield self / name

    def read_bytes(self) -> bytes:
        backend, parts = self._split()
        return backend.read(parts)

    def read_text(self, encoding: str = "utf-8", errors: str = "strict") -> str:
        return self.read_bytes().decode(encoding, errors)

    def write_bytes(self, data: bytes) -> int:
        import io
        backend, parts = self._split()
        self.unlink(missing_ok=True)                 # a phone cannot change a file in place
        backend.write(parts, io.BytesIO(data), len(data))
        return len(data)

    def write_text(self, text: str, encoding: str = "utf-8") -> int:
        return self.write_bytes(text.encode(encoding))

    def unlink(self, missing_ok: bool = False) -> None:
        try:
            if self.is_dir():
                raise IsADirectoryError(21, "is a folder", str(self))
            backend, parts = self._split()
            backend.remove(parts)
        except FileNotFoundError:
            if not missing_ok:
                raise

    def rmdir(self) -> None:
        if not self.is_dir():
            raise NotADirectoryError(20, "not a folder", str(self))
        backend, parts = self._split()
        backend.remove(parts)

    def mkdir(self, mode: int = 0o777, parents: bool = False, exist_ok: bool = False) -> None:
        if self.is_dir():
            if exist_ok:
                return
            raise FileExistsError(17, "already there", str(self))
        if not self.parent.is_dir():
            if not parents or self.parent == self:     # (the top: the phone is gone)
                raise FileNotFoundError(2, "no such folder", str(self.parent))
            self.parent.mkdir(parents=True, exist_ok=True)
        backend, parts = self._split()
        backend.make_folder(parts)

    def copy_from(self, source: str, stop=None, progress=None) -> None:
        """Copy a file from the computer to here (a new file)."""
        backend, parts = self._split()
        size = os.path.getsize(source)
        with open(source, "rb") as f:
            backend.write(parts, f, size, stop, progress)


# Told when the phone is slow to answer one request (a backend calls
# waiting()), so the sync can say what it is waiting for instead of seeming to
# hang. A listener takes (what was asked, seconds waited so far).
_waiting_listeners: list = []


def on_waiting(listener) -> None:
    _waiting_listeners.append(listener)


def not_waiting(listener) -> None:
    if listener in _waiting_listeners:
        _waiting_listeners.remove(listener)


def waiting(what: str, seconds: float) -> None:
    for listener in list(_waiting_listeners):
        try:
            listener(what, seconds)
        except Exception:                       # (a listener's problem is not the phone's)
            pass


def is_phone(path) -> bool:
    return isinstance(path, PhonePath) or str(path).replace("\\", "/").startswith(PREFIX)


def phone_root(storage: str):
    """The path for a storage's folder: a PhonePath for a phone reached through
    a Backend, else an ordinary Path."""
    if is_phone(storage):
        return PhonePath(str(storage).replace("\\", "/"))
    return Path(storage)


def listdir(path) -> list[str]:
    if isinstance(path, PhonePath):
        return [p.name for p in path.iterdir()]
    return os.listdir(path)


def walk_files(folder):
    """Every file under folder, as paths."""
    if not isinstance(folder, PhonePath):
        for here, _, files in os.walk(folder):
            for name in files:
                yield Path(here) / name
        return
    backend, parts = folder._split()
    try:
        entries = backend.entries(parts)
    except FileNotFoundError:
        return
    for name, is_folder, *_ in entries:
        if is_folder:
            yield from walk_files(folder / name)
        else:
            yield folder / name


def disk_usage(storage) -> tuple[int, int]:
    """(capacity, free) of a storage folder."""
    if is_phone(storage):
        path = phone_root(storage)
        backend, parts = path._split()
        return backend.usage(parts[0])
    usage = shutil.disk_usage(storage)
    return usage.total, usage.free


def remove_files(paths: list[PhonePath]) -> dict:
    """Remove files on a phone, as few requests as the backend allows. Returns
    {path: error} for those that could not be removed."""
    errors = {}
    by_backend: dict[int, tuple[Backend, list]] = {}
    for path in paths:
        backend, parts = path._split()
        by_backend.setdefault(id(backend), (backend, []))[1].append((path, parts))
    for backend, items in by_backend.values():
        failed = backend.remove_many([parts for _, parts in items])
        errors.update({path: failed[parts] for path, parts in items if parts in failed})
    return errors


def copy_out(source: PhonePath, target: str) -> None:
    """A file from the phone, copied to the computer."""
    with open(target, "wb") as out:
        out.write(source.read_bytes())


class FolderBackend(Backend):
    """A Backend over an ordinary folder, holding one folder per storage. For
    the tests: the sync runs through PhonePath exactly as it does on Windows,
    and the results can be looked at as ordinary files."""

    def __init__(self, folder: str):
        self.folder = Path(folder)

    def _path(self, parts) -> Path:
        return self.folder.joinpath(*parts)

    def entries(self, parts):
        path = self._path(parts)
        if not path.is_dir():
            raise FileNotFoundError(2, "no such folder", str(path))
        return [(p.name, p.is_dir(), p.stat().st_size, p.stat().st_mtime)
                for p in sorted(path.iterdir())]

    def info(self, parts):
        st = os.stat(self._path(parts))
        return stat_module.S_ISDIR(st.st_mode), st.st_size, st.st_mtime

    def read(self, parts):
        return self._path(parts).read_bytes()

    def write(self, parts, source, size, stop=None, progress=None):
        path = self._path(parts)
        if not path.parent.is_dir():
            raise FileNotFoundError(2, "no such folder", str(path.parent))
        if path.exists():
            raise FileExistsError(17, "already there", str(path))
        wrote = 0
        with open(path, "wb") as out:
            while block := source.read(CHUNK):
                if stop is not None and stop.is_set():
                    break
                out.write(block)
                wrote += len(block)
                if progress is not None:
                    progress(wrote, size, False)
        if stop is not None and stop.is_set():
            path.unlink()
            from luxtunes.core.ipod.sync import SyncCancelled
            raise SyncCancelled()

    def make_folder(self, parts):
        self._path(parts).mkdir()

    def remove(self, parts):
        path = self._path(parts)
        if path.is_dir():
            path.rmdir()
        else:
            path.unlink()

    def usage(self, storage):
        usage = shutil.disk_usage(self._path((storage,)))
        return usage.total, usage.free
