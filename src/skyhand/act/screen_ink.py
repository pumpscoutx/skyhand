"""Drawing on the screen itself: circles, boxes, arrows, labels and strokes over whatever is in front, in a
see-through window that clicks and keys pass straight through (it never takes the keyboard). Shapes fade by
themselves. Nothing under them is pressed or changed: this only shows.

Windows only: one layered window over the whole desktop, painted from a Pillow image with per-pixel transparency.
"""
from __future__ import annotations

import ctypes
import math
import queue
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field

BLUE = (66, 133, 255)
RED = (234, 67, 53)
YELLOW = (251, 188, 5)
GREEN = (52, 168, 83)
COLORS = {"blue": BLUE, "red": RED, "yellow": YELLOW, "green": GREEN, "white": (255, 255, 255), "black": (20, 20, 20)}
FADE_S = 0.4
DEFAULT_TTL_S = 6.0
MAX_TTL_S = 120.0


@dataclass
class Shape:
    kind: str  # circle, rect, arrow, line, label, pen, marker
    points: list[tuple[float, float]]  # screen pixels; circle: centre and a point on its edge
    text: str = ""
    color: tuple[int, int, int] = RED
    width: int = 5
    until: float = field(default_factory=lambda: time.monotonic() + DEFAULT_TTL_S)


def render(shapes: list[Shape], size: tuple[int, int], origin: tuple[int, int]):
    """The shapes on a transparent picture of the desktop's size (origin: its top left on screen)."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    ox, oy = origin
    try:
        font = ImageFont.truetype("segoeuib.ttf", 26)
    except OSError:
        font = ImageFont.load_default()
    for s in shapes:
        pts = [(x - ox, y - oy) for x, y in s.points]
        c = s.color + (255,)
        if s.kind == "circle" and len(pts) >= 2:
            (cx, cy), (ex, ey) = pts[0], pts[1]
            r = math.hypot(ex - cx, ey - cy)
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=c, width=s.width)
        elif s.kind == "ellipse" and len(pts) >= 2:  # centre, and a corner of the box it fits
            (cx, cy), (ex, ey) = pts[0], pts[1]
            rx, ry = abs(ex - cx), abs(ey - cy)
            d.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), outline=c, width=s.width)
        elif s.kind == "rect" and len(pts) >= 2:
            (x1, y1), (x2, y2) = pts[0], pts[1]
            d.rounded_rectangle((min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)), radius=8, outline=c, width=s.width)
        elif s.kind in ("arrow", "line") and len(pts) >= 2:
            d.line(pts[:2], fill=c, width=s.width)
            if s.kind == "arrow":
                (x1, y1), (x2, y2) = pts[0], pts[1]
                a, head = math.atan2(y2 - y1, x2 - x1), 10 + 3 * s.width
                d.polygon([(x2, y2), (x2 - head * math.cos(a - 0.45), y2 - head * math.sin(a - 0.45)),
                           (x2 - head * math.cos(a + 0.45), y2 - head * math.sin(a + 0.45))], fill=c)
        elif s.kind in ("pen", "marker") and len(pts) >= 2:
            w, fill = (s.width, c) if s.kind == "pen" else (s.width * 4, s.color + (110,))
            d.line(pts, fill=fill, width=w, joint="curve")
        elif s.kind == "label" and pts and s.text:
            x, y = pts[0]
            box = d.textbbox((x, y), s.text, font=font)
            pad = 8
            d.rounded_rectangle((box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad), radius=8,
                                fill=(255, 255, 255, 235), outline=c, width=3)
            d.text((x, y), s.text, font=font, fill=(20, 20, 20, 255))
    return img


class _Win:
    """The layered window and its thread. All drawing goes through its queue."""

    def __init__(self) -> None:
        self.q: queue.Queue = queue.Queue()
        self.shapes: list[Shape] = []
        self.hwnd = None
        self.ready = threading.Event()
        self.shown_alpha = -1
        self.dirty = False
        threading.Thread(target=self._run, daemon=True, name="screen-ink").start()
        self.ready.wait(3.0)

    def _run(self) -> None:
        u, g, k = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self._proc = WNDPROC(lambda h, m, w, l: u.DefWindowProcW(h, m, w, l))

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]

        k.GetModuleHandleW.restype = wintypes.HMODULE
        inst = k.GetModuleHandleW(None)
        wc = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, self._proc, 0, 0, inst, None, None, None, None,
                         "SkyhandInk", None)
        u.RegisterClassExW(ctypes.byref(wc))
        self.vx, self.vy = u.GetSystemMetrics(76), u.GetSystemMetrics(77)
        self.vw, self.vh = u.GetSystemMetrics(78), u.GetSystemMetrics(79)
        ex = 0x80000 | 0x20 | 0x8 | 0x80 | 0x08000000  # layered, transparent, topmost, tool window, no activate
        u.CreateWindowExW.restype = wintypes.HWND
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                      wintypes.HINSTANCE, wintypes.LPVOID]
        self.hwnd = u.CreateWindowExW(ex, "SkyhandInk", "Skyhand drawing", 0x80000000, self.vx, self.vy, self.vw,
                                      self.vh, None, None, inst, None)
        u.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p, wintypes.HDC,
                                          ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        g.DeleteDC.argtypes = [wintypes.HDC]
        g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.UINT]
        u.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        self.u, self.g = u, g
        self.ready.set()
        msg = wintypes.MSG()
        u.SetTimer(self.hwnd, 1, 30, None)
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0113:  # WM_TIMER
                self._tick()
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))

    def _tick(self) -> None:
        while True:
            try:
                op, arg = self.q.get_nowait()
            except queue.Empty:
                break
            if op == "add":
                self.shapes.extend(arg)
            elif op == "clear":
                self.shapes = []
            self.dirty = True
        now = time.monotonic()
        kept = [s for s in self.shapes if s.until > now]
        if len(kept) != len(self.shapes):
            self.shapes, self.dirty = kept, True
        if not self.shapes:
            if self.shown_alpha != 0:
                self.u.ShowWindow(self.hwnd, 0)
                self.shown_alpha = 0
            return
        left = max(s.until for s in self.shapes) - now  # the whole layer fades when the last shape is going
        alpha = 255 if left > FADE_S else max(1, int(255 * left / FADE_S))
        if self.dirty:
            self._paint(alpha)
            self.dirty = False
        elif alpha != self.shown_alpha:
            self._blend(alpha)

    def _paint(self, alpha: int) -> None:
        img = render(self.shapes, (self.vw, self.vh), (self.vx, self.vy))
        data = img.convert("RGBa").tobytes("raw", "BGRa")  # premultiplied, as Windows wants it

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]

        u, g = self.u, self.g
        g.CreateCompatibleDC.restype = wintypes.HDC
        g.CreateCompatibleDC.argtypes = [wintypes.HDC]
        g.CreateDIBSection.restype = wintypes.HBITMAP
        g.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                       wintypes.HANDLE, wintypes.DWORD]
        g.SelectObject.restype = wintypes.HGDIOBJ
        g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        u.GetDC.restype = wintypes.HDC
        screen = u.GetDC(None)
        mem = g.CreateCompatibleDC(screen)
        bih = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), self.vw, -self.vh, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bmp = g.CreateDIBSection(mem, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, data, len(data))
        old = g.SelectObject(mem, bmp)
        if self._ulw(screen, mem, alpha):
            if self.shown_alpha <= 0:
                u.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
                u.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)  # topmost, no move/size/activate
            self.shown_alpha = alpha
        g.SelectObject(mem, old)
        g.DeleteObject(bmp)
        g.DeleteDC(mem)
        u.ReleaseDC(None, screen)

    def _ulw(self, screen, mem, alpha: int) -> bool:
        class BLEND(ctypes.Structure):
            _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte), ("fmt", ctypes.c_ubyte)]

        pt, size, src = wintypes.POINT(self.vx, self.vy), wintypes.SIZE(self.vw, self.vh), wintypes.POINT(0, 0)
        blend = BLEND(0, 0, alpha, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
        return bool(self.u.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(pt), ctypes.byref(size), mem,
                                               ctypes.byref(src), 0, ctypes.byref(blend), 2))  # ULW_ALPHA

    def _blend(self, alpha: int) -> None:
        class BLEND(ctypes.Structure):
            _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte), ("fmt", ctypes.c_ubyte)]

        blend = BLEND(0, 0, alpha, 1)
        if self.u.UpdateLayeredWindow(self.hwnd, None, None, None, None, None, 0, ctypes.byref(blend), 2):
            self.shown_alpha = alpha


_win: _Win | None = None
_lock = threading.Lock()


def _get() -> _Win | None:
    global _win
    if sys.platform != "win32":
        return None
    with _lock:
        if _win is None:
            _win = _Win()
        return _win if _win.hwnd else None


def draw(shapes: list[Shape]) -> bool:
    """Show these shapes (each fades at its own time). False where the screen can't be drawn on."""
    w = _get()
    if w is None:
        return False
    w.q.put(("add", list(shapes)))
    return True


def clear() -> bool:
    w = _get()
    if w is None:
        return False
    w.q.put(("clear", None))
    return True


def handle() -> int | None:
    """The drawing window (left out of what Skyhand reads and clicks)."""
    return _win.hwnd if _win is not None else None
