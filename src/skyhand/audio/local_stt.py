"""Speech to text on this computer, streaming: words appear while you talk.

Uses sherpa-onnx (pip install "skyhand[voice]") with a small streaming English
model that runs on the processor; no account, no key, nothing leaves the PC.

Measured 2026-12 on a laptop i5-13420H against two other on-device models
(the same 6 spoken commands):

  kroko zipformer, 57 MB     1.4% word errors, ~0.3x real time, words ~0.7 s behind
  nemo fastconformer, 103 MB 19.7% word errors
  nemotron 0.6b, 464 MB      1.4% word errors, but 2.6x real time: falls behind on a CPU

When you stop talking we push a burst of silence through the model, so its last
words come out at once (~40 ms) instead of after ~1.3 s of real silence.
"""
from __future__ import annotations

import array
import asyncio
import glob
import os
import shutil
import tarfile
import tempfile
import threading
from pathlib import Path
from typing import Callable

MODEL = "sherpa-onnx-streaming-zipformer-en-kroko-2025-08-06"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL}.tar.bz2"
MODEL_MB = 57  # download size
RATE = 16000
FLUSH_S = 1.4  # silence pushed through at the end: the model's look-ahead


def models_dir(data_dir: str | os.PathLike) -> Path:
    return Path(data_dir) / "models"


def model_path(data_dir: str | os.PathLike) -> Path:
    return models_dir(data_dir) / MODEL


def available() -> bool:
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return False
    return True


def installed(data_dir: str | os.PathLike) -> bool:
    p = model_path(data_dir)
    return all(glob.glob(str(p / pat)) for pat in ("tokens.txt", "encoder*.onnx", "decoder*.onnx", "joiner*.onnx"))


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    root = dest.resolve()
    for m in tar.getmembers():
        target = (dest / m.name).resolve()
        if not (target == root or root in target.parents) or m.issym() or m.islnk():
            raise ValueError(f"unexpected file in the speech model download: {m.name}")
    tar.extractall(dest, filter="data")


async def ensure_model(data_dir: str | os.PathLike, progress: Callable[[int, int], None] | None = None,
                       url: str = MODEL_URL, name: str = MODEL, size_mb: int = MODEL_MB,
                       check: Callable[[str | os.PathLike], bool] | None = None) -> Path:
    """Download and unpack a model once (this speech model, or another sherpa-onnx archive: `name` is the folder
    inside it, `check(data_dir)` says it is complete). `progress(done_bytes, total_bytes)`."""
    check = check or installed
    if check(data_dir):
        return models_dir(data_dir) / name
    import httpx

    root = models_dir(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".tar.bz2", dir=root)
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(30.0, read=60.0)) as c:
            async with c.stream("GET", url) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length") or size_mb * 1_000_000)
                done = 0
                with os.fdopen(fd, "wb") as f:
                    fd = -1
                    async for chunk in r.aiter_bytes(1 << 16):
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, total)
        work = Path(tempfile.mkdtemp(dir=root))
        try:
            def unpack():
                with tarfile.open(tmp, "r:bz2") as tar:
                    _safe_extract(tar, work)

            await asyncio.to_thread(unpack)
            got = work / name
            if not got.is_dir():
                raise ValueError("the model download did not contain the model")
            dest = models_dir(data_dir) / name
            if dest.exists():
                shutil.rmtree(dest)
            for extra in ("test_wavs",):  # samples we don't need
                shutil.rmtree(got / extra, ignore_errors=True)
            got.rename(dest)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    finally:
        if fd != -1:
            os.close(fd)
        Path(tmp).unlink(missing_ok=True)
    if not check(data_dir):
        raise ValueError("the model is incomplete; try again")
    return models_dir(data_dir) / name


_loaded: dict[str, "LocalStreamingSTT"] = {}
_load_lock = threading.Lock()


def load(path: str | os.PathLike) -> "LocalStreamingSTT":
    """The recognizer for `path`, loaded once per process (loading takes a few seconds)."""
    key = str(Path(path).resolve())
    with _load_lock:
        if key not in _loaded:
            _loaded[key] = LocalStreamingSTT(path)
        return _loaded[key]


def preload(data_dir: str | os.PathLike) -> bool:
    """Load the model ahead of the first "talk" press, if it is already downloaded."""
    if available() and installed(data_dir):
        load(model_path(data_dir))
        return True
    return False


def _floats(pcm: bytes) -> list[float]:
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    return [x / 32768.0 for x in a]


class LocalStreamingSTT:
    """A streaming recognizer: `start()`, `feed(pcm)` -> words so far, `finish()` -> final words.

    Calls are cheap (a 20 ms chunk decodes in a few ms) but run on one worker
    thread through the async wrappers so the event loop never waits on them.
    """

    streaming = True

    def __init__(self, path: str | os.PathLike, threads: int = 2):
        import sherpa_onnx

        p = Path(path)
        f = lambda pat: glob.glob(str(p / pat))[0]  # noqa: E731
        self.rec = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=f("tokens.txt"), encoder=f("encoder*.onnx"), decoder=f("decoder*.onnx"),
            joiner=f("joiner*.onnx"), num_threads=threads, sample_rate=RATE)
        self.name = f"local:{p.name.removeprefix('sherpa-onnx-')}"
        self.stream = None
        self._lock = threading.Lock()

    # synchronous core -------------------------------------------------
    def start_sync(self) -> None:
        with self._lock:
            self.stream = self.rec.create_stream()

    def feed_sync(self, pcm: bytes, rate: int = RATE) -> str:
        with self._lock:
            if self.stream is None:
                self.stream = self.rec.create_stream()
            self.stream.accept_waveform(rate, _floats(pcm))
            while self.rec.is_ready(self.stream):
                self.rec.decode_stream(self.stream)
            return self.rec.get_result(self.stream).strip()

    def finish_sync(self, rate: int = RATE) -> str:
        with self._lock:
            if self.stream is None:
                return ""
            self.stream.accept_waveform(rate, [0.0] * int(rate * FLUSH_S))
            self.stream.input_finished()
            while self.rec.is_ready(self.stream):
                self.rec.decode_stream(self.stream)
            text = self.rec.get_result(self.stream).strip()
            self.stream = None
            return text

    # async -----------------------------------------------------------
    async def split(self, rate: int = RATE) -> str:
        """At a pause: the words so far, finished, while listening goes on in a fresh stream at once.
        (The live stream shows the last word ~1 s late; finishing shows it now.)"""
        with self._lock:
            old, self.stream = self.stream, self.rec.create_stream()

        def finish_old() -> str:
            if old is None:
                return ""
            old.accept_waveform(rate, [0.0] * int(rate * FLUSH_S))
            old.input_finished()
            while self.rec.is_ready(old):
                self.rec.decode_stream(old)
            return self.rec.get_result(old).strip()

        return await asyncio.to_thread(finish_old)

    async def start(self) -> None:
        await asyncio.to_thread(self.start_sync)

    async def feed(self, pcm: bytes, rate: int = RATE) -> str:
        return await asyncio.to_thread(self.feed_sync, pcm, rate)

    async def finish(self, rate: int = RATE) -> str:
        return await asyncio.to_thread(self.finish_sync, rate)

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        """Whole-clip use (--voice-file and the STT protocol)."""
        def run():
            self.start_sync()
            self.feed_sync(pcm, rate)
            return self.finish_sync(rate)

        return await asyncio.to_thread(run)
