"""Screenshots for the user: the whole screen, the window in front, or one part of it, saved as a picture in
Windows' own Screenshots folder and put on the clipboard. Whatever Skyhand has drawn on the screen is in it."""
from __future__ import annotations

import ctypes
import io
import sys
import time
import uuid
from ctypes import wintypes
from pathlib import Path

_SCREENSHOTS = "{b7bede81-df94-4682-a7d8-57a52620b86f}"  # FOLDERID_Screenshots


def folder() -> Path:
    """Windows' Screenshots folder (Pictures\\Screenshots, wherever Pictures is), made if missing."""
    p = None
    if sys.platform == "win32":
        try:
            class GUID(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

            u = uuid.UUID(_SCREENSHOTS)
            g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0x8000, None, ctypes.byref(out)) == 0:
                p = Path(out.value)  # (KF_FLAG_CREATE)
                ctypes.windll.ole32.CoTaskMemFree(out)
        except Exception:
            p = None
    p = p or Path.home() / "Pictures" / "Screenshots"
    p.mkdir(parents=True, exist_ok=True)
    return p


def front_window_box() -> tuple[int, int, int, int] | None:
    """The window in front, as the screen shows it (x, y, w, h without its invisible resize border)."""
    if sys.platform != "win32":
        return None
    u = ctypes.windll.user32
    u.GetForegroundWindow.restype = wintypes.HWND
    h = u.GetForegroundWindow()
    if not h:
        return None
    r = wintypes.RECT()
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(h), 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        u.GetWindowRect(wintypes.HWND(h), ctypes.byref(r))
    return (r.left, r.top, r.right - r.left, r.bottom - r.top) if r.right > r.left and r.bottom > r.top else None


def _to_clipboard(img) -> bool:
    if sys.platform != "win32":
        return False
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "BMP")
    data = buf.getvalue()[14:]  # a DIB: the bitmap without its file header
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    k.GlobalAlloc.restype = wintypes.HGLOBAL
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    for _ in range(5):  # another program may hold the clipboard for a moment
        if u.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        u.EmptyClipboard()
        mem = k.GlobalAlloc(0x0002, len(data))
        ptr = k.GlobalLock(mem)
        ctypes.memmove(ptr, data, len(data))
        k.GlobalUnlock(mem)
        return bool(u.SetClipboardData(8, mem))  # CF_DIB
    finally:
        u.CloseClipboard()


def take(box: tuple[int, int, int, int] | None, name: str = "") -> tuple[Path, tuple[int, int], bool]:
    """box: (x, y, w, h) in screen pixels, or None for every screen. -> (file, its size, on the clipboard)."""
    import mss
    from PIL import Image

    with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as grab:
        mon = grab.monitors[0]
        if box is not None:
            x, y, w, h = box
            left, top = max(x, mon["left"]), max(y, mon["top"])
            right, bottom = min(x + w, mon["left"] + mon["width"]), min(y + h, mon["top"] + mon["height"])
            mon = {"left": left, "top": top, "width": max(1, right - left), "height": max(1, bottom - top)}
        shot = grab.grab(mon)
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    stem = "Screenshot " + time.strftime("%Y-%m-%d %H%M%S") + (f" {name}" if name else "")
    stem = "".join(c for c in stem if c not in '<>:"/\\|?*').strip()[:120]
    out = folder() / f"{stem}.png"
    n = 2
    while out.exists():
        out = out.with_name(f"{stem} ({n}).png")
        n += 1
    img.save(out)
    return out, img.size, _to_clipboard(img)
