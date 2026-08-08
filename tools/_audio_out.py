"""Switch the Windows default playback device.

Leading underscore keeps this out of the registry -- it backs
audio_output.py.

Windows has no public API for setting the default audio device. Microsoft
never exposed one; the Sound control panel uses an undocumented COM
interface called IPolicyConfig, and every tool that does this (NirCmd,
AudioDeviceCmdlets, pycaw) goes the same way. So do we -- through comtypes,
which is already installed as a pyttsx3 dependency, so this adds nothing.

Being undocumented, the IID could in principle change in a future Windows
release. It has been stable since Windows 7, and a failure here surfaces as
a clean error rather than a crash.

Bluetooth needs no special handling. A paired Bluetooth speaker simply
appears in this list as another endpoint once Windows connects it, so the
same switch covers it. Pairing itself is interactive -- PIN confirmations,
device discovery -- and stays a one-time job in Windows Settings.
"""

import ctypes
from ctypes import POINTER, HRESULT, c_uint, c_void_p, c_wchar_p
from ctypes.wintypes import DWORD, LPCWSTR

import comtypes
from comtypes import COMMETHOD, GUID, CoCreateInstance, IUnknown

import config

CLSID_MMDeviceEnumerator = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
CLSID_PolicyConfigClient = GUID("{870af99c-171d-4f9e-af0d-e63df40c2bc9}")

E_RENDER = 0                 # playback, as opposed to capture
DEVICE_STATE_ACTIVE = 0x1
STGM_READ = 0

# Windows keeps three independent defaults. Setting only one leaves apps
# using the others still pointing at the old device, which looks like the
# switch silently failed.
ROLES = (0, 1, 2)            # console, multimedia, communications


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort),
                ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("pwsz", c_wchar_p), ("pad", ctypes.c_byte * 8)]


PKEY_Device_FriendlyName = PROPERTYKEY(
    GUID("{a45c254e-df1c-4efd-8020-67d146a850e0}"), 14)


class IPropertyStore(IUnknown):
    _iid_ = GUID("{886d8eeb-8cf2-4446-8d02-cdba1dbdcf99}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(DWORD), "c")),
        COMMETHOD([], HRESULT, "GetAt", (["in"], DWORD, "i"),
                  (["out"], POINTER(PROPERTYKEY), "k")),
        COMMETHOD([], HRESULT, "GetValue", (["in"], POINTER(PROPERTYKEY), "k"),
                  (["out"], POINTER(PROPVARIANT), "v")),
    ]


class IMMDevice(IUnknown):
    _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
    _methods_ = [
        COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID), "iid"),
                  (["in"], DWORD, "cls"), (["in"], c_void_p, "params"),
                  (["out"], POINTER(POINTER(IUnknown)), "iface")),
        COMMETHOD([], HRESULT, "OpenPropertyStore", (["in"], DWORD, "access"),
                  (["out"], POINTER(POINTER(IPropertyStore)), "ps")),
        COMMETHOD([], HRESULT, "GetId", (["out"], POINTER(c_wchar_p), "id")),
        COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(DWORD), "st")),
    ]


class IMMDeviceCollection(IUnknown):
    _iid_ = GUID("{0BD7A1BE-7A1A-44DB-8397-CC5392387B5E}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(c_uint), "n")),
        COMMETHOD([], HRESULT, "Item", (["in"], c_uint, "i"),
                  (["out"], POINTER(POINTER(IMMDevice)), "d")),
    ]


class IMMDeviceEnumerator(IUnknown):
    _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _methods_ = [
        COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], DWORD, "flow"),
                  (["in"], DWORD, "mask"),
                  (["out"], POINTER(POINTER(IMMDeviceCollection)), "c")),
        COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], DWORD, "flow"),
                  (["in"], DWORD, "role"),
                  (["out"], POINTER(POINTER(IMMDevice)), "d")),
    ]


class IPolicyConfig(IUnknown):
    """Undocumented. Only SetDefaultEndpoint is used; the rest are placeholders
    that must be present so the vtable slots line up."""

    _iid_ = GUID("{f8679f50-850a-41cf-9c72-430f290290c8}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetMixFormat"),
        COMMETHOD([], HRESULT, "GetDeviceFormat"),
        COMMETHOD([], HRESULT, "ResetDeviceFormat"),
        COMMETHOD([], HRESULT, "SetDeviceFormat"),
        COMMETHOD([], HRESULT, "GetProcessingPeriod"),
        COMMETHOD([], HRESULT, "SetProcessingPeriod"),
        COMMETHOD([], HRESULT, "GetShareMode"),
        COMMETHOD([], HRESULT, "SetShareMode"),
        COMMETHOD([], HRESULT, "GetPropertyValue"),
        COMMETHOD([], HRESULT, "SetPropertyValue"),
        COMMETHOD([], HRESULT, "SetDefaultEndpoint",
                  (["in"], LPCWSTR, "deviceId"), (["in"], DWORD, "role")),
        COMMETHOD([], HRESULT, "SetEndpointVisibility"),
    ]


def _enumerator() -> IMMDeviceEnumerator:
    # Tools run on the engine thread, which has not necessarily initialized
    # COM. Calling this repeatedly is harmless.
    comtypes.CoInitialize()
    return CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator)


def _prop(device: IMMDevice, key: PROPERTYKEY) -> str:
    try:
        store = device.OpenPropertyStore(STGM_READ)
        value = store.GetValue(ctypes.byref(key)).pwsz
        return value or ""
    except Exception:
        return ""


def _name_of(device: IMMDevice) -> str:
    return _prop(device, PKEY_Device_FriendlyName)


def devices() -> list[dict]:
    """Active playback devices. [{name, id, default}]"""
    enum = _enumerator()
    collection = enum.EnumAudioEndpoints(E_RENDER, DEVICE_STATE_ACTIVE)

    try:
        current = enum.GetDefaultAudioEndpoint(E_RENDER, 0).GetId()
    except Exception:
        current = None

    found = []
    for i in range(collection.GetCount()):
        device = collection.Item(i)
        device_id = device.GetId()
        found.append({
            "name": _name_of(device),
            "id": device_id,
            "default": device_id == current,
        })
    return found


def current() -> str | None:
    for device in devices():
        if device["default"]:
            return device["name"]
    return None


def resolve(spoken: str) -> dict:
    """Match a spoken name against the device list, via aliases then text."""
    key = spoken.strip().lower()
    available = devices()

    # Configured aliases first: "tv" should beat a literal match on anything.
    for alias, needle in config.AUDIO_ALIASES.items():
        if alias in key or key in alias:
            for device in available:
                if needle.lower() in device["name"].lower():
                    return device

    for device in available:
        if key in device["name"].lower():
            return device

    # Last resort: any single word of the request appearing in a device name.
    for word in key.split():
        if len(word) < 3:
            continue
        for device in available:
            if word in device["name"].lower():
                return device

    raise ValueError(
        f"No playback device matches {spoken!r}. Available: "
        + "; ".join(d["name"] for d in available)
    )


def set_default(device_id: str) -> None:
    comtypes.CoInitialize()
    policy = CoCreateInstance(CLSID_PolicyConfigClient, IPolicyConfig)
    for role in ROLES:
        policy.SetDefaultEndpoint(device_id, role)
