"""A checkered board that is only drawn (no names on its squares), read from the picture of the screen: where it is, and
what stands on each square. How this board draws its pieces is learned from the board itself, at a moment when what
stands where is known (a game's first position), so any board and any set of pieces will do."""
from __future__ import annotations

from collections import Counter
from operator import sub

from PIL import Image

N = 8  # squares along a side
AGAINST = 11.0  # a square this much more like something else: the board is not as thought
CELL = 16  # each square is looked at as this many dots across
EDGE = 0.05  # the rim of a square left out (lines, rounding)
Box = tuple[float, float, float]  # left, top, side of one square


def _far(a, b) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


def _steps(row: list[tuple], least: int) -> list[int]:
    """Where the colour changes along a line of dots: the places between two stretches of different colour (three dots
    on each side together, so grain and thin lines count for little)."""
    sums = [tuple(a + b + c for a, b, c in zip(row[i - 1], row[i], row[i + 1])) for i in range(1, len(row) - 1)]
    jump = [0, 0] + [_far(sums[i - 1], sums[i + 2]) for i in range(1, len(sums) - 2)]  # (between dots i and i + 1)
    out, reach = [], least // 2
    for i, v in enumerate(jump):
        if v > 110 and v == max(jump[max(0, i - reach):i + reach + 1]) and (not out or i + 1 - out[-1] > reach):
            out.append(i + 1)
    return out


def _runs(row: list[tuple], least: int):
    """(start, square side) of each stretch of 4 or more even steps whose colours take turns: A B A B."""
    marks = _steps(row, least)
    for i, start in enumerate(marks):
        for end in marks[i + 1:]:
            side = end - start
            if side < least or start + 4 * side > len(row) + 2:
                continue
            on = [min(marks, key=lambda m, k=k: abs(m - start - k * side)) for k in (2, 3, 4)]
            if any(abs(m - start - k * side) > 0.6 * k + 0.6 for m, k in zip(on, (2, 3, 4))):
                continue
            side = (on[2] - start) / 4
            mid = [[sum(row[min(len(row) - 1, int(start + (k + d) * side))][c] for d in (0.3, 0.5, 0.7)) / 3 for c in range(3)]
                   for k in range(4)]
            if _far(mid[0], mid[2]) < 45 and _far(mid[1], mid[3]) < 45 and _far(mid[0], mid[1]) > 45:
                yield start, side


def _checkered(px, w: int, h: int, x: float, y: float, s: float) -> float:
    """How much of 8x8 squares from (x, y) takes turns between two colours, seen near each square's corners (which
    pieces leave free): 0 to 1."""
    if x < -1 or y < -1 or x + N * s > w + 1 or y + N * s > h + 1:
        return 0.0
    shades: tuple[list, list] = ([], [])
    for r in range(N):
        for c in range(N):
            for dx, dy in ((0.1, 0.1), (0.9, 0.9), (0.9, 0.1)):
                p = px[min(w - 1, max(0, int(x + (c + dx) * s))), min(h - 1, max(0, int(y + (r + dy) * s)))]
                shades[(r + c) % 2].append(p)
    usual = [tuple(sorted(ch)[len(ch) // 2] for ch in zip(*part)) for part in shades]
    if _far(*usual) < 45:
        return 0.0
    lines, seen = [0] * (2 * N), [iter(shades[0]), iter(shades[1])]
    for r in range(N):
        for c in range(N):
            k = (r + c) % 2
            fine = sum(_far(p, usual[k]) < _far(p, usual[1 - k]) and _far(p, usual[k]) < 90 for p in (next(seen[k]) for _ in range(3)))
            lines[r] += fine
            lines[N + c] += fine
    if min(lines) < 0.6 * 3 * N:  # (a row or column that isn't the board's: it is one square off)
        return 0.0
    return sum(lines[:N]) / (3 * N * N)


def find_board(img: Image.Image) -> Box | None:
    """The 8x8 checkered board in the picture, in its dots; None when there is none."""
    img = img.convert("RGB")
    if (box := _along_rows(img)) is not None:
        return box
    turned = _along_rows(img.transpose(Image.Transpose.TRANSPOSE))  # (grain or a mark across every row: by its columns)
    return (turned[1], turned[0], turned[2]) if turned else None


def _along_rows(img: Image.Image) -> Box | None:
    down = max(1, round(img.width / 640))
    small = img.resize((img.width // down, img.height // down), Image.BOX)
    w, h = small.size
    px, votes = small.load(), Counter()
    for y in range(2, h, 3):
        for x0, s in _runs([px[x, y] for x in range(w)], 10):
            votes[(round(s * 4) / 4, x0)] += 1
    fits: list[tuple[float, float, float, float]] = []
    for (s, x0), _n in votes.most_common(12):
        for x in (x0 - k * s for k in range(-1, 5)):  # (the stretch may start at any column)
            if x < -1 or x + N * s > w + 1:
                continue
            for y in range(0, int(h - N * s) + 2):
                if _turns(px, w, h, x, y, s) and (got := _checkered(px, w, h, x, y, s)) >= 0.8:
                    fits.append((got, x, y, s))
        if fits and max(fits)[0] >= 0.9:  # (plainly it: the other stretches are rows of the same board)
            break
    if not fits:
        return None
    best, x, _y, s = max(fits)
    level = sorted(y for got, x2, y, s2 in fits if (x2, s2) == (x, s) and got >= best - 0.01)  # (as good a little higher or lower)
    return _refine(img, (x * down, level[len(level) // 2] * down, s * down), down)


def _turns(px, w: int, h: int, x: float, y: float, s: float) -> bool:
    """A quick look: near their corners, squares two apart are alike and neighbours are not, in a few places."""
    good = 0
    for c, r in ((0, 0), (5, 1), (2, 3), (4, 4), (1, 6), (5, 5)):
        at = [px[min(w - 1, max(0, int(x + (c + d + 0.12) * s))), min(h - 1, max(0, int(y + (r + 0.12) * s)))] for d in (0, 1, 2)]
        good += _far(at[0], at[2]) < 60 and _far(at[0], at[1]) > 40
    return good >= 4


def _refine(img: Image.Image, box: Box, down: int) -> Box:
    """The box to the dot: its two ends moved until the lines between squares are sharpest."""
    px, (w, h) = img.load(), img.size
    x, y, s = box

    def sharp(at: float, start: float, side: float, across: bool, k: int) -> int:
        """How strongly the colour changes at line k, read beside the rims of the squares along it."""
        total, p = 0, int(round(at))
        for c in range(N):
            for d in (0.08, 0.92):
                q = int(start + (c + d) * side)
                for i, j in ((p - 1, p), (p - 2, p + 1)):  # (the line itself, then a soft edge around it)
                    a, b = ((i, q), (j, q)) if across else ((q, i), (q, j))
                    if min(*a, *b) >= 0 and max(a[0], b[0]) < w and max(a[1], b[1]) < h:
                        total += min(120, _far(px[a], px[b]))
        return total

    def ends(first: float, other: float, across: bool) -> tuple[float, float]:
        reach = range(-3 * down, 3 * down + 1)
        near = max(reach, key=lambda d: (sharp(first + s + d, other, s, across, 1), -abs(d)))
        far = max(reach, key=lambda d: (sharp(first + 7 * s + d, other, s, across, 7), -abs(d)))
        side = (6 * s + far - near) / 6
        return first + s + near - side, side

    nx, sx = ends(x, y, True)
    ny, sy = ends(y, nx, False)
    side = (sx + sy) / 2
    return (nx, ny, side) if abs(sx - sy) < 1.5 else box


def cell(img: Image.Image, box: Box, col: int, row: int) -> bytes:
    """One square as CELL x CELL dots of colour."""
    x, y, s = box
    e = s * EDGE
    part = (x + col * s + e, y + row * s + e, x + (col + 1) * s - e, y + (row + 1) * s - e)
    return img.resize((CELL, CELL), Image.BOX, box=(max(0, part[0]), max(0, part[1]), min(img.width, part[2]),
                                                    min(img.height, part[3]))).tobytes()


RIM = [k for k in range(CELL * CELL) if k % CELL in (0, CELL - 1) or k // CELL in (0, CELL - 1)]


def ground(dots: bytes) -> tuple[int, int, int]:
    """The square's own colour now (a move's highlight changes it): the usual colour along its rim."""
    return tuple(sorted(dots[3 * k + c] for k in RIM)[len(RIM) // 2] for c in range(3))


def apart(a, b) -> float:
    return sum(map(abs, map(sub, a, b))) / len(a)


def shade(sq: str) -> int:
    """Which of the board's two colours a square has."""
    return (ord(sq[0]) + int(sq[1])) % 2


PLAIN = [0.0] * (3 * CELL * CELL)  # a square of one flat colour


def grain_of(seen: list[bytes]) -> list[float]:
    """How the empty squares of one colour are drawn, beside their own colour (a bevel, wood, cracks in stone): the
    usual look of several, so what only one of them has doesn't count."""
    if not seen:
        return PLAIN
    grounds = [ground(d) for d in seen]
    return [sorted(d[k] - g[k % 3] for d, g in zip(seen, grounds))[len(seen) // 2] for k in range(3 * CELL * CELL)]


def bare(g: tuple[int, int, int], grain: list[float]) -> list[float]:
    """An empty square of this colour and grain."""
    return [c + v for c, v in zip(g * (CELL * CELL), grain)]


def held(dots: bytes, grain: list[float] = PLAIN) -> float:
    """How much stands on the square: about 0 for an empty one."""
    return apart(dots, bare(ground(dots), grain))


class Look:
    """How one kind of piece is drawn: for each dot its colour, and how far it covers the square under it."""

    def __init__(self, seen: list[bytes], grains: list[list[float]]):
        grounds = [ground(d) for d in seen]
        a, b = max(((i, j) for i in range(len(seen)) for j in range(len(seen))),
                   key=lambda ij: _far(grounds[ij[0]], grounds[ij[1]]))
        under_a, under_b = bare(grounds[a], grains[a]), bare(grounds[b], grains[b])
        self.cover: list[float] = []
        self.paint: list[float] = []
        free = _outside(seen[a], under_a) if _far(grounds[a], grounds[b]) < 45 else None
        for k in range(0, 3 * CELL * CELL, 3):
            one, f = seen[a][k:k + 3], under_a[k:k + 3]
            if free is None:  # seen on two different grounds: what shows through is known exactly
                two, g = seen[b][k:k + 3], under_b[k:k + 3]
                through = sum((p - q) * (x - y) for p, q, x, y in zip(one, two, f, g)) \
                    / max(400.0, sum((x - y) ** 2 for x, y in zip(f, g)))
                c = 1 - min(1.0, max(0.0, through))
            else:
                c = 0.0 if free[k // 3] else 1.0
            self.cover += [c] * 3
            self.paint += [p - (1 - c) * x for p, x in zip(one, f)]

    def on(self, under: list[float]) -> list[float]:
        """The piece as it looks on this square."""
        return [p + (1 - c) * v for p, c, v in zip(self.paint, self.cover, under)]


def _outside(dots: bytes, under: list[float]) -> list[bool]:
    """The dots of the square itself around the piece: reached from the rim without crossing the piece."""
    like = [_far(dots[k:k + 3], under[k:k + 3]) < 40 for k in range(0, 3 * CELL * CELL, 3)]
    out, todo = [False] * len(like), [k for k in RIM if like[k]]
    while todo:
        k = todo.pop()
        if out[k]:
            continue
        out[k] = True
        x, y = k % CELL, k // CELL
        todo += [j for j, ok in ((k - 1, x > 0), (k + 1, x < CELL - 1), (k - CELL, y > 0), (k + CELL, y < CELL - 1))
                 if ok and like[j] and not out[j]]
    return out


class Seen:
    """A drawn board whose pieces have been learned: how unlike each square is to each thing that could stand there."""

    def __init__(self, box: Box, flipped: bool):
        self.box, self.flipped = box, flipped
        self.hidden: set[str] = set()  # squares something of ours lies over now: what shows there says nothing
        self.looks: dict[str, Look] = {}
        self.grain: list[list[float]] = [PLAIN, PLAIN]
        self._known: dict[tuple[bytes, str, int], float] = {}
        self._drawn: dict[tuple, list[float]] = {}

    def place(self, sq: str) -> tuple[int, int]:
        """Column and row on screen of a square by its name."""
        col, row = ord(sq[0]) - 97, N - int(sq[1])
        return (N - 1 - col, N - 1 - row) if self.flipped else (col, row)

    def middle(self, sq: str) -> tuple[float, float]:
        (c, r), (x, y, s) = self.place(sq), self.box
        return x + (c + 0.5) * s, y + (r + 0.5) * s

    def under(self, rects: list[tuple[int, int, int, int]]) -> set[str]:
        """The squares these areas (left, top, right, bottom, in the picture's dots) lie over."""
        out, half = set(), 0.46 * self.box[2]
        for f in "abcdefgh":
            for n in range(1, N + 1):
                x, y = self.middle(f"{f}{n}")
                if any(l < x + half and r > x - half and t < y + half and b > y - half for l, t, r, b in rects):
                    out.add(f"{f}{n}")
        return out

    def cells(self, img: Image.Image) -> dict[str, bytes]:
        return {f"{f}{n}": cell(img, self.box, *self.place(f"{f}{n}")) for f in "abcdefgh" for n in range(1, N + 1)}

    def learn(self, cells: dict[str, bytes], standing: dict[str, str]) -> None:
        self.grain = grains(cells, standing)
        by: dict[str, list[str]] = {}
        for sq, what in standing.items():
            if what != "empty":
                by.setdefault(what, []).append(sq)
        for what, at in by.items():
            self.looks.setdefault(what, Look([cells[sq] for sq in at], [self.grain[shade(sq)] for sq in at]))

    def unlike(self, dots: bytes, what: str, sq: str) -> float:
        """0: this is just how `what` looks here; about 10 and more: it is something else."""
        kind = shade(sq)
        hit = self._known.get((dots, what, kind))
        if hit is None:
            if len(self._known) > 6000:
                self._known.clear()
                self._drawn.clear()
            g = ground(dots)
            drawn = self._drawn.get((what, g, kind))
            if drawn is None:
                drawn = bare(g, self.grain[kind])
                if what in self.looks:
                    drawn = self.looks[what].on(drawn)
                self._drawn[(what, g, kind)] = drawn
            hit = self._known[(dots, what, kind)] = apart(dots, drawn)
        return hit

    def misfit(self, cells: dict[str, bytes], standing: dict[str, str], squares) -> float:
        return sum(self.unlike(cells[sq], standing[sq], sq) for sq in squares)

    def which(self, cells: dict[str, bytes], options: list[dict[str, str]]) -> tuple[int, float, float]:
        """The option that fits the picture best: (its number, how strongly some square speaks against it, how much
        better it fits than the next one). Against it: something else would look much more like what is there."""
        all_sq = [sq for sq in options[0] if sq not in self.hidden]
        differ = [sq for sq in all_sq if any(o[sq] != options[0][sq] for o in options[1:])]
        fits = sorted((self.misfit(cells, o, differ), i) for i, o in enumerate(options))
        best = fits[0][1]
        known = [*self.looks, "empty"]
        worst = 0.0
        for sq in all_sq:
            own = self.unlike(cells[sq], options[best][sq], sq)
            if own > worst and (options[best][sq] in self.looks or options[best][sq] == "empty"):
                worst = max(worst, own - min(self.unlike(cells[sq], w, sq) for w in known))
        return best, worst, (fits[1][0] - fits[0][0]) if len(fits) > 1 else 99.0


def grains(cells: dict[str, bytes], standing: dict[str, str]) -> list[list[float]]:
    return [grain_of([cells[sq] for sq, what in standing.items() if what == "empty" and shade(sq) == k]) for k in (0, 1)]


def _light(dots: bytes) -> float:
    """How light what stands on a square is (its own dots only, not the square's)."""
    g = ground(dots)
    own = [sum(dots[k:k + 3]) for k in range(0, len(dots), 3) if _far(dots[k:k + 3], g) > 60]
    return sum(own) / (3 * len(own)) if own else 0.0


def begin(img: Image.Image, box: Box, first: dict[str, str], openings: list[dict[str, str]]) -> tuple[Seen, int] | None:
    """The board at a game's first position (`first`), or after the other side's opening move (one of `openings`):
    the board with its pieces learned, and the number of the opening (-1: none yet). None: a game under way."""
    probe = Seen(box, False)
    dots = probe.cells(img)
    dark = [k for k in ("a1", "c1", "e1", "g1", "b2", "d2", "f2", "h2")]  # (squares of the darker colour on both sides)
    other = ["b8", "d8", "f8", "h8", "a7", "c7", "e7", "g7"]
    flipped = sum(_light(dots[s]) for s in dark) < sum(_light(dots[s]) for s in other)
    seen = Seen(box, flipped)
    dots = seen.cells(img)
    grain = grains(dots, first)  # (an opening move changes one or two of these squares: the usual look stays)
    full = {sq: held(d, grain[shade(sq)]) for sq, d in dots.items()}

    def fit(standing: dict[str, str]) -> float:
        return min(full[s] for s, w in standing.items() if w != "empty") - max(full[s] for s, w in standing.items() if w == "empty")

    fits = [(fit(o), i) for i, o in enumerate([first, *(openings if flipped else [])], -1)]
    got, which = max(fits)
    if got < 1.0:
        return None
    seen.learn(dots, first if which < 0 else openings[which])
    return seen, which
