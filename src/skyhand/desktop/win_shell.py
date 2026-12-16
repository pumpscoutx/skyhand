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
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdiplus = ctypes.WinDLL("gdiplus")

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

WM_DESTROY, WM_CLOSE, WM_COMMAND, WM_TIMER, WM_HOTKEY = 0x0002, 0x0010, 0x0111, 0x0113, 0x0312
WM_LBUTTONUP, WM_MOUSEMOVE, WM_SETCURSOR, WM_RBUTTONUP, WM_LBUTTONDBLCLK = 0x0202, 0x0200, 0x0020, 0x0205, 0x0203
WM_APP = 0x8000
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
# Skyhand's palette (same as the web UI's dark theme: web/app.css).
SURFACE, SURFACE_2 = "111823", "1c2532"
FG, MUTED, FAINT = "eef0f3", "97a0ad", "5f6a78"
ACCENT, ACCENT_INK = "fb6e1f", "1a0b02"  # brand orange: working, needs you
OK, BAD = "34c77b", "ff4d4d"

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


# The Skyhand mark: a pointer (the "hand" that acts on screen), 24-unit grid. Same path as the web UI's .mark.
MARK = [(5.5, 3.2), (18.5, 10.6), (12.9, 12.1), (16.2, 18.3), (13.6, 19.7), (10.3, 13.4), (5.7, 17.5)]


def _inside(px: float, py: float, poly) -> bool:
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > py) != (y2 > py) and px < x1 + (py - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


ICON_FILE = Path(__file__).with_name("web") / "skyhand.ico"  # the Skyhand logo (brand/skyhand.ico)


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

    def measure(self, s, size, bold=False, family="Segoe UI Variable Text") -> float:
        fam = P()
        if gdiplus.GdipCreateFontFamilyFromName(family, None, ctypes.byref(fam)) != 0:
            gdiplus.GdipCreateFontFamilyFromName("Segoe UI", None, ctypes.byref(fam))
        font = P()
        gdiplus.GdipCreateFont(fam, size, 1 if bold else 0, 2, ctypes.byref(font))
        fmt = P()
        gdiplus.GdipCreateStringFormat(0x1000, 0, ctypes.byref(fmt))
        box = RECTF()
        gdiplus.GdipMeasureString(self.g, s, -1, font, ctypes.byref(RECTF(0, 0, 4000, 200)), fmt, ctypes.byref(box), None, None)
        gdiplus.GdipDeleteFont(font)
        return box.Width

    def text(self, s, x, y, w, h, size, color, bold=False, align=0, family="Segoe UI Variable Text", valign=1):
        fam = P()
        if gdiplus.GdipCreateFontFamilyFromName(family, None, ctypes.byref(fam)) != 0:
            gdiplus.GdipCreateFontFamilyFromName("Segoe UI", None, ctypes.byref(fam))
        font = P()
        gdiplus.GdipCreateFont(fam, size, 1 if bold else 0, 2, ctypes.byref(font))  # UnitPixel
        fmt = P()
        gdiplus.GdipCreateStringFormat(0x1000, 0, ctypes.byref(fmt))  # NoWrap
        gdiplus.GdipSetStringFormatTrimming(fmt, 3)  # EllipsisCharacter
        gdiplus.GdipSetStringFormatAlign(fmt, align)
        gdiplus.GdipSetStringFormatLineAlign(fmt, valign)
        b = self._brush(color)
        rect = RECTF(x, y, w, h)
        gdiplus.GdipDrawString(self.g, s, -1, font, ctypes.byref(rect), fmt, b)
        gdiplus.GdipDeleteBrush(b)
        gdiplus.GdipDeleteFont(font)

    def image(self, img, x, y, w, h) -> None:
        gdiplus.GdipSetInterpolationMode(self.g, 7)  # HighQualityBicubic
        gdiplus.GdipDrawImageRect(self.g, img, x, y, w, h)


ORB_FILE = Path(__file__).with_name("web") / "orb.png"  # the logo, cropped round (brand/icon-1024.png)


class Orb:
    """The voice widget at the top centre: the logo glowing in orange, rings
    that ripple with your voice, and a pill with one line of status and Stop.
    Click the logo to stop or start listening; click the pill for the window."""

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
        if self.view is None:
            self.hide()
        else:
            self.draw()

    def tick(self) -> None:
        from .orb import idle_too_long

        if not self.open:
            return self.hide()
        if idle_too_long(self.snap, self.quiet_since, time.monotonic()):
            self.close()
            return
        self.update(self.snap)

    def show(self) -> None:
        """Open the widget and start listening (the app shortcut, a second start)."""
        self.open = True
        self.quiet_since = self.opened_at = time.monotonic()
        self.shell.call_app(lambda app: app.voice_start())
        self.update(self.snap)  # on screen now, not when the microphone is ready

    def close(self) -> None:
        """Hide the widget. With "Hey Sky" on, Skyhand goes back to waiting for it."""
        self.open = False
        self.opened_at = None
        self.shell.call_app(lambda app: asyncio.ensure_future(app.voice_rest()))
        self.hide()

    def hide(self) -> None:
        if self.visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            user32.KillTimer(self.hwnd, 1)
            self.visible = False

    # ----------------------------------------------------------- drawing
    def draw(self) -> None:
        view, s = self.view, self.s
        v = self.snap.get("voice") or {}
        now = time.monotonic()
        W = round(self.W * s)
        R = 25 * s  # the logo
        cx, cy = W / 2, 50 * s
        pill_h = 36 * s
        pill_y = cy + R + 13 * s
        H = round(pill_y + pill_h + 14 * s)
        c = Canvas(W, H)
        try:
            mode = view["mode"]
            level = float(v.get("level") or 0.0) if mode == "listening" else 0.0
            hot = {"listening": "ff7a1a", "working": "ff8a35", "done": "ff9a40", "failed": "ff5a4a", "error": "ff5a4a"}[mode]
            # a soft glow that breathes, and grows with your voice
            breathe = 0.5 + 0.5 * math.sin(now * 2.2)
            glow = R + (10 + 5 * breathe + 14 * level) * s
            steps = 28
            for i in range(steps, 0, -1):  # many faint layers: a smooth falloff, no bands
                k = i / steps
                c.circle(cx, cy, R + (glow - R) * k, argb(hot, round((3 + 15 * (1 - k) ** 2) * (0.75 + 0.6 * level))))
            if mode == "listening":
                # three rings travel outward from the logo, like the rings in it
                for i in range(3):
                    ph = (now * (0.55 + 0.5 * level) + i / 3) % 1.0
                    r = R + 2 * s + ph * (20 + 10 * level) * s
                    c.arc(cx, cy, r, 0, 360, argb("ffb25c", round(170 * (1 - ph) ** 1.5)), 1.6 * s)
            elif mode == "working":
                c.arc(cx, cy, R + 5 * s, (now * 280) % 360, 100, argb("ffb25c", 230), 2.4 * s)
                c.arc(cx, cy, R + 5 * s, 0, 360, argb("ffb25c", 40), 2.4 * s)
            elif mode in {"failed", "error"}:
                c.arc(cx, cy, R + 4 * s, 0, 360, argb("ff5a4a", 200), 2 * s)
            c.circle(cx, cy, R + 1.2 * s, argb("0b1018"))
            if self.logo:
                c.image(self.logo, cx - R, cy - R, 2 * R, 2 * R)
            else:
                c.circle(cx, cy, R, argb(ACCENT))
            self.buttons = {"orb": (cx - R - 4 * s, cy - R - 4 * s, 2 * R + 8 * s, 2 * R + 8 * s)}

            # the pill: one line, and Stop
            text = view["text"]
            size = 13 * s
            tw = min(c.measure(text, size, bold=text in {"Listening", "Needs your OK", "Done", "Stopped"}), W - 80 * s)
            btn = 26 * s
            pw = max(150 * s, 16 * s + tw + 12 * s + btn + 6 * s)
            px = cx - pw / 2
            for i in range(8, 0, -1):  # a soft drop shadow, mostly below
                g = i * 1.1 * s
                c.rounded(px - g, pill_y - g + 3 * s, pw + 2 * g, pill_h + 2 * g, pill_h / 2 + g,
                          fill=argb("000000", round(1 + (8 - i) * 0.8)))
            c.rounded(px, pill_y, pw, pill_h, pill_h / 2, fill=argb("ffffff", 248), stroke=argb("000000", 18), width=1 * s)
            ink = {"failed": "c0392b", "error": "c0392b"}.get(mode, "1d2129")
            c.text(text, px + 16 * s, pill_y, pw - 16 * s - btn - 14 * s, pill_h, size, argb(ink),
                   bold=text in {"Listening", "Needs your OK", "Done", "Stopped"})
            bx, by = px + pw - btn - 5 * s, pill_y + (pill_h - btn) / 2
            hov = self.hover == "stop"
            c.circle(bx + btn / 2, by + btn / 2, btn / 2, argb("33373f" if hov else "111317"))
            q = 8.5 * s
            c.rounded(bx + btn / 2 - q / 2, by + btn / 2 - q / 2, q, q, 1.6 * s, fill=argb("ffffff"))
            self.buttons["stop"] = (bx, by, btn, btn)
            self.buttons["pill"] = (px, pill_y, pw - btn - 8 * s, pill_h)
            self._present(c, W, H)
        finally:
            c.close()

    def _present(self, c: Canvas, W: int, H: int) -> None:
        wa = work_area()
        if self.pos is None:
            self.pos = (wa.left + (wa.right - wa.left - W) // 2, wa.top + round(6 * self.s))
        pt = POINT(*self.pos)
        size, src = SIZE(W, H), POINT(0, 0)
        blend = BLENDFUNCTION(0, 0, 255, AC_SRC_ALPHA)
        screen = user32.GetDC(None)
        user32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(pt), ctypes.byref(size), c.dc, ctypes.byref(src), 0,
                                   ctypes.byref(blend), ULW_ALPHA)
        user32.ReleaseDC(None, screen)
        if not self.visible:
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            user32.SetTimer(self.hwnd, 1, 33, None)  # ~30 frames a second while shown
            self.visible = True

    # ----------------------------------------------------------- input
    def hit(self, x: int, y: int) -> str:
        for name in ("stop", "orb", "pill"):
            bx, by, bw, bh = self.buttons.get(name, (0, 0, 0, 0))
            if bx <= x <= bx + bw and by <= y <= by + bh:
                return name
        return ""

    def click(self, x: int, y: int) -> None:
        name = self.hit(x, y)
        stop = (self.view or {}).get("stop")
        listening = bool((self.snap.get("voice") or {}).get("listening"))
        if name == "stop" and stop == "task":
            self.shell.call_app(lambda app: app.stop_task("stopped from the voice widget"))
        elif name == "stop":
            self.close()
        elif name == "orb":
            if listening:
                self.close()
            else:
                self.show()
        elif name == "pill":
            self.shell.show_window()


class Card:
    """The progress card. Lives on the UI thread; state arrives via `update`."""

    W = 392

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
        quiet = self.shell.orb.open and not (t and t.get("confirm") and not t.get("endedAt"))
        if not t or quiet or not snapshot.get("prefs", {}).get("hud", True):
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
        t, s = self.state, self.s
        confirm = t.get("confirm")
        ended = bool(t.get("endedAt"))
        status = t.get("status")
        m = 18 * s  # shadow margin
        W = round(self.W * s)
        head = 66 * s
        extra = 0.0
        if confirm:
            extra = 136 * s
        elif ended and (t.get("summary") or t.get("error")):
            extra = 40 * s
        H = round(head + extra + 2 * m)
        c = Canvas(W, H)
        try:
            # soft shadow
            for i in range(10, 0, -1):
                a = round(5 + (10 - i) * 2.2)
                c.rounded(m - i * 1.2, m - i * 0.6 + 4 * s, W - 2 * m + i * 2.4, H - 2 * m + i * 1.2, 18 * s + i,
                          fill=argb("000000", a))
            cw, ch = W - 2 * m, H - 2 * m
            c.rounded(m, m, cw, ch, 16 * s, fill=argb(SURFACE), stroke=argb("ffffff", 26), width=1 * s)
            # orb
            ox, oy, r = m + 30 * s, m + head / 2, 13 * s
            if ended:
                col = {"done": OK, "stopped": FAINT}.get(status, BAD)
                c.circle(ox, oy, r, argb(col))
                if status == "done":
                    c.line(ox - 5.5 * s, oy + 0.5 * s, ox - 1.5 * s, oy + 4.5 * s, argb("ffffff"), 2.6 * s)
                    c.line(ox - 1.5 * s, oy + 4.5 * s, ox + 6 * s, oy - 4 * s, argb("ffffff"), 2.6 * s)
                else:
                    c.line(ox - 4.5 * s, oy - 4.5 * s, ox + 4.5 * s, oy + 4.5 * s, argb("ffffff"), 2.6 * s)
                    c.line(ox + 4.5 * s, oy - 4.5 * s, ox - 4.5 * s, oy + 4.5 * s, argb("ffffff"), 2.6 * s)
            else:
                # the beacon: a steady signal-orange light with a ring that keeps going out
                c.circle(ox, oy, r, argb(ACCENT, 36))
                phase_ = (time.monotonic() / 1.6) % 1.0
                ease = 1 - (1 - phase_) ** 3
                c.arc(ox, oy, r * (0.45 + 0.7 * ease), 0, 360, argb(ACCENT, round(230 * (1 - phase_))), 1.5 * s)
                c.circle(ox, oy, 4.5 * s, argb(ACCENT))
            # titles
            tx = m + 54 * s
            right_w = 128 * s
            phase = t.get("phase") or ""
            if not t.get("live") and not ended:
                phase = "Preview · " + phase
            c.text(phase, tx, m + 13 * s, cw - 54 * s - right_w, 22 * s, 14.5 * s, argb(FG), bold=True)
            acts = len([x for x in t.get("steps", []) if x.get("kind") == "action"])
            sub = t.get("text", "")
            if ended:
                sub = f"{acts} step{'s' if acts != 1 else ''}" + (f" · {t['ms'] / 1000:.1f} s" if t.get("ms") else "")
            elif acts:
                sub = f"{acts} step{'s' if acts != 1 else ''} · Esc Esc to stop"
            c.text(sub, tx, m + 35 * s, cw - 54 * s - right_w, 18 * s, 12 * s, argb(MUTED))
            # timer + buttons
            self.buttons = {}
            elapsed = (t.get("ms") or (time.time() * 1000 - t.get("startedAt", time.time() * 1000))) / 1000
            bx = m + cw - 14 * s
            if ended:
                bw = 28 * s
                self._button("close", bx - bw, oy - 14 * s, bw, 28 * s, "✕", argb("ffffff", 0), argb(MUTED), 14 * s)
                bx -= bw + 6 * s
            else:
                bw = 64 * s
                hov = self.hover == "stop"
                self._button("stop", bx - bw, oy - 14 * s, bw, 28 * s, "■  Stop",
                             argb("3a2220" if hov else "2a1c1b"), argb("ff6a5c"), 12 * s, c)
                bx -= bw + 8 * s
            if not ended:
                c.text(f"{elapsed:.1f}s", bx - 52 * s, oy - 10 * s, 52 * s, 20 * s, 12 * s, argb(FAINT), align=2,
                       family="Cascadia Mono")
            if "close" in self.buttons:
                x, y, w, h = self.buttons["close"]
                c.line(x + 9 * s, y + 9 * s, x + w - 9 * s, y + h - 9 * s, argb(MUTED), 1.8 * s)
                c.line(x + w - 9 * s, y + 9 * s, x + 9 * s, y + h - 9 * s, argb(MUTED), 1.8 * s)
            # expansion
            y = m + head
            if confirm:
                c.rounded(m + 12 * s, y, cw - 24 * s, extra - 12 * s, 12 * s, fill=argb("23170f"),
                          stroke=argb(ACCENT, 110), width=1 * s)
                ix = m + 26 * s
                c.text("Allow this step?", ix, y + 10 * s, cw - 52 * s, 18 * s, 12.5 * s, argb(ACCENT), bold=True)
                c.text(confirm.get("text", ""), ix, y + 31 * s, cw - 52 * s, 20 * s, 13 * s, argb(FG), bold=True)
                c.text(confirm.get("reason", ""), ix, y + 52 * s, cw - 52 * s, 18 * s, 11.5 * s, argb(MUTED))
                left = max(0.0, 1 - (time.time() * 1000 - confirm.get("at", 0)) / (confirm.get("timeoutS", 30) * 1000))
                by = y + extra - 56 * s
                aw, sw = 78 * s, 66 * s
                ax = m + cw - 26 * s - aw
                hov_a, hov_s = self.hover == "allow", self.hover == "skip"
                c.rounded(ax, by, aw, 30 * s, 9 * s,
                          fill=argb("ff8a45" if hov_a else ACCENT))
                c.text("Allow", ax, by, aw, 30 * s, 12.5 * s, argb(ACCENT_INK), bold=True, align=1)
                self.buttons["allow"] = (ax, by, aw, 30 * s)
                kx = ax - 8 * s - sw
                c.rounded(kx, by, sw, 30 * s, 9 * s, fill=argb("273142" if hov_s else SURFACE_2), stroke=argb("ffffff", 30))
                c.text("Skip", kx, by, sw, 30 * s, 12.5 * s, argb(FG), bold=True, align=1)
                self.buttons["skip"] = (kx, by, sw, 30 * s)
                c.rounded(m + 20 * s, y + extra - 24 * s, (cw - 40 * s) * left, 2.5 * s, 1.25 * s, fill=argb(ACCENT, 200))
            elif ended and (t.get("summary") or t.get("error")):
                ok = status == "done"
                msg = t.get("summary") if ok else (t.get("error") or t.get("summary"))
                c.rounded(m + 12 * s, y, cw - 24 * s, 30 * s, 9 * s, fill=argb("15261c" if ok else "2c1616"))
                c.text(msg or "", m + 24 * s, y, cw - 48 * s, 30 * s, 12.5 * s, argb(FG))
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
        self.x = self.y = 0.0
        self.frm = self.to = (0.0, 0.0)
        self.t0, self.dur = 0.0, 0.0
        self.label = ""
        self.label_w = 0.0
        self.thinking = False
        self.key = None
        self.rippled: set = set()
        self.ripple_t0 = 0.0
        self.ended_t0 = 0.0
        self._measure = None

    def create(self, hinst, proc) -> None:
        cls = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, proc, 0, 0, hinst, None, None, None, None, "SkyhandPointer", None)
        user32.RegisterClassExW(ctypes.byref(cls))
        self.hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT,
                                           "SkyhandPointer", "", WS_POPUP, 0, 0, 10, 10, None, None, hinst, None)
        if os.environ.get("SKYHAND_CARD_IN_CAPTURE") != "1":
            user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)

    def update(self, snapshot: dict) -> None:
        t = snapshot.get("task")
        if not t or not snapshot.get("prefs", {}).get("cursor", True):
            self.hide()
            return
        steps = [s for s in t.get("steps", []) if s.get("kind") == "action" and s.get("gx") is not None]
        if not steps:
            return
        step = steps[-1]
        now = time.monotonic()
        key = (t.get("id"), step.get("id"))
        if key != self.key:
            self.key = key
            if not self.visible:
                pt = POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                self.x, self.y = float(pt.x), float(pt.y)
            self.frm, self.to = (self.x, self.y), (float(step["gx"]), float(step["gy"]))
            dist = math.hypot(self.to[0] - self.x, self.to[1] - self.y)
            self.t0, self.dur = now, min(0.45, max(0.16, dist / (2600 * self.s)))
            self.set_label(step.get("label") or "")
            self.ended_t0 = 0.0
        if step.get("status") == "done" and step.get("verb") in self.CLICKS and key not in self.rippled:
            self.rippled.add(key)
            self.ripple_t0 = max(now, self.t0 + self.dur)
        self.thinking = t.get("status") == "thinking"
        if t.get("endedAt") and not self.ended_t0:
            self.ended_t0 = now
        if not self.visible:
            self.visible = True
            user32.SetTimer(self.hwnd, 2, 16, None)
            self.draw()
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)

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
        self.key = None

    def tick(self) -> None:
        if not self.visible:
            return
        now = time.monotonic()
        if self.ended_t0 and now - self.ended_t0 > 1.6:
            self.hide()
            return
        k = 1.0 if self.dur <= 0 else min(1.0, (now - self.t0) / self.dur)
        e = 1 - (1 - k) ** 3  # ease out
        self.x = self.frm[0] + (self.to[0] - self.frm[0]) * e
        self.y = self.frm[1] + (self.to[1] - self.frm[1]) * e
        self.draw(now)

    def draw(self, now: float | None = None) -> None:
        now = now or time.monotonic()
        s = self.s
        pad = 24 * s
        moving = now - self.t0 < self.dur
        bx = by = 0.0
        if self.thinking and not moving:  # a small figure eight: it is thinking, not stuck
            ph = (now % 1.6) / 1.6 * 2 * math.pi
            bx, by = math.sin(ph) * 2.2 * s, math.sin(ph * 2) * 1.2 * s
        alpha = 1.0
        if self.ended_t0:
            alpha = max(0.0, 1 - max(0.0, now - self.ended_t0 - 1.0) / 0.6)
        show_label = bool(self.label) and not self.thinking and not self.ended_t0
        lw = self.label_w + 22 * s if show_label else 0
        W = round(pad + 24 * s + max(lw, 0) + pad)
        H = round(pad + 26 * s + (28 * s if show_label else 0) + pad)
        c = Canvas(W, H)
        try:
            tx, ty = pad + bx, pad + by  # the tip
            rp = now - self.ripple_t0 if self.ripple_t0 else 99
            if 0 <= rp < 0.45:
                q = rp / 0.45
                c.arc(tx, ty, (5 + 15 * q) * s, 0, 360, argb(ACCENT, int(200 * (1 - q) * alpha)), 2 * s)
            k = 1.5 * s
            pts = [(tx + (px - 5.5) * k, ty + (py - 3.2) * k) for px, py in MARK]
            c.polygon([(x + 1 * s, y + 2 * s) for x, y in pts], fill=argb("000000", int(70 * alpha)))
            c.polygon(pts, fill=argb(ACCENT, int(255 * alpha)), stroke=argb("ffffff", int(240 * alpha)), width=1.6 * s)
            if show_label:
                lx, ly = tx + 16 * s, ty + 24 * s
                c.rounded(lx, ly, lw, 24 * s, 12 * s, fill=argb(SURFACE, int(238 * alpha)),
                          stroke=argb("ffffff", int(26 * alpha)), width=1)
                c.text(self.label, lx, ly, lw, 24 * s, 12.5 * s, argb(FG, int(255 * alpha)), bold=True, align=1)
            pt = POINT(round(self.x - pad), round(self.y - pad))
            size, src = SIZE(W, H), POINT(0, 0)
            blend = BLENDFUNCTION(0, 0, 255, AC_SRC_ALPHA)
            screen = user32.GetDC(None)
            user32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(pt), ctypes.byref(size), c.dc, ctypes.byref(src), 0,
                                       ctypes.byref(blend), ULW_ALPHA)
            user32.ReleaseDC(None, screen)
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
                    self.pointer.tick()
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wp, lp)
            if msg == WM_CALL:
                while not self.calls.empty():
                    self.calls.get_nowait()()
                return 0
            if msg == WM_STATE:
                snap = self._last_state
                if snap:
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
                self.orb.tick()
                return 0
            if msg == WM_LBUTTONUP:
                self.orb.click(x, y)
                return 0
            if msg == WM_RBUTTONUP:
                self._show_edge("")
                return 0
            if msg == WM_MOUSEMOVE:
                h = self.orb.hit(x, y)
                if h != self.orb.hover:
                    self.orb.hover = h
                return 0
            if msg == WM_SETCURSOR:
                user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(IDC_HAND if self.orb.hover else IDC_ARROW)))
                return 1
            if msg == 0x0021:  # WM_MOUSEACTIVATE: never take focus from the app you're working in
                return 3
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
        w, h = round(460 * s), round(min(780 * s, (wa.bottom - wa.top) - 80 * s))
        x, y = wa.right - w - round(24 * s), wa.top + round(40 * s)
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
        if user32.GetForegroundWindow() != hwnd:
            # Still refused: put it on top anyway (topmost, then back to normal so it can sit behind later).
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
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
        if wake:
            self.call_app(lambda app: app.voice_wait_for_wake())
        if not self.background or not ready:
            self._opened()
        elif wake:
            self._tray(NIM_MODIFY, "Skyhand", "Say \u201cHey Sky\u201d and what to do.", "Skyhand is listening")
        else:
            self._tray(NIM_MODIFY, "Skyhand", f"Press {self.hotkey.title()} to type, or {self.voice_hotkey.title()} to talk.", "Skyhand is ready")

        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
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
