"""Audio sources yielding mono PCM16 chunks: WAV files (real-time paced or
fast) and the live microphone (optional `voice` extra)."""
from __future__ import annotations

import array
import asyncio
import wave
from pathlib import Path
from typing import AsyncIterator

CHUNK_MS = 30


def read_wav(path: str | Path) -> tuple[bytes, int]:
    """Return (mono PCM16LE bytes, sample_rate)."""
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("only 16-bit PCM WAV is supported")
        rate = w.getframerate()
        ch = w.getnchannels()
        frames = w.getnframes()
        data = w.readframes(frames)
        if len(data) != frames * ch * 2:
            raise ValueError("truncated PCM WAV: audio ends before the declared frame count")
    if ch == 1:
        return data, rate
    samples = array.array("h")
    samples.frombytes(data)
    mono = array.array("h", (sum(samples[i : i + ch]) // ch for i in range(0, len(samples), ch)))
    return mono.tobytes(), rate


def write_wav(path: str | Path, pcm: bytes, rate: int) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def resample(pcm: bytes, src: int, dst: int) -> bytes:
    """Linear resampling of mono PCM16, good enough for speech."""
    if src == dst:
        return pcm
    s = array.array("h")
    s.frombytes(pcm)
    n = int(len(s) * dst / src)
    out = array.array("h", [0] * n)
    for i in range(n):
        pos = i * src / dst
        j = int(pos)
        frac = pos - j
        a = s[j] if j < len(s) else 0
        b = s[j + 1] if j + 1 < len(s) else a
        out[i] = int(a + (b - a) * frac)
    return out.tobytes()


async def wav_chunks(path: str | Path, realtime: bool = True, chunk_ms: int = CHUNK_MS) -> AsyncIterator[tuple[bytes, int]]:
    pcm, rate = read_wav(path)
    step = rate * chunk_ms // 1000 * 2
    for i in range(0, len(pcm), step):
        if realtime:
            await asyncio.sleep(chunk_ms / 1000)
        yield pcm[i : i + step], rate


async def mic_chunks(rate: int = 16000, chunk_ms: int = CHUNK_MS) -> AsyncIterator[tuple[bytes, int]]:
    """Live microphone via sounddevice (pip install 'skyhand[voice]')."""
    try:
        import sounddevice as sd
    except ImportError as exc:  # pragma: no cover - optional
        raise RuntimeError("live mic needs the voice extra: pip install 'skyhand[voice]'") from exc
    loop = asyncio.get_running_loop()
    q: asyncio.Queue[bytes] = asyncio.Queue()

    def cb(indata, frames, t, status):  # pragma: no cover - needs hardware
        loop.call_soon_threadsafe(q.put_nowait, bytes(indata))

    stream, native = open_mic(sd, rate, chunk_ms, cb)
    with stream:
        while True:
            pcm = await q.get()
            yield (resample(pcm, native, rate) if native != rate else pcm), rate


MIC_UNAVAILABLE = "Can't open the microphone. Is it plugged in and allowed?"  # (Settings > Privacy > Microphone)


def open_mic(sd, rate: int, chunk_ms: int, cb):
    """(an open-ready input stream, the rate it records at). Tries, in order: the default microphone at the
    speech rate; the same after PortAudio looks for devices again (a headset plugged in or out); the default
    microphone at its own rate (converted after); every other microphone at its own rate. One that is busy,
    gone or refuses the rate doesn't end listening while another works."""
    def make(device, r):
        return sd.RawInputStream(samplerate=r, channels=1, dtype="int16", blocksize=r * chunk_ms // 1000,
                                 callback=cb, device=device)

    def native(device) -> int:
        try:
            return int(sd.query_devices(device, "input")["default_samplerate"]) or rate
        except Exception:
            return rate

    tries = [lambda: (make(None, rate), rate)]
    tries.append(lambda: (_reopen(sd), make(None, rate), rate)[1:])
    tries.append(lambda: (make(None, native(None)), native(None)))
    try:
        others = [i for i, d in enumerate(sd.query_devices()) if d.get("max_input_channels", 0) > 0]
    except Exception:
        others = []
    tries += [lambda i=i: (make(i, native(i)), native(i)) for i in others]
    for attempt in tries:
        try:
            return attempt()
        except Exception:
            continue
    raise RuntimeError(MIC_UNAVAILABLE)


def _reopen(sd) -> None:
    """PortAudio lists devices once; this makes it look again."""
    try:
        sd._terminate()
        sd._initialize()
    except Exception:
        pass
