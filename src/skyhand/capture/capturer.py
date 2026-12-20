"""Continuous change-gated capture loop on a background thread."""
from __future__ import annotations

import threading
import time
from typing import Callable

from PIL import Image, ImageChops

from ..clock import SessionClock
from ..types import DisplayGeometry, Frame
from .gate import ChangeGate, encode_jpeg
from .ring import FrameRing


BOOST_FPS = 10.0  # right after an action (a grab takes ~60 ms)
BOOST_S = 1.5
REST_FPS = 1.0  # nobody has asked for anything: a full-speed watch costs most of a processor core


class Capturer:
    """Grabs the chosen display at up to `fps`, keeps changed (or heartbeat)
    frames, encodes them to JPEG and pushes them into a FrameRing."""

    def __init__(
        self,
        backend,
        display: DisplayGeometry,
        clock: SessionClock,
        ring: FrameRing | None = None,
        *,
        fps: float = 4.0,
        max_edge: int = 1280,
        jpeg_quality: int = 70,
        gate: ChangeGate | None = None,
        on_frame: Callable[[Frame], None] | None = None,
    ):
        self.backend = backend
        self.display = display
        self.clock = clock
        self.ring = ring or FrameRing()
        self.fps = fps
        self.max_edge = max_edge
        self.jpeg_quality = jpeg_quality
        self.gate = gate or ChangeGate()
        self.on_frame = on_frame
        self._stop = threading.Event()
        self._wake = threading.Event()  # capture now, not at the next tick
        self._boost_until = 0.0
        self._thread: threading.Thread | None = None
        self.stats = {"grabs": 0, "kept": 0, "errors": 0, "grab_ms": 0.0, "encode_ms": 0.0}
        self.last_error: str | None = None

    _last: Image.Image | None = None  # the look before this one
    front = None  # optional: () -> (handle, title) of the window in front (act.focus.front_window)

    def capture_once(self) -> Frame | None:
        t = self.clock.now()
        try:  # before the grab: if focus changes during it, the check errs on the safe side
            front = self.front() if self.front else None
        except Exception:
            front = None
        t0 = time.monotonic()
        img: Image.Image = self.backend.grab(self.display, self.max_edge)
        t1 = time.monotonic()
        self.stats["grabs"] += 1
        self.stats["grab_ms"] = round((t1 - t0) * 1000, 1)
        if self._last is None or self._last.size != img.size or self._last.mode != img.mode \
                or ImageChops.difference(self._last, img).getbbox() is not None:
            self.ring.still_since = t0
        self.ring.looked_at, self._last = t0, img
        keep, changed, score = self.gate.check(img, t)
        if not keep:
            # The screen still matches the newest kept frame: record that so the
            # observation clock measures real staleness, not gate hold time.
            newest = self.ring.newest()
            if newest is not None:
                newest.meta["verified_t"] = t
                if front is not None and newest.meta.get("front", front)[0] != front[0]:
                    newest.meta["front"] = front  # same pixels, other window in front (rare): trust the newest
            return None
        jpeg = encode_jpeg(img, self.jpeg_quality)
        self.stats["encode_ms"] = round((time.monotonic() - t1) * 1000, 1)
        self.stats["kept"] += 1
        frame = Frame(
            jpeg=jpeg,
            width=img.width,
            height=img.height,
            t=t,
            display=self.display,
            changed=changed,
            diff=round(score, 2),
            meta={"grab_ms": self.stats["grab_ms"], "encode_ms": self.stats["encode_ms"], "backend": self.backend.name},
        )
        if front is not None:
            frame.meta["front"] = front
        self.ring.push(frame)
        if self.on_frame:
            self.on_frame(frame)
        return frame

    def boost(self, seconds: float = BOOST_S) -> None:
        """Skyhand just acted: watch closely for a moment (BOOST_FPS), starting now, so the
        reaction is seen within ~0.1 s and a screen that has gone still is known to be still."""
        self._boost_until = max(self._boost_until, time.monotonic() + seconds)
        self._wake.set()

    _resting = False

    def rest(self, on: bool) -> None:
        """Between requests the screen is looked at once a second; a request looks again at once."""
        self._resting = on
        if not on:
            self._wake.set()

    def pace(self) -> float:
        """Looks per second, right now."""
        fps = REST_FPS if self._resting else self.fps
        return max(fps, BOOST_FPS) if time.monotonic() < self._boost_until else fps

    def _run(self) -> None:
        while not self._stop.is_set():
            start = time.monotonic()
            try:
                self.capture_once()
            except Exception as exc:  # keep capturing; surface the last error
                self.stats["errors"] += 1
                self.last_error = str(exc)
            fps = self.pace()
            elapsed = time.monotonic() - start
            self._wake.wait(max(0.0, 1.0 / max(fps, 0.1) - elapsed))
            self._wake.clear()

    def start(self) -> "Capturer":
        self.ring.boost = self.boost  # the brain asks for a close look right after it acts
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="skyhand-capture", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
