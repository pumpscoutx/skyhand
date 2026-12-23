"""Pressing without the mouse (live_press_direct, off by default): a plain click used through Windows'
accessibility when the control offers it, after the same checks; clicked as always when it doesn't."""
import asyncio
import sys

import pytest

from skyhand.act import executor as ex
from skyhand.commands import parse_line

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows accessibility")


class _Clock:
    def now(self):
        return 0.0


def _exe(monkeypatch, got):
    from skyhand.act import focus, uia_win

    posted = []
    monkeypatch.setattr(uia_win, "press_at", lambda x, y: got)
    monkeypatch.setattr(focus, "elsewhere", lambda x, y, pid: "")
    monkeypatch.setattr(focus, "clear_cover", lambda x, y, pid: "")
    e = ex.Executor(backend=None, clock=_Clock(), live=True)

    async def post(ev):
        posted.append(ev.kind)

    e._post = post
    return e, posted


def test_off_by_default():
    assert ex.Executor.press_direct is False
    from skyhand.config import Config

    assert Config().live_press_direct is False


def test_pressed_directly_when_offered(monkeypatch):
    e, posted = _exe(monkeypatch, {"ok": True, "did": "toggled", "name": "Gift wrap"})
    e.press_direct = True
    frame = type("F", (), {"width": 1000, "height": 800, "display": None, "meta": {}})()
    res = asyncio.run(e.execute(parse_line("click 100 200", width=1000, height=800), frame))
    assert res.direct == "toggled 'Gift wrap'" and not posted and res.error is None


def test_clicked_as_always_when_not(monkeypatch):
    e, posted = _exe(monkeypatch, {"ok": False, "why": "nothing there can be pressed directly"})
    e.press_direct = True
    frame = type("F", (), {"width": 1000, "height": 800, "display": None, "meta": {}})()
    res = asyncio.run(e.execute(parse_line("click 100 200", width=1000, height=800), frame))
    assert not res.direct and "mouse_down" in posted
