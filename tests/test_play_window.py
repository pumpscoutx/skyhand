"""The board's window stands behind Skyhand's own pill when a typed request starts: it comes forward, and the game goes on."""
import asyncio
import types

from skyhand import solvers
from skyhand.live.agent import LiveAgent

BOARD = {f"{f}{r}": ("white pawn" if r == 2 else "black pawn" if r == 7 else "empty") for f in "abcdefgh" for r in range(1, 9)}


def test_the_board_comes_forward_from_behind_the_pill(monkeypatch):
    cells, front, tried = dict(BOARD), [False], []

    def els():
        return [{"role": "AXButton", "title": f"{s} {w}", "x": 60 * "abcdefgh".index(s[0]), "y": 60 * (8 - int(s[1])), "w": 60, "h": 60}
                for s, w in cells.items()]

    async def live_act(lines):
        tried.append(lines)
        if not front[0]:
            return [f"{lines[0]} (error: not clicked: that spot is in “Orchard Games”, another window, not the one in front. Click)"]
        cells.update(e2="empty", e4="white pawn")
        return [f"{l} (ok)" for l in lines]

    async def move(cells, side, data_dir=None):
        return "e2e4"

    async def window(words):
        assert words == "Orchard Games"
        front[0] = True
        return "in front", ""

    async def read(**_):
        return els()

    solver = types.SimpleNamespace(NAME="made up", side_of=lambda c, p: "w", move=move)
    monkeypatch.setattr(solvers, "for_board", lambda c: solver)
    a = LiveAgent.__new__(LiveAgent)
    a.s = types.SimpleNamespace(live_act=live_act, clock=types.SimpleNamespace(now=lambda: 0.0))
    a.may_act = a.driving = True
    a.acted, a._read_elements, a._window = [], read, window
    got = asyncio.run(a._play_best(until_over=False))
    assert got["ok"] and len(tried) == 2 and a.acted == ["move e2-e4 -> (ok)"]
