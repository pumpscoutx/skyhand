"""Talk to Skyhand: microphone -> speech detection -> partial transcripts ->
the task starts as soon as the request is clear, while you are still talking.

The words that come after the start reach the running task as a correction
("The user finished speaking; full request: ..."), so starting early never
locks in a half-heard request.

Speech to text runs on this computer, streaming, when the voice extra is
installed (audio/local_stt.py: no key, nothing leaves the PC; the 57 MB model
downloads the first time). Without it, speech goes to the account of the model
you connected. The "can it start yet?" judgement uses that account:

  OpenRouter  speech: an audio model on OpenRouter; judging: Claude Haiku on OpenRouter
  OpenAI      speech: gpt-4o-mini-transcribe;   judging: the OpenAI decider
  Gemini      speech: Gemini;                   judging: your planner model
"""
from __future__ import annotations

import array
import asyncio
import math
import os
import time
from typing import Callable

from ..config import Config, split_spec

# Speech models on OpenRouter, fastest first (measured 2026-12: about 0.6 s for a short request).
OPENROUTER_STT = ("mistralai/voxtral-small-24b-2507", "openai/gpt-audio-mini")
# "Is this already a complete request?" on OpenRouter: measured 2026-12 on short
# requests: claude-haiku-5.5 0.73 s and well judged; gpt-6-luna 2.7 s; mimo flash
# 0.56 s but starts on half sentences ("Open notes.").
OPENROUTER_INTENT = "anthropic/claude-haiku-5.5"
PARTIAL_EVERY_S = 0.5  # fallback when cfg.partial_every_s isn't used
MIN_WORDS = 2  # "Open Notepad" can already start
MUTED_AFTER_S = 2.5  # only digital silence this long: the microphone is muted or off
MIC_OFF = "Your microphone isn't picking up any sound. Check it isn't muted (a mute key, or Settings → System → Sound → Input)."


def voice_setup(cfg: Config) -> tuple[str, str | None]:
    """(speech-to-text spec, decider spec) that work with the keys this user has."""
    from ..audio import local_stt

    vendor, model = split_spec(cfg.provider)
    stt_vendor = split_spec(cfg.stt)[0]
    if local_stt.available():
        stt = f"local:{local_stt.MODEL}"  # on this computer: fastest, private, no key
    elif stt_vendor != "fake" and cfg.api_key(stt_vendor) and stt_vendor in {"openai", "gemini", "groq", "openrouter"}:
        stt = cfg.stt  # the user picked one and has its key
    elif cfg.api_key("openrouter"):
        stt = f"openrouter:{OPENROUTER_STT[0]}"
    elif cfg.api_key("openai"):
        stt = "openai:gpt-4o-mini-transcribe"
    elif cfg.api_key("gemini"):
        stt = "gemini:gemini-3.5-flash-lite"
    else:
        raise ValueError('Install voice: pip install "skyhand[voice]"')
    decider_vendor = split_spec(cfg.decider)[0]
    if vendor == "openrouter" and cfg.api_key("openrouter"):
        return stt, f"structured:openrouter:{OPENROUTER_INTENT}"
    if decider_vendor not in {"local", ""} and cfg.api_key("openai" if decider_vendor == "openai" else decider_vendor):
        decider = cfg.decider
    elif vendor in {"openrouter", "gemini", "openai", "anthropic"} and cfg.api_key(vendor):
        decider = f"structured:{cfg.provider}"
    elif vendor in PLAN_VENDORS:
        decider = f"structured:{cfg.provider}"  # the linked plan judges too
    else:
        decider = None  # every utterance counts as a request; no early start
    return stt, decider


def task_decider_spec(cfg: Config) -> str:
    """The judge for a task ("is it done?", "is this step risky?") with the keys this user has.
    "local" only guesses (it says 0.5 to everything), so a real model is used whenever there is a key."""
    from ..cli import _vendor_has_key

    vendor = split_spec(cfg.decider)[0]
    if vendor not in {"local", ""} and _vendor_has_key(cfg, cfg.decider):
        return cfg.decider
    if cfg.api_key("openrouter"):
        return f"structured:openrouter:{OPENROUTER_INTENT}"
    pv = split_spec(cfg.provider)[0]
    if pv in {"gemini", "openai", "anthropic"} and cfg.api_key(pv):
        return f"structured:{cfg.provider}"
    if pv in PLAN_VENDORS:
        return f"structured:{cfg.provider}"  # a linked plan: same program, same sign-in
    return "local"


PLAN_VENDORS = {"claude-plan", "chatgpt-plan"}


def plain_error(exc: BaseException) -> str:
    """What the pill says when listening can't start: words for people, never a library's error text."""
    msg = str(exc)
    if any(k in msg for k in ("PortAudio", "RawInputStream", "InputStream", "MME error", "WASAPI", "PaErrorCode")):
        from ..audio.sources import MIC_UNAVAILABLE

        return MIC_UNAVAILABLE
    return msg


class Recording:
    """Reads an audio source in the background from `start()` on, so nothing
    said before the recognizer is ready is lost. Keeps at most ~30 s."""

    MAX_CHUNKS = 1500  # 20 ms chunks

    def __init__(self, source):
        self.source = source
        self.q: asyncio.Queue = asyncio.Queue()
        self.task: asyncio.Task | None = None

    def start(self) -> None:
        if self.task is None:
            self.task = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        try:
            async for item in self.source:
                if self.q.qsize() >= self.MAX_CHUNKS:
                    self.q.get_nowait()  # the oldest goes first
                self.q.put_nowait(item)
            self.q.put_nowait(None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # a missing microphone: reported where the audio is read
            self.q.put_nowait(exc)

    async def chunks(self):
        self.start()
        while True:
            item = await self.q.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item

    async def stop(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.q.put_nowait(None)  # a reader waiting for audio ends instead of waiting forever


def level(pcm: bytes) -> float:
    """Loudness 0..1 for the on-screen meter."""
    a = array.array("h", pcm)
    if not a:
        return 0.0
    rms = math.sqrt(sum(x * x for x in a[::4]) / max(1, len(a[::4])))
    db = 20 * math.log10(max(rms, 1) / 32768)
    return max(0.0, min(1.0, (db + 55) / 45))


class VoiceSession:
    """One listening session. `on_change(state)` gets {listening, level, text, final, error}."""

    def __init__(self, cfg: Config, on_change: Callable[[dict], None],
                 on_intent: Callable[[str], None], on_final: Callable[[str], None], chunks=None,
                 on_partial: Callable[[str], None] | None = None, muted: Callable[[], bool] | None = None,
                 wake: bool = False, direct: bool = True, context: Callable[[], str] | None = None,
                 quick_end: Callable[[str], bool] | None = None):
        from ..audio.wake import WakeGate

        # wake: also listen for "Hey Sky" in the background. direct: everything said is a request
        # (Skyhand was opened or the talk key pressed); otherwise only words after "Hey Sky" are.
        self.wake = wake
        self.gate = WakeGate(direct=direct or not wake, on_wake=self._woke) if wake else None
        self.muted = muted  # () -> True while Skyhand speaks: the mic hears silence then
        self.context = context  # () -> what Skyhand is doing now ("" when idle)
        self.quick_end = quick_end  # (words) -> already a whole instant command: stop listening sooner
        self.cfg = cfg
        self.on_change = on_change
        self.on_intent = on_intent
        self.on_final = on_final
        self.chunks = chunks  # an async iterator of (pcm, rate); the microphone when None
        self.on_partial_text = on_partial
        self.state = {"listening": False, "preparing": False, "level": 0.0, "text": "", "final": False, "error": "",
                      "hint": "", "stt": "", "waiting": self._waiting()}
        self.task: asyncio.Task | None = None
        self._last_push = 0.0

    def _waiting(self) -> bool:
        """Listening for "Hey Sky" only: nothing heard is shown or used."""
        g = self.gate
        if g is None or g.direct:
            return False
        return not (g._awake or g.clock() < g.follow_until)

    def _woke(self) -> None:
        self._push(waiting=False, text="", final=False)

    def set_direct(self, direct: bool) -> None:
        """direct: take everything said as a request; otherwise wait for "Hey Sky"."""
        if self.gate is not None:
            self.gate.direct = direct
        self._push(waiting=self._waiting(), text="" if not direct else self.state["text"])

    def _push(self, **changes) -> None:
        self.state.update(changes)
        self.on_change(dict(self.state))

    def start(self) -> None:
        if self.task and not self.task.done():
            return
        self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self._push(listening=False, level=0.0)

    @property
    def active(self) -> bool:
        return bool(self.task and not self.task.done())

    def clear_transcript(self) -> None:
        """After a request is handled: show Listening again, keep the microphone on."""
        if self.active:
            self._push(text="", final=False, hint="")

    async def _get_model(self) -> None:
        """The first time: download the on-device speech model, showing progress."""
        from ..audio import local_stt

        from ..audio.vad import ensure_silero

        try:
            await ensure_silero(self.cfg.data_dir)  # 2 MB, once: hears soft speech, not typing or fans
        except Exception:
            pass  # loudness alone still works
        if local_stt.installed(self.cfg.data_dir):
            return
        self._push(listening=False, preparing=True, text=f"Getting voice ready… 0 of {local_stt.MODEL_MB} MB")

        def progress(done: int, total: int) -> None:
            now = time.monotonic()
            if now - self._last_push > 0.25:
                self._last_push = now
                self._push(text=f"Getting voice ready… {done / 1e6:.0f} of {total / 1e6:.0f} MB")

        try:
            await local_stt.ensure_model(self.cfg.data_dir, progress)
        except Exception as exc:
            raise ValueError(f"Couldn't download the voice model ({str(exc)[:80]}). Check your connection and try again.") from exc
        finally:
            self._push(preparing=False, text="")

    async def _run(self) -> None:
        from ..audio import VoicePipeline, make_stt, mic_chunks
        from ..decide import get_decider

        source = self.chunks
        if source is None:
            # SKYHAND_VOICE_FILE plays a WAV in place of the microphone (like --voice-file), for tests and demos.
            from ..audio import wav_chunks

            demo = os.environ.get("SKYHAND_VOICE_FILE")
            source = wav_chunks(demo, realtime=True) if demo else mic_chunks()
        recording = Recording(source)
        try:
            stt_spec, decider_spec = voice_setup(self.cfg)
            if self.gate is not None and not stt_spec.startswith("local:"):
                # Listening for "Hey Sky" in the background is only done on this computer.
                if not self.gate.direct:
                    raise ValueError("“Hey Sky” needs the on-device voice model.")
                self.gate = None
            if stt_spec.startswith("local:"):
                await self._get_model()
            # Record from now on: what you say while the speech model loads (a few
            # seconds on the first press) is kept and heard as soon as it is ready.
            recording.start()
            self._push(listening=True, text="", final=False, error="", hint="")
            stt = await asyncio.to_thread(make_stt, stt_spec, self.cfg)
            decider = get_decider(decider_spec, self.cfg) if decider_spec else None
        except Exception as exc:
            await recording.stop()
            self._push(listening=False, error=plain_error(exc)[:200])
            return

        async def on_partial(text: str) -> None:
            self._push(text=text, final=False)
            if self.on_partial_text:
                self.on_partial_text(text)

        async def on_intent(text: str) -> None:
            self._push(text=text, final=False)
            self.on_intent(text)

        async def on_final(text: str) -> None:
            self._push(text=text, final=True)
            self.on_final(text)

        partial_s = getattr(self.cfg, "partial_every_s", None) or PARTIAL_EVERY_S
        pipe = VoicePipeline(stt, decider, partial_every_s=partial_s, act_threshold=0.65, min_words_for_intent=MIN_WORDS,
                             on_intent=on_intent, on_final=on_final, on_partial=on_partial, gate=self.gate,
                             context=self.context, quick_end=self.quick_end, quick_end_ms=120,
                             data_dir=str(self.cfg.data_dir))
        # Open the connections now, so the first words you say don't wait for a handshake.
        from ..providers._http import prewarm

        for url in {getattr(stt, "base_url", ""), self.cfg.base_url(split_spec(self.cfg.provider)[0])}:
            if url:
                asyncio.create_task(prewarm(url))

        async def metered():
            silent_s, heard = 0.0, False  # audio time, not wall time: buffered audio arrives in a burst
            async for pcm, rate in recording.chunks():
                now = time.monotonic()
                if self.muted is not None and self.muted():
                    pcm = bytes(len(pcm))  # Skyhand is speaking: never hear itself as a request
                    heard = True
                if not heard:
                    if max(map(abs, array.array("h", pcm[: len(pcm) // 2 * 2])), default=0) > 8:
                        heard = True  # real sound, even quiet room noise
                        if self.state["hint"]:
                            self._push(hint="")
                    else:
                        silent_s += len(pcm) / 2 / rate
                        if silent_s > MUTED_AFTER_S and not self.state["hint"]:
                            self._push(hint=MIC_OFF)
                waiting = self._waiting()
                if waiting != self.state["waiting"]:
                    self._push(waiting=waiting, text="" if waiting else self.state["text"], level=0.0)
                if not waiting and now - self._last_push > 0.08:  # ~12 updates a second is plenty for a meter
                    self._last_push = now
                    self._push(level=round(level(pcm), 3))
                yield pcm, rate

        self._push(listening=True, text="", final=False, error="", hint="", stt=stt.name, waiting=self._waiting())
        try:
            await pipe.run(metered())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            msg = str(exc)
            if "sounddevice" in msg or "voice extra" in msg:
                msg = 'Install voice: pip install "skyhand[voice]"'
            elif "PortAudio" in msg or "device" in msg.lower() or "Stream" in msg or "MME" in msg or "WASAPI" in msg:
                from ..audio.sources import MIC_UNAVAILABLE

                msg = MIC_UNAVAILABLE
            self._push(error=msg[:200])
        finally:
            await recording.stop()
            self._push(listening=False, level=0.0)
