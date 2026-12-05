"""Android phones on a Mac, over USB file transfer (MTP), through libmtp.

A Mac does not show a phone as a folder, so LuxTunes talks to it itself with
libmtp (the open MTP library, loaded with ctypes: the copy that comes with
LuxTunes, else one installed with Homebrew or MacPorts). As on Windows
(wpd.py), the phone's storages are PhonePaths (phonepath.py), and the sync
runs on them unchanged.

- libmtp and the USB library under it are not made for several threads at
  once, so every call goes through one thread of its own (_Worker).
- Looking for phones asks the USB bus, so it is done only when something was
  plugged in or unplugged (mac_devices.usb_fingerprint), or every RETRY
  seconds while a phone could not be opened, and never while a sync is
  working with a phone.
- A phone can be opened by one program at a time. Image Capture, Photos, and
  Android File Transfer take a phone as soon as it is plugged in; then it
  cannot be opened here, and problems() says so, to be shown.
- Objects on the phone have numbers (ids); paths are found by listing each
  folder, and the listings are kept until something in that folder changes.

Only used on a Mac. No Qt in here.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import io
import logging
import os
import queue
import sys
import tempfile
import threading
import time
from ctypes import POINTER, Structure, c_char_p, c_int, c_int64, c_uint8, c_uint16, \
    c_uint32, c_uint64, c_void_p

from luxtunes.core.android import phonepath

log = logging.getLogger(__name__)

ROOT = 0xFFFFFFFF                 # a storage's top folder (LIBMTP_FILES_AND_FOLDERS_ROOT)
FILETYPE_FOLDER = 0
FILETYPE_UNKNOWN = 44             # (the last of LIBMTP_filetype_t)
ERROR_NO_DEVICE_ATTACHED = 5
RETRY = 10                        # seconds between tries to open a phone that was busy
KEY_PREFIX = "mtp-"
BUSY_PROBLEM = ("“{name}” is plugged in, but another app is using it. Quit Image Capture, "
                "Photos, and Android File Transfer, then unplug the phone and plug it in "
                "again.")


# ---- libmtp's structures (libmtp.h) -----------------------------------------------------

class _DeviceEntry(Structure):
    _fields_ = [("vendor", c_char_p), ("vendor_id", c_uint16), ("product", c_char_p),
                ("product_id", c_uint16), ("device_flags", c_uint32)]


class _RawDevice(Structure):
    _fields_ = [("device_entry", _DeviceEntry), ("bus_location", c_uint32), ("devnum", c_uint8)]


class _Error(Structure):
    pass


_Error._fields_ = [("errornumber", c_int), ("error_text", c_char_p), ("next", POINTER(_Error))]


class _Storage(Structure):
    pass


_Storage._fields_ = [("id", c_uint32), ("StorageType", c_uint16), ("FilesystemType", c_uint16),
                     ("AccessCapability", c_uint16), ("MaxCapacity", c_uint64),
                     ("FreeSpaceInBytes", c_uint64), ("FreeSpaceInObjects", c_uint64),
                     ("StorageDescription", c_char_p), ("VolumeIdentifier", c_char_p),
                     ("next", POINTER(_Storage)), ("prev", POINTER(_Storage))]


class _Device(Structure):
    """The start of LIBMTP_mtpdevice_t: only the fields read here."""
    _fields_ = [("object_bitsize", c_uint8), ("params", c_void_p), ("usbinfo", c_void_p),
                ("storage", POINTER(_Storage)), ("errorstack", POINTER(_Error))]


class _File(Structure):
    pass


_File._fields_ = [("item_id", c_uint32), ("parent_id", c_uint32), ("storage_id", c_uint32),
                  ("filename", c_char_p), ("filesize", c_uint64), ("modificationdate", c_int64),
                  ("filetype", c_int), ("next", POINTER(_File))]

_Progress = ctypes.CFUNCTYPE(c_int, c_uint64, c_uint64, c_void_p)


def _library_paths() -> list[str]:
    paths = []
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        paths += [os.path.join(base, name) for name in ("libmtp.9.dylib", "libmtp.dylib")]
        contents = os.path.dirname(os.path.dirname(os.path.realpath(sys.executable)))
        paths += [os.path.join(contents, "Frameworks", "libmtp.9.dylib")]
    found = ctypes.util.find_library("mtp")
    if found:
        paths.append(found)
    paths += ["/opt/homebrew/lib/libmtp.9.dylib", "/usr/local/lib/libmtp.9.dylib",
              "/opt/local/lib/libmtp.9.dylib", "libmtp.so.9"]
    return paths


_lib = None


def library():
    """libmtp, loaded once (OSError if it is not there)."""
    global _lib
    if _lib is not None:
        return _lib
    problems = []
    for path in _library_paths():
        try:
            lib = ctypes.CDLL(path)
            break
        except OSError as error:
            problems.append(str(error))
    else:
        raise OSError(errno.ENOENT, "libmtp was not found (" + "; ".join(problems[-2:]) + ")")
    device = POINTER(_Device)
    lib.LIBMTP_Init.restype = None
    lib.LIBMTP_Detect_Raw_Devices.argtypes = [POINTER(POINTER(_RawDevice)), POINTER(c_int)]
    lib.LIBMTP_Detect_Raw_Devices.restype = c_int
    lib.LIBMTP_Open_Raw_Device_Uncached.argtypes = [POINTER(_RawDevice)]
    lib.LIBMTP_Open_Raw_Device_Uncached.restype = device
    lib.LIBMTP_Release_Device.argtypes = [device]
    lib.LIBMTP_Release_Device.restype = None
    for name in ("LIBMTP_Get_Manufacturername", "LIBMTP_Get_Modelname",
                 "LIBMTP_Get_Serialnumber", "LIBMTP_Get_Friendlyname"):
        getattr(lib, name).argtypes = [device]
        getattr(lib, name).restype = c_void_p            # (a string to free)
    lib.LIBMTP_Get_Storage.argtypes = [device, c_int]
    lib.LIBMTP_Get_Storage.restype = c_int
    lib.LIBMTP_Get_Files_And_Folders.argtypes = [device, c_uint32, c_uint32]
    lib.LIBMTP_Get_Files_And_Folders.restype = POINTER(_File)
    lib.LIBMTP_destroy_file_t.argtypes = [POINTER(_File)]
    lib.LIBMTP_destroy_file_t.restype = None
    lib.LIBMTP_Get_File_To_File_Descriptor.argtypes = [device, c_uint32, c_int, _Progress,
                                                       c_void_p]
    lib.LIBMTP_Get_File_To_File_Descriptor.restype = c_int
    lib.LIBMTP_Send_File_From_File_Descriptor.argtypes = [device, c_int, POINTER(_File),
                                                          _Progress, c_void_p]
    lib.LIBMTP_Send_File_From_File_Descriptor.restype = c_int
    lib.LIBMTP_Create_Folder.argtypes = [device, c_char_p, c_uint32, c_uint32]
    lib.LIBMTP_Create_Folder.restype = c_uint32
    lib.LIBMTP_Delete_Object.argtypes = [device, c_uint32]
    lib.LIBMTP_Delete_Object.restype = c_int
    lib.LIBMTP_Get_Errorstack.argtypes = [device]
    lib.LIBMTP_Get_Errorstack.restype = POINTER(_Error)
    lib.LIBMTP_Clear_Errorstack.argtypes = [device]
    lib.LIBMTP_Clear_Errorstack.restype = None
    lib.LIBMTP_Init()
    _lib = lib
    return lib


_libc = None


def _take_string(pointer: int | None) -> str:
    """A string libmtp made for the caller, read and freed."""
    global _libc
    if not pointer:
        return ""
    text = ctypes.string_at(pointer).decode("utf-8", "replace").strip()
    if _libc is None:
        _libc = ctypes.CDLL(ctypes.util.find_library("c"))
        _libc.free.argtypes = [c_void_p]
    _libc.free(pointer)
    return text


# ---- One thread for every libmtp call ------------------------------------------------------

class _Worker:
    def __init__(self):
        self.jobs: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, name="phone (MTP)", daemon=True).start()

    def _run(self):
        while True:
            job, args, kwargs, answer = self.jobs.get()
            try:
                answer.put((True, job(*args, **kwargs)))
            except BaseException as error:              # (handed to the caller)
                answer.put((False, error))

    def call(self, job, *args, **kwargs):
        if threading.current_thread().name == "phone (MTP)":
            return job(*args, **kwargs)
        answer: queue.Queue = queue.Queue(maxsize=1)
        self.jobs.put((job, args, kwargs, answer))
        ok, result = answer.get()
        if ok:
            return result
        raise result


_worker: _Worker | None = None
_worker_lock = threading.Lock()


def _call(job, *args, **kwargs):
    global _worker
    with _worker_lock:
        if _worker is None:
            _worker = _Worker()
    return _worker.call(job, *args, **kwargs)


class MtpError(OSError):
    pass


# ---- An open phone ---------------------------------------------------------------------

class MtpBackend(phonepath.Backend):
    """A phone opened with libmtp (see phonepath.Backend). Paths are tuples whose
    first name is the storage's ("Internal shared storage")."""

    def __init__(self, device, where: tuple[int, int], maker: str, model: str, serial: str):
        self.device = device                       # POINTER(_Device)
        self.where = where                         # (USB bus location, device number)
        self.maker, self.model, self.serial = maker, model, serial
        self.lock = threading.RLock()              # one sync step at a time
        self.closed = False
        self._listings: dict[tuple[int, int], dict] = {}
        self._storages: dict[str, tuple[int, int, int]] | None = None

    @property
    def key(self) -> str:
        return KEY_PREFIX + (self.serial or f"{self.where[0]}-{self.where[1]}")

    # -- libmtp, on its thread --
    def _problem(self, what: str) -> MtpError:
        texts = []
        if not self.closed:
            lib = library()
            error = lib.LIBMTP_Get_Errorstack(self.device)
            while error:
                if error.contents.error_text:
                    texts.append(error.contents.error_text.decode("utf-8", "replace").strip())
                error = error.contents.next
            lib.LIBMTP_Clear_Errorstack(self.device)
        detail = texts[-1] if texts else "the phone did not answer"
        return MtpError(errno.EIO, f"{what}: {detail}")

    def _read_storages(self) -> dict[str, tuple[int, int, int]]:
        """Storage name -> (id, capacity, free). Read again until there is one
        (a locked phone shows none)."""
        if self._storages:
            return self._storages
        lib = library()
        if lib.LIBMTP_Get_Storage(self.device, 0) != 0:
            lib.LIBMTP_Clear_Errorstack(self.device)
        found = {}
        storage = self.device.contents.storage
        while storage:
            s = storage.contents
            name = (s.StorageDescription or s.VolumeIdentifier or b"").decode("utf-8", "replace")
            name = name.strip() or f"Storage {s.id:08X}"
            if name in found:
                name = f"{name} ({s.id:08X})"
            found[name] = (s.id, s.MaxCapacity, s.FreeSpaceInBytes)
            storage = s.next
        self._storages = found
        return found

    def storages(self) -> dict[str, tuple[int, int, int]]:
        return _call(self._read_storages)

    def _listing(self, storage: int, folder: int) -> dict:
        """name (casefolded) -> (id, is a folder, size, modified, name) in a folder."""
        key = (storage, folder)
        if key not in self._listings:
            lib = library()
            found = {}
            entry = lib.LIBMTP_Get_Files_And_Folders(self.device, storage, folder)
            while entry:
                f = entry.contents
                name = (f.filename or b"").decode("utf-8", "replace")
                if name:
                    found[name.casefold()] = (f.item_id, f.filetype == FILETYPE_FOLDER,
                                              int(f.filesize), float(f.modificationdate), name)
                following = f.next
                lib.LIBMTP_destroy_file_t(entry)
                entry = following
            lib.LIBMTP_Clear_Errorstack(self.device)
            self._listings[key] = found
        return self._listings[key]

    def _find(self, parts: tuple[str, ...]) -> tuple[int, int, bool, int, float]:
        """(storage id, object id, is a folder, size, modified); FileNotFoundError if not there."""
        storages = self._read_storages()
        if not parts or parts[0] not in storages:
            raise FileNotFoundError(2, "no such storage on the phone", "/".join(parts))
        storage = storages[parts[0]][0]
        object_id, folder, size, modified = ROOT, True, 0, 0.0
        for name in parts[1:]:
            if not folder:
                raise FileNotFoundError(2, "not a folder", "/".join(parts))
            entry = self._listing(storage, object_id).get(name.casefold())
            if entry is None:
                raise FileNotFoundError(2, "not on the phone", "/".join(parts))
            object_id, folder, size, modified = entry[:4]
        return storage, object_id, folder, size, modified

    def _changed(self, storage: int, folder: int) -> None:
        self._listings.pop((storage, folder), None)

    def _entries_now(self, parts):
        storage, object_id, folder, *_ = self._find(parts)
        if not folder:
            raise NotADirectoryError(20, "not a folder", "/".join(parts))
        return [(e[4], e[1], e[2], e[3]) for e in self._listing(storage, object_id).values()]

    def _info_now(self, parts):
        _, _, folder, size, modified = self._find(parts)
        return folder, size, modified

    def _read_now(self, parts):
        _, object_id, folder, *_ = self._find(parts)
        if folder:
            raise IsADirectoryError(21, "is a folder", "/".join(parts))
        with tempfile.TemporaryFile() as out:
            if library().LIBMTP_Get_File_To_File_Descriptor(
                    self.device, object_id, out.fileno(), _Progress(), None) != 0:
                raise self._problem("The file could not be read from the phone")
            out.seek(0)
            return out.read()

    def _write_now(self, parts, source, size, stop=None, progress=None):
        storage, parent, folder, *_ = self._find(parts[:-1])
        if not folder:
            raise NotADirectoryError(20, "not a folder", "/".join(parts[:-1]))
        if parts[-1].casefold() in self._listing(storage, parent):
            raise FileExistsError(17, "already on the phone", "/".join(parts))
        try:
            fd = source.fileno()
            spool = None
        except (AttributeError, io.UnsupportedOperation):
            spool = tempfile.TemporaryFile()
            spool.write(source.read())
            spool.seek(0)
            fd = spool.fileno()
        stopped = []

        def told(sent, total, _data):
            if stop is not None and stop.is_set():
                stopped.append(True)
                return 1                                    # (cancels the transfer)
            if progress is not None:
                try:
                    progress(int(sent), size, int(sent) >= size)
                except Exception:
                    pass
            return 0

        callback = _Progress(told)
        info = _File()
        info.filename = parts[-1].encode("utf-8")
        info.filesize = size
        info.filetype = FILETYPE_UNKNOWN
        info.parent_id = parent
        info.storage_id = storage
        try:
            result = library().LIBMTP_Send_File_From_File_Descriptor(
                self.device, fd, ctypes.byref(info), callback, None)
        finally:
            if spool is not None:
                spool.close()
            self._changed(storage, parent)
            self._storages = None                           # (free space changed)
        if stopped:
            self._remove_partial(storage, parent, parts[-1])
            from luxtunes.core.ipod.sync import SyncCancelled
            raise SyncCancelled()
        if result != 0:
            self._remove_partial(storage, parent, parts[-1])
            raise self._problem("The file could not be copied to the phone")

    def _remove_partial(self, storage: int, parent: int, name: str) -> None:
        entry = self._listing(storage, parent).get(name.casefold())
        if entry is not None and not entry[1]:
            library().LIBMTP_Delete_Object(self.device, entry[0])
            library().LIBMTP_Clear_Errorstack(self.device)
            self._changed(storage, parent)

    def _make_folder_now(self, parts):
        storage, parent, folder, *_ = self._find(parts[:-1])
        if not folder:
            raise NotADirectoryError(20, "not a folder", "/".join(parts[:-1]))
        if parts[-1].casefold() in self._listing(storage, parent):
            raise FileExistsError(17, "already on the phone", "/".join(parts))
        made = library().LIBMTP_Create_Folder(self.device, parts[-1].encode("utf-8"), parent,
                                              storage)
        self._changed(storage, parent)
        if not made:
            raise self._problem("The folder could not be made on the phone")

    def _remove_now(self, parts):
        storage, object_id, folder, *_ = self._find(parts)
        if folder and self._listing(storage, object_id):
            raise OSError(errno.ENOTEMPTY, "the folder is not empty", "/".join(parts))
        parent = self._find(parts[:-1])[1]
        result = library().LIBMTP_Delete_Object(self.device, object_id)
        self._changed(storage, parent)
        self._changed(storage, object_id)
        self._storages = None
        if result != 0:
            raise self._problem("It could not be removed from the phone")

    def _usage_now(self, storage_name):
        self._storages = None
        storages = self._read_storages()
        if storage_name not in storages:
            raise FileNotFoundError(2, "no such storage on the phone", storage_name)
        _, capacity, free = storages[storage_name]
        return int(capacity), int(free)

    # -- phonepath.Backend --
    def entries(self, parts):
        with self.lock:
            return _call(self._entries_now, parts)

    def info(self, parts):
        with self.lock:
            return _call(self._info_now, parts)

    def read(self, parts):
        with self.lock:
            return _call(self._read_now, parts)

    def write(self, parts, source, size, stop=None, progress=None):
        with self.lock:
            return _call(self._write_now, parts, source, size, stop, progress)

    def make_folder(self, parts):
        with self.lock:
            return _call(self._make_folder_now, parts)

    def remove(self, parts):
        with self.lock:
            return _call(self._remove_now, parts)

    def usage(self, storage):
        with self.lock:
            return _call(self._usage_now, storage)

    def close(self):
        def release():
            if not self.closed:
                self.closed = True
                library().LIBMTP_Release_Device(self.device)
        with self.lock:
            _call(release)


# ---- Finding phones --------------------------------------------------------------------

_backends: dict[tuple[int, int], MtpBackend] = {}      # (bus, device number) -> open phone
_busy: dict[tuple[int, int], str] = {}                 # could not be opened -> its name
_ejected: set[tuple[int, int]] = set()                 # ejected here; left alone until unplugged
_last_fingerprint: str | None = None
_last_look = 0.0
_state_lock = threading.Lock()
_scan_lock = threading.Lock()


def _detect_now() -> dict[tuple[int, int], _RawDevice] | None:
    """The phones on the USB bus, by (bus, device number); None if the bus
    could not be read this time."""
    lib = library()
    devices = POINTER(_RawDevice)()
    count = c_int(0)
    result = lib.LIBMTP_Detect_Raw_Devices(ctypes.byref(devices), ctypes.byref(count))
    if result == ERROR_NO_DEVICE_ATTACHED:
        return {}
    if result != 0 or not devices:
        log.info("could not look for phones on the USB bus (libmtp error %d)", result)
        return None
    found = {}
    for i in range(count.value):
        raw = _RawDevice()
        ctypes.pointer(raw)[0] = devices[i]                # (a copy, kept by Python)
        found[(raw.bus_location, raw.devnum)] = raw
    return found


def _open_now(where: tuple[int, int], raw: _RawDevice) -> MtpBackend | None:
    lib = library()
    device = lib.LIBMTP_Open_Raw_Device_Uncached(ctypes.byref(raw))
    if not device:
        return None
    maker = _take_string(lib.LIBMTP_Get_Manufacturername(device))
    model = _take_string(lib.LIBMTP_Get_Modelname(device))
    serial = _take_string(lib.LIBMTP_Get_Serialnumber(device))
    backend = MtpBackend(device, where, maker, model, serial)
    backend.raw = raw                                      # (kept while the phone is open)
    try:
        backend._read_storages()
    except Exception:
        log.info("could not read the storages of %s %s yet", maker, model)
    return backend


def _raw_name(raw: _RawDevice) -> str:
    entry = raw.device_entry
    parts = [(entry.vendor or b"").decode("utf-8", "replace"),
             (entry.product or b"").decode("utf-8", "replace")]
    return " ".join(p for p in parts if p) or "Android device"


def scan() -> None:
    """Look for phones, if something was plugged in or unplugged (or a phone
    could not be opened a moment ago)."""
    if not _scan_lock.acquire(blocking=False):
        return                                    # (being looked at already)
    try:
        _scan()
    finally:
        _scan_lock.release()


def _scan() -> None:
    global _last_fingerprint, _last_look
    from luxtunes.core import mac_devices
    fingerprint = mac_devices.usb_fingerprint()
    now = time.monotonic()
    with _state_lock:
        if fingerprint == _last_fingerprint and not (_busy and now - _last_look >= RETRY):
            return
        if any(_in_use(b) for b in _backends.values()):
            return                    # (looked at once the sync is done: the USB bus is busy)
        _last_fingerprint, _last_look = fingerprint, now
    try:
        library()
    except OSError as error:
        _log_once(f"phones cannot be reached: {error}")
        return
    found = _call(_detect_now)
    if found is None:
        with _state_lock:
            _last_fingerprint = None                  # (tried again next time)
        return
    with _state_lock:
        for where in list(_backends):
            if where not in found:                       # unplugged
                backend = _backends.pop(where)
                phonepath.unregister(backend.key)
                try:
                    backend.close()
                except Exception:
                    pass
        _ejected.intersection_update(found)
        for where in list(_busy):
            if where not in found:
                del _busy[where]
    for where, raw in found.items():
        if where in _backends or where in _ejected:
            continue
        backend = _call(_open_now, where, raw)
        with _state_lock:
            if backend is None:
                if where not in _busy:
                    log.info("could not open %s (another app may be using it)", _raw_name(raw))
                _busy[where] = _raw_name(raw)
                continue
            _busy.pop(where, None)
            _backends[where] = backend
            phonepath.register(backend.key, backend)
            log.info("phone opened: %s %s", backend.maker, backend.model)


def _in_use(backend: MtpBackend) -> bool:
    """A sync (or another step) is working with this phone right now."""
    if backend.lock.acquire(blocking=False):
        backend.lock.release()
        return False
    return True


_logged: set[str] = set()


def _log_once(text: str) -> None:
    if text not in _logged:
        _logged.add(text)
        log.warning(text)


def find_phones():
    """Every phone opened here, as device.Phone objects whose storages are PhonePaths."""
    from luxtunes.core.android.device import Phone
    scan()
    phones = []
    for backend in list(_backends.values()):
        root = phonepath.PREFIX + backend.key
        storages = {}
        if backend.lock.acquire(blocking=False):          # (busy with a sync: as last time)
            try:
                storages = backend.storages()
            except Exception:
                _log_once(f"could not read the storages of {backend.model}")
            finally:
                backend.lock.release()
        else:
            storages = backend._storages or {}
        phones.append(Phone(root, backend.maker, backend.model, backend.serial,
                            {name: f"{root}/{name}" for name in storages}))
    return phones


def phone_ids() -> set[str]:
    """The phones opened here (cheap: looks again only after a USB change)."""
    scan()
    return {backend.key for backend in _backends.values()}


def problems() -> list[str]:
    """What to tell about phones that are plugged in but could not be opened."""
    return [BUSY_PROBLEM.format(name=name) for name in _busy.values()]


def eject(phone) -> None:
    key = phone.folder.rsplit("/", 1)[-1]
    with _state_lock:
        for where, backend in list(_backends.items()):
            if backend.key == key:
                del _backends[where]
                _ejected.add(where)
                phonepath.unregister(key)
                backend.close()
