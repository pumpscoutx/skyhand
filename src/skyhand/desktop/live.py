"""Live mode on this PC: the screen streams to a realtime model (live.LiveAgent) that acts with
tool calls while it keeps watching, instead of the screenshot -> reply -> act loop.

WindowsLiveHost is what LiveAgent needs from its host (server.session.Session on the Mac): a
clock, the frame ring, events, `live_act` for command lines, and the element list (UI
Automation) that turns "the Search button" into a place on screen. Every action goes through the
same checks as a task: keys only go to the window Skyhand saw, Esc twice stops, and your own
mouse or keyboard cancels what the model is doing.
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from ..act.focus import failed
# The live resolver (live.resolve) matches "the Pricing link" with the Mac's role names.
SLOW_READ_S = 0.12  # a list that took this long is not read again while the screen is the same...
SAME_SCREEN_S = 2.0  # ...for this long at most
LOOK_AGE_S = 0.2  # how old the last look at the screen may be for that

AX_ROLES = {
    "button": "AXButton", "splitbutton": "AXMenuButton", "link": "AXLink", "textfield": "AXTextField",
    "combobox": "AXComboBox", "dropdown": "AXPopUpButton", "checkbox": "AXCheckBox", "radiobutton": "AXRadioButton",
    "tabitem": "AXTab", "menuitem": "AXMenuItem", "listitem": "AXCell", "dataitem": "AXCell", "treeitem": "AXRow",
    "headeritem": "AXCell", "text": "AXStaticText", "image": "AXImage", "slider": "AXSlider",
}
SAYS_LITTLE = 6  # fewer named things than this in the window in front: it draws its own screen


def says_little(els) -> bool:
    """The app in front lists next to nothing about its screen (a game, a drawn app, a remote desktop): fewer named
    things than SAYS_LITTLE below its title bar."""
    from ..act import ocr_win

    win = ocr_win.front_window()
    if win is None or win[2] < 300 or win[3] < 200:
        return False
    x, y, w, h = win
    named = [e for e in els or () if e.name.strip() and e.role not in ("document", "window", "titlebar", "pane")
             and x <= e.x + e.w / 2 <= x + w and y + 48 <= e.y + e.h / 2 <= y + h]
    return len(named) < SAYS_LITTLE


ELEMENTS_FRESH_S = 0.65  # default; WindowsLiveHost uses cfg.live_elements_cache_s when set


def _scene(elements: list[dict] | None) -> str:
    import ctypes
    from ctypes import wintypes

    from ..act.focus import BROWSERS, SHELL_CLASSES, process_name

    user32 = ctypes.windll.user32
    user32.GetWindow.restype = wintypes.HWND
    user32.GetForegroundWindow.restype = wintypes.HWND

    def title(h) -> str:
        b = ctypes.create_unicode_buffer(160)
        user32.GetWindowTextW(wintypes.HWND(h), b, 160)
        return " ".join(b.value.split())

    def app(h) -> str:
        return re.sub(r"\.exe$", "", process_name(_pid_of(h)), flags=re.I)

    front = user32.GetForegroundWindow()
    if not front:
        return ""
    me = os.getpid()
    if _pid_of(front) == me:
        return ""
    said = f"In front: “{title(front)[:90] or 'a window with no title'}” ({app(front)})"
    owner = user32.GetWindow(front, 4)  # GW_OWNER
    if owner:
        said += (f", a dialog of “{title(owner)[:60]}”"
                 + (" that has to be answered or closed before that window takes anything else"
                    if not user32.IsWindowEnabled(owner) else ""))
    elif process_name(_pid_of(front)) in BROWSERS and elements is not None and elements and not any(
            e.get("role") in ("tabitem", "AXTab", "tab") for e in elements):
        said += ", a pop-up window of the browser (no tabs: an address typed here opens nothing; the browser's own window is behind it)"
    behind: list[str] = []
    cls = ctypes.create_unicode_buffer(100)

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        if len(behind) >= 3:
            return False
        if int(h) == int(front) or not user32.IsWindowVisible(h) or user32.IsIconic(h) or user32.GetWindow(h, 4):
            return True
        user32.GetClassNameW(h, cls, 100)
        t = title(h)
        if t and cls.value not in SHELL_CLASSES and _pid_of(h) != me and user32.GetWindowLongW(h, -20) & 0x80 == 0:
            behind.append(f"“{t[:50]}” ({app(h)})")
        return True

    user32.EnumWindows(each, 0)
    if behind:
        said += ". Behind it: " + ", ".join(behind)
    return said + "."


def _windows_titled(words: str) -> list[tuple[int, str]]:
    """Open windows (titled, shown, not Skyhand's own) whose title holds all these words, front to back; a title
    that is exactly these words comes first."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetWindow.restype = wintypes.HWND
    want = [w for w in re.findall(r"\w+", words.casefold())]
    me, found = os.getpid(), []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        if user32.IsWindowVisible(h) and not user32.GetWindow(h, 4) and _pid_of(h) != me:
            b = ctypes.create_unicode_buffer(200)
            user32.GetWindowTextW(h, b, 200)
            t = " ".join(b.value.split())
            if t and want and all(w in t.casefold() for w in want):
                found.append((int(h), t))
        return True

    user32.EnumWindows(each, 0)
    found.sort(key=lambda ht: ht[1].casefold().strip() != words.casefold().strip())  # (stable: front to back otherwise)
    return found


def _along(x: float, w: float) -> list[float]:
    """Places across the whole of a field, the left part first (where its text starts), its ends left out."""
    if w <= 48:
        return [x + w / 2]
    n = max(2, min(16, int((w - 48) // 40) + 1))
    return [x + 24 + i * (w - 48) / (n - 1) for i in range(n)]


def _front_of(frame) -> int:
    front = (getattr(frame, "meta", None) or {}).get("front") or ()
    return int(front[0]) if front else 0


def _in_front(title: str, got: dict) -> bool:
    """Whether the extension's answer is about the window in front, and not another tab, window or browser profile
    (the extension answers for the browser it is in, whatever stands in front)."""
    tab = str(got.get("tabTitle") or got.get("title") or "")
    return got.get("focused") is not False and (not tab or title.startswith(tab[:60]))


def _own_shown(classes: tuple[str, ...]) -> list[int]:
    """Skyhand's own windows of these kinds that are up and show in pictures of the screen."""
    import ctypes
    from ctypes import wintypes

    user32, out = ctypes.windll.user32, []
    for name in classes:
        h = user32.FindWindowExW(None, None, name, None)
        while h:
            how = wintypes.DWORD()
            if user32.IsWindowVisible(h) and user32.GetWindowDisplayAffinity(h, ctypes.byref(how)) and how.value == 0:
                out.append(h)
            h = user32.FindWindowExW(None, h, name, None)
    return out


def _area(h: int) -> tuple[int, int, int, int]:
    import ctypes
    from ctypes import wintypes

    r = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _own_window(h: int) -> bool:
    """Skyhand's own (its orb, its pill): a click goes through them to what is underneath."""
    import ctypes

    cls = ctypes.create_unicode_buffer(64)
    ctypes.windll.user32.GetClassNameW(h, cls, 64)
    return bool(h) and (_pid_of(h) == os.getpid() or cls.value.startswith("Skyhand"))


def _window_name(h: int) -> str:
    import ctypes

    cls = ctypes.create_unicode_buffer(64)
    ctypes.windll.user32.GetClassNameW(h, cls, 64)
    return f"{cls.value or 'nothing'}#{h}"


def _root_at(gx: float, gy: float) -> int:
    """The top-level window that a click at this screen point would land in (0 when none)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.WindowFromPoint.argtypes = (wintypes.POINT,)
    user32.GetAncestor.restype = wintypes.HWND
    under = user32.WindowFromPoint(wintypes.POINT(int(gx), int(gy)))
    return int(user32.GetAncestor(under, 2) or 0) if under else 0


def _pid_of(hwnd: int) -> int:
    import ctypes
    from ctypes import wintypes

    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def _cursor() -> tuple[int, int] | None:
    """Where the mouse pointer is, in screen pixels (None where that can't be read)."""
    try:
        import ctypes
        from ctypes import wintypes

        pt = wintypes.POINT()
        return (pt.x, pt.y) if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)) else None
    except Exception:
        return None


class WindowsLiveHost:
    def __init__(self, cfg, emit: Callable[[dict], Any] | None = None, live: bool = True,
                 on_audio: Callable[[bytes], Any] | None = None):
        self.cfg = cfg
        self.live = live
        self._emit = emit or (lambda ev: None)
        self.on_audio = on_audio
        self.job = None  # planner task while live mode keeps the same screen session
        self.can_delegate = False
        self._decider = None
        self._delegate_elements = None
        self.current = None
        from pathlib import Path as _P

        self.download_dirs = [str(_P.home() / "Downloads")]  # where finish looks for a new download
        self.agent = None
        self.capturer = self.executor = self.monitor = self.brain = None
        self.clock = self.ring = self.tasks = None
        self._input_t = self._read_done_t = 0.0  # last input sent; last list read
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live-uia")
        self._elements: tuple[float, Any, list[dict]] | None = None  # (read at, screen mark, elements)
        self.user_interrupts = 0
        self._open_url_lock = asyncio.Lock()
        self._last_open_url = ""
        self._last_open_t = 0.0
        self._elements_fresh_s = ELEMENTS_FRESH_S
        from ..server.extension import page_media, read_page

        # A web page in front, as the page itself lists it (through the Skyhand extension): at once, where Chrome
        # hands a fresh page to Windows only after seconds. None when no extension answers: Windows' list stands.
        self.page_reader = read_page
        self.page_media = page_media  # the front tab's player, controlled directly (act/media.py)
        self.page_stats = {"used": 0, "none": 0, "ms": 0.0}
        self.read_seen = sys.platform == "win32"  # the words drawn on screen, read on this PC (act/ocr_win.py)
        self._seen: tuple | None = None
        self._uia_watch = None

    # ------------------------------------------------------------ lifecycle
    async def open(self) -> "WindowsLiveHost":
        from ..act.backends import input_monitor, live_backend
        from ..act.quartz import DryRunBackend
        from ..brain import Brain, BrainConfig
        from ..capture.backends import make_backend
        from ..capture.capturer import Capturer
        from ..capture.displays import pick_display
        from ..capture.gate import ChangeGate
        from ..capture.ring import FrameRing
        from ..clock import SessionClock
        from ..decide import get_decider
        from ..providers import get_provider
        from ..act import media
        from ..safety import KillSwitch, SafetyGate
        from ..tasks import TaskStore
        from .runner import AnnouncingExecutor
        from .voice import task_decider_spec

        if sys.platform == "win32" and self.live:
            media.warm()  # (Windows' media controls take a moment the first time: ready before they're asked)
            from ..act import shell as _shell

            _shell.warm()
        cfg = self.cfg
        self._elements_fresh_s = float(getattr(cfg, "live_elements_cache_s", ELEMENTS_FRESH_S))
        cap_fps = float(getattr(cfg, "live_fps", cfg.fps)) if self.live else cfg.fps
        self.clock = SessionClock()
        self.capturer = Capturer(make_backend("auto", cfg.exclude_bundle_ids), pick_display(cfg.display), self.clock,
                                 FrameRing(cfg.ring_size), fps=max(cfg.fps, cap_fps) if self.live else cfg.fps,
                                 max_edge=cfg.max_edge, jpeg_quality=cfg.jpeg_quality,
                                 gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s))
        if self.live and sys.platform == "win32":
            from ..act import focus

            self.capturer.front = focus.front_window
        self.capturer.start()
        self.ring = self.capturer.ring
        self.killswitch = KillSwitch()
        self.executor = AnnouncingExecutor(live_backend() if self.live else DryRunBackend(), self.clock,
                                           self.killswitch, live=self.live, on_action=self._emit)
        self.executor.press_direct = bool(getattr(cfg, "live_press_direct", False))  # (off unless switched on)
        decider = get_decider(task_decider_spec(cfg), cfg)
        self._decider = decider
        self.tasks = TaskStore(Path(cfg.data_dir) / "tasks.sqlite", fresh=True)
        from ..config import split_spec

        self.can_delegate = self.live and split_spec(cfg.provider)[0] != "fake"
        # The brain only carries out lines here (the realtime model writes them): its dispatch
        # has the focus guard, safety gate and timing every task uses.
        self.brain = Brain(provider=get_provider("fake:demo", cfg), decider=decider, ring=self.ring,
                           executor=self.executor, gate=SafetyGate(decider, mode="off", live=self.live, confirm=self._confirm),
                           clock=self.clock, killswitch=self.killswitch, tasks=self.tasks,
                           printer=lambda line: None, config=BrainConfig(dry_run=not self.live))
        self.brain.task = "Live"
        if self.live and sys.platform == "win32":
            self.brain.front = focus.front_window
        self.monitor = input_monitor(self.killswitch, on_user_input=self._user_input,
                                     on_kill=lambda: self._emit({"kind": "note", "text": "Stopped: Esc pressed twice"})).start()
        if self.live and self.monitor.error:
            await self.close()
            raise RuntimeError(f"Skyhand cannot watch for Esc to stop it ({self.monitor.error}), so it will not act.")
        fast = float(os.environ.get("SKYHAND_LIVE_FRAME_S", "0.2"))
        if await self.ring.wait_first(timeout=fast) is None:
            await self.ring.wait_first(timeout=max(0.5, 5.0 - fast))
        if sys.platform == "win32" and self.live and os.environ.get("SKYHAND_UIA_WATCH", "1") != "0":
            from ..act import uia_watch

            if uia_watch.start is not None:
                self._uia_watch = uia_watch.start(self._screen_changed)
        return self

    async def close(self) -> None:
        if self._uia_watch is not None:
            self._uia_watch.stop()
            self._uia_watch = None
        if self.executor:
            self.executor.release_all()
        if self.monitor:
            self.monitor.stop()
        if self.capturer:
            await asyncio.to_thread(self.capturer.stop)
        self._pool.shutdown(wait=False)

    def _screen_changed(self) -> None:
        """UI Automation events or extension page.dirty: cached lists may be wrong."""
        self.invalidate_elements()
        self._elements = None
        seen = getattr(self, "_page_items", None)
        if seen is not None:
            self._page_items = None

    def _user_input(self, kind: str) -> None:
        # Only interrupt while Skyhand is allowed to act on this request (not idle listening).
        self.user_interrupts += 1
        self.user_input_t = time.monotonic()  # (a screen read before this may be out of date)
        agent = self.agent
        if agent is None or not getattr(agent, "may_act", False):
            return
        if getattr(agent, "guiding", False):  # showing the user how: their own clicks and keys are the steps
            agent.user_did(kind, _cursor() if "key" not in kind else None)
            return
        agent.cancel_tools()
        self._emit({"kind": "note", "text": f"Stopped what it was doing: you used the {kind.split('_')[0]}"})

    async def _confirm(self, cmd, verdict) -> bool:
        """What the safety gate would ask about: only a drag this request's own drawing or moving
        step worked out, or Ctrl held to select what it moves, once. Everything else it stops stays stopped."""
        lines = getattr(self.agent, "pressable", None) or set()
        selecting = cmd.raw in ("hold ctrl", "hold cmd") or (  # (a click stopped for any other reason stays stopped)
            cmd.verb == "click" and str(getattr(verdict, "reason", "")).startswith("held input"))
        if (cmd.verb in ("drag", "stroke") or selecting) and cmd.raw in lines:
            lines.discard(cmd.raw)
            return True
        return False

    # --------------------------------------------------- what LiveAgent calls
    async def emit(self, kind: str, **kw) -> None:
        self._emit({"kind": kind, **kw})

    async def emit_media(self, channel: int, data: bytes) -> None:
        if self.on_audio is not None:
            self.on_audio(data)

    async def open_url(self, url: str) -> None:
        """Open a URL with visible keyboard input (the address bar of a browser window, else the Run dialog), and
        make sure it really opened: typed into a window with tabs (never a pop-up or a dialog in front, whose own
        field would take the address), checked in the address bar before Enter, and done only once the address
        bar shows the site. Raises when it can't say so; the model then does it the usual way."""
        if self.killswitch.stopped:
            raise RuntimeError("stopped (Esc pressed twice)")
        async with self._open_url_lock:  # one at a time: two at once would click and type over each other
            if url == self._last_open_url and time.monotonic() - self._last_open_t < 8.0:
                return  # (opened a moment ago, and it worked)
            await self._open_url(url)
            self._last_open_url, self._last_open_t = url, time.monotonic()

    async def _open_url(self, url: str) -> None:
        from ..act import uia_win
        from ..act.focus import BROWSERS, bring_forward, browser_windows, front_window, process_name

        ms = int(os.environ.get("SKYHAND_OPEN_NAV_MS", "120"))
        settle = int(os.environ.get("SKYHAND_OPEN_SETTLE_MS", "450"))
        typed = re.sub(r"^https?://", "", url).rstrip("/")
        host = re.sub(r"^www\.", "", typed.split("/")[0]).lower()

        def bar(h=None):
            try:
                return uia_win.browser_bar(h)
            except OSError:
                return None

        async def bar_soon(test, tries: int, gap: float):
            got = None
            for _ in range(tries):
                got = await asyncio.to_thread(bar)
                if got is not None and test(got):
                    return got
                await asyncio.sleep(gap)
            return got

        front = await asyncio.to_thread(front_window)
        target, known = None, None
        if front and process_name(front[2]) in BROWSERS:
            known = await asyncio.to_thread(bar, front[0])
            if known is None or known[0]:
                target = front[0]  # a window with tabs (or one that can't be read: as before)
        if target is None:
            # A pop-up, a dialog or another program is in front: the browser's own window with tabs behind it
            wins = await asyncio.to_thread(browser_windows)
            if front and process_name(front[2]) in BROWSERS:
                # a browser's pop-up in front: that browser's own window, never another browser or profile
                wins = [h for h in wins if _pid_of(h) == front[2]]
            for h in wins:
                got = await asyncio.to_thread(bar, h)
                if got and got[0]:
                    t0 = self.clock.now()
                    if await asyncio.to_thread(bring_forward, h):
                        target, known = h, got
                        self._own_focus(front_window)
                        try:  # a picture that shows it in front: what the next click is checked against
                            await self.ring.wait_for(lambda f: f.t > t0 and _front_of(f) == h, timeout=1.0)
                        except Exception:
                            pass
                    break
        if target is not None and known is not None and known[1] is not None:
            # The address bar is clicked where Windows says it is: a key combination alone may land nowhere
            # (a window brought forward is in front but not always given the keys), and the click is checked.
            from ..act.mapping import Mapping

            now_bar = await asyncio.to_thread(bar) or known
            f = now_bar[1] or known[1]
            frame = self.ring.newest()
            # a place on the address bar that is that window's own (a pop-up may lie over part of it)
            spot, under = None, set()
            for gx in _along(f.x, f.w):
                root = await asyncio.to_thread(_root_at, gx, f.y + f.h / 2)
                under.add(root)
                if frame and (root == target or _own_window(root)):
                    spot = Mapping.for_frame(frame).to_shot(gx, f.y + f.h / 2)
                    break
            out, got = [], None
            if spot is not None:
                out = await self.live_act([f"click {spot[0]} {spot[1]}"])
                got = await bar_soon(lambda b: b[1] is not None and b[1].focused, 8, 0.04)
            if not (got and got[1] is not None and got[1].focused):
                # covered, or the click didn't take: the browser's own key for its address bar, checked the same way
                if await asyncio.to_thread(lambda: (front_window() or (0,))[0]) != target:
                    if await asyncio.to_thread(bring_forward, target):
                        self._own_focus(front_window)
                out += await self.live_act(["press ctrl+l"])
                got = await bar_soon(lambda b: b[1] is not None and b[1].focused, 8, 0.04)
            if not (got and got[1] is not None and got[1].focused):
                raise RuntimeError(f"could not open {url}: the browser's address bar didn't take the click or the keys"
                                   f" (under the bar: {'free' if spot else 'covered by ' + ', '.join(map(_window_name, under - {target}))})")
            out += await self.live_act(["press ctrl+a", f'type "{url}"'])
            got = await bar_soon(lambda b: b[1] is not None and typed.lower() in b[1].value.lower(), 6, 0.04)
            if not (got and got[1] is not None and typed.lower() in got[1].value.lower()):
                await self.live_act(["press escape"])
                raise RuntimeError(f"could not open {url}: the address didn't reach the address bar")
            out += await self.live_act(["press enter"])
        elif target is not None:  # a browser that can't be read this way: keys, as before
            out = await self.live_act(["press ctrl+l", f"wait {ms}", f'type "{url}"', "press enter", f"wait {settle}"])
        else:
            out = await self.live_act(["press win+r", f"wait {max(ms, 150)}", f'type "{url}"', "press enter",
                                       f"wait {max(settle, 550)}"])
        bad = [x for x in out if failed(x)]
        if bad:
            raise RuntimeError(f"could not open {url}: {bad[-1][:160]}")
        if (known is not None and known[1] is not None) or target is None:
            def there(b) -> bool:  # (while the field has the keys it shows what was typed, not the page)
                return b[1] is not None and not b[1].focused and host in b[1].value.lower()

            got = await bar_soon(there, 50, 0.1)
            if got is not None and not there(got):
                raise RuntimeError(f"could not open {url}: the address bar shows "
                                   f"{(got[1].value if got[1] is not None else 'nothing')[:80]!r}")
        self._last_open_url, self._last_open_t = url, time.monotonic()

    def _own_focus(self, front_window) -> None:
        """Skyhand itself brought this window forward: its next keys and clicks may go there (the check that
        stops them when another window came to the front counts this one as Skyhand's own doing)."""
        brain = getattr(self, "brain", None)
        if brain is not None:
            brain._own_focus_t = self.clock.now()
            brain._own_front = front_window()

    async def bring_window(self, words: str) -> tuple[str, str]:
        """An open window whose title has these words, brought to the front: (its title, "") or ("", why not)."""
        if sys.platform != "win32" or not self.live:
            return "", "windows can't be switched here"
        from ..act.focus import bring_forward, front_window

        hits = await asyncio.to_thread(_windows_titled, words)
        if not hits:
            return "", f"no open window has {words!r} in its title: look at [Where things stand] for the titles"
        h, title = hits[0]
        if not await asyncio.to_thread(bring_forward, h):
            return "", f"Windows didn't let “{title[:60]}” come to the front"
        self._own_focus(front_window)
        t0 = self.clock.now()
        try:
            await self.ring.wait_for(lambda f: f.t > t0 and _front_of(f) == h, timeout=1.0)
        except Exception:
            pass
        self.invalidate_elements()
        return title, ""

    async def scene(self, elements: list[dict] | None = None) -> str:
        """One line on where things stand, for a new request: the window in front and what kind it is (a dialog
        that must be answered first, a browser's pop-up with no tabs), and the windows just behind it ("" when
        unknown). From Windows' own window list: no reading of any page, under a millisecond."""
        if sys.platform != "win32" or not self.live:
            return ""
        try:
            return await asyncio.to_thread(_scene, elements)
        except Exception:
            return ""

    async def reveal(self, name: str) -> str:
        """A control that has this name or shows these words: brought into view, and what it is called."""
        return str(await self._on_screen_thread("reveal", name, default="") or "")

    async def named(self, words: str) -> list[dict]:
        """Controls in view with these words in their name, in frame pixels like the element list."""
        page = await self._page() if self.page_reader is not None else None
        if page:  # the page's own list: there at once
            from ..live.page_items import to_elements

            (title, viewport), got = page
            want = " ".join(words.split()).casefold()
            els = [e for e in to_elements(got, viewport) if want in e.name.casefold()]
        else:
            els = await self._on_screen_thread("find_named", words, default=[]) or []
        frame = self.ring.newest()
        if not els or frame is None:
            return []
        from ..act import uia_win

        d = frame.display
        rows = uia_win.table_payload(els, frame.seq, frame.width, frame.height, (d.x, d.y),
                                     (d.width_pt, d.height_pt), "named")["elements"]
        for r in rows:
            r["role"] = AX_ROLES.get(r["role"], r["role"])
        return rows

    async def nudge_page(self, times: int = 0) -> bool:
        """Wake a page that shows nothing to read although its tab is in front."""
        return bool(await self._on_screen_thread("nudge_page", times, default=False))

    async def enlarge_window(self) -> bool:
        """The window in use fills the screen, when it didn't yet (something in it is cut off)."""
        grown = bool(await self._on_screen_thread("enlarge_window", None, default=False))
        if grown:
            self.invalidate_elements()
        return grown

    def front_window(self) -> int:
        """The window in front (0 where that can't be told)."""
        try:
            import ctypes

            return int(ctypes.windll.user32.GetForegroundWindow() or 0)
        except Exception:
            return 0

    async def window_text(self, hwnd: int) -> str:
        """All one window says, in front or not (for watching it, read-only)."""
        return str(await self._on_screen_thread("window_text", hwnd, default="") or "")

    async def read_below(self, max_chars: int = 6000) -> str:
        """The text scrolled out of view in the window in front."""
        return str(await self._on_screen_thread("read_below", max_chars, default="") or "")

    async def _on_screen_thread(self, what: str, arg, default=None):
        if sys.platform != "win32" or not self.live or self.killswitch.stopped:
            return default
        from ..act import uia_win

        try:
            return await asyncio.wait_for(
                asyncio.get_running_loop().run_in_executor(self._pool, getattr(uia_win, what), arg), 2.5)
        except Exception:
            return default

    def own_cover(self) -> list[tuple[int, int, int, int]]:
        """(any thread) Where Skyhand's own pill, card and pointer show in pictures of the screen (left, top, right, bottom):
        nowhere, unless the user lets recordings show them."""
        return [_area(h) for h in _own_shown(("SkyhandOrb", "SkyhandCard", "SkyhandPointer"))]

    def screen_part(self, part: tuple[int, int, int, int] | None = None, clear: bool = False):
        """(any thread) The screen as it is now, to the dot, or a part of it (left, top, width, height in screen
        dots): the picture, and where its corner stands on the screen. It stays on this computer. clear: without
        Skyhand's own windows, which stay on the screen itself."""
        if clear and (shown := _own_shown(("SkyhandOrb", "SkyhandCard", "SkyhandPointer"))):
            import ctypes

            user32 = ctypes.windll.user32
            try:
                for h in shown:
                    user32.SetWindowDisplayAffinity(h, 0x11)  # WDA_EXCLUDEFROMCAPTURE
                for _ in range(2):
                    ctypes.windll.dwmapi.DwmFlush()  # (the next picture Windows puts together leaves them out)
                return self.screen_part(part)
            finally:
                for h in shown:
                    user32.SetWindowDisplayAffinity(h, 0)
        import mss
        from PIL import Image

        kept = self.__dict__.setdefault("_grabbers", threading.local())
        if getattr(kept, "mss", None) is None:
            kept.mss = mss.mss()
        if part is None:
            d = self.ring.newest().display
            part = (int(d.x), int(d.y), int(d.width_pt), int(d.height_pt))
        shot = kept.mss.grab(dict(zip(("left", "top", "width", "height"), part)))
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX"), part[0], part[1]

    def invalidate_elements(self) -> None:
        """Drop cached UI lists so clicks after scroll/page keys use fresh AX geometry."""
        self._elements = None

    async def live_act(self, lines: list[str]) -> list[str]:
        from ..clock import ActionTiming
        from ..commands import Command, parse_line

        if self.killswitch.stopped:
            return ["denied: stopped (Esc pressed twice)"]
        frame = self.ring.newest()
        if frame is None:
            return ["error: no screen frame yet"]
        out = []
        for line in lines:
            cmd = parse_line(line, width=frame.width, height=frame.height)
            if not isinstance(cmd, Command):
                out.append(f"error: not a command: {line!r}")
                break
            now = self.clock.now()
            timing = ActionTiming(0, len(self.brain.timings) + 1, cmd.raw, frame.t, now, now, now, now)
            before = len(self.brain.confirmed)
            self._input_t = float("inf")  # whatever is read while it acts is not the screen after it
            try:
                await self.brain._dispatch(cmd, timing, frame)  # records the timing itself
            finally:
                self._input_t = time.monotonic()
            out.append(self.brain.confirmed[-1] if len(self.brain.confirmed) > before else f"{line} (ok)")
            aside = getattr(self.executor, "moved_aside", None)
            if aside:
                out[-1] += f" [Skyhand {'; '.join(aside)}]"
                aside.clear()
            if cmd.verb == "scroll" or (
                cmd.verb == "press"
                and any(k in " ".join(cmd.args.get("keys", [])).lower() for k in ("pagedown", "pageup", "home", "end"))
            ):
                self.invalidate_elements()
            frame = self.ring.newest() or frame
        return out

    async def page_act(self, x: float, y: float, kind: str, name: str = "", text: str = "") -> dict | None:
        """A control of the web page in front used directly, at this point (frame pixels): see extension/page_act.js.
        None when no extension answers or no page is in front."""
        from ..act import uia_win
        from ..server.extension import page_act

        frame = self.ring.newest()
        if frame is None or frame.display is None:
            return None
        d = frame.display
        gx, gy = d.x + x * d.width_pt / frame.width, d.y + y * d.height_pt / frame.height
        seen = getattr(self, "_page_items", None)
        viewport = seen[1] if seen and time.monotonic() - seen[0] < 10.0 else None
        if viewport is None:
            vp = await asyncio.get_running_loop().run_in_executor(self._pool, uia_win.page_viewport)
            viewport = vp[1] if vp else None
        if viewport is None:
            return None
        vx, vy, vw, vh = viewport
        if not (vx <= gx < vx + vw and vy <= gy < vy + vh):
            return None
        return await page_act({"px": gx - vx, "py": gy - vy, "vw_px": vw, "vh_px": vh, "kind": kind, "name": name, "text": text})

    async def set_slider(self, x: float, y: float, value: float | None) -> dict:
        """The slider at this point (frame pixels) set to `value` directly, as its app sets it (act/uia_win.py)."""
        if sys.platform != "win32":
            return {"ok": False, "why": "not on Windows"}
        from ..act import uia_win

        frame = self.ring.newest()
        if frame is None or frame.display is None:
            return {"ok": False, "why": "no screen frame yet"}
        d = frame.display
        sx, sy = d.width_pt / frame.width, d.height_pt / frame.height
        try:
            return await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(
                self._pool, uia_win.set_range_at, d.x + x * sx, d.y + y * sy, value), 2.0)
        except Exception as exc:
            return {"ok": False, "why": str(exc) or "no answer"}

    async def ax_query(self, *, fresh: bool = False, max_age: float = 0.0) -> list[dict] | None:
        """The elements of the window in front, in the newest frame's pixels (UI Automation). `fresh`
        reads them now; with `max_age` a list read since the last input and no older than that will do."""
        if sys.platform != "win32":
            return None
        from ..act import uia_win

        frame = self.ring.newest()
        if frame is None or frame.display is None:
            return None
        mark = getattr(self.ring, "last_changed_t", None)
        if fresh and max_age > 0 and self._elements and self._elements[0] >= self._input_t \
                and time.monotonic() - self._read_done_t <= max_age:
            return self._elements[2]
        watch = getattr(self, "_uia_watch", None)
        if fresh and self._same_screen() and not (watch and watch.peek_dirty()):
            return self._elements[2]
        if (
            not fresh
            and self._elements
            and self._elements[1] == mark
            and time.monotonic() - self._elements[0] < self._elements_fresh_s
        ):
            return self._elements[2]
        t0 = time.monotonic()
        els = None
        page = asyncio.ensure_future(self._page()) if self.page_reader is not None else None
        if page is not None:
            # The page's own list and the browser's own controls at once; Windows' reading of the whole page (up to
            # seconds on a long one) only when the page doesn't answer or holds frames it can't read into.
            loop = asyncio.get_running_loop()
            frame_only = loop.run_in_executor(self._pool, uia_win.read_frame)
            got = await page
            try:
                bar = await frame_only
            except OSError:
                bar = []
            from ..live.page_items import frames as _frames

            if got and bar and (got[1] or {}).get("items") and not _frames(got[1], got[0][1]):
                els = self._with_page(bar, got)
                page = None
            else:
                page = asyncio.ensure_future(asyncio.sleep(0, result=got))  # (the answer already in, merged below)
        for attempt in range(2 if els is None else 0):
            try:
                els = await asyncio.get_running_loop().run_in_executor(self._pool, uia_win.read_foreground)
                break
            except OSError:
                # A busy app can fail a UI Automation call (0x80040201): try once more, then the last list.
                if attempt == 1:
                    if page is not None:
                        page.cancel()
                    return self._elements[2] if self._elements else None
                await asyncio.sleep(0.1)
        if page is not None:
            els = self._with_page(els, await page)
        if self.read_seen and says_little(els):
            # An app that draws its own screen lists next to nothing: the words it shows, as Windows reads them
            seen = await self._seen_phrases()
            if seen:
                els = list(els) + [uia_win.Element("text", p["text"], "", p["x"], p["y"], p["w"], p["h"], True, False)
                                   for p in seen]
        d = frame.display
        rows = uia_win.table_payload(els, frame.seq, frame.width, frame.height, (d.x, d.y),
                                     (d.width_pt, d.height_pt), "live")["elements"]
        for r in rows:
            r["role"] = AX_ROLES.get(r["role"], r["role"])
        from ..live.ax_enrich import enrich_candidates

        rows = enrich_candidates(rows)
        self._elements, self._read_done_t = (t0, mark, rows), time.monotonic()
        w = getattr(self, "_uia_watch", None)
        if w is not None:
            w.clear_dirty()
        return rows

    async def _seen_phrases(self, fresh: bool = False) -> list[dict] | None:
        """The phrases drawn in the window in front (Windows' text recognition), in screen pixels; kept for the
        same screen."""
        from ..act import ocr_win

        frame = self.ring.newest()
        key = frame.seq if frame is not None else None
        kept = self._seen
        if not fresh and kept is not None and kept[0] == key and key is not None and time.monotonic() - kept[1] < 1.0:
            return kept[2]
        try:
            got = await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(None, ocr_win.read_window), 3.0)
        except Exception:
            got = None
        self._seen = (key, time.monotonic(), got)
        return got

    async def seen_text(self, fresh: bool = False) -> list[dict]:
        """The phrases drawn in the window in front, in frame pixels like the element list: for the resolver, when
        what is named isn't listed (drawn on a canvas, in a picture, by an app that lists nothing)."""
        if sys.platform != "win32" or not self.live or not self.read_seen:
            return []
        seen = await self._seen_phrases(fresh)
        frame = self.ring.newest()
        if not seen or frame is None or frame.display is None:
            return []
        d = frame.display
        sx, sy = frame.width / d.width_pt, frame.height / d.height_pt

        def box(b):
            return {"x": round((b["x"] - d.x) * sx), "y": round((b["y"] - d.y) * sy), "w": max(1, round(b["w"] * sx)),
                    "h": max(1, round(b["h"] * sy))}

        return [{**box(p), "text": p["text"], "words": [(t, *box({"x": x, "y": y, "w": w, "h": h}).values())
                                                        for t, x, y, w, h in p["words"]]} for p in seen]

    async def _page(self):
        """(viewport, the page's own list) when a browser is in front and its extension answers, else None."""
        if sys.platform != "win32":
            return None
        from ..act import uia_win

        try:
            vp = uia_win.page_viewport()
            if vp is None:
                return None
            t0 = time.monotonic()
            got = await asyncio.wait_for(self.page_reader(), 0.7)
            self.page_stats["ms"] = round((time.monotonic() - t0) * 1000, 1)
            if got and not _in_front(vp[0], got):
                self.page_stats["none"] += 1
                return None  # (the window in front is read by Windows then, whole, as when there is no extension)
            return (vp, got) if got else None
        except Exception:
            return None

    def _with_page(self, els, page):
        from ..live.page_items import frames, merged, to_elements

        if not page:
            self.page_stats["none"] += 1
            return els
        (title, viewport), got = page
        tab = str(got.get("tabTitle") or got.get("title") or "")
        if not _in_front(title, got):
            self.page_stats["none"] += 1
            return els  # another window or tab than the one in front
        items = to_elements(got, viewport)
        if not items:
            self.page_stats["none"] += 1
            return els
        self.page_stats["used"] += 1
        self.page_stats["items"], self.page_stats["full"] = len(got.get("items") or []), got.get("full")
        self._page_items = (time.monotonic(), viewport, items)
        return merged(els, items, viewport, frames(got, viewport), tab)

    def _same_screen(self) -> bool:
        """Has nothing on screen changed, to the pixel, since the last list was read? Then reading it again gives the
        same: in a file manager that takes half a second, and the checks around one step ask for it several times."""
        looked, still = getattr(self.ring, "looked_at", None), getattr(self.ring, "still_since", None)
        if not self._elements or looked is None or still is None:
            return False
        began, done, now = self._elements[0], self._read_done_t, time.monotonic()
        if done - began < SLOW_READ_S or now - began > SAME_SCREEN_S or began < self._input_t:
            return False  # cheap to read, too old, or something was typed or clicked since
        from ..live.click_guard import page_is_in

        return still <= began and looked > began and now - looked < LOOK_AGE_S and page_is_in(self._elements[2])

    async def clear_point(self, box, point) -> tuple[int, int] | str | None:
        """Just before a click: a place (frame pixels) where Windows says the click really lands on
        the control at `box`, trying `point` first; the reason when nothing there is clickable
        (covered, or it moved); None when Windows can't say (then the point stands)."""
        if sys.platform != "win32" or not self.live:
            return None
        from ..act import uia_win
        from ..act.mapping import Mapping

        frame = self.ring.newest()
        if frame is None or frame.display is None:
            return None
        d = frame.display
        sx, sy = d.width_pt / frame.width, d.height_pt / frame.height
        x, y, w, h = box
        rect = (d.x + x * sx, d.y + y * sy, w * sx, h * sy)
        m = Mapping.for_frame(frame)
        spots = uia_win.click_spots(box, point)
        seen = getattr(self, "_page_items", None)
        if seen and time.monotonic() - seen[0] < 2.0 and time.monotonic() - seen[0] < time.monotonic() - self._input_t + 0.05:
            # The page listed this very control a moment ago, and said whether it is on top where it is clicked:
            # Windows may not know the page yet.
            for e in seen[2]:
                if max(abs(e.x - rect[0]), abs(e.y - rect[1]), abs(e.w - rect[2]), abs(e.h - rect[3])) <= 3:
                    return spots[0] if e.actionable or e.role == "text" else "covered by what is over it on the page"
        job = asyncio.get_running_loop().run_in_executor(
            self._pool, uia_win.landing, rect, [m.to_global(*p) for p in spots])
        try:
            i, covering = await asyncio.wait_for(asyncio.shield(job), timeout=0.35)
        except Exception:
            return None  # a slow or silent app: no worse than not asking
        if i is not None:
            return spots[i]
        return f"covered by {covering!r}" if covering else "it moved or is covered"

    async def start(self, text: str):
        if self.job is not None and not self.job.done():
            raise ValueError("busy, stop the active task first")
        if not text.strip():
            raise ValueError("empty task")
        if not self.can_delegate:
            raise ValueError("delegating to the planner is not available with the demo model")
        from ..act.ax import element_chain
        from ..brain import Brain, BrainConfig
        from ..capture.displays import cursor_position
        from ..providers import get_provider
        from ..safety import SafetyGate
        from ..server.extension import _UITelemetry
        from .runner import WindowsElements

        cfg = self.cfg
        provider = get_provider(cfg.provider, cfg)
        tele = _UITelemetry(cfg.runs_dir, self.clock, forward=self._emit)
        elements = WindowsElements(self.ring) if sys.platform == "win32" else None
        gate = SafetyGate(self._decider, mode="off", live=self.live)
        planner = Brain(
            provider=provider,
            elements=elements,
            decider=self._decider,
            ring=self.ring,
            executor=self.executor,
            gate=gate,
            clock=self.clock,
            telemetry=tele,
            tasks=self.tasks,
            killswitch=self.killswitch,
            printer=lambda line: self._emit({"kind": "log", "text": str(line)[:400]}),
            cursor=cursor_position,
            ax_chain=element_chain,
            config=BrainConfig(
                max_turns=cfg.max_turns,
                done_threshold=cfg.done_threshold,
                max_seconds=cfg.max_seconds,
                max_tokens=cfg.max_tokens,
                frames_per_turn=cfg.frames_per_turn,
                app_response_timeout_s=cfg.app_response_timeout_s,
                coordinate_space=cfg.coordinate_space,
                dry_run=not self.live,
            ),
        )
        if self.live and sys.platform == "win32":
            from ..act import focus

            planner.front = focus.front_window
        t = self.tasks.add(text, activate=True)
        self._delegate_elements = elements
        self.current = t.id
        self.job = asyncio.create_task(self._run_planner(planner, t, elements))
        return self.describe(t)

    async def _run_planner(self, brain, task, elements) -> None:
        try:
            result = await brain.run(task.title)
            self.tasks.note(result.summary or result.status, task.id)
        except Exception as exc:
            self.tasks.note(str(exc)[:200], task.id)
        finally:
            self.tasks.done(task.id)
            self.current = None
            if elements is not None:
                elements.close()
            self._delegate_elements = None

    async def stop(self, notify: bool = True) -> None:
        if self.job is not None and not self.job.done():
            self.job.cancel()
        if self.agent is not None:
            self.agent.cancel_tools()

    async def publish_tasks(self) -> None:
        pass

    def describe(self, t) -> dict:
        if t is None:
            raise ValueError("unknown task")
        return {
            "task_id": t.id,
            "title": t.title,
            "state": t.status,
            "notes": self.tasks.notes(t.id),
        }


THROUGH_THE_BRAIN = {"claude-plan", "chatgpt-plan", "openrouter", "openai", "anthropic"}


def live_spec(cfg) -> str:
    """The model that drives the live tools: the realtime one when its key is there, else the one the user connected
    (a plan, OpenRouter, a key), so that everything Skyhand can do works with either. A model on this computer keeps
    the loop: it is too small for the live tools."""
    from ..cli import _vendor_has_key

    if _vendor_has_key(cfg, cfg.live_provider):
        return cfg.live_provider
    vendor = cfg.provider.partition(":")[0].strip().lower()
    if vendor in THROUGH_THE_BRAIN and _vendor_has_key(cfg, cfg.provider):
        return f"brain:{cfg.provider}"
    return cfg.live_provider


async def open_live(cfg, emit=None, live: bool = True, provider: str | None = None, on_audio=None,
                    connect: bool = True):
    """A running live agent on this PC: (host, agent). Close both with `close_live`. With
    connect=False the model connection is left to the caller (`agent.start()`): the screen, the
    element list and the input are ready at once, for reflexes that need no model."""
    from ..decide import get_decider
    from ..live import LiveAgent, ProviderGrounder, Resolver, make_backend
    from .voice import task_decider_spec

    host = await WindowsLiveHost(cfg, emit, live, on_audio).open()
    try:
        backend = make_backend(provider or live_spec(cfg), cfg, silence_ms=cfg.live_silence_ms)
        grounder = None
        if cfg.grounder:
            try:
                grounder = ProviderGrounder(cfg.grounder, cfg)
            except Exception:
                grounder = None
        decider = get_decider(task_decider_spec(cfg), cfg)
        from ..live.perf import live_perf

        perf = live_perf(cfg)
        agent = LiveAgent(
            host,
            backend,
            Resolver(
                host.ax_query,
                grounder,
                host.ring.newest,
                chooser=decider,
                stopped=lambda: host.killswitch.stopped,
                ax_strict_wait_s=perf.ax_strict_wait_s,
                grounder_crop_timeout_s=perf.grounder_crop_timeout_s,
                still_give_up_s=perf.still_give_up_s,
                ax_find_poll_s=perf.ax_find_poll_s,
            ),
            decider,
            perf=perf,
        )
        host.agent = agent
        agent.resolver.seen_text = host.seen_text
        if connect:
            await agent.start()
    except BaseException:
        await host.close()
        raise
    return host, agent


async def close_live(host, agent) -> None:
    if agent is not None:
        await agent.close()
    if host is not None:
        await host.close()
