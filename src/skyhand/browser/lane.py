"""Plug a BrowserTab into the existing brain: a capture backend, an input
backend and an executor with the same interfaces as the desktop ones.

Coordinates: the "display" is the tab's CSS viewport, so the brain's usual
screenshot-pixel -> display mapping yields CSS pixels, which is what
Input.dispatchMouseEvent wants. Element rects are converted from CSS pixels
to the frame's pixels before they reach the element table.
"""
from __future__ import annotations

import asyncio
import itertools
from typing import Callable

from ..act.events import OSEvent
from ..act.executor import INPUT_VERBS, ExecResult, Executor
from ..act.keys import MODIFIERS
from ..act.mapping import Mapping
from ..commands import ELEMENT_VERBS, Command, describe_command
from ..elements import ElementStore, parse_table
from ..types import DisplayGeometry, Frame
from .cdp import CDPError
from .session import MODIFIER_BITS, SELECT_ALL_JS, BrowserTab, key_event

LINES_TO_PX = 40  # events.py scroll lines back to pixels (SCROLL_PX_PER_LINE)


def viewport_display(tab: BrowserTab) -> DisplayGeometry:
    w, h, ratio = tab.viewport
    return DisplayGeometry(display_id=0, x=0.0, y=0.0, width_pt=w, height_pt=h, scale=ratio, is_main=True)


def table_payload(table_id: str, raw: dict, css_w: float, css_h: float, frame: Frame) -> dict:
    """The `ax.elements` payload for a frame from the page's element list."""
    sx, sy = frame.width / max(css_w, 1.0), frame.height / max(css_h, 1.0)
    els = []
    for e in raw["els"]:
        el = {k: v for k, v in e.items() if k not in {"x", "y", "w", "h"}}
        el.update(x=round(e["x"] * sx), y=round(e["y"] * sy), w=max(1, round(e["w"] * sx)), h=max(1, round(e["h"] * sy)))
        els.append(el)
    # Enabled elements first, page order otherwise (what the prompt cap keeps).
    els.sort(key=lambda el: el.get("enabled") is False)
    return {"table": table_id, "frame_seq": frame.seq, "frame": [frame.width, frame.height],
            "elements": els, "truncated": bool(raw.get("truncated")), "text": raw.get("text") or ""}


def _target(cmd: Command, frame: Frame | None) -> dict:
    """CSS point a pointer command acts on (for the on-page cursor)."""
    a = cmd.args
    if frame is None or not ({"x", "y"} <= a.keys() or {"x1", "y1"} <= a.keys()):
        return {}
    x, y = Mapping.for_frame(frame).to_global(a.get("x", a.get("x1")), a.get("y", a.get("y1")))
    return {"x": x, "y": y}


class BrowserCapture:
    """Capture backend: screenshots of the page, plus its element table."""

    name = "chrome"

    def __init__(self, tab: BrowserTab, store: ElementStore | None = None,
                 loop: asyncio.AbstractEventLoop | None = None):
        self.tab = tab
        self.store = store
        self.loop = loop
        self.capturer = None  # set by the caller; gets the new display on resize
        self._ids = itertools.count(1)
        self._pending: tuple[str, dict, float, float, tuple[int, int]] | None = None

    def grab(self, display: DisplayGeometry, max_edge: int):
        self.tab.follow_new_tabs()
        img = self.tab.screenshot(max_edge)
        w, h, ratio = self.tab.viewport
        if self.capturer is not None and (display.width_pt, display.height_pt) != (w, h):
            self.capturer.display = viewport_display(self.tab)  # window resized or tab switched
        # A grab the change gate dropped never reached the model: reuse its table
        # slot, so the page keeps the tables of frames the model may still act on.
        unused = self._pending[0] if self._pending is not None else None
        self._pending = None
        if self.store is not None:
            table_id = unused or f"b{next(self._ids)}"
            try:
                self._pending = (table_id, self.tab.elements(table_id), w, h, img.size)
            except (CDPError, ValueError):
                pass  # no table this frame: the model falls back to coordinates
        return img

    def on_frame(self, frame: Frame) -> None:
        """Capturer callback for kept frames (they now have a seq)."""
        pending, self._pending = self._pending, None
        if pending is None or self.store is None or self.loop is None:
            return
        table_id, raw, w, h, size = pending
        if size != (frame.width, frame.height):
            return
        table = parse_table(table_payload(table_id, raw, w, h, frame))
        self.loop.call_soon_threadsafe(self.store.put, table)


class CDPInput:
    """Input backend: OSEvents become DevTools input events inside the page.
    The real pointer and keyboard are never touched."""

    name = "chrome-input"

    def __init__(self, tab: BrowserTab):
        self.tab = tab
        self.mods: set[str] = set()

    @property
    def bits(self) -> int:
        b = 0
        for m in self.mods:
            b |= MODIFIER_BITS.get(m, 0)
        return b

    def post(self, e: OSEvent) -> None:
        tab = self.tab
        if e.kind == "sleep":
            import time

            time.sleep(e.ms / 1000.0)
            return
        x, y = (e.x, e.y) if e.x is not None else tab.cursor
        if e.kind in {"mouse_move", "mouse_drag"}:
            tab.mouse("mouseMoved", x, y, modifiers=self.bits)
        elif e.kind == "mouse_down":
            tab.mouse("mousePressed", x, y, e.button, e.click_state, modifiers=self.bits)
        elif e.kind == "mouse_up":
            tab.mouse("mouseReleased", x, y, e.button, e.click_state, modifiers=self.bits)
        elif e.kind == "scroll":
            tab.mouse("mouseWheel", x, y, deltaX=-e.dx * LINES_TO_PX, deltaY=-e.dy * LINES_TO_PX, modifiers=self.bits)
        elif e.kind in {"key_down", "key_up"}:
            down = e.kind == "key_down"
            if e.key in MODIFIERS:
                (self.mods.add if down else self.mods.discard)(e.key)
            tab.key(key_event(e.key, down, self.bits))
        elif e.kind == "unicode":
            tab.insert_text(e.text or "")
        else:
            raise ValueError(f"unknown event kind {e.kind}")


class BrowserExecutor(Executor):
    can_launch = False
    """Executor that also runs element commands and `goto` in the tab."""

    def __init__(self, tab: BrowserTab, *args, on_note: Callable[[str], None] | None = None,
                 on_action: Callable[[dict], None] | None = None, **kw):
        super().__init__(*args, **kw)
        self.tab = tab
        self.on_note = on_note
        # on_action(event): where the agent is about to act, for an on-page
        # cursor. May be called from a worker thread.
        self.on_action = on_action
        self._acts = itertools.count(1)
        self._act_id = 0

    async def _post(self, ev: OSEvent) -> None:
        # DevTools calls block on a reply; keep them off the event loop (the
        # extension relay answers on this loop).
        await asyncio.to_thread(self.backend.post, ev)

    def _announce(self, cmd: Command, **where) -> None:
        if self.on_action:
            self.on_action({"kind": "action", "id": self._act_id, "verb": cmd.verb,
                            "text": describe_command(cmd), "live": self.live, **where})

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        self._act_id = next(self._acts)
        if cmd.verb == "launch":  # a web page can't open apps on the computer
            return ExecResult(cmd, error="launch works only on the desktop: use goto to open a site")
        if cmd.verb not in ELEMENT_VERBS and cmd.verb != "goto":
            if cmd.verb in INPUT_VERBS:
                self._announce(cmd, **_target(cmd, frame))
            res = await super().execute(cmd, frame)
        else:
            res = ExecResult(cmd)
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
            elif self.live:
                try:
                    await asyncio.to_thread(self._special, cmd)
                except (LookupError, ValueError, CDPError) as exc:
                    res.error = str(exc)
            if not self.live:
                self._announce(cmd)
            res.posted_t = self.clock.now()
            res.injected = self.live and res.error is None
        if self.on_action:
            self.on_action({"kind": "action.done", "id": self._act_id, "error": res.error})
        while self.tab.notes and self.on_note:
            self.on_note(self.tab.notes.pop(0))
        return res

    def _special(self, cmd: Command) -> None:
        tab, a = self.tab, cmd.args
        if cmd.verb == "goto":
            self._announce(cmd)
            url = tab.navigate(a["text"])
            if url:
                tab.notes.append(f"page is now {url[:200]}")
            return
        if cmd.verb == "el_focus":
            loc = tab.element(a["table"], a["el"], focus_only=True)
            self._announce(cmd, x=loc["x"], y=loc["y"], rect=loc.get("rect"))
            return
        loc = tab.element(a["table"], a["el"])
        self._announce(cmd, x=loc["x"], y=loc["y"], rect=loc.get("rect"))
        tab.click(loc["x"], loc["y"])
        if cmd.verb == "el_type":
            if loc.get("editable"):
                tab.evaluate(SELECT_ALL_JS)  # replace what the field held, like setting its value
            tab.insert_text(a["text"])
