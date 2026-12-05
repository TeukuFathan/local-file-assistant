"""Qt stylesheet and installed sans-serif font selection."""

import ctypes
from ctypes import wintypes
from importlib.resources import files

from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication


def choose_font(families, default):
    available = {family.casefold(): family for family in families}
    for family in ("Inter", "Inter Variable", "Segoe UI Variable Text", "Segoe UI", "Arial"):
        if family.casefold() in available:
            return available[family.casefold()]
    return default


def apply_theme(window):
    family = choose_font(QFontDatabase.families(), window.font().family())
    window.setFont(QFont(family, 11))
    window.setStyleSheet(files(__package__).joinpath("theme.qss").read_text(encoding="utf-8"))
    return family


class _HighContrast(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwFlags", wintypes.DWORD),
                ("lpszDefaultScheme", wintypes.LPWSTR)]


def apply_title_bar(window):
    """Colour the existing Windows 11 caption; unsupported systems keep defaults.

    DWM owns the icon, caption buttons, dragging, resizing and snap behaviour.
    https://learn.microsoft.com/windows/win32/api/dwmapi/ne-dwmapi-dwmwindowattribute
    """
    if QGuiApplication.platformName() != "windows":
        return False  # In particular, offscreen Qt handles are not Windows HWNDs.
    try:
        user = ctypes.WinDLL("user32", use_last_error=True)
        user.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT,
                                               ctypes.c_void_p, wintypes.UINT]
        user.SystemParametersInfoW.restype = wintypes.BOOL
        contrast = _HighContrast()
        contrast.cbSize = ctypes.sizeof(contrast)
        if not user.SystemParametersInfoW(0x0042, contrast.cbSize, ctypes.byref(contrast), 0):
            return False
        dwm = ctypes.WinDLL("dwmapi")
        set_attribute = dwm.DwmSetWindowAttribute
        set_attribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        set_attribute.restype = ctypes.c_long
        handle = int(window.winId())
        # COLORREF uses 0x00BBGGRR: navy #24324A, muted inactive #45546B.
        caption = 0x004A3224 if window.isActiveWindow() else 0x006B5445
        text = 0x00FFFFFF
        if contrast.dwFlags & 1:
            caption = text = 0xFFFFFFFF  # DWMWA_COLOR_DEFAULT: respect high contrast.
        for attribute, colour in ((35, caption), (36, text)):
            value = wintypes.DWORD(colour)
            if set_attribute(handle, attribute, ctypes.byref(value), ctypes.sizeof(value)) != 0:
                # Avoid leaving only half the colour pair applied.
                default = wintypes.DWORD(0xFFFFFFFF)
                for reset in (35, 36):
                    set_attribute(handle, reset, ctypes.byref(default), ctypes.sizeof(default))
                return False
        return True
    except (OSError, AttributeError):
        return False  # Cosmetic failure must never block the desktop workflow.
