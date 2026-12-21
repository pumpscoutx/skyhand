"""The page as the page itself lists it (the extension's page_read.js), turned into the element list Skyhand reads
from Windows: same kinds, screen pixels. Chrome hands a freshly loaded page to Windows only after seconds; the page
itself knows at once, and knows what reacts to clicks and what is on top.
"""
from __future__ import annotations

from pathlib import Path

from ..act.uia_win import Element

ROLES = {"button", "link", "textfield", "combobox", "dropdown", "checkbox", "radiobutton", "menuitem", "tabitem",
         "dataitem", "listitem", "slider", "spinner", "treeitem", "image", "text", "list"}
ACTIONABLE = {"button", "link", "textfield", "combobox", "dropdown", "checkbox", "radiobutton", "menuitem", "tabitem",
              "dataitem", "listitem", "slider", "spinner", "treeitem"}


def script_text() -> str:
    """page_read.js as an expression that runs it and returns its answer (tests, over a debugging connection; the
    product runs it through the extension)."""
    for p in (Path(__file__).resolve().parents[3] / "extension" / "page_read.js",):
        try:
            src = p.read_text(encoding="utf-8")
            return "(function(){" + src.replace("export function readPage", "function readPage") + "; return readPage();})()"
        except OSError:
            continue
    return ""


def to_elements(page: dict, viewport: tuple[int, int, int, int]) -> list[Element]:
    """The page's items at their place on screen. viewport: the page's area on screen (x, y, w, h), in the pixels
    Windows uses; the page measured itself in CSS pixels (vw x vh)."""
    vx, vy, vw_px, vh_px = viewport
    vw, vh = float(page.get("vw") or 0), float(page.get("vh") or 0)
    if vw <= 0 or vh <= 0 or vw_px <= 0 or vh_px <= 0:
        return []
    sx, sy = vw_px / vw, vh_px / vh
    out: list[Element] = []
    for it in page.get("items") or []:
        role = str(it.get("role") or "")
        if role == "dialog":
            role = "group"  # a pop-up's frame: its name says so ("dialog …")
        elif role not in ROLES:
            continue
        try:
            x, y, w, h = (float(it[k]) for k in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError):
            continue
        x0, y0 = max(x, 0.0), max(y, 0.0)
        x1, y1 = min(x + w, vw), min(y + h, vh)
        if x1 - x0 < 1 or y1 - y0 < 1:
            continue  # (cut to what is in view: a click goes to its visible part)
        name, value = str(it.get("name") or "")[:200], str(it.get("value") or "")[:200]
        if role == "text" and not name:
            continue
        acts = role in ACTIONABLE and it.get("top", True) is not False
        e = Element(role, name, value, round(vx + x0 * sx), round(vy + y0 * sy), max(1, round((x1 - x0) * sx)),
                    max(1, round((y1 - y0) * sy)), it.get("enabled", True) is not False, acts, bool(it.get("focused")))
        out.append(e)
    return out


def frames(page: dict, viewport: tuple[int, int, int, int]) -> list[tuple[int, int, int, int]]:
    """Other pages shown inside this one (embedded frames, often a consent banner), on screen: the page can't read
    into them, so Windows' list stands there."""
    vx, vy, vw_px, vh_px = viewport
    vw, vh = float(page.get("vw") or 0), float(page.get("vh") or 0)
    if vw <= 0 or vh <= 0:
        return []
    sx, sy = vw_px / vw, vh_px / vh
    out = []
    for it in page.get("items") or []:
        if it.get("role") == "frame":
            try:
                out.append((round(vx + float(it["x"]) * sx), round(vy + float(it["y"]) * sy), round(float(it["w"]) * sx),
                            round(float(it["h"]) * sy)))
            except (KeyError, TypeError, ValueError):
                continue
    return out


def merged(windows: list[Element], page: list[Element], viewport: tuple[int, int, int, int],
           holes: list[tuple[int, int, int, int]] = (), title: str = "") -> list[Element]:
    """Windows' list for what is outside the page (the browser's own bar) and inside its embedded frames (holes),
    the page's own list for the rest; the page's whole area (document) is kept, since other checks go by it."""
    def within(e, box):
        cx, cy = e.x + e.w / 2, e.y + e.h / 2
        return box[0] <= cx <= box[0] + box[2] and box[1] <= cy <= box[1] + box[3]

    keep = [e for e in windows if e.role == "document" or not within(e, viewport) or any(within(e, h) for h in holes)]
    if not any(e.role == "document" and e.w * e.h >= 0.5 * viewport[2] * viewport[3] for e in keep):
        # Windows doesn't know the page yet: its area, as the page gives it (the browser's own bar lies outside)
        keep.append(Element("document", title, "", viewport[0], viewport[1], viewport[2], viewport[3], True, False))
    return keep + page
