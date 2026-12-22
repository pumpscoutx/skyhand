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
import sys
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
        return self

    async def close(self) -> None:
        if self.executor:
            self.executor.release_all()
        if self.monitor:
            self.monitor.stop()
        if self.capturer:
            await asyncio.to_thread(self.capturer.stop)
        self._pool.shutdown(wait=False)

    def _user_input(self, kind: str) -> None:
        # Only interrupt while Skyhand is allowed to act on this request (not idle listening).
        self.user_interrupts += 1
        agent = self.agent
        if agent is None or not getattr(agent, "may_act", False):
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
        """Open a URL with visible keyboard input (Run dialog or browser address bar)—no hidden API calls."""
        from ..act.focus import front_window, process_name

        if self.killswitch.stopped:
            raise RuntimeError("stopped (Esc pressed twice)")
        now = time.monotonic()
        async with self._open_url_lock:
            if url == self._last_open_url and now - self._last_open_t < 8.0:
                return
            self._last_open_url, self._last_open_t = url, now
        browsers = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
        front = await asyncio.to_thread(front_window)
        in_browser = bool(front and process_name(front[2]) in browsers)
        # One strategy everywhere: use the *current* browser tab (never spawn extra tabs).
        ms = int(os.environ.get("SKYHAND_OPEN_NAV_MS", "120"))
        settle = int(os.environ.get("SKYHAND_OPEN_SETTLE_MS", "450"))
        if in_browser:
            lines = ["press ctrl+l", f"wait {ms}", f'type "{url}"', "press enter", f"wait {settle}"]
        else:
            lines = ["press win+r", f"wait {max(ms, 150)}", f'type "{url}"', "press enter",
                     f"wait {max(settle, 550)}"]
        out = await self.live_act(lines)
        bad = [x for x in out if failed(x)]
        if bad:
            raise RuntimeError(f"could not open {url}: {bad[-1][:160]}")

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
        if fresh and self._same_screen():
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
        if got.get("focused") is False or (tab and not title.startswith(tab[:60])):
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
        backend = make_backend(provider or cfg.live_provider, cfg, silence_ms=cfg.live_silence_ms)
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
