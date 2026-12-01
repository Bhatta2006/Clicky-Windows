"""
audio_device.py — Which speaker/headphones is Windows using right now?

SDL (pygame's audio) binds to the default output when the mixer opens and
stays there. To follow the user when they switch to headphones, Clicky asks
Windows for the current default output's ID (Core Audio, IMMDeviceEnumerator)
and reopens the mixer only when that ID has changed.

AUDIO_LOCK must be held by anything that opens, closes or plays on the mixer
(speech and earcons), so the mixer is never closed under a playing sound.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import POINTER, c_void_p
from ctypes.wintypes import DWORD, LPWSTR

AUDIO_LOCK = threading.RLock()

try:
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    class IMMDevice(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [
            COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID), "iid"), (["in"], DWORD, "ctx"),
                      (["in"], c_void_p, "params"), (["out"], POINTER(c_void_p), "iface")),
            COMMETHOD([], HRESULT, "OpenPropertyStore", (["in"], DWORD, "access"),
                      (["out"], POINTER(c_void_p), "store")),
            COMMETHOD([], HRESULT, "GetId", (["out"], POINTER(LPWSTR), "id")),
            COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(DWORD), "state")),
        ]

    class IMMDeviceEnumerator(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [
            COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], DWORD, "flow"), (["in"], DWORD, "mask"),
                      (["out"], POINTER(c_void_p), "devices")),
            COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], DWORD, "flow"), (["in"], DWORD, "role"),
                      (["out"], POINTER(POINTER(IMMDevice)), "device")),
        ]

    _CLSID_ENUMERATOR = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
    _OK = True
except Exception as _err:  # comtypes missing: never reopen, keep the current device
    print(f"[Audio] Can't watch the default output device: {_err}")
    _OK = False

_tls = threading.local()


def default_output_id() -> str | None:
    """ID of the current default playback device, or None if unknown."""
    if not _OK:
        return None
    try:
        if not getattr(_tls, "com", False):
            comtypes.CoInitialize()
            _tls.com = True
        enum = comtypes.CoCreateInstance(_CLSID_ENUMERATOR, IMMDeviceEnumerator, comtypes.CLSCTX_ALL)
        dev = enum.GetDefaultAudioEndpoint(0, 0)  # eRender, eConsole
        dev_id = dev.GetId()
        return str(dev_id) if dev_id else None
    except Exception as err:
        print(f"[Audio] Couldn't read the default output device: {err}")
        return None
