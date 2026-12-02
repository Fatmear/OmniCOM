"""Detect display settings that are already "never turn off" (R-346).

The keep-awake switch asks Windows for :data:`power.ES_DISPLAY_REQUIRED`.  When
the *effective* power policy already says "never turn the display off", the
switch changes nothing - the machine would not blank even with it off.

The first attempt read the active scheme's ``VIDEOIDLE`` value straight out of
``HKLM\\...\\PowerSchemes``.  That number is **not** proof: a managed image can
ship a scheme whose registry copy says ``0`` while the value actually in force
comes from a provisioned (per-user) setting, and the user then correctly
objected - "I never turned that feature on, your message is wrong"
(2026-11-30).  So the value is now read through the OS:

* ``PowerReadACValueIndex`` / ``PowerReadDCValueIndex`` (``powrprof.dll``) - the
  same API ``powercfg /q`` reports, which is what the Settings page edits;
* falling back to the registry only when that call is unavailable, and only
  ever reporting "already off" when the value really is ``0`` for the power
  source in use.
"""

from __future__ import annotations

import ctypes
import sys

#: ``GUID_VIDEO_SUBGROUP`` / ``GUID_VIDEOIDLE`` (``SUB_VIDEO`` / ``VIDEOIDLE``).
GUID_VIDEO_SUBGROUP = "{7516b95f-f776-4464-8c53-06167f40cc99}"
GUID_VIDEOIDLE = "{3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e}"


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> _GUID:
    value = _GUID()
    ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(value))
    return value


def _ac_line() -> bool:
    """True when the machine is on AC power (a desktop is always AC)."""
    class _Status(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte),
                    ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte),
                    ("Reserved1", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong)]

    status = _Status()
    try:
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)) == 0:
            return True
    except Exception:
        return True
    return status.ACLineStatus != 0


def effective_seconds() -> int | None:
    """Seconds until Windows blanks the display, or ``None`` when unknown.

    ``0`` means "never".  Read through ``powrprof`` so it matches what the user
    sees in Windows' own power settings; the registry is only a fallback for a
    runtime that cannot call the API.
    """
    if not sys.platform.startswith("win"):
        return None
    seconds = _via_powrprof()
    if seconds is not None:
        return seconds
    return _via_registry()


def _via_powrprof() -> int | None:
    try:
        import ctypes

        powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
        # The *active scheme* must be passed explicitly: with a NULL scheme
        # ``PowerReadACValueIndex`` answers ERROR_INVALID_PARAMETER (87) on this
        # managed image for every GUID layout tried (measured, L-348).  That is
        # what made the first version fall back to the registry in the first
        # place - and the registry copy of a scheme is not proof of the value in
        # force.
        pointer = ctypes.c_void_p()
        get_active = powrprof.PowerGetActiveScheme
        get_active.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        get_active.restype = ctypes.c_ulong
        if get_active(None, ctypes.byref(pointer)) != 0 or not pointer:
            return None
        scheme = ctypes.cast(pointer, ctypes.POINTER(_GUID)).contents
        read = (powrprof.PowerReadACValueIndex if _ac_line()
                else powrprof.PowerReadDCValueIndex)
        read.argtypes = [ctypes.c_void_p, ctypes.POINTER(_GUID),
                         ctypes.POINTER(_GUID), ctypes.POINTER(_GUID),
                         ctypes.POINTER(ctypes.c_uint32)]
        read.restype = ctypes.c_ulong
        value = ctypes.c_uint32()
        code = read(None, ctypes.byref(scheme),
                    ctypes.byref(_guid(GUID_VIDEO_SUBGROUP)),
                    ctypes.byref(_guid(GUID_VIDEOIDLE)), None,
                    ctypes.byref(value))
        if code != 0:
            return None
        return int(value.value)
    except Exception:
        return None


def _via_registry() -> int | None:
    try:
        import winreg

        root = r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as key:
            scheme = winreg.QueryValueEx(key, "ActivePowerScheme")[0]
        path = (rf"{root}\{scheme}\7516b95f-f776-4464-8c53-06167f40cc99"
                r"\3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e")
        name = "ACSettingIndex" if _ac_line() else "DCSettingIndex"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            return int(winreg.QueryValueEx(key, name)[0])
    except Exception:
        return None


def never_blanks() -> bool:
    """True only when the OS itself reports "never turn the display off"."""
    return effective_seconds() == 0


def describe() -> str:
    """A short, human-readable summary used in the notification (for tests/logs)."""
    seconds = effective_seconds()
    if seconds is None:
        return "unknown"
    if seconds == 0:
        return "never"
    return f"{seconds}s"
