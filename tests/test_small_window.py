"""A small window over a big one of the same app: only the one in front is read, and it is enlarged when a board in it
is cut off."""
import asyncio
import sys
import types

import pytest

from skyhand.live.agent import LiveAgent

SMALL, BIG, DIALOG = 11, 22, 33


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own windows")
@pytest.mark.parametrize("refuses", [False, True])
def test_a_window_of_its_own_is_enlarged_and_a_dialog_is_not(monkeypatch, refuses):
    from skyhand.act import uia_win

    zoomed, front = set(), [SMALL]

    def number(h):
        return getattr(h, "value", h)

    class User32:
        class GetWindow:
            def __call__(self, h, what):
                return BIG if number(h) == DIALOG else None

        GetWindow = GetWindow()

        def GetForegroundWindow(self):
            return front[0]

        def GetWindowLongW(self, h, what):
            return uia_win.WS_MAXIMIZEBOX

        def IsZoomed(self, h):
            return number(h) in zoomed

        def ShowWindowAsync(self, h, how):
            if not refuses:
                zoomed.add(number(h))

        def PostMessageW(self, h, *what):
            zoomed.add(number(h))

    r = uia_win._Reader.__new__(uia_win._Reader)
    r.user32 = User32()
    monkeypatch.setattr(r, "_pid", lambda h: 1, raising=False)
    monkeypatch.setattr(r, "_class", lambda h: "", raising=False)
    assert r._targets(SMALL) == [SMALL]  # (not the page behind it)
    assert r.enlarge() and zoomed == {SMALL}
    assert not r.enlarge()  # (it is already)
    assert not r._stands_alone(DIALOG)


def test_a_board_that_is_cut_off_is_looked_for_again_in_a_bigger_window():
    grown, looks = [], []

    async def enlarge():
        grown.append(True)
        return len(grown) == 1

    async def seen(until_over):
        looks.append(bool(grown))
        return {"ok": True, "done": ["played"]} if grown else None

    async def read(**_):
        return []

    a = LiveAgent.__new__(LiveAgent)
    a.s = types.SimpleNamespace(enlarge_window=enlarge)
    a._read_elements, a._play_seen = read, seen
    assert asyncio.run(a._play_best(until_over=True))["ok"] and looks == [False, True]


@pytest.mark.parametrize("name, refused", [("Maximise", False), ("Restore", False), ("Bookmark this tab", True)])
def test_the_window_buttons_may_be_used_for_a_request_about_the_page(name, refused):
    els = [{"role": "AXTextField", "title": "Address and search bar", "x": 100, "y": 50, "w": 600, "h": 30},
           {"role": "document", "title": "Orchard", "x": 0, "y": 100, "w": 900, "h": 500}]

    async def read(**_):
        return els

    a = LiveAgent.__new__(LiveAgent)
    a.request, a.user_text, a._read_elements = "play this game", "", read
    f = types.SimpleNamespace(x=800, y=20, label=f"AXButton '{name}'")
    assert bool(asyncio.run(a._browsers_bar(f))) == refused
