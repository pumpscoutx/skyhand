"""Voice pipeline: audio chunks -> VAD -> partial + final STT ->
`addressed_to_agent` decision -> utterance callbacks.

Acting before the utterance ends. A streaming recognizer (on this computer,
`local_stt`) gets every chunk as it arrives and gives the words so far at once;
a whole-clip service instead transcribes the audio so far every
`partial_every_s`. As soon as a partial is judged
addressed to the agent with p >= `act_threshold`, `on_intent(partial)` fires
and the brain can start. The final transcript is delivered later through
`on_final` so the brain can correct course.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Awaitable, Callable

from ..decide import base as dq
from ..decide.base import Decider
from .stt import STT
from .vad import EnergyVAD, make_vad
from .wake import WakeGate

INTENT_COMPLETE = dq.Question(
    name="intent_complete",
    kind="predicate",
    instructions=(
        "This is a live transcript; the speaker may still be talking. Can an assistant "
        "that operates the computer already start on a clear first step? Yes when the "
        "words so far say what to do and to what, even if details will follow: \"open "
        "Notepad and\" (it can open Notepad now), \"turn on dark mode\", \"search YouTube "
        "for\" (it can open YouTube). No when the key part is still missing or unclear: "
        "\"open the\", \"reply to\", \"find the cheapest\", \"can you\", a half word."
    ),
)


# Commands whose first step is certain from the words so far: they start at once,
# with no model call. Anything less certain goes to the judge. Names that begin
# other names ("google" docs, "word"pad, "paint" 3D) are left out on purpose: a
# streaming recognizer can show a word before it has heard all of it.
_PLEASANTRIES = ("hey skyhand", "skyhand", "please", "can you", "could you", "would you", "now", "okay", "ok", "and")
_LAUNCH = {"open", "launch", "start", "close", "quit"}
_GO = ("go to", "visit", "switch to", "navigate to")
_NAMES = {
    "notepad", "calculator", "settings", "spotify", "youtube", "gmail", "github", "outlook", "excel",
    "powerpoint", "teams", "slack", "discord", "zoom", "whatsapp", "telegram", "netflix", "reddit",
    "chrome", "firefox", "edge", "safari", "terminal", "explorer", "finder", "calendar", "camera",
    "photos", "maps", "wikipedia", "linkedin", "instagram", "facebook", "twitter", "chatgpt", "vlc",
}
_ARTICLES = {"the", "a", "an", "my", "up"}
_SIMPLE = {"scroll down", "scroll up", "go back", "go forward", "new tab", "close tab", "next tab",
           "previous tab", "zoom in", "zoom out", "refresh the page", "reload the page",
           "search youtube for", "search google for", "open wikipedia", "open gmail"}


BUSY_BAR = 0.75  # how sure "this is for Sky" must be while a task runs (0.5 when idle)


def related_words(text: str) -> bool:
    """Sounds like it is for the assistant without a model to judge: its name, a short command, or a stop."""
    w = "".join(c if c.isalnum() or c in " '" else " " for c in text.lower()).split()
    return ("sky" in w or len(w) <= 4 or obvious_command(text)
            or bool(w) and w[0] in {"stop", "wait", "cancel", "no", "pause", "undo", "now", "then", "also", "and"})


def obvious_command(text: str) -> bool:
    """True when the words so far already say exactly what to do first."""
    words = "".join(c if c.isalnum() or c in " .'-" else " " for c in text.lower()).split()
    s = " ".join(words)
    changed = True
    while changed:
        changed = False
        for p in _PLEASANTRIES:
            if s.startswith(p + " "):
                s, changed = s[len(p) + 1:], True
    words = s.split()
    if len(words) < 2:
        return False
    for c in _SIMPLE:
        if s == c:
            return True
        if s.startswith(c + " "):
            rest = s[len(c) + 1 :].strip()
            if c.startswith("search ") and len(rest.split()) < 2:
                return False
            if c == "go to" and "." not in rest.split()[0] if rest else True:
                return False
            return True
    rest = None
    if words[0] in _LAUNCH:
        rest = words[1:]
    else:
        for g in _GO:
            if s.startswith(g + " "):
                rest = s[len(g) + 1:].split()
    if not rest:
        return False
    while rest and rest[0] in _ARTICLES:
        rest = rest[1:]
    if not rest:
        return False
    obj = rest[0].strip(".")
    if obj in _NAMES:
        return True
    # a web address, once a later word shows it was heard to the end: "go to github.com and"
    return len(rest) > 1 and "." in rest[0].strip(".") and obj.rsplit(".", 1)[-1].isalpha()


@dataclass
class VoiceEvent:
    kind: str  # partial | intent | final | ignored
    text: str
    t: float  # seconds since pipeline start
    probability: float | None = None
    stt_ms: float = 0.0
    decide_ms: float = 0.0


@dataclass
class VoicePipeline:
    stt: STT
    decider: Decider | None
    partial_every_s: float = 1.0
    act_threshold: float = 0.7
    min_words_for_intent: int = 4
    events: list[VoiceEvent] = field(default_factory=list)
    on_intent: Callable[[str], Awaitable[None] | None] | None = None
    on_final: Callable[[str], Awaitable[None] | None] | None = None
    on_partial: Callable[[str], Awaitable[None] | None] | None = None  # the words so far, for display
    gate: WakeGate | None = None  # "Hey Sky": which words are a request (None: all of them)
    # What the assistant is doing now ("" when idle): judging "now the second one"
    # needs it, and while a task runs the bar for "talking to me" is higher.
    context: Callable[[], str] | None = None
    # Words that are already a whole command ("left", "stop", "click Next" with Next on screen):
    # the utterance closes after `quick_end_ms` of silence instead of the usual wait.
    quick_end: Callable[[str], bool] | None = None
    quick_end_ms: int = 120
    quick_end_max_s: float = 3.0  # only short stretches of speech (since the last pause) are finished early
    data_dir: str | None = None  # where the neural speech detector is kept (loudness is used without it)

    def _begin(self) -> None:
        if self.gate is not None:
            self.gate.begin()

    def _request(self, words: str) -> str | None:
        """The request in the words so far: None or empty while there isn't one yet."""
        return words if self.gate is None else self.gate.words(words)

    async def _addressed(self, text: str, partial: bool = False) -> tuple[float | None, float]:
        """P(addressed to agent). For partials, batch `intent_complete` in the
        same call and return the smaller of the two probabilities, so we only
        act early once the request itself is already clear."""
        if partial and obvious_command(text):
            return 1.0, 0.0  # "open Spotify": nothing to ask a model
        if self.decider is None:
            # Nothing can judge a half sentence: never start early, take the whole one.
            return (None if partial else 1.0), 0.0
        questions = [dq.addressed_to_agent()]
        if partial:
            questions.append(INTENT_COMPLETE)
        doing = self._doing()
        prompt = f"Task in progress: {doing}\nTranscript: {text}" if doing else text
        t0 = time.perf_counter()
        try:
            answers = await asyncio.wait_for(self.decider.decide(questions, text=prompt), 5.0)
            probs = [a.probability for a in answers if a.probability is not None]
            return (min(probs) if probs else None), (time.perf_counter() - t0) * 1000
        except Exception:
            return None, (time.perf_counter() - t0) * 1000

    def _worth_peeking(self, text: str) -> bool:
        """The live words (about a second behind) could still be a short command."""
        if getattr(self.stt, "split", None) is None:
            return False
        w = text.lower().split()
        return len(w) <= 2 or self._quick_end(text) or w[0].strip(",.") in {"click", "tap", "press", "hit", "select", "choose", "push"}

    def _quick_end(self, text: str) -> bool:
        try:
            return bool(self.quick_end(text))
        except Exception:
            return False

    def _act_bar(self) -> float:
        """Sureness needed to start on half a sentence: higher while a task runs."""
        return max(self.act_threshold, BUSY_BAR) if self._busy() else self.act_threshold

    def _busy(self) -> bool:
        d = self._doing()
        return bool(d) and not d.startswith("Just finished")

    def _doing(self) -> str:
        try:
            return " ".join(str(self.context() or "").split())[:400] if self.context else ""
        except Exception:
            return ""

    async def _emit(self, cb, text: str) -> None:
        if cb is None:
            return
        r = cb(text)
        if asyncio.iscoroutine(r):
            await r

    async def run(self, chunks: AsyncIterator[tuple[bytes, int]]) -> list[VoiceEvent]:
        if getattr(self.stt, "streaming", False):
            return await self._run_streaming(chunks)
        start = time.monotonic()
        vad: EnergyVAD | None = None
        last_partial = 0.0
        self._fired = False
        self._last_partial = ("", 0)
        pending: asyncio.Task | None = None
        pending_fired = False

        async def partial(pcm: bytes, rate: int) -> None:
            nonlocal pending_fired
            t0 = time.perf_counter()
            try:
                text = await self.stt.transcribe(pcm, rate)
            except Exception:
                return
            stt_ms = (time.perf_counter() - t0) * 1000
            self._last_partial = (text, len(pcm))
            text = self._request(text) or ""
            ev = VoiceEvent("partial", text, time.monotonic() - start, stt_ms=stt_ms)
            self.events.append(ev)
            if text:
                await self._emit(self.on_partial, text)
            if self._fired or len(text.split()) < self.min_words_for_intent:
                return
            p, dms = await self._addressed(text, partial=True)
            if p is not None and p >= self._act_bar() and not self._fired:
                self._fired = True
                pending_fired = True
                self.events.append(VoiceEvent("intent", text, time.monotonic() - start, p, stt_ms, dms))
                await self._emit(self.on_intent, text)

        async def finish_utterance(pcm: bytes, rate: int) -> None:
            nonlocal pending
            # The last partial already heard everything up to the closing silence:
            # use it, instead of sending the whole clip again (that took ~4 s).
            said, covered = self._last_partial
            self._last_partial = ("", 0)
            tail_s = (len(pcm) - covered) / 2 / rate
            reuse = said if said and vad is not None and tail_s <= vad.hangover_ms / 1000 + 0.15 else ""
            # Stop unpublished partials. An intent callback that already
            # started may need the final transcript before it can return.
            if pending is not None and not pending_fired:
                if pending.done():
                    await pending
                else:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
                pending = None
            await self._final(pcm, rate, start, text=reuse or None)
            self._fired = False

        try:
            async for pcm, rate in chunks:
                if vad is None:
                    vad = make_vad(rate, self.data_dir)
                for ev in vad.feed(pcm):
                    if ev.kind == "start":
                        last_partial = time.monotonic()
                        self._fired = False
                        self._begin()
                    elif ev.kind == "speech":
                        if time.monotonic() - last_partial >= self.partial_every_s and (pending is None or pending.done()):
                            last_partial = time.monotonic()
                            pending_fired = False
                            pending = asyncio.create_task(partial(ev.pcm, rate))
                    elif ev.kind == "end":
                        await finish_utterance(ev.pcm, rate)
            if vad is not None:
                for ev in vad.flush():
                    await finish_utterance(ev.pcm, rate)
            if pending is not None:
                await pending
            return self.events
        finally:
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)

    async def _final(self, pcm: bytes, rate: int, start: float, text: str | None = None) -> None:
        t0 = time.perf_counter()
        if text is None:
            try:
                text = await self.stt.transcribe(pcm, rate)
            except Exception as exc:
                self.events.append(VoiceEvent("ignored", f"stt failed: {exc}", time.monotonic() - start))
                return
        stt_ms = (time.perf_counter() - t0) * 1000
        await self._finish_text(text, start, stt_ms)

    async def _finish_text(self, text: str, start: float, stt_ms: float = 0.0) -> None:
        if not text:
            return
        woken = self.gate is not None and not self.gate.direct
        if self.gate is not None:
            heard = text
            text = self.gate.final(text) or ""
            if not text:
                self.events.append(VoiceEvent("ignored", heard if not woken else "", time.monotonic() - start))
                return
        fired = self._fired
        p, dms = (1.0, 0.0) if (fired or woken) else await self._addressed(text)
        # While a task runs, much of what is said nearby (a call, someone in the room, a video) isn't for the
        # assistant: it takes a clear request or a follow-up on the task to cut in.
        busy = self._busy()
        bar = BUSY_BAR if busy else 0.5
        if (p is None or self.decider is None) and busy and not (fired or woken or related_words(text)):
            p = 0.0  # nothing could judge it, and it doesn't sound like a command: leave the task alone
        kind = "final" if (p is None or p >= bar) else "ignored"
        self.events.append(VoiceEvent(kind, text, time.monotonic() - start, p, stt_ms, dms))
        if kind == "final":
            if not self._fired:
                self._fired = True
                await self._emit(self.on_intent, text)
            await self._emit(self.on_final, text)

    async def _run_streaming(self, chunks: AsyncIterator[tuple[bytes, int]]) -> list[VoiceEvent]:
        """Every chunk goes to the recognizer as it arrives; the words so far come
        back at once. When the speech ends the recognizer finishes in ~40 ms."""
        stt = self.stt
        start = time.monotonic()
        vad: EnergyVAD | None = None
        fed = 0
        text = ""  # the request so far
        raw = ""  # everything heard in this utterance
        checked = ""
        checking: asyncio.Task | None = None
        peeked = False
        seg_from = 0  # where in the utterance the recognizer's current stream began (bytes)
        before = ""  # words finished at an earlier pause of this utterance (the recognizer went on afresh)
        self._fired = False

        splitting: asyncio.Task | None = None

        async def take_split() -> str:
            nonlocal splitting
            job, splitting = splitting, None
            try:
                return await job if job is not None else ""
            except Exception:
                return ""

        def joined(words: str) -> str:
            return f"{before} {words}".strip() if before and words else (words or before)

        async def check(words: str) -> None:
            p, dms = await self._addressed(words, partial=True)
            if p is not None and p >= self._act_bar() and not self._fired:
                self._fired = True
                self.events.append(VoiceEvent("intent", words, time.monotonic() - start, p, 0.0, dms))
                await self._emit(self.on_intent, words)

        async def settle_check() -> None:
            # A check still waiting for its answer when the speech ends is dropped:
            # the final transcript decides instead, so nothing starts twice.
            nonlocal checking
            if checking is not None and not checking.done():
                checking.cancel()
                await asyncio.gather(checking, return_exceptions=True)
            checking = None

        try:
            async for pcm, rate in chunks:
                if vad is None:
                    vad = make_vad(rate, self.data_dir)
                events = vad.feed(pcm)
                # After a short pause in a short utterance, the words so far are finished on the side
                # while a fresh recognizer stream listens on (a pause is a break between words): a whole
                # instant command ("left", "click Next") is done now, not after the usual wait; anything
                # else keeps those words. Nothing is decoded twice and listening never waits.
                if vad.silent_ms < self.quick_end_ms:
                    peeked = False
                elif (not peeked and splitting is None and self.quick_end is not None
                        and not any(e.kind == "end" for e in events)
                        and self._worth_peeking(text) and (len(vad.pcm) - seg_from) / 2 / rate <= self.quick_end_max_s):
                    peeked = True
                    seg_from = len(vad.pcm)
                    splitting = asyncio.create_task(stt.split(rate))
                if splitting is not None and splitting.done():
                    words = joined(await take_split())
                    request = self._request(words) if words else None
                    if (request and self._quick_end(request) and vad.silent_ms >= self.quick_end_ms
                            and not any(e.kind == "end" for e in events)):
                        vad.end_now()
                        await settle_check()
                        await self._finish_text(words, start)
                        self._fired = False
                        fed, text, raw, before = 0, "", "", ""
                        continue
                    before = words
                for ev in events:
                    if ev.kind == "start":
                        await stt.start()
                        fed, text, raw, checked, before, seg_from = 0, "", "", "", "", 0
                        self._fired = False
                        self._begin()
                        continue
                    new, fed = ev.pcm[fed:], len(ev.pcm)
                    if ev.kind == "speech":
                        if not new:
                            continue
                        t0 = time.perf_counter()
                        words = joined(await stt.feed(new, rate))
                        if words and words != raw:
                            raw = words
                            request = self._request(words)
                            if not request or request == text:
                                continue
                            text = request
                            self.events.append(VoiceEvent("partial", text, time.monotonic() - start,
                                                          stt_ms=(time.perf_counter() - t0) * 1000))
                            await self._emit(self.on_partial, text)
                            if (not self._fired and len(text.split()) >= self.min_words_for_intent
                                    and text != checked and (checking is None or checking.done())):
                                checked = text
                                checking = asyncio.create_task(check(text))
                    elif ev.kind == "end":
                        if new:
                            await stt.feed(new, rate)
                        t0 = time.perf_counter()
                        if splitting is not None:  # words finished at the last pause come first; both at once
                            first, rest = await asyncio.gather(take_split(), stt.finish(rate))
                            before = joined(first)
                            final = joined(rest)
                        else:
                            final = joined(await stt.finish(rate))
                        await settle_check()
                        await self._finish_text(final or raw, start, (time.perf_counter() - t0) * 1000)
                        self._fired = False
                        fed, text, raw, before = 0, "", "", ""
            if vad is not None:
                for ev in vad.flush():
                    if splitting is not None:
                        before = joined(await take_split())
                    final = joined(await stt.finish(vad.rate))
                    await settle_check()
                    await self._finish_text(final or raw, start)
            return self.events
        finally:
            if checking is not None and not checking.done():
                checking.cancel()
                await asyncio.gather(checking, return_exceptions=True)
            if splitting is not None:
                await asyncio.gather(splitting, return_exceptions=True)
