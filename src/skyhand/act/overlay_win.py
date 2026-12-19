"""Skyhand's own floating windows (the pill, the progress card) never take Skyhand's own clicks:
they let them through, for a moment, to the app underneath. They stay visible throughout."""
from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes

GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT = -20, 0x80000, 0x20

_lock = threading.Lock()
_until: dict[int, float] = {}
_user32 = None


def _u():
    global _user32
    if _user32 is None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.WindowFromPoint.restype, u.WindowFromPoint.argtypes = wintypes.HWND, [wintypes.POINT]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowLongPtrW.restype, u.GetWindowLongPtrW.argtypes = ctypes.c_ssize_t, [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        _user32 = u
    return _user32


def let_through(x: float, y: float, seconds: float = 0.25) -> bool:
    """Make Skyhand's own overlay at this screen point pass clicks on. True when there was one."""
    u, found = _u(), False
    with _lock:
        until = time.monotonic() + seconds
        for h in _until:  # already passing clicks on: stay so until this click is over
            _until[h] = max(_until[h], until)
        for _ in range(3):  # the card can lie over the pill
            top = u.WindowFromPoint(wintypes.POINT(round(x), round(y)))
            if not top:
                break
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(top, ctypes.byref(pid))
            ex = u.GetWindowLongPtrW(top, GWL_EXSTYLE)
            if pid.value != os.getpid() or not ex & WS_EX_LAYERED or ex & WS_EX_TRANSPARENT:
                break
            u.SetWindowLongPtrW(top, GWL_EXSTYLE, ex | WS_EX_TRANSPARENT)
            _until[top] = until
            _restore_later(top, seconds)
            found = True
    return found


def _restore_later(hwnd: int, seconds: float) -> None:
    t = threading.Timer(seconds, _restore, (hwnd,))
    t.daemon = True
    t.start()


def _restore(hwnd: int) -> None:
    u = _u()
    with _lock:
        left = _until.get(hwnd, 0.0) - time.monotonic()
        if left > 0:
            return _restore_later(hwnd, left)
        _until.pop(hwnd, None)
        u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & ~WS_EX_TRANSPARENT)
