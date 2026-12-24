"""The planner loop.

Per turn: take the newest frame, build context, stream the model, parse each
complete line and push it onto a dispatch queue while the model keeps
writing. A single dispatcher task runs safety -> executor in order. After the
stream ends, wait for the screen to react, then start the next turn with the
newest frame, held modifiers and confirmed commands.
"""
from __future__ import annotations

import asyncio
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, TextIO, Protocol

from ..act import focus
from ..act.events import HeldState, OSEvent
from ..act.executor import ExecResult
from ..act.mapping import Mapping
from ..clock import ActionTiming, SessionClock
from ..commands import (MUTATING, NORM1000, Command, LineParser, Rejected, coordinate_space, element_name, element_role,
                        parse_line)
from ..decide import base as dq
from ..decide.base import Decider
from ..providers.base import Message, Provider
from ..safety.gate import SafetyGate, Verdict
from ..safety.killswitch import KillSwitch
from ..tasks import TaskStore
from ..telemetry import Telemetry
from ..types import Frame
from .prompt import build_context, system_prompt

DEICTIC = re.compile(r"\b(this|that|these|those|here|there|it)\b", re.I)


def _transient(exc: BaseException) -> bool:
    """A network hiccup worth one more try, not a real refusal (bad key, no credit)."""
    try:
        import httpx

        if isinstance(exc, (httpx.TransportError, httpx.TimeoutException)):
            return True
    except ImportError:
        pass
    if isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError)):
        return True
    text = f"{type(exc).__name__} {exc}".lower()
    return any(s in text for s in ("readerror", "remoteprotocolerror", "connecterror", "timed out", "overloaded",
                                   "server disconnected", " 502", " 503", " 504", "error 502", "error 503", "error 504"))


# A "done" whose own summary says part of the task is left ("still need to read the port").
UNFINISHED = re.compile(r"\b(still (?:need|have|has) to|not (?:yet|done|finished|complete)|next:|to follow|"
                        r"haven'?t|couldn'?t|could not|can'?t|cannot|unable to|failed to|stopped|"
                        r"(?:is|are|was)n'?t (?:open|done|there|shown|visible|loaded|finished|complete)|"
                        r"(?:is|are) still to|yet to|next step|stop here|still (?:loading|waiting)|waiting for|continuing to|"
                        r"not (?:completed|placed|submitted|sent|saved|read)|(?:still )?pending|(?:are|is) loading|"
                        r"to be (?:read|done|completed|opened|placed)|read next)\b", re.I)
# A task that asks for an answer: the screen showing it is not the end, saying it is.
ASKS = re.compile(r"\b(tell me|what(?:'s| is| are)?|which|how (?:much|many|long|old)|who|when|where|find out|"
                  r"let me know|read (?:me|out)|look up|check (?:if|whether))\b|\?", re.I)
def element_line(el: dict) -> str:
    """`button "Cart (1)"` or `textbox "Email" = "ada@example.com"`: how an element reads, for change reports."""
    name, value = element_name(el)[:60], str(el.get("value") or "")[:60]
    line = f'{element_role(el)} "{name}"'
    return line + (f' = "{value}"' if value and value != name else "")


FIRST_WORD_S = (25.0, 45.0, 60.0)  # an online model that says nothing for this long is asked again
MAX_DONE_REJECTIONS = 3  # the model said done and the check disagreed this often: stop, don't loop
SETTLE_STILL_S = 0.2  # after an action, the screen is "done" once it has not changed for this long
SETTLE_MAX_S = 1.0  # ...or after this long at most (a video or animation never stops)


@dataclass
class BrainConfig:
    max_turns: int = 6
    max_seconds: float = 120.0
    max_tokens: int = 600
    frames_per_turn: int = 1
    app_response_timeout_s: float = 1.5
    dry_run: bool = True
    verify_done: bool = True
    done_threshold: float = 0.5  # step_done below this: keep going, or report unverified
    # After a turn that acted but did not say done, ask step_done about the
    # whole task while the next planner turn starts; at or above this the task
    # ends verified and that turn's commands never run. None disables it.
    early_done_threshold: float | None = 0.8
    replan_check: bool | None = None  # default: on in live mode only
    replan_min_area: float = 0.02  # changes smaller than this share of the frame never trigger needs_replan
    show_events: bool = True
    # How the planner writes X Y: "auto" (the provider's convention), "pixels"
    # or "norm1000" (a 0-1000 grid, converted to the frame's pixels).
    coordinate_space: str = "auto"
    browser: bool = False  # driving one browser tab (browser prompt, goto)


@dataclass
class RunResult:
    status: str  # done | unverified | max_turns | timeout | stopped | error
    summary: str = ""
    turns: int = 0
    commands: int = 0
    timings: list[ActionTiming] = field(default_factory=list)
    error: str | None = None
    verified_p: float | None = None  # step_done probability when the model said done


class Printer:
    def __init__(self, clock: SessionClock, out: TextIO | None = None):
        self.clock = clock
        self.out = out or sys.stdout

    def __call__(self, msg: str) -> None:
        self.out.write(f"[{self.clock.now():7.3f}] {msg}\n")
        self.out.flush()

    def raw(self, msg: str) -> None:
        self.out.write(msg + "\n")
        self.out.flush()


def _mono_to_session(clock: SessionClock, mono: float | None) -> float | None:
    return None if mono is None else clock.from_mono(mono)


class FrameSource(Protocol):
    def latest(self, n: int = 1) -> list[Frame]: ...
    def newest(self) -> Frame | None: ...
    async def wait_first(self, timeout: float = 5) -> Frame | None: ...
    async def wait_change_after(self, t: float, timeout: float) -> Frame | None: ...


class CommandSink(Protocol):
    held: HeldState
    killswitch: KillSwitch
    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult: ...
    def release_all(self) -> list[OSEvent]: ...


class Brain:
    def __init__(
        self,
        *,
        provider: Provider,
        decider: Decider | None,
        ring: FrameSource,
        executor: CommandSink,
        gate: SafetyGate,
        clock: SessionClock,
        telemetry: Telemetry | None = None,
        tasks: TaskStore | None = None,
        killswitch: KillSwitch | None = None,
        config: BrainConfig | None = None,
        printer: Printer | Callable[[str], None] | None = None,
        cursor: Callable[[], tuple[float, float]] | None = None,
        ax_chain: Callable[[float, float], list] | None = None,
        user_idle: Callable[[], float] | None = None,
        pointer=None,
        elements=None,
    ):
        self.provider = provider
        # Pointer lane for `point "..."` lines; None = not available here.
        self.pointer = pointer
        # Accessibility element tables from the client (elements.ElementStore);
        # None = no tables here, coordinates only.
        self.elements = elements
        self.table = None  # the table shown to the model this turn
        self.decider = decider
        self.ring = ring
        self.space = coordinate_space(provider, (config or BrainConfig()).coordinate_space)
        self.executor = executor
        self.gate = gate
        self.clock = clock
        self.telemetry = telemetry
        self.tasks = tasks or TaskStore()
        self.killswitch = killswitch or executor.killswitch
        self.cfg = config or BrainConfig()
        self.print = printer or Printer(clock)
        self.cursor = cursor
        self.ax_chain = ax_chain
        self.user_idle = user_idle
        self.confirmed: list[str] = []
        self.feedback: list[str] = []
        self.transcript: list[str] = []
        self.hints: list[str] = []
        self.timings: list[ActionTiming] = []
        self.extra_images: list[Frame] = []
        self.attachments: list[Frame] = []  # images the user attached: shown on every turn
        self.interrupted = asyncio.Event()
        self.task_from_partial = False
        # Started from words you were still saying: "done" waits for the rest.
        self.speaking = False
        self._said = asyncio.Event()
        self._task_seen = ""  # the request as the model last planned it
        self._done_summary: str | None = None
        self._last_dispatch_t: float | None = None
        self._watchers: list[asyncio.Task] = []  # app-response clocks, outlive their turn
        self._hold: asyncio.Event | None = None  # set = the next turn's commands may run
        self._turn_mutated = False
        self._done_seen = False  # the last done came from a turn that only looked
        self.last_point = None  # PointResult of the last `point` line
        self.front = None  # () -> window in front; set for live runs (act.focus): keys only go where we looked
        self._own_focus_t: float | None = None
        self._own_front = None

    # ------------------------------------------------------------------ utils
    def _log(self, type_: str, **fields) -> None:
        if self.telemetry:
            self.telemetry.event(type_, **fields)

    def interrupt(self, reason: str = "user input") -> None:
        """Called from the input monitor (any thread) when the user takes over."""
        self.interrupted.set()
        self._log("interrupt", reason=reason)

    def expect_more_speech(self) -> None:
        """The task started before the user finished talking."""
        self.speaking = True
        self._said.clear()

    def speech_over(self) -> None:
        """The user stopped talking (or stopped listening without a final transcript)."""
        self.speaking = False
        self._said.set()

    async def _more_said(self, wait_s: float = 12.0) -> bool:
        """Before accepting "done": wait until the user has finished talking, then
        say whether the request grew since the model last planned it."""
        if self.speaking:
            self.print("done for now; waiting for the rest of what you are saying")
            try:
                await asyncio.wait_for(self._said.wait(), wait_s)
            except TimeoutError:
                self.speaking = False
        return bool(self._task_seen) and self.task.strip() != self._task_seen.strip()

    def add_utterance(self, text: str, final: bool = True) -> None:
        """Transcript of what the user said. If the task started from a partial, upgrade it.
        Non-final updates arrive while the user is still talking."""
        if final:
            self.transcript.append(text)
        if self.task_from_partial and not getattr(self, "task", None):
            self._fuller = text  # arrived before the run began: it starts on these words
            self.task_from_partial = not final
        elif self.task_from_partial and getattr(self, "task", None):
            self.task_from_partial = not final
            if text.strip() != self.task.strip():
                if final:
                    self.feedback.append(f"The user finished speaking; full request: {text!r}")
                else:
                    self.feedback.append(f"The user is still speaking; the request so far: {text!r}. "
                                         "Use these words; more may follow.")
                self.task = text
        if final:
            self.speech_over()

    def follow_up(self, text: str) -> None:
        """The user added to the request while it runs (typed, or said as a new sentence).

        It joins this task rather than waiting for it to end: the turn in flight is
        cut short so the next one plans with the new words, and "done" is judged on
        everything asked so far."""
        text = " ".join(str(text).split())[:2000]
        if not text:
            return
        self.transcript.append(text)
        self.task = f"{getattr(self, 'task', '') or ''}\nThen (added while you worked): {text}".strip()
        self.feedback.append(
            f"The user added to the request while you were working: {text!r}. Do it as part of this task; "
            "if it changes or cancels what you were doing, follow the newest words.")
        self._done_summary = None  # a done claimed before these words doesn't cover them
        self.interrupt("follow_up")

    def _cursor_px(self, frame: Frame) -> tuple[int, int] | None:
        if not self.cursor or frame.display is None:
            return None
        try:
            gx, gy = self.cursor()
        except Exception:
            return None
        return Mapping.for_frame(frame).to_shot(gx, gy)

    async def _decide(self, questions, *, text: str, images=()) -> list | None:
        if self.decider is None:
            return None
        t0 = time.perf_counter()
        try:
            answers = await asyncio.wait_for(self.decider.decide(questions, text=text, images=list(images)), 8.0)
        except Exception as exc:
            self.print(f"decide {','.join(q.name for q in questions)} failed: {type(exc).__name__}: {str(exc)[:120]}")
            self._log("decision_error", questions=[q.name for q in questions], error=str(exc)[:300])
            return None
        ms = (time.perf_counter() - t0) * 1000
        self._log(
            "decision",
            backend=getattr(self.decider, "name", ""),
            ms=round(ms, 1),
            answers=[{k: v for k, v in a.__dict__.items() if v is not None} for a in answers],
        )
        return answers

    # --------------------------------------------------------------- grounding
    async def ground_target(self, utterance: str, frame: Frame) -> None:
        """Resolve 'this/that' to an AX element near the cursor via `target`."""
        if not DEICTIC.search(utterance) or not self.ax_chain or not self.cursor or frame.display is None:
            return
        try:
            gx, gy = self.cursor()
            chain = self.ax_chain(gx, gy)
        except Exception:
            return
        labels, seen = [], set()
        for el in chain:
            lbl = el.label()
            if lbl not in seen:
                seen.add(lbl)
                labels.append((lbl, el))
        if len(labels) < 2:
            if labels:
                self.hints.append(f"Element under the cursor: {labels[0][0]}")
            return
        answers = await self._decide(
            [dq.target([l for l, _ in labels])], text=f"User said: {utterance}", images=[frame]
        )
        if not answers or answers[0].choice is None:
            return
        el = dict(labels)[answers[0].choice]
        m = Mapping.for_frame(frame)
        center = m.to_shot(el.x + el.w / 2, el.y + el.h / 2) if el.w else None
        if center and self.space == NORM1000:
            center = (round(center[0] * 1000 / frame.width), round(center[1] * 1000 / frame.height))
        where = f" at {center[0]} {center[1]}" if center else ""
        self.hints.append(f"User most likely means: {answers[0].choice}{where}")
        self.print(f"target -> {answers[0].choice}{where}")

    # ---------------------------------------------------------------- dispatch
    async def _dispatch(self, cmd: Command, timing: ActionTiming, frame: Frame, assessment: asyncio.Task | None = None) -> None:
        if self.killswitch.stopped or self.interrupted.is_set():
            self.confirmed.append(f"{cmd.as_written} (skipped: interrupted)")
            if assessment is not None:
                assessment.cancel()
            return
        if cmd.verb == "wait" and not self.cfg.dry_run:
            # Not a fixed sleep: done as soon as the screen has changed and stopped
            # changing for a moment, at most the time asked for.
            if assessment is not None:
                assessment.cancel()
            waited = await self._smart_wait(cmd.args["ms"] / 1000)
            timing.dispatched_t = self.clock.now()
            timing.extra["verdict"] = "allow"
            timing.extra["waited_ms"] = round(waited * 1000)
            self.confirmed.append(f"{cmd.as_written} (ok, {waited:.1f} s)")
            self._finish_timing(timing)
            return
        if cmd.verb in focus.GUARDED and self.front is not None and not self.cfg.dry_run:
            own = self._own_front if self._own_focus_t is not None and self._own_focus_t >= frame.t else None
            now = self.front()
            why = focus.blocked(frame.meta.get("front"), now, own) or focus.terminal_refusal(
                cmd.verb, now, str(self.task), keys=cmd.args.get("keys") or ())
            if why:
                timing.dispatched_t = self.clock.now()
                timing.extra["error"] = "focus_changed"
                self.confirmed.append(f"{cmd.as_written} (refused: {why})")
                self.feedback.append(f"{cmd.as_written} refused: {why}")
                self.print(f"  REFUSED {cmd.raw}: {why}")
                if assessment is not None:
                    assessment.cancel()
                self._finish_timing(timing)
                return
        if cmd.verb == "point":
            if assessment is not None:
                assessment.cancel()  # each line the pointer returns is gated on its own
            await self._point(cmd, timing, frame)
            return
        if cmd.verb == "note":
            self.tasks.note(cmd.args["text"])
        elif cmd.verb == "task":
            self._task_cmd(cmd)
        elif cmd.verb == "say":
            self.print(f'say: "{cmd.args["text"]}"')
            self._told = [*getattr(self, "_told", []), cmd.args["text"]]
        elif cmd.verb == "inspect":
            self._inspect(cmd, frame)
        elif cmd.verb == "done":
            self._done_summary = cmd.args["text"] or "done"
            # Said with nothing done before it in this turn: the model judged a screenshot taken after the
            # last action settled, the same one a verifier would see. A second look adds ~1 s and nothing else.
            # (Only once something was done: a first-look "done" is still checked, as it may be a guess.)
            self._done_seen = not self._turn_mutated and bool(self._acted)

        if assessment is None:
            context = f"Task: {self.task}\nRecent: {'; '.join(self.confirmed[-4:])}"
            assessment = asyncio.ensure_future(self.gate.assess(cmd, frame, context))
        verdict: Verdict = await self.gate.finalize(cmd, await assessment)
        timing.extra["verdict"] = verdict.action
        if verdict.risk is not None:
            timing.extra["risk"] = round(verdict.risk, 3)
            timing.extra["risk_ms"] = round(verdict.decision_ms or 0, 1)
            timing.extra["risk_backend"] = verdict.backend
        if verdict.action == "deny":
            timing.dispatched_t = self.clock.now()
            self.confirmed.append(f"{cmd.as_written} (denied: {verdict.reason})")
            self.print(f"  DENIED {cmd.raw}: {verdict.reason}")
            if cmd.verb in MUTATING:
                self._denied = getattr(self, "_denied", 0) + 1
            self._finish_timing(timing)
            return
        res = await self.executor.execute(cmd, frame)
        timing.dispatched_t = res.posted_t if res.posted_t is not None else self.clock.now()
        if cmd.verb in focus.FOCUS_MOVERS and res.error is None:
            self._own_focus_t = self.clock.now()
            if self.front is not None:
                self._own_front = self.front()  # what our action left in front
        if cmd.verb in MUTATING:
            self._last_dispatch_t = timing.dispatched_t
            if not self.cfg.dry_run:
                self._look_closely()
            if res.error is None and not self.cfg.dry_run:
                self._acted = getattr(self, "_acted", 0) + 1
                self._acted_since_look = True
        status = "ok" if res.error is None else f"error: {res.error}"
        if res.error is None and getattr(res, "direct", ""):
            status = f"ok, {res.direct} without the mouse"
        if self.cfg.dry_run and res.events:
            status = "ok, simulated"
        if verdict.action == "confirm":
            status += ", would ask user" if self.cfg.dry_run else ""
        self.confirmed.append(f"{cmd.as_written} ({status})")
        self._report(cmd, res.events, verdict, timing)
        if cmd.verb == "launch" and res.error is None and not self.cfg.dry_run:
            # launch returned once the app's window was in front: look again from a
            # screenshot taken after that, so the next step sees the app.
            await self.ring.wait_change_after(self.clock.now(), 1.5)
            self.feedback.append(f"{cmd.as_written} ran and its window is in front. Don't launch it again.")
        if res.error:
            timing.extra["error"] = res.error
            self.feedback.append(f"{cmd.as_written} failed: {res.error}")
            if cmd.verb in MUTATING:
                self._turn_failed = getattr(self, "_turn_failed", []) + [cmd.as_written]
        self._finish_timing(timing)

    async def _point(self, cmd: Command, timing: ActionTiming, frame: Frame) -> None:
        """Hand one instruction to the pointer lane; gate and run each line it returns."""
        timing.extra["verdict"] = "allow"
        if self.pointer is None:
            timing.dispatched_t = self.clock.now()
            timing.extra["error"] = "no_pointer"
            self.confirmed.append(f"{cmd.raw} (error: no pointer lane)")
            self.feedback.append("point is unavailable here: it needs SKYHAND_POINTER and a client with a target app. "
                                 "Use click/move/scroll lines instead.")
            self._finish_timing(timing)
            return
        sub_index = 0

        async def dispatch(line: str) -> bool:
            nonlocal sub_index
            if self.killswitch.stopped or self.interrupted.is_set():
                return False
            f = self.ring.newest() or frame
            sub = parse_line(line, width=f.width, height=f.height)
            if not isinstance(sub, Command) or sub.verb == "point":
                return False
            sub_index += 1
            now = self.clock.now()
            t = ActionTiming(timing.turn, timing.index, f"{line}  [point {sub_index}]", f.t, now, now, now, now)
            self.print(f"  point -> {line}")
            await self._dispatch(sub, t, f)
            last = self.timings[-1] if self.timings else None
            return last is t and t.extra.get("verdict") != "deny" and not t.extra.get("error")

        instruction = cmd.args["text"]
        self.print(f"point: {instruction!r} -> {self.pointer.name}")
        result = await self.pointer.point(
            instruction,
            frames=self.ring,
            dispatch=dispatch,
            should_stop=lambda: self.killswitch.stopped or self.interrupted.is_set(),
            stop_after_press=self.cfg.dry_run,
        )
        timing.dispatched_t = self.clock.now()
        summary = result.summary()
        self.print(f"  {summary}")
        self.confirmed.append(f"{cmd.raw} ({summary})")
        if result.status not in ("done", "pressed"):
            self.feedback.append(f"{cmd.raw} ended: {result.status} {result.detail}".strip())
        if result.status in ("error", "stopped"):
            timing.extra["error"] = f"point_{result.status}"
        self._log("point", instruction=instruction, status=result.status, detail=result.detail, steps=result.steps,
                  step_ms=[round(v, 1) for v in result.step_ms], inference_ms=[round(v, 1) for v in result.inference_ms],
                  setup_ms=round(result.setup_ms, 1), first_press_ms=result.first_press_ms, lines=result.lines)
        self.last_point = result
        self._finish_timing(timing)

    def _report(self, cmd: Command, events: list[OSEvent], verdict: Verdict, timing: ActionTiming) -> None:
        gate = verdict.action
        if verdict.risk is not None:
            gate += f" risk={verdict.risk:.2f} ({verdict.backend}, {verdict.decision_ms:.0f} ms)"
        if verdict.action == "confirm":
            gate += f" [{verdict.reason}]"
        evs = " ".join(e.describe() for e in events if e.kind != "sleep")
        if self.cfg.show_events and evs:
            prefix = "would post" if self.cfg.dry_run else "posted"
            self.print(f"  {prefix}: {evs}")
        self.print(f"  gate: {gate} | {timing.format()}")

    def _finish_timing(self, timing: ActionTiming) -> None:
        self.timings.append(timing)

    def _task_cmd(self, cmd: Command) -> None:
        op = cmd.args["op"]
        if op == "add":
            t = self.tasks.add(cmd.args["text"])
            self.feedback.append(f"task #{t.id} added ({t.status})")
        elif op == "activate":
            ok = self.tasks.activate(cmd.args["id"])
            self.feedback.append(f"task #{cmd.args['id']} {'activated' if ok else 'not found'}")
        elif op == "done":
            ok = self.tasks.done(cmd.args["id"])
            self.feedback.append(f"task #{cmd.args['id']} {'done' if ok else 'not found'}")

    def _inspect(self, cmd: Command, frame: Frame) -> None:
        """Crop the region from the newest frame for the next turn, plus AX info."""
        from io import BytesIO

        from PIL import Image

        a = cmd.args
        try:
            img = Image.open(BytesIO(frame.jpeg))
            box = (max(0, a["x"]), max(0, a["y"]), min(frame.width, a["x"] + a["w"]), min(frame.height, a["y"] + a["h"]))
            crop = img.crop(box)
            scale = min(4.0, 640 / max(crop.width, crop.height, 1))
            if scale > 1:
                crop = crop.resize((int(crop.width * scale), int(crop.height * scale)))
            buf = BytesIO()
            crop.convert("RGB").save(buf, "JPEG", quality=80)
            self.extra_images.append(
                Frame(jpeg=buf.getvalue(), width=crop.width, height=crop.height, t=frame.t, label=f"inspect {box}")
            )
            self.feedback.append(f"inspect {box}: zoomed image attached (second image)")
        except Exception as exc:
            self.feedback.append(f"inspect failed: {exc}")
        if self.ax_chain and frame.display is not None:
            gx, gy = Mapping.for_frame(frame).to_global(a["x"] + a["w"] / 2, a["y"] + a["h"] / 2)
            try:
                chain = self.ax_chain(gx, gy)
            except Exception:
                chain = []
            if chain:
                self.feedback.append("AX at inspect center: " + " < ".join(e.label() for e in chain[:3]))

    # -------------------------------------------------------------- app watch
    async def _watch_app_response(self, timing: ActionTiming) -> None:
        if timing.dispatched_t is None:
            return
        f = await self.ring.wait_change_after(timing.dispatched_t, self.cfg.app_response_timeout_s)
        if f is not None:
            timing.app_response_t = f.t
            timing.extra["app_frame_seq"] = f.seq

    # ------------------------------------------------------------------- turn
    async def _turn(self, turn: int) -> tuple[int, bool]:
        """Run one planner turn. Returns (#commands, stopped_early)."""
        frames = self.ring.latest(self.cfg.frames_per_turn)
        frame = frames[-1]
        # The element table read for this frame (the client sends it just
        # after the frame); none when the client sends no tables or its newest
        # one is for another frame size.
        self.table = await self.elements.wait_for(frame.seq, frame.width, frame.height) if self.elements else None
        table = self.table
        if table is not None:  # what the screen showed during the task: an answer's values must come from it
            self._seen_text = (getattr(self, "_seen_text", "") + "\n" + table.text + "\n" + table.state_text(150))[-200_000:]
        self._report_changes(table, frame)
        request_t = self.clock.now()
        obs_t = max(frame.t, frame.meta.get("verified_t", frame.t))
        # feedback clock: this request includes the frames that showed earlier effects
        for t in self.timings:
            if t.app_response_t is not None and t.feedback_t is None and t.extra.get("app_frame_seq", 1 << 30) <= frame.seq:
                t.feedback_t = request_t
        cursor_px = self._cursor_px(frame)
        a = self.tasks.active()
        context = build_context(
            task=self.task,
            frame=frame,
            turn=turn,
            max_turns=self.cfg.max_turns,
            held=self.executor.held.describe(),
            confirmed=self.confirmed,
            feedback=self.feedback,
            tasks_summary=self.tasks.summary(),
            notes=self.tasks.notes(a.id if a else None),
            transcript=self.transcript,
            cursor_px=cursor_px,
            hints=self.hints,
            dry_run=self.cfg.dry_run,
            space=self.space,
            elements=table.lines(self.space) if table else None,
            elements_truncated=bool(table and table.truncated),
            screen_text=table.text if table else "",
        )
        self.feedback = []
        images = list(frames) + self.attachments + self.extra_images
        self.extra_images = []
        prompt = system_prompt(self.space, pointer=self.pointer is not None, elements=bool(table),
                               browser=self.cfg.browser)
        messages = [Message("system", prompt), Message("user", context)]
        self.print(
            f"turn {turn}: frame #{frame.seq} age {1000 * (request_t - obs_t):.0f} ms, "
            f"{frame.width}x{frame.height}, {len(frame.jpeg) // 1024} KB -> {self.provider.name}"
        )
        self._log("turn", turn=turn, frame_seq=frame.seq, frame_t=frame.t, request_t=request_t, context=context,
                  elements=len(table) if table else 0)

        parser = LineParser(width=frame.width, height=frame.height, space=self.space, elements=table if table else None)
        queue: asyncio.Queue = asyncio.Queue()
        n_cmds = 0
        watchers: list[asyncio.Task] = []

        async def dispatcher() -> None:
            while True:
                item = await queue.get()
                if item is None:
                    return
                cmd, timing, assessment = item
                if self._hold is not None:
                    await self._hold.wait()  # an overlapped step_done may still end the task
                await self._dispatch(cmd, timing, frame, assessment)
                if cmd.verb in MUTATING and timing.extra.get("verdict") != "deny":
                    self._turn_mutated = True
                if not self.cfg.dry_run and cmd.verb in MUTATING:
                    w = asyncio.create_task(self._watch_app_response(timing))
                    watchers.append(w)
                    self._watchers.append(w)

        assessments = []
        disp_task = asyncio.create_task(dispatcher())
        replan_task = None
        if self._should_watch_replan():
            replan_task = asyncio.create_task(self._replan_watch(request_t))
        stream = self._resilient_stream(messages, images)
        line_start: float | None = None
        stopped = False
        text_parts: list[str] = []
        timing_obj = None

        def handle(parsed: list, now: float, ls: float | None) -> None:
            nonlocal n_cmds
            pt = getattr(self.provider, "timing", None)
            headers_t = _mono_to_session(self.clock, getattr(pt, "headers_at", None))
            for p in parsed:
                if isinstance(p, Rejected):
                    self.print(f"rejected: {p.raw!r} ({p.reason})")
                    self.feedback.append(f"rejected {p.raw!r}: {p.reason}")
                    self._log("rejected", raw=p.raw, reason=p.reason)
                    continue
                n_cmds += 1
                t = ActionTiming(
                    turn=turn,
                    index=n_cmds,
                    command=p.raw,
                    frame_t=obs_t,
                    request_t=request_t,
                    headers_t=headers_t,
                    line_start_t=ls if ls is not None else now,
                    line_done_t=now,
                )
                self.print(f"cmd {turn}.{n_cmds}  {p.raw}")
                context = f"Task: {self.task}\nRecent: {'; '.join(self.confirmed[-4:])}"
                assessment = asyncio.create_task(self.gate.assess(p, frame, context))
                assessments.append(assessment)
                queue.put_nowait((p, t, assessment))

        try:
            async for chunk in stream:
                now = self.clock.now()
                text_parts.append(chunk)
                if self.killswitch.stopped or self.interrupted.is_set():
                    stopped = True
                    break
                if line_start is None and chunk.strip():
                    line_start = now
                if "\n" in chunk:
                    parsed = parser.feed(chunk)
                    handle(parsed, now, line_start)
                    line_start = now if parser.buffer.strip() else None
                else:
                    parser.feed(chunk)
            else:
                handle(parser.flush(), self.clock.now(), line_start)
            queue.put_nowait(None)
            await disp_task
        except (asyncio.CancelledError, Exception) as exc:
            if isinstance(exc, Exception):
                self.print(f"provider error: {type(exc).__name__}: {str(exc)[:300]}")
                self._log("provider_error", error=str(exc)[:500])
            children = [disp_task, *assessments, *watchers]
            for child in children:
                child.cancel()
            await asyncio.gather(*children, return_exceptions=True)
            stopped = True  # close the model stream below
            raise
        finally:
            if replan_task:
                replan_task.cancel()
            aclose = getattr(stream, "aclose", None)
            if stopped and aclose:
                try:
                    await aclose()
                except Exception:
                    pass
        pt = getattr(self.provider, "timing", None)
        ttft = None
        if pt is not None and pt.first_token_at is not None:
            ttft = (pt.first_token_at - pt.request_start) * 1000
        self._log(
            "turn_done",
            turn=turn,
            commands=n_cmds,
            text="".join(text_parts),
            prose=parser.prose[-5:],
            ttft_ms=ttft,
            input_tokens=getattr(pt, "input_tokens", None),
            output_tokens=getattr(pt, "output_tokens", None),
        )
        batch = "".join(text_parts).strip()
        if n_cmds and batch == getattr(self, "_last_batch", None):
            self.feedback.append("You sent exactly the same commands as last turn. Look at the screenshot: if the "
                                 "result is already there, write done with what it shows; otherwise try something else.")
        self._last_batch = batch
        if n_cmds == 0:
            self.feedback.append("Your last reply had no valid command lines. Reply with commands only.")
            if parser.prose:
                self.print(f"model prose (ignored): {parser.prose[-1][:160]!r}")
        # App-response watchers keep running into the next turn: they only
        # fill in clocks, and the loop waits for the screen to react itself.
        return n_cmds, stopped

    MAX_REPLANS = 2  # stale-plan interrupts per task

    def _should_watch_replan(self) -> bool:
        """Watch this turn for a stale plan? Never right after a turn it cut short,
        and only a couple of times a task: on a screen that never stops changing
        (a typing test, a video, a game) it would otherwise cut short every turn,
        and the task would make no progress at all."""
        on = self.cfg.replan_check if self.cfg.replan_check is not None else not self.cfg.dry_run
        after_cut = getattr(self, "_replanned_last", False)
        self._replanned_last = False
        return bool(on) and not after_cut and getattr(self, "_replans", 0) < self.MAX_REPLANS

    async def _replan_watch(self, request_t: float) -> None:
        """Mid-stream stale-plan detection: an unexpected screen change (not
        right after our own action) triggers a `needs_replan` question."""
        checked_seq = 0
        base = self.ring.newest()  # what the planner was shown
        while True:
            await asyncio.sleep(0.1)
            f = self.ring.newest()
            if f is None or not f.changed or f.t <= request_t or f.seq <= checked_seq:
                continue
            if self._last_dispatch_t is not None and f.t - self._last_dispatch_t < 1.0:
                continue
            checked_seq = f.seq
            if self._small_change(f, base):
                continue  # a caret, a counter, the pointer: not a stale plan
            plan = "; ".join(self.confirmed[-6:]) or self.task
            answers = await self._decide([dq.needs_replan()], text=f"Task: {self.task}\nPlan so far: {plan}", images=[f])
            if answers and (answers[0].probability or 0) >= 0.6:
                self.print(f"needs_replan p={answers[0].probability:.2f}: stopping this turn")
                self.feedback.append("The screen changed unexpectedly; re-plan from the new screenshot.")
                self._replans = getattr(self, "_replans", 0) + 1
                self._replanned_last = True
                self.interrupt("needs_replan")
                return

    def _small_change(self, f: Frame, base: Frame | None = None) -> bool:
        """True when the client says only a small region changed ([] = none).

        Never small when, compared with `base`, a window appeared or closed
        (the client's window count) or the captured area changed size: a
        dialog or sheet matters however few pixels it covers."""
        if base is not None and (
            f.meta.get("windows") != base.meta.get("windows") or (f.width, f.height) != (base.width, base.height)
        ):
            return False
        rect = f.meta.get("changed_rect")
        if not isinstance(rect, list):
            return False
        if not rect:
            return True
        if len(rect) != 4:
            return False
        return rect[2] * rect[3] < self.cfg.replan_min_area * f.width * f.height

    async def _smart_wait(self, cap: float, quiet: float = 0.3) -> float:
        """Wait until the screen changes and then holds still for `quiet` s, at most `cap` s."""
        start = self.clock.now()
        end = start + cap
        # What it waits for usually began with the action before it (Enter on an address): a
        # reaction that already came and went still counts, so the wait is then over at once.
        since = self._last_dispatch_t if self._last_dispatch_t is not None else start
        self._look_closely()
        f = await self.ring.wait_change_after(since, cap)
        while f is not None:
            left = end - self.clock.now()
            last = getattr(self.ring, "last_changed_t", None) or f.t
            if left <= 0 or self.clock.now() - last >= quiet:
                break
            self._look_closely()
            f = await self.ring.wait_change_after(last, min(quiet - (self.clock.now() - last), left))
            if f is None:
                break  # still for `quiet` s
        return self.clock.now() - start

    def _look_closely(self) -> None:
        """Right after an action: the screen is captured often for a moment (capture.Capturer.boost)."""
        boost = getattr(self.ring, "boost", None)
        if boost is not None:
            try:
                boost()
            except Exception:
                pass

    async def _settle(self) -> None:
        """Like a person after a click: wait (bounded) for the screen to react, then for it to
        go still, and look then; the element list is read during that pause, so it is ready too."""
        if self.cfg.dry_run or self._last_dispatch_t is None:
            return
        f = await self.ring.wait_change_after(self._last_dispatch_t, self.cfg.app_response_timeout_s)
        if f is None:
            return  # nothing visible happened (typing into a hidden field, a key the app ignored)
        await self._quiet(still_s=SETTLE_STILL_S, max_s=SETTLE_MAX_S, read_ahead=True)

    async def _app_state(self, frame: Frame) -> str:
        """Element names and values for a step_done question, so a decider
        can read the result label instead of only squinting at pixels."""
        if self.elements is None:
            return ""
        # Never wait here (a decision is on the critical path) and never use a
        # table read before this frame: its values could contradict the image.
        table = self.elements.for_frame(frame.width, frame.height)
        state = table.state_text() if table and table.frame_seq >= frame.seq else ""
        return f"\nApp state from accessibility (untrusted app text): {state}" if state else ""

    def _report_changes(self, table, frame) -> None:
        """Tell the model what its last actions changed on screen ("Cart (0)" is now "Cart (1)"):
        a click whose effect it can't see gets clicked again (two of the same item in a cart)."""
        if table is None or table.frame_seq < frame.seq:
            # A list read before this screenshot may predate the action's effect: "nothing changed"
            # from it is how one click became three items in a cart. Report next turn instead.
            return
        now = {element_line(el) for el in table.elements.values()}
        before, self._last_seen_els = getattr(self, "_last_seen_els", None), now
        if before is None or not getattr(self, "_acted_since_look", False):
            return
        self._acted_since_look = False
        appeared, gone = sorted(now - before), sorted(before - now)
        if not appeared and not gone:
            self.feedback.append("Your last actions changed nothing on screen that the element list shows.")
        elif len(appeared) + len(gone) <= 12:
            parts = []
            if appeared:
                parts.append("now shows " + "; ".join(appeared[:8]))
            if gone:
                parts.append("no longer shows " + "; ".join(gone[:6]))
            self.feedback.append("Your last actions worked: the screen " + ", and ".join(parts)
                                 + ". Don't repeat an action that already took effect.")
        else:
            self.feedback.append("Your last actions changed the screen a lot (a new page or view).")

    def _unseen_values(self) -> list[str]:
        """Numbers in the answer (summary and what was said) that were never on screen nor in the task."""
        if not ASKS.search(self.task or "") or not getattr(self, "_seen_text", ""):
            return []
        from ..live.agent import on_screen, values

        said = " ".join([self._done_summary or "", *getattr(self, "_told", [])])
        return [v for v in dict.fromkeys(values(said))
                if not on_screen(v, self.task or "") and not on_screen(v, self._seen_text)]

    def _done_so_far(self, limit: int = 12) -> str:
        """The actions this task carried out, for a check that sees only the screen now: a step
        the task needed along the way (open a page first) may no longer be visible."""
        done = [t.command for t in self.timings
                if t.dispatched_t is not None and not t.extra.get("error") and t.extra.get("verdict") != "deny"
                and t.command.split(" ", 1)[0] in MUTATING]
        if not done:
            return ""
        return ("\nDone so far, in order: " + "; ".join(done[-limit:])
                + "\nJudge the end state the task asks for: steps along the way need not be visible now.")

    async def _early_done(self) -> float | None:
        """step_done about the whole task on the settled frame."""
        frame = self.ring.newest()
        if frame is None:
            return None
        told = "; ".join(getattr(self, "_told", [])[-3:]) or "nothing yet"
        answers = await self._decide(
            [dq.step_done()],
            # Ending here ends the task with a bare "Done": a task that asks to be told something
            # (a price, a port) is not complete just because the answer is on screen.
            text=f"Task: {self.task}\nExpected effect: everything the task asks for is complete. If it asks to be "
            f"told something, that must already have been said to the user (said so far: {told})."
            + self._done_so_far() + await self._app_state(frame),
            images=[frame],
        )
        if not answers or answers[0].probability is None:
            return None
        self.print(f"early step_done p={answers[0].probability:.2f} ({answers[0].latency_ms:.0f} ms)")
        return answers[0].probability

    async def _quiet(self, still_s: float = 0.4, max_s: float = 2.0, read_ahead: bool = False) -> None:
        """Wait (bounded) until the screen has stopped changing: after Enter on an address the
        first change is the address bar, and the page itself comes a moment later."""
        end = self.clock.now() + max_s
        read_for = None
        while self.clock.now() < end and not self.killswitch.stopped:
            last = getattr(self.ring, "last_changed_t", None)
            if last is None:
                return
            if read_ahead and last != read_for and self.elements is not None:
                read_for = last
                self.elements.prefetch()  # the elements as they are now: ready if the screen stays
            if self.clock.now() - last >= still_s:
                return
            self._look_closely()  # keep watching closely while it changes
            await asyncio.sleep(0.03)

    async def _verify_done(self, summary: str) -> float | None:
        await self._settle()  # the done turn may have acted: judge the frame that shows it
        if not self.cfg.dry_run:
            await self._quiet()  # and judge the result, not the moment it started to appear
        frame = self.ring.newest()
        if frame is None:
            return None
        answers = await self._decide(
            # Judged against the task, not the model's own account: "opened the site; Pricing to
            # follow" is a true summary of an unfinished task.
            # The model's own claim stays out: told "booked", a judge believes it. It sees the task,
            # what was actually done and the screen, and nothing else.
            [dq.Question(name="step_done", kind="predicate",
                         instructions="Was the task completed? Use the latest screenshot, the app state and the list "
                                      "of actions carried out as evidence.")],
            text=f"Task: {self.task}" + self._done_so_far()
            + (f"\nSaid to the user: {'; '.join(getattr(self, '_told', [])[-3:])}" if ASKS.search(self.task or "") else "")
            + await self._app_state(frame),
            images=[frame],
        )
        if not answers or answers[0].probability is None:
            return None
        p = answers[0].probability
        self.print(f"step_done p={p:.2f} ({answers[0].backend}, {answers[0].latency_ms:.0f} ms)")
        if str(answers[0].backend).startswith("local") and p >= 0.5:
            # The offline guesser says 0.5 to everything: it can't judge, so it passes as it always did.
            return max(p, self.cfg.done_threshold)
        return p

    # -------------------------------------------------------------------- run
    async def _quick_launch(self, task: str, frame: Frame) -> None:
        """"Open Notepad and ...": open it now, before the first model turn.
        The model starts from a screen where the app is already open."""
        from ..act import apps
        from ..commands import quote

        name = apps.quick_target(task)
        if not name:
            return
        cmd = Command("launch", {"text": name}, f"launch {quote(name)}")
        now = self.clock.now()
        timing = ActionTiming(0, 1, cmd.raw, frame.t, now, now, now, now)
        self.print(f"cmd 0.1  {cmd.raw}  (no model needed)")
        await self._dispatch(cmd, timing, frame)
        if timing.dispatched_t is None or timing.extra.get("error") or timing.extra.get("verdict") == "deny":
            return  # skipped (you took over), refused or failed: the model decides
        self.feedback.append(f'Already done before this turn: opened {name} ({cmd.raw}). '
                             "Continue from the screenshot; don't open it again.")

    async def _resilient_stream(self, messages, images, attempts: int = 3):
        """The model's reply, surviving a dropped connection: a reply that fails before
        its first word is asked for again; one that fails part way ends the turn (the
        commands already written stand) and the next turn continues from the screen."""
        online = str(getattr(self.provider, "base_url", "") or "").startswith("https://")  # (a model on this computer may load first)
        for attempt in range(attempts):
            got = False
            stream = self.provider.stream(messages, images=images, max_tokens=self.cfg.max_tokens)
            try:
                if online and hasattr(stream, "__anext__"):
                    try:
                        first = await asyncio.wait_for(stream.__anext__(), FIRST_WORD_S[min(attempt, len(FIRST_WORD_S) - 1)])
                    except StopAsyncIteration:
                        return
                    got = True
                    yield first
                async for chunk in stream:
                    got = True
                    yield chunk
                return
            except Exception as exc:
                if not _transient(exc) or self.killswitch.stopped:
                    raise
                self._log("provider_retry", error=f"{type(exc).__name__}: {str(exc)[:200]}", partial=got)
                if got:
                    self.feedback.append("the connection to the model dropped part way through your reply; "
                                         "continue from what the screen shows now")
                    return
                if attempt == attempts - 1:
                    raise
                self.print(f"model connection dropped ({type(exc).__name__}); asking again")
                await asyncio.sleep(0.25 * (attempt + 1))

    async def run(self, task: str) -> RunResult:
        task = getattr(self, "_fuller", None) or task
        self.task = task
        self._denied = self._acted = 0  # mutating commands refused / carried out, for honest results
        self._replans, self._replanned_last = 0, False  # stale-plan interrupts, per task
        self._rejected = 0  # times the done check disagreed with the model, per task
        self._told = []  # what Skyhand told the user in this task (an answer it was asked for)
        # Open the connection to the model while waiting for the first frame.
        base = getattr(self.provider, "base_url", "") or ""
        warm = asyncio.ensure_future(_prewarm(base)) if isinstance(base, str) and base.startswith("http") else None
        plan_warm = getattr(self.provider, "warm", None)  # a linked plan: start its program now
        if callable(plan_warm):
            try:
                plan_warm(system_prompt(self.space, pointer=self.pointer is not None, elements=False,
                                        browser=self.cfg.browser))
            except Exception:
                pass
        start = self.clock.now()
        # This request is always the active task. A task some earlier run left
        # "active" (it stopped halfway, or a store that predates per-run filtering)
        # must never be planned instead of what was just asked.
        active = self.tasks.active()
        if active is None or active.title != task:
            self.tasks.add(task, activate=True)
        marks = {"run_start": round(start, 3)}
        first = await self.ring.wait_first(timeout=5.0)
        marks["first_frame"] = round(self.clock.now(), 3)
        if first is None:
            return RunResult("error", error="no frames captured (Screen Recording permission?)")
        if warm is not None:
            try:
                await asyncio.wait_for(asyncio.shield(warm), timeout=12)
            except Exception:
                pass  # the model call will connect on its own
        marks["model_connected"] = round(self.clock.now(), 3)
        if self.transcript:
            await self.ground_target(self.transcript[-1], first)
        else:
            await self.ground_target(task, first)
        marks["grounded"] = round(self.clock.now(), 3)
        if getattr(self.executor, "can_launch", False):
            await self._quick_launch(task, first)
        marks["first_turn"] = round(self.clock.now(), 3)
        self._log("startup", **marks)  # where the time before the first model request went
        result = RunResult("max_turns")
        turn = 0
        while turn < self.cfg.max_turns:
            if self.killswitch.stopped:
                result.status = "stopped"
                result.summary = self.killswitch.reason or "stopped"
                break
            if self.clock.now() - start > self.cfg.max_seconds:
                result.status = "timeout"
                break
            if self.interrupted.is_set():
                released = self.executor.release_all()
                if released:
                    self.print(f"released held input: {' '.join(e.describe() for e in released)}")
                self.print("interrupted: waiting for the user to be idle for 1 s")
                while self.user_idle and self.user_idle() < 1.0 and not self.killswitch.stopped:
                    await asyncio.sleep(0.1)
                self.interrupted.clear()
                self.feedback.append("The user interrupted; re-check the screen before acting.")
            turn += 1
            early = None
            if (
                self._turn_mutated
                and not ASKS.search(self.task or "")
                and self.cfg.early_done_threshold is not None
                and self.decider is not None
                and not self.cfg.dry_run
            ):
                # Overlap: the planner starts on the same frame while step_done
                # judges it; the planner's commands wait for the answer.
                self._hold = asyncio.Event()
                early = asyncio.create_task(self._early_done())
            self._turn_mutated = False
            self._turn_failed = []
            self._task_seen = self.task
            turn_task = asyncio.create_task(self._turn(turn))
            if early is not None:
                try:
                    p = await early
                except BaseException:
                    turn_task.cancel()
                    await asyncio.gather(turn_task, return_exceptions=True)
                    raise
                if p is not None and p >= self.cfg.early_done_threshold:
                    more = await self._more_said()
                    turn_task.cancel()
                    await asyncio.gather(turn_task, return_exceptions=True)
                    self._hold = None
                    if more:  # you asked for more while it worked: plan the full request
                        turn -= 1
                        continue
                    self._log("early_done", turn=turn, p=p)
                    result.status, result.verified_p = "done", p
                    # What you see and hear: the screen already shows it's done (the score is in the log).
                    result.summary = "Done"
                    turn -= 1  # that planner turn was abandoned before it acted
                    break
                self._hold.set()
                self._hold = None
            try:
                n, stopped = await turn_task
            except Exception as exc:
                result.status, result.error = "error", f"{type(exc).__name__}: {str(exc)[:300]}"
                break
            result.commands += n
            if stopped and self.killswitch.stopped:
                result.status, result.summary = "stopped", self.killswitch.reason or "stopped"
                break
            if self._done_summary is not None and getattr(self, "_turn_failed", None) and not self.cfg.dry_run:
                # The model wrote its steps and "done" in one go, before seeing that a step failed.
                failed = ", ".join(self._turn_failed)
                self.print(f"not done yet: {failed} failed in the same turn as done, continuing")
                self.feedback.append(f"You said done, but {failed} failed, so the task is not finished. "
                                     "Look at the screen and try again.")
                self._done_summary = None
                if turn >= self.cfg.max_turns:
                    result.status, result.error = "max_turns", f"{failed} failed"
                    break
                await self._settle()
                continue
            if self._done_summary is not None and await self._more_said():
                self.print("you said more: continuing with the full request")
                self._done_summary = None
                await self._settle()
                continue
            if self._done_summary is not None and not self.cfg.dry_run and UNFINISHED.search(self._done_summary):
                # The model's own summary says it isn't finished: no check needed to know that.
                self._rejected = getattr(self, "_rejected", 0) + 1
                left = self._done_summary
                self._done_summary = None
                if self._rejected >= MAX_DONE_REJECTIONS or turn >= self.cfg.max_turns:
                    result.status, result.summary = "unverified", left
                    result.error = "the model said done, but its summary says part of the task is left"
                    break
                self.print(f"not done yet: the summary says something is left ({left[:80]})")
                self.feedback.append(f"You wrote done, but your summary says part of the task is left: {left[:200]}. "
                                     "Do that part now; write done only when all of the task is done.")
                await self._settle()
                continue
            unseen = self._unseen_values() if self._done_summary is not None and not self.cfg.dry_run else []
            if unseen:
                self._rejected = getattr(self, "_rejected", 0) + 1
                left, self._done_summary = self._done_summary, None
                if self._rejected >= MAX_DONE_REJECTIONS or turn >= self.cfg.max_turns:
                    result.status, result.summary = "unverified", left
                    result.error = f"the answer has values never shown on screen: {', '.join(unseen[:5])}"
                    break
                self.print(f"not done: {', '.join(unseen[:5])} never appeared on screen")
                self.feedback.append(f"{', '.join(unseen[:5])} never appeared on the screen: don't guess. Find the "
                                     "value on screen, say it exactly as shown, then write done.")
                await self._settle()
                continue
            if self._done_summary is not None:
                summary = self._done_summary
                check = self.cfg.verify_done
                p = await self._verify_done(summary) if check else None
                result.verified_p = p
                if check and not self.cfg.dry_run and p is None:
                    # The action may have succeeded. A missing verdict is no reason to repeat it.
                    result.status, result.summary = "unverified", summary
                    result.error = "model said done but step_done returned no verdict"
                    break
                if p is not None and p < self.cfg.done_threshold:
                    self._turn_mutated = False  # that screen was just judged: no second look at it
                    self._rejected = getattr(self, "_rejected", 0) + 1
                    if not self.cfg.dry_run and turn < self.cfg.max_turns and self._rejected < MAX_DONE_REJECTIONS:
                        self.print(f"not done yet: step_done p={p:.2f} < {self.cfg.done_threshold}, continuing")
                        self.feedback.append(
                            f"Verifier thinks the task is not done yet (p={p:.2f}). Check the screen and continue."
                        )
                        self._done_summary = None
                        continue
                    why = ("dry-run: the screen never changes" if self.cfg.dry_run
                           else "no turns left" if turn >= self.cfg.max_turns
                           else f"the check disagreed {self._rejected} times, so it stopped instead of redoing it")
                    result.status = "unverified"
                    result.summary = summary
                    result.error = (
                        f"model said done but step_done p={p:.2f} < {self.cfg.done_threshold} "
                        f"(the latest screenshot does not show the claimed effect; {why})"
                    )
                    break
                if not self.cfg.dry_run and self._denied and not self._acted:
                    # Every step was refused: whatever the model claims, nothing happened.
                    result.status, result.summary = "blocked", summary
                    result.error = (f"nothing was done: {self._denied} step(s) were not approved, "
                                    f"so the model's claim ({summary[:80]}) is not true")
                    break
                result.status, result.summary = "done", summary
                break
            # Let the screen react before the next observation.
            await self._settle()
        result.turns = turn
        # Clocks still waiting for a screen change are not worth waiting for.
        for w in self._watchers:
            w.cancel()
        await asyncio.gather(*self._watchers, return_exceptions=True)
        self._watchers = []
        released = self.executor.release_all()
        if released:
            self.print(f"released held input: {' '.join(e.describe() for e in released)}")
        result.timings = self.timings
        for t in self.timings:
            self._log("timing", **t.to_dict())
        self._log("run_done", status=result.status, summary=result.summary, turns=turn, commands=result.commands, error=result.error)
        return result


async def _prewarm(base_url: str) -> None:
    from ..providers._http import prewarm

    await prewarm(base_url)


def timing_table(timings: list[ActionTiming]) -> str:
    cols = ["observation", "transport", "inference", "line", "dispatch", "app_response", "feedback", "total"]
    short = ["obs", "net", "inf", "line", "disp", "app", "fb", "total"]
    head = f"{'#':>5}  {'command':<34}" + "".join(f"{s:>7}" for s in short)
    rows = [head, "-" * len(head)]
    for t in timings:
        c = t.clocks()
        cells = "".join(f"{'-' if c[k] is None else f'{c[k]:.0f}':>7}" for k in cols)
        cmd = t.command if len(t.command) <= 34 else t.command[:31] + "..."
        rows.append(f"{t.turn}.{t.index:<3}  {cmd:<34}{cells}")
    return "\n".join(rows)
