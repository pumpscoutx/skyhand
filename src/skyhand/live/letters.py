"""Text a page lists letter by letter (a passage to type, a word game, a headline that animates) read as the words it
shows: each letter is its own item in the accessibility list, so no phrase of it could be read, found or clicked."""
from __future__ import annotations

TEXT = "AXStaticText"
PIECE = 2  # characters: a letter, or a letter with its full stop
RUN = 12  # pieces that follow each other closely: fewer may be labels (a board's a b c, a pager's 1 2 3)


def _name(e: dict) -> str:
    return str(e.get("title") or e.get("label") or "")


def _follows(a: dict, b: dict, left: float) -> str | None:
    """What stands between two pieces: "" or " " when b goes on where a ends; None when it doesn't."""
    h = max(a["h"], b["h"], 1)
    if abs(b["y"] - a["y"]) <= 0.4 * h:
        gap = b["x"] - a["x"] - a["w"]
        return None if gap < -0.6 * h or gap > 0.9 * h else " " if gap > 0.1 * h else ""
    down = b["y"] - a["y"]  # the next line of the same passage
    # (A centred line starts further in than the one above it, but never right of where that one ended.)
    return " " if 0.6 * h < down < 2.6 * h and left - 30 * h < b["x"] < a["x"] else None


def join_letters(els: list[dict] | None) -> list[dict] | None:
    """The same list with every such run as one text; the very same list when it holds none."""
    if not els or sum(1 for e in els if e.get("role") == TEXT and len(_name(e)) <= PIECE) < RUN:
        return els
    out: list[dict] = []
    run: list[dict] = []
    text, left = "", 0.0

    def close() -> None:
        nonlocal run, text
        if len(run) >= RUN and any(c.isalpha() for c in text):
            x, y = min(e["x"] for e in run), min(e["y"] for e in run)
            out.append({**run[0], "title": " ".join(text.split()), "x": x, "y": y, "spelled": True,
                        "w": max(e["x"] + e["w"] for e in run) - x, "h": max(e["y"] + e["h"] for e in run) - y})
        else:
            out.extend(run)
        run, text = [], ""

    for e in els:
        name = _name(e)
        if e.get("role") != TEXT or not 0 < len(name) <= PIECE or e.get("w", 0) <= 0 or e.get("h", 0) <= 0:
            if e.get("role") == TEXT and not name.strip() and run:
                text += " "  # a space listed as an item of its own
                continue
            close()
            out.append(e)
            continue
        between = _follows(run[-1], e, left) if run else None
        if run and between is None:
            close()
        if not run:
            left = e["x"]
        text += (between or "") + name
        run.append(e)
    close()
    return out if len(out) < len(els) else els
