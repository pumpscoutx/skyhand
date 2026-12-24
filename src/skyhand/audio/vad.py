"""When someone is speaking. EnergyVAD: loudness over an adaptive noise floor, with hangover (pure Python).
SpeechVAD: the same events, but a small neural model (Silero, MIT, 2 MB) decides what is speech: quiet speech
is heard, and typing, fans, clicks and music are not, however loud."""
from __future__ import annotations

import array
import math
from dataclasses import dataclass, field


def rms_dbfs(pcm: bytes) -> float:
    s = array.array("h")
    s.frombytes(pcm[: len(pcm) // 2 * 2])
    if not s:
        return -120.0
    acc = sum(x * x for x in s) / len(s)
    if acc <= 0:
        return -120.0
    return 20 * math.log10(math.sqrt(acc) / 32768.0)


@dataclass
class VADEvent:
    kind: str  # start | speech | end
    pcm: bytes = b""  # whole utterance so far (speech) or final (end)
    t: float = 0.0  # seconds since stream start


@dataclass
class EnergyVAD:
    rate: int = 16000
    margin_db: float = 12.0  # above the noise floor
    min_db: float = -45.0  # absolute floor for speech
    start_ms: int = 90  # speech needed to open
    hangover_ms: int = 500  # silence needed to close an utterance
    max_utterance_s: float = 20.0
    noise_db: float = -60.0
    _voiced_samples: int = 0
    _silent_samples: int = 0
    _active: bool = False
    _buf: bytearray = field(default_factory=bytearray)
    _pre: list[bytes] = field(default_factory=list)
    _total_samples: int = 0

    @property
    def _t(self) -> float:
        return self._total_samples / self.rate

    def feed(self, pcm: bytes) -> list[VADEvent]:
        # Count PCM16 samples so fractional milliseconds survive across chunks.
        samples = len(pcm) // 2
        self._total_samples += samples
        db = rms_dbfs(pcm)
        voiced = self._voiced(pcm, db)
        if not voiced and not self._active:
            self.noise_db = 0.95 * self.noise_db + 0.05 * db
        out: list[VADEvent] = []
        if not self._active:
            self._pre = (self._pre + [pcm])[-10:]
            self._voiced_samples = self._voiced_samples + samples if voiced else 0
            if self._voiced_samples * 1000 >= self.start_ms * self.rate:
                self._active = True
                self._silent_samples = 0
                self._buf = bytearray(b"".join(self._pre))
                out.append(VADEvent("start", t=self._t))
            return out
        self._buf.extend(pcm)
        self._silent_samples = 0 if voiced else self._silent_samples + samples
        out.append(VADEvent("speech", bytes(self._buf), self._t))
        if (
            self._silent_samples * 1000 >= self.hangover_ms * self.rate
            or len(self._buf) / 2 / self.rate >= self.max_utterance_s
        ):
            out.append(VADEvent("end", bytes(self._buf), self._t))
            self._active = False
            self._voiced_samples = 0
            self._buf = bytearray()
            self._pre = []
        return out

    def _voiced(self, pcm: bytes, db: float) -> bool:
        return db > max(self.min_db, self.noise_db + self.margin_db)

    @property
    def silent_ms(self) -> float:
        """Silence since the last speech in the open utterance (0 when none is open)."""
        return self._silent_samples * 1000 / self.rate if self._active else 0.0

    @property
    def pcm(self) -> bytes:
        """The open utterance so far."""
        return bytes(self._buf) if self._active else b""

    def end_now(self) -> list[VADEvent]:
        """Close the open utterance now: what was said is already complete."""
        if not self._active:
            return []
        pcm = bytes(self._buf)
        self._active = False
        self._voiced_samples = 0
        self._buf = bytearray()
        self._pre = []
        return [VADEvent("end", pcm, self._t)]

    def flush(self) -> list[VADEvent]:
        if self._active and self._buf:
            self._active = False
            pcm, self._buf = bytes(self._buf), bytearray()
            return [VADEvent("end", pcm, self._t)]
        return []


SILERO = "silero_vad_v5.onnx"
SILERO_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{SILERO}"
SPEECH_THRESHOLD = 0.4  # below the model's usual 0.5: soft and far-off speech still opens; noise stays out
WHISPER_DB = -62.0  # quieter than this is never a request, whatever the model thinks


def silero_path(data_dir) -> "Path":
    from pathlib import Path

    return Path(data_dir) / "models" / SILERO


async def ensure_silero(data_dir) -> "Path":
    """Fetch the 2 MB speech detector once."""
    import os
    import tempfile

    p = silero_path(data_dir)
    if p.is_file() and p.stat().st_size > 100_000:
        return p
    import httpx

    p.parent.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(30.0, read=60.0)) as c:
        r = await c.get(SILERO_URL)
        r.raise_for_status()
    fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".part")
    with os.fdopen(fd, "wb") as f:
        f.write(r.content)
    os.replace(tmp, p)
    return p


@dataclass
class SpeechVAD(EnergyVAD):
    """EnergyVAD's events and timing; the speech decision comes from the neural detector."""
    model_path: str = ""
    start_ms: int = 60  # the model is sure of speech sooner than loudness is
    _det: object = None
    _floats: list = field(default_factory=list)

    def __post_init__(self) -> None:
        import sherpa_onnx as so

        cfg = so.VadModelConfig(
            silero_vad=so.SileroVadModelConfig(model=self.model_path, threshold=SPEECH_THRESHOLD, min_silence_duration=0.1,
                                               min_speech_duration=0.05, window_size=512),
            sample_rate=self.rate, num_threads=1, provider="cpu")
        self._det = so.VoiceActivityDetector(cfg, buffer_size_in_seconds=30)

    def _voiced(self, pcm: bytes, db: float) -> bool:
        s = array.array("h")
        s.frombytes(pcm[: len(pcm) // 2 * 2])
        self._det.accept_waveform([x / 32768.0 for x in s])
        while not self._det.empty():  # finished segments aren't needed: only "speaking now"
            self._det.pop()
        return db > WHISPER_DB and self._det.is_speech_detected()


def make_vad(rate: int, data_dir=None) -> EnergyVAD:
    """The neural detector when its model is here (16 kHz audio), else loudness."""
    if data_dir and rate == 16000:
        p = silero_path(data_dir)
        if p.is_file():
            try:
                return SpeechVAD(rate=rate, model_path=str(p))
            except Exception:
                pass
    return EnergyVAD(rate=rate)
