"""A board of squares named by their place ("e2 white pawn", "c3 empty", "B7 X"): what is where, read from the
page's own names, so a game is played from the position as it is, and a move that didn't happen is known."""
from __future__ import annotations

import re

COORD = re.compile(r"^\s*([a-z])\s?(\d{1,2})\b[\s,:;-]*(.*?)\s*$", re.I)
EMPTY = {"", "empty", "blank", "none", "free"}
CELL_REF = re.compile(r'@"\s*([a-z])\s?(\d{1,2})\b', re.I)


def read_board(els: list[dict]) -> dict[str, str] | None:
    """{"e2": "white pawn", "e4": "empty", ...} when the screen holds such a board (16 squares or more, some of them
    holding something that repeats, like pieces); else None."""
    cells: dict[str, str] = {}
    for e in els:
        name = str(e.get("title") or e.get("label") or "")
        m = COORD.match(name)
        if m and 0 < e.get("w", 0) < 240 and 0 < e.get("h", 0) < 240:
            what = m.group(3).strip()
            cells[m.group(1).lower() + m.group(2)] = "empty" if what.lower() in EMPTY else what
    held = [v for v in cells.values() if v != "empty"]
    if len(cells) < 16 or not held or len(set(held)) == len(held):
        return None
    return cells


def read_board_at(els: list[dict]) -> tuple[dict[str, str], dict[str, tuple[int, int]]] | None:
    """The board and the middle of each square on screen."""
    cells = read_board(els)
    if cells is None:
        return None
    pos: dict[str, tuple[int, int]] = {}
    for e in els:
        m = COORD.match(str(e.get("title") or e.get("label") or ""))
        if m and 0 < e.get("w", 0) < 240 and 0 < e.get("h", 0) < 240:
            pos[m.group(1).lower() + m.group(2)] = (round(e["x"] + e["w"] / 2), round(e["y"] + e["h"] / 2))
    return cells, pos


def render(cells: dict[str, str]) -> str:
    """What stands where, grouped by what it is: "white pawn: a2 b2 ...; black king: e8"."""
    by: dict[str, list[str]] = {}
    for sq, what in sorted(cells.items(), key=lambda kv: (kv[0][0], int(kv[0][1:]))):
        if what != "empty":
            by.setdefault(what, []).append(sq)
    return "; ".join(f"{what}: {' '.join(sqs)}" for what, sqs in sorted(by.items()))


def cells_of(lines: list[str]) -> list[str]:
    return [m.group(1).lower() + m.group(2) for l in lines if (m := CELL_REF.search(str(l)))]


def side_squares(a: str, b: str) -> set[str]:
    """Squares a move may change besides its own two: the rook of a two-file king move, and the square beside a pawn
    taken in passing (any diagonal step's neighbours on the start rank)."""
    fa, fb, ra, rb = a[0], b[0], a[1:], b[1:]
    out: set[str] = set()
    if ra == rb and abs(ord(fa) - ord(fb)) == 2:
        out |= {f"{f}{ra}" for f in "abcdefgh"}
    if ra != rb and abs(ord(fa) - ord(fb)) == 1:
        out.add(f"{fb}{ra}")
    return out


def changed(before: dict[str, str], after: dict[str, str], cells: list[str]) -> bool:
    return any(before.get(c) != after.get(c) for c in cells)
