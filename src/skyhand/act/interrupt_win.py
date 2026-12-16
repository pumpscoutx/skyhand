"""Windows twin of interrupt.py: real user input pauses the agent, Esc x2 kills.

Low-level keyboard and mouse hooks (WH_KEYBOARD_LL / WH_MOUSE_LL) that only
watch: every event is passed on unchanged with CallNextHookEx. Input we sent
ourselves carries OUR_TAG in dwExtraInfo and is ignored. No permission
prompt is needed on Windows.
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

from ..safety.killswitch import KillSwitch
from .interrupt import ESC_KEYCODE, UserInputMonitor
from .quartz import OUR_TAG

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_QUIT = 0x0012
VK_ESCAPE = 0x1B
KEY_DOWN_MSGS = {0x0100, 0x0104}  # WM_KEYDOWN, WM_SYSKEYDOWN
MOUSE_MSGS = {
    0x0200: "mouse_move",
    0x0201: "mouse_down", 0x0204: "mouse_down", 0x0207: "mouse_down",
    0x020A: "scroll", 0x020E: "scroll",
}

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


def classify_key(msg: int, vk: int, extra: int) -> tuple[str, int | None, bool] | None:
    """(kind, mac-style keycode for Esc, tagged) for a keyboard hook message."""
    if msg not in KEY_DOWN_MSGS:
        return None
    return "key_down", (ESC_KEYCODE if vk == VK_ESCAPE else None), extra == OUR_TAG


def classify_mouse(msg: int, extra: int) -> tuple[str, None, bool] | None:
    kind = MOUSE_MSGS.get(msg)
    return None if kind is None else (kind, None, extra == OUR_TAG)


class WinUserInputMonitor(UserInputMonitor):
    """Same API as UserInputMonitor (start, stop, idle_for, handle, error)."""

    def __init__(self, killswitch: KillSwitch, on_user_input=None, on_kill=None):
        super().__init__(killswitch, on_user_input, on_kill)
        self._tid: int | None = None
        self._procs = ()  # keep the C callbacks alive

    def _run(self) -> None:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        except OSError as exc:
            self.error = f"user32 unavailable: {exc}"
            self._ready.set()
            return
        user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.restype = LRESULT
        user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
        user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        def safe_handle(res) -> None:
            if res is None:
                return
            try:
                self.handle(*res)
            except Exception:
                pass  # never let a bug block the user's input

        def on_key(code, wparam, lparam):
            if code == 0:
                info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                safe_handle(classify_key(wparam, info.vkCode, info.dwExtraInfo))
            return user32.CallNextHookEx(None, code, wparam, lparam)

        def on_mouse(code, wparam, lparam):
            if code == 0:
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                safe_handle(classify_mouse(wparam, info.dwExtraInfo))
            return user32.CallNextHookEx(None, code, wparam, lparam)

        kp, mp = HOOKPROC(on_key), HOOKPROC(on_mouse)
        self._procs = (kp, mp)
        module = kernel32.GetModuleHandleW(None)
        hooks = [user32.SetWindowsHookExW(WH_KEYBOARD_LL, kp, module, 0),
                 user32.SetWindowsHookExW(WH_MOUSE_LL, mp, module, 0)]
        if not all(hooks):
            self.error = f"could not install input hooks (error {ctypes.get_last_error()})"
            for h in hooks:
                if h:
                    user32.UnhookWindowsHookEx(h)
            self._ready.set()
            return
        self._tid = kernel32.GetCurrentThreadId()
        self._ready.set()
        msg = wintypes.MSG()
        try:  # hooks are serviced by this thread's message loop
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            for h in hooks:
                user32.UnhookWindowsHookEx(h)

    def start(self) -> "WinUserInputMonitor":
        self._thread = threading.Thread(target=self._run, name="skyhand-input-hook", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)
        return self

    def stop(self) -> None:
        if self._tid is not None:
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            self._tid = None
