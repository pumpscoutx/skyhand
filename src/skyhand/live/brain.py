"""brain:<provider spec>: a strong text model drives Skyhand's live tools.

The live tools (act, read, finish, ...) don't care which model calls them. This backend
lets any text model call them: each turn it gets the conversation so far (the request,
its own calls and their results, each carrying the screen's text) plus, when the model
takes pictures, the newest frame, and answers with one JSON tool call. One call can hold
a whole step (every field of a form, then Search), so a stronger model needs fewer turns.

Typed requests only: voice stays with a realtime model.
  live_provider = "brain:gemini:gemini-3.8-flash"
  live_provider = "brain:claude-plan:claude-sonnet-5-5"
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import AsyncIterator, Sequence

from ..types import Frame, Message, ToolSpec
from .base import LiveEvent, Usage

PROTOCOL = """

How you answer (you get text, not a live video): reply with exactly one JSON object and nothing else:
  {"tool": "<act|find|read|check|finish|say>", "args": {...}}
for example {"tool": "act", "args": {"lines": ["click @\\"From\\"", "type \\"Lisbon\\"", "press enter"]}}
or, to ask the user something you can't find out yourself: {"tool": "ask", "args": {"text": "<the question>"}}.
Each result comes back as the next message, with the screen's text after it ("screen"): decide from that.
Do as much as you can foresee in each act (a whole form, then its button): every reply costs the user seconds.
Call finish (with answer, when they asked something) as soon as the request is done."""

KEEP_RESULTS = 2  # older results are cut down to their first lines: the newest screen is what counts
OLD_RESULT_CHARS = 600
MAX_IMAGES = 1


def first_json(text: str) -> dict | None:
    """The first whole JSON object in a reply (models wrap it in ``` or a word now and then)."""
    text = re.sub(r"```(?:json)?", "", text or "")
    start = text.find("{")
    while start >= 0:
        depth, quoted, escaped = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if quoted:
                escaped = ch == "\\" and not escaped
                if ch == '"' and not escaped:
                    quoted = False
                elif ch != "\\":
                    escaped = False
                continue
            if ch == '"':
                quoted = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        got = json.loads(text[start:i + 1])
                    except ValueError:
                        break
                    return got if isinstance(got, dict) else None
        start = text.find("{", start + 1)
    return None


class BrainBackend:
    max_fps = 1.0
    audio_rate = 16_000
    prefers_crops = False
    thinks_s = 25.0  # a text model takes seconds to answer, not a realtime model's one: it isn't a dead line

    def __init__(self, provider, *, pictures: bool = False, max_tokens: int = 1500):
        self.provider = provider
        self.model = getattr(provider, "model", "")
        self.name = f"brain:{getattr(provider, 'name', self.model)}"
        # The screen's text comes with the request and every result; a picture as well costs seconds a turn
        self.pictures = pictures and getattr(provider, "supports_images", False)
        self.max_tokens = max_tokens
        self.q: asyncio.Queue[LiveEvent] = asyncio.Queue()
        self.system = ""
        self.history: list[Message] = []
        self.frame: Frame | None = None
        self.frames_sent = 0
        self.reconnects = 0
        self.turns = 0
        self._calls = 0
        self._turn: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._again = False

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        names = ", ".join(t.name for t in tools if t.name != "task")
        self.system = system.replace("see their screen as a video (about one frame per second; the newest frame is "
                                     "the current screen)", "get their screen as text") + PROTOCOL + f"\nTools: {names}."

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        return None  # typed requests only

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        self.frame = frame
        self.frames_sent += 1
        return True

    async def send_text(self, text: str, *picture) -> None:
        self.history.append(Message("user", text))
        self._go()

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        await self.send_tool_results([(call_id, name, result)])

    async def send_tool_results(self, many, picture=None) -> None:
        if picture is not None:
            self.frame = picture
        parts = [f"Result of {name}: {json.dumps(result, ensure_ascii=False)}" for _, name, result in many]
        self.history.append(Message("user", "\n".join(parts)))
        self._go()

    def _go(self) -> None:
        if self._turn is None or self._turn.done():
            self._turn = asyncio.get_running_loop().create_task(self._run())
        else:
            self._again = True

    def _messages(self) -> list[Message]:
        """Old results are cut short: each holds a screen that is out of date by now."""
        msgs = [Message("system", self.system)]
        results = [i for i, m in enumerate(self.history) if m.role == "user" and m.content.startswith("Result of ")]
        old = set(results[:-KEEP_RESULTS])
        for i, m in enumerate(self.history):
            if i in old and len(m.content) > OLD_RESULT_CHARS:
                m = Message(m.role, m.content[:OLD_RESULT_CHARS] + " …")
            msgs.append(m)
        return msgs

    async def _run(self) -> None:
        async with self._lock:
            while True:
                self._again = False
                await self._take_turn()
                if not self._again:
                    return

    async def _take_turn(self) -> None:
        self.turns += 1
        images = [self.frame] if self.pictures and self.frame is not None else []
        text = ""
        try:
            async for delta in self.provider.stream(self._messages(), images=images[:MAX_IMAGES], max_tokens=self.max_tokens):
                text += delta
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.q.put(LiveEvent("error", text=f"{type(exc).__name__}: {exc}"[:300]))
            await self.q.put(LiveEvent("turn_complete"))
            return
        timing = getattr(self.provider, "timing", None)
        if timing is not None:
            await self.q.put(LiveEvent("usage", usage=Usage(in_text=getattr(timing, "input_tokens", 0) or 0,
                                                            out_text=getattr(timing, "output_tokens", 0) or 0)))
        self.history.append(Message("assistant", text.strip()))
        call = first_json(text)
        tool = str((call or {}).get("tool") or "")
        args = (call or {}).get("args") or {}
        if not tool or tool == "ask":
            words = str(args.get("text") or text).strip()
            await self.q.put(LiveEvent("transcript_out", text=words[:600]))
            await self.q.put(LiveEvent("turn_complete"))
            return
        self._calls += 1
        await self.q.put(LiveEvent("tool_call", call_id=f"brain_{self._calls}", name=tool,
                                   args=args if isinstance(args, dict) else {}))
        await self.q.put(LiveEvent("turn_complete"))

    async def cancel_turn(self) -> None:
        if self._turn is not None and not self._turn.done():
            self._turn.cancel()
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def events(self) -> AsyncIterator[LiveEvent]:
        while True:
            ev = await self.q.get()
            yield ev
            if ev.kind == "closed":
                return

    async def close(self) -> None:
        if self._turn is not None and not self._turn.done():
            self._turn.cancel()
        await self.q.put(LiveEvent("closed"))


def create(model: str, config, **kw) -> BrainBackend:
    import os

    from ..providers import get_provider

    return BrainBackend(get_provider(model or "claude-plan:claude-haiku-5-5", config),
                        pictures=os.environ.get("SKYHAND_BRAIN_PICTURES") == "1")
