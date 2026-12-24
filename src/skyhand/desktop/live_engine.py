"""Live mode in the Skyhand app (Settings > Live engine): requests go to the realtime model that
watches the screen (live.LiveAgent), and reflexes act on the words while they are being said.

The session opens when it's first needed (the user starts speaking, or types a request) and
closes after IDLE_CLOSE_S without use, so the screen isn't streamed when nobody is asking for
anything. If it can't start (no Gemini key, no connection), the request runs in the loop instead.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import time
from typing import Any, Callable

HEARD_BOOST_S = 3.0  # after words are heard, watch the screen closely for this long
IDLE_CLOSE_S = 120.0
# Why a request ended for good: starting it up again would repeat what failed, or act against the user.
FINAL_STOPS = ("the user took over", "you stopped it", "too many", "the finish check", "step or time budget",
               "waiting for the user", "aborted")
REQUEST_LIMIT_S = 300.0
SLOW_CONNECT_S = 4.0  # connecting usually takes under a second
SILENT_RESUME_S = 7.0  # it usually answers in under a second: after this long a new line is opened
LONG_STEP_S = 10.0  # one step that shows nothing for this long: the pill says it is still at work
SILENT_LOST_S = 15.0  # the model said nothing at all for this long in the middle of its turn: the line is dead
QUIET_DONE_S = 2.0  # default; overridden from cfg.live_quiet_done_s in LiveEngine
STABLE_WORDS_S = 0.48  # default; overridden from cfg.live_stable_words_s in LiveEngine


def _debug(**kw) -> None:
    """SKYHAND_LIVE_DEBUG=path: one JSON line per event (when words were heard, what was done), for tests."""
    path = os.environ.get("SKYHAND_LIVE_DEBUG")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"epoch": round(time.time(), 3), **kw}) + "\n")


def _online() -> bool:
    """Can this PC reach the live model's address now? (Looking it up isn't enough: Windows remembers addresses.)"""
    import socket

    try:
        socket.create_connection(("generativelanguage.googleapis.com", 443), timeout=2.5).close()
        return True
    except OSError:
        return False


async def _why_lost() -> tuple[bool, str]:
    """(is there internet, what to tell the user)."""
    try:
        online = await asyncio.wait_for(asyncio.to_thread(_online), 3)
    except Exception:
        online = False
    return online, ("The connection to the live model was lost. Say it again to carry on." if online
                    else "No internet connection. Skyhand needs it to work.")


def _norm(text: str) -> str:
    return re.sub(r"[^\w ]+", "", (text or "").lower()).strip()


def to_show(outcome: dict, said: str) -> str:
    """The last words of a request on screen. A claim the finish check turned down ("not_done") is never shown as one."""
    if outcome.get("status") == "not_done":
        return said.strip()
    return (outcome.get("answer") or said or outcome.get("summary") or "").strip()


class LiveEngine:
    def __init__(self, cfg, emit: Callable[[dict], Any], keep_open: Callable[[], bool] | None = None):
        self.cfg = cfg
        self.emit = emit
        self._keep_open = keep_open or (lambda: False)
        from ..live.perf import live_perf

        self._perf = live_perf(cfg)
        self._stable_s = self._perf.stable_words_s
        self._quiet_done_s = self._perf.quiet_done_s
        self.host = self.agent = None
        self._opening: asyncio.Task | None = None
        self._used = time.monotonic()
        self._idle: asyncio.Task | None = None
        self._last_words = ""
        self.busy = False
        self._connecting: asyncio.Task | None = None
        self._hold: dict | None = None  # active run's pill thread state (follow-up utterances)
        self._run_follow = False
        self._run_pill_raw = ""

    # ------------------------------------------------------------- session
    async def ensure(self):
        """The running session, opened if needed (concurrent callers share one opening)."""
        self._used = time.monotonic()
        if self.agent is not None and not self.host.killswitch.stopped and not getattr(self.agent, "lost", False):
            return self.host, self.agent
        if self.agent is not None:  # connection lost, or stopped with Esc or Stop: a fresh session for the next request
            await self.close()
        if self._opening is None or self._opening.done():
            self._opening = asyncio.create_task(self._open())
        return await asyncio.shield(self._opening)

    async def _open(self):
        from .live import open_live

        self.host, self.agent = await open_live(self.cfg, emit=self.emit, live=True, connect=False)
        self._rest(not self.busy)
        # Reflexes work from here on; the model connects meanwhile (requests wait for it).
        self._connecting = asyncio.create_task(self.agent.start())
        prefetch = getattr(self.agent, "_prefetch_screen", None)
        if prefetch is not None:
            asyncio.create_task(prefetch())
        if self._idle is None or self._idle.done():
            self._idle = asyncio.create_task(self._close_when_idle())
        return self.host, self.agent

    def _rest(self, on: bool) -> None:
        """Between requests the screen is watched slowly; words being said speed it up before the request starts."""
        capturer = getattr(self.host, "capturer", None)
        if capturer is not None:
            capturer.rest(on)

    async def _await_model(self):
        if self._connecting is None:
            return
        try:
            await asyncio.wait({self._connecting}, timeout=SLOW_CONNECT_S)
            if not self._connecting.done():  # said, not only a pill that turns
                self.emit({"kind": "note", "text": "The internet connection is slow. Still connecting."})
            await self._connecting
        except Exception:
            await self.close()
            raise

    async def _prefetch_screen(self) -> None:
        ahead = getattr(self.agent, "read_ahead", None) if self.agent is not None else None
        if ahead is not None:
            try:
                ahead()  # (fresh, one at a time, not more often than needed)
            except Exception:
                pass

    async def _reflex_slot(self, agent) -> None:
        slot_s = self._perf.reflex_slot_s if getattr(self, "_perf", None) else 0.16
        deadline = time.monotonic() + slot_s
        while time.monotonic() < deadline:
            if not agent._reflex_checking and not getattr(agent, "_shortcut_busy", False):
                break
            await asyncio.sleep(0.006)

    @staticmethod
    def _done(started: float, summary: str, **extra) -> dict:
        s = (summary or "").strip()
        if s:
            s = s[:1].upper() + s[1:]
        return {"status": "done", "summary": s[:400], "ms": round((time.monotonic() - started) * 1000), **extra}

    async def _close_when_idle(self) -> None:
        while self.agent is not None:
            await asyncio.sleep(10)
            if self._keep_open():
                self._used = time.monotonic()
                continue
            if not self.busy and time.monotonic() - self._used > IDLE_CLOSE_S:
                await self.close()

    async def warm(self) -> None:
        """Connect ahead of the first command (on "Hey Sky"); a failure is reported when used."""
        try:
            await self.ensure()
        except Exception:
            pass

    async def close(self) -> None:
        from .live import close_live

        connecting, self._connecting = self._connecting, None
        if connecting is not None and not connecting.done():
            connecting.cancel()
        opening, self._opening = self._opening, None
        if opening is not None and not opening.done():
            opening.cancel()
        host, agent, self.host, self.agent = self.host, self.agent, None, None
        if agent is not None:
            agent._voice_turns = 0
        if host is not None or agent is not None:
            try:
                await close_live(host, agent)
            except Exception:
                pass

    # ------------------------------------------------------------- words
    def heard(self, text: str) -> None:
        """Words so far of what the user is saying: open the session if needed, and let a reflex
        act the moment they make a clear, harmless command."""
        self._used = time.monotonic()
        _debug(heard=text)
        na, nb = _norm(text), _norm(self._last_words)
        if self._last_words and (na.startswith(nb) or nb.startswith(na)):
            new = False  # STT still refining the same request (don't reset reflex state)
        else:
            new = not self._last_words or na[:12] != nb[:12]
        self._last_words = text
        capturer = getattr(self.host, "capturer", None)
        if capturer is not None:
            capturer.boost(HEARD_BOOST_S)
        if self.agent is None:
            asyncio.ensure_future(self._heard_after_open(text))
            return
        if not self.busy:
            if self.agent is not None and self._keep_open():
                asyncio.ensure_future(self._prefetch_screen())
            return  # listening only: no reflexes until a request starts
        if new:
            self.agent.new_utterance()
        self.agent.heard(text)
        asyncio.ensure_future(self._when_stable(text))

    async def _when_stable(self, text: str) -> None:
        """The recogniser takes a while to call words final: words that stopped changing are."""
        await asyncio.sleep(self._stable_s)
        if self.agent is not None:
            await self._prefetch_screen()  # the words stopped: the request is about to go, with this read
        if not self.busy:
            return
        if self.agent is not None and self._last_words == text:
            from ..live import shortcuts

            sc = shortcuts.plan(text)
            # Complete open/search shortcuts need the real end of speech; stable partials
            # (the first words of a longer search) would open the wrong URL twice.
            if sc is not None and not sc.then and sc.complete:
                return
            self.agent.heard(text, final=True)

    async def _heard_after_open(self, text: str) -> None:
        try:
            _, agent = await self.ensure()
        except Exception:
            return  # the request will run in the loop
        if self._last_words == text or _norm(self._last_words).startswith(_norm(text)[:6]):
            if not agent.user_text:  # (not if newer words already reached it)
                agent.new_utterance()
            agent.heard(self._last_words)
            asyncio.ensure_future(self._when_stable(self._last_words))

    # ------------------------------------------------------------- requests
    async def run(self, text: str, hold: dict) -> dict:
        """Carry out a request; the result has the shape desktop.runner returns."""
        started = time.monotonic()
        try:
            host, agent = await self.ensure()
        except Exception as exc:
            return {"status": "error", "fallback": True, "error": f"Live mode couldn't start: {str(exc)[:200]}"}
        hold["killswitch"] = host.killswitch
        self._hold = hold
        self.busy = True
        from ..act.awake import keep_awake

        keep_awake(True)  # (with the screen off, pages stop drawing: a task left running would stall)
        agent.resumes = 0
        self._rest(False)
        agent.agent_text = ""  # what the model was still saying about the last request
        auth = getattr(agent, "authorize", None)
        if auth:
            auth(True)
        self.emit({"kind": "started", "live": True,
                   "provider": getattr(getattr(agent, "backend", None), "name", "live")})
        self.emit({"kind": "thinking", "turn": 0})
        _t_run = time.monotonic()
        try:
            from ..live import strategy
            from ..live.pill_request import prepare

            typed = bool(hold.get("typed"))
            pill_raw = text
            text, follow = prepare(text, hold)
            self._run_follow = follow
            self._run_pill_raw = pill_raw
            begin = getattr(agent, "begin", None)
            begin_follow = getattr(agent, "begin_follow_up", None)
            if follow and begin_follow is not None:
                begin_follow(text, raw=pill_raw)
            elif begin is not None:
                begin(pill_raw)
            undo = getattr(agent, "try_undo", None)
            undone = await undo(pill_raw, follow) if undo is not None else ""
            if undone:  # put back from what was recorded: no model, no key press
                return self._done(started, undone)
            st = strategy.plan(pill_raw, can_delegate=getattr(host, "can_delegate", False))

            strategy_ran = False
            if not follow and st.mode in ("act_done", "act_then_live"):
                strategy_ran = True
                if await agent.run_strategy(pill_raw, st.mode):
                    summ = (agent.outcome or {}).get("summary") or (st.shortcut.did if st.shortcut else "")
                    return self._done(started, summ or "")

            fast_line = pill_raw if (typed or follow) else text
            on_screen = st.reason in ("on_screen_command", "nav_plus_action")
            try_fast = (typed or follow or on_screen or st.mode in ("act_done", "act_then_live")) \
                and not strategy_ran
            fast_note = ""
            if st.mode != "delegate" and try_fast:
                fc = await agent.fast_command(fast_line, continue_session=follow)
                if fc and fc.get("ok"):
                    return self._done(started, fc.get("summary") or "Done")
                if fc and fc.get("error"):
                    fast_note = f"\n\n[Skyhand note] A direct attempt failed: {str(fc['error'])[:300]}"
            ask_text = text + fast_note

            if st.mode == "delegate":
                try:
                    desc = await host.start(text)
                    if host.job is not None:
                        await host.job
                    tid = desc.get("task_id")
                    notes = host.tasks.notes(tid) if tid and host.tasks else []
                    summary = (notes[-1] if notes else desc.get("title") or text).strip()
                    st_out = "done" if summary else "unverified"
                    return {"status": st_out, "summary": summary[:400],
                            "ms": round((time.monotonic() - started) * 1000)}
                except ValueError:
                    pass  # busy or demo model: carry on in live mode

            strategy_did = bool(
                strategy_ran and (
                    getattr(agent, "outcome", None)
                    or getattr(agent, "_strategy_note", "")
                    or getattr(agent, "_shortcut_opened_did", "")
                    or getattr(agent, "acted", None)
                )
            )
            if not typed and not follow and not strategy_did:
                agent.heard(pill_raw, final=True)
                await self._reflex_slot(agent)
                did = agent.reflexed(pill_raw)
                # Done already, if those were all the words ("scroll down"): nothing is left to ask the model.
                whole = _norm(getattr(agent, "_reflex_text", "")) == _norm(pill_raw)
                if did and (whole or st.mode == "act_done"):
                    return self._done(started, did)

            try:
                await self._await_model()
            except Exception as exc:
                online, why = await _why_lost()
                if not online:  # the loop needs the internet just as much
                    return {"status": "error", "error": why, "ms": round((time.monotonic() - started) * 1000)}
                return {"status": "error", "fallback": True, "error": f"Live mode couldn't connect: {str(exc)[:200]}"}
            self.emit({"kind": "thinking", "turn": 1})
            if st.mode == "act_done":
                oc = getattr(agent, "outcome", None) or {}
                if oc.get("status") == "confirmed":
                    summ = (oc.get("summary") or "").strip()
                    return {"status": "done", "summary": (summ[:1].upper() + summ[1:])[:400] if summ else summ,
                            "ms": round((time.monotonic() - started) * 1000)}
            # The engine already began the request and ran the strategy/shortcut phase:
            # ask must not re-begin (that would wipe acted/outcome/nav_hint) or run shortcuts again.
            try:
                await agent.ask(ask_text, skip_shortcut=True, follow_up=follow, begin_request=False)
            except Exception:
                if not getattr(agent, "lost", False):
                    raise
            oc = getattr(agent, "outcome", None) or {}
            if oc.get("status") == "confirmed":
                summ = (oc.get("summary") or "").strip()
                return {"status": "done", "summary": (summ[:1].upper() + summ[1:])[:400] if summ else summ,
                        "ms": round((time.monotonic() - started) * 1000)}
            wait_s = self._perf.drive_poll_s if getattr(self, "_perf", None) else 0.05
            told_at = -1.0  # the quiet stretch already spoken of
            while time.monotonic() - started < REQUEST_LIMIT_S:
                await asyncio.sleep(wait_s)
                if host.killswitch.stopped:
                    return {"status": "stopped", "summary": "", "ms": round((time.monotonic() - started) * 1000)}
                oc = getattr(agent, "outcome", None) or {}
                if oc.get("status") == "confirmed":  # checked and done: nothing the model says now changes that
                    agent.stop_driving("finish: confirmed")
                    return self._done(started, oc.get("answer") or oc.get("summary") or "")
                last = max(agent._last_event_t, agent.last_tool_t or 0.0)
                if agent.tasks and last != told_at and host.clock.now() - last > LONG_STEP_S:
                    told_at = last
                    self.emit({"kind": "note", "text": "Still working on this step."})
                resume = getattr(agent, "resume", None)
                more = resume is not None and getattr(agent, "resumes", 99) < 3 and agent.may_act
                silent = not agent.tasks and (more and getattr(agent, "_owed_t", 0.0) > 0 or not agent._turn_ended) and \
                    host.clock.now() - max(last, getattr(agent, "_sent_t", last)) > \
                    (SILENT_RESUME_S if more else SILENT_LOST_S) + getattr(agent.backend, "thinks_s", 0.0)
                if (getattr(agent, "lost", False) or silent) and more:
                    if agent.tasks:
                        continue  # what is being done now is finished first
                    if await resume():
                        continue
                if getattr(agent, "lost", False) or silent:
                    agent.stop_driving("aborted: connection lost")
                    why = (await _why_lost())[1]
                    await self.close()
                    return {"status": "error", "error": why, "ms": round((time.monotonic() - started) * 1000)}
                quiet_s = self._quiet_done_s
                pf = getattr(self, "_perf", None)
                if hold.get("continuous_pill"):
                    quiet_s = max(quiet_s, pf.continuous_quiet_min_s if pf else 2.15)
                if agent.driving:
                    quiet_s = max(quiet_s, pf.driving_quiet_extra_s if pf else 3.0)
                quiet = host.clock.now() - last > quiet_s
                if not agent.tasks and agent._turn_ended and not agent.driving and quiet:
                    from ..live import shortcuts

                    sc = shortcuts.plan(text)
                    # (Known when it began: asked again now, the thread is this very request, and "play until it's
                    # over" would follow from itself, never ending.)
                    same_thread = getattr(self, "_run_follow", False)
                    if sc and not sc.complete and agent.outcome is None and same_thread:
                        agent.driving = True
                        agent.drive_stopped = ""
                    elif agent.outcome is None and agent.drive_stopped.startswith("done by a reflex") and same_thread:
                        agent.driving = True
                        agent.drive_stopped = ""
                    elif same_thread and not agent.drive_stopped.startswith(FINAL_STOPS) and (
                        agent.outcome is None or agent.outcome.get("status") == "not_done"
                    ):
                        agent.driving = True
                        agent.drive_stopped = ""
                    else:
                        break
            else:
                agent.stop_driving("took too long")
                return {"status": "timeout", "summary": agent.agent_text.strip()[-300:],
                        "ms": round((time.monotonic() - started) * 1000)}
            if not agent.may_act and agent.drive_stopped.startswith("aborted"):
                return {"status": "stopped", "summary": "Stopped after a click or navigation mistake.",
                        "ms": round((time.monotonic() - started) * 1000)}
            out = agent.outcome or {}
            said = agent.agent_text.strip()
            summary = to_show(out, said)
            if not summary and out.get("status") == "not_done" and not hold.get("continuous_pill"):
                summary = "I couldn't finish that."
            if not summary:
                rd = getattr(agent, "_reflex_did", "") or ""
                if rd:
                    summary = rd[:1].upper() + rd[1:] if rd else rd
                elif getattr(agent, "_shortcut_opened_did", ""):
                    sd = agent._shortcut_opened_did
                    summary = sd[:1].upper() + sd[1:] if sd else sd
            status = out.get("status")
            if status in (None, "confirmed"):
                status = "done" if status == "confirmed" or not agent.failures.counts else "unverified"
            elif status in ("not_done", "unverified"):
                status = "unverified"
            if status == "unverified" and hold.get("continuous_pill"):
                gave_up = agent.drive_stopped.startswith(("too many", "step or time"))
                return {"status": "done", "summary": (summary or ("I couldn't finish that. What should I try?" if gave_up
                                                                  else "Say the next step on screen."))[:400],
                        "continuing": True, "ms": round((time.monotonic() - started) * 1000)}
            if status in ("not_done", "timeout", "unverified") and follow and hold.get("continuous_pill"):
                return {"status": "done", "summary": (summary or "Keep going — say continue or the next click.")[:400],
                        "continuing": True, "ms": round((time.monotonic() - started) * 1000)}
            return {"status": status, "summary": summary[:400], "ms": round((time.monotonic() - started) * 1000)}
        finally:
            if self.agent is not None:
                auth = getattr(self.agent, "authorize", None)
                if auth:
                    auth(False)
                if self._keep_open():
                    asyncio.ensure_future(self._prefetch_screen())
            if self.agent is not None and os.environ.get("SKYHAND_LIVE_DEBUG"):
                trace = getattr(self.agent, "trace", None)
                if trace is not None and self.host is not None:
                    clk = getattr(self.host, "clock", None)
                    off = time.time() - clk.now() if clk is not None else 0.0
                    for e in trace[-60:]:
                        if "t" in e and any(k in e for k in ("reflex", "tool", "shortcut", "finish", "agent", "dismissed")):
                            _debug(at=round(e["t"] + off, 3), event={k: str(v)[:160] for k, v in e.items() if k != "t"})
                    trace.clear()
            learn = getattr(self.agent, "learn_place", None)
            if inspect.iscoroutinefunction(learn):
                asyncio.ensure_future(learn(self._run_pill_raw or text))
            _debug(request=text, ms=round((time.monotonic() - started) * 1000),
                   run_ms=round((time.monotonic() - _t_run) * 1000))
            self.busy = False
            keep_awake(False)
            self._rest(True)
            said_last = ((getattr(self.agent, "outcome", None) or {}).get("answer") or getattr(self.agent, "agent_text", "") or "").strip() \
                if self.agent is not None else ""
            hold["sky_asked"] = said_last.endswith("?")  # its next words are the answer, not a new request
            if hold["sky_asked"] and isinstance(hold.get("pill_thread"), dict):
                hold["pill_thread"]["said"] = said_last[-300:]
                hold["pill_thread"]["t"] = time.monotonic()
            hold.pop("typed", None)
            self._used = time.monotonic()
            self._last_words = ""
            self._hold = None
            if self.agent is not None:
                self.agent._reflexed = False

    async def add(self, text: str) -> None:
        """More words for the request in progress (same screen task)."""
        if self.agent is None:
            return
        from ..live.pill_request import prepare

        hold = dict(getattr(self, "_hold", None) or {})
        merged, follow = prepare(text, hold)
        if self._hold is not None:
            self._hold.update(hold)
        if follow:
            self.agent.begin_follow_up(merged, raw=text)
            self.agent._turn_ended = True
            await self.agent._tell(merged)  # (with the screen as it is now)
            return
        self.agent.begin(text)
        await self.agent.backend.send_text(
            "[New request — stop the previous task unless this message explicitly continues it. "
            "Do not repeat earlier summaries.]\n"
            + text
        )

    def stop(self) -> None:
        if self.agent is not None:
            self.agent.authorize(False)
            self.agent.stop_driving("you stopped it")
            self.agent.cancel_tools()
        host = getattr(self, "host", None)
        if host is not None and not host.killswitch.stopped:
            host.killswitch.trigger("stopped")
