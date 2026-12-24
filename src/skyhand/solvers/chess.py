"""Chess: the position read off a board of named squares, the move from Stockfish, a separate program downloaded once
to ~/.skyhand/engines (never linked into Skyhand; its licence file is kept beside it)."""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import threading
import zipfile
from pathlib import Path

ENGINE_URL = "https://github.com/official-stockfish/Stockfish/releases/download/sf_19/stockfish-windows-x86-64-universal.zip"
MOVE_MS = 120  # how long the engine looks at each position: strong play, far quicker than a click round trip
NAME = "chess"

PIECE = {"king": "k", "queen": "q", "rook": "r", "bishop": "b", "knight": "n", "pawn": "p"}
GLYPH = dict(zip("♔♕♖♗♘♙♚♛♜♝♞♟", "KQRBNPkqrbnp"))


def piece_of(what: str) -> str:
    """'white knight' -> 'N', 'black pawn' -> 'p', '♞' -> 'n', else ''."""
    w = what.strip().lower()
    for g, p in GLYPH.items():
        if g in what:
            return p
    kind = next((PIECE[k] for k in PIECE if re.search(rf"\b{k}s?\b", w)), "")
    if not kind:
        return ""
    if re.search(r"\b(?:white|light)\b", w):
        return kind.upper()
    if re.search(r"\b(?:black|dark)\b", w):
        return kind
    return ""


def fits(cells: dict[str, str]) -> bool:
    files = {sq[0] for sq in cells}
    pieces = [piece_of(v) for v in cells.values() if v != "empty"]
    return files <= set("abcdefgh") and all(1 <= int(sq[1:]) <= 8 for sq in cells) \
        and "K" in pieces and "k" in pieces and all(pieces)


def fen(cells: dict[str, str], to_move: str) -> str:
    rows = []
    for rank in range(8, 0, -1):
        row, gap = "", 0
        for f in "abcdefgh":
            p = piece_of(cells.get(f"{f}{rank}", "empty"))
            if p:
                row += (str(gap) if gap else "") + p
                gap = 0
            else:
                gap += 1
        rows.append(row + (str(gap) if gap else ""))
    rights = ""  # castling only where king and rook still stand at home (an engine move it can't make is refused)
    for side, k, r_h, r_a, rank in (("w", "K", "h1", "a1", "1"), ("b", "k", "h8", "a8", "8")):
        own = (lambda s: piece_of(cells.get(s, "")))
        if own(f"e{rank}") == k:
            rook = "R" if side == "w" else "r"
            rights += ("K" if side == "w" else "k") if own(r_h) == rook else ""
            rights += ("Q" if side == "w" else "q") if own(r_a) == rook else ""
    return f"{'/'.join(rows)} {to_move} {rights or '-'} - 0 1"


class Engine:
    """A UCI chess engine kept running: position in, best move out."""

    def __init__(self, exe: Path):
        self.proc = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.lock = threading.Lock()
        self._send("uci")
        self._until("uciok")
        self._send("isready")
        self._until("readyok")

    def _send(self, line: str) -> None:
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def _until(self, word: str) -> str:
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("the chess engine stopped")
            if line.startswith(word):
                return line.strip()

    def best(self, position: str, ms: int = MOVE_MS) -> str | None:
        """'e2e4' (or 'e7e8q'), or None when the side to move has no move (the game is over)."""
        with self.lock:
            self._send(f"position fen {position}")
            self._send(f"go movetime {ms}")
            move = self._until("bestmove").split()[1]
        return None if move in ("(none)", "0000") else move

    def best_after(self, played: list[str], ms: int = MOVE_MS) -> str | None:
        with self.lock:  # (the whole game is given, so it doesn't walk into a draw by repeating)
            self._send("position startpos" + (" moves " + " ".join(played) if played else ""))
            self._send(f"go movetime {ms}")
            move = self._until("bestmove").split()[1]
        return None if move in ("(none)", "0000") else move

    def allowed(self, played: list[str]) -> list[str]:
        with self.lock:
            self._send("position startpos" + (" moves " + " ".join(played) if played else ""))
            self._send("go perft 1")
            out = []
            while not (line := self.proc.stdout.readline()).startswith("Nodes searched"):
                if not line:
                    raise RuntimeError("the chess engine stopped")
                if m := re.match(r"([a-h][1-8][a-h][1-8][qrbn]?): \d", line):
                    out.append(m.group(1))
        return out

    def close(self) -> None:
        try:
            self._send("quit")
            self.proc.wait(2)
        except Exception:
            self.proc.kill()


_engine: Engine | None = None


def engine_path(data_dir: Path | None = None) -> Path:
    return Path(data_dir or Path.home() / ".skyhand") / "engines" / "stockfish" / "stockfish.exe"


def ensure_engine(data_dir: Path | None = None) -> Path:
    """The engine program, downloaded once (about 80 MB) the first time a chess board is played."""
    exe = engine_path(data_dir)
    if exe.exists():
        return exe
    import tempfile
    import urllib.request

    exe.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=exe.parent.parent) as tmp:
        z = Path(tmp) / "engine.zip"
        urllib.request.urlretrieve(ENGINE_URL, z)
        with zipfile.ZipFile(z) as zf:
            name = next(n for n in zf.namelist() if n.lower().endswith(".exe"))
            licence = next((n for n in zf.namelist() if n.lower().endswith("copying.txt")), None)
            exe.write_bytes(zf.read(name))
            if licence:
                (exe.parent / "Copying.txt").write_bytes(zf.read(licence))
    return exe


async def move(cells: dict[str, str], to_move: str, data_dir: Path | None = None) -> str | None:
    """The engine's move for this position: 'e2e4'."""
    global _engine

    def go():
        global _engine
        if _engine is None or _engine.proc.poll() is not None:
            _engine = Engine(ensure_engine(data_dir))
        return _engine.best(fen(cells, to_move))

    return await asyncio.to_thread(go)


def whole_move(before: dict[str, str], after: dict[str, str]) -> bool:
    """`after` is `before` with one plain move fully drawn: one piece gone from its square and standing on another.
    False when it may be half of one (a castling rook still to come, a pawn turning into a queen)."""
    diff = [sq for sq in after if after[sq] != before.get(sq)]
    if len(diff) != 2:
        return False
    a, b = diff if after[diff[0]] == "empty" else diff[::-1]
    man = before.get(a, "empty")
    return after[a] == "empty" and man != "empty" and after[b] == man \
        and not (piece_of(man) in ("K", "k") and abs(ord(a[0]) - ord(b[0])) > 1)


def side_of(cells: dict[str, str], pos: dict[str, tuple[int, int]]) -> str:
    """The player's side: their king stands lower on the screen."""
    kings = {p: pos.get(sq, (0, 0))[1] for sq, what in cells.items() if (p := piece_of(what)) in ("K", "k")}
    return "w" if kings.get("K", 0) >= kings.get("k", 0) else "b"


# ---- a game followed from its first move (a board that is only drawn: every look is matched against what the rules allow)
FIRST = {f"{f}{r}": what for r, row in (
    (1, [f"white {k}" for k in ("rook", "knight", "bishop", "queen", "king", "bishop", "knight", "rook")]),
    (2, ["white pawn"] * 8), (3, ["empty"] * 8), (4, ["empty"] * 8), (5, ["empty"] * 8), (6, ["empty"] * 8),
    (7, ["black pawn"] * 8),
    (8, [f"black {k}" for k in ("rook", "knight", "bishop", "queen", "king", "bishop", "knight", "rook")]))
    for f, what in zip("abcdefgh", row)}
KIND = {"q": "queen", "r": "rook", "b": "bishop", "n": "knight"}


def after(cells: dict[str, str], move: str) -> dict[str, str]:
    """The board once this (allowed) move is made: castling, a pawn taken in passing and a new queen included."""
    a, b, out = move[:2], move[2:4], dict(cells)
    man, taken = out[a], out[b]
    out[a], out[b] = "empty", man
    if man.endswith("pawn") and a[0] != b[0] and taken == "empty":
        out[b[0] + a[1]] = "empty"
    if len(move) > 4:
        out[b] = f"{man.split()[0]} {KIND[move[4]]}"
    if man.endswith("king") and abs(ord(a[0]) - ord(b[0])) == 2:
        old, new = ("h", "f") if b[0] == "g" else ("a", "d")
        out[new + a[1]], out[old + a[1]] = out[old + a[1]], "empty"
    return out


async def _ask(fn, data_dir):
    def go():
        global _engine
        if _engine is None or _engine.proc.poll() is not None:
            _engine = Engine(ensure_engine(data_dir))
        return fn(_engine)

    return await asyncio.to_thread(go)


async def allowed(played: list[str], data_dir: Path | None = None) -> list[str]:
    """Every move the rules allow after these moves from the first position; none: the game is over."""
    return await _ask(lambda e: e.allowed(played), data_dir)


async def best(played: list[str], data_dir: Path | None = None) -> str | None:
    return await _ask(lambda e: e.best_after(played), data_dir)
