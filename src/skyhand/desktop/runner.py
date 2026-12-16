"""Run one screen task for the desktop app and report it as UI events.

The same Brain as `skyhand run`, with the events the extension's progress
card uses: started, thinking, action, action.done, say, note, log, and one
done at the end. `hud` (optional) is the native progress card: the runner
keeps the user's own mouse on it from pausing the agent.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Awaitable, Callable

from ..act.executor import INPUT_VERBS, Executor
from ..act.mapping import Mapping
from ..commands import describe_command

Emit = Callable[[dict], None]


class AnnouncingExecutor(Executor):
    """Executor that tells the UI what it is about to do, and how it went."""

    def __init__(self, *a, on_action: Emit | None = None, **kw):
        super().__init__(*a, **kw)
        self.on_action = on_action
        self._n = 0

    async def execute(self, cmd, frame):
        self._n += 1
        n = self._n
        announce = self.on_action and cmd.verb in (INPUT_VERBS - {"wait"}) | {"launch"}
        if announce:
            where = {}
            x, y = cmd.args.get("x"), cmd.args.get("y")
            if frame is not None and isinstance(x, (int, float)) and isinstance(y, (int, float)):
                try:
                    gx, gy = Mapping.for_frame(frame).to_global(x, y)
                    where = {"gx": round(gx), "gy": round(gy)}
                except Exception:
                    pass
            self.on_action({"kind": "action", "id": n, "verb": cmd.verb, "text": describe_command(cmd),
                            "live": self.live, **where})
        res = await super().execute(cmd, frame)
        if announce:
            self.on_action({"kind": "action.done", "id": n, "error": res.error})
        return res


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
    capturer = monitor = executor = None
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

        brain = Brain(
            provider=provider, decider=decider, ring=capturer.ring, executor=executor, gate=gate, clock=clock,
            telemetry=tele, tasks=TaskStore(Path(cfg.data_dir) / "tasks.sqlite", session=tele.session_id, fresh=True),
            killswitch=killswitch, printer=printer, cursor=cursor_position, ax_chain=element_chain,
            config=BrainConfig(max_turns=cfg.max_turns, max_seconds=cfg.max_seconds, max_tokens=cfg.max_tokens,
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
        hold["killswitch"] = None
    return {
        "status": result.status if result else "error",
        "summary": result.summary if result else "",
        "turns": result.turns if result else 0,
        "commands": result.commands if result else 0,
        "error": error or (result.error if result else None),
        "ms": round((time.monotonic() - started) * 1000),
    }
