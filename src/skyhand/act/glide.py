"""The path of Skyhand's own cursor, shared by what draws it and what clicks.

One motion, one clock: the drawing asks where the cursor is now, and the click asks how long until
it arrives, so a click never lands before the cursor does. A new target while it is still moving
carries on from the same place at the same speed, without a jerk, and it always stops exactly on
the target.
"""
from __future__ import annotations

import math
import threading
import time

SHORT_S, LONG_S, FAR_PX = 0.09, 0.22, 1100.0  # a small hop, a trip across the screen


def travel_time(dist: float) -> float:
    if dist < 1:
        return 0.0
    return SHORT_S + (LONG_S - SHORT_S) * math.sqrt(min(1.0, dist / FAR_PX))


class Glide:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self.enabled = False  # true only where a cursor is drawn: elsewhere a click waits for nothing
        self.shown = False
        self.origin = None  # where the mouse is: a cursor that isn't on screen yet starts there
        self.frm = self.to = (0.0, 0.0)
        self.vel = (0.0, 0.0)  # speed at the start of this glide, pixels a second
        self.t0 = self.dur = 0.0

    def _at(self, now: float) -> tuple[float, float, float, float]:
        if self.dur <= 0 or now >= self.t0 + self.dur:
            return (*self.to, 0.0, 0.0)
        s = max(0.0, (now - self.t0) / self.dur)
        out = []
        for a, b, v in zip(self.frm, self.to, self.vel):
            d, u = b - a, v * self.dur  # starts at speed v, ends at rest: a fifth-degree curve
            out.append((a + u * s + (10 * d - 6 * u) * s**3 + (8 * u - 15 * d) * s**4 + (6 * d - 3 * u) * s**5,
                        (u + 3 * (10 * d - 6 * u) * s**2 + 4 * (8 * u - 15 * d) * s**3
                         + 5 * (6 * d - 3 * u) * s**4) / self.dur))
        return out[0][0], out[1][0], out[0][1], out[1][1]

    def at(self, now: float | None = None) -> tuple[float, float]:
        with self._lock:
            return self._at(self._clock() if now is None else now)[:2]

    def left(self, now: float | None = None) -> float:
        """Seconds until it arrives."""
        with self._lock:
            return max(0.0, self.t0 + self.dur - (self._clock() if now is None else now))

    def aim(self, x: float, y: float) -> float:
        """Head for (x, y). Returns the seconds until it is there (0 when no cursor is drawn)."""
        if not self.enabled:
            return 0.0
        start = self.origin() if not self.shown and self.origin else None
        with self._lock:
            now = self._clock()
            if start is None:
                if math.dist(self.to, (x, y)) < 1:
                    return max(0.0, self.t0 + self.dur - now)
                px, py, vx, vy = self._at(now)
            else:
                (px, py), vx, vy = start, 0.0, 0.0
            self.shown = True
            dist = math.dist((px, py), (x, y))
            dur = travel_time(dist)
            speed, most = math.hypot(vx, vy), 2.5 * dist / dur if dur else 0.0
            if speed > most:  # faster than this would run past the target and come back
                vx, vy = vx * most / speed, vy * most / speed
            self.frm, self.to, self.vel = (px, py), (float(x), float(y)), (vx, vy)
            self.t0, self.dur = now, dur
            return dur

    def place(self, x: float, y: float) -> None:
        """Be at (x, y) now: while dragging, the cursor stays on what it drags."""
        with self._lock:
            self.frm = self.to = (float(x), float(y))
            self.vel, self.dur = (0.0, 0.0), 0.0


cursor = Glide()
