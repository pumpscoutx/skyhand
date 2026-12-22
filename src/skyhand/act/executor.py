"""Executor: runs validated commands as OS input (live) or prints them (dry-run)."""
from __future__ import annotations

import asyncio
import time
from copy import deepcopy
from dataclasses import dataclass, field

from ..clock import SessionClock
from ..commands import ELEMENT_VERBS, Command
from ..safety.killswitch import KillSwitch
from ..types import Frame
from .events import HeldState, OSEvent, plan_events, release_all
from .mapping import Mapping

INPUT_VERBS = {"move", "click", "double", "drag", "stroke", "scroll", "type", "press", "hold", "release", "wait"}


@dataclass
class ExecResult:
    command: Command
    events: list[OSEvent] = field(default_factory=list)
    posted_t: float | None = None  # session time the last OS event was posted
    injected: bool = False
    error: str | None = None


class Executor:
    can_launch = True  # the browser lane can't open apps
    def __init__(self, backend, clock: SessionClock, killswitch: KillSwitch | None = None, live: bool = False):
        self.backend = backend
        self.clock = clock
        self.killswitch = killswitch or KillSwitch()
        self.live = live
        self.held = HeldState()
        self.moved_aside: list[str] = []  # windows of other programs minimized because they covered a click
        self._looked_at = 0  # the program in front in the frame the command was planned on (process id)

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        res = ExecResult(cmd)
        front = (frame.meta.get("front") if frame is not None else None) or ()
        self._looked_at = int(front[2]) if len(front) > 2 and front[2] else 0
        if cmd.verb in ELEMENT_VERBS:
            # Only a client that sent the element table can act on its ids.
            res.error = "element commands need a client with an element table"
            return res
        if cmd.verb == "goto":
            res.error = "goto works only in browser mode (skyhand run --browser)"
            return res
        if cmd.verb == "launch":
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
            elif self.live:
                from . import apps

                try:
                    await asyncio.to_thread(apps.launch, cmd.args["text"])
                except (LookupError, OSError, ValueError, TimeoutError) as exc:
                    res.error = str(exc)
            res.posted_t = self.clock.now()
            res.injected = self.live and res.error is None
            return res
        if cmd.verb not in INPUT_VERBS:
            res.posted_t = self.clock.now()
            return res
        try:
            mapping = Mapping.for_frame(frame) if frame is not None else None
            res.events = plan_events(cmd, mapping, deepcopy(self.held))
        except Exception as exc:
            res.error = str(exc)
            return res
        try:
            await self._post_events(res)
        except BaseException:
            self.release_all()
            raise
        if res.error:
            self.release_all()
        res.posted_t = self.clock.now()
        res.injected = self.live and res.error is None
        return res

    async def _post_events(self, res: ExecResult) -> None:
        prev: OSEvent | None = None
        for ev in res.events:
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            if ev.kind == "sleep":
                end = time.monotonic() + ev.ms / 1000.0
                while time.monotonic() < end:
                    if self.killswitch.stopped:
                        res.error = "stopped by kill switch"
                        return
                    await asyncio.sleep(min(0.05, end - time.monotonic()))
                continue
            if self.live and ev.kind == "mouse_down" and ev.x is not None and self._looked_at:
                # An always-on-top window of another program over the spot would take the click: moved aside first
                from .focus import clear_cover

                said = await asyncio.to_thread(clear_cover, ev.x, ev.y, self._looked_at)
                if said:
                    self.moved_aside.append(said)
                    if "won't let" in said:
                        res.error = said
                        break
                from .focus import elsewhere

                other = await asyncio.to_thread(elsewhere, ev.x, ev.y, self._looked_at)
                if other:
                    res.error = (f"not clicked: that spot is in “{other[:60]}”, another window, not the one in front. "
                                 f"Click in the window in front, or bring the one meant forward first (window \"its title\")")
                    break
            if self.live and prev is not None and prev.kind == "mouse_move" and ev.kind == "mouse_down":
                await asyncio.sleep(0.006)  # brief hover before press (live path should feel snappy)
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            await self._post(ev)
            if ev.kind == "key_down" and ev.key not in self.held.keys:
                self.held.keys.append(ev.key)
            elif ev.kind == "key_up" and ev.key in self.held.keys:
                self.held.keys.remove(ev.key)
            elif ev.kind == "mouse_down":
                self.held.button = ev.button
            elif ev.kind == "mouse_up":
                self.held.button = None
            prev = ev

    async def _post(self, ev: OSEvent) -> None:
        """Post one event. Subclasses whose backend blocks on I/O override this."""
        self.backend.post(ev)

    def release_all(self) -> list[OSEvent]:
        evs = release_all(self.held)
        for ev in evs:
            try:
                self.backend.post(ev)
            except Exception:
                pass
        return evs
