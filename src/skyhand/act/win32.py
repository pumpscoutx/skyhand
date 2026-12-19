"""Live input injection on Windows with SendInput. Only used with --live.

Every event we send carries OUR_TAG in dwExtraInfo, so the low-level hooks
in `interrupt_win.py` can tell agent input from user input (the same job
kCGEventSourceUserData does on macOS).

Coordinates are physical pixels in the virtual desktop (the process is made
per-monitor DPI aware), matching what `capture.displays` reports on Windows.

Key events arrive with canonical key names (see keys.py). Modifier flags on
events are ignored here: on Windows a modifier only counts if it is really
down, and the planner already sends explicit key_down/key_up for modifiers.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from ..osinfo import ensure_dpi_aware
from .events import OSEvent
from .keys import WINDOWS_VK
from .quartz import OUR_TAG

# Canonical key name -> Windows virtual-key code (pure data in keys.py).
# Single characters not in it go through VkKeyScanW, which follows the active
# keyboard layout.
VK = WINDOWS_VK
# Keys that need KEYEVENTF_EXTENDEDKEY or apps see the numpad twin.
EXTENDED = {0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B, 0x5C, 0xA3, 0xA5, 0x2D}

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_VIRTUALDESK = 0x1, 0x8000, 0x4000
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x0800, 0x1000
WHEEL_DELTA = 120
BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def mouse_input(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    i = INPUT(type=INPUT_MOUSE)
    i.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, OUR_TAG)
    return i


def key_input(vk: int, up: bool, scan: int = 0, unicode: bool = False) -> INPUT:
    i = INPUT(type=INPUT_KEYBOARD)
    flags = KEYEVENTF_KEYUP if up else 0
    if unicode:
        flags |= KEYEVENTF_UNICODE
        vk = 0
    elif vk in EXTENDED:
        flags |= KEYEVENTF_EXTENDEDKEY
    i.ki = KEYBDINPUT(vk, scan, flags, 0, OUR_TAG)
    return i


def normalize_abs(x: float, y: float, vx: int, vy: int, vw: int, vh: int) -> tuple[int, int]:
    """Virtual-desktop pixel -> SendInput's 0..65535 absolute range."""
    def axis(p: float, start: int, size: int) -> int:
        px = min(max(int((p - start + 0.5) // 1), 0), max(size - 1, 0))
        # The middle of the pixel: Windows rounds down, so its edge can land on the one before.
        return min(((2 * px + 1) * 65536) // (2 * max(size, 1)), 65535)

    return axis(x, vx, vw), axis(y, vy, vh)


def utf16_units(text: str) -> list[int]:
    raw = text.encode("utf-16-le")
    return [int.from_bytes(raw[i : i + 2], "little") for i in range(0, len(raw), 2)]


class Win32Backend:
    name = "win32"

    def __init__(self) -> None:
        ensure_dpi_aware()
        self.user32 = u = ctypes.WinDLL("user32", use_last_error=True)
        u.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
        u.SendInput.restype = wintypes.UINT
        u.GetSystemMetrics.argtypes = (ctypes.c_int,)
        u.VkKeyScanW.argtypes = (wintypes.WCHAR,)
        u.VkKeyScanW.restype = ctypes.c_short
        u.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
        u.MapVirtualKeyW.restype = wintypes.UINT
        u.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
        self.down_vks: dict[str, tuple[int, bool]] = {}  # key -> (vk, we added shift)

    # -- low level
    def _send(self, *inputs: INPUT) -> None:
        arr = (INPUT * len(inputs))(*inputs)
        sent = self.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
        if sent != len(inputs):
            # UIPI: Windows blocks input into windows of a higher integrity
            # level (an app run as administrator) unless we are elevated too.
            raise OSError(ctypes.get_last_error(), "SendInput was blocked (is the target app running as administrator?)")

    def _virtual_screen(self) -> tuple[int, int, int, int]:
        g = self.user32.GetSystemMetrics
        return g(SM_XVIRTUALSCREEN), g(SM_YVIRTUALSCREEN), g(SM_CXVIRTUALSCREEN), g(SM_CYVIRTUALSCREEN)

    def _cursor(self) -> tuple[float, float]:
        p = wintypes.POINT()
        self.user32.GetCursorPos(ctypes.byref(p))
        return float(p.x), float(p.y)

    def _move(self, x: float, y: float) -> None:
        nx, ny = normalize_abs(x, y, *self._virtual_screen())
        self._send(mouse_input(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny))

    def vk_for(self, key: str) -> tuple[int, bool]:
        """(virtual key, needs shift) for a canonical key name on the active layout."""
        if key in VK:
            return VK[key], False
        if len(key) == 1:
            res = self.user32.VkKeyScanW(key)
            if res == -1:
                raise ValueError("unavailable key in active layout")
            vk, shift_state = res & 0xFF, (res >> 8) & 0xFF
            if shift_state & ~1:  # needs Ctrl or Alt (AltGr) on this layout: type it instead
                raise ValueError("key needs AltGr on this layout; use type instead")
            return vk, bool(shift_state & 1)
        raise ValueError(f"key {key!r} is not available on Windows")

    def _key(self, vk: int, up: bool) -> INPUT:
        return key_input(vk, up, scan=self.user32.MapVirtualKeyW(vk, 0))

    def _through(self, seconds: float) -> None:
        """Skyhand's pill may float over the target: its own clicks go to the app underneath."""
        from .overlay_win import let_through

        try:
            let_through(*self._cursor(), seconds)
        except OSError:
            pass

    # -- public
    def post(self, e: OSEvent) -> None:
        if e.kind == "sleep":
            time.sleep(e.ms / 1000.0)
            return
        if e.kind in {"mouse_move", "mouse_drag"}:
            if e.x is not None:
                self._move(e.x, e.y)
            return
        if e.kind in {"mouse_down", "mouse_up"}:
            if e.x is not None and (e.x, e.y) != self._cursor():
                self._move(e.x, e.y)
            down_flag, up_flag = BUTTONS[e.button]
            self._through(0.4)
            self._send(mouse_input(down_flag if e.kind == "mouse_down" else up_flag))
            return
        if e.kind == "key_down":
            vk, shift = self.vk_for(e.key)
            shift = shift and "shift" not in self.down_vks and "rightshift" not in self.down_vks
            seq = ([self._key(VK["shift"], False)] if shift else []) + [self._key(vk, False)]
            self._send(*seq)
            self.down_vks[e.key] = (vk, shift)
            return
        if e.kind == "key_up":
            # A key goes up with the code it went down with.
            vk, shift = self.down_vks.pop(e.key, None) or (self.vk_for(e.key)[0], False)
            seq = [self._key(vk, True)] + ([self._key(VK["shift"], True)] if shift else [])
            self._send(*seq)
            return
        if e.kind == "unicode":
            seq = []
            for unit in utf16_units(e.text or ""):
                if unit == 0x0A:  # newline: a real Return, which every app understands
                    seq += [self._key(VK["return"], False), self._key(VK["return"], True)]
                else:
                    seq += [key_input(0, False, unit, unicode=True), key_input(0, True, unit, unicode=True)]
            if seq:
                self._send(*seq)
            time.sleep(0.004)
            return
        if e.kind == "scroll":
            self._through(0.25)
            # events.py uses CGEvent line units: dy > 0 is up, dx > 0 is left.
            # Windows: wheel > 0 is up, hwheel > 0 is right.
            if e.dy:
                self._send(mouse_input(MOUSEEVENTF_WHEEL, data=e.dy * WHEEL_DELTA))
            if e.dx:
                self._send(mouse_input(MOUSEEVENTF_HWHEEL, data=-e.dx * WHEEL_DELTA))
            return
        raise ValueError(f"unknown event kind {e.kind}")
