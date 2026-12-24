"""Solvers: proven programs for well-known rule systems, used where one fits the board on screen (they beat any model
at speed and strength). Each module has fits(cells), side_of(cells, pos) and async move(cells, side, data_dir) giving
"<from><to>" (or None when the game is over). The live code knows only this list, never a game by name."""
from __future__ import annotations

from . import chess

SOLVERS = [chess]


def for_board(cells: dict[str, str]):
    return next((s for s in SOLVERS if s.fits(cells)), None)
