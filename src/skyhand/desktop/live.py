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
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

# The live resolver (live.resolve) matches "the Pricing link" with the Mac's role names.
AX_ROLES = {
    "button": "AXButton", "splitbutton": "AXMenuButton", "link": "AXLink", "textfield": "AXTextField",
    "combobox": "AXComboBox", "dropdown": "AXPopUpButton", "checkbox": "AXCheckBox", "radiobutton": "AXRadioButton",
    "tabitem": "AXTab", "menuitem": "AXMenuItem", "listitem": "AXCell", "dataitem": "AXCell", "treeitem": "AXRow",
    "headeritem": "AXCell", "text": "AXStaticText", "image": "AXImage", "slider": "AXSlider",
}
ELEMENTS_FRESH_S = 0.4  # an element list read this recently, with no screen change since, is reused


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
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live-uia")
        self._elements: tuple[float, Any, list[dict]] | None = None  # (read at, screen mark, elements)
        self.user_interrupts = 0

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
        from ..safety import KillSwitch, SafetyGate
        from ..tasks import TaskStore
        from .runner import AnnouncingExecutor
        from .voice import task_decider_spec

        cfg = self.cfg
        self.clock = SessionClock()
        self.capturer = Capturer(make_backend("auto", cfg.exclude_bundle_ids), pick_display(cfg.display), self.clock,
                                 FrameRing(cfg.ring_size), fps=cfg.fps, max_edge=cfg.max_edge,
                                 jpeg_quality=cfg.jpeg_quality, gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s))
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
                           executor=self.executor, gate=SafetyGate(decider, mode="off", live=self.live),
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
        await self.ring.wait_first(timeout=5.0)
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
        # Your hand on the mouse or keyboard: what the model is doing stops (take over any time).
        self.user_interrupts += 1
        if self.agent is not None:
            self.agent.cancel_tools()
        self._emit({"kind": "note", "text": f"Stopped what it was doing: you used the {kind.split('_')[0]}"})

    # --------------------------------------------------- what LiveAgent calls
    async def emit(self, kind: str, **kw) -> None:
        self._emit({"kind": kind, **kw})

    async def emit_media(self, channel: int, data: bytes) -> None:
        if self.on_audio is not None:
            self.on_audio(data)

    async def open_url(self, url: str) -> None:
        """Open an address in the default browser (a new tab, brought to the front)."""
        import webbrowser

        if self.killswitch.stopped:
            raise RuntimeError("stopped (Esc pressed twice)")
        if not await asyncio.to_thread(webbrowser.open, url, 2):
            raise RuntimeError("no browser opened it")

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
            await self.brain._dispatch(cmd, timing, frame)  # records the timing itself
            out.append(self.brain.confirmed[-1] if len(self.brain.confirmed) > before else f"{line} (ok)")
            frame = self.ring.newest() or frame
        return out

    async def ax_query(self) -> list[dict] | None:
        """The elements of the window in front, in the newest frame's pixels (UI Automation)."""
        if sys.platform != "win32":
            return None
        from ..act import uia_win

        frame = self.ring.newest()
        if frame is None or frame.display is None:
            return None
        mark = getattr(self.ring, "last_changed_t", None)
        if self._elements and self._elements[1] == mark and time.monotonic() - self._elements[0] < ELEMENTS_FRESH_S:
            return self._elements[2]
        t0 = time.monotonic()
        els = None
        for attempt in range(2):
            try:
                els = await asyncio.get_running_loop().run_in_executor(self._pool, uia_win.read_foreground)
                break
            except OSError:
                # A busy app can fail a UI Automation call (0x80040201): try once more, then the last list.
                if attempt == 1:
                    return self._elements[2] if self._elements else None
                await asyncio.sleep(0.1)
        d = frame.display
        rows = uia_win.table_payload(els, frame.seq, frame.width, frame.height, (d.x, d.y),
                                     (d.width_pt, d.height_pt), "live")["elements"]
        for r in rows:
            r["role"] = AX_ROLES.get(r["role"], r["role"])
        self._elements = (t0, mark, rows)
        return rows

    async def start(self, text: str):
        if self.job is not None and not self.job.done():
            raise ValueError("busy, stop the active task first")
        if not text.strip():
            raise ValueError("empty task")
        if not self.can_delegate:
            raise ValueError("delegating to the planner is not available with the demo model")
        from ..act.ax import element_chain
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
        agent = LiveAgent(host, backend, Resolver(host.ax_query, grounder, host.ring.newest, chooser=decider), decider)
        host.agent = agent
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
