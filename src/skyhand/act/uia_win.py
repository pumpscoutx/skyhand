"""What is on screen on Windows, as a numbered element table (UI Automation).

The planner sees a downscaled screenshot; small text and icons are guesses at
that size (a desktop full of folders, a settings page, a file list). This reads
the window in front through Windows UI Automation instead: each control's type,
name, value and rectangle, the same kind of table the browser lane sends, so
the model can read and count exactly and act by id (`click #12`).

Read only. Password fields never give their value. Only the window in front is
read (the desktop's icons when the desktop is in front), only what is on the
screen, within a time budget so a huge window cannot stall a turn.

Plain ctypes COM, no extra dependency: IUIAutomation is not an IDispatch
interface, so pywin32 cannot drive it, and comtypes would be a new package.
Vtable slots follow UIAutomationClient.h (Windows 7+).
"""
from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass

MAX_READ = 700  # elements read per table (the prompt carries at most 150; a two-month calendar alone holds 250)
BUDGET_S = 0.48  # stop reading after this long: a slow app must not stall the turn

# ControlType id -> the role word the model sees
ROLES = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "textfield", 50005: "link", 50006: "image",
    50007: "listitem", 50008: "list", 50009: "menu", 50011: "menuitem", 50013: "radiobutton", 50015: "slider",
    50016: "spinner", 50018: "tab", 50019: "tabitem", 50020: "text", 50024: "treeitem", 50029: "dataitem",
    50030: "document", 50031: "splitbutton", 50035: "headeritem", 50034: "header", 50023: "tree", 50028: "datagrid",
    50036: "table", 50021: "toolbar", 50026: "group", 50025: "custom", 50032: "window", 50033: "pane",
}
# Containers and decoration: their children are what matters
SKIP_ROLES = {50033, 50026, 50021, 50037, 50038, 50014, 50027, 50022, 50017, 50010, 50025, 50032, 50040}
ACTIONABLE = {50000, 50002, 50003, 50004, 50005, 50007, 50011, 50013, 50015, 50016, 50019, 50024, 50029, 50031, 50035}

DESKTOPS = {"Progman", "WorkerW"}
TRAYS = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
GWL_STYLE, WS_MAXIMIZEBOX, GW_OWNER, SW_MAXIMIZE = -16, 0x10000, 4, 3
WM_SYSCOMMAND, SC_MAXIMIZE = 0x112, 0xF030
GWL_EXSTYLE, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = -20, 0x20, 0x80, 0x08000000

# property ids
P_RECT, P_CTYPE, P_NAME, P_ENABLED, P_PASSWORD, P_ITEMTYPE, P_OFFSCREEN, P_VALUE, P_HAS_KEYBOARD_FOCUS = (
    30001, 30003, 30005, 30010, 30019, 30021, 30022, 30045, 30008)
# A pick-list combo box (typing alone doesn't choose): native ones say their value is read-only;
# Chromium's <select> (Chrome, Edge, Electron) says only that it has no editable text.
P_VALUE_READONLY, P_HAS_TEXT, P_FRAMEWORK = 30046, 30040, 30024
P_HELP, P_DESCRIPTION = 30013, 30159  # what a field without a name says about itself
# What a control can do: press (invoke), expand, select, toggle. A web page's <div onclick> says so here
# even though it is only a "group" (Chrome marks elements with click handlers as invokable).
P_CAN_DO = (30031, 30028, 30036, 30041)
GROUPS = {50026, 50025}  # group, custom: kept only when they can be pressed
WAKE_AGAIN_S = 0.5
FIELDS = {50003, 50004}  # combo box, edit
TREESCOPE_DESCENDANTS = 4
WM_GETOBJECT, OBJID_CLIENT, UIA_ROOT_OBJECT_ID, SMTO_ABORTIFHUNG = 0x003D, -4, -25, 0x0002

# vtable slots
UNK_RELEASE = 2
UIA_ELEMENT_FROM_HANDLE, UIA_CONTROL_VIEW_CONDITION, UIA_CREATE_CACHE_REQUEST = 6, 18, 20
UIA_RAW_VIEW_CONDITION, TREESCOPE_CHILDREN = 17, 2
UIA_CREATE_PROPERTY_CONDITION, UIA_CREATE_AND_CONDITION = 23, 25
UIA_CREATE_PROPERTY_CONDITION_EX, IGNORE_CASE, MATCH_SUBSTRING = 24, 1, 2
CR_ADD_PROPERTY = 3
UIA_ELEMENT_FROM_POINT_BUILD_CACHE = 11
EL_FIND_ALL_BUILD_CACHE, EL_GET_CACHED_PROPERTY_VALUE = 8, 12
EL_CACHED_CONTROL_TYPE, EL_CACHED_NAME, EL_CACHED_IS_ENABLED = 53, 55, 60
EL_CACHED_IS_PASSWORD, EL_CACHED_ITEM_TYPE, EL_CACHED_IS_OFFSCREEN, EL_CACHED_RECT = 67, 69, 70, 75
ARR_LENGTH, ARR_GET = 3, 4
EL_GET_CURRENT_PATTERN_AS, SCROLL_ITEM_PATTERN = 14, 10017
EL_FIND_FIRST, DOCUMENT, TEXT_PATTERN, TEXT_DOCUMENT_RANGE, RANGE_GET_TEXT = 5, 50030, 10014, 7, 12
TEXT_RANGE_FROM_CHILD, EL_CURRENT_NAME, BUTTON = 4, 23, 50000
IID_TEXT = "{32eba289-3583-42c9-9c59-3b6d9a1e9b6a}"
IID_SCROLL_ITEM = "{b488300f-d015-4f19-9c29-bb595e3645ef}"
UIA_ELEMENT_FROM_POINT, UIA_CONTROL_VIEW_WALKER, WALKER_PARENT = 7, 14, 3
RANGE_VALUE_PATTERN, IID_RANGE_VALUE = 10003, "{59213f4f-7346-49e5-b120-80555987a148}"
EL_GET_CURRENT_PROPERTY_VALUE, EL_CURRENT_NAME = 10, 23  # IUIAutomationElement slots
# (pattern id, interface, its first method's slot: Invoke / Toggle / Select / Expand), most specific first
PRESS_PATTERNS = ((10015, "{94cf8058-9b8d-4ab9-8bfd-4cd0a33c8c70}", 3, "toggled"),
                  (10010, "{a8efa66a-0fda-421a-9194-38021f3578ea}", 3, "selected"),
                  (10000, "{fb377fbe-8ea6-46d5-9c73-6499642d3059}", 3, "pressed"),
                  (10005, "{619be086-1f4e-4ee4-bafa-210128738730}", 3, "opened"))
RV_SET, RV_VALUE, RV_READ_ONLY, RV_MAX, RV_MIN = 3, 4, 5, 6, 7


def tidy_text(text: str) -> str:
    """Page text without the marks that stand for pictures, and without empty lines."""
    lines = (" ".join(l.replace("\ufffc", " ").split()) for l in text.replace("\r", "\n").split("\n"))
    return "\n".join(l for l in lines if l)


def plain_name(name: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in (name or "").casefold()).split())


class GUID(ctypes.Structure):
    _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, s: str) -> "GUID":
        h = s.strip("{}").replace("-", "")
        return cls(int(h[:8], 16), int(h[8:12], 16), int(h[12:16], 16),
                   (ctypes.c_ubyte * 8)(*bytes.fromhex(h[16:])))


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("p", ctypes.c_void_p), ("p2", ctypes.c_void_p)]


CLSID_CUIAutomation = "{FF48DBA4-60EF-4201-AA87-54103EEF594E}"
IID_IUIAutomation = "{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}"
VT_BSTR = 8
VT_BOOL = 11


@dataclass
class Element:
    role: str
    name: str
    value: str
    x: int  # screen pixels
    y: int
    w: int
    h: int
    enabled: bool
    actionable: bool
    focused: bool = False


def _call(obj, slot: int, *args, argtypes=()):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vtbl[slot])
    return fn(obj, *args)


def _release(obj) -> None:
    if obj:
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[UNK_RELEASE])(obj)


class _Reader:
    """One COM thread owns the IUIAutomation object; reads run there in turn."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._local = threading.local()
        self.ole = ctypes.WinDLL("ole32")
        self.oleaut = ctypes.WinDLL("oleaut32")
        self.user32 = ctypes.WinDLL("user32")
        self.oleaut.SysFreeString.argtypes = [ctypes.c_void_p]
        self.oleaut.VariantClear.argtypes = [ctypes.POINTER(VARIANT)]
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.FindWindowW.restype = wintypes.HWND
        self.user32.WindowFromPoint.restype = wintypes.HWND
        self.user32.WindowFromPoint.argtypes = [wintypes.POINT]
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        self.user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]

    def _uia(self):
        uia = getattr(self._local, "uia", None)
        if uia:
            return uia
        self.ole.CoInitializeEx(None, 0x2)  # apartment threaded, once per thread
        # Rectangles in real screen pixels (what the capture uses), not scaled for 125% or 150%.
        self.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        out = ctypes.c_void_p()
        clsid, iid = GUID.parse(CLSID_CUIAutomation), GUID.parse(IID_IUIAutomation)
        hr = self.ole.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(out))
        if hr != 0 or not out:
            raise OSError(f"UI Automation is unavailable (0x{hr & 0xFFFFFFFF:08x})")
        self._local.uia = out
        return out

    def _bstr(self, el, slot: int) -> str:
        b = ctypes.c_void_p()
        if _call(el, slot, ctypes.byref(b), argtypes=(ctypes.POINTER(ctypes.c_void_p),)) != 0 or not b:
            return ""
        try:
            return ctypes.wstring_at(b.value)
        finally:
            self.oleaut.SysFreeString(b)

    def _int(self, el, slot: int) -> int:
        v = ctypes.c_int()
        _call(el, slot, ctypes.byref(v), argtypes=(ctypes.POINTER(ctypes.c_int),))
        return v.value

    def _value(self, el, pid: int = P_VALUE) -> str:
        v = VARIANT()
        if _call(el, EL_GET_CACHED_PROPERTY_VALUE, pid, ctypes.byref(v),
                 argtypes=(ctypes.c_int, ctypes.POINTER(VARIANT))) != 0:
            return ""
        try:
            return ctypes.wstring_at(v.p) if v.vt == VT_BSTR and v.p else ""
        finally:
            self.oleaut.VariantClear(ctypes.byref(v))

    def _flag(self, el, pid: int) -> bool:
        v = VARIANT()
        if _call(el, EL_GET_CACHED_PROPERTY_VALUE, pid, ctypes.byref(v),
                 argtypes=(ctypes.c_int, ctypes.POINTER(VARIANT))) != 0:
            return False
        try:
            return v.vt == VT_BOOL and bool((v.p or 0) & 0xFFFF)
        finally:
            self.oleaut.VariantClear(ctypes.byref(v))

    def _wake_web(self, hwnd: int) -> None:
        """Chrome, Edge and Electron build a page's accessibility tree only once a screen reader
        asks the page's own window for it; until then the page is missing from the read (its
        links, fields and buttons). Ask each page window, as a screen reader would, and again while its
        page is still missing: one that was busy or covered when asked never heard it."""
        found: list[int] = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        def each(child, _):
            buf = ctypes.create_unicode_buffer(64)
            self.user32.GetClassNameW(child, buf, 64)
            if buf.value == "Chrome_RenderWidgetHostHWND":
                found.append(child)
            return True

        self.user32.EnumChildWindows(wintypes.HWND(hwnd), each, 0)
        woken = self.__dict__.setdefault("_woken", {})  # page window -> when it was last asked
        answered = self.__dict__.setdefault("_answered", set())  # windows whose page has been read
        now = time.monotonic()
        for child in found:
            if child in woken and (hwnd in answered or now - woken[child] < WAKE_AGAIN_S):
                continue
            woken[child] = now
            result = ctypes.c_size_t()
            for objid in (UIA_ROOT_OBJECT_ID, OBJID_CLIENT):
                self.user32.SendMessageTimeoutW(wintypes.HWND(child), wintypes.UINT(WM_GETOBJECT), wintypes.WPARAM(0),
                                                wintypes.LPARAM(objid), wintypes.UINT(SMTO_ABORTIFHUNG),
                                                wintypes.UINT(200), ctypes.byref(result))
        if len(woken) > 512:
            woken.clear()
            answered.clear()

    def read(self, hwnd: int | None = None) -> list[Element]:
        with self._lock:
            return self._read(hwnd)

    def _class(self, hwnd) -> str:
        buf = ctypes.create_unicode_buffer(64)
        self.user32.GetClassNameW(hwnd, buf, 64)
        return buf.value

    def _pid(self, hwnd) -> int:
        pid = wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def _targets(self, front: int | None) -> list[int]:
        """The windows to read: the one in front; but when that is Skyhand's own (its pill, while you
        type a request) or the taskbar, the app or the desktop you are looking at behind it."""
        tray = front and self._class(front) in TRAYS
        if front and not tray and self._pid(front) != os.getpid():
            return [front, *self._under(front)]
        behind: list[int] = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        def each(h, _):  # front to back
            if not self.user32.IsWindowVisible(wintypes.HWND(h)) or self.user32.IsIconic(wintypes.HWND(h)):
                return True
            if self._pid(h) == os.getpid() or self._class(h) in TRAYS | DESKTOPS:
                return True
            if self.user32.GetWindowLongW(h, GWL_EXSTYLE) & (WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE):
                return True
            cloaked = wintypes.DWORD()  # "visible" but not shown: suspended Store apps, other desktops
            ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(h), 14, ctypes.byref(cloaked), 4)
            r = wintypes.RECT()
            self.user32.GetWindowRect(h, ctypes.byref(r))
            if cloaked.value or r.right - r.left < 120 or r.bottom - r.top < 80:
                return True
            behind.append(h)
            return False

        self.user32.EnumWindows(each, 0)
        if not behind:
            desk = self.user32.FindWindowW("Progman", None)
            behind = [desk] if desk else []
        return behind + ([front] if tray else [])

    def _under(self, front: int) -> list[int]:
        """The window a small pop-up belongs to (a bubble, a menu, a dialog): what the user is looking
        at is still that window, so it is read too. Nothing when the one in front is a window itself."""
        u = self.user32
        if self._stands_alone(front):  # (however small: what is behind it is another window, not this one's page)
            return []

        def box(h):
            r = wintypes.RECT()
            u.GetWindowRect(h, ctypes.byref(r))
            return r

        def area(r):
            return max(0, r.right - r.left) * max(0, r.bottom - r.top)

        fr, pid = box(front), self._pid(front)
        main: list[int] = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        def each(h, _):  # front to back: the first big window of the same app behind it
            if h == front or self._pid(h) != pid or not u.IsWindowVisible(wintypes.HWND(h)) or u.IsIconic(wintypes.HWND(h)):
                return True
            r = box(h)
            apart = r.right <= fr.left or r.left >= fr.right or r.bottom <= fr.top or r.top >= fr.bottom
            if apart or area(fr) > 0.4 * area(r):
                return True
            cloaked = wintypes.DWORD()
            ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(h), 14, ctypes.byref(cloaked), 4)
            if cloaked.value:
                return True
            main.append(h)
            return False

        u.EnumWindows(each, 0)
        return main

    def _stands_alone(self, h: int) -> bool:
        """A window of its own, with a Maximise button and no window it belongs to; not a dialog, menu or bubble."""
        self.user32.GetWindow.restype = wintypes.HWND
        return bool(self.user32.GetWindowLongW(wintypes.HWND(h), GWL_STYLE) & WS_MAXIMIZEBOX) \
            and not self.user32.GetWindow(wintypes.HWND(h), GW_OWNER)

    def enlarge(self) -> bool:
        """The window in use made as big as the screen, when it isn't yet: True once it is."""
        u = self.user32
        h = next(iter(self._targets(u.GetForegroundWindow())), 0)
        if not h or not self._stands_alone(h) or u.IsZoomed(wintypes.HWND(h)):
            return False
        for ask in (lambda: u.ShowWindowAsync(wintypes.HWND(h), SW_MAXIMIZE),
                    lambda: u.PostMessageW(wintypes.HWND(h), WM_SYSCOMMAND, SC_MAXIMIZE, 0)):
            ask()
            end = time.monotonic() + 0.8
            while time.monotonic() < end:
                if u.IsZoomed(wintypes.HWND(h)):
                    return True
                time.sleep(0.02)
        return False

    def _named(self, uia, words: str) -> ctypes.c_void_p:
        """Condition: these words in its name. The app searches, so a long page needn't be listed (seconds)."""
        self.oleaut.SysAllocString.restype = ctypes.c_void_p
        self.oleaut.SysAllocString.argtypes = [ctypes.c_wchar_p]
        cond, v = ctypes.c_void_p(), VARIANT()
        v.vt, v.p = VT_BSTR, self.oleaut.SysAllocString(words.strip())
        try:
            _call(uia, UIA_CREATE_PROPERTY_CONDITION_EX, P_NAME, v, IGNORE_CASE | MATCH_SUBSTRING, ctypes.byref(cond),
                  argtypes=(ctypes.c_int, VARIANT, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)))
        finally:
            self.oleaut.VariantClear(ctypes.byref(v))
        return cond

    def _offscreen(self, visit, named: str = "") -> None:
        """Call visit(element, control type, name) for everything in front that is scrolled out of view
        (only what has `named` in its name, if given), in page order, until it returns True."""
        uia = self._uia()
        for hwnd in self._targets(self.user32.GetForegroundWindow()):
            root, cond, req, arr = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
            try:
                if _call(uia, UIA_ELEMENT_FROM_HANDLE, wintypes.HWND(hwnd), ctypes.byref(root),
                         argtypes=(wintypes.HWND, ctypes.POINTER(ctypes.c_void_p))) != 0 or not root:
                    continue
                if named:
                    cond = self._named(uia, named)
                if not cond:
                    _call(uia, UIA_CONTROL_VIEW_CONDITION, ctypes.byref(cond), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
                _call(uia, UIA_CREATE_CACHE_REQUEST, ctypes.byref(req), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
                for pid in (P_CTYPE, P_NAME, P_OFFSCREEN, P_ENABLED):
                    _call(req, CR_ADD_PROPERTY, pid, argtypes=(ctypes.c_int,))
                if _call(root, EL_FIND_ALL_BUILD_CACHE, TREESCOPE_DESCENDANTS, cond, req, ctypes.byref(arr),
                         argtypes=(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))) != 0 \
                        or not arr:
                    continue
                end = time.monotonic() + 2 * BUDGET_S
                for i in range(self._int(arr, ARR_LENGTH)):
                    if time.monotonic() > end:
                        break
                    el = ctypes.c_void_p()
                    if _call(arr, ARR_GET, i, ctypes.byref(el),
                             argtypes=(ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))) != 0:
                        continue
                    try:
                        if not self._int(el, EL_CACHED_IS_OFFSCREEN):
                            continue
                        ctype = self._int(el, EL_CACHED_CONTROL_TYPE)
                        if ctype in SKIP_ROLES:
                            continue
                        name = " ".join(self._bstr(el, EL_CACHED_NAME).split())
                        if name and visit(el, ctype, name):
                            return
                    except OSError:  # gone since the list was made
                        continue
                    finally:
                        _release(el)
            finally:
                for o in (arr, req, cond, root):
                    _release(o)

    def _page_ranges(self, hwnd: int | None = None):
        """(document, text pattern, range of the whole text) of each page or document in front that offers its text."""
        uia = self._uia()
        ptr = ctypes.POINTER(ctypes.c_void_p)
        for h in [hwnd] if hwnd else self._targets(self.user32.GetForegroundWindow()):
            root, cond, doc, pat, rng = (ctypes.c_void_p() for _ in range(5))
            try:
                if _call(uia, UIA_ELEMENT_FROM_HANDLE, wintypes.HWND(h), ctypes.byref(root),
                         argtypes=(wintypes.HWND, ptr)) != 0 or not root:
                    continue
                kind = VARIANT()
                kind.vt, kind.p = 3, DOCUMENT  # VT_I4
                if _call(uia, UIA_CREATE_PROPERTY_CONDITION, P_CTYPE, kind, ctypes.byref(cond),
                         argtypes=(ctypes.c_int, VARIANT, ptr)) != 0 or not cond:
                    continue
                if _call(root, EL_FIND_FIRST, TREESCOPE_DESCENDANTS, cond, ctypes.byref(doc),
                         argtypes=(ctypes.c_int, ctypes.c_void_p, ptr)) != 0 or not doc:
                    continue
                iid = GUID.parse(IID_TEXT)
                if _call(doc, EL_GET_CURRENT_PATTERN_AS, TEXT_PATTERN, ctypes.byref(iid), ctypes.byref(pat),
                         argtypes=(ctypes.c_int, ctypes.POINTER(GUID), ptr)) != 0 or not pat:
                    continue
                if _call(pat, TEXT_DOCUMENT_RANGE, ctypes.byref(rng), argtypes=(ptr,)) == 0 and rng:
                    yield doc, pat, rng
            finally:
                for o in (rng, pat, doc, cond, root):
                    _release(o)

    def _range_text(self, rng, max_chars: int) -> str:
        text = ctypes.c_void_p()
        if _call(rng, RANGE_GET_TEXT, max_chars, ctypes.byref(text),
                 argtypes=(ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))) != 0 or not text:
            return ""
        try:
            return ctypes.wstring_at(text.value)
        finally:
            self.oleaut.SysFreeString(text)

    def page_text(self, max_chars: int = 30_000) -> str:
        """All the text of the page or document in front, in reading order, in one call (about 40 ms on a
        page whose elements take seconds to list). "" when the app offers no such text."""
        try:
            for _, _, rng in self._page_ranges():
                text = tidy_text(self._range_text(rng, max_chars))
                if text:
                    return text
        except OSError:  # the page was replaced meanwhile
            pass
        return ""

    def shown_as(self, words: str, hwnd: int | None = None) -> str:
        """The name of the one button that shows exactly these words, scrolled into view. What a button
        shows and what it is called can differ; people, and the model, go by what it shows. "" when none
        shows them, or several do."""
        want, hits = plain_name(words), {}
        end = time.monotonic() + BUDGET_S
        ptr = ctypes.POINTER(ctypes.c_void_p)
        uia, kind = self._uia(), VARIANT()
        kind.vt, kind.p = 3, BUTTON  # VT_I4
        cond, req, arr = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        try:
            for doc, pat, rng in self._page_ranges(hwnd):
                lines = tidy_text(self._range_text(rng, 100_000)).split("\n")
                if not want or want not in map(plain_name, lines):
                    continue  # nothing on this page shows just that
                _call(uia, UIA_CREATE_PROPERTY_CONDITION, P_CTYPE, kind, ctypes.byref(cond),
                      argtypes=(ctypes.c_int, VARIANT, ptr))
                _call(uia, UIA_CREATE_CACHE_REQUEST, ctypes.byref(req), argtypes=(ptr,))
                if _call(doc, EL_FIND_ALL_BUILD_CACHE, TREESCOPE_DESCENDANTS, cond, req, ctypes.byref(arr),
                         argtypes=(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ptr)) != 0 or not arr:
                    break
                for i in range(self._int(arr, ARR_LENGTH)):
                    if time.monotonic() > end:
                        return ""  # not all looked at: it can't be said that it is the only one
                    el = ctypes.c_void_p()
                    if _call(arr, ARR_GET, i, ctypes.byref(el), argtypes=(ctypes.c_int, ptr)) == 0 and el:
                        name = self._showing(pat, el, want)
                        if name:
                            hits[i] = (name, el)
                        else:
                            _release(el)
                break
            if len(hits) != 1:
                return ""
            (name, el), = hits.values()
            self._scroll_to(el)
            return name
        except OSError:  # the page was replaced meanwhile
            return ""
        finally:
            for _, el in hits.values():
                _release(el)
            for o in (arr, req, cond):
                _release(o)

    def _showing(self, pat, el, want: str) -> str:
        """The button's name, if what it shows is exactly `want`."""
        own = ctypes.c_void_p()
        try:
            _call(pat, TEXT_RANGE_FROM_CHILD, el, ctypes.byref(own),
                  argtypes=(ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)))
            if not own or plain_name(self._range_text(own, 400)) != want:
                return ""
            return " ".join(self._bstr(el, EL_CURRENT_NAME).split())
        except OSError:  # no text of its own
            return ""
        finally:
            _release(own)

    def below(self, max_chars: int) -> str:
        """The text of what is scrolled out of view, in page order."""
        with self._lock:
            whole = self.page_text()
        if whole:
            return whole
        lines: list[str] = []
        size = [0]

        def visit(_el, _ctype, name) -> bool:
            if not lines or lines[-1] != name[:300]:
                lines.append(name[:300])
                size[0] += len(lines[-1]) + 1
            return size[0] >= max_chars

        with self._lock:
            self._offscreen(visit)
        return "\n".join(lines)[:max_chars]

    def _scroll_to(self, el) -> bool:
        """Bring this element into view, as its app does it."""
        pat, iid = ctypes.c_void_p(), GUID.parse(IID_SCROLL_ITEM)
        if _call(el, EL_GET_CURRENT_PATTERN_AS, SCROLL_ITEM_PATTERN, ctypes.byref(iid), ctypes.byref(pat),
                 argtypes=(ctypes.c_int, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))) != 0 or not pat:
            return False
        try:
            return _call(pat, 3) == 0
        finally:
            _release(pat)

    def set_range_at(self, x: float, y: float, value: float | None) -> dict:
        """The slider at this point (screen pixels), or the one holding what is there, set to `value` as its app
        sets it (no keys, no dragging): {"ok", "before", "after", "min", "max"}; value None only reads it."""
        with self._lock:
            uia = self._uia()
            el, walker = ctypes.c_void_p(), ctypes.c_void_p()
            if _call(uia, UIA_ELEMENT_FROM_POINT, wintypes.POINT(round(x), round(y)), ctypes.byref(el),
                     argtypes=(wintypes.POINT, ctypes.POINTER(ctypes.c_void_p))) != 0 or not el:
                return {"ok": False, "why": "nothing there"}
            _call(uia, UIA_CONTROL_VIEW_WALKER, ctypes.byref(walker), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
            pat = ctypes.c_void_p()
            try:
                for _ in range(3):  # the slider itself, or its thumb inside it
                    iid = GUID.parse(IID_RANGE_VALUE)
                    if _call(el, EL_GET_CURRENT_PATTERN_AS, RANGE_VALUE_PATTERN, ctypes.byref(iid), ctypes.byref(pat),
                             argtypes=(ctypes.c_int, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))) == 0 and pat:
                        break
                    parent = ctypes.c_void_p()
                    if not walker or _call(walker, WALKER_PARENT, el, ctypes.byref(parent),
                                           argtypes=(ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))) != 0 or not parent:
                        break
                    _release(el)
                    el = parent
                if not pat:
                    return {"ok": False, "why": "no slider there that can be set directly"}

                def num(slot: int) -> float:
                    v = ctypes.c_double()
                    _call(pat, slot, ctypes.byref(v), argtypes=(ctypes.POINTER(ctypes.c_double),))
                    return v.value

                ro = ctypes.c_int()
                _call(pat, RV_READ_ONLY, ctypes.byref(ro), argtypes=(ctypes.POINTER(ctypes.c_int),))
                before, lo, hi = num(RV_VALUE), num(RV_MIN), num(RV_MAX)
                if value is None:
                    return {"ok": True, "before": before, "after": before, "min": lo, "max": hi}
                if ro.value:
                    return {"ok": False, "why": "that slider can't be set directly", "before": before}
                if hi > lo and not lo - 1e-9 <= value <= hi + 1e-9:
                    return {"ok": False, "why": f"{value:g} is outside its range ({lo:g} to {hi:g})", "before": before}
                if _call(pat, RV_SET, ctypes.c_double(value), argtypes=(ctypes.c_double,)) != 0:
                    return {"ok": False, "why": "its app refused the value", "before": before}
                return {"ok": True, "before": before, "after": num(RV_VALUE), "min": lo, "max": hi}
            finally:
                _release(pat)
                _release(el)
                _release(walker)

    def press_at(self, x: float, y: float) -> dict:
        """The button, box, item or list at this point (screen pixels) used as its app offers it to screen readers:
        no mouse, no keys. {"ok", "did", "name"}; not ok where nothing there offers that (then it is clicked)."""
        with self._lock:
            uia = self._uia()
            el, walker = ctypes.c_void_p(), ctypes.c_void_p()
            if _call(uia, UIA_ELEMENT_FROM_POINT, wintypes.POINT(round(x), round(y)), ctypes.byref(el),
                     argtypes=(wintypes.POINT, ctypes.POINTER(ctypes.c_void_p))) != 0 or not el:
                return {"ok": False, "why": "nothing there"}
            _call(uia, UIA_CONTROL_VIEW_WALKER, ctypes.byref(walker), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
            try:
                for _ in range(3):  # the control itself, or the one holding the text or icon at the point
                    for pid, iid_s, slot, did in PRESS_PATTERNS:
                        pat, iid = ctypes.c_void_p(), GUID.parse(iid_s)
                        if _call(el, EL_GET_CURRENT_PATTERN_AS, pid, ctypes.byref(iid), ctypes.byref(pat),
                                 argtypes=(ctypes.c_int, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))) == 0 and pat:
                            try:
                                v = VARIANT()  # (read now: this element comes with nothing cached)
                                if _call(el, EL_GET_CURRENT_PROPERTY_VALUE, P_ENABLED, ctypes.byref(v),
                                         argtypes=(ctypes.c_int, ctypes.POINTER(VARIANT))) == 0 \
                                        and v.vt == VT_BOOL and not (v.p or 0) & 0xFFFF:
                                    return {"ok": False, "why": "it is greyed out"}
                                name = self._bstr(el, EL_CURRENT_NAME)
                                return ({"ok": True, "did": did, "name": name} if _call(pat, slot) == 0
                                        else {"ok": False, "why": "its app refused"})
                            except OSError as exc:
                                return {"ok": False, "why": str(exc)}
                            finally:
                                _release(pat)
                    parent = ctypes.c_void_p()
                    if not walker or _call(walker, WALKER_PARENT, el, ctypes.byref(parent),
                                           argtypes=(ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))) != 0 or not parent:
                        break
                    _release(el)
                    el = parent
                return {"ok": False, "why": "nothing there can be pressed directly"}
            finally:
                _release(el)
                _release(walker)

    def reveal(self, name: str) -> str:
        """Scroll the control with exactly this name, or showing exactly these words, into view, as its app
        does it; returns what it is called ("" when there is none). Controls come before plain text."""
        want = plain_name(name)
        if not want:
            return ""
        done = [False]

        with self._lock:
            for actionable in (True, False):
                def visit(el, ctype, shown) -> bool:
                    has = plain_name(shown)
                    if (ctype in ACTIONABLE) is actionable and (
                            has == want or want.count(" ") >= 3 and has.startswith(want + " ")):
                        done[0] = self._scroll_to(el)
                    return done[0]

                self._offscreen(visit, named=name)
                if done[0]:
                    return name
            return self.shown_as(name)

    def named(self, words: str) -> list[Element]:
        """What is in view with these words in its name, asked of the app itself: a heavy page needn't be listed
        whole (that takes longer than a read may) to find one calendar day."""
        out: list[Element] = []
        with self._lock:
            uia = self._uia()
            for hwnd in self._targets(self.user32.GetForegroundWindow()):
                root, cond, req, arr = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
                try:
                    if _call(uia, UIA_ELEMENT_FROM_HANDLE, wintypes.HWND(hwnd), ctypes.byref(root),
                             argtypes=(wintypes.HWND, ctypes.POINTER(ctypes.c_void_p))) != 0 or not root:
                        continue
                    if self._class(hwnd).startswith("Chrome_WidgetWin"):
                        self._wake_web(hwnd)
                    cond = self._named(uia, words)
                    _call(uia, UIA_CREATE_CACHE_REQUEST, ctypes.byref(req), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
                    for pid in (P_RECT, P_CTYPE, P_NAME, P_OFFSCREEN, P_ENABLED):
                        _call(req, CR_ADD_PROPERTY, pid, argtypes=(ctypes.c_int,))
                    if not cond or _call(root, EL_FIND_ALL_BUILD_CACHE, TREESCOPE_DESCENDANTS, cond, req, ctypes.byref(arr),
                                         argtypes=(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                                   ctypes.POINTER(ctypes.c_void_p))) != 0 or not arr:
                        continue
                    for i in range(min(self._int(arr, ARR_LENGTH), 200)):
                        el = ctypes.c_void_p()
                        if _call(arr, ARR_GET, i, ctypes.byref(el),
                                 argtypes=(ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))) != 0:
                            continue
                        try:
                            if self._int(el, EL_CACHED_IS_OFFSCREEN):
                                continue
                            r = wintypes.RECT()
                            _call(el, EL_CACHED_RECT, ctypes.byref(r), argtypes=(ctypes.POINTER(wintypes.RECT),))
                            if r.right - r.left <= 1 or r.bottom - r.top <= 1:
                                continue
                            ctype = self._int(el, EL_CACHED_CONTROL_TYPE)
                            out.append(Element(ROLES.get(ctype, "element"), " ".join(self._bstr(el, EL_CACHED_NAME).split())[:200],
                                               "", r.left, r.top, r.right - r.left, r.bottom - r.top,
                                               bool(self._int(el, EL_CACHED_IS_ENABLED)), ctype in ACTIONABLE))
                        except OSError:
                            continue
                        finally:
                            _release(el)
                finally:
                    for o in (arr, req, cond, root):
                        _release(o)
        return out

    def landing(self, rect, points) -> tuple[int | None, str]:
        """The first of `points` (screen pixels) where a click reaches the control at `rect`
        (x, y, w, h), as (index, ""); (None, what is there instead) when none does."""
        from .overlay_win import let_through

        with self._lock:
            uia = self._uia()
            covering, around = "", None  # around: the first point where only what surrounds the control answers
            for i, (px, py) in enumerate(points):
                pt = wintypes.POINT(round(px), round(py))
                top = self.user32.WindowFromPoint(pt)
                if top and self._pid(top) == os.getpid() and let_through(px, py, 0.4):
                    top = self.user32.WindowFromPoint(pt)  # the pill lets this click through
                if top and self._pid(top) == os.getpid():
                    covering = covering or "Skyhand's own window"
                    continue
                hit = self._at(uia, pt)
                if hit is None or lands(rect, hit):
                    if hit is not None and surrounds(rect, hit):
                        # Some apps never report more than this; but a link wrapped over two lines has only
                        # its paragraph at the centre: another point may be on the link itself.
                        around = i if around is None else around
                        continue
                    return i, ""
                covering = covering or hit.name
            if around is not None:
                return (around, "") if self._still_there(rect) else (None, "")  # (gone: the control has moved away)
            return None, covering[:80]

    def _still_there(self, rect, slack: float = 5) -> bool:
        """Is a control still at `rect`, read afresh? (Some apps report only the container at a point.)"""
        here = self._read(None)
        return not here or any(max(abs(e.x - rect[0]), abs(e.y - rect[1]), abs(e.x + e.w - rect[0] - rect[2]),
                                   abs(e.y + e.h - rect[1] - rect[3])) <= slack for e in here)

    def _at(self, uia, pt) -> Element | None:
        req, el = ctypes.c_void_p(), ctypes.c_void_p()
        try:
            _call(uia, UIA_CREATE_CACHE_REQUEST, ctypes.byref(req), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
            for pid in (P_RECT, P_CTYPE, P_NAME):
                _call(req, CR_ADD_PROPERTY, pid, argtypes=(ctypes.c_int,))
            if _call(uia, UIA_ELEMENT_FROM_POINT_BUILD_CACHE, pt, req, ctypes.byref(el),
                     argtypes=(wintypes.POINT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))) != 0 or not el:
                return None
            r = wintypes.RECT()
            _call(el, EL_CACHED_RECT, ctypes.byref(r), argtypes=(ctypes.POINTER(wintypes.RECT),))
            if r.right <= r.left or r.bottom <= r.top:
                return None
            ctype = self._int(el, EL_CACHED_CONTROL_TYPE)
            return Element(ROLES.get(ctype, "element"), " ".join(self._bstr(el, EL_CACHED_NAME).split()), "",
                           r.left, r.top, r.right - r.left, r.bottom - r.top, True, ctype in ACTIONABLE)
        finally:
            _release(el)
            _release(req)

    def _read(self, hwnd: int | None) -> list[Element]:
        if hwnd:
            return self._read_window(hwnd)
        out: list[Element] = []
        for i, h in enumerate(self._targets(self.user32.GetForegroundWindow())):
            els = self._read_window(h)
            if i:  # a window behind: only what isn't covered by the one in front can be clicked or seen
                els = [e for e in els if self._seen_through(self._root_at(e.x + e.w // 2, e.y + e.h // 2), h)]
            out += els
        return out

    def _seen_through(self, root: int, h: int) -> bool:
        """What is at a point is that window itself, or Skyhand's own (its orb: clicks go through it)."""
        if root in (h, 0) or self._pid(root) == os.getpid():
            return True
        return self._class(root).startswith("Skyhand")

    def _root_at(self, x: int, y: int) -> int:
        u = self.user32
        u.WindowFromPoint.restype = wintypes.HWND
        u.WindowFromPoint.argtypes = (wintypes.POINT,)
        u.GetAncestor.restype = wintypes.HWND
        under = u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        return int(u.GetAncestor(under, 2) or 0) if under else 0

    def _read_window(self, hwnd: int) -> list[Element]:
        uia = self._uia()
        cls = ctypes.create_unicode_buffer(64)
        self.user32.GetClassNameW(hwnd, cls, 64)
        desktop = cls.value in DESKTOPS
        if cls.value.startswith("Chrome_WidgetWin"):
            self._wake_web(hwnd)
        if desktop:
            hwnd = self.user32.FindWindowW("Progman", None) or hwnd  # the icons live under Progman
        root, cond, req, arr = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        out: list[Element] = []
        try:
            if _call(uia, UIA_ELEMENT_FROM_HANDLE, wintypes.HWND(hwnd), ctypes.byref(root),
                     argtypes=(wintypes.HWND, ctypes.POINTER(ctypes.c_void_p))) != 0 or not root:
                return []
            if cls.value.startswith(("Chrome_WidgetWin", "Mozilla")):
                cond = self._visible_condition(uia)  # a long page holds thousands of things out of view
            else:  # elsewhere that filter costs more than it saves (what is out of view is left out below)
                cond = ctypes.c_void_p()
                _call(uia, UIA_CONTROL_VIEW_CONDITION, ctypes.byref(cond), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
            _call(uia, UIA_CREATE_CACHE_REQUEST, ctypes.byref(req), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
            for pid in (P_RECT, P_CTYPE, P_NAME, P_ENABLED, P_PASSWORD, P_ITEMTYPE, P_OFFSCREEN, P_VALUE,
                        P_VALUE_READONLY, P_HAS_TEXT, P_FRAMEWORK, P_HAS_KEYBOARD_FOCUS, P_HELP, P_DESCRIPTION, *P_CAN_DO):
                _call(req, CR_ADD_PROPERTY, pid, argtypes=(ctypes.c_int,))
            # one cross-process call for the whole tree, properties included
            if _call(root, EL_FIND_ALL_BUILD_CACHE, TREESCOPE_DESCENDANTS, cond, req, ctypes.byref(arr),
                     argtypes=(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))) != 0 \
                    or not arr:
                return []
            n = self._int(arr, ARR_LENGTH)
            end = time.monotonic() + BUDGET_S
            for i in range(n):
                if len(out) >= MAX_READ or time.monotonic() > end:
                    break
                el = ctypes.c_void_p()
                if _call(arr, ARR_GET, i, ctypes.byref(el), argtypes=(ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))) != 0:
                    continue
                try:
                    item = self._element(el)
                except OSError:  # gone since the list was made (a live page): the rest still stands
                    continue
                finally:
                    _release(el)
                if item:
                    out.append(item)
        finally:
            for o in (arr, req, cond, root):
                _release(o)
        if cls.value.startswith("Chrome_WidgetWin"):
            (self._answered.add if page_has_content(out) else self._answered.discard)(hwnd)
            fixed_address(out)
        out = name_click_boxes(out)
        name_fields(out)
        name_cells(out)
        name_buttons(out)
        if desktop:
            kinds = desktop_kinds()
            for e in out:
                if e.role == "listitem" and not e.value:
                    e.value = kinds.get(e.name.casefold(), "")
        return out

    def read_frame(self, hwnd: int | None = None, need_page: bool = True) -> list[Element]:
        """A browser window's own controls (tabs, address bar, toolbar) and the page's area as one document, without
        walking into the page: when the page's own list is at hand (the extension), Windows' reading of the page is
        thrown away anyway, and on a long page it takes up to seconds. [] when it can't be read this way."""
        with self._lock:
            hwnd = hwnd or self.user32.GetForegroundWindow()
            if not hwnd or not self._class(hwnd).startswith("Chrome_WidgetWin"):
                return []
            uia = self._uia()
            root, cond, req = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
            out: list[Element] = []
            ptr = ctypes.POINTER(ctypes.c_void_p)
            try:
                if _call(uia, UIA_ELEMENT_FROM_HANDLE, wintypes.HWND(hwnd), ctypes.byref(root),
                         argtypes=(wintypes.HWND, ptr)) != 0 or not root:
                    return []
                _call(uia, UIA_RAW_VIEW_CONDITION, ctypes.byref(cond), argtypes=(ptr,))
                _call(uia, UIA_CREATE_CACHE_REQUEST, ctypes.byref(req), argtypes=(ptr,))
                for pid in (P_RECT, P_CTYPE, P_NAME, P_ENABLED, P_PASSWORD, P_ITEMTYPE, P_OFFSCREEN, P_VALUE,
                            P_VALUE_READONLY, P_HAS_TEXT, P_FRAMEWORK, P_HAS_KEYBOARD_FOCUS, P_HELP, P_DESCRIPTION, *P_CAN_DO):
                    _call(req, CR_ADD_PROPERTY, pid, argtypes=(ctypes.c_int,))
                found_page = [False]
                self._walk_frame(root, cond, req, out, 0, found_page, time.monotonic() + BUDGET_S)
                if not found_page[0] and need_page:
                    return []  # (no page area found: the whole window is read the usual way)
            finally:
                for o in (req, cond, root):
                    _release(o)
            fixed_address(out)
            out = name_click_boxes(out)
            name_fields(out)
            name_buttons(out)
            return out

    def _walk_frame(self, node, cond, req, out, depth, found_page, end) -> None:
        arr = ctypes.c_void_p()
        ptr = ctypes.POINTER(ctypes.c_void_p)
        if _call(node, EL_FIND_ALL_BUILD_CACHE, TREESCOPE_CHILDREN, cond, req, ctypes.byref(arr),
                 argtypes=(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ptr)) != 0 or not arr:
            return
        try:
            for i in range(self._int(arr, ARR_LENGTH)):
                if len(out) >= MAX_READ or time.monotonic() > end:
                    return
                el = ctypes.c_void_p()
                if _call(arr, ARR_GET, i, ctypes.byref(el), argtypes=(ctypes.c_int, ptr)) != 0 or not el:
                    continue
                try:
                    ctype = self._int(el, EL_CACHED_CONTROL_TYPE)
                    try:
                        item = self._element(el)
                    except OSError:
                        item = None
                    if item:
                        out.append(item)
                    if ctype == DOCUMENT:
                        found_page[0] = True  # (the page: its own list stands for what is inside)
                    elif depth < 16:
                        self._walk_frame(el, cond, req, out, depth + 1, found_page, end)
                finally:
                    _release(el)
        finally:
            _release(arr)

    def _visible_condition(self, uia):
        """What to fetch: controls that are in view. A long page has thousands further down, and fetching
        them all takes seconds where the ones in view take a fraction of one."""
        control, seen, both = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        ptr = ctypes.POINTER(ctypes.c_void_p)
        _call(uia, UIA_CONTROL_VIEW_CONDITION, ctypes.byref(control), argtypes=(ptr,))
        no = VARIANT()
        no.vt, no.p = VT_BOOL, 0
        if _call(uia, UIA_CREATE_PROPERTY_CONDITION, P_OFFSCREEN, no, ctypes.byref(seen),
                 argtypes=(ctypes.c_int, VARIANT, ptr)) != 0 or not seen:
            return control
        try:
            if _call(uia, UIA_CREATE_AND_CONDITION, control, seen, ctypes.byref(both),
                     argtypes=(ctypes.c_void_p, ctypes.c_void_p, ptr)) != 0 or not both:
                return control
        finally:
            _release(seen)
        _release(control)
        return both

    def _element(self, el) -> Element | None:
        ctype = self._int(el, EL_CACHED_CONTROL_TYPE)
        if self._int(el, EL_CACHED_IS_OFFSCREEN):
            return None
        if ctype in GROUPS and any(self._flag(el, p) for p in P_CAN_DO):
            r = wintypes.RECT()
            _call(el, EL_CACHED_RECT, ctypes.byref(r), argtypes=(ctypes.POINTER(wintypes.RECT),))
            name = " ".join(self._bstr(el, EL_CACHED_NAME).split())
            return Element(CLICK_BOX, name[:200], "", r.left, r.top, r.right - r.left, r.bottom - r.top,
                           bool(self._int(el, EL_CACHED_IS_ENABLED)), True)
        if ctype in SKIP_ROLES:
            return None
        r = wintypes.RECT()
        _call(el, EL_CACHED_RECT, ctypes.byref(r), argtypes=(ctypes.POINTER(wintypes.RECT),))
        w, h = r.right - r.left, r.bottom - r.top
        if w <= 1 or h <= 1:
            return None
        name = " ".join(self._bstr(el, EL_CACHED_NAME).split())
        if not name and ctype in FIELDS:
            name = " ".join((self._value(el, P_HELP) or self._value(el, P_DESCRIPTION)).split())
        password = bool(self._int(el, EL_CACHED_IS_PASSWORD))
        value = "" if password else " ".join(self._value(el).split())
        if ctype == 50020 and not name:
            return None  # an empty label says nothing
        # Explorer items: "File folder", "Shortcut", "PDF Document" (what a folder count needs)
        kind = " ".join(self._bstr(el, EL_CACHED_ITEM_TYPE).split())
        if kind and not value:
            value = kind
        if password:
            value = "(filled)" if value else ""
        role = ROLES.get(ctype, "element")
        if ctype == 50003 and (self._flag(el, P_VALUE_READONLY)
                               or (self._value(el, P_FRAMEWORK) == "Chrome" and not self._flag(el, P_HAS_TEXT))):
            role = "dropdown"  # pick from a list: typing alone doesn't choose (desktop.runner)
        return Element(role, name[:200], value[:200], r.left, r.top, w, h,
                       bool(self._int(el, EL_CACHED_IS_ENABLED)), ctype in ACTIONABLE,
                       self._flag(el, P_HAS_KEYBOARD_FOCUS))


CLICK_BOX = "clickbox"  # a pressable group, until name_click_boxes decides what it is


def name_click_boxes(els: list[Element]) -> list[Element]:
    """A pressable box with no control inside and one to three short texts (a calendar day, a card, a menu
    entry built from a <div>) becomes a button named by its texts, at the box; the texts it replaces go.
    Boxes holding more, or covering much of the window (a page-wide listener), are left out."""
    boxes = [e for e in els if e.role == CLICK_BOX]
    if not boxes:
        return els
    rest = [e for e in els if e.role != CLICK_BOX]
    if rest:
        span = (max(e.x + e.w for e in rest) - min(e.x for e in rest)) * (max(e.y + e.h for e in rest) - min(e.y for e in rest))
    else:
        span = 0
    gone: set[int] = set()
    made: list[Element] = []

    def inside(e, b):
        cx, cy = e.x + e.w / 2, e.y + e.h / 2
        return b.x <= cx <= b.x + b.w and b.y <= cy <= b.y + b.h and e.w * e.h <= b.w * b.h

    for b in sorted(boxes, key=lambda b: b.w * b.h):  # smallest first: a day before the calendar around it
        if b.w <= 1 or b.h <= 1 or b.h > 240 or (span and b.w * b.h > 0.15 * span):
            continue
        if any(inside(m, b) for m in made):
            continue  # it holds boxes already named (a calendar around its days): not one target
        held = [e for e in rest if id(e) not in gone and inside(e, b)]
        if any(e.actionable and e.role != "listitem" for e in held):
            continue  # a wrapper around real controls: they are the targets
        texts = [e for e in held if e.role == "text" and e.name]
        pics = [e for e in held if e.role == "image" and e.name]
        name = b.name or " ".join(e.name for e in texts) or " ".join(e.name for e in pics)
        if not name or len(texts) > 3 or len(name) > 120:
            continue
        made.append(Element("button", name[:200], "", b.x, b.y, b.w, b.h, b.enabled, True))
        gone |= {id(e) for e in texts + pics}
    return [e for e in rest if id(e) not in gone] + made


def page_has_content(els: list) -> bool:
    """A page is there and has something in it (its frame alone comes first, and may stay empty until asked again)."""
    page = max((e for e in els if e.role == "document"), key=lambda e: e.w * e.h, default=None)
    return page is not None and any(
        e is not page and e.name and page.x <= e.x + e.w / 2 <= page.x + page.w and page.y <= e.y + e.h / 2 <= page.y + page.h
        for e in els)


def name_buttons(els: list) -> None:
    """A button that is only a picture (a cross, a gear) goes by where it is: "unnamed button right of Thank you!".
    Without any name it could be seen in the picture of the screen, but not asked for."""
    texts = [e for e in els if e.name and e.role in ("text", "button", "link", "tabitem") and len(e.name) <= 60 and e.w > 0]
    taken: dict[str, int] = {}
    for b in sorted((e for e in els if e.role == "button" and not e.name and 8 <= e.w <= 400 and 8 <= e.h <= 400),
                    key=lambda e: (e.y, e.x)):
        bx, by = b.x + b.w / 2, b.y + b.h / 2

        def gap(t) -> float:
            return max(t.x - bx, 0, bx - t.x - t.w) + 1.5 * max(t.y - by, 0, by - t.y - t.h)

        near = min(texts, key=gap, default=None)
        if near is None or gap(near) > 400:
            name = "unnamed button"
        else:
            side = ("right of" if bx > near.x + near.w else "left of" if bx < near.x else
                    "above" if by < near.y else "below" if by > near.y + near.h else "on")
            name = f"unnamed button {side} {near.name}"
        taken[name] = taken.get(name, 0) + 1
        b.name = name if taken[name] == 1 else f"{name} ({taken[name]})"


def column_after(col: str, n: int) -> str:
    """The spreadsheet column n after this one: A, 2 -> C; Z, 1 -> AA."""
    k = 0
    for ch in col:
        k = k * 26 + ord(ch) - 64
    k, out = k + n, ""
    while k:
        k, r = divmod(k - 1, 26)
        out = chr(65 + r) + out
    return out


def name_cells(els: list) -> None:
    """In a grid with columns A, B, C... and rows 1, 2, 3..., the cells are called A1, B3 and so on (an empty
    one has no name of its own), and what is in them is their value."""
    cells = [e for e in els if e.role in ("dataitem", "headeritem", "header") and e.w > 0 and e.h > 0]
    heads = [e for e in cells if re.fullmatch(r"[A-Z]{1,2}", e.name or "")]
    tops = {}
    for e in heads:
        tops.setdefault(e.y, []).append(e)
    cols = max(tops.values(), key=len, default=[])
    if len(cols) < 3:
        return
    cols.sort(key=lambda e: e.x)
    lefts = {}
    for e in cells:
        if re.fullmatch(r"\d{1,6}", e.name or "") and e.x + e.w <= cols[0].x + 3 and e.y > cols[0].y:
            lefts.setdefault(e.x, []).append(e)
    rows = max(lefts.values(), key=len, default=[])
    if len(rows) < 3:
        return
    taken = {id(e) for e in cols} | {id(e) for e in rows}
    for e in cells:
        if id(e) in taken:
            continue
        cx, cy = e.x + e.w / 2, e.y + e.h / 2
        col = next((c for c in cols if c.x <= cx < c.x + c.w), None)
        row = next((r for r in rows if r.y <= cy < r.y + r.h), None)
        if col is not None and row is not None and e.w <= 1.5 * col.w and e.h <= 1.5 * row.h:
            e.value, e.name = e.value or e.name, f"{col.name}{row.name}"


def name_fields(els: list[Element]) -> None:
    """A field that says nothing about itself goes by the text beside or above it, else by a number: one
    without any name could be neither seen in the list nor asked for."""
    texts = [e for e in els if e.role == "text" and e.name and len(e.name) <= 60]
    n = 0
    for f in sorted((e for e in els if not e.name and e.role in ("textfield", "combobox", "dropdown")),
                    key=lambda e: (e.y, e.x)):
        near = []
        for t in texts:
            beside = abs((t.y + t.h / 2) - (f.y + f.h / 2)) <= max(f.h, t.h) / 2 and 0 <= f.x - (t.x + t.w) <= 60
            above = 0 <= f.y - (t.y + t.h) <= 24 and abs(t.x - f.x) <= 24
            if beside or above:
                near.append((f.x - (t.x + t.w) if beside else 60 + f.y - (t.y + t.h), t.name))
        if near:
            f.name = min(near)[1].rstrip(" :*")
        if not f.name:
            n += 1
            f.name = f"unnamed field {n}"


def _desktop_dirs() -> list[str]:
    dirs = []
    for env, sub in (("USERPROFILE", "Desktop"), ("OneDrive", "Desktop"), ("PUBLIC", "Desktop")):
        base = os.environ.get(env)
        if base and os.path.isdir(os.path.join(base, sub)):
            dirs.append(os.path.join(base, sub))
    try:  # where Windows says the Desktop is (moved, or redirected to OneDrive)
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0 and os.path.isdir(buf.value):
            dirs.append(buf.value)
    except (AttributeError, OSError):
        pass
    return list(dict.fromkeys(os.path.normcase(d) for d in dirs))


def desktop_kinds(dirs: list[str] | None = None) -> dict[str, str]:
    """Desktop icon name (as shown, casefolded) -> "File folder", "Shortcut" or "File".

    The desktop's icons don't report their type through UI Automation; the files
    behind them do. Names are shown without .lnk, and often without extensions.
    """
    kinds: dict[str, str] = {}
    for d in _desktop_dirs() if dirs is None else dirs:
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            if e.name.lower() == "desktop.ini":
                continue
            stem, ext = os.path.splitext(e.name)
            if e.is_dir():
                kinds[e.name.casefold()] = "File folder"
            elif ext.lower() in (".lnk", ".url"):
                kinds.setdefault(stem.casefold(), "Shortcut")
            else:
                kinds.setdefault(e.name.casefold(), "File")
                kinds.setdefault(stem.casefold(), "File")
    return kinds


_reader: _Reader | None = None


def _the_reader() -> "_Reader | None":
    global _reader
    if sys.platform != "win32":
        return None
    if _reader is None:
        _reader = _Reader()
    return _reader


def window_text(hwnd: int, max_chars: int = 20_000) -> str:
    """Everything one window says, in front or not: its title, then its page's text in one call where it offers
    that, else the names and values of what is in it. For watching a window without touching it."""
    r = _the_reader()
    if r is None or not hwnd or not r.user32.IsWindow(wintypes.HWND(hwnd)):
        return ""
    title = ctypes.create_unicode_buffer(512)
    r.user32.GetWindowTextW(wintypes.HWND(hwnd), title, 512)
    with r._lock:
        try:
            for _, _, rng in r._page_ranges(hwnd):
                text = tidy_text(r._range_text(rng, max_chars))
                if text:
                    return f"{title.value}\n{text}"
        except OSError:
            pass
        try:
            els = r._read_window(hwnd)
        except OSError:
            els = []
    parts = [title.value] + [" ".join(x for x in (e.name, e.value) if x) for e in els]
    return "\n".join(p for p in parts if p)[:max_chars]


def read_below(max_chars: int = 6000) -> str:
    """The text that is there but scrolled out of view ("" when none, or off Windows)."""
    r = _the_reader()
    return r.below(max_chars) if r else ""


def enlarge_window(_=None) -> bool:
    """The window in use fills the screen now, and didn't before (Skyhand's own pill may stand in front of it)."""
    r = _the_reader()
    return bool(r and r.enlarge())


def nudge_page(times: int | None = None) -> bool:
    """A browser tab shown for the first time may not hand out its page, however often its window is asked for it,
    until something is asked about a point on it, as a screen reader following the mouse does (nothing moves).
    When that didn't help twice, its window is made a little shorter for a moment, then exactly as it was."""
    r = _the_reader()
    if not r:
        return False
    box, hwnd = wintypes.RECT(), r.user32.GetForegroundWindow()
    if not hwnd or not r._class(hwnd).startswith("Chrome_WidgetWin"):
        return False
    r.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(box))
    with r._lock:
        found = r._at(r._uia(), wintypes.POINT((box.left + box.right) // 2, (box.top + box.bottom) // 2)) is not None
    w, h = box.right - box.left, box.bottom - box.top
    if (times or 0) >= 2 and h >= 200 and not any(r.user32.GetAsyncKeyState(b) & 0x8000 for b in (1, 2, 4)):
        keep = 0x0002 | 0x0004 | 0x0010 | 0x0200  # its place, its layer, the keyboard and the windows over it
        r.user32.SetWindowPos(wintypes.HWND(hwnd), None, 0, 0, w, h - (1 if times == 2 else 40), keep)
        time.sleep(0.12 if times == 2 else 0.3)
        r.user32.SetWindowPos(wintypes.HWND(hwnd), None, 0, 0, w, h, keep)
        found = True
    return found


def page_viewport() -> tuple[str, tuple[int, int, int, int]] | None:
    """The window in front, when it is a Chromium browser: its title and the area its page is drawn in (screen
    pixels), from the page's own child window."""
    user32 = ctypes.windll.user32
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    was = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels, as UI Automation gives them
    try:
        return _page_viewport(user32)
    finally:
        if was:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(was))


def _page_viewport(user32) -> tuple[str, tuple[int, int, int, int]] | None:
    front = user32.GetForegroundWindow()
    cls = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(front, cls, 64)
    if not cls.value.startswith("Chrome_WidgetWin"):
        return None
    title = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(front, title, 512)
    best: list[tuple[int, tuple[int, int, int, int]]] = []

    def each(h, _):
        c = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(h, c, 64)
        if c.value == "Chrome_RenderWidgetHostHWND" and user32.IsWindowVisible(h):
            r = wintypes.RECT()
            user32.GetWindowRect(h, ctypes.byref(r))
            w, hh = r.right - r.left, r.bottom - r.top
            if w > 100 and hh > 100:
                best.append((w * hh, (r.left, r.top, w, hh)))
        return True

    user32.EnumChildWindows(front, ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
    return (title.value, max(best)[1]) if best else None


def find_named(words: str) -> list[Element]:
    """What is in view with these words in its name (the app searches)."""
    r = _the_reader()
    return r.named(words) if r else []


def set_range_at(x: float, y: float, value: float | None) -> dict:
    """Set the slider at this point (screen pixels) directly, as its app does (see _Reader.set_range_at)."""
    r = _the_reader()
    if r is None:
        return {"ok": False, "why": "not on Windows"}
    try:
        return r.set_range_at(x, y, value)
    except OSError as exc:
        return {"ok": False, "why": str(exc)}


def press_at(x: float, y: float) -> dict:
    """Use the control at this point (screen pixels) without the mouse (see _Reader.press_at)."""
    r = _the_reader()
    if r is None:
        return {"ok": False, "why": "not on Windows"}
    try:
        return r.press_at(x, y)
    except OSError as exc:
        return {"ok": False, "why": str(exc)}


def reveal(name: str) -> str:
    """Scroll the control with this name into view; returns its own name, "" when there is none."""
    r = _the_reader()
    return r.reveal(name) if r else ""


def read_frame(hwnd: int | None = None, need_page: bool = True) -> list[Element]:
    """See _Reader.read_frame."""
    global _reader
    if sys.platform != "win32":
        return []
    if _reader is None:
        _reader = _Reader()
    return _reader.read_frame(hwnd, need_page)


ADDRESS_NAME = re.compile(r"address (?:and search )?bar|location bar|omnibox|search or (?:enter|type) (?:web )?address", re.I)


def fixed_address(els: list[Element]) -> None:
    """A browser window with no tabs (a pop-up, an app window) shows its address read-only: typing there opens
    nothing, so it is listed as text that says so, not as a field to click and type into."""
    if any(e.role == "tabitem" for e in els):
        return
    for e in els:
        if e.role in ("textfield", "combobox") and ADDRESS_NAME.search(e.name):
            e.role, e.actionable = "text", False
            e.name = "Address of this pop-up window (read-only: it can't go to another address)"


def browser_bar(hwnd: int | None = None) -> tuple[bool, Element | None] | None:
    """(whether the browser window has a row of tabs, its address field): a window with tabs is one an address
    can be typed into; a pop-up or app window has none, and its address field is read-only. None when the window
    can't be read this way (then nothing is known)."""
    els = read_frame(hwnd, need_page=False)  # (a window behind others may not give its page: not needed here)
    if not els:
        return None
    tabs = any(e.role == "tabitem" for e in els)
    field = next((e for e in els if e.role in ("textfield", "combobox") and ADDRESS_NAME.search(e.name)), None)
    return tabs, field


def read_foreground() -> list[Element]:
    """The window in front, as elements in screen pixels ([] off Windows or on failure)."""
    global _reader
    if sys.platform != "win32":
        return []
    if _reader is None:
        _reader = _Reader()
    return _reader.read()


def landing(rect, points) -> tuple[int | None, str]:
    """See _Reader.landing. (0, "") where there is nothing to ask."""
    global _reader
    if sys.platform != "win32":
        return 0, ""
    if _reader is None:
        _reader = _Reader()
    return _reader.landing(rect, points)


def click_spots(box, point) -> list[tuple[int, int]]:
    """Places to try on a control, best first: the chosen point, then others well inside it (a link
    wrapped over two lines has nothing at its centre; a row may have another button there)."""
    x, y, w, h = box
    spots = [(int(point[0]), int(point[1]))]
    for fx, fy in ((0.5, 0.5), (0.25, 0.5), (0.75, 0.5), (0.5, 0.25), (0.5, 0.75), (0.1, 0.25), (0.9, 0.75)):
        p = int(x + w * fx), int(y + h * fy)
        if p not in spots and (w > 16 or h > 16):
            spots.append(p)
    return spots


def lands(rect, hit: Element, slack: float = 4) -> bool:
    """Does a click whose topmost element is `hit` reach the control at `rect`?"""
    x, y, w, h = rect
    hx, hy, hw, hh = hit.x, hit.y, hit.w, hit.h
    if hx >= x - slack and hy >= y - slack and hx + hw <= x + w + slack and hy + hh <= y + h + slack:
        # It, or something in it. A much smaller control inside is another target (a row's own menu button).
        return not (hit.actionable and hit.role != "image" and hw * hh < 0.5 * w * h)
    if hx <= x + slack and hy <= y + slack and hx + hw >= x + w - slack and hy + hh >= y + h - slack:
        return True  # what holds it: some apps only report the container
    ix = max(0.0, min(x + w, hx + hw) - max(x, hx))
    iy = max(0.0, min(y + h, hy + hh) - max(y, hy))
    return ix * iy > 0.5 * min(w * h, hw * hh) and not hit.actionable


def surrounds(rect, hit: Element, slack: float = 4) -> bool:
    """Is `hit` what is around the control (its paragraph, pane or page) rather than the control?"""
    x, y, w, h = rect
    return (hit.x <= x + slack and hit.y <= y + slack and hit.x + hit.w >= x + w - slack and hit.y + hit.h >= y + h - slack
            and hit.w * hit.h > 1.3 * w * h)


def only_holds(rect, hit: Element) -> bool:
    """Is `hit` something much larger than the control: the page or pane around it, not the control itself?"""
    return hit.w * hit.h > 2 * rect[2] * rect[3]


def table_payload(elements: list[Element], frame_seq: int, width: int, height: int,
                  origin: tuple[float, float], size: tuple[float, float], table: str) -> dict:
    """An `ax.elements` payload (elements.parse_table) with rects in the frame's pixels.

    origin/size: the captured display in screen pixels; the frame is that display
    scaled to width x height. Actionable, enabled elements come first, then the
    rest in reading order (top to bottom, left to right).
    """
    sx, sy = width / max(1.0, size[0]), height / max(1.0, size[1])
    rows = []
    for e in elements:
        x, y = round((e.x - origin[0]) * sx), round((e.y - origin[1]) * sy)
        w, h = max(1, round(e.w * sx)), max(1, round(e.h * sy))
        rows.append((not (e.actionable and e.enabled), y // 8, x, e, x, y, w, h))
    rows.sort(key=lambda r: r[:3])
    out = []
    for n, (_, _, _, e, x, y, w, h) in enumerate(rows, 1):
        d = {"n": n, "role": e.role, "x": x, "y": y, "w": w, "h": h}
        if e.name:
            d["title"] = e.name
        if e.value and e.value != e.name:
            d["value"] = e.value
        if not e.enabled:
            d["enabled"] = False
        if e.focused:
            d["focused"] = True
        out.append(d)
    return {"table": table, "frame_seq": frame_seq, "frame": [width, height], "elements": out}
