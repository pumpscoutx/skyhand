import asyncio

from skyhand.act import focus
from skyhand.act.executor import Executor
from skyhand.act.quartz import DryRunBackend
from skyhand.clock import SessionClock
from skyhand.commands import parse_line
from skyhand.types import DisplayGeometry, Frame


def frame_with_front(pid):
    f = Frame(b"", 1000, 500, 0.0, display=DisplayGeometry(1, 0, 0, 1000, 500))
    f.meta["front"] = (11, "Page - Browser", pid)
    return f


def test_a_window_on_top_of_the_click_is_moved_aside_first(monkeypatch):
    calls = []

    def clear(x, y, looked_at):
        calls.append((round(x), round(y), looked_at))
        return "minimized “Task Manager”, which was in the way (one click on the taskbar brings it back)"
    monkeypatch.setattr(focus, "clear_cover", clear)
    monkeypatch.setattr(focus, "elsewhere", lambda *a: "")
    ex = Executor(DryRunBackend(), SessionClock(), live=True)
    res = asyncio.run(ex.execute(parse_line("click 200 100", width=1000, height=500), frame_with_front(4242)))
    assert res.error is None and calls == [(200, 100, 4242)]
    assert ex.moved_aside and "Task Manager" in ex.moved_aside[0]


def test_a_window_that_cannot_be_moved_stops_the_click(monkeypatch):
    monkeypatch.setattr(focus, "clear_cover", lambda x, y, p: "“Admin tool” is in the way and Windows won't let Skyhand move it")
    backend = DryRunBackend()
    ex = Executor(backend, SessionClock(), live=True)
    res = asyncio.run(ex.execute(parse_line("click 200 100", width=1000, height=500), frame_with_front(4242)))
    assert res.error and "won't let" in res.error
    assert not any(getattr(e, "kind", "") == "mouse_down" for e in getattr(backend, "posted", []))


def test_nothing_is_checked_without_a_window_to_compare_with(monkeypatch):
    monkeypatch.setattr(focus, "clear_cover", lambda *a: (_ for _ in ()).throw(AssertionError("not called")))
    ex = Executor(DryRunBackend(), SessionClock(), live=True)
    res = asyncio.run(ex.execute(parse_line("click 200 100", width=1000, height=500), Frame(b"", 1000, 500, 0.0)))
    assert res.error is None
