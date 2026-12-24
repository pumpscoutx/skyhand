"""The extension answers for its own browser even when another browser window is in front: that answer is not used."""
import asyncio

from skyhand.act import uia_win
from skyhand.desktop.live import WindowsLiveHost


def page(monkeypatch, answer):
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setattr(uia_win, "page_viewport", lambda: ("Orchard Games", (0, 0, 900, 600)), raising=False)
    host = WindowsLiveHost.__new__(WindowsLiveHost)
    host.page_stats = {"none": 0, "used": 0}

    async def read():
        return answer

    host.page_reader = read
    return asyncio.run(host._page())


def test_only_the_window_in_front_counts(monkeypatch):
    items = [{"name": "Like"}]
    assert page(monkeypatch, {"tabTitle": "Someone's posts", "focused": True, "items": items}) is None
    assert page(monkeypatch, {"tabTitle": "Orchard Games", "focused": False, "items": items}) is None
    (title, _), got = page(monkeypatch, {"tabTitle": "Orchard Games", "focused": True, "items": items})
    assert title == "Orchard Games" and got["items"] == items
