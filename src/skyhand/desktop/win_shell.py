"""Skyhand for Windows: tray icon, global shortcut, app window, progress card.

`skyhand app` (or skyhand-app.exe, no console) runs, in one process:
  - the brain (server.serve) on an asyncio thread, with the DesktopApp pages;
  - this UI thread: a tray icon, a global shortcut (Ctrl+Shift+Space by
    default) that opens the app window, and the progress card.

The app window is the web UI in a chromeless Microsoft Edge window
(--app, own profile under ~/.skyhand/app-window). It hides while Skyhand
works so it never covers what Skyhand is looking at.

The progress card is native: a layered, always-on-top window drawn with
GDI+ (antialiased, soft shadow), that never takes focus and is excluded from
every screen capture (WDA_EXCLUDEFROMCAPTURE), so Skyhand's own screenshots
never contain it. It shows the current step and a timer, asks for approval
with Allow / Skip, and has Stop. Esc twice still stops everything.
"""
from __future__ import annotations

import asyncio
import ctypes
import math
import os
import queue
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
# Drawing keeps Python's lock from start to end (PyDLL). With WinDLL each of the ~100 small calls in a
# frame gives the lock away and queues for it again: one frame took 800 ms while a task was busy.
gdi32 = ctypes.PyDLL("gdi32")
fast32 = ctypes.PyDLL("user32")  # the quick window calls made in every frame
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdiplus = ctypes.PyDLL("gdiplus")
dwmapi = ctypes.WinDLL("dwmapi")

from ..act import glide  # noqa: E402

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

WM_DESTROY, WM_CLOSE, WM_COMMAND, WM_TIMER, WM_HOTKEY = 0x0002, 0x0010, 0x0111, 0x0113, 0x0312
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSEMOVE, WM_SETCURSOR, WM_RBUTTONUP, WM_LBUTTONDBLCLK = (
    0x0201, 0x0202, 0x0200, 0x0020, 0x0205, 0x0203,
)
WM_MOUSEACTIVATE = 0x0021
WM_APP = 0x8000
WM_CHAR, WM_ACTIVATE, GWL_EXSTYLE = 0x0102, 0x0006, -20
WM_KEYDOWN = 0x0100
VK_SHIFT, VK_CONTROL, VK_END, VK_HOME, VK_LEFT, VK_RIGHT, VK_DELETE = 0x10, 0x11, 0x23, 0x24, 0x25, 0x27, 0x2E
WM_TRAY, WM_CALL, WM_STATE, WM_SHOWAPP = WM_APP + 1, WM_APP + 2, WM_APP + 3, WM_APP + 4
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = 0, 1, 2, 4
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO, NIF_SHOWTIP = 1, 2, 4, 0x10, 0x80
WS_POPUP = 0x80000000
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x8, 0x80, 0x80000, 0x08000000
WS_EX_TRANSPARENT = 0x20  # clicks go through to the app underneath
SW_HIDE, SW_SHOWNOACTIVATE, SW_SHOW, SW_RESTORE = 0, 4, 5, 9
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 1, 2, 4, 8, 0x4000
WDA_EXCLUDEFROMCAPTURE = 0x11
ULW_ALPHA, AC_SRC_ALPHA = 2, 1
MF_STRING, MF_SEPARATOR, MF_CHECKED, MF_GRAYED, MF_DEFAULT = 0, 0x800, 0x8, 0x1, 0x1000
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80
IDC_HAND, IDC_ARROW = 32649, 32512
# Skyhand's palette: the desktop window's dark tokens (web/tokens.css).
SURFACE, SURFACE_2, SURFACE_3 = "10141B", "161B24", "1D2330"  # bg-1, bg-2, bg-3
FG, MUTED, FAINT = "EDF0F5", "A3ACBB", "8690A1"  # text-1, text-2, text-3
ACCENT, ACCENT_HOVER, ACCENT_INK = "FF6A1F", "FF7F3F", "1A0B02"  # one accent: working, needs you
BTN_TOP, BTN_BOTTOM = "FF7A33", "F2600F"  # the primary button's gradient
OK, WARN, BAD = "3DD68C", "F5B83D", "FF6B6B"

HOTKEY_ID = 1  # open the window
VOICE_HOTKEY_ID = 2  # start / stop listening
VK = {"space": 0x20, "enter": 0x0D, "k": 0x4B, "j": 0x4A, "s": 0x53, "a": 0x41}
VK.update({chr(c).lower(): c for c in range(0x41, 0x5B)})
VK.update({str(d): 0x30 + d for d in range(10)})


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
                ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", POINT)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]


class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON), ("szTip", ctypes.c_wchar * 128),
                ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD), ("szInfo", ctypes.c_wchar * 256),
                ("uVersion", wintypes.UINT), ("szInfoTitle", ctypes.c_wchar * 64), ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", wintypes.HICON)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte), ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]


class RECTF(ctypes.Structure):
    _fields_ = [("X", ctypes.c_float), ("Y", ctypes.c_float), ("Width", ctypes.c_float), ("Height", ctypes.c_float)]


def _sig(dll, name, res, *args):
    f = getattr(dll, name)
    f.restype = res
    f.argtypes = list(args)
    return f


H, P, I, U, F = wintypes.HANDLE, ctypes.c_void_p, ctypes.c_int, wintypes.UINT, ctypes.c_float
_sig(user32, "DefWindowProcW", LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_sig(user32, "RegisterClassExW", wintypes.ATOM, ctypes.POINTER(WNDCLASSEXW))
_sig(user32, "CreateWindowExW", wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
     I, I, I, I, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, P)
_sig(user32, "GetMessageW", wintypes.BOOL, ctypes.POINTER(MSG), wintypes.HWND, U, U)
_sig(user32, "TranslateMessage", wintypes.BOOL, ctypes.POINTER(MSG))
_sig(user32, "SetFocus", wintypes.HWND, wintypes.HWND)
_sig(user32, "DispatchMessageW", LRESULT, ctypes.POINTER(MSG))
_sig(user32, "PostMessageW", wintypes.BOOL, wintypes.HWND, U, wintypes.WPARAM, wintypes.LPARAM)
_sig(user32, "SendMessageW", LRESULT, wintypes.HWND, U, wintypes.WPARAM, wintypes.LPARAM)
_sig(user32, "PostQuitMessage", None, I)
_sig(user32, "RegisterHotKey", wintypes.BOOL, wintypes.HWND, I, U, U)
_sig(user32, "UnregisterHotKey", wintypes.BOOL, wintypes.HWND, I)
_sig(user32, "ShowWindow", wintypes.BOOL, wintypes.HWND, I)
_sig(user32, "IsWindowVisible", wintypes.BOOL, wintypes.HWND)
_sig(user32, "IsWindow", wintypes.BOOL, wintypes.HWND)
_sig(user32, "IsIconic", wintypes.BOOL, wintypes.HWND)
_sig(user32, "SetForegroundWindow", wintypes.BOOL, wintypes.HWND)
_sig(user32, "GetForegroundWindow", wintypes.HWND)
_sig(user32, "BringWindowToTop", wintypes.BOOL, wintypes.HWND)
_sig(user32, "SetTimer", ctypes.c_size_t, wintypes.HWND, ctypes.c_size_t, U, P)
_sig(user32, "KillTimer", wintypes.BOOL, wintypes.HWND, ctypes.c_size_t)
_sig(user32, "GetCursorPos", wintypes.BOOL, ctypes.POINTER(POINT))
_sig(user32, "GetWindowRect", wintypes.BOOL, wintypes.HWND, ctypes.POINTER(RECT))
_sig(user32, "SystemParametersInfoW", wintypes.BOOL, U, U, P, U)
_sig(user32, "UpdateLayeredWindow", wintypes.BOOL, wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT),
     ctypes.POINTER(SIZE), wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION),
     wintypes.DWORD)
_sig(fast32, "UpdateLayeredWindow", wintypes.BOOL, wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT),
     ctypes.POINTER(SIZE), wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION),
     wintypes.DWORD)
_sig(fast32, "GetWindow", wintypes.HWND, wintypes.HWND, U)
_sig(fast32, "GetForegroundWindow", wintypes.HWND)
_sig(fast32, "IsWindowVisible", wintypes.BOOL, wintypes.HWND)
_sig(fast32, "GetWindowRect", wintypes.BOOL, wintypes.HWND, ctypes.POINTER(RECT))
_sig(fast32, "GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_sig(fast32, "PeekMessageW", wintypes.BOOL, ctypes.POINTER(MSG), wintypes.HWND, U, U, U)
_sig(dwmapi, "DwmFlush", ctypes.c_long)
_sig(dwmapi, "DwmGetWindowAttribute", ctypes.c_long, wintypes.HWND, wintypes.DWORD, P, wintypes.DWORD)
_sig(user32, "GetDC", wintypes.HDC, wintypes.HWND)
_sig(user32, "ReleaseDC", I, wintypes.HWND, wintypes.HDC)
_sig(user32, "SetWindowDisplayAffinity", wintypes.BOOL, wintypes.HWND, wintypes.DWORD)
_sig(user32, "CreatePopupMenu", wintypes.HMENU)
_sig(user32, "AppendMenuW", wintypes.BOOL, wintypes.HMENU, U, ctypes.c_size_t, wintypes.LPCWSTR)
_sig(user32, "TrackPopupMenu", wintypes.BOOL, wintypes.HMENU, U, I, I, I, wintypes.HWND, P)
_sig(user32, "DestroyMenu", wintypes.BOOL, wintypes.HMENU)
_sig(user32, "LoadCursorW", wintypes.HANDLE, wintypes.HINSTANCE, P)
_sig(user32, "SetCursor", wintypes.HANDLE, wintypes.HANDLE)
_sig(user32, "CreateIconIndirect", wintypes.HICON, ctypes.POINTER(ICONINFO))
_sig(user32, "EnumWindows", wintypes.BOOL, ENUMPROC, wintypes.LPARAM)
_sig(user32, "GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_sig(user32, "GetWindowLongPtrW", ctypes.c_ssize_t, wintypes.HWND, ctypes.c_int)
_sig(user32, "SetWindowLongPtrW", ctypes.c_ssize_t, wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
_sig(user32, "OpenClipboard", wintypes.BOOL, wintypes.HWND)
_sig(user32, "CloseClipboard", wintypes.BOOL)
_sig(user32, "GetClipboardData", wintypes.HANDLE, wintypes.UINT)
_sig(kernel32, "GlobalLock", ctypes.c_void_p, wintypes.HANDLE)
_sig(kernel32, "GlobalUnlock", wintypes.BOOL, wintypes.HANDLE)
_sig(kernel32, "GlobalAlloc", wintypes.HANDLE, wintypes.UINT, ctypes.c_size_t)
_sig(kernel32, "GlobalFree", wintypes.HANDLE, wintypes.HANDLE)
_sig(user32, "EmptyClipboard", wintypes.BOOL)
_sig(user32, "SetClipboardData", wintypes.HANDLE, wintypes.UINT, wintypes.HANDLE)
_sig(user32, "GetKeyState", ctypes.c_short, ctypes.c_int)
_sig(user32, "SetCapture", wintypes.HWND, wintypes.HWND)
_sig(user32, "ReleaseCapture", wintypes.BOOL)
_sig(user32, "GetClassNameW", I, wintypes.HWND, wintypes.LPWSTR, I)
_sig(user32, "FindWindowW", wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
_sig(user32, "GetDpiForSystem", U)
_sig(user32, "SetWindowPos", wintypes.BOOL, wintypes.HWND, wintypes.HWND, I, I, I, I, U)
_sig(user32, "keybd_event", None, ctypes.c_ubyte, ctypes.c_ubyte, wintypes.DWORD, ctypes.c_size_t)
_sig(user32, "AllowSetForegroundWindow", wintypes.BOOL, wintypes.DWORD)
_sig(user32, "AttachThreadInput", wintypes.BOOL, wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
_sig(kernel32, "GetCurrentThreadId", wintypes.DWORD)
_sig(shell32, "Shell_NotifyIconW", wintypes.BOOL, wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
_sig(gdi32, "CreateCompatibleDC", wintypes.HDC, wintypes.HDC)
_sig(gdi32, "CreateDIBSection", wintypes.HBITMAP, wintypes.HDC, P, U, ctypes.POINTER(P), H, wintypes.DWORD)
_sig(gdi32, "CreateBitmap", wintypes.HBITMAP, I, I, U, U, P)
_sig(gdi32, "SelectObject", H, wintypes.HDC, H)
_sig(gdi32, "DeleteObject", wintypes.BOOL, H)
_sig(gdi32, "DeleteDC", wintypes.BOOL, wintypes.HDC)
_sig(kernel32, "GetModuleHandleW", wintypes.HMODULE, wintypes.LPCWSTR)
_sig(kernel32, "CreateMutexW", H, P, wintypes.BOOL, wintypes.LPCWSTR)

# GDI+ flat API (antialiased drawing with alpha)
_sig(gdiplus, "GdiplusStartup", I, ctypes.POINTER(ctypes.c_size_t), P, P)
_sig(gdiplus, "GdipCreateBitmapFromScan0", I, I, I, I, I, P, ctypes.POINTER(P))
_sig(gdiplus, "GdipGetImageGraphicsContext", I, P, ctypes.POINTER(P))
_sig(gdiplus, "GdipDeleteGraphics", I, P)
_sig(gdiplus, "GdipDisposeImage", I, P)
_sig(gdiplus, "GdipSetSmoothingMode", I, P, I)
_sig(gdiplus, "GdipSetTextRenderingHint", I, P, I)
_sig(gdiplus, "GdipGraphicsClear", I, P, wintypes.DWORD)
_sig(gdiplus, "GdipCreateSolidFill", I, wintypes.DWORD, ctypes.POINTER(P))
_sig(gdiplus, "GdipDeleteBrush", I, P)
_sig(gdiplus, "GdipCreatePen1", I, wintypes.DWORD, F, I, ctypes.POINTER(P))
_sig(gdiplus, "GdipSetPenStartCap", I, P, I)
_sig(gdiplus, "GdipSetPenEndCap", I, P, I)
_sig(gdiplus, "GdipSetPenLineJoin", I, P, I)
_sig(gdiplus, "GdipDeletePen", I, P)
_sig(gdiplus, "GdipCreatePath", I, I, ctypes.POINTER(P))
_sig(gdiplus, "GdipDeletePath", I, P)
_sig(gdiplus, "GdipAddPathArc", I, P, F, F, F, F, F, F)
_sig(gdiplus, "GdipClosePathFigure", I, P)
_sig(gdiplus, "GdipFillPath", I, P, P, P)
_sig(gdiplus, "GdipDrawPath", I, P, P, P)
_sig(gdiplus, "GdipFillEllipse", I, P, P, F, F, F, F)
_sig(gdiplus, "GdipDrawArc", I, P, P, F, F, F, F, F, F)
_sig(gdiplus, "GdipDrawLine", I, P, P, F, F, F, F)
_sig(gdiplus, "GdipCreateLineBrush", I, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, I, ctypes.POINTER(P))
_sig(gdiplus, "GdipCreateFontFamilyFromName", I, wintypes.LPCWSTR, P, ctypes.POINTER(P))
_sig(gdiplus, "GdipCreateFont", I, P, F, I, I, ctypes.POINTER(P))
_sig(gdiplus, "GdipDeleteFont", I, P)
_sig(gdiplus, "GdipDeleteFontFamily", I, P)
_sig(gdiplus, "GdipDeleteStringFormat", I, P)
_sig(gdiplus, "GdipNewPrivateFontCollection", I, ctypes.POINTER(P))
_sig(gdiplus, "GdipPrivateAddFontFile", I, P, wintypes.LPCWSTR)
_sig(gdiplus, "GdipCreateStringFormat", I, I, wintypes.LANGID, ctypes.POINTER(P))
_sig(gdiplus, "GdipSetStringFormatTrimming", I, P, I)
_sig(gdiplus, "GdipSetStringFormatAlign", I, P, I)
_sig(gdiplus, "GdipSetStringFormatLineAlign", I, P, I)
_sig(gdiplus, "GdipDrawString", I, P, wintypes.LPCWSTR, I, P, ctypes.POINTER(RECTF), P, P)
_sig(gdiplus, "GdipMeasureString", I, P, wintypes.LPCWSTR, I, P, ctypes.POINTER(RECTF), P, ctypes.POINTER(RECTF), P, P)
_sig(gdiplus, "GdipAddPathPolygon", I, P, ctypes.c_void_p, I)
_sig(gdiplus, "GdipLoadImageFromFile", I, wintypes.LPCWSTR, ctypes.POINTER(P))
_sig(gdiplus, "GdipDrawImageRect", I, P, P, F, F, F, F)
_sig(gdiplus, "GdipSetInterpolationMode", I, P, I)

_gdiplus_token = ctypes.c_size_t()


class _StartupInput(ctypes.Structure):
    _fields_ = [("GdiplusVersion", ctypes.c_uint32), ("DebugEventCallback", P),
                ("SuppressBackgroundThread", wintypes.BOOL), ("SuppressExternalCodecs", wintypes.BOOL)]


def _gdiplus_start() -> None:
    if not _gdiplus_token.value:
        si = _StartupInput(1, None, False, False)
        gdiplus.GdiplusStartup(ctypes.byref(_gdiplus_token), ctypes.byref(si), None)


# ------------------------------------------------------------------ helpers
def argb(hex_: str, a: int = 255) -> int:
    hex_ = hex_.lstrip("#")
    return (a << 24) | int(hex_, 16)


def parse_hotkey(text: str) -> tuple[int, int] | None:
    mods, vk = MOD_NOREPEAT, None
    for part in text.lower().replace(" ", "").split("+"):
        if part in {"ctrl", "control"}:
            mods |= MOD_CONTROL
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part == "alt":
            mods |= MOD_ALT
        elif part in {"win", "meta"}:
            mods |= MOD_WIN
        elif part in VK:
            vk = VK[part]
        else:
            return None
    if vk is None or mods == MOD_NOREPEAT:
        return None
    return mods, vk


def work_area() -> RECT:
    r = RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
    return r


def covered(hwnd) -> tuple[int, int, int, int, bool] | None:
    """Where another program's window lies over ours (left, top, right, bottom), and whether it is a
    solid one (not a see-through display clicks pass through, like a volume indicator); or None."""
    me, other, pid, cloaked = RECT(), RECT(), wintypes.DWORD(), wintypes.DWORD()
    fast32.GetWindowRect(hwnd, ctypes.byref(me))
    h = fast32.GetWindow(hwnd, 3)  # GW_HWNDPREV: the one just above
    for _ in range(5000):  # most are hidden ones; a window that closes meanwhile ends the walk
        if not h:
            break
        if fast32.IsWindowVisible(h):
            fast32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            fast32.GetWindowRect(h, ctypes.byref(other))
            if pid.value != os.getpid() and other.left < me.right and me.left < other.right \
                    and other.top < me.bottom and me.top < other.bottom:
                dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)  # "visible" but not shown
                if not cloaked.value:
                    solid = not user32.GetWindowLongPtrW(h, GWL_EXSTYLE) & WS_EX_TRANSPARENT
                    return other.left, other.top, other.right, other.bottom, solid
        h = fast32.GetWindow(h, 3)
    return None


def keep_on_top(hwnd) -> tuple[int, int, int, int, bool] | None:
    """On screen and above everything, without taking the keyboard. Returns what was lying over it."""
    if not fast32.IsWindowVisible(hwnd):
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
    over = covered(hwnd)
    if over or not user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST:
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # NOSIZE | NOMOVE | NOACTIVATE
    return over


def beside(area, size, over, gap: float) -> tuple[int, int] | None:
    """A place at the top of `area` for something of `size` next to `over`, which keeps its own place:
    right of it, left of it, or below. None when it fills the screen (then only staying on top helps)."""
    (al, at, ar, ab), (w, h), (l, t, r, b) = area, size, over
    if r + gap + w <= ar:
        return round(r + gap), round(at + gap)
    if l - gap - w >= al:
        return round(l - gap - w), round(at + gap)
    if b + gap + h <= ab:
        return round((al + ar - w) / 2), round(b + gap)
    return None


# The Skyhand mark: a pointer (the "hand" that acts on screen), 24-unit grid. Same path as the web UI's .mark.
MARK = [(5.5, 3.2), (18.5, 10.6), (12.9, 12.1), (16.2, 18.3), (13.6, 19.7), (10.3, 13.4), (5.7, 17.5)]


def _inside(px: float, py: float, poly) -> bool:
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > py) != (y2 > py) and px < x1 + (py - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


ICON_FILE = Path(__file__).with_name("web") / "skyhand.ico"  # the Skyhand logo (brand/skyhand-clear.ico: no dark tile)


def load_icon(size: int = 32) -> int:
    """The logo at `size` px from the .ico, or the drawn mark if the file is missing."""
    if ICON_FILE.is_file():
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        h = user32.LoadImageW(None, str(ICON_FILE), 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        if h:
            return h
    return make_icon(size)


def make_icon(size: int = 32) -> int:
    """The tray icon, drawn in code: the orange pointer mark on a graphite tile."""
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = P()
    hdc = user32.GetDC(None)
    color = gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    user32.ReleaseDC(None, hdc)
    buf = (ctypes.c_uint32 * (size * size)).from_address(bits.value)
    tile, mark = (0x1f, 0x20, 0x24), (0xff, 0x5a, 0x1f)
    rad = size * 0.24  # corner radius
    n = 4  # supersampling per axis
    k = size / 24
    poly = [(x * k + size * 0.02, y * k) for x, y in MARK]
    for y in range(size):
        for x in range(size):
            cover = on = 0
            for sy in range(n):
                for sx in range(n):
                    px, py = x + (sx + 0.5) / n, y + (sy + 0.5) / n
                    qx = min(max(px, rad), size - rad)
                    qy = min(max(py, rad), size - rad)
                    if math.hypot(px - qx, py - qy) <= rad:
                        cover += 1
                        on += _inside(px, py, poly)
            a = cover / (n * n)
            m = on / max(1, cover)
            r, g, b = (round(tile[i] + (mark[i] - tile[i]) * m) for i in range(3))
            A = round(a * 255)
            buf[y * size + x] = (A << 24) | (round(r * a) << 16) | (round(g * a) << 8) | round(b * a)
    mask = gdi32.CreateBitmap(size, size, 1, 1, None)
    info = ICONINFO(True, 0, 0, mask, color)
    icon = user32.CreateIconIndirect(ctypes.byref(info))
    gdi32.DeleteObject(mask)
    gdi32.DeleteObject(color)
    return icon


def log_error(where: str) -> None:
    """Append the current exception to ~/.skyhand/app.log (the app has no console)."""
    import traceback

    try:
        p = Path.home() / ".skyhand" / "app.log"
        p.parent.mkdir(exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {where}\n{traceback.format_exc()}\n")
    except OSError:
        pass


# --------------------------------------------------------------- the card
UI_FONT = "Segoe UI Variable Text"  # what text asks for; drawn in the bundled Geist when it is there
FONT_DIR = Path(__file__).with_name("web") / "fonts"
_fonts: list = []


def bundled_fonts():
    """The app's own faces (web/fonts, OFL), loaded once into a private collection; None when missing."""
    if not _fonts:
        col = P()
        ok = gdiplus.GdipNewPrivateFontCollection(ctypes.byref(col)) == 0
        if ok:
            ok = sum(gdiplus.GdipPrivateAddFontFile(col, str(f)) == 0 for f in sorted(FONT_DIR.glob("Geist-*.ttf"))) > 0
        _fonts.append(col if ok else None)
    return _fonts[0]


class Canvas:
    """A GDI+ graphics on a premultiplied-alpha bitmap, for UpdateLayeredWindow."""

    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = P()
        self.dc = gdi32.CreateCompatibleDC(None)
        self.bmp = gdi32.CreateDIBSection(self.dc, ctypes.byref(bmi), 0, ctypes.byref(self.bits), None, 0)
        self.old = gdi32.SelectObject(self.dc, self.bmp)
        self.img = P()
        gdiplus.GdipCreateBitmapFromScan0(w, h, w * 4, 0xE200B, self.bits, ctypes.byref(self.img))  # 32bppPARGB
        self.g = P()
        gdiplus.GdipGetImageGraphicsContext(self.img, ctypes.byref(self.g))
        gdiplus.GdipSetSmoothingMode(self.g, 4)  # AntiAlias
        gdiplus.GdipSetTextRenderingHint(self.g, 4)  # AntiAlias (ClearType needs an opaque target)
        gdiplus.GdipGraphicsClear(self.g, 0)

    def close(self) -> None:
        gdiplus.GdipDeleteGraphics(self.g)
        gdiplus.GdipDisposeImage(self.img)
        gdi32.SelectObject(self.dc, self.old)
        gdi32.DeleteObject(self.bmp)
        gdi32.DeleteDC(self.dc)

    def rounded(self, x, y, w, h, r, fill=None, stroke=None, width=1.0):
        path = P()
        gdiplus.GdipCreatePath(0, ctypes.byref(path))
        d = r * 2
        gdiplus.GdipAddPathArc(path, x, y, d, d, 180, 90)
        gdiplus.GdipAddPathArc(path, x + w - d, y, d, d, 270, 90)
        gdiplus.GdipAddPathArc(path, x + w - d, y + h - d, d, d, 0, 90)
        gdiplus.GdipAddPathArc(path, x, y + h - d, d, d, 90, 90)
        gdiplus.GdipClosePathFigure(path)
        if fill is not None:
            b = self._brush(fill)
            gdiplus.GdipFillPath(self.g, b, path)
            gdiplus.GdipDeleteBrush(b)
        if stroke is not None:
            pen = P()
            gdiplus.GdipCreatePen1(stroke, width, 2, ctypes.byref(pen))
            gdiplus.GdipDrawPath(self.g, pen, path)
            gdiplus.GdipDeletePen(pen)
        gdiplus.GdipDeletePath(path)

    def _brush(self, fill):
        b = P()
        if isinstance(fill, tuple):  # gradient (argb1, argb2, x0, y0, x1, y1)
            c1, c2, x0, y0, x1, y1 = fill
            p0 = (ctypes.c_float * 2)(x0, y0)
            p1 = (ctypes.c_float * 2)(x1, y1)
            gdiplus.GdipCreateLineBrush(p0, p1, c1, c2, 0, ctypes.byref(b))
        else:
            gdiplus.GdipCreateSolidFill(fill, ctypes.byref(b))
        return b

    def circle(self, cx, cy, r, fill):
        b = self._brush(fill)
        gdiplus.GdipFillEllipse(self.g, b, cx - r, cy - r, r * 2, r * 2)
        gdiplus.GdipDeleteBrush(b)

    def arc(self, cx, cy, r, start, sweep, color, width):
        pen = P()
        gdiplus.GdipCreatePen1(color, width, 2, ctypes.byref(pen))
        gdiplus.GdipSetPenStartCap(pen, 2)
        gdiplus.GdipSetPenEndCap(pen, 2)
        gdiplus.GdipDrawArc(self.g, pen, cx - r, cy - r, r * 2, r * 2, start, sweep)
        gdiplus.GdipDeletePen(pen)

    def line(self, x0, y0, x1, y1, color, width):
        pen = P()
        gdiplus.GdipCreatePen1(color, width, 2, ctypes.byref(pen))
        gdiplus.GdipSetPenStartCap(pen, 2)
        gdiplus.GdipSetPenEndCap(pen, 2)
        gdiplus.GdipDrawLine(self.g, pen, x0, y0, x1, y1)
        gdiplus.GdipDeletePen(pen)

    def polygon(self, pts, fill=None, stroke=None, width=1.0):
        arr = (ctypes.c_float * (len(pts) * 2))(*[v for p in pts for v in p])
        path = P()
        gdiplus.GdipCreatePath(0, ctypes.byref(path))
        gdiplus.GdipAddPathPolygon(path, arr, len(pts))
        if fill is not None:
            b = self._brush(fill)
            gdiplus.GdipFillPath(self.g, b, path)
            gdiplus.GdipDeleteBrush(b)
        if stroke is not None:
            pen = P()
            gdiplus.GdipCreatePen1(stroke, width, 2, ctypes.byref(pen))
            gdiplus.GdipSetPenLineJoin(pen, 2)  # round
            gdiplus.GdipDrawPath(self.g, pen, path)
            gdiplus.GdipDeletePen(pen)
        gdiplus.GdipDeletePath(path)

    @staticmethod
    def _font(size, bold, family):
        """(family, font) for text: the bundled face when there is one (Geist; its SemiBold for bold), else the
        system's; both to be freed by the caller."""
        fam, style = P(), 1 if bold else 0
        private = bundled_fonts()
        names = ([("Geist SemiBold", 0), ("Geist", style)] if bold else [("Geist", 0)]) if family == UI_FONT else []
        for name, st in names + [(family, style), ("Segoe UI", style)]:
            for col in ((private,) if private and name.startswith("Geist") else ()) + (None,):
                if gdiplus.GdipCreateFontFamilyFromName(name, col, ctypes.byref(fam)) == 0:
                    font = P()
                    gdiplus.GdipCreateFont(fam, size, st, 2, ctypes.byref(font))  # UnitPixel
                    return fam, font
        return fam, None

    def measure(self, s, size, bold=False, family="Segoe UI Variable Text") -> float:
        fam, font = self._font(size, bold, family)
        fmt = P()
        gdiplus.GdipCreateStringFormat(0x1000, 0, ctypes.byref(fmt))
        box = RECTF()
        gdiplus.GdipMeasureString(self.g, s, -1, font, ctypes.byref(RECTF(0, 0, 4000, 200)), fmt, ctypes.byref(box), None, None)
        gdiplus.GdipDeleteStringFormat(fmt)
        gdiplus.GdipDeleteFont(font)
        gdiplus.GdipDeleteFontFamily(fam)
        return box.Width

    def text(self, s, x, y, w, h, size, color, bold=False, align=0, family="Segoe UI Variable Text", valign=1,
             trim=3):
        fam, font = self._font(size, bold, family)
        fmt = P()
        gdiplus.GdipCreateStringFormat(0x1000, 0, ctypes.byref(fmt))  # NoWrap
        gdiplus.GdipSetStringFormatTrimming(fmt, trim)  # 3: EllipsisCharacter
        gdiplus.GdipSetStringFormatAlign(fmt, align)
        gdiplus.GdipSetStringFormatLineAlign(fmt, valign)
        b = self._brush(color)
        rect = RECTF(x, y, w, h)
        gdiplus.GdipDrawString(self.g, s, -1, font, ctypes.byref(rect), fmt, b)
        gdiplus.GdipDeleteBrush(b)
        gdiplus.GdipDeleteStringFormat(fmt)
        gdiplus.GdipDeleteFont(font)
        gdiplus.GdipDeleteFontFamily(fam)

    def image(self, img, x, y, w, h) -> None:
        gdiplus.GdipSetInterpolationMode(self.g, 7)  # HighQualityBicubic
        gdiplus.GdipDrawImageRect(self.g, img, x, y, w, h)


ORB_FILE = Path(__file__).with_name("web") / "orb-clear.png"  # the logo, cropped round (brand/icon-1024.png)


class Orb:
    """The voice widget at the top centre: the logo glowing in orange, rings
    that ripple with your voice, and a pill with one line of status and Stop.
    Click the logo to open the Skyhand window; click the pill to type a request
    (Enter sends, Escape cancels); Stop ends the task or listening. Right-click
    also opens the window."""

    W = 440

    def __init__(self, shell: "Shell"):
        self.shell = shell
        self.s = max(1.0, user32.GetDpiForSystem() / 96)
        self.hwnd = None
        self.visible = False
        self.open = False  # the widget was opened (shortcut, hotkey): it stays while listening
        self.snap: dict = {}
        self.view: dict | None = None
        self.buttons: dict[str, tuple[float, float, float, float]] = {}
        self.hover = ""
        self.logo = None
        self.ended_at: float | None = None
        self._ended_id = None
        self.quiet_since = time.monotonic()
        self._heard = None
        self.opened_at: float | None = None
        self._active = False  # listening for requests (not only for "Hey Sky")
        self.pos = None  # top-left on screen, device pixels
        # Typing instead of talking: click the pill, type, Enter. The widget takes the
        # keyboard only while you type, then hands it back to the app you were in.
        self.typing = False
        from .textedit import LineEdit

        self.edit = LineEdit()  # what you type: caret, selection, undo, like any text box
        self._scroll = 0  # first character shown when the text is wider than the pill
        self._xs: tuple = ((), [])  # (key, caret x of each shown character), for clicks
        self._text_box = (0.0, 0.0)  # where the text starts and how wide it may be
        self._typed_at = 0.0  # the caret stays solid while you type, then blinks
        self._dragging = False
        self._prev_fg = None
        self._ignore_deactivate_until = 0.0
        # Motion: the pill widens and narrows, fades in and out, and follows your voice without jumps.
        self.pill_w = self.level = self.alpha = self.ring = 0.0
        self.layers: dict = {}
        self.leaving = False
        self.settled = True
        self.home = None  # where it belongs; `pos` is where it is, sliding there when they differ
        self.contested = 0  # checks in a row that the same always-on-top window lay over it
        self.avoid = None  # that window's place, once the pill has moved beside it
        self._drawn_at = 0.0

    @property
    def draft(self) -> str:
        return self.edit.text

    def create(self, hinst, proc) -> None:
        cls = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0x0008, proc, 0, 0, hinst, None,
                          user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW)), None, None, "SkyhandOrb", None)
        user32.RegisterClassExW(ctypes.byref(cls))
        self.hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE,
                                           "SkyhandOrb", "Skyhand", WS_POPUP, 0, 0, 10, 10, None, None, hinst, None)
        if os.environ.get("SKYHAND_CARD_IN_CAPTURE") != "1":
            user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)  # Skyhand must not see itself
        if ORB_FILE.is_file():
            img = P()
            if gdiplus.GdipLoadImageFromFile(str(ORB_FILE), ctypes.byref(img)) == 0:
                self.logo = img

    # ----------------------------------------------------------- state
    def update(self, snap: dict) -> None:
        from .orb import orb_view

        self.snap = snap
        if self.open:
            snap = {**snap, "pill_open": True}  # this news may have been sent a moment before it opened
        t, v = snap.get("task") or {}, snap.get("voice") or {}
        if t.get("endedAt") and self._ended_id != t.get("id"):
            self._ended_id = t.get("id")
            self.ended_at = time.monotonic()
        heard = (v.get("text"), v.get("final"), t.get("id"), t.get("status"), bool(v.get("listening")))
        if heard != self._heard:
            self._heard = heard
            self.quiet_since = time.monotonic()
        active = bool(v.get("listening")) and not v.get("waiting")
        if active and not self._active:
            self.open = True  # however listening started ("Hey Sky", hotkey, tray), the widget shows it
        self._active = active
        if v.get("listening") or v.get("error"):
            self.opened_at = None  # started (or failed): no more "Getting ready"
        self.view = orb_view(snap, time.monotonic(), self.ended_at, self.opened_at) if self.open else None
        if self.typing:
            self.view = {"mode": "typing", "text": self.draft, "stop": "send"}
        if self.view is None:
            self.hide()
        else:
            self.leaving = False
            if not self.visible:
                self.draw()  # from then on the next frame shows every change

    def tick(self, now: float | None = None) -> None:
        """One frame."""
        from .orb import idle_too_long

        if self.leaving or not self.open:
            return self.fade_out()
        if not self.typing and idle_too_long(self.snap, self.quiet_since, time.monotonic()):
            self.close()
            return
        self.update(self.snap)
        if self.visible and not self.leaving:
            self.draw()

    def due(self, now: float) -> bool:
        """Every frame while something moves; every other one while it only breathes."""
        busy = self.leaving or not self.settled or self.level > 0.12 or (self.view or {}).get("mode") == "working"
        return self.visible and now - self._drawn_at >= (0.012 if busy else 0.028)

    def show(self) -> None:
        """Open the widget and start listening (the app shortcut, a second start)."""
        self.open = True
        self.quiet_since = self.opened_at = time.monotonic()
        self.shell.call_app(lambda app: app.voice_start())
        self.update(self.snap)  # on screen now, not when the microphone is ready

    def close(self) -> None:
        """Hide the widget and stop listening until the user opens the pill again."""
        self.open = False
        self.opened_at = None
        self.shell.call_app(lambda app: asyncio.ensure_future(app.pill_dormant()))
        self.hide()

    def hide(self) -> None:
        if self.visible:
            self.leaving = True  # the next frames fade it out

    def fade_out(self) -> None:
        if not self.visible:
            return
        now = time.monotonic()
        self.alpha -= min(0.05, now - self._drawn_at) / 0.12
        self._drawn_at = now
        if self.alpha > 0:
            blend = BLENDFUNCTION(0, 0, round(255 * self.alpha), AC_SRC_ALPHA)
            fast32.UpdateLayeredWindow(self.hwnd, None, None, None, None, None, 0, ctypes.byref(blend), ULW_ALPHA)
            return
        user32.ShowWindow(self.hwnd, SW_HIDE)
        user32.KillTimer(self.hwnd, 1)
        self.visible = self.leaving = False
        self.avoid, self.contested = None, 0  # next time: top centre again
        self.alpha = self.pill_w = 0.0

    # ----------------------------------------------------------- drawing
    def _layer(self, c: Canvas, key, w: int, h: int, x: float, y: float, paint) -> None:
        """Draw something soft (many faint shapes) once, then reuse its picture in the next frames."""
        pic = self.layers.pop(key, None)
        if pic is None:
            pic = Canvas(w, h)
            paint(pic)
            while len(self.layers) >= 40:
                self.layers.pop(next(iter(self.layers))).close()  # the one unused for longest
        self.layers[key] = pic
        gdiplus.GdipSetInterpolationMode(c.g, 5)  # NearestNeighbor: pixel for pixel
        gdiplus.GdipDrawImageRect(c.g, pic.img, round(x), round(y), w, h)

    def _slide(self, dt: float) -> None:
        if not self.pos or not self.home or self.pos == self.home:
            return
        k = 1 - math.exp(-dt / 0.07)
        x, y = (p + (h - p) * k for p, h in zip(self.pos, self.home))
        self.pos = self.home if math.dist((x, y), self.home) < 1 else (x, y)

    def place(self, area, over) -> None:
        """Top centre of the screen; beside another always-on-top window that keeps claiming that spot."""
        al, at, ar, ab = area
        w, h = round(self.W * self.s), round(138 * self.s)
        centre = (al + (ar - al - w) // 2, at + round(6 * self.s))
        self.contested = self.contested + 1 if over else max(0, self.contested - 1)
        if over and self.contested >= 3 and self.avoid is None:
            self.avoid = over  # raising it again and again would only flicker
        self.home = (self.avoid and beside(area, (w, h), self.avoid, 6 * self.s)) or centre
        if self.pos is None:
            self.pos = self.home

    def _ease_width(self, want: float, dt: float) -> float:
        self.pill_w = self.pill_w or want
        self.pill_w += (want - self.pill_w) * (1 - math.exp(-dt / 0.05))
        if abs(want - self.pill_w) < 0.6:
            self.pill_w = want
        self.settled = self.pill_w == want and self.alpha >= 1 and self.pos == (self.home or self.pos)
        return self.pill_w

    def draw(self) -> None:
        view, s = self.view, self.s
        v = self.snap.get("voice") or {}
        now = time.monotonic()
        dt = min(0.05, now - self._drawn_at)
        self._drawn_at = now
        self.alpha = min(1.0, self.alpha + dt / 0.14)
        W = round(self.W * s)
        R = 17 * s  # the logo
        cx, cy = W / 2, R + 24 * s  # room above for the waves
        pill_h = 30 * s
        pill_y = cy + R + 11 * s
        H = round(pill_y + pill_h + 6 * s)
        c = Canvas(W, H)
        try:
            mode = view["mode"]
            loud = float(v.get("level") or 0.0) if mode == "listening" else 0.0
            self.level += (loud - self.level) * (1 - math.exp(-dt / (0.05 if loud > self.level else 0.16)))
            level = self.level
            self._slide(dt)
            self.ring = (self.ring + dt * ({"listening": 0.45 + 0.6 * level, "working": 0.7}.get(mode, 0.32))) % 1.0
            self._draw_waves(c, mode, cx, cy, R, level, now)
            # the logo itself breathes a little, more with your voice
            k = 1 + 0.025 * math.sin(now * 2.4) + 0.06 * level
            if self.logo:
                c.image(self.logo, cx - R * k, cy - R * k, 2 * R * k, 2 * R * k)
            else:
                c.circle(cx, cy, R, argb(ACCENT))
            self.buttons = {"orb": (cx - R - 6 * s, cy - R - 6 * s, 2 * R + 12 * s, 2 * R + 12 * s)}

            if mode == "typing":
                self._draw_typing(c, cx, pill_y, pill_h, W, now)
                self._present(c, W, H)
                return
            # the pill: dark glass; the app button, a live mark, one line, and Stop
            text = view["text"]
            size = 12.5 * s
            strong = text in {"Listening", "Needs your OK", "Done", "Stopped"}
            tw = min(c.measure(text, size, bold=strong), W - 110 * s)
            btn = 22 * s
            mark = 16 * s  # room for the live mark
            lead = 4 * s + btn + 6 * s  # the app button, then a gap
            pw = self._ease_width(max(150 * s, lead + mark + 7 * s + tw + 10 * s + btn + 4 * s), dt)
            px = cx - pw / 2
            self._glass(c, px, pill_y, pw, pill_h)
            self._draw_menu(c, px + 4 * s, pill_y + (pill_h - btn) / 2, btn)
            self._draw_mark(c, mode, px + lead, pill_y + pill_h / 2, mark, level, now)
            ink = {"failed": "ff8a7a", "error": "ff8a7a"}.get(mode, "efe9dd")
            tx = px + lead + mark + 7 * s
            c.text(text, tx, pill_y - 0.5 * s, pw - (tx - px) - btn - 10 * s, pill_h, size, argb(ink),
                   bold=strong, trim=3 if self.settled else 0)
            bx, by = px + pw - btn - 4 * s, pill_y + (pill_h - btn) / 2
            hov = self.hover == "stop"
            # Stop: a paper button with an ink square; on hover it warms to orange and the square rounds
            c.circle(bx + btn / 2, by + btn / 2, btn / 2 + (0.8 * s if hov else 0), argb("ff5a14" if hov else "efe9dd"))
            q = (6.5 if hov else 7.5) * s
            c.rounded(bx + btn / 2 - q / 2, by + btn / 2 - q / 2, q, q, (2.3 if hov else 1.6) * s, fill=argb("15120e"))
            self.buttons["stop"] = (bx, by, btn, btn)
            self.buttons["menu"] = (px + 4 * s, pill_y + (pill_h - btn) / 2, btn, btn)
            self.buttons["pill"] = (px + lead, pill_y, pw - lead - btn - 6 * s, pill_h)
            self._present(c, W, H)
        finally:
            c.close()

    def _draw_waves(self, c: Canvas, mode: str, cx: float, cy: float, R: float, level: float, now: float) -> None:
        """Rings that leave the logo like ripples, each a softly wobbling circle: calm while it waits, wider
        and quicker with your voice, a turning arc while it works, red when something failed."""
        s = self.s
        if mode in {"failed", "error"}:
            self._wobble(c, cx, cy, R + 4 * s, 0.6 * s, now, argb("ff5a4a", 190), 1.6 * s)
            return
        reach = (14 + 10 * level) * s
        for i in range(3):
            ph = (self.ring + i / 3) % 1.0
            r = R + 2 * s + ph * reach
            fade = (1 - ph) ** 1.6 * (0.55 + 0.45 * min(1.0, level * 2 + (0.4 if mode == "listening" else 0.15)))
            amp = (0.5 + 2.2 * level) * s * (0.4 + ph)
            self._wobble(c, cx, cy, r, amp, now * 1.7 + i * 2.1, argb("ff9a4d", round(210 * fade)), (1.5 - 0.6 * ph) * s)
        if mode == "working":
            c.arc(cx, cy, R + 4 * s, (now * 300) % 360, 100, argb("ff5a14", 230), 2 * s)

    def _wobble(self, c: Canvas, cx: float, cy: float, r: float, amp: float, t: float, color: int, width: float) -> None:
        """A closed ring whose radius waves gently around it."""
        pts = []
        for j in range(64):
            th = j / 64 * math.tau
            rr = r + amp * (math.sin(3 * th + t) * 0.6 + math.sin(5 * th - t * 1.3) * 0.4)
            pts.append((cx + rr * math.cos(th), cy + rr * math.sin(th)))
        c.polygon(pts, stroke=color, width=width)

    def _glass(self, c: Canvas, x: float, y: float, w: float, h: float) -> None:
        """The pill's body: warm ink glass with a lit top edge and a hairline; no shadow under it."""
        s = self.s
        c.rounded(x, y, w, h, h / 2, fill=(argb("2a251f", 240), argb("15120e", 246), 0, y, 0, y + h),
                  stroke=argb("efe9dd", 30), width=1 * s)
        c.rounded(x + h / 2, y + 0.8 * s, w - h, 1 * s, 0.5 * s, fill=argb("ffffff", 22))

    def _draw_menu(self, c: Canvas, x: float, y: float, d: float) -> None:
        """The app button: four dots in a square, lit on hover. It opens the Skyhand window."""
        s = self.s
        hov = self.hover == "menu"
        c.circle(x + d / 2, y + d / 2, d / 2, argb("efe9dd", 34 if hov else 14))
        g, r = 3.4 * s, 1.35 * s
        for dx in (-1, 1):
            for dy in (-1, 1):
                c.circle(x + d / 2 + dx * g / 2 * 1.1, y + d / 2 + dy * g / 2 * 1.1, r, argb("ff5a14" if hov else "efe9dd", 255 if hov else 200))

    def _draw_mark(self, c: Canvas, mode: str, x: float, cy: float, w: float, level: float, now: float) -> None:
        """The live mark at the pill's left: voice bars while listening, a turning arc while working, a check
        once done, a cross on failure, a soft dot otherwise."""
        s = self.s
        if mode == "listening":
            bars, gap = 4, 2.2 * s
            bw = (w - gap * (bars - 1)) / bars
            for i in range(bars):
                shape = (0.6, 1.0, 0.85, 0.55)[i]
                idle = 0.22 + 0.1 * math.sin(now * 3.1 + i * 0.9)
                h = (4 + 10 * shape * max(idle, min(1.0, level * 1.6 * (0.75 + 0.25 * math.sin(now * 9 + i * 1.7))))) * s
                c.rounded(x + i * (bw + gap), cy - h / 2, bw, h, bw / 2, fill=argb("ff5a14", 255 if level > 0.05 else 200))
        elif mode == "working":
            r = 6 * s
            c.arc(x + w / 2, cy, r, 0, 360, argb("efe9dd", 36), 2 * s)
            c.arc(x + w / 2, cy, r, (now * 300) % 360, 110, argb("ff5a14"), 2 * s)
        elif mode == "done":
            mx = x + w / 2
            c.circle(mx, cy, 7.5 * s, argb("2f9e5b"))
            c.line(mx - 3.3 * s, cy + 0.2 * s, mx - 1 * s, cy + 2.5 * s, argb("ffffff"), 1.6 * s)
            c.line(mx - 1 * s, cy + 2.5 * s, mx + 3.5 * s, cy - 2.5 * s, argb("ffffff"), 1.6 * s)
        elif mode in {"failed", "error"}:
            mx, a = x + w / 2, 2.8 * s
            c.circle(mx, cy, 7.5 * s, argb("d64533"))
            c.line(mx - a, cy - a, mx + a, cy + a, argb("ffffff"), 1.8 * s)
            c.line(mx + a, cy - a, mx - a, cy + a, argb("ffffff"), 1.8 * s)
        else:
            c.circle(x + w / 2, cy, 3.5 * s, argb("ff5a14", round(150 + 100 * (0.5 + 0.5 * math.sin(now * 3)))))

    def _present(self, c: Canvas, W: int, H: int) -> None:
        if self.pos is None:
            wa = work_area()
            self.place((wa.left, wa.top, wa.right, wa.bottom), None)
        pt = POINT(round(self.pos[0]), round(self.pos[1]))
        size, src = SIZE(W, H), POINT(0, 0)
        blend = BLENDFUNCTION(0, 0, round(255 * self.alpha), AC_SRC_ALPHA)
        fast32.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(pt), ctypes.byref(size), c.dc, ctypes.byref(src), 0,
                                   ctypes.byref(blend), ULW_ALPHA)
        if not self.visible:
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            user32.SetTimer(self.hwnd, 1, 100, None)  # only for when a menu holds the frames: see Shell._frames
            self.visible = True

    def _draw_typing(self, c: Canvas, cx: float, pill_y: float, pill_h: float, W: int, now: float) -> None:
        s = self.s
        size = 12.5 * s
        btn = 22 * s
        pw = self._ease_width(min(W - 40 * s, 340 * s), 1 / 60)
        px = cx - pw / 2
        self._glass(c, px, pill_y, pw, pill_h)
        c.rounded(px, pill_y, pw, pill_h, pill_h / 2, stroke=argb("ff5a14", 150), width=1.2 * s)
        room = pw - 14 * s - btn - 14 * s
        tx = px + 14 * s
        e = self.edit
        t = e.text
        bar = c.measure("|", size)

        def width(i: int, j: int) -> float:  # spaces kept (GDI+ drops trailing ones), padding cancelled
            return c.measure(t[i:j].replace(" ", "\u00a0") + "|", size) - bar if j > i else 0.0

        # scroll so the caret stays in view, the way a text field does
        self._scroll = min(self._scroll, e.caret)
        while self._scroll < e.caret and width(self._scroll, e.caret) > room:
            self._scroll += 1
        while self._scroll > 0 and width(self._scroll - 1, len(t)) <= room:
            self._scroll -= 1  # room freed (text deleted): show more of the start again
        key = (t, self._scroll, round(size, 2))
        if self._xs[0] != key:
            xs, i = [], self._scroll
            while i <= len(t):
                x = width(self._scroll, i)
                xs.append(x)
                if x > room:
                    break
                i += 1
            self._xs = (key, xs)
        xs = self._xs[1]
        pad = size / 6  # GDI+ starts a line this far in
        self._text_box = (tx + pad, room)

        def at(i: int) -> float:
            k = i - self._scroll
            return tx + pad + (xs[k] if 0 <= k < len(xs) else (room if k > 0 else 0))

        sel = e.selection()
        if sel:
            x1, x2 = max(tx, at(sel[0])), min(tx + room, at(sel[1]))
            if x2 > x1:
                c.rounded(x1, pill_y + 7 * s, x2 - x1, pill_h - 14 * s, 2.5 * s, fill=argb("ff5a14", 95))
        if t:
            c.text(t[self._scroll:], tx, pill_y, room, pill_h, size, argb("efe9dd"), trim=0)
        else:
            c.text("Type what Skyhand should do", tx, pill_y, room, pill_h, size, argb("efe9dd", 110))
        if not sel and (now - self._typed_at < 0.6 or int(now * 1.8) % 2 == 0):  # the caret
            x = at(e.caret)
            c.line(x, pill_y + 8 * s, x, pill_y + pill_h - 8 * s, argb("ff5a14"), 1.5 * s)
        bx, by = px + pw - btn - 4 * s, pill_y + (pill_h - btn) / 2
        ready = bool(self.draft.strip())
        c.circle(bx + btn / 2, by + btn / 2, btn / 2, argb("ff5a14" if ready else "3a342c"))
        mx, my, a = bx + btn / 2, by + btn / 2, 4.6 * s  # an up arrow
        tip = argb("ffffff" if ready else "8a8274")
        c.line(mx, my + a, mx, my - a, tip, 1.8 * s)
        c.line(mx - a * 0.8, my - a * 0.2, mx, my - a, tip, 1.8 * s)
        c.line(mx + a * 0.8, my - a * 0.2, mx, my - a, tip, 1.8 * s)
        self.buttons["stop"] = (bx, by, btn, btn)
        self.buttons["pill"] = (px, pill_y, pw - btn - 8 * s, pill_h)

    # ----------------------------------------------------------- typing
    def start_typing(self) -> None:
        """The pill becomes a text box. The microphone pauses so the two can't both start a task."""
        if self.typing:
            self.shell._focus(self.hwnd)
            user32.SetFocus(self.hwnd)
            return
        self._prev_fg = user32.GetForegroundWindow()
        self.typing = True
        self.open = True
        self._ignore_deactivate_until = time.monotonic() + 0.4
        # Typing mutes the mic via app._voice_muted(); don't drop to "Hey Sky" wait (that hid the pill).
        ex = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, ex & ~WS_EX_NOACTIVATE)
        self.update(self.snap)
        self.shell._focus(self.hwnd)
        user32.SetFocus(self.hwnd)

    def stop_typing(self, give_back: bool = True) -> None:
        if not self.typing:
            return
        self.typing = False
        ex = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE)
        prev, self._prev_fg = self._prev_fg, None
        if give_back and prev and user32.IsWindow(prev) and prev != self.hwnd:
            self.shell._focus(prev)  # the task acts on the app you were in, not on Skyhand
        self.update(self.snap)

    def send(self) -> None:
        text = " ".join(self.draft.split())
        if not text:
            return
        self.edit.clear()
        self._scroll = 0
        self.stop_typing()
        self.quiet_since = time.monotonic()
        def go(app):
            app.submit_request(text, from_typing=True)
            if app.prefs.get("listen_until_stop", True):
                app.voice_start(direct=True)

        self.shell.call_app(go)

    def key(self, ch: int) -> None:
        """A typed character (WM_CHAR), Ctrl shortcuts included, as in any text box."""
        e = self.edit
        if ch == 13:
            return self.send()
        if ch == 27:
            if e.selection():
                e.anchor = None
            else:
                self.stop_typing()
        elif ch == 8:
            e.backspace()
        elif ch == 127:  # Ctrl+Backspace: the word before
            e.backspace(word=True)
        elif ch == 1:  # Ctrl+A
            e.select_all()
        elif ch == 3:  # Ctrl+C
            if e.selected():
                _set_clipboard(e.selected(), self.hwnd)
        elif ch == 24:  # Ctrl+X
            got = e.cut()
            if got:
                _set_clipboard(got, self.hwnd)
        elif ch == 22:  # Ctrl+V
            e.insert(_clipboard_text())
        elif ch == 26:  # Ctrl+Z
            e.undo()
        elif ch == 25:  # Ctrl+Y
            e.redo()
        elif ch >= 32:
            e.insert(chr(ch))
        self._typed_at = time.monotonic()
        if self.typing:
            self.update(self.snap)

    def nav(self, vk: int) -> bool:
        """Arrows, Home, End and Delete (WM_KEYDOWN); Shift selects, Ctrl goes by words."""
        shift = user32.GetKeyState(VK_SHIFT) < 0
        ctrl = user32.GetKeyState(VK_CONTROL) < 0
        e = self.edit
        if vk == VK_LEFT:
            e.left(word=ctrl, select=shift)
        elif vk == VK_RIGHT:
            e.right(word=ctrl, select=shift)
        elif vk == VK_HOME:
            e.home(select=shift)
        elif vk == VK_END:
            e.end(select=shift)
        elif vk == VK_DELETE:
            e.delete(word=ctrl)
        else:
            return False
        self._typed_at = time.monotonic()
        self.update(self.snap)
        return True

    def char_at(self, x: float) -> int:
        """The caret place nearest a click at x (from the last frame's character positions)."""
        x0, room = self._text_box
        xs = self._xs[1]
        if not xs:
            return len(self.edit.text)
        rel = max(0.0, min(room, x - x0))
        best = min(range(len(xs)), key=lambda k: abs(xs[k] - rel))
        return min(len(self.edit.text), self._scroll + best)

    def press(self, x: int, y: int, double: bool = False) -> None:
        """Mouse down on the text: place the caret (Shift extends) and start a drag; double-click: the word."""
        if double:
            self.edit.select_word(self.char_at(x))
        else:
            self.edit.place(self.char_at(x), select=user32.GetKeyState(VK_SHIFT) < 0)
            self._dragging = True
        self._typed_at = time.monotonic()
        self.update(self.snap)

    def drag(self, x: int) -> None:
        if self._dragging and self.typing:
            self.edit.place(self.char_at(x), select=True)
            self.update(self.snap)

    # ----------------------------------------------------------- input
    def hit(self, x: int, y: int) -> str:
        for name in ("stop", "menu", "orb", "pill"):
            bx, by, bw, bh = self.buttons.get(name, (0, 0, 0, 0))
            if bx <= x <= bx + bw and by <= y <= by + bh:
                return name
        return ""

    def click(self, x: int, y: int) -> None:
        name = self.hit(x, y)
        stop = (self.view or {}).get("stop")
        if self.typing and name == "stop":
            return self.send()
        if name in {"orb", "menu"}:
            # The logo and the app button open the full Skyhand window (history, settings, the whole task).
            # Listening keeps going; Stop on the pill ends it.
            self.stop_typing(give_back=False)
            self.shell.show_window()
            return
        if name == "stop" and stop == "task":
            self.shell.call_app(lambda app: app.stop_task("stopped from the voice widget"))
        elif name == "stop":
            if self.ended_at is not None and time.monotonic() - self.ended_at < 0.6:
                return  # meant for the task, which ended just under the mouse: the pill stays
            self.close()
        elif name == "pill":
            self.start_typing()


def _set_clipboard(text: str, hwnd=None) -> bool:
    """Put text on the clipboard (Ctrl+C / Ctrl+X in the pill)."""
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    h = kernel32.GlobalAlloc(0x0002, size)  # GMEM_MOVEABLE
    if not h:
        return False
    p = kernel32.GlobalLock(h)
    if not p:
        kernel32.GlobalFree(h)
        return False
    ctypes.memmove(p, data, size)
    kernel32.GlobalUnlock(h)
    if not user32.OpenClipboard(hwnd):
        kernel32.GlobalFree(h)
        return False
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(13, h):  # CF_UNICODETEXT; the clipboard owns it from here
            kernel32.GlobalFree(h)
            return False
        return True
    finally:
        user32.CloseClipboard()


def _clipboard_text() -> str:
    if not user32.OpenClipboard(None):
        return ""
    try:
        h = user32.GetClipboardData(13)  # CF_UNICODETEXT
        p = kernel32.GlobalLock(h) if h else None
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)[:2000]
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


class Card:
    """The progress card. Lives on the UI thread; state arrives via `update`."""

    W = 320

    def __init__(self, shell: "Shell"):
        self.shell = shell
        self.s = max(1.0, user32.GetDpiForSystem() / 96)
        self.state: dict | None = None
        self.hwnd = None
        self.buttons: dict[str, tuple[float, float, float, float]] = {}
        self.visible = False
        self.ended_at = 0.0
        self._ended_id = None
        self.hover = ""
        self.voice: dict | None = None  # while listening with no task on screen

    def create(self, hinst, proc) -> None:
        cls = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0x0008, proc, 0, 0, hinst, None,
                          user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW)), None, None, "SkyhandCard", None)
        user32.RegisterClassExW(ctypes.byref(cls))
        self.hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE,
                                           "SkyhandCard", "Skyhand", WS_POPUP, 0, 0, 10, 10, None, None, hinst, None)
        # Never in a screenshot: Skyhand looks at the screen, and must not see itself.
        # (SKYHAND_CARD_IN_CAPTURE=1 shows it to screen recorders, for demos and docs.)
        if os.environ.get("SKYHAND_CARD_IN_CAPTURE") != "1":
            user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)

    def contains_cursor(self) -> bool:
        if not self.visible:
            return False
        pt, r = POINT(), RECT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.GetWindowRect(self.hwnd, ctypes.byref(r))
        return r.left <= pt.x < r.right and r.top <= pt.y < r.bottom

    def update(self, snapshot: dict) -> None:
        t = snapshot.get("task")
        self.voice = None  # listening is shown by the voice widget (Orb)
        prefs = snapshot.get("prefs") or {}
        pill_open = bool(snapshot.get("pill_open", True))
        needs_ok = bool(t and t.get("confirm") and not t.get("endedAt"))
        quiet = pill_open and not prefs.get("hud_pin", False) and not needs_ok
        if not t or quiet or not prefs.get("hud", True):
            self.hide()
            self.state = None
            return
        self.state = t
        if t.get("endedAt") and self._ended_id != t.get("id"):
            self._ended_id = t.get("id")
            self.ended_at = time.monotonic()
        if not t.get("endedAt") or time.monotonic() - self.ended_at < 8:
            self.draw()

    def hide(self) -> None:
        if self.visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self.visible = False
            user32.KillTimer(self.hwnd, 1)

    def tick(self) -> None:
        if not self.state:
            return
        if self.state.get("endedAt") and time.monotonic() - self.ended_at > 8 and not self.contains_cursor():
            self.hide()
            return
        self.draw()

    # layout in device pixels
    def draw(self) -> None:
        """The card, in the window's tokens: a 320px surface (bg-1 at 92%), hairline, soft
        shadow. Header: live dot, title, elapsed. Body: the last few steps. Footer: Esc Esc
        and Stop; once finished, the result instead."""
        t, s = self.state, self.s
        confirm = t.get("confirm")
        ended = bool(t.get("endedAt"))
        status = t.get("status")
        now = time.monotonic()
        m = 40 * s  # room for the shadow (12px down, 40px blur)
        cw = self.W * s
        W = round(cw + 2 * m)
        pad = 16 * s
        head = 58 * s
        steps = [x for x in t.get("steps", []) if x.get("kind", "action") in {"action", "say"}]
        steps = steps[-(2 if confirm else 5):]
        row = 26 * s
        body = (len(steps) * row + 12 * s) if steps else 0.0
        conf_h = 132 * s if confirm else 0.0
        ok = status == "done"
        msg = (t.get("summary") if ok else (t.get("error") or t.get("summary"))) if ended else ""
        foot = (44 * s if msg else 4 * s) if ended else 52 * s
        ch = head + conf_h + body + foot
        H = round(ch + 2 * m)
        c = Canvas(W, H)
        try:
            # shadow: 0 12px 40px rgba(0,0,0,.45), in soft layers
            # (GDI+ has no blur: many faint layers make the falloff; the offset is
            # smaller than 12px because stacked layers read darker than a real blur)
            for i in range(24, 0, -1):
                g = i * 1.4 * s
                c.rounded(m - g, m - g * 0.7 + 7 * s, cw + 2 * g, ch + g * 1.4, 14 * s + g,
                          fill=argb("000000", round(((24 - i) / 24) ** 2.2 * 9)))
            c.rounded(m, m, cw, ch, 14 * s, fill=argb(SURFACE, 235), stroke=argb("ffffff", 26), width=1 * s)
            x0, y0 = m + pad, m
            # header: the live dot (or a finished badge), title, elapsed or close
            dx, dy = x0 + 6 * s, y0 + 22 * s
            if ended:
                col = {"done": OK, "stopped": MUTED}.get(status, BAD)
                c.circle(dx, dy, 10 * s, argb(col, 36))
                if status == "done":
                    c.line(dx - 4.5 * s, dy + 0.3 * s, dx - 1.3 * s, dy + 3.5 * s, argb(col), 1.9 * s)
                    c.line(dx - 1.3 * s, dy + 3.5 * s, dx + 4.8 * s, dy - 3.2 * s, argb(col), 1.9 * s)
                else:
                    c.line(dx - 3.6 * s, dy - 3.6 * s, dx + 3.6 * s, dy + 3.6 * s, argb(col), 1.9 * s)
                    c.line(dx + 3.6 * s, dy - 3.6 * s, dx - 3.6 * s, dy + 3.6 * s, argb(col), 1.9 * s)
            else:
                ph = (now / 1.6) % 1.0
                ease = 1 - (1 - ph) ** 3
                c.circle(dx, dy, (4 + 7 * ease) * s, argb(ACCENT, round(90 * (1 - ph))))
                c.circle(dx, dy, 4 * s, argb(ACCENT))
            tx = x0 + 24 * s
            right = 64 * s
            phase = t.get("phase") or ("Done" if ok else "Working")
            if not t.get("live") and not ended:
                phase = "Preview · " + phase
            c.text(phase, tx, y0 + 11 * s, cw - pad * 2 - 24 * s - right, 20 * s, 13.5 * s, argb(FG), bold=True)
            c.text(t.get("text", ""), tx, y0 + 31 * s, cw - pad * 2 - 24 * s, 18 * s, 12 * s, argb(MUTED))
            self.buttons = {}
            rx = m + cw - pad
            if ended:
                bw = 26 * s
                bx, by = rx - bw + 4 * s, y0 + 9 * s
                self.buttons["close"] = (bx, by, bw, bw)
                if self.hover == "close":
                    c.rounded(bx, by, bw, bw, 7 * s, fill=argb(SURFACE_3))
                k = 4.5 * s
                c.line(bx + bw / 2 - k, by + bw / 2 - k, bx + bw / 2 + k, by + bw / 2 + k, argb(MUTED), 1.6 * s)
                c.line(bx + bw / 2 + k, by + bw / 2 - k, bx + bw / 2 - k, by + bw / 2 + k, argb(MUTED), 1.6 * s)
            else:
                elapsed = (t.get("ms") or (time.time() * 1000 - t.get("startedAt", time.time() * 1000))) / 1000
                c.text(f"{elapsed:.1f}s", rx - right, y0 + 11 * s, right, 20 * s, 12 * s, argb(MUTED), align=2,
                       family="Cascadia Mono")
            y = y0 + head
            c.line(m + 1 * s, y, m + cw - 1 * s, y, argb("ffffff", 15), 1 * s)
            # an approval: what will happen, then Skip / Allow, with the time left
            if confirm:
                bx, by, bw, bh = x0, y + 12 * s, cw - 2 * pad, conf_h - 12 * s
                c.rounded(bx, by, bw, bh, 12 * s, fill=argb(SURFACE_2), stroke=argb("ffffff", 26), width=1 * s)
                ix, iw = bx + 14 * s, bw - 28 * s
                c.text("Allow this step?", ix, by + 10 * s, iw, 16 * s, 11.5 * s, argb(WARN), bold=True)
                c.text(confirm.get("text", ""), ix, by + 28 * s, iw, 20 * s, 13.5 * s, argb(FG), bold=True)
                c.text(confirm.get("reason", ""), ix, by + 48 * s, iw, 18 * s, 12 * s, argb(MUTED))
                left = max(0.0, 1 - (time.time() * 1000 - confirm.get("at", 0)) / (confirm.get("timeoutS", 30) * 1000))
                c.rounded(ix, by + 72 * s, iw, 2 * s, 1 * s, fill=argb("ffffff", 15))
                c.rounded(ix, by + 72 * s, iw * left, 2 * s, 1 * s, fill=argb(WARN, 220))
                ah = 30 * s
                aw, sw = 76 * s, 64 * s
                ay = by + bh - ah - 12 * s
                ax = bx + bw - 14 * s - aw
                hov_a, hov_s = self.hover == "allow", self.hover == "skip"
                c.rounded(ax, ay, aw, ah, 8 * s, fill=(argb(ACCENT_HOVER if hov_a else BTN_TOP), argb(ACCENT if hov_a else BTN_BOTTOM),
                                                       0, ay, 0, ay + ah))
                c.line(ax + 6 * s, ay + 0.8 * s, ax + aw - 6 * s, ay + 0.8 * s, argb("ffffff", 70), 1 * s)
                c.text("Allow", ax, ay, aw, ah, 12.5 * s, argb(ACCENT_INK), bold=True, align=1)
                self.buttons["allow"] = (ax, ay, aw, ah)
                kx = ax - 8 * s - sw
                c.rounded(kx, ay, sw, ah, 8 * s, fill=argb(SURFACE_3 if hov_s else SURFACE), stroke=argb("ffffff", 26), width=1 * s)
                c.text("Skip", kx, ay, sw, ah, 12.5 * s, argb(FG), bold=True, align=1)
                self.buttons["skip"] = (kx, ay, sw, ah)
                y += conf_h
            # steps: done check, live spinner, error cross; how long each took
            if steps:
                y += 6 * s
                for st in steps:
                    cy = y + row / 2
                    gx = x0 + 6 * s
                    state = st.get("status")
                    say = st.get("kind") == "say"
                    if say:
                        c.circle(gx, cy, 2.2 * s, argb(MUTED))
                    elif state == "done":
                        c.line(gx - 4 * s, cy + 0.2 * s, gx - 1.2 * s, cy + 3 * s, argb(OK), 1.8 * s)
                        c.line(gx - 1.2 * s, cy + 3 * s, gx + 4.2 * s, cy - 2.8 * s, argb(OK), 1.8 * s)
                    elif state == "error":
                        c.line(gx - 3.4 * s, cy - 3.4 * s, gx + 3.4 * s, cy + 3.4 * s, argb(BAD), 1.8 * s)
                        c.line(gx + 3.4 * s, cy - 3.4 * s, gx - 3.4 * s, cy + 3.4 * s, argb(BAD), 1.8 * s)
                    elif ended:
                        c.circle(gx, cy, 2.2 * s, argb(FAINT))
                    else:
                        c.arc(gx, cy, 5 * s, 0, 360, argb("ffffff", 30), 1.8 * s)
                        c.arc(gx, cy, 5 * s, (now * 450) % 360, 100, argb(ACCENT), 1.8 * s)
                    live = state == "running" and not ended
                    ms = st.get("ms")
                    took = "" if ms is None or live or say else (f"{ms} ms" if ms < 1000 else f"{ms / 1000:.1f} s")
                    tw = 50 * s if took else 0
                    c.text(st.get("label", ""), tx, y, cw - pad * 2 - 24 * s - tw, row, 12.5 * s,
                           argb(FG if live or say else MUTED), bold=live)
                    if took:
                        c.text(took, rx - tw, y, tw, row, 11 * s, argb(FAINT), align=2, family="Cascadia Mono")
                    y += row
                y += 6 * s
            # footer: Esc Esc and Stop while working; the result once finished
            if not ended:
                c.line(m + 1 * s, y, m + cw - 1 * s, y, argb("ffffff", 15), 1 * s)
                fy = y + 11 * s
                kx = x0
                for _ in range(2):
                    kw = 30 * s
                    c.rounded(kx, fy + 5 * s, kw, 20 * s, 6 * s, fill=argb(BAD, 36), stroke=argb(BAD, 76), width=1 * s)
                    c.text("Esc", kx, fy + 5 * s, kw, 20 * s, 10.5 * s, argb(BAD), align=1, family="Cascadia Mono")
                    kx += kw + 4 * s
                c.text("to stop", kx + 4 * s, fy, 80 * s, 30 * s, 12 * s, argb(FAINT))
                bw, bh = 76 * s, 30 * s
                bx = rx - bw
                hov = self.hover == "stop"
                c.rounded(bx, fy, bw, bh, 8 * s, fill=argb(BAD, 56 if hov else 36), stroke=argb(BAD, 76), width=1 * s)
                q = 8 * s
                c.rounded(bx + 18 * s, fy + bh / 2 - q / 2, q, q, 1.5 * s, fill=argb(BAD))
                c.text("Stop", bx + 30 * s, fy, bw - 36 * s, bh, 12.5 * s, argb(BAD), bold=True)
                self.buttons["stop"] = (bx, fy, bw, bh)
            elif msg:
                tone = OK if ok else (MUTED if status == "stopped" else BAD)
                c.rounded(x0, y + 4 * s, cw - 2 * pad, 32 * s, 8 * s, fill=argb(tone, 30))
                c.text(msg, x0 + 12 * s, y + 4 * s, cw - 2 * pad - 24 * s, 32 * s, 12.5 * s, argb(FG))
            self._present(c, W, H)
        finally:
            c.close()

    def _button(self, name, x, y, w, h, label, bg, fg, size, c=None):
        self.buttons[name] = (x, y, w, h)
        if c is not None:
            c.rounded(x, y, w, h, h / 2, fill=bg)
            c.text(label, x, y, w, h, size, fg, bold=True, align=1)

    def _present(self, c: Canvas, W: int, H: int) -> None:
        wa = work_area()
        pt = POINT(wa.right - W - round(8 * self.s), wa.bottom - H - round(8 * self.s))
        size, src = SIZE(W, H), POINT(0, 0)
        blend = BLENDFUNCTION(0, 0, 255, AC_SRC_ALPHA)
        screen = user32.GetDC(None)
        user32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(pt), ctypes.byref(size), c.dc, ctypes.byref(src), 0,
                                   ctypes.byref(blend), ULW_ALPHA)
        user32.ReleaseDC(None, screen)
        if not self.visible:
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            user32.SetTimer(self.hwnd, 1, 50, None)
            self.visible = True

    def hit(self, x: int, y: int) -> str:
        for name, (bx, by, bw, bh) in self.buttons.items():
            if bx <= x <= bx + bw and by <= y <= by + bh:
                return name
        return ""

    def click(self, x: int, y: int) -> None:
        name = self.hit(x, y)
        t = self.state or {}
        if name == "stop":
            self.shell.call_app(lambda app: app.stop_task("stopped from the progress card"))
        elif name == "mic":
            self.shell.call_app(lambda app: asyncio.ensure_future(app.voice_stop()))
        elif name == "close" and self.voice is not None:
            self.voice = None
            self.hide()
            self.state = None
        elif name in {"allow", "skip"} and t.get("confirm"):
            cid = t["confirm"]["id"]
            self.shell.call_app(lambda app: app.reply(cid, name == "allow"))
        elif name == "close":
            self.hide()
        elif not name and t.get("endedAt"):
            self.hide()
            self.shell.show_window()


# ---------------------------------------------------------------- the shell
class Pointer:
    """Skyhand's own cursor: glides to each place it acts, says what it is doing,
    ripples on a click and bobs while it thinks. Clicks pass through it, and like
    the card it never appears in Skyhand's screenshots."""

    CLICKS = {"click", "double", "drag"}

    def __init__(self, shell: "Shell"):
        self.shell = shell
        self.s = max(1.0, user32.GetDpiForSystem() / 96)
        self.hwnd = None
        self.visible = False
        self.path = glide.cursor  # where it is and when it arrives, shared with the clicks
        self.path.origin = self._mouse
        self.bob = 0.0  # how much it sways while thinking: eases in and out
        self.label_a = 0.0
        self._drawn_xy = None
        self._drawn_at = 0.0
        self._spot = None
        self._over = None  # the task whose ending was already shown
        self.label = ""
        self.label_w = 0.0
        self.thinking = False
        self.key = None
        self.rippled: set = set()
        self.ripple_t0 = 0.0
        self.ended_t0 = 0.0
        self._measure = None
        self._task_id = None

    def create(self, hinst, proc) -> None:
        cls = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, proc, 0, 0, hinst, None, None, None, None, "SkyhandPointer", None)
        user32.RegisterClassExW(ctypes.byref(cls))
        self.hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT,
                                           "SkyhandPointer", "", WS_POPUP, 0, 0, 10, 10, None, None, hinst, None)
        if os.environ.get("SKYHAND_CARD_IN_CAPTURE") != "1":
            user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)

    @staticmethod
    def _mouse() -> tuple[float, float]:
        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return float(pt.x), float(pt.y)

    def _appear(self) -> None:
        if self.visible:
            return
        if not self.path.shown:
            self.path.place(*self._mouse())
            self.path.shown = True
        self.visible = True
        self.draw()
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        user32.SetTimer(self.hwnd, 2, 100, None)  # only for when a menu holds the frames: see Shell._frames

    def update(self, snapshot: dict) -> None:
        t = snapshot.get("task")
        self.path.enabled = bool(snapshot.get("prefs", {}).get("cursor", True))
        if not t or not self.path.enabled:
            self.hide()
            return
        tid, now = t.get("id"), time.monotonic()
        if tid != self._task_id:
            self._task_id = tid
            self.rippled.clear()
            self.key = None
            self.ended_t0 = 0.0
            self.set_label("")
        if t.get("endedAt"):
            if self._over == tid or not self.visible:
                self._over = tid  # it is gone already: later news (your voice) must not bring it back
                return
            self.ended_t0 = self.ended_t0 or now
        self.thinking = t.get("status") == "thinking"
        steps = [s for s in t.get("steps", []) if s.get("kind") == "action" and s.get("gx") is not None]
        step = steps[-1] if steps else None
        if step is None:
            if t.get("live") and t.get("status") in ("thinking", "running", "starting", "acting"):
                self.thinking = True
                self._appear()
            return
        key, spot = (tid, step.get("id")), (step["gx"], step["gy"])
        if key != self.key:
            same = self.key is not None and spot == self._spot
            self.key, self._spot = key, spot
            if not step.get("aimed"):  # otherwise whoever clicks has set it off already
                self.path.aim(*spot)
            if not (same and self.label):  # the press that follows a glide keeps its label
                self.set_label(step.get("label") or "")
        if step.get("status") == "done" and step.get("verb") in self.CLICKS and key not in self.rippled:
            self.rippled.add(key)
            self.ripple_t0 = now + self.path.left(now)
        self._appear()

    def set_label(self, text: str) -> None:
        text = text if len(text) <= 34 else text[:33].rstrip() + "…"
        self.label = text
        if self._measure is None:
            self._measure = Canvas(4, 4)
        self.label_w = self._measure.measure(text, 12.5 * self.s, bold=True) if text else 0.0

    def hide(self) -> None:
        if self.visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            user32.KillTimer(self.hwnd, 2)
            self.visible = False
            self.path.shown = False
        self.key = None

    def due(self, now: float) -> bool:
        """Is there anything to redraw? A cursor at rest costs next to nothing."""
        return self.visible and (self.path.left(self._drawn_at) > 0 or self.path.at(now) != self._drawn_xy or self.thinking or self.bob > 0.01
                                 or 0 < self.label_a < 1 or bool(self.ended_t0) or now - self.ripple_t0 < 0.5
                                 or now - self._drawn_at > 0.1)

    def tick(self, now: float | None = None) -> None:
        if not self.visible:
            return
        now = now or time.monotonic()
        if self.ended_t0 and now - self.ended_t0 > 1.6:
            self._over = self._task_id
            self.hide()
            return
        self.draw(now)

    def draw(self, now: float | None = None) -> None:
        now = now or time.monotonic()
        dt, self._drawn_at = min(0.05, max(0.0, now - self._drawn_at)), now
        s = self.s
        pad = 24 * s
        x, y = self._drawn_xy = self.path.at(now)
        sway = 1.0 if self.thinking and not self.ended_t0 and self.path.left(now) <= 0 else 0.0
        self.bob += (sway - self.bob) * (1 - math.exp(-dt / 0.12))
        ph = (now % 1.6) / 1.6 * 2 * math.pi  # a small figure eight: it is thinking, not stuck
        left, top = math.floor(x - pad), math.floor(y - pad)
        # The part of a pixel left over is drawn too: it glides instead of stepping from pixel to pixel.
        bx = math.sin(ph) * 2.2 * s * self.bob + x - pad - left
        by = math.sin(ph * 2) * 1.2 * s * self.bob + y - pad - top
        alpha = 1.0
        if self.ended_t0:
            alpha = max(0.0, 1 - max(0.0, now - self.ended_t0 - 1.0) / 0.6)
        want = bool(self.label) and not self.thinking and not self.ended_t0
        self.label_a = min(1.0, self.label_a + dt / 0.12) if want else max(0.0, self.label_a - dt / 0.12)
        show_label = bool(self.label) and self.label_a > 0
        lw = self.label_w + 22 * s if show_label else 0
        W = round(pad + 24 * s + max(lw, 0) + pad)
        H = round(pad + 26 * s + (28 * s if show_label else 0) + pad)
        c = Canvas(W, H)
        try:
            tx, ty = pad + bx, pad + by  # the tip
            rp = now - self.ripple_t0 if self.ripple_t0 else 99
            if 0 <= rp < 0.35:  # a 24px ring that fades over 350 ms
                q = rp / 0.35
                q = 1 - (1 - q) ** 2
                c.arc(tx, ty, (4 + 8 * q) * s, 0, 360, argb(ACCENT, int(210 * (1 - q) * alpha)), 1.75 * s)
            k = 1.5 * s
            pts = [(tx + (px - 5.5) * k, ty + (py - 3.2) * k) for px, py in MARK]
            for dy, a in ((3.0, 28), (2.0, 40), (1.2, 52)):  # a soft shadow, mostly below
                c.polygon([(x + 0.6 * s, y + dy * s) for x, y in pts], fill=argb("000000", int(a * alpha)))
            c.polygon(pts, fill=argb(ACCENT, int(255 * alpha)), stroke=argb("ffffff", int(245 * alpha)), width=1 * s)
            if show_label:
                lx, ly = tx + 16 * s, ty + 24 * s
                c.rounded(lx, ly + 2 * s, lw, 24 * s, 12 * s, fill=argb("000000", int(40 * alpha * self.label_a)))
                c.rounded(lx, ly, lw, 24 * s, 12 * s, fill=argb(SURFACE, int(240 * alpha * self.label_a)),
                          stroke=argb("ffffff", int(26 * alpha * self.label_a)), width=1)
                c.text(self.label, lx, ly, lw, 24 * s, 12 * s, argb(FG, int(255 * alpha * self.label_a)), bold=True, align=1)
            pt = POINT(left, top)
            size, src = SIZE(W, H), POINT(0, 0)
            blend = BLENDFUNCTION(0, 0, 255, AC_SRC_ALPHA)
            fast32.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(pt), ctypes.byref(size), c.dc, ctypes.byref(src), 0,
                                       ctypes.byref(blend), ULW_ALPHA)
        finally:
            c.close()


class Shell:
    """UI thread object. Methods marked (any thread) may be called from the brain's loop."""

    def __init__(self, cfg, port: int, background: bool):
        self.cfg = cfg
        self.port = port
        self.background = background
        self.app = None  # DesktopApp, set once the brain is up
        self.loop: asyncio.AbstractEventLoop | None = None
        self.hwnd = None
        self.card = Card(self)
        self.orb = Orb(self)
        self.pointer = Pointer(self)
        self.hud = self.card
        self.calls: queue.Queue = queue.Queue()
        self.edge: subprocess.Popen | None = None
        self.edge_hwnd = None
        self.hotkey = ""
        self.voice_hotkey = ""
        self.icon = None
        self._procs = []  # keep WNDPROC callbacks alive
        self.ready = threading.Event()
        self.error = ""

    # ------------------------------------------------------ thread plumbing
    def on_ui(self, fn, wait: bool = False):
        """(any thread) run fn on the UI thread."""
        if threading.current_thread() is self._ui_thread:
            return fn()
        box = {}
        done = threading.Event()

        def run():
            try:
                box["v"] = fn()
            finally:
                done.set()

        self.calls.put(run)
        user32.PostMessageW(self.hwnd, WM_CALL, 0, 0)
        if wait:
            done.wait(5)
            return box.get("v")
        return None

    def call_app(self, fn) -> None:
        """(UI thread) run fn(app) on the brain's loop."""
        if self.app and self.loop:
            self.loop.call_soon_threadsafe(lambda: fn(self.app))

    # ------------------------------------------- DesktopApp shell interface
    def task_starting(self) -> None:
        """(any thread) Hide the app window so Skyhand sees the screen, not itself."""
        self.on_ui(self._hide_edge, wait=True)
        time.sleep(0.15)  # let the desktop repaint before the first screenshot

    def hide_window(self) -> None:
        self.on_ui(self._hide_edge, wait=True)

    def show_window(self, view: str = "") -> None:
        self.on_ui(lambda: self._show_edge(view))

    def set_hotkey(self, text: str, which: int = HOTKEY_ID) -> bool:
        return bool(self.on_ui(lambda: self._register_hotkey(text, which), wait=True))

    def set_start_at_login(self, on: bool) -> None:
        set_start_at_login(on)

    # ------------------------------------------------------------ UI thread
    def _wndproc(self, hwnd, msg, wp, lp):
        try:
            if hwnd == self.card.hwnd:
                return self._card_proc(hwnd, msg, wp, lp)
            if hwnd == self.orb.hwnd:
                return self._orb_msg(hwnd, msg, wp, lp)
            if hwnd == self.pointer.hwnd:
                if msg == WM_TIMER:
                    self._draw_frame(only_if_stalled=True)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wp, lp)
            if msg == WM_CALL:
                while not self.calls.empty():
                    self.calls.get_nowait()()
                return 0
            if msg == WM_STATE:
                snap = self._last_state
                if snap and snap is not self._shown_state:  # several at once: only the newest counts
                    self._shown_state = snap
                    self._apply_capture((snap.get("prefs") or {}).get("show_in_recordings", False))
                    self.orb.update(snap)
                    self.card.update(snap)
                    self.pointer.update(snap)
                    self._update_tray(snap)
                return 0
            if msg == WM_HOTKEY and wp == HOTKEY_ID:
                self._toggle_edge()
                return 0
            if msg == WM_HOTKEY and wp == VOICE_HOTKEY_ID:
                self._hide_edge()  # Skyhand should see your screen, not its own window
                if self.orb.open and (self.orb.snap.get("voice") or {}).get("listening"):
                    self.orb.close()
                else:
                    self.orb.show()
                return 0
            if msg == WM_SHOWAPP:  # Skyhand opened again (Start menu, shortcut)
                self._opened()
                return 0
            if msg == WM_TRAY:
                event = lp & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._toggle_edge()
                elif event == WM_RBUTTONUP:
                    self._menu()
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            log_error("window message")
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _apply_capture(self, show: bool) -> None:
        """Settings -> Show Skyhand in screen recordings: off, Skyhand's windows are left out of
        every capture (its own screenshots, and recorders); on, recorders see them too."""
        show = show or os.environ.get("SKYHAND_CARD_IN_CAPTURE") == "1"
        if show == getattr(self, "_in_capture", None):
            return
        self._in_capture = show
        for w in (self.orb, self.card, self.pointer):
            if getattr(w, "hwnd", None):
                user32.SetWindowDisplayAffinity(w.hwnd, 0 if show else WDA_EXCLUDEFROMCAPTURE)

    def _opened(self) -> None:
        """Opening Skyhand: listen right away, or the window when it needs setting up."""
        app = self.app
        ready = bool(app and app.snapshot()["model"]["ready"])
        if ready and app.prefs.get("listen_on_open", True):
            self._hide_edge()
            self.orb.show()
        else:
            self._show_edge("" if ready else "settings")

    def _orb_msg(self, hwnd, msg, wp, lp):
        try:
            x, y = ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value
            if msg == WM_TIMER:
                self._draw_frame(only_if_stalled=True)
                return 0
            if msg in (WM_LBUTTONDOWN, WM_LBUTTONDBLCLK):
                if self.orb.hit(x, y) == "pill":
                    was = self.orb.typing
                    self.orb.start_typing()
                    if was:  # already typing: the click places the caret, a double-click takes the word
                        self.orb.press(x, y, double=msg == WM_LBUTTONDBLCLK)
                        user32.SetCapture(hwnd)
                return 0
            if msg == WM_LBUTTONUP:
                dragged, self.orb._dragging = self.orb._dragging, False
                user32.ReleaseCapture()
                if not (dragged and self.orb.typing and self.orb.hit(x, y) in ("pill", "")):
                    self.orb.click(x, y)
                return 0
            if msg == WM_CHAR:
                if self.orb.typing:
                    ch, rep = wp & 0xFFFF, lp & 0xFFFF  # TranslateMessage already made the character
                    if rep <= 1 or ch in (8, 127):  # holding a key repeats Backspace only, never text
                        self.orb.key(ch)
                return 0
            if msg == WM_KEYDOWN and self.orb.typing:
                if self.orb.nav(wp & 0xFFFF):
                    return 0
            if msg == WM_ACTIVATE:
                if (wp & 0xFFFF) == 0 and self.orb.typing:
                    if time.monotonic() < self.orb._ignore_deactivate_until:
                        return 0
                    # Clicked another app: keep the draft visible until they send or close the pill.
                    self.orb.stop_typing(give_back=False)
                return 0
            if msg == WM_RBUTTONUP:
                self.orb.stop_typing(give_back=False)
                self._show_edge("")
                return 0
            if msg == WM_MOUSEMOVE:
                if self.orb._dragging:
                    self.orb.drag(x)
                h = self.orb.hit(x, y)
                if h != self.orb.hover:
                    self.orb.hover = h
                return 0
            if msg == WM_SETCURSOR:
                user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(IDC_HAND if self.orb.hover else IDC_ARROW)))
                return 1
            if msg == WM_MOUSEACTIVATE:
                return 1 if self.orb.typing else 3
        except Exception:
            log_error("voice widget")
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _card_proc(self, hwnd, msg, wp, lp):
        try:
            return self._card_msg(hwnd, msg, wp, lp)
        except Exception:
            log_error("progress card")
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _card_msg(self, hwnd, msg, wp, lp):
        if msg == WM_TIMER:
            self.card.tick()
            return 0
        if msg == WM_LBUTTONUP:
            self.card.click(ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value)
            return 0
        if msg == WM_MOUSEMOVE:
            h = self.card.hit(ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value)
            if h != self.card.hover:
                self.card.hover = h
                self.card.tick()
            return 0
        if msg == WM_SETCURSOR:
            user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(IDC_HAND if self.card.hover else IDC_ARROW)))
            return 1
        if msg == 0x0021:  # WM_MOUSEACTIVATE: never take focus from the app Skyhand is using
            return 3  # MA_NOACTIVATE
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _tray(self, op: int, tip: str = "Skyhand", info: str = "", title: str = "") -> None:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP | (NIF_INFO if info else 0)
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.icon
        nid.szTip = tip[:127]
        if info:
            nid.szInfo = info[:255]
            nid.szInfoTitle = title[:63]
        shell32.Shell_NotifyIconW(op, ctypes.byref(nid))
        if op == NIM_ADD:
            nid.uVersion = 4
            shell32.Shell_NotifyIconW(NIM_SETVERSION, ctypes.byref(nid))

    def _update_tray(self, snap: dict) -> None:
        t = snap.get("task")
        tip = "Skyhand · ready" if snap.get("model", {}).get("ready") else "Skyhand · choose a model"
        if t and not t.get("endedAt"):
            tip = f"Skyhand · {t.get('phase', 'working')}"
        if tip != self._tip:  # asking the taskbar is slow: only when the words change
            self._tip = tip
            self._tray(NIM_MODIFY, tip)

    def _menu(self) -> None:
        busy = bool(self._last_state and self._last_state.get("busy"))
        login = start_at_login_enabled()
        m = user32.CreatePopupMenu()
        user32.AppendMenuW(m, MF_STRING | MF_DEFAULT, 1, f"Open Skyhand\t{self.hotkey.title()}")
        v = (self._last_state or {}).get("voice") or {}
        listening = bool(v.get("listening")) and not v.get("waiting")
        user32.AppendMenuW(m, MF_STRING, 5, ("Stop listening" if listening else "Talk to Skyhand") + f"\t{self.voice_hotkey.title()}")
        user32.AppendMenuW(m, MF_STRING | (0 if busy else MF_GRAYED), 2, "Stop the task\tEsc Esc")
        user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(m, MF_STRING, 3, "Settings")
        user32.AppendMenuW(m, MF_STRING | (MF_CHECKED if login else 0), 4, "Start with Windows")
        user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(m, MF_STRING, 9, "Quit Skyhand")
        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(m, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, self.hwnd, None)
        user32.DestroyMenu(m)
        if cmd == 1:
            self._show_edge("")
        elif cmd == 2:
            self.call_app(lambda app: app.stop_task("stopped from the tray"))
        elif cmd == 5:
            self.orb.close() if listening else self.orb.show()
        elif cmd == 3:
            self._show_edge("settings")
        elif cmd == 4:
            on = not login
            set_start_at_login(on)
            self.call_app(lambda app: app.set_prefs({"start_at_login": on}))
        elif cmd == 9:
            self.quit()

    def _register_hotkey(self, text: str, which: int = HOTKEY_ID) -> bool:
        parsed = parse_hotkey(text)
        if not parsed:
            return False
        current = self.hotkey if which == HOTKEY_ID else self.voice_hotkey
        user32.UnregisterHotKey(self.hwnd, which)
        if user32.RegisterHotKey(self.hwnd, which, parsed[0], parsed[1]):
            if which == HOTKEY_ID:
                self.hotkey = text
            else:
                self.voice_hotkey = text
            return True
        if current:  # put the old one back
            old = parse_hotkey(current)
            if old:
                user32.RegisterHotKey(self.hwnd, which, old[0], old[1])
        return False

    # ----------------------------------------------------------- app window
    def _edge_alive(self) -> bool:
        return bool(self.edge and self.edge.poll() is None and self.edge_hwnd and user32.IsWindow(self.edge_hwnd))

    def _find_edge_window(self) -> int | None:
        if not self.edge:
            return None
        pid = self.edge.pid
        found = []

        def cb(hwnd, _):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid and user32.IsWindowVisible(hwnd):
                name = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(hwnd, name, 64)
                if name.value.startswith("Chrome_WidgetWin"):
                    found.append(hwnd)
                    return False
            return True

        proc = ENUMPROC(cb)
        user32.EnumWindows(proc, 0)
        return found[0] if found else None

    def _launch_edge(self, view: str) -> None:
        from ..browser.chrome import candidates

        url = self.app.url(view)
        exe = next((c for c in candidates() if "edge" in c.lower() and Path(c).exists()), None) or \
            next((c for c in candidates() if Path(c).exists()), None)
        if not exe:
            import webbrowser

            webbrowser.open(url)
            return
        profile = Path.home() / ".skyhand" / "app-window"
        wa = work_area()
        s = self.card.s
        # rail | conversation | Sky's panel; on a small screen the page drops the panel by itself
        aw, ah = wa.right - wa.left, wa.bottom - wa.top
        w, h = round(min(1080 * s, aw - 64 * s)), round(min(760 * s, ah - 64 * s))
        x, y = wa.left + (aw - w) // 2, wa.top + (ah - h) // 2
        user32.AllowSetForegroundWindow(0xFFFFFFFF)  # ASFW_ANY: let the window come to the front itself
        self.edge = subprocess.Popen(
            [exe, f"--app={url}", f"--user-data-dir={profile}", f"--window-size={w},{h}", f"--window-position={x},{y}",
             "--no-first-run", "--no-default-browser-check", "--disable-features=Translate,msEdgeSidebarV2",
             "--disable-extensions", "--hide-crash-restore-bubble"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.edge_hwnd = None
        end = time.monotonic() + 8
        while time.monotonic() < end and not self.edge_hwnd:
            time.sleep(0.05)
            self.edge_hwnd = self._find_edge_window()
        if self.edge_hwnd:
            # Edge may restore an older placement or ignore --window-position: place it ourselves.
            user32.SetWindowPos(self.edge_hwnd, None, x, y, w, h, 0x0004 | 0x0010)  # NOZORDER | NOACTIVATE
            self._focus(self.edge_hwnd)

    def _focus(self, hwnd) -> None:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, SW_SHOW)
        # Windows lets only the foreground thread hand focus over: borrow its input queue for a moment.
        fg = user32.GetForegroundWindow()
        fg_thread = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        me = kernel32.GetCurrentThreadId()
        attached = bool(fg_thread and fg_thread != me and user32.AttachThreadInput(me, fg_thread, True))
        try:
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(me, fg_thread, False)
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        ours = owner.value == os.getpid() or hwnd == getattr(self, "edge_hwnd", None)
        if user32.GetForegroundWindow() != hwnd and ours:
            # Still refused: put it on top anyway (topmost, then back to normal so it can sit behind later).
            # Only for Skyhand's own windows: another app's could be left on top of everything.
            always = bool(user32.GetWindowLongW(hwnd, -20) & 0x8)
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
            if not always:
                user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)

    def _show_edge(self, view: str) -> None:
        if not self.app:
            return
        if self._edge_alive():
            self._focus(self.edge_hwnd)
            if view:
                self.call_app(lambda app: app.broadcast({"type": "view", "view": view}))
            return
        threading.Thread(target=self._launch_edge, args=(view,), daemon=True).start()

    def _hide_edge(self) -> None:
        if self._edge_alive():
            user32.ShowWindow(self.edge_hwnd, SW_HIDE)

    def _toggle_edge(self) -> None:
        if self._edge_alive() and user32.IsWindowVisible(self.edge_hwnd) and \
                user32.GetForegroundWindow() == self.edge_hwnd:
            self._hide_edge()
        else:
            self._show_edge("")

    # ------------------------------------------------------------------ run
    _last_state: dict | None = None
    _shown_state: dict | None = None
    _tip = ""
    _frame_at = _checked_at = 0.0
    _front = None

    def _draw_frame(self, only_if_stalled: bool = False) -> None:
        now = time.monotonic()
        if only_if_stalled and now - self._frame_at < 0.08:
            return  # the frames are running
        self._frame_at = now
        for w in (self.pointer, self.orb):
            try:
                if w.due(now):
                    w.tick(now)
            except Exception:
                log_error("drawing")
        front = fast32.GetForegroundWindow()
        if front != self._front or now - self._checked_at > 0.4:
            self._front, self._checked_at = front, now
            self._stay_visible()

    def _stay_visible(self) -> None:
        """Whatever opens, goes full screen or changes the display: the pill and the cursor stay on top."""
        if self.orb.visible and not self.orb.leaving:
            wa, over = work_area(), keep_on_top(self.orb.hwnd)
            if wa.right > wa.left:  # zero for a moment while the display changes
                self.orb.place((wa.left, wa.top, wa.right, wa.bottom), over[:4] if over and over[4] else None)
        if self.pointer.visible:
            keep_on_top(self.pointer.hwnd)

    def _frames(self) -> None:
        """Messages first, then one drawing in step with the screen's own refresh. Nothing shown: it sleeps."""
        msg = MSG()
        while True:
            while fast32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x0012:  # WM_QUIT
                    return
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if not (self.orb.visible or self.pointer.visible):
                if user32.GetMessageW(ctypes.byref(msg), None, 0, 0) <= 0:
                    return
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
                continue
            self._draw_frame()
            t = time.perf_counter()
            if dwmapi.DwmFlush() != 0 or time.perf_counter() - t < 0.001:
                time.sleep(0.008)  # no refresh to wait for (display asleep, remote session)

    def _on_state(self, snap: dict) -> None:
        """(brain thread) remember the newest state and wake the UI thread."""
        import json

        self._last_state = json.loads(json.dumps(snap, default=str))  # a copy: the loop keeps changing the original
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_STATE, 0, 0)

    def _brain(self) -> None:
        from ..server import serve
        from . import DesktopApp

        async def main():
            self.loop = asyncio.get_running_loop()
            app = DesktopApp(self.cfg, shell=self)
            app.loop = self.loop
            app.listeners.append(self._on_state)

            def ready(hub):
                app.port = hub.port
                self.app = app
                self.ready.set()
                app.start_updates()  # check for a newer version in the background

            await serve("127.0.0.1", self.port, self.cfg, app=app, ready=ready)

        try:
            asyncio.run(main())
        except OSError as exc:
            self.error = f"Skyhand could not listen on port {self.port}: {exc.strerror or exc}"
            self.ready.set()
        except Exception as exc:  # surfaced in the tray balloon
            self.error = str(exc)
            self.ready.set()

    def run(self) -> int:
        self._ui_thread = threading.current_thread()
        _gdiplus_start()
        hinst = kernel32.GetModuleHandleW(None)
        proc = WNDPROC(self._wndproc)
        self._procs.append(proc)
        cls = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, proc, 0, 0, hinst, None, None, None, None, "SkyhandShell", None)
        user32.RegisterClassExW(ctypes.byref(cls))
        self.hwnd = user32.CreateWindowExW(0, "SkyhandShell", "Skyhand", 0, 0, 0, 0, 0, None, None, hinst, None)
        self.card.create(hinst, proc)
        self.orb.create(hinst, proc)
        self.pointer.create(hinst, proc)
        self.icon = load_icon(round(16 * self.card.s) if self.card.s > 1 else 16)
        self._tray(NIM_ADD, "Skyhand · starting")

        threading.Thread(target=self._brain, name="skyhand-brain", daemon=True).start()
        self.ready.wait(20)
        if self.error or not self.app:
            self._tray(NIM_MODIFY, "Skyhand", self.error or "Skyhand did not start.", "Skyhand could not start")
            time.sleep(6)
            self._tray(NIM_DELETE)
            return 1
        prefs = self.app.prefs
        if not self._register_hotkey(prefs.get("hotkey") or "ctrl+shift+space"):
            self._register_hotkey("ctrl+shift+k")
        if not self._register_hotkey(prefs.get("voice_hotkey") or "ctrl+alt+space", VOICE_HOTKEY_ID):
            self._register_hotkey("ctrl+alt+v", VOICE_HOTKEY_ID)
        self._on_state(self.app.snapshot())
        ready = self.app.snapshot()["model"]["ready"]
        wake = ready and self.app.prefs.get("wake_word", True)
        listen_open = ready and prefs.get("listen_on_open", True)
        if ready and os.environ.get("SKYHAND_VOICE_FILE"):
            # Automated voice IRL: feed the WAV as the mic, skip waiting for a live "Hey Sky".
            self.call_app(lambda app: app.voice_start(direct=True))
        elif wake and not listen_open:
            self.call_app(lambda app: app.voice_wait_for_wake())
        if listen_open:
            self._hide_edge()
            self.orb.show()
        elif not self.background or not ready:
            self._opened()
        elif wake:
            self._tray(NIM_MODIFY, "Skyhand", "Say \u201cHey Sky\u201d and what to do.", "Skyhand is listening")
        else:
            self._tray(NIM_MODIFY, "Skyhand", f"Press {self.hotkey.title()} to type, or {self.voice_hotkey.title()} to talk.", "Skyhand is ready")

        sys.setswitchinterval(0.001)  # this thread gets its turn quickly while a task is busy,
        ctypes.WinDLL("winmm").timeBeginPeriod(1)  # and Windows' timers are fine enough to notice
        self._frames()
        return 0

    def quit(self) -> None:
        if self.app:
            self.call_app(lambda app: app.stop_task("Skyhand quit"))
        self._tray(NIM_DELETE)
        user32.UnregisterHotKey(self.hwnd, HOTKEY_ID)
        user32.UnregisterHotKey(self.hwnd, VOICE_HOTKEY_ID)
        if self.edge and self.edge.poll() is None:
            self.edge.terminate()
        user32.PostQuitMessage(0)


# ---------------------------------------------------------------- start-up
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def app_command(background: bool = True) -> str:
    from ..frozen import FROZEN, app_exe

    if FROZEN:
        return f'"{app_exe()}"' + (" --background" if background else "")
    exe = Path(sys.executable)
    gui = exe.parent / "skyhand-app.exe"
    if not gui.exists():
        gui = exe.parent / "Scripts" / "skyhand-app.exe"
    if gui.exists():
        return f'"{gui}"' + (" --background" if background else "")
    pyw = exe.with_name("pythonw.exe")
    return f'"{pyw if pyw.exists() else exe}" -m skyhand app' + (" --background" if background else "")


def start_at_login_enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "Skyhand")
            return True
    except FileNotFoundError:
        return False


def set_start_at_login(on: bool) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "Skyhand", 0, winreg.REG_SZ, app_command(background=True))
        else:
            try:
                winreg.DeleteValue(k, "Skyhand")
            except FileNotFoundError:
                pass


def start_menu_shortcut(remove: bool = False) -> Path:
    """A Start menu entry, so Skyhand opens like any app (search "Skyhand")."""
    link = Path(os.environ.get("APPDATA", Path.home())) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Skyhand.lnk"
    if remove:
        link.unlink(missing_ok=True)
        return link
    cmd = app_command(background=False)
    target, _, args = cmd[1:].partition('" ')
    target = target.rstrip('"')
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{link}');"
          f"$s.TargetPath='{target}';$s.Arguments='{args}';$s.Description='Skyhand: tell your computer what to do';"
          f"$s.WorkingDirectory='{Path.home()}';"
          + (f"$s.IconLocation='{ICON_FILE},0';" if ICON_FILE.is_file() else "")
          + "$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True, capture_output=True,
                   creationflags=0x08000000)
    return link


# --------------------------------------------------------------------- main
def _link_browsers() -> None:
    """The installed app registers its browser helper itself (and again if the app moved)."""
    try:
        from ..server import nativehost

        nativehost.install()
    except Exception:
        log_error("browser link")


def selftest(path: str) -> int:
    """Each part Skyhand needs, checked in this build (support: "run Skyhand.exe --selftest out.json")."""
    import json
    import time as _t

    checks: dict[str, str] = {}

    def check(name, fn):
        t0 = _t.perf_counter()
        try:
            detail = fn()
            checks[name] = f"ok ({(_t.perf_counter() - t0) * 1000:.0f} ms){': ' + str(detail) if detail else ''}"
        except Exception as exc:
            checks[name] = f"FAILED: {type(exc).__name__}: {exc}"[:300]

    def capture():
        import mss

        with mss.mss() as s:
            img = s.grab(s.monitors[1])
            return f"{img.width}x{img.height}"

    def mic():
        import sounddevice as sd

        dev = sd.query_devices(kind="input")
        return dev["name"]

    def speech():
        import sherpa_onnx

        return sherpa_onnx.__version__

    def front():
        from ..act.focus import front_window

        return "known" if front_window() else "unknown"

    def apps():
        from ..act import apps as a

        return f"{len(a.installed(wait_s=15))} apps"

    check("screen capture", capture)
    check("microphone", mic)
    check("speech engine", speech)
    check("window in front", front)
    check("Start menu apps", apps)
    ok = all(v.startswith("ok") for v in checks.values())
    try:  # information only: a plan is optional
        from ..providers import plans

        for pid in plans.PLANS:
            st = plans.status(pid)
            checks[st.name] = "connected" if st.signed_in else ("installed, signed out" if st.installed else "not installed")
    except Exception as exc:
        checks["plans"] = f"couldn't check: {exc}"[:200]
    Path(path).write_text(json.dumps({"ok": ok, "checks": checks}, indent=2), encoding="utf-8")
    return 0 if ok else 1


def cleanup() -> int:
    """Run by the uninstaller: undo everything Skyhand registered for this user."""
    try:
        set_start_at_login(False)
    except OSError:
        pass
    try:
        from ..server import nativehost

        nativehost.uninstall()
    except Exception:
        pass
    other = user32.FindWindowW("SkyhandShell", None)
    if other:
        user32.PostMessageW(other, 0x0010, 0, 0)  # WM_CLOSE: quit the running app
    return 0


def main(argv: list[str] | None = None) -> int:
    """skyhand-app.exe / `skyhand app` on Windows."""
    import argparse

    from ..config import load_config
    from ..osinfo import ensure_dpi_aware

    p = argparse.ArgumentParser(prog="skyhand app")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--background", action="store_true", help="start in the tray without opening the window")
    p.add_argument("--cleanup", action="store_true", help="(uninstaller) remove sign-in start and the browser link")
    p.add_argument("--selftest", metavar="FILE", help="check screen capture, input, microphone and speech; write JSON to FILE")
    args = p.parse_args(argv)
    from ..frozen import FROZEN

    if args.cleanup:
        return cleanup()
    if args.selftest:
        return selftest(args.selftest)
    # One Skyhand per user: a second start just opens the first one's window.
    kernel32.CreateMutexW(None, False, "Local\\SkyhandApp")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        other = user32.FindWindowW("SkyhandShell", None)
        if other and not args.background:
            user32.PostMessageW(other, WM_SHOWAPP, 0, 0)
        return 0
    ensure_dpi_aware()
    if FROZEN and not os.environ.get("SKYHAND_NO_BROWSER_LINK"):  # tests of the bundle leave the registry alone
        _link_browsers()
    cfg = load_config()
    if not cfg.runs_dir or cfg.runs_dir == "runs":
        cfg.runs_dir = str(Path(cfg.data_dir) / "runs")  # never next to wherever the app was started from
    return Shell(cfg, args.port, args.background).run()


if __name__ == "__main__":
    raise SystemExit(main())
