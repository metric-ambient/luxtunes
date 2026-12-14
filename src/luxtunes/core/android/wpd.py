"""Android phones on Windows, through Windows Portable Devices (WPD).

Windows does not show a phone as a folder with a path; Explorer and other
programs reach it through WPD, a set of COM objects in Windows itself
(PortableDeviceApi.dll). LuxTunes uses them through comtypes, which reads
their type library at the first use and makes Python classes for them.

- find_phones(): every phone plugged in over USB in File transfer mode (an
  MTP device), with its maker, model, serial number, and storages. A locked
  phone shows no storages yet, as on Linux.
- WpdBackend: a phonepath.Backend for one phone. Its files and folders are
  objects with ids; a path is followed one name at a time from the storage,
  and each folder's contents are read once and remembered until something
  in it changes.

COM objects belong to the thread that made them, and LuxTunes uses the phone
from more than one thread (finding phones in the background, syncing in
another), so each thread opens the phone for itself.

Only imported on Windows.
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
import threading

from luxtunes.core.android import phonepath

log = logging.getLogger(__name__)

CLIENT_NAME = "LuxTunes"
ROOT = "DEVICE"
STGM_READ = 0
BLOCK = 256 * 1024

# Property keys: (format id, property id).
OBJECT = "{EF6B490D-5CD8-437A-AFFC-DA8B60EE4A3C}"
OBJECT_ID, OBJECT_PARENT_ID, OBJECT_NAME = (OBJECT, 2), (OBJECT, 3), (OBJECT, 4)
OBJECT_FORMAT, OBJECT_CONTENT_TYPE, OBJECT_SIZE = (OBJECT, 6), (OBJECT, 7), (OBJECT, 11)
OBJECT_ORIGINAL_FILE_NAME, OBJECT_DATE_MODIFIED = (OBJECT, 12), (OBJECT, 19)
DEVICE = "{26D4979A-E643-4626-9E2B-736DC0C92FDC}"
DEVICE_PROTOCOL, DEVICE_MANUFACTURER = (DEVICE, 6), (DEVICE, 7)
DEVICE_MODEL, DEVICE_SERIAL_NUMBER, DEVICE_FRIENDLY_NAME = (DEVICE, 8), (DEVICE, 9), (DEVICE, 12)
STORAGE = "{01A3057A-74D6-4E80-BEA7-DC4C212CE50A}"
STORAGE_CAPACITY, STORAGE_FREE_SPACE = (STORAGE, 4), (STORAGE, 5)
CLIENT = "{204D9F0C-2292-4080-9F42-40664E70F859}"
CLIENT_NAME_KEY, CLIENT_MAJOR, CLIENT_MINOR, CLIENT_REVISION = ((CLIENT, 2), (CLIENT, 3),
                                                               (CLIENT, 4), (CLIENT, 5))
FUNCTIONAL_OBJECT_CATEGORY = ("{8F052D93-ABCA-4FC5-A5AC-B01DF4DBE598}", 2)
RESOURCE_DEFAULT = ("{E81E79BE-34F0-41BF-B53F-F1A06AE87842}", 0)

CONTENT_TYPE_FOLDER = "{27E2E392-A111-48E0-AB0C-E17705A05F85}"
CONTENT_TYPE_FUNCTIONAL_OBJECT = "{99ED0160-17FF-4C44-9D98-1D7A6F941921}"
FUNCTIONAL_CATEGORY_STORAGE = "{23F05BBC-15DE-4C2A-A55B-A9AF5CE412EF}"
FORMAT_PROPERTIES_ONLY = "{30010000-AE6C-4804-98BA-C57B46965FE7}"
FORMAT_UNSPECIFIED = "{30000000-AE6C-4804-98BA-C57B46965FE7}"

_libs = None
_lock = threading.Lock()
_local = threading.local()
_protocols: dict[str, str] = {}          # pnp id -> "phone" or "not a phone", once known


class WpdError(OSError):
    pass


# ---- One thread, and one connection, per device ---------------------------------------
#
# Everything LuxTunes asks a device goes through one thread of its own, which
# holds LuxTunes' only connection to it. Several callers ask (the sync, the
# device check every 2 seconds, the page measuring the free space), and a
# phone with many connections open from one program answers "The requested
# resource is in use" to all of them for minutes on end. Asked from that thread, a
# function runs at once; asked from any other, it waits its turn there.

class _Worker:
    def __init__(self, name: str):
        import queue
        self.jobs = queue.Queue()
        self.thread = threading.Thread(target=self._run, name=name, daemon=True)
        self.thread.start()

    def _run(self):
        while True:
            job, args, kwargs, done, box = self.jobs.get()
            try:
                box.append((True, job(*args, **kwargs)))
            except BaseException as error:          # handed to the caller, raised there
                box.append((False, error))
            done.set()

    def call(self, job, *args, **kwargs):
        if threading.current_thread() is self.thread:
            return job(*args, **kwargs)
        done, box = threading.Event(), []
        self.jobs.put((job, args, kwargs, done, box))
        done.wait()
        ok, value = box[0]
        if ok:
            return value
        raise value


_workers: dict[str, _Worker] = {}
MANAGER = "device list"                         # the thread that lists the devices


def _worker(name: str) -> _Worker:
    with _lock:
        worker = _workers.get(name)
        if worker is None:
            worker = _workers[name] = _Worker(f"portable device {name[-24:]}")
        return worker


def _on_device(job):
    """job(pnp_id, ...) runs on that device's own thread."""
    import functools

    @functools.wraps(job)
    def asked(pnp_id, *args, **kwargs):
        return _worker(pnp_id).call(job, pnp_id, *args, **kwargs)
    return asked


def _on_backend(method):
    """A WpdBackend method runs on its device's own thread."""
    import functools

    @functools.wraps(method)
    def asked(self, *args, **kwargs):
        return _worker(self.pnp_id).call(method, self, *args, **kwargs)
    return asked


def _modules():
    """comtypes and the two WPD type libraries (made into Python modules once)."""
    global _libs
    with _lock:
        if _libs is None:
            import comtypes
            import comtypes.client
            comtypes.client.GetModule("portabledeviceapi.dll")
            comtypes.client.GetModule("portabledevicetypes.dll")
            import comtypes.gen.PortableDeviceApiLib as port
            import comtypes.gen.PortableDeviceTypesLib as types
            _libs = (comtypes, comtypes.client, port, types)
            log.info("Windows Portable Devices ready (comtypes %s)",
                     getattr(comtypes, "__version__", "?"))
    return _libs


def _com_ready():
    """COM, once in each thread that uses a phone."""
    if getattr(_local, "com", False):
        return
    comtypes = _modules()[0]
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:
        pass                              # this thread already has COM (the window's thread)
    _local.com = True


_key_order: list = []                       # the type library whose keys work first


def _with_key(target, method: str, which, *more):
    """target.method(key, *more), with the key made from whichever type
    library the method takes it from. Both WPD libraries declare their own
    PROPERTYKEY, and a COM object handed back by Windows can be either
    library's, so a key of the other kind is refused (ctypes.ArgumentError)."""
    _, _, port, types = _modules()
    if not _key_order:
        _key_order.extend([types, port])
    refused = None
    for lib in list(_key_order):
        try:
            result = getattr(target, method)(_key(lib, which), *more)
        except (ctypes.ArgumentError, TypeError) as error:
            refused = error
            continue
        if lib is not _key_order[0]:
            _key_order.remove(lib)
            _key_order.insert(0, lib)
        return result
    raise refused


def _key(lib, which):
    """A PROPERTYKEY for the type library `lib`."""
    comtypes = _modules()[0]
    key = lib._tagpropertykey()
    key.fmtid = comtypes.GUID(which[0])
    key.pid = which[1]
    return ctypes.pointer(key)


def _create(clsid, interface):
    comtypes, client, *_ = _modules()
    return client.CreateObject(clsid, clsctx=comtypes.CLSCTX_INPROC_SERVER, interface=interface)


def _values():
    *_, types = _modules()
    return _create(types.PortableDeviceValues, types.IPortableDeviceValues)


NOT_RESPONDING = 0x802A0006         # WPD_E_DEVICE_NOT_RESPONDING


def _error(what: str, error: Exception) -> WpdError:
    code = getattr(error, "hresult", None)
    if code is not None and code & 0xFFFFFFFF == NOT_RESPONDING:
        return WpdError(5, f"{what}: the phone stopped answering. Unplug it, plug it in again, "
                           "unlock it, and sync again.")
    if code is not None and code & 0xFFFFFFFF in BUSY:
        return WpdError(5, f"{what}: the phone stayed busy for two minutes. Unlock it, check "
                           "that its USB notification says File transfer, and close File "
                           "Explorer and the Photos app if they show the phone. Then sync "
                           "again.")
    text = getattr(error, "text", None) or str(error)
    if code is not None:
        text = f"{text} (0x{code & 0xFFFFFFFF:08X})"
    return WpdError(5, f"{what}: {text}")


def device_ids() -> list[str]:
    """The Plug and Play ids of every portable device Windows knows right now."""
    return _worker(MANAGER).call(_device_ids_now)


def _device_ids_now() -> list[str]:
    _com_ready()
    _, _, port, _ = _modules()
    manager = getattr(_local, "manager", None)
    if manager is None:
        manager = _local.manager = _create(port.PortableDeviceManager,
                                           port.IPortableDeviceManager)
    try:
        manager.RefreshDeviceList()
    except Exception:
        pass
    count = ctypes.pointer(ctypes.c_ulong(0))
    manager.GetDevices(ctypes.POINTER(ctypes.c_wchar_p)(), count)
    if not count.contents.value:
        _log_devices([])
        return []
    ids = (ctypes.c_wchar_p * count.contents.value)()
    manager.GetDevices(ctypes.cast(ids, ctypes.POINTER(ctypes.c_wchar_p)), count)
    found = [ids[i] for i in range(count.contents.value) if ids[i]]
    _log_devices(found)
    return found


_seen_devices: list | None = None


def _log_devices(found: list) -> None:
    """Which portable devices Windows lists, each time that changes."""
    global _seen_devices
    if found != _seen_devices:
        _seen_devices = list(found)
        log.info("Windows lists %d portable device(s): %s", len(found), found or "none")


def _open(pnp_id: str):
    """This thread's open connection to the device (opened the first time)."""
    _com_ready()
    opened = getattr(_local, "devices", None)
    if opened is None:
        opened = _local.devices = {}
    if pnp_id in opened:
        return opened[pnp_id]
    _, _, port, types = _modules()
    client = _values()
    _with_key(client, "SetStringValue", CLIENT_NAME_KEY, CLIENT_NAME)
    _with_key(client, "SetUnsignedIntegerValue", CLIENT_MAJOR, 1)
    _with_key(client, "SetUnsignedIntegerValue", CLIENT_MINOR, 0)
    _with_key(client, "SetUnsignedIntegerValue", CLIENT_REVISION, 0)
    device = _create(port.PortableDevice, port.IPortableDevice)
    try:
        device.Open(pnp_id, client)
    except Exception as error:
        raise _error("The phone could not be opened", error) from error
    opened[pnp_id] = device
    return device


@_on_device
def close(pnp_id: str) -> None:
    """Let go of the device in this thread (as when it is ejected)."""
    opened = getattr(_local, "devices", {}) or {}
    device = opened.pop(pnp_id, None)
    if device is not None:
        try:
            device.Close()
        except Exception:
            pass


BUSY = {0x800700AA, 0x8007009E, 0x80042009}   # "in use", "busy", WPD_E_DEVICE_BUSY
# About two minutes in all: just after a phone is plugged in, Windows itself
# (File Explorer, the Photos app looking for pictures to import) can keep it
# "in use" for longer than a few seconds. The sync says it is waiting meanwhile.
BUSY_WAITS = (0.2, 0.4, 0.8, 1.5, 2.5, 4.0, 6.0, 8.0) + (10.0,) * 10
_device_locks: dict[str, threading.RLock] = {}


def device_lock(pnp_id: str) -> threading.RLock:
    """One lock per phone: a phone answers one request at a time, and another
    request (the window checking the free space while a sync reads a folder)
    gets "The requested resource is in use". Everything LuxTunes asks a phone
    holds this lock."""
    with _lock:
        return _device_locks.setdefault(pnp_id, threading.RLock())


# Requests that change what is on the phone, and the last one made (for the
# log: a slow answer is logged with how long after a change it came).
CHANGES = ("remove", "new file", "new folder")
_last_change: tuple[str, float] | None = None

# Requests under way, for the watchdog: thread id -> [[what, started, when to
# tell], ...], innermost last (a read finds its file first, itself a request).
WAIT_NOTICE = 8.0                       # seconds before the sync says it is waiting
SLOW = 3.0                              # an answer this slow, or slower, is logged
_asking: dict[int, list] = {}
_watchdog: threading.Thread | None = None


def _watch() -> None:
    """Tells phonepath's listeners (the sync's status line) about a request the
    phone has not answered for a while, and again every half minute."""
    import time
    while True:
        time.sleep(1.0)
        now = time.monotonic()
        with _lock:
            slow = [entries[-1] for entries in _asking.values()
                    if entries and now - entries[-1][1] >= entries[-1][2]]
            for entry in slow:
                entry[2] += 30.0
            slow = [(what, now - started) for what, started, _ in slow]
        for what, seconds in slow:
            phonepath.waiting(what, seconds)


GONE_CHECK = 6.0       # seconds of "busy" before checking the phone is still there
GONE_EVERY = 10.0      # ...and again this often


def _patiently(job, *args, what: str | None = None, device: str | None = None):
    """job(*args), asked again a few times while the phone says it is busy
    (as it does for a moment after a folder is made, or while it is still
    indexing new files). device: the phone's Plug and Play id. Windows answers
    "busy" too for a phone that has left File transfer mode (set back to
    charging only), so while it waits it checks the phone is still in
    Windows' list of devices, and stops at once if it is not."""
    import time
    global _last_change, _watchdog
    what = what or getattr(job, "__name__", "a request")
    started = time.monotonic()
    me = threading.get_ident()
    entry = [what, started, WAIT_NOTICE]
    with _lock:
        _asking.setdefault(me, []).append(entry)
        if _watchdog is None:
            _watchdog = threading.Thread(target=_watch, name="phone watchdog", daemon=True)
            _watchdog.start()
    next_check = GONE_CHECK
    try:
        for wait in (*BUSY_WAITS, None):
            try:
                result = job(*args)
                took = time.monotonic() - started
                if took >= SLOW:
                    before = ""
                    if _last_change is not None:
                        before = "; %.1f s after the last change on the phone (%s)" % (
                            started - _last_change[1], _last_change[0])
                    log.info("the phone took %.1f s to answer (%s)%s", took, what, before)
                if what.startswith(CHANGES):
                    _last_change = (what, time.monotonic())
                return result
            except Exception as error:
                code = (getattr(error, "hresult", None) or 0) & 0xFFFFFFFF
                if code == NOT_RESPONDING:
                    raise _error("The phone did not answer", error) from error
                if code in BUSY and wait is None:
                    # Given up: said once, as a WpdError, so a request around
                    # this one does not wait all over again.
                    raise _error("The sync waited", error) from error
                if code not in BUSY:
                    raise
                log.info("the phone is busy (0x%08X); asking again in %.1f s", code, wait)
                time.sleep(wait)
                if device and time.monotonic() - started >= next_check:
                    next_check += GONE_EVERY
                    if not _still_there(device):
                        log.info("the phone is no longer in Windows' list of devices")
                        raise WpdError(5, "The phone is no longer in File transfer mode. Unlock "
                                          "it, choose File transfer in its USB notification, "
                                          "and sync again.") from error
    finally:
        with _lock:
            entries = [e for e in _asking.get(me, []) if e is not entry]
            _asking[me] = entries
            if not entries:
                _asking.pop(me, None)


@_on_device
def _properties(pnp_id: str, object_id: str):
    def ask():
        content = _open(pnp_id).Content()
        return content.Properties().GetValues(object_id, None)
    with device_lock(pnp_id):
        return _patiently(ask, device=pnp_id)


def _still_there(pnp_id: str) -> bool:
    """The phone is still in Windows' list of portable devices (True when
    that cannot be told)."""
    try:
        return pnp_id in device_ids()
    except Exception:
        return True


_read_problems: set[str] = set()


def _read(values, method: str, which, empty):
    """One property's value, or `empty` if the object does not have it. Any
    other problem is logged (once of each kind), so it cannot go unnoticed."""
    try:
        return _with_key(values, method, which)
    except Exception as error:
        hresult = getattr(error, "hresult", None)
        if hresult is not None and hresult & 0xFFFFFFFF == 0x80070490:   # (no such property)
            return empty
        text = f"{method}: {type(error).__name__}: {error}"
        if text not in _read_problems:
            _read_problems.add(text)
            log.warning("could not read a phone property (%s)", text)
        return empty


def _string(values, which) -> str:
    return _read(values, "GetStringValue", which, "") or ""


def _number(values, which) -> int:
    return int(_read(values, "GetUnsignedLargeIntegerValue", which, 0) or 0)


def _guid(values, which) -> str:
    found = _read(values, "GetGuidValue", which, "")
    return str(found).upper() if found else ""


def _raw(target, method: str):
    """The COM method itself, without comtypes' handling of its arguments.
    comtypes takes an argument marked [out] in the type library as one value it
    makes itself, which is wrong for an array (IEnumPortableDeviceObjectIDs::Next
    fills in many ids: "'LP_c_wchar_p' object cannot be interpreted as an
    integer") and unclear for the streams, so those calls pass every argument
    exactly as Windows defines it. comtypes names it _<interface>__com_<method>."""
    suffix = f"__com_{method}"
    for name in dir(target):
        if name.endswith(suffix):
            return getattr(target, name)
    raise AttributeError(f"no COM method {method} on {type(target).__name__}")


@_on_device
def _children(pnp_id: str, object_id: str) -> list[str]:
    with device_lock(pnp_id):
        return _patiently(_children_now, pnp_id, object_id, device=pnp_id)


def _children_now(pnp_id: str, object_id: str) -> list[str]:
    content = _open(pnp_id).Content()
    found = []
    listing = content.EnumObjects(ctypes.c_ulong(0), object_id, None)
    next_ids = _raw(listing, "Next")
    while True:
        ids = (ctypes.c_wchar_p * 64)()
        fetched = ctypes.c_ulong(0)
        next_ids(64, ctypes.cast(ids, ctypes.POINTER(ctypes.c_wchar_p)), ctypes.byref(fetched))
        if not fetched.value:
            break
        found += [ids[i] for i in range(fetched.value)]
        if fetched.value < 64:
            break
    return found


DEVICE_TYPE = (DEVICE, 15)
MEDIA_PLAYER, PHONE = 2, 3                 # WPD_DEVICE_TYPE values


def _type(values) -> int | None:
    try:
        return int(_with_key(values, "GetUnsignedIntegerValue", DEVICE_TYPE))
    except Exception:
        return None


def is_phone(pnp_id: str) -> bool:
    """A phone or player in File transfer mode (MTP), not a camera (PTP) or a
    drive (MSC: an iPod, a memory card) that Windows also lists. A device that
    cannot be asked yet (still starting, or locked) is asked again next time."""
    if pnp_id not in _protocols:
        try:
            values = _properties(pnp_id, ROOT)
        except Exception:
            log.exception("could not ask %s what it is (asked again next time)", pnp_id)
            return False
        protocol = _string(values, DEVICE_PROTOCOL).upper()
        kind = _type(values)
        if "MTP" in protocol:
            verdict = "phone"
        elif "MSC" in protocol or "PTP" in protocol:
            verdict = "not a phone"
        else:
            verdict = "phone" if kind in (MEDIA_PLAYER, PHONE) else "not a phone"
        _protocols[pnp_id] = verdict
        log.info("portable device %s: protocol %r, type %r, maker %r, model %r: %s", pnp_id,
                 protocol, kind, _string(values, DEVICE_MANUFACTURER),
                 _string(values, DEVICE_MODEL), verdict)
    return _protocols[pnp_id] == "phone"


def device_key(pnp_id: str) -> str:
    """A short name for the device, used in its PhonePaths."""
    return hashlib.sha1(pnp_id.encode("utf-8")).hexdigest()[:12]


class WpdBackend(phonepath.Backend):
    def __init__(self, pnp_id: str):
        self.pnp_id = pnp_id
        self._listings: dict[str, dict[str, tuple[str, bool, int, float]]] = {}
        self._storages: dict[str, str] | None = None
        self._lock = device_lock(pnp_id)

    # -- storages and object ids --
    def storages(self) -> dict[str, str]:
        """Storage name -> object id. Read again until there is one (a locked phone has none)."""
        with self._lock:
            if self._storages:
                return self._storages
            found = {}
            for object_id in _children(self.pnp_id, ROOT):
                values = _properties(self.pnp_id, object_id)
                if _guid(values, OBJECT_CONTENT_TYPE) != CONTENT_TYPE_FUNCTIONAL_OBJECT:
                    continue
                if _guid(values, FUNCTIONAL_OBJECT_CATEGORY) not in ("",
                                                                     FUNCTIONAL_CATEGORY_STORAGE):
                    continue
                name = _string(values, OBJECT_NAME) or object_id
                found[name] = object_id
            self._storages = found
            return found

    def _listing(self, object_id: str) -> dict[str, tuple[str, bool, int, float]]:
        """name (casefolded) -> (object id, is a folder, size, modified) in a folder."""
        if object_id not in self._listings:
            found = {}
            for child in _children(self.pnp_id, object_id):
                values = _properties(self.pnp_id, child)
                name = _string(values, OBJECT_ORIGINAL_FILE_NAME) or _string(values, OBJECT_NAME)
                if not name:
                    continue
                kind = _guid(values, OBJECT_CONTENT_TYPE)
                folder = kind in (CONTENT_TYPE_FOLDER, CONTENT_TYPE_FUNCTIONAL_OBJECT)
                found[name.casefold()] = (child, folder, _number(values, OBJECT_SIZE), 0.0, name)
            self._listings[object_id] = found
        return self._listings[object_id]

    def _find(self, parts: tuple[str, ...]) -> tuple[str, bool, int, float]:
        """(object id, is a folder, size, modified) for a path; FileNotFoundError if not there."""
        storages = self.storages()
        if not parts or parts[0] not in storages:
            raise FileNotFoundError(2, "no such storage on the phone", "/".join(parts))
        object_id, folder, size, modified = storages[parts[0]], True, 0, 0.0
        for name in parts[1:]:
            if not folder:
                raise FileNotFoundError(2, "not a folder", "/".join(parts))
            entry = self._listing(object_id).get(name.casefold())
            if entry is None:
                raise FileNotFoundError(2, "not on the phone", "/".join(parts))
            object_id, folder, size, modified = entry[:4]
        return object_id, folder, size, modified

    def _changed(self, folder_id: str) -> None:
        self._listings.pop(folder_id, None)

    # -- phonepath.Backend --
    def entries(self, parts):
        with self._lock:
            object_id, folder, *_ = self._find(parts)
            if not folder:
                raise NotADirectoryError(20, "not a folder", "/".join(parts))
            try:
                listing = self._listing(object_id)
            except Exception as error:
                raise _error("The phone's folder could not be read", error) from error
            return [(e[4], e[1], e[2], e[3]) for e in listing.values()]

    def info(self, parts):
        with self._lock:
            _, folder, size, modified = self._find(parts)
            return folder, size, modified

    def read(self, parts):
        with self._lock:                      # (the whole file: nothing else meanwhile)
            return _patiently(self._read_now, parts, device=self.pnp_id)

    def _read_now(self, parts):
        with self._lock:
            object_id, folder, *_ = self._find(parts)
        if folder:
            raise IsADirectoryError(21, "is a folder", "/".join(parts))
        _, _, port, _ = _modules()
        try:
            resources = _open(self.pnp_id).Content().Transfer()
            optimal = ctypes.c_ulong(0)
            stream = ctypes.POINTER(port.IStream)()
            _stream_for(resources, object_id, optimal, stream)
            size = optimal.value or BLOCK
            read_into = _raw(stream, "RemoteRead")
            data = bytearray()
            buffer = (ctypes.c_ubyte * size)()
            got = ctypes.c_ulong(0)
            while True:
                read_into(ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)), size,
                          ctypes.byref(got))
                if not got.value:
                    break
                data += bytes(buffer[:got.value])
            return bytes(data)
        except Exception as error:
            raise _error(f"{parts[-1]} could not be read from the phone", error) from error

    def write(self, parts, source, size, stop=None, progress=None):
        with self._lock:                      # (the whole file: nothing else meanwhile)
            return self._write_now(parts, source, size, stop, progress)

    def _write_now(self, parts, source, size, stop=None, progress=None):
        from luxtunes.core.ipod.sync import SyncCancelled
        *folder_parts, name = parts
        with self._lock:
            parent, folder, *_ = self._find(tuple(folder_parts))
            if not folder:
                raise NotADirectoryError(20, "not a folder", "/".join(folder_parts))
            if name.casefold() in self._listing(parent):
                raise FileExistsError(17, "already on the phone", "/".join(parts))
        _, _, port, types = _modules()
        values = _values()
        _with_key(values, "SetStringValue", OBJECT_PARENT_ID, parent)
        _with_key(values, "SetUnsignedLargeIntegerValue", OBJECT_SIZE, size)
        _with_key(values, "SetStringValue", OBJECT_ORIGINAL_FILE_NAME, name)
        _with_key(values, "SetStringValue", OBJECT_NAME, name)
        _with_key(values, "SetGuidValue", OBJECT_FORMAT, _modules()[0].GUID(FORMAT_UNSPECIFIED))
        try:
            content = _open(self.pnp_id).Content()
            optimal = ctypes.c_ulong(0)
            stream = ctypes.POINTER(port.IStream)()
            cookie = ctypes.c_wchar_p()
            _patiently(_raw(content, "CreateObjectWithPropertiesAndData"),
                       values, ctypes.byref(stream), ctypes.byref(optimal), ctypes.byref(cookie),
                       what="new file", device=self.pnp_id)
            block = optimal.value or BLOCK
            write_from = _raw(stream, "RemoteWrite")
        except Exception as error:
            raise _error(f"{name} could not be started on the phone", error) from error
        wrote = 0
        try:
            while True:
                # Stop is not acted on in the middle of a file: abandoning a file
                # half sent left the phone answering nothing for minutes (until it
                # was unplugged). The file is finished; the sync stops after it.
                piece = source.read(block)
                if not piece:
                    break
                buffer = (ctypes.c_ubyte * len(piece)).from_buffer_copy(piece)
                written = ctypes.c_ulong(0)
                write_from(ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)), len(piece),
                           ctypes.byref(written))
                if written.value != len(piece):
                    raise OSError(5, f"the phone took {written.value} of {len(piece)} bytes")
                wrote += len(piece)
                if progress is not None:
                    progress(wrote, size, False)
            if progress is not None:
                progress(wrote, size, True)              # the phone finishes the file now
            stream.Commit(0)
        except SyncCancelled:
            raise
        except Exception as error:
            raise _error(f"{name} could not be written to the phone", error) from error
        finally:
            with self._lock:
                self._changed(parent)

    def make_folder(self, parts):
        *folder_parts, name = parts
        with self._lock:
            parent, folder, *_ = self._find(tuple(folder_parts))
            if not folder:
                raise NotADirectoryError(20, "not a folder", "/".join(folder_parts))
            if name.casefold() in self._listing(parent):
                raise FileExistsError(17, "already on the phone", "/".join(parts))
            _, _, _, types = _modules()
            values = _values()
            _with_key(values, "SetStringValue", OBJECT_PARENT_ID, parent)
            _with_key(values, "SetStringValue", OBJECT_NAME, name)
            _with_key(values, "SetStringValue", OBJECT_ORIGINAL_FILE_NAME, name)
            _with_key(values, "SetGuidValue", OBJECT_CONTENT_TYPE,
                      _modules()[0].GUID(CONTENT_TYPE_FOLDER))
            _with_key(values, "SetGuidValue", OBJECT_FORMAT,
                      _modules()[0].GUID(FORMAT_PROPERTIES_ONLY))
            try:
                new_id = ctypes.c_wchar_p()
                _patiently(_raw(_open(self.pnp_id).Content(), "CreateObjectWithPropertiesOnly"),
                           values, ctypes.byref(new_id), what="new folder", device=self.pnp_id)
            except Exception as error:
                raise _error(f"The folder {name} could not be made on the phone", error) \
                    from error
            finally:
                self._changed(parent)

    def remove(self, parts):
        with self._lock:
            object_id, folder, *_ = self._find(parts)
            *folder_parts, _ = parts
            parent = self._find(tuple(folder_parts))[0]
            if folder and self._listing(object_id):
                raise OSError(39, "the folder is not empty", "/".join(parts))
            _, _, _, types = _modules()
            # The id goes in a list of PROPVARIANTs: made by a values object, so
            # no PROPVARIANT has to be built by hand.
            holder = _values()
            _with_key(holder, "SetStringValue", OBJECT_ID, object_id)
            ids = _create(types.PortableDevicePropVariantCollection,
                          types.IPortableDevicePropVariantCollection)
            value = _with_key(holder, "GetValue", OBJECT_ID)
            try:
                ids.Add(value)
            except TypeError:
                ids.Add(ctypes.byref(value))
            try:
                _patiently(_raw(_open(self.pnp_id).Content(), "Delete"), 0, ids, None,
                           what="remove", device=self.pnp_id)
            except Exception as error:
                self._changed(parent)             # (read again: it may or may not be gone)
                raise _error(f"{parts[-1]} could not be removed from the phone", error) \
                    from error
            # Gone: taken out of the remembered listing, which is not read again.
            # (Read again straight away, the phone can still list what was just
            # removed, and asking about it then took over four minutes.)
            self._listing(parent).pop(parts[-1].casefold(), None)
            self._listings.pop(object_id, None)

    def remove_many(self, many):
        """Several files, and then empty folders, removed in one request to the
        phone (a request can keep it busy for minutes: see sync's removal
        step). Folders come after what is in them. Returns {parts: error} for
        those that could not be removed."""
        errors = {}
        with self._lock:
            found = []
            for parts in many:
                try:
                    object_id, folder, *_ = self._find(parts)
                except FileNotFoundError:
                    continue                          # gone already
                found.append((parts, object_id))
            if not found:
                return errors
            _, _, _, types = _modules()
            ids = _create(types.PortableDevicePropVariantCollection,
                          types.IPortableDevicePropVariantCollection)
            for _parts, object_id in found:
                holder = _values()
                _with_key(holder, "SetStringValue", OBJECT_ID, object_id)
                value = _with_key(holder, "GetValue", OBJECT_ID)
                try:
                    ids.Add(value)
                except TypeError:
                    ids.Add(ctypes.byref(value))
            try:
                _patiently(_raw(_open(self.pnp_id).Content(), "Delete"), 0, ids, None,
                           what=f"remove {len(found)} items", device=self.pnp_id)
            except Exception:
                log.info("removing %d items at once failed; removing them one at a time",
                         len(found), exc_info=True)
                self._listings.clear()            # (some may be gone: read again)
                for parts, _ in found:
                    try:
                        self.remove(parts)
                    except FileNotFoundError:
                        pass
                    except OSError as error:
                        errors[parts] = error
                return errors
            for parts, object_id in found:
                try:
                    parent = self._find(tuple(parts[:-1]))[0]
                except FileNotFoundError:
                    continue
                self._listing(parent).pop(parts[-1].casefold(), None)
                self._listings.pop(object_id, None)
        return errors

    def usage(self, storage):
        with self._lock:
            object_id = self.storages().get(storage)
        if object_id is None:
            raise FileNotFoundError(2, "no such storage on the phone", storage)
        values = _properties(self.pnp_id, object_id)
        return _number(values, STORAGE_CAPACITY), _number(values, STORAGE_FREE_SPACE)


for _name in ("storages", "entries", "info", "read", "write", "make_folder", "remove",
              "remove_many", "usage"):
    setattr(WpdBackend, _name, _on_backend(getattr(WpdBackend, _name)))


def _stream_for(resources, object_id, optimal, stream):
    """IPortableDeviceResources::GetStream for a file's contents: fills in
    `optimal` (the best block size) and `stream`. Either kind of key."""
    _, _, port, types = _modules()
    get_stream = _raw(resources, "GetStream")
    refused = None
    for lib in (port, types):
        try:
            return get_stream(object_id, _key(lib, RESOURCE_DEFAULT), STGM_READ,
                              ctypes.byref(optimal), ctypes.byref(stream))
        except (ctypes.ArgumentError, TypeError) as error:
            refused = error
    raise refused


_logged: set[str] = set()


def _log_once(what: str) -> None:
    """Log the error being handled, with where it happened, once of each kind
    (phones are looked at every few seconds)."""
    import traceback
    text = traceback.format_exc()
    if text not in _logged:
        _logged.add(text)
        log.error("%s:\n%s", what, text)


_backends: dict[str, WpdBackend] = {}


def backend(pnp_id: str) -> WpdBackend:
    key = device_key(pnp_id)
    if key not in _backends:
        _backends[key] = WpdBackend(pnp_id)
        phonepath.register(key, _backends[key])
    return _backends[key]


def find_phones():
    """Every phone plugged in, unlocked or not, as device.Phone objects whose
    storages are PhonePaths."""
    from luxtunes.core.android.device import Phone
    phones = []
    for pnp_id in _not_ejected(device_ids()):
        # A phone busy with something else (a sync waiting minutes for it):
        # what was found last time, not waited for. Waiting held up noticing
        # everything else plugged in meanwhile (an iPod) until the phone answered.
        lock = device_lock(pnp_id)
        if not lock.acquire(blocking=False):
            if pnp_id in _last_phones:
                phones.append(_last_phones[pnp_id])
            continue
        lock.release()                   # (taken again on the device's own thread)
        phone = _worker(pnp_id).call(_read_phone, pnp_id, Phone)
        if phone is not None:
            _last_phones[pnp_id] = phone
            phones.append(phone)
    found = [(p.model_name, sorted(p.storages)) for p in phones]
    if found != getattr(_local, "last_found", None):
        _local.last_found = found
        log.info("phones: %s", found or "none")
    return phones


_last_phones: dict = {}                  # pnp id -> the Phone found there last


def _read_phone(pnp_id: str, Phone):
    """A device.Phone for a portable device, or None if it is not a phone."""
    if not is_phone(pnp_id):
        return None
    try:
        values = _properties(pnp_id, ROOT)
    except Exception as error:
        log.info("could not read %s: %s", pnp_id, error)
        return None
    maker = _string(values, DEVICE_MANUFACTURER)
    model = _string(values, DEVICE_MODEL) or _string(values, DEVICE_FRIENDLY_NAME)
    serial = _string(values, DEVICE_SERIAL_NUMBER) or device_key(pnp_id)
    phone_backend = backend(pnp_id)
    root = phonepath.PREFIX + device_key(pnp_id)
    try:
        storages = phone_backend.storages()
    except Exception:
        _log_once(f"could not read the storages of {pnp_id}")
        storages = {}
    return Phone(root, maker, model, serial, {name: f"{root}/{name}" for name in storages})


def phone_ids() -> set[str]:
    """The phones plugged in (cheap after the first time: the device list only)."""
    return {device_key(pnp_id) for pnp_id in _not_ejected(device_ids()) if is_phone(pnp_id)}


_ejected: set[str] = set()       # phones ejected here, left alone until they are unplugged


def _not_ejected(found: list[str]) -> list[str]:
    """Windows has no "eject" for a phone: it stays listed until it is
    unplugged. So a phone ejected in LuxTunes is let go of and left out of
    LuxTunes until Windows stops listing it; plugged in again, it is back."""
    _ejected.intersection_update(found)
    return [pnp_id for pnp_id in found if pnp_id not in _ejected]


def eject(phone) -> None:
    key = phone.folder.rsplit("/", 1)[-1]
    found = _backends.pop(key, None)
    if found is not None:
        with found._lock:                     # (not in the middle of something)
            close(found.pnp_id)
        _ejected.add(found.pnp_id)
        phonepath.unregister(key)
