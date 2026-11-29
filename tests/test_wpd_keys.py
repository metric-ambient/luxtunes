"""The property keys of core/android/wpd.py: each WPD type library has its own
PROPERTYKEY, and a method refuses the other library's (as on Windows, where
every property of the phone read as empty for that reason). Stand-in
libraries, so this runs anywhere."""

import ctypes
from types import SimpleNamespace

from luxtunes.core.android import wpd


class GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_char * 16)]

    def __init__(self, text=""):
        super().__init__(text.encode()[:16])


def library():
    class Key(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", ctypes.c_ulong)]
    return SimpleNamespace(_tagpropertykey=Key)


def test_the_key_comes_from_whichever_library_the_method_takes(monkeypatch):
    port, types = library(), library()
    monkeypatch.setattr(wpd, "_modules", lambda: (SimpleNamespace(GUID=GUID), None, port, types))
    monkeypatch.setattr(wpd, "_key_order", [])
    accepts = ctypes.POINTER(port._tagpropertykey)

    class Values:                                   # a method that takes port's keys only
        def GetStringValue(self, key):
            if not isinstance(key, accepts):
                raise ctypes.ArgumentError("expected the other PROPERTYKEY")
            return f"pid {key.contents.pid}"

    assert wpd._string(Values(), wpd.DEVICE_PROTOCOL) == "pid 6"
    assert wpd._key_order[0] is port                # remembered: tried first from now on
    assert wpd._string(Values(), wpd.DEVICE_MODEL) == "pid 8"
