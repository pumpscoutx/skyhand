"""Gemini Live backend for the always-on session (default: gemini-4-live).

Audio and video go in through `realtimeInput`, function calls come back as
`toolCall` and are answered with `toolResponse`. Built on
`providers.gemini_live.GeminiLiveSession`, which handles the 1 fps video cap,
context window compression (past the 2-minute audio+video cap) and session
resumption (past the 10-minute socket cap and the 120 s idle close).
"""
from __future__ import annotations

import asyncio
import base64
from typing import Any, AsyncIterator, Sequence

from ..providers.gemini_live import (
    DEFAULT_BASE_URL,
    GeminiLiveSession,
    LiveSessionConfig,
    ProviderError,
)
from ..types import Frame, ToolSpec
from .base import LiveEvent, Usage


def usage_from(meta: dict[str, Any]) -> Usage:
    """`usageMetadata` -> Usage. Each turn bills the whole context window."""
    u = Usage()
    for d in meta.get("promptTokensDetails") or []:
        n = int(d.get("tokenCount") or 0)
        m = d.get("modality")
        if m == "AUDIO":
            u.in_audio += n
        elif m in ("IMAGE", "VIDEO"):
            u.in_image += n
        else:
            u.in_text += n
    if not meta.get("promptTokensDetails"):
        u.in_text += int(meta.get("promptTokenCount") or 0)
    for d in meta.get("responseTokensDetails") or []:
        n = int(d.get("tokenCount") or 0)
        if d.get("modality") == "AUDIO":
            u.out_audio += n
        else:
            u.out_text += n
    if not meta.get("responseTokensDetails"):
        u.out_text += int(meta.get("responseTokenCount") or 0)
    u.out_text += int(meta.get("thoughtsTokenCount") or 0)
    return u


CONNECT_AT_S = (0.0, 1.5, 4.0, 8.0)  # connecting takes about half a second: when it doesn't, another try starts beside it
CONNECT_LIMIT_S = 20.0


class GeminiLiveBackend:
    max_fps = 1.0
    audio_rate = 16_000  # native rate; the API also resamples other rates
    prefers_crops = False  # frames are a video stream: keep them whole

    def __init__(
        self,
        model: str = "gemini-4-live",
        *,
        api_key: str | None,
        base_url: str = DEFAULT_BASE_URL,
        silence_ms: int | None = 300,
        proactive_video: bool = False,
        thinking_level: str | None = None,
        media_resolution: str | None = "MEDIA_RESOLUTION_LOW",
    ):
        if not api_key:
            raise ProviderError("no Gemini API key (set GEMINI_API_KEY)")
        self.model = model.removeprefix("models/")
        self.name = f"gemini-live:{self.model}"
        self._key = api_key
        self.base_url = base_url
        self.config = LiveSessionConfig(
            input_audio_transcription=True,
            silence_duration_ms=silence_ms,
            proactive_video=proactive_video,
            thinking_level=thinking_level,
            media_resolution=media_resolution,
            max_reconnects=1_000_000,
        )
        self.session: GeminiLiveSession | None = None
        self.frames_sent = 0
        self._closing: set[asyncio.Task] = set()

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        """The first line that is ready is the one used. On a network that drops out for a moment a try can hang for
        many seconds while a new one gets through at once, so a second starts beside it instead of after it."""
        def fresh() -> GeminiLiveSession:
            return GeminiLiveSession(model=self.model, api_key=self._key, base_url=self.base_url, config=self.config,
                                     system_instruction=system, tools=tools)

        tries: dict[asyncio.Task, GeminiLiveSession] = {}
        loop = asyncio.get_running_loop()
        t0, starts, lost = loop.time(), list(CONNECT_AT_S), None
        try:
            while True:
                now = loop.time() - t0
                if starts and now >= starts[0]:
                    starts.pop(0)
                    s = fresh()
                    tries[asyncio.create_task(s.connect())] = s
                    continue
                if now >= CONNECT_LIMIT_S or not tries and not starts:
                    raise lost or TimeoutError("no answer from the live model")
                until = min(CONNECT_LIMIT_S, starts[0] if starts else CONNECT_LIMIT_S) - now
                if not tries:
                    await asyncio.sleep(max(until, 0))
                    continue
                done, _ = await asyncio.wait(tries, timeout=max(until, 0.001), return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    if t.exception() is None:
                        self.session = tries.pop(t)
                        return
                    tries.pop(t)
                    lost = t.exception()
                    if not isinstance(lost, (TimeoutError, OSError)):
                        raise lost  # (refused, a wrong key: trying again gives the same answer)
        finally:
            for t, s in tries.items():
                t.cancel()
                self._closing.add(c := asyncio.create_task(self._drop(t, s)))
                c.add_done_callback(self._closing.discard)

    @staticmethod
    async def _drop(t: asyncio.Task, s: GeminiLiveSession) -> None:
        """A try that wasn't needed is closed, so it doesn't stay open at the other end."""
        await asyncio.gather(t, return_exceptions=True)
        await s.close()

    @property
    def reconnects(self) -> int:
        return self.session.state.reconnect_count if self.session else 0

    @property
    def idle_s(self) -> float:
        s = self.session
        if s is None or s.last_send_at is None:
            return 0.0
        return s._clock() - s.last_send_at

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        await self.session.send_audio(pcm, sample_rate=rate)

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        ok = await self.session.send_frame(frame, wait=False)
        if ok:
            self.frames_sent += 1
        return ok

    # The video stream only counts while the user speaks: what is sent of it beside typed words or between two
    # steps mostly never reaches the model, which then guesses. A picture inside the message itself always does.
    pictures_in_messages = True

    async def send_text(self, text: str, frame: Frame | None = None) -> None:
        if frame is None:
            await self.session.send_text(text)
        else:
            await self.session.send_turn(text, frame)

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        await self.session.send_tool_response([{"id": call_id, "name": name, "response": result}])

    async def send_tool_results(self, results: list[tuple[str, str, dict]], frame: Frame | None = None) -> None:
        """Several results in one message: the model answers them with one turn, not one each. frame: the
        screen now, which goes with the last of them."""
        answers = [{"id": i, "name": n, "response": r} for i, n, r in results]
        if frame is not None and answers:
            answers[-1]["parts"] = [{"inlineData": {"mimeType": frame.mime, "data": frame.b64()}}]
        await self.session.send_tool_response(answers)

    async def renew(self, keep: bool = True) -> None:
        await self.session.renew(keep)

    async def cancel_turn(self) -> None:
        if self.session is not None:
            await self.session.cancel()

    async def events(self) -> AsyncIterator[LiveEvent]:
        s = self.session
        while True:
            try:
                msg = await s.recv_message()
            except ProviderError as exc:
                yield LiveEvent("error", text=str(exc))
                yield LiveEvent("closed")
                return
            if "error" in msg:
                err = msg["error"]
                yield LiveEvent("error", text=str(err.get("status") or err.get("code") or "error"))
                continue
            call = msg.get("toolCall")
            if isinstance(call, dict):
                for fc in call.get("functionCalls") or []:
                    yield LiveEvent(
                        "tool_call", call_id=str(fc.get("id", "")), name=fc.get("name", ""), args=fc.get("args") or {}
                    )
            va = msg.get("voiceActivity")
            if isinstance(va, dict):
                yield LiveEvent("activity", active=va.get("type") == "ACTIVITY_START")
            sc = msg.get("serverContent")
            if isinstance(sc, dict):
                tx = sc.get("inputTranscription")
                if isinstance(tx, dict) and tx.get("text"):
                    yield LiveEvent("transcript_in", text=tx["text"], final=bool(tx.get("finished")))
                if sc.get("interrupted"):
                    yield LiveEvent("interrupted")
                turn = sc.get("modelTurn")
                if isinstance(turn, dict):
                    for part in turn.get("parts") or []:
                        if not isinstance(part, dict) or part.get("thought"):
                            continue
                        inline = part.get("inlineData")
                        if isinstance(inline, dict) and inline.get("data"):
                            yield LiveEvent("audio_out", audio=base64.b64decode(inline["data"]))
                        if part.get("text"):
                            yield LiveEvent("transcript_out", text=part["text"])
                out = sc.get("outputTranscription")
                if isinstance(out, dict) and out.get("text"):
                    yield LiveEvent("transcript_out", text=out["text"])
                if sc.get("turnComplete"):
                    yield LiveEvent("turn_complete")
            meta = msg.get("usageMetadata")
            if isinstance(meta, dict):
                yield LiveEvent("usage", usage=usage_from(meta))

    async def close(self) -> None:
        if self.session is not None:
            await self.session.close()


def create(model: str, config, **kw) -> GeminiLiveBackend:
    return GeminiLiveBackend(
        model or "gemini-4-live",
        api_key=config.api_key("gemini"),
        base_url=config.base_url("gemini") or DEFAULT_BASE_URL,
        **{"media_resolution": getattr(config, "live_media_resolution", None) or "MEDIA_RESOLUTION_MEDIUM", **kw},
    )
