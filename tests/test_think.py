"""The thinking half: a board turned into a chess position, the engine's move, and the act line that plays it."""
import asyncio

import pytest

from skyhand.solvers import chess as think
from skyhand.live.agent import PLAY_BEST


def start_cells():
    back = ["rook", "knight", "bishop", "queen", "king", "bishop", "knight", "rook"]
    cells = {}
    for i, f in enumerate("abcdefgh"):
        cells[f"{f}1"], cells[f"{f}2"] = f"white {back[i]}", "white pawn"
        cells[f"{f}8"], cells[f"{f}7"] = f"black {back[i]}", "black pawn"
        for r in range(3, 7):
            cells[f"{f}{r}"] = "empty"
    return cells


def test_the_start_position_is_read_as_chess():
    c = start_cells()
    assert think.fits(c)
    assert think.fen(c, "w") == "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    assert think.piece_of("♞") == "n" and think.piece_of("white queen") == "Q" and think.piece_of("empty") == ""


def test_play_best_lines():
    assert PLAY_BEST.match("play best until over").group(1)
    assert PLAY_BEST.match("play best") and not PLAY_BEST.match("play best video")


@pytest.mark.skipif(not think.engine_path().exists(), reason="the chess engine isn't downloaded on this computer")
def test_the_engine_takes_a_free_queen():
    c = start_cells()
    c.update({"e2": "empty", "e4": "white pawn", "d7": "empty", "d5": "black queen", "d8": "empty"})
    assert asyncio.run(think.move(c, "w")) == "e4d5"


def test_a_thinker_that_hangs_gives_up(monkeypatch):
    """A call that never answers held a request for minutes: it ends, and the live model decides itself."""
    from skyhand import providers
    from skyhand.live import think as thinker
    from skyhand.live.agent import LiveAgent

    class Hangs:
        async def stream(self, messages, **kw):
            await asyncio.sleep(60)
            yield "too late"

    monkeypatch.setattr(providers, "get_provider", lambda *a, **k: Hangs())
    monkeypatch.setattr(thinker, "THINK_MAX_S", 0.05)
    a = LiveAgent.__new__(LiveAgent)
    a.s, a.request, a.user_text = None, "pick one", ""

    async def nothing(**kw):
        return []

    async def text(**kw):
        return {"ok": True, "text": ""}

    a._read_elements, a.tool_read = nothing, text
    got = asyncio.run(asyncio.wait_for(a.tool_think("which one?"), 5))
    assert not got["ok"] and "decide yourself" in got["error"] and "no answer" in got["error"]
