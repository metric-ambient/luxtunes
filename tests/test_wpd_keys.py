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


def test_a_busy_phone_is_asked_again(monkeypatch):
    """"The requested resource is in use" (0x800700AA), as a phone answers for a
    moment after a folder is made: asked again; any other error is not."""
    monkeypatch.setattr(wpd, "BUSY_WAITS", (0, 0, 0))

    class Busy(Exception):
        hresult = -2147024726                        # 0x800700AA, as comtypes gives it

    answers = [Busy(), Busy(), "the listing"]

    def job():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert wpd._patiently(job) == "the listing"
    answers[:] = [Busy()] * 5
    try:
        wpd._patiently(job)
        raise AssertionError("still busy after every wait: the error should come through")
    except wpd.WpdError as error:                   # said once, and not waited for again
        assert "stayed busy for two minutes" in str(error)
        assert getattr(error, "hresult", None) is None

    def broken():
        raise ValueError("not about being busy")
    try:
        wpd._patiently(broken)
        raise AssertionError("other errors are not retried")
    except ValueError:
        pass


def test_an_ejected_phone_stays_out_until_it_is_unplugged(monkeypatch):
    monkeypatch.setattr(wpd, "_ejected", {"phone"})
    assert wpd._not_ejected(["phone", "drive"]) == ["drive"]      # still plugged in: left out
    assert wpd._not_ejected(["drive"]) == ["drive"]               # unplugged: forgotten
    assert wpd._not_ejected(["phone", "drive"]) == ["phone", "drive"]   # plugged in again


def test_a_slow_answer_is_told_while_it_is_awaited(monkeypatch, caplog):
    """A request the phone is slow to answer is passed on (to the sync's status
    line) while it waits, and logged with how long after a change it came."""
    import logging
    import threading
    import time
    from luxtunes.core.android import phonepath
    monkeypatch.setattr(wpd, "WAIT_NOTICE", 0.5)
    monkeypatch.setattr(wpd, "SLOW", 1.0)
    heard = []
    phonepath.on_waiting(lambda what, seconds: heard.append(what))
    try:
        wpd._patiently(lambda: None, what="remove 3 items")
        with caplog.at_level(logging.INFO, logger="luxtunes.core.android.wpd"):
            wpd._patiently(lambda: time.sleep(1.8), what="new folder")
    finally:
        phonepath._waiting_listeners.clear()
    assert heard and heard[0] == "new folder"
    assert "after the last change on the phone (remove 3 items)" in caplog.text
    assert not wpd._asking.get(threading.get_ident())


def test_a_phone_busy_syncing_does_not_hold_up_finding_devices(monkeypatch):
    """While a sync has the phone (and waits minutes for it), looking for
    devices gives the phone as last found instead of waiting for it, so an
    iPod plugged in meanwhile shows up at once."""
    import threading
    monkeypatch.setattr(wpd, "device_ids", lambda: ["phone"])
    monkeypatch.setattr(wpd, "_ejected", set())
    monkeypatch.setattr(wpd, "_last_phones", {})
    found = SimpleNamespace(model_name="Phone", storages={"Internal": "/wpd-phone/x/Internal"})
    monkeypatch.setattr(wpd, "_read_phone", lambda pnp_id, Phone: found)
    assert wpd.find_phones() == [found]                 # read, and remembered
    monkeypatch.setattr(wpd, "_read_phone", lambda pnp_id, Phone: (_ for _ in ()).throw(
        AssertionError("the busy phone was asked")))
    held, release = threading.Event(), threading.Event()

    def sync():                                         # a sync holding the phone
        with wpd.device_lock("phone"):
            held.set()
            release.wait(5)
    worker = threading.Thread(target=sync)
    worker.start()
    held.wait(5)
    try:
        assert wpd.find_phones() == [found]             # at once: as last found
    finally:
        release.set()
        worker.join()


def test_everything_asked_of_a_device_runs_on_its_own_thread():
    """One thread (and so one connection) per device, whichever thread asks:
    many connections from one program left a phone "in use" for minutes."""
    import threading
    seen = []

    @wpd._on_device
    def ask(pnp_id, n):
        seen.append(threading.current_thread())
        if n == 3:
            raise OSError("not there")
        return n * 2

    results = []
    askers = [threading.Thread(target=lambda n=n: results.append(ask("device-a", n)))
              for n in range(3)]
    for t in askers:
        t.start()
    for t in askers:
        t.join()
    assert sorted(results) == [0, 2, 4]
    assert len(set(seen)) == 1 and seen[0] is not threading.current_thread()
    try:
        ask("device-a", 3)
        raise AssertionError("the error should reach the caller")
    except OSError as error:
        assert str(error) == "not there"
    ask("device-b", 1)
    assert seen[-1] is not seen[0]                      # another device: its own thread


def test_a_phone_that_left_file_transfer_mode_is_not_waited_for(monkeypatch):
    """Windows says "busy" for a phone set back to charging only: the wait
    stops once the phone is no longer in Windows' list of devices."""
    import time

    import pytest

    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))

    class Busy(Exception):
        hresult = 0x800700AA

    def ask():
        raise Busy()

    there = [True]
    monkeypatch.setattr(wpd, "device_ids", lambda: ["phone-1"] if there[0] else [])
    with pytest.raises(wpd.WpdError, match="no longer in File transfer mode"):
        there[0] = False
        wpd._patiently(ask, device="phone-1")
    assert clock[0] < 30                                   # not the full two minutes
    # Still there: the whole wait, then the busy message.
    clock[0], there[0] = 0.0, True
    with pytest.raises(wpd.WpdError, match="stayed busy for two minutes"):
        wpd._patiently(ask, device="phone-1")
    assert clock[0] > 100
