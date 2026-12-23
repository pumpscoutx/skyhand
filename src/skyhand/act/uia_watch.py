"""Cheap UI change signals on Windows (SetWinEventHook): drop stale element lists without polling UIA."""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes
from typing import Callable

if sys.platform != "win32":
    start = stop = None  # type: ignore[assignment]
else:
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    WINEVENT_OUTOFCONTEXT = 0x0000
    WINEVENT_SKIPOWNPROCESS = 0x0002
    EVENT_SYSTEM_FOREGROUND = 0x0003
    EVENT_OBJECT_MIN = 0x8000
    EVENT_OBJECT_MAX = 0x80FF
    OBJID_WINDOW = 0
    OBJID_CLIENT = -4

    HWINEVENTHOOK = wintypes.HANDLE

    WinEventProcType = ctypes.WINFUNCTYPE(
        None,
        HWINEVENTHOOK,
        wintypes.DWORD,
        wintypes.HWND,
        wintypes.LONG,
        wintypes.LONG,
        wintypes.DWORD,
        wintypes.DWORD,
    )

    class MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM),
            ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD),
            ("pt", wintypes.POINT),
        ]

    user32.SetWinEventHook.restype = HWINEVENTHOOK
    user32.SetWinEventHook.argtypes = [
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HMODULE,
        WinEventProcType,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    user32.UnhookWinEvent.argtypes = [HWINEVENTHOOK]
    user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    user32.GetForegroundWindow.restype = wintypes.HWND

    class UIAWatch:
        """Runs a message loop thread; calls `on_change` (debounced) when the UI in front changes."""

        def __init__(self, on_change: Callable[[], None]) -> None:
            self._on_change = on_change
            self._dirty = False
            self._lock = threading.Lock()
            self._last_ping = 0.0
            self._stop = threading.Event()
            self._hooks: list[HWINEVENTHOOK] = []
            self._proc_ref: WinEventProcType | None = None
            self._thread = threading.Thread(target=self._run, name="uia-watch", daemon=True)

        def start(self) -> None:
            self._thread.start()

        def stop(self) -> None:
            self._stop.set()
            user32.PostThreadMessageW(self._thread.ident or 0, 0x0012, 0, 0)  # WM_QUIT

        def peek_dirty(self) -> bool:
            with self._lock:
                return self._dirty

        def clear_dirty(self) -> None:
            with self._lock:
                self._dirty = False

        def _mark(self, _hwnd: int) -> None:
            now = time.monotonic()
            with self._lock:
                if now - self._last_ping < 0.05:
                    return
                self._last_ping = now
                self._dirty = True
            try:
                self._on_change()
            except Exception:
                pass

        def _callback(self, _hook, event, hwnd, _id_obj, _id_child, _tid, _ms) -> None:
            if not hwnd or self._stop.is_set():
                return
            if event == EVENT_SYSTEM_FOREGROUND:
                self._mark(hwnd)
                return
            if _id_obj not in (OBJID_WINDOW, OBJID_CLIENT, 0):
                return
            front = user32.GetForegroundWindow()
            if not front:
                return
            # Ignore Skyhand's own pill / taskbar noise when another app is meant.
            if hwnd != front and not _is_descendant(front, hwnd):
                return
            self._mark(hwnd)

        def _run(self) -> None:
            self._proc_ref = WinEventProcType(self._callback)
            flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
            for lo, hi in ((EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND), (EVENT_OBJECT_MIN, EVENT_OBJECT_MAX)):
                h = user32.SetWinEventHook(lo, hi, None, self._proc_ref, 0, 0, flags)
                if h:
                    self._hooks.append(h)
            msg = MSG()
            while not self._stop.is_set():
                if user32.GetMessageW(ctypes.byref(msg), None, 0, 0) <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            for h in self._hooks:
                try:
                    user32.UnhookWinEvent(h)
                except Exception:
                    pass
            self._hooks.clear()

    def _is_descendant(root: int, hwnd: int) -> bool:
        seen = 0
        while hwnd and seen < 64:
            if hwnd == root:
                return True
            hwnd = user32.GetParent(hwnd) or 0
            seen += 1
        return False

    user32.GetParent.restype = wintypes.HWND
    user32.GetParent.argtypes = [wintypes.HWND]

    def start(on_change: Callable[[], None]) -> UIAWatch:
        w = UIAWatch(on_change)
        w.start()
        return w