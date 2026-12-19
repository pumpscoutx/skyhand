"""The cursor and the pill: smooth, exact, and never gone while a task runs."""
from __future__ import annotations

import asyncio
import math
import sys
import types

import pytest

from skyhand.act.glide import Glide
from skyhand.desktop.orb import orb_view

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows overlay")


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def glide_at(x=0.0, y=0.0):
    c = Clock()
    g = Glide(c)
    g.enabled = g.shown = True
    g.place(x, y)
    return g, c


# ------------------------------------------------------------- the motion
def test_it_stops_exactly_on_the_target_and_never_passes_it():
    g, c = glide_at()
    dur = g.aim(900, 300)
    xs = [g.at(dur * i / 200)[0] for i in range(201)]
    assert xs == sorted(xs) and max(xs) <= 900.0001
    assert g.at(dur) == (900, 300) and g.at(99) == (900, 300)
    assert 0.09 <= dur <= 0.22


def test_a_new_target_midway_carries_on_without_a_jump_in_place_or_speed():
    g, c = glide_at()
    c.t = g.aim(1000, 0) / 2
    h = 1e-5
    (x0, y0), (xb, yb) = g.at(c.t), g.at(c.t - h)
    g.aim(700, 500)
    (x1, y1), (xa, ya) = g.at(c.t), g.at(c.t + h)
    assert math.dist((x0, y0), (x1, y1)) < 1e-6
    before, after = (x0 - xb) / h, (xa - x1) / h
    assert after > 0 and after <= before * 1.01  # keeps going; only slows when it would run past the target


def test_the_same_target_again_does_not_start_over():
    g, c = glide_at()
    dur = g.aim(400, 0)
    c.t = dur * 0.75
    assert g.aim(400, 0) == pytest.approx(dur * 0.25)


def test_clicks_wait_for_nothing_where_no_cursor_is_drawn():
    assert Glide().aim(500, 500) == 0.0


def test_the_press_comes_when_the_cursor_has_arrived(monkeypatch):
    from skyhand.act import glide
    from skyhand.act.quartz import DryRunBackend
    from skyhand.clock import SessionClock
    from skyhand.commands import parse_line
    from skyhand.desktop.runner import AnnouncingExecutor
    from skyhand.types import DisplayGeometry, Frame

    g = Glide()
    g.enabled = g.shown = True
    monkeypatch.setattr(glide, "cursor", g)
    left = []

    class Backend(DryRunBackend):
        def post(self, e):
            if e.kind == "mouse_down":
                left.append((g.left(), g.at(), (round(e.x), round(e.y))))
            return super().post(e)

    frame = Frame(b"", 1280, 720, 0.0, display=DisplayGeometry(1, 0, 0, 1920, 1080, 1920, 1080))
    ex = AnnouncingExecutor(Backend(), SessionClock(), live=True, on_action=lambda ev: None)

    async def go():
        for line in ("click 600 300", "click 640 320"):
            await ex.execute(parse_line(line, width=1280, height=720), frame)

    asyncio.run(go())
    assert len(left) == 2
    for wait, (x, y), spot in left:
        assert wait <= 0.002 and math.dist((x, y), spot) < 1.5


@windows
def test_every_pixel_is_hit_exactly():
    from skyhand.act.win32 import normalize_abs

    for start, size in ((0, 1920), (0, 1080), (-1920, 4480), (0, 3840), (0, 1366)):
        for p in range(start, start + size, 1 if size < 2000 else 7):
            n = normalize_abs(p, 0, start, 0, size, 10)[0]
            assert n * size // 65536 + start == p  # Windows rounding down
            assert math.floor(n * size / 65536 + 0.499) + start == p  # and one that rounds to the nearest


# ----------------------------------------------------------- the pill stays
def test_an_open_pill_always_has_something_to_show():
    voices = [{}, {"listening": True}, {"listening": True, "waiting": True}, {"listening": False},
              {"error": "no microphone"}, {"preparing": True}]
    tasks = [None, {"id": 1, "status": "running"}, {"id": 1, "status": "done", "endedAt": 5},
             {"id": 1, "status": "error", "error": "x", "endedAt": 5}]
    for stay in (True, False):
        for v in voices:
            for t in tasks:
                snap = {"voice": v, "task": t, "pill_open": True, "prefs": {"listen_until_stop": stay}}
                assert orb_view(snap, 100.0, 5.0) is not None, snap


def _shell():
    from skyhand.desktop import win_shell as w

    return w, types.SimpleNamespace(call_app=lambda fn: None)


@windows
def test_news_sent_before_the_pill_opened_does_not_hide_it(monkeypatch):
    w, shell = _shell()
    orb = w.Orb(shell)
    monkeypatch.setattr(orb, "draw", lambda: setattr(orb, "visible", True))
    orb.open = True
    orb.update({"pill_open": False, "voice": {"listening": False}})
    assert orb.view and orb.visible and not orb.leaving


@windows
def test_a_stop_click_as_the_task_ends_does_not_close_the_pill(monkeypatch):
    w, shell = _shell()
    orb = w.Orb(shell)
    orb.open, orb.view = True, {"stop": "voice"}
    monkeypatch.setattr(orb, "hit", lambda x, y: "stop")
    orb.ended_at = w.time.monotonic()
    orb.click(0, 0)
    assert orb.open
    orb.ended_at -= 1
    orb.click(0, 0)
    assert not orb.open


@windows
def test_the_cursor_does_not_come_back_after_its_task(monkeypatch):
    w, shell = _shell()
    monkeypatch.setattr(w, "user32", types.SimpleNamespace(
        ShowWindow=lambda *a: 1, SetTimer=lambda *a: 1, KillTimer=lambda *a: 1, GetCursorPos=lambda p: 1,
        GetDpiForSystem=lambda: 96))
    monkeypatch.setattr(w.glide, "cursor", Glide())
    p = w.Pointer(shell)
    monkeypatch.setattr(p, "draw", lambda now=None: None)
    step = {"kind": "action", "id": 1, "verb": "click", "gx": 50, "gy": 60, "status": "done", "label": ""}
    snap = {"task": {"id": 7, "status": "acting", "steps": [step], "live": True}}
    p.update(snap)
    assert p.visible and p.path.to == (50, 60)
    snap["task"].update(status="done", endedAt=1)
    p.update(snap)
    p.tick(w.time.monotonic() + 2)
    assert not p.visible
    p.update(snap)  # you speak: the same finished task is sent again
    assert not p.visible
    p.update({"task": {"id": 8, "status": "thinking", "steps": [], "live": True}})
    p.tick(w.time.monotonic() + 2)
    assert p.visible  # a new task never inherits the old one's fade


@windows
def test_drawing_never_gives_up_the_lock_midway():
    """Each small drawing call queueing for the lock again made one frame take 800 ms under load."""
    import ctypes

    w, _ = _shell()
    assert isinstance(w.gdiplus, ctypes.PyDLL) and not isinstance(w.gdiplus, ctypes.WinDLL)
    assert isinstance(w.gdi32, ctypes.PyDLL) and not isinstance(w.gdi32, ctypes.WinDLL)


@windows
def test_the_pill_moves_beside_a_window_that_keeps_its_place():
    w, shell = _shell()
    orb = w.Orb(shell)
    orb.s = 1.0
    area, rival = (0, 0, 1920, 1040), (848, 21, 1070, 181)
    orb.place(area, None)
    centre = orb.pos
    assert centre == (740, 6)
    orb.place(area, rival)  # once or twice: just come back on top
    assert orb.home == centre
    for _ in range(3):
        orb.place(area, rival)
    assert orb.home[0] >= 1070  # then: next to it
    orb.place(area, None)
    assert orb.home[0] >= 1070  # and it stays there, instead of going back and forth
    for _ in range(200):
        orb._slide(1 / 60)
    assert orb.pos == orb.home
    assert w.beside(area, (440, 138), (0, 0, 1920, 1080), 6) is None  # full screen: nowhere to go, stay on top


def test_another_apps_window_is_never_made_always_on_top(monkeypatch):
    import sys

    if sys.platform != "win32":
        return
    from skyhand.desktop import win_shell as w

    calls = []

    class User32:
        owner = 4242

        def __getattr__(self, name):
            return lambda *a: 0

        def GetWindowThreadProcessId(self, h, p):
            if p is not None:
                p._obj.value = self.owner
            return 1

        def SetWindowPos(self, *a):
            calls.append(a[1])
            return 1

    fake = User32()
    monkeypatch.setattr(w, "user32", fake)
    w.Shell._focus(None, 77)
    assert calls == []  # the app you were in
    fake.owner = w.os.getpid()
    w.Shell._focus(None, 77)
    assert calls == [-1, -2]  # Skyhand's own window: on top, then back to normal
