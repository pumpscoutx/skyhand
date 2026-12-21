"""Pen strokes for any canvas: what the model draws in a 0..1000 square becomes presses on screen.

The model says what to draw in a square of its own; Skyhand finds the largest free square in the
drawing area of the window in front, clear of its buttons, and puts every stroke there. So shapes
keep their proportions, and a stroke never starts on a toolbar.
"""
from __future__ import annotations

import math
import re

from ..commands import MAX_STROKE_POINTS

NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
CANVAS = re.compile(r"\b(canvas|art ?board|drawing|whiteboard|sketch|paint(?:ing)? area)\b", re.I)
VIEWS = {"document", "AXWebArea", "AXDocument", "pane", "AXGroup", "group", "AXImage", "image", "element", "AXScrollArea"}
SOLID = {"AXButton", "AXMenuButton", "AXLink", "AXTextField", "AXTextArea", "AXComboBox", "AXPopUpButton", "AXCheckBox",
         "AXRadioButton", "AXTab", "AXMenuItem", "AXCell", "AXRow", "AXSlider"}
COLS, ROWS = 96, 54


def is_drawing(line: str) -> bool:
    return bool(re.match(r"\s*(?:draw|stroke)\b", line, re.I))


def parse(line: str) -> tuple[str, list[tuple[float, float]]] | str:
    """(kind, points) of a draw line, or what is wrong with it."""
    m = re.match(r"\s*(?:draw|stroke)\s*(line|curve|oval|ellipse|circle|polyline|path|rectangle|rect|box|square)?\b", line, re.I)
    kind = {"ellipse": "oval", "circle": "oval", "path": "curve", "rectangle": "box", "rect": "box", "square": "box"}.get(
        (m.group(1) or "line").lower(), (m.group(1) or "line").lower())
    n = [float(v) for v in NUMBER.findall(line[m.end():])]
    if len(n) < 4 or len(n) % 2:
        return "draw needs pairs of numbers: draw line X1 Y1 X2 Y2 ... (0 to 1000)"
    if not all(0 <= v <= 1000 for v in n):
        return "draw positions go from 0 to 1000"
    pts = list(zip(n[::2], n[1::2]))
    if kind in ("oval", "box") and len(pts) != 2:
        return f"draw {kind} takes the two corners of the box around it: draw {kind} X1 Y1 X2 Y2"
    if kind != "oval" and len(pts) > MAX_STROKE_POINTS:
        return f"at most {MAX_STROKE_POINTS} points in one stroke: split it"
    return kind, pts


def outline(kind: str, pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The points the pen goes through."""
    if kind == "box":
        (x1, y1), (x2, y2) = pts
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]
    if kind == "oval":
        (x1, y1), (x2, y2) = pts
        cx, cy, rx, ry = (x1 + x2) / 2, (y1 + y2) / 2, abs(x2 - x1) / 2, abs(y2 - y1) / 2
        return [(cx + rx * math.cos(a), cy + ry * math.sin(a)) for a in (2 * math.pi * i / 36 - math.pi / 2 for i in range(38))]
    if kind != "curve" or len(pts) < 3:
        return pts
    per = max(1, min(8, (MAX_STROKE_POINTS - 1) // (len(pts) - 1)))
    p = [pts[0], *pts, pts[-1]]
    out = []
    for a, b, c, d in zip(p, p[1:], p[2:], p[3:]):  # smooth, and through every point given
        for i in range(per):
            t = i / per
            out.append(tuple(min(1000.0, max(0.0, 0.5 * (2 * b[k] + (c[k] - a[k]) * t + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * t * t
                                                         + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * t**3))) for k in (0, 1)))
    return out + [pts[-1]]


def area(els: list[dict], width: int, height: int) -> tuple[float, float, float, float]:
    """The drawing area (x, y, w, h): what calls itself a canvas, else the page, else the window."""
    big = [e for e in els or [] if e.get("w", 0) * e.get("h", 0) > 0.05 * width * height]
    named = [e for e in big if CANVAS.search(str(e.get("title") or e.get("label") or "")) and e.get("role") not in SOLID
             and e.get("role") != "document"]
    views = [e for e in big if e.get("role") in VIEWS and e["w"] * e["h"] > 0.2 * width * height]
    pick = min(named, key=lambda e: e["w"] * e["h"]) if named else max(views, key=lambda e: e["w"] * e["h"]) if views else None
    if pick is None:
        return 0.02 * width, 0.08 * height, 0.96 * width, 0.84 * height
    x, y = max(0, pick["x"]), max(0, pick["y"])
    return x, y, min(width, pick["x"] + pick["w"]) - x, min(height, pick["y"] + pick["h"]) - y


def free_square(els: list[dict], width: int, height: int) -> tuple[float, float, float]:
    """(x, y, side) of the largest square in the drawing area with no control in it, near its middle."""
    ax, ay, aw, ah = area(els, width, height)
    cw, ch = width / COLS, height / ROWS
    taken = [[0] * (COLS + 1) for _ in range(ROWS + 1)]
    cells = [[cx * cw < ax - 1 or (cx + 1) * cw > ax + aw + 1 or cy * ch < ay - 1 or (cy + 1) * ch > ay + ah + 1
              for cx in range(COLS)] for cy in range(ROWS)]
    for e in els or []:
        w, h = e.get("w", 0), e.get("h", 0)
        if e.get("role") not in SOLID or w <= 0 or h <= 0 or w * h > 0.5 * aw * ah:
            continue
        x, y = e.get("x", 0), e.get("y", 0)
        for cy in range(max(0, int((y - 4) / ch)), min(ROWS, int((y + h + 4) / ch) + 1)):
            for cx in range(max(0, int((x - 4) / cw)), min(COLS, int((x + w + 4) / cw) + 1)):
                cells[cy][cx] = True
    for cy in range(ROWS):
        for cx in range(COLS):
            taken[cy + 1][cx + 1] = cells[cy][cx] + taken[cy][cx + 1] + taken[cy + 1][cx] - taken[cy][cx]
    mx, my = (ax + aw / 2) / cw, (ay + ah / 2) / ch
    for rows in range(ROWS, 3, -1):
        cols = math.ceil(rows * ch / cw)
        fits = [(abs(cx + cols / 2 - mx) + abs(cy + rows / 2 - my), cx, cy)
                for cy in range(ROWS - rows + 1) for cx in range(COLS - cols + 1)
                if not taken[cy + rows][cx + cols] - taken[cy][cx + cols] - taken[cy + rows][cx] + taken[cy][cx]]
        if fits:
            _, cx, cy = min(fits)
            side, pad = rows * ch, 0.03 * rows * ch
            return cx * cw + pad, cy * ch + pad, side - 2 * pad
    side = 0.8 * min(aw, ah)
    return ax + (aw - side) / 2, ay + (ah - side) / 2, side


# A shape tool (a rectangle, an ellipse, a line) makes its shape from one drag, corner to corner: the pen's path
# around an oval would only become a dot or a dash with it.
SHAPE_TOOL = re.compile(r"\b(rectangle|rect|box|square|ellipse|oval|circle|line|arrow|diamond)\b", re.I)


def to_screen(line: str, square: tuple[float, float, float], tool: str = "") -> tuple[str | None, str | None]:
    """A draw line as one press on screen (frame pixels), or (None, what is wrong). tool: what is in hand."""
    got = parse(line)
    if isinstance(got, str):
        return None, got
    x, y, side = square
    kind, given = got
    held = SHAPE_TOOL.search(tool or "")
    flat = len(given) == 2 and min(abs(given[1][0] - given[0][0]), abs(given[1][1] - given[0][1])) < \
        0.08 * max(abs(given[1][0] - given[0][0]), abs(given[1][1] - given[0][1]), 1)
    if held and kind == "line" and held.group(1).lower() not in ("line", "arrow") and flat:  # a line meant, not a box
        return None, (f"with the {held.group(1)} tool in hand a draw line becomes a {held.group(1)} from corner to corner, "
                      "not a line: click the Line tool for lines, and use draw rectangle / draw oval X1 Y1 X2 Y2 for those shapes")
    path = given if held and len(given) == 2 else outline(kind, given)
    pts = [(round(x + px / 1000 * side), round(y + py / 1000 * side)) for px, py in path]
    pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
    if len(pts) == 1:
        pts.append((pts[0][0] + 1, pts[0][1]))  # a dot
    return "stroke " + " ".join(f"{a} {b}" for a, b in pts), None
