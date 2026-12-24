"""Sky's spoken voice on this computer: Supertonic 3, a small natural-sounding speech model (MIT code, OpenRAIL-M
weights) run by sherpa-onnx, the same library that hears you. Downloaded once (~130 MB) into the models folder,
beside its licence; nothing leaves the PC.

Measured 2026-12 on a laptop i5-13420H, busy: a short phrase is ready in ~0.55 s and audio is made ~3x faster than it
plays. Kokoro (7 s for 2 s of speech) and Pocket (needs a sample voice) were slower or less clear-cut.

A reply is cut into phrases: the first plays while the next is made, so speech starts after the first phrase,
not the whole reply. If this computer makes speech slower than it plays, `too_slow` turns on and the caller
goes back to the system voice.
"""
from __future__ import annotations

import array
import os
import queue
import re
import threading
import time
from pathlib import Path

MODEL = "sherpa-onnx-supertonic-3-tts-int8-2026-05-11"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{MODEL}.tar.bz2"
MODEL_MB = 129
FILES = ("duration_predictor.int8.onnx", "text_encoder.int8.onnx", "vector_estimator.int8.onnx", "vocoder.int8.onnx",
         "tts.json", "unicode_indexer.bin", "voice.bin")
VOICES = {"female": 0, "male": 5}  # 0-4 are the female voices, 5-9 the male ones (measured by pitch)
SPEED = 1.08  # a touch brisker than the model's default: an assistant, not an audiobook
FIRST_CHARS = 48  # a long first sentence is split at its first pause, so speech starts sooner


def model_path(data_dir: str | os.PathLike) -> Path:
    from .local_stt import models_dir

    return models_dir(data_dir) / MODEL


def installed(data_dir: str | os.PathLike) -> bool:
    p = model_path(data_dir)
    return all((p / f).is_file() for f in FILES)


async def ensure_model(data_dir: str | os.PathLike, progress=None) -> Path:
    from . import local_stt

    return await local_stt.ensure_model(data_dir, progress, url=MODEL_URL, name=MODEL, size_mb=MODEL_MB, check=installed)


def phrases(text: str) -> list[str]:
    """Sentences, long ones split at their pauses: each phrase is made while the one before plays, so short
    phrases keep the speech flowing and the first words come sooner."""
    out: list[str] = []
    for sent in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
        sent = sent.strip()
        while len(sent) > FIRST_CHARS:
            m = re.search(r"[,;:]\s", sent[12:])
            if not m:
                break
            cut = 12 + m.end()
            out.append(sent[:cut].strip())
            sent = sent[cut:].strip()
        if sent:
            out.append(sent)
    return out


def pcm16(samples, cut: float = 0.012) -> bytes:
    """Float samples to 16-bit PCM, without the silence at either end."""
    n = len(samples)
    a, b = 0, n
    while a < n and abs(samples[a]) < cut:
        a += 1
    while b > a and abs(samples[b - 1]) < cut:
        b -= 1
    out = array.array("h", (int(max(-1.0, min(1.0, v)) * 32767) for v in samples[max(0, a - 400):min(n, b + 2400)]))
    return out.tobytes()


class NeuralVoice:
    """Speaks phrases with the model; `on_done()` is called once per say() when its audio has finished (or was cut)."""

    def __init__(self, data_dir: str | os.PathLike, voice: str = "female", on_done=None) -> None:
        self.path = model_path(data_dir)
        self.sid = VOICES.get(voice, 0)
        self.on_done = on_done or (lambda: None)
        self.too_slow = False
        self._tts = None
        self._gen = 0  # bumped by stop(): phrases of an older reply are dropped
        self._jobs: queue.Queue = queue.Queue()
        self._audio: queue.Queue = queue.Queue()
        self._slow = 0
        self._stream = None
        self._lock = threading.Lock()
        threading.Thread(target=self._make, daemon=True, name="sky-voice-make").start()
        threading.Thread(target=self._play, daemon=True, name="sky-voice-play").start()

    def load(self):
        with self._lock:
            if self._tts is None:
                import sherpa_onnx as so

                p = self.path
                m = so.OfflineTtsModelConfig(num_threads=2, provider="cpu")  # 2 threads measured fastest here
                m.supertonic = so.OfflineTtsSupertonicModelConfig(
                    duration_predictor=str(p / FILES[0]), text_encoder=str(p / FILES[1]), vector_estimator=str(p / FILES[2]),
                    vocoder=str(p / FILES[3]), tts_json=str(p / FILES[4]), unicode_indexer=str(p / FILES[5]), voice_style=str(p / FILES[6]))
                tts = so.OfflineTts(so.OfflineTtsConfig(model=m))
                tts.generate("Ready.", sid=self.sid, speed=SPEED)  # the first run sets the model up; not on a reply
                self._tts = tts
            return self._tts

    def say(self, text: str) -> None:
        self._jobs.put((self._gen, phrases(text)))

    def stop(self) -> None:
        self._gen += 1
        s = self._stream
        if s is not None:
            try:
                s.abort()
            except Exception:
                pass

    def _make(self) -> None:
        while True:
            gen, parts = self._jobs.get()
            if gen != self._gen:
                self._audio.put((gen, None, 0))  # still one "done" per reply
                continue
            try:
                tts = self.load()
            except Exception:
                self.too_slow = True
                self._audio.put((gen, None, 0))
                continue
            for part in parts:
                if gen != self._gen:
                    break
                t0 = time.perf_counter()
                a = tts.generate(part, sid=self.sid, speed=SPEED)
                took = time.perf_counter() - t0
                secs = len(a.samples) / max(1, a.sample_rate)
                if took > secs * 0.9:  # slower than it plays: the speech would stutter
                    self._slow += 1
                    self.too_slow = self._slow >= 2
                self._audio.put((gen, pcm16(a.samples), a.sample_rate))
            self._audio.put((gen, None, 0))

    def _play(self) -> None:
        import sounddevice as sd

        rate = 0
        while True:
            gen, pcm, r = self._audio.get()
            if pcm is None:
                if self._stream is not None:
                    try:
                        self._stream.stop()
                    except Exception:
                        pass
                if gen == self._gen:  # a reply cut short was already counted as over by stop()
                    self.on_done()
                continue
            if gen != self._gen:
                continue
            try:
                if self._stream is None or r != rate or not self._stream.active:
                    if self._stream is not None:
                        self._stream.close()
                    self._stream = sd.RawOutputStream(samplerate=r, channels=1, dtype="int16", latency="low")
                    self._stream.start()
                    rate = r
                self._stream.write(pcm)
            except Exception:
                try:
                    self._stream and self._stream.close()
                except Exception:
                    pass
                self._stream = None
