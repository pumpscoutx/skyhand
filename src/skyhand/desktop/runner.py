"""Run one screen task for the desktop app and report it as UI events.

The same Brain as `skyhand run`, with the events the extension's progress
card uses: started, thinking, action, action.done, say, note, log, and one
done at the end. `hud` (optional) is the native progress card: the runner
keeps the user's own mouse on it from pausing the agent.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from pathlib import Path
from typing import Awaitable, Callable

from ..act import glide
from ..act.executor import INPUT_VERBS, Executor
from ..act.mapping import Mapping
from ..commands import ELEMENT_VERBS, Command, describe_command
from ..elements import ElementStore, ElementTable, parse_table

Emit = Callable[[dict], None]


SNAP_ROLES = {"button", "splitbutton", "link", "checkbox", "radiobutton", "tabitem", "menuitem", "listitem"}
SNAP_PX = 8  # a point this close to one control, and on nothing else, means that control


def snap(x: float, y: float, table: ElementTable | None) -> tuple[int, int] | None:
    """The centre of the small control a model's X Y is on, or just beside; None leaves the point
    alone (text fields, sliders, big areas: the exact place matters there, or nothing is near)."""
    near = []
    for el in (table.elements.values() if table is not None else ()):
        ex, ey, w, h = el.get("x", 0), el.get("y", 0), el.get("w", 0), el.get("h", 0)
        gap = max(ex - x, x - (ex + w), ey - y, y - (ey + h), 0)
        if w <= 0 or h <= 0 or gap > SNAP_PX or el.get("role") in ("text", "image", "list", "tab", "document"):
            continue
        near.append((gap, w * h, el))
    on = sorted((n for n in near if n[0] == 0), key=lambda n: n[1])
    pick = on[0][2] if on else near[0][2] if len(near) == 1 else None
    if pick is None or pick.get("role") not in SNAP_ROLES or pick.get("enabled") is False:
        return None
    w, h = pick["w"], pick["h"]
    if w > 320 or h > (32 if pick["role"] == "link" else 110):  # (a link over two lines has no useful centre)
        return None
    return int(pick["x"] + w / 2), int(pick["y"] + h / 2)


class AnnouncingExecutor(Executor):
    """Executor that tells the UI what it is about to do, and how it went."""

    def __init__(self, *a, on_action: Emit | None = None, **kw):
        super().__init__(*a, **kw)
        self.on_action = on_action
        self.elements = None  # ElementStore: where the controls are, for a click given as X Y
        self._n = 0

    async def execute(self, cmd, frame):
        if cmd.verb in ELEMENT_VERBS:
            return await self._element(cmd, frame)
        table = self.elements.latest if self.elements is not None and cmd.verb in ("click", "double") else None
        if table is not None and frame is not None and table.frame_seq == frame.seq and "x" in cmd.args \
                and table.fits(frame.width, frame.height):
            spot = snap(cmd.args["x"], cmd.args["y"], table)
            if spot is not None:
                cmd = replace(cmd, args={**cmd.args, "x": spot[0], "y": spot[1]})
        self._n += 1
        n = self._n
        announce = self.on_action and cmd.verb in (INPUT_VERBS - {"wait"}) | {"launch"}
        if announce:
            where, wait, a = {}, 0.0, cmd.args
            x, y = a.get("x", a.get("x1")), a.get("y", a.get("y1"))
            if a.get("points"):
                x, y = a["points"][0]
            if frame is not None and isinstance(x, (int, float)) and isinstance(y, (int, float)):
                try:
                    gx, gy = Mapping.for_frame(frame).to_global(x, y)
                    where = {"gx": round(gx), "gy": round(gy), "aimed": True}
                    wait = glide.cursor.aim(where["gx"], where["gy"])
                except Exception:
                    pass
            self.on_action({"kind": "action", "id": n, "verb": cmd.verb, "text": describe_command(cmd),
                            "live": self.live, **where})
            if wait > 0 and cmd.verb in ("click", "double", "drag", "stroke"):
                await asyncio.sleep(wait)  # the press happens when the cursor is there, not before
        res = await super().execute(cmd, frame)
        if announce:
            self.on_action({"kind": "action.done", "id": n, "error": res.error})
        return res

    async def _post(self, ev) -> None:
        await super()._post(ev)
        if ev.kind == "mouse_drag" and ev.x is not None:
            glide.cursor.place(ev.x, ev.y)

    async def _element(self, cmd, frame):
        """`click #N`, `focus #N`, `type #N "..."` on Windows: a click at the element's
        centre (then the typing), so the same checks as any click apply, including
        "keys only go to the window Skyhand saw"."""
        el = cmd.args.get("element") or {}
        x, y = el.get("x", 0) + el.get("w", 0) // 2, el.get("y", 0) + el.get("h", 0) // 2
        click = Command("click", {"x": x, "y": y, "button": "left", "count": 1}, f"click #{cmd.args.get('el')}",
                        cmd.index, source=cmd.raw)
        res = await self.execute(click, frame)
        if res.error or cmd.verb != "el_type":
            res.command = cmd
            return res
        typed = await self.execute(Command("type", {"text": cmd.args["text"]}, cmd.raw, cmd.index), frame)
        if not typed.error and el.get("role") == "dropdown":
            # The click opened its list and the typing only moved to the option that starts
            # with the text; Enter chooses it, as a person would.
            typed = await self.execute(Command("press", {"keys": ["return"]}, "press return", cmd.index), frame)
        typed.command = cmd
        return typed


class WindowsElements(ElementStore):
    """The window in front, read through UI Automation for each frame the planner
    gets (act/uia_win.py): names, types and places, so it reads and counts exactly
    and can act by id. One reader thread owns the COM objects."""

    def __init__(self, ring):
        super().__init__()
        from concurrent.futures import ThreadPoolExecutor

        self.ring = ring
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="uia")
        self._n = 0
        self._ahead = None  # (screen-changed time when it started, future of the read)

    def prefetch(self) -> None:
        """Read now, while the screen settles: the turn uses it if nothing changed since it began."""
        from ..act import uia_win

        mark = getattr(self.ring, "last_changed_t", None)
        if self._ahead is not None and self._ahead[0] == mark:
            return
        self._ahead = (mark, self._pool.submit(uia_win.read_foreground))

    async def wait_for(self, seq: int, width: int, height: int, timeout: float = 0.3) -> ElementTable | None:
        from ..act import uia_win

        frame = next((f for f in self.ring.latest(8) if f.seq == seq), None) or self.ring.newest()
        d = frame.display if frame is not None else None
        if d is None:
            return None
        ahead, self._ahead = self._ahead, None
        if ahead is not None and ahead[0] == getattr(self.ring, "last_changed_t", None) and ahead[0] is not None:
            job = asyncio.wrap_future(ahead[1])  # read after the screen's last change: still true
        else:
            job = asyncio.get_running_loop().run_in_executor(self._pool, uia_win.read_foreground)
        try:
            els = await asyncio.wait_for(job, timeout=max(timeout, uia_win.BUDGET_S + 0.25))
        except Exception:
            return None  # no table this turn: the screenshot alone, as before
        if not els:
            return None
        self._n += 1
        try:
            table = parse_table(uia_win.table_payload(els, seq, width, height, (d.x, d.y), (d.width_pt, d.height_pt),
                                                      f"uia{self._n}"))
        except ValueError:
            return None
        self.put(table)
        return table

    def close(self) -> None:
        self._pool.shutdown(wait=False)


async def run_screen_task(cfg, text: str, live: bool, emit: Emit,
                          confirm: Callable[..., Awaitable[bool]], hold: dict, hud=None, prefs: dict | None = None) -> dict:
    """Run `text` on the screen. `hold["killswitch"]` is set while it runs, so Stop can reach it."""
    from ..act.backends import input_monitor, live_backend
    from ..act.quartz import DryRunBackend
    from ..brain import Brain, BrainConfig
    from ..capture.backends import make_backend
    from ..capture.capturer import Capturer
    from ..capture.displays import cursor_position, pick_display
    from ..capture.gate import ChangeGate
    from ..capture.ring import FrameRing
    from ..cli import _vendor_has_key
    from ..clock import SessionClock
    from ..config import split_spec
    from ..decide import get_decider
    from ..providers import get_provider
    from ..safety import KillSwitch, SafetyGate
    from ..server.extension import _UITelemetry
    from ..tasks import TaskStore

    started = time.monotonic()
    result = error = None
    capturer = monitor = executor = elements = None
    try:
        if live and split_spec(cfg.provider)[0] == "fake":
            live = False
            emit({"kind": "note", "text": "The demo model only previews: it never clicks or types."})
        clock = SessionClock()
        tele = _UITelemetry(cfg.runs_dir, clock, forward=emit)
        provider = get_provider(cfg.provider, cfg)
        from .voice import task_decider_spec

        decider = get_decider(task_decider_spec(cfg), cfg)
        emit({"kind": "started", "text": text, "live": live, "provider": provider.name})

        display = pick_display(cfg.display)
        backend = make_backend("auto", cfg.exclude_bundle_ids)
        capturer = Capturer(backend, display, clock, FrameRing(cfg.ring_size), fps=cfg.fps, max_edge=cfg.max_edge,
                            jpeg_quality=cfg.jpeg_quality, gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s))
        if live:
            from ..act import focus

            capturer.front = focus.front_window  # every screenshot records the window in front
        capturer.start()
        killswitch = hold["killswitch"] = KillSwitch()
        executor = AnnouncingExecutor(live_backend() if live else DryRunBackend(), clock, killswitch, live=live,
                                      on_action=emit)
        ask = bool(prefs.get("ask_first", False)) if prefs else False
        # Approvals off (the default): no risk scoring per step (it waited on a model) and no prompts.
        gate = SafetyGate(decider, threshold=cfg.risk_threshold, timeout_s=cfg.risk_timeout_s,
                          mode=cfg.risk_check if ask else "off", confirm=confirm, live=live, ask=ask)
        from ..act.ax import element_chain

        def printer(line):
            line = str(line)
            if line.startswith('say: "') and line.endswith('"'):
                emit({"kind": "say", "text": line[6:-1]})
            emit({"kind": "log", "text": line[:400]})

        import sys

        if sys.platform == "win32":
            elements = WindowsElements(capturer.ring)  # what is on screen, by name: read and count exactly
            executor.elements = elements
        brain = Brain(
            provider=provider, elements=elements, decider=decider, ring=capturer.ring, executor=executor, gate=gate, clock=clock,
            telemetry=tele, tasks=TaskStore(Path(cfg.data_dir) / "tasks.sqlite", session=tele.session_id, fresh=True),
            killswitch=killswitch, printer=printer, cursor=cursor_position, ax_chain=element_chain,
            config=BrainConfig(max_turns=cfg.max_turns, done_threshold=cfg.done_threshold, max_seconds=cfg.max_seconds, max_tokens=cfg.max_tokens,
                               frames_per_turn=cfg.frames_per_turn, app_response_timeout_s=cfg.app_response_timeout_s,
                               coordinate_space=cfg.coordinate_space, dry_run=not live),
        )
        if live:
            brain.front = focus.front_window  # keys only go to the window Skyhand saw
        hold["brain"] = brain  # voice corrections reach the running task
        if hold.get("voice_started") is not None:
            brain.expect_more_speech()  # started mid-sentence: "done" waits for the rest
        early = hold.pop("early_words", None)
        if early:  # more of the request arrived while the task was starting
            brain.task_from_partial = True
            brain.add_utterance(*early)
            emit({"kind": "note", "text": f"You said: “{early[0]}”"})

        def on_user_input(kind):
            # Your hand on the mouse or keyboard pauses a live task (take over any time), except
            # while Skyhand is waiting for your answer or your pointer is on its own card.
            if not live or hold.get("confirming") or (hud is not None and hud.contains_cursor()):
                return
            brain.interrupt(f"user {kind}")
            emit({"kind": "note", "text": "Paused while you use the computer"})

        monitor = input_monitor(killswitch, on_user_input=on_user_input,
                                on_kill=lambda: emit({"kind": "note", "text": "Stopped: Esc pressed twice"})).start()
        if monitor.error:
            if live:
                raise RuntimeError(f"Skyhand cannot watch for Esc to stop it ({monitor.error}), so it will not act.")
            emit({"kind": "note", "text": f"Esc-to-stop is unavailable: {monitor.error}"})
        else:
            brain.user_idle = monitor.idle_for
        result = await brain.run(text)
    except asyncio.CancelledError:
        error = "cancelled"
    except Exception as exc:
        error = str(exc) or type(exc).__name__
    finally:
        hold.pop("brain", None)
        if executor:
            executor.release_all()
        if monitor:
            monitor.stop()
        if capturer:
            await asyncio.to_thread(capturer.stop)
        if elements:
            elements.close()
        hold["killswitch"] = None
    return {
        "status": result.status if result else "error",
        "summary": result.summary if result else "",
        "turns": result.turns if result else 0,
        "commands": result.commands if result else 0,
        "error": error or (result.error if result else None),
        "ms": round((time.monotonic() - started) * 1000),
    }
