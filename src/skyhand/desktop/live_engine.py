"""Live mode in the Skyhand app (Settings > Live engine): requests go to the realtime model that
watches the screen (live.LiveAgent), and reflexes act on the words while they are being said.

The session opens when it's first needed (the user starts speaking, or types a request) and
closes after IDLE_CLOSE_S without use, so the screen isn't streamed when nobody is asking for
anything. If it can't start (no Gemini key, no connection), the request runs in the loop instead.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, Callable

IDLE_CLOSE_S = 120.0
REQUEST_LIMIT_S = 300.0
QUIET_DONE_S = 0.8  # the model's turn ended, nothing running, quiet this long: the request is over
STABLE_WORDS_S = 0.6  # words unchanged this long count as finished (a search needs its whole query)


def _debug(**kw) -> None:
    """SKYHAND_LIVE_DEBUG=path: one JSON line per event (when words were heard, what was done), for tests."""
    path = os.environ.get("SKYHAND_LIVE_DEBUG")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"epoch": round(time.time(), 3), **kw}) + "\n")


def _norm(text: str) -> str:
    return re.sub(r"[^\w ]+", "", (text or "").lower()).strip()


class LiveEngine:
    def __init__(self, cfg, emit: Callable[[dict], Any]):
        self.cfg = cfg
        self.emit = emit
        self.host = self.agent = None
        self._opening: asyncio.Task | None = None
        self._used = time.monotonic()
        self._idle: asyncio.Task | None = None
        self._last_words = ""
        self.busy = False
        self._connecting: asyncio.Task | None = None

    # ------------------------------------------------------------- session
    async def ensure(self):
        """The running session, opened if needed (concurrent callers share one opening)."""
        self._used = time.monotonic()
        if self.agent is not None and not self.host.killswitch.stopped:
            return self.host, self.agent
        if self.agent is not None:  # stopped with Esc or Stop: a fresh session for the next request
            await self.close()
        if self._opening is None or self._opening.done():
            self._opening = asyncio.create_task(self._open())
        return await asyncio.shield(self._opening)

    async def _open(self):
        from .live import open_live

        self.host, self.agent = await open_live(self.cfg, emit=self.emit, live=True, connect=False)
        # Reflexes work from here on; the model connects meanwhile (requests wait for it).
        self._connecting = asyncio.create_task(self.agent.start())
        if self._idle is None or self._idle.done():
            self._idle = asyncio.create_task(self._close_when_idle())
        return self.host, self.agent

    async def _close_when_idle(self) -> None:
        while self.agent is not None:
            await asyncio.sleep(10)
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
        new = not self._last_words or not _norm(text).startswith(_norm(self._last_words)[:6])
        self._last_words = text
        if self.agent is None:
            asyncio.ensure_future(self._heard_after_open(text))
            return
        if new:
            self.agent.new_utterance()
        self.agent.heard(text)
        asyncio.ensure_future(self._when_stable(text))

    async def _when_stable(self, text: str) -> None:
        """The recogniser takes a while to call words final: words that stopped changing are."""
        await asyncio.sleep(STABLE_WORDS_S)
        if self.agent is not None and self._last_words == text:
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
        self.busy = True
        try:
            # The words may have a reflex that is still being checked or carried out: let it
            # finish first, so the same request is never done twice.
            agent.heard(text, final=True)
            for _ in range(60):
                if not agent._reflex_checking and not getattr(agent, "_shortcut_busy", False):
                    break
                await asyncio.sleep(0.05)
            did = agent.reflexed(text)
            if did:  # done as it was said: no model turn needed
                await asyncio.sleep(0.3)
                return {"status": "done", "summary": did[:1].upper() + did[1:], "ms": round((time.monotonic() - started) * 1000)}
            from ..live.delegate import should_delegate

            if should_delegate(text) and getattr(host, "can_delegate", False):
                try:
                    desc = await host.start(text)
                    if host.job is not None:
                        await host.job
                    tid = desc.get("task_id")
                    notes = host.tasks.notes(tid) if tid and host.tasks else []
                    summary = (notes[-1] if notes else desc.get("title") or text).strip()
                    st = "done" if summary else "unverified"
                    return {"status": st, "summary": summary[:400],
                            "ms": round((time.monotonic() - started) * 1000)}
                except ValueError:
                    pass  # busy or demo model: carry on in live mode
            try:
                if self._connecting is not None:
                    await self._connecting  # the model connection (started when the session opened)
            except Exception as exc:
                await self.close()
                return {"status": "error", "fallback": True, "error": f"Live mode couldn't connect: {str(exc)[:200]}"}
            await agent.ask(text)
            while time.monotonic() - started < REQUEST_LIMIT_S:
                await asyncio.sleep(0.2)
                if host.killswitch.stopped:
                    return {"status": "stopped", "summary": "", "ms": round((time.monotonic() - started) * 1000)}
                last = max(agent._last_event_t, agent.last_tool_t or 0.0)
                if (not agent.tasks and agent._turn_ended and not agent.driving
                        and host.clock.now() - last > QUIET_DONE_S):
                    break
            else:
                agent.stop_driving("took too long")
                return {"status": "timeout", "summary": agent.agent_text.strip()[-300:],
                        "ms": round((time.monotonic() - started) * 1000)}
            out = agent.outcome or {}
            said = agent.agent_text.strip()
            summary = (out.get("answer") or said or out.get("summary") or "").strip()
            status = out.get("status")
            if status in (None, "confirmed"):
                status = "done" if status == "confirmed" or not agent.failures.counts else "unverified"
            elif status in ("not_done", "unverified"):
                status = "unverified"
            return {"status": status, "summary": summary[:400], "ms": round((time.monotonic() - started) * 1000)}
        finally:
            if self.agent is not None and os.environ.get("SKYHAND_LIVE_DEBUG"):
                off = time.time() - self.host.clock.now()
                for e in self.agent.trace[-60:]:
                    if "t" in e and any(k in e for k in ("reflex", "tool", "shortcut", "finish", "agent", "dismissed")):
                        _debug(at=round(e["t"] + off, 3), event={k: str(v)[:160] for k, v in e.items() if k != "t"})
                self.agent.trace.clear()
            _debug(request=text, ms=round((time.monotonic() - started) * 1000))
            self.busy = False
            self._used = time.monotonic()
            self._last_words = ""
            if self.agent is not None:
                self.agent._reflexed = False

    async def add(self, text: str) -> None:
        """More words for the request in progress."""
        if self.agent is not None:
            await self.agent.backend.send_text(f"[The user adds] {text}")

    def stop(self) -> None:
        if self.agent is not None:
            self.agent.stop_driving("you stopped it")
            self.agent.cancel_tools()
