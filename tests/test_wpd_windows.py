"""Windows Portable Devices (core/android/wpd.py), on Windows only: its type
libraries load through comtypes and the device list can be read. (The
Windows test build runs this; no phone needs to be plugged in.)"""

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


def test_the_device_list_can_be_read():
    pytest.importorskip("comtypes")
    from luxtunes.core.android import device, wpd
    try:
        wpd._modules()
    except OSError as error:                 # (a Windows without WPD, as on some servers)
        pytest.skip(f"no Windows Portable Devices here: {error}")
    assert isinstance(wpd.device_ids(), list)
    assert isinstance(device.find_phones(), list)
    assert isinstance(device.mounted_names(), set)
    assert device.unmounted_phones() == []
