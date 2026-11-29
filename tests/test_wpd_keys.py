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


def test_ids_are_listed_through_the_com_method_itself(monkeypatch):
    """IEnumPortableDeviceObjectIDs::Next fills in an array of ids; it is called
    directly, as comtypes cannot pass an array for it (on Windows: "'LP_c_wchar_p'
    object cannot be interpreted as an integer")."""
    everything = [f"o{n}" for n in range(70)]           # more than one batch of 64
    keep = []

    class Listing:
        def __init__(self):
            self.given = list(everything)

        def _IEnumPortableDeviceObjectIDs__com_Next(self, wanted, ids, fetched):
            batch, self.given = self.given[:wanted], self.given[wanted:]
            for i, text in enumerate(batch):
                keep.append(ctypes.c_wchar_p(text))
                ids[i] = keep[-1].value
            ctypes.cast(fetched, ctypes.POINTER(ctypes.c_ulong)).contents.value = len(batch)
            return 0 if len(batch) == wanted else 1     # S_FALSE: the last batch

        def Next(self, *args):
            raise TypeError("'LP_c_wchar_p' object cannot be interpreted as an integer")

    class Content:
        def EnumObjects(self, flags, parent, filters):
            return Listing()

    monkeypatch.setattr(wpd, "_open", lambda pnp_id: SimpleNamespace(Content=Content))
    assert wpd._children("phone", "DEVICE") == everything
