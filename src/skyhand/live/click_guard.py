"""Strict click targeting: no ambiguous resolves, no surprise navigation, verify hits."""
from __future__ import annotations

import re

from .resolve import (NEAR, ORDINALS, PICTURE, ROLE_WORDS, _centre, candidate_text, exact_matches, match_ax,
                      score_candidate, words)

CLICK_MIN_SCORE = 0.72
CLICK_AMBIGUITY_GAP = 0.12
CLICK_HIT_SLACK_PX = 14
GROUNDER_MIN_SCORE = 0.78

NEW_TAB_KEYS = {"ctrl+t", "cmd+t"}
FORBIDDEN_UNLESS_ASKED = NEW_TAB_KEYS | {"ctrl+n", "cmd+n"}


def field_or_button(same: list[dict], wants_field: bool | None) -> dict | None:
    """A field and the button beside it often share a name ("Search"): the field when text comes next
    or it is still empty, the button once the field holds something. None when they aren't such a pair."""
    from .click_target import BUTTON_ROLES, TEXT_ROLES

    fields = [c for c in same if c.get("role") in TEXT_ROLES]
    buttons = [c for c in same if c.get("role") in BUTTON_ROLES]
    if len(fields) != 1 or len(fields) + len(buttons) != len(same):
        return None
    if wants_field is None:
        wants_field = not str(fields[0].get("value") or "").strip()
    return fields[0] if wants_field else buttons[0] if len(buttons) == 1 else None


def only_mentions(target: str, c: dict) -> bool:
    """A sentence that merely contains the words asked for: text to read, not the thing to click."""
    said, shown = words(target), words(str(c.get("title") or c.get("label") or ""))
    if c.get("spelled") and in_passage(target, [c]) is not None:
        return False  # (a passage spelled out letter by letter is there to be worked with: a quote of it means it)
    return c.get("role") == "AXStaticText" and len(shown) > 2 * len(said) + 3


def match_ax_strict(target: str, candidates: list[dict], wants_field: bool | None = None) -> tuple[dict, float] | None:
    """Like match_ax, but refuse weak or ambiguous matches (two good targets)."""
    m = _match_ax_strict(target, candidates, wants_field)
    if m and wants_field and m[0].get("role") == "AXStaticText" and (box := field_by_label(m[0], candidates)) is not None:
        m = (box, m[1])  # "Mobile": the label was found, and words go into the box beside it
    return None if m and (only_mentions(target, m[0]) or closes_it(target, m[0])
                          or browsers_own(target, m[0], candidates)) else m


def grid_cell(name: str, els: list[dict]) -> tuple[int, int, tuple] | None:
    """"e2" on a board that is only a picture, whose columns are labelled a, b, c... and rows 1, 2, 3... along its
    edges (a game board, a seat map): the middle of that square, worked out from the labels and the board
    around them. None when the screen shows no such grid."""
    import re as _re
    from statistics import median

    m = _re.fullmatch(r"\s*([A-Za-z])\s?(\d{1,2})\s*", name or "")
    if not m and len((name or "").split()) <= 6:  # "e7 pawn", "the pawn on e7", "square e5"
        found = _re.findall(r"(?<![\w])([a-z])(\d{1,2})(?![\w])", (name or "").lower())
        m = _re.match(r"([a-z])(\d{1,2})", "".join(found[0])) if len(found) == 1 else None
    if not m:
        return None
    col, row = m.group(1).lower(), int(m.group(2))
    texts = [e for e in els if e.get("role") == "AXStaticText" and e.get("w", 0) > 0]
    letters = [e for e in texts if _re.fullmatch(r"[a-z]", str(e.get("title") or ""))]
    numbers = [e for e in texts if _re.fullmatch(r"\d{1,2}", str(e.get("title") or ""))]

    def line(items, axis):  # the biggest set of labels on one line
        groups: dict[int, list] = {}
        for e in items:
            groups.setdefault(round(e[axis] / 8), []).append(e)
        best = max(groups.values(), key=len, default=[])
        return best if len(best) >= 4 else []

    letters, numbers = line(letters, "y"), line(numbers, "x")
    if not letters or not numbers:
        return None
    xs = sorted(letters, key=lambda e: ord(str(e["title"])))
    ys = sorted(numbers, key=lambda e: int(e["title"]))
    dx = median((b["x"] - a["x"]) / (ord(b["title"]) - ord(a["title"])) for a, b in zip(xs, xs[1:]))
    dy = median((b["y"] - a["y"]) / (int(b["title"]) - int(a["title"])) for a, b in zip(ys, ys[1:]))
    side = (abs(dx) + abs(dy)) / 2
    if side < 10:
        return None
    # where that column's and that row's labels would stand: their middles (a label may stick out of its square's edge)
    lx = xs[0]["x"] + xs[0]["w"] / 2 + (ord(col) - ord(xs[0]["title"])) * dx
    ly = ys[0]["y"] + ys[0]["h"] / 2 + (row - int(ys[0]["title"])) * dy
    cols, rows = len(xs), len(ys)
    for e in els:  # the board itself: about as wide as all its columns, holding the labels
        w, h = e.get("w", 0), e.get("h", 0)
        if abs(w - cols * side) <= 0.15 * cols * side and abs(h - rows * side) <= 0.15 * rows * side \
                and e["x"] - side <= lx <= e["x"] + w + side and e["y"] - side <= ly <= e["y"] + h + side:
            cw, ch = w / cols, h / rows
            ci, ri = min(cols - 1, max(0, int((lx - e["x"]) // cw))), min(rows - 1, max(0, int((ly - e["y"]) // ch)))
            return round(e["x"] + (ci + 0.5) * cw), round(e["y"] + (ri + 0.5) * ch), (e["x"] + ci * cw, e["y"] + ri * ch, cw, ch)
    return None


def field_by_label(label: dict, candidates: list[dict]) -> dict | None:
    """The text box a label stands for: right of it on its line, or just below it."""
    from .resolve import TEXT_ROLES

    lx, ly, lw, lh = label["x"], label["y"], label["w"], label["h"]
    best = None
    for c in candidates:
        if c.get("role") not in TEXT_ROLES or c.get("w", 0) <= 0:
            continue
        cy = c["y"] + c["h"] / 2
        right = abs(cy - (ly + lh / 2)) <= max(lh, c["h"]) and 0 <= c["x"] - (lx + lw) <= 400
        below = 0 <= c["y"] - (ly + lh) <= 60 and abs(c["x"] - lx) <= 60
        if right or below:
            gap = (c["x"] - lx - lw) if right else 100 + c["y"] - ly - lh
            if best is None or gap < best[0]:
                best = (gap, c)
    return best[1] if best else None


def in_passage(target: str, candidates: list[dict]) -> dict | None:
    """Three words or more quoted from a text the page spells letter by letter (letters.py): the one that holds them."""
    said = " ".join(words(target))
    if len(said.split()) < 3:
        return None
    hits = [c for c in candidates if c.get("spelled") and f" {said} " in f" {' '.join(words(str(c.get('title') or '')))} "]
    return hits[0] if len(hits) == 1 else None


def begins_with(target: str, candidates: list[dict]) -> dict | None:
    """A long name given without its end (a title without its "3 hours, 36 minutes"): the one control whose
    name begins with those very words. None when several do."""
    from .click_target import BUTTON_ROLES
    from .resolve import INTERACTIVE, once

    said = words(target)
    if len(said) < 4:
        return None
    hits = [c for c in candidates if c.get("role") in BUTTON_ROLES | set(INTERACTIVE) and c.get("role") != "AXTab"
            and c.get("w", 0) > 0 and c.get("h", 0) > 0
            and words(str(c.get("title") or c.get("label") or ""))[:len(said)] == said]
    hits = once([c for c in hits if c.get("role") != "AXStaticText"] or hits)
    return hits[0] if len(hits) == 1 else None


BESIDE = re.compile(r"\s+(?:near(?: to)?|next to|beside|under|below)\s+", re.I)


def beside_it(target: str, candidates: list[dict]) -> dict | None:
    """"12 comments near <headline>": of the things with the first name, the one closest to the second.
    Never the second itself. None when the words don't split that way on this screen, or two are as close."""
    from .click_target import BUTTON_ROLES
    from .resolve import INTERACTIVE, once

    parts = BESIDE.split(target, maxsplit=1)
    what, by = (words(p) for p in parts) if len(parts) == 2 else ([], [])
    if not what or not by:
        return None
    live = [(c, words(str(c.get("title") or c.get("label") or ""))) for c in candidates if c.get("w", 0) > 0 and c.get("h", 0) > 0]

    def holds(n: list[str], said: list[str]) -> bool:
        return any(n[i:i + len(said)] == said for i in range(len(n) - len(said) + 1))

    can = [(c, n) for c, n in live if c.get("role") in BUTTON_ROLES | set(INTERACTIVE) and c.get("role") not in ("AXStaticText", "AXTab")]
    things = [c for c, n in can if n == what] or [c for c, n in can if holds(n, what) and not holds(n, by)]
    things = once(things)
    anchors = [c for c, n in live if holds(n, by) and c.get("role") not in ("AXTab", "document")]
    if not things or not anchors:
        return None

    def gap(c: dict) -> float:
        (x, y), out = _centre(c), []
        for a in anchors:
            if a is c:
                continue
            dx = max(a["x"] - x, 0, x - a["x"] - a["w"])
            dy = max(a["y"] - y, 0, y - a["y"] - a["h"])
            out.append(dy + 0.25 * dx)
        return min(out, default=float("inf"))

    ranked = sorted(things, key=gap)
    if gap(ranked[0]) == float("inf") or len(ranked) > 1 and gap(ranked[1]) - gap(ranked[0]) < 3:
        return None
    return ranked[0]


def tab_called(target: str, candidates: list[dict]) -> dict | None:
    """The one tab whose name begins with what was asked: browsers add notes to it (what it plays or uses)."""
    said = words(target)
    hits = [c for c in candidates if c.get("role") == "AXTab" and c.get("w", 0) > 0
            and said and words(str(c.get("title") or ""))[:len(said)] == said]
    if not hits:
        return None
    tab = max(hits, key=lambda c: c["w"] * c.get("h", 0))  # (one tab may be listed with its inner part)
    return tab if all(tab["x"] - 4 <= _centre(c)[0] <= tab["x"] + tab["w"] + 4 for c in hits) else None


def part_of_name(target: str, candidates: list[dict]) -> dict | None:
    """The one control whose name is the first part of what was asked ("Friday, March 12, 2027" for that and
    "departure date"), or holds all of it, word for word ("March 12"). None when several do."""
    from .click_target import BUTTON_ROLES
    from .resolve import INTERACTIVE, once

    said = words(target)
    if len(said) < 2 or NEAR.search(target) or set(said) & set(ORDINALS):
        return None
    live = [(c, words(str(c.get("title") or c.get("label") or ""))) for c in candidates
            if c.get("role") in BUTTON_ROLES | set(INTERACTIVE) - {"AXStaticText"} and c.get("role") != "AXTab"
            and c.get("w", 0) > 0 and c.get("h", 0) > 0 and c.get("enabled", True) is not False]
    starts = [(c, n) for c, n in live if len(n) >= 3 and said[:len(n)] == n]
    if starts:
        most = max(len(n) for _, n in starts)
        hits = once([c for c, n in starts if len(n) == most])
        return hits[0] if len(hits) == 1 else None
    hits = once([c for c, n in live if any(n[i:i + len(said)] == said for i in range(len(n) - len(said) + 1))])
    return hits[0] if len(hits) == 1 else None


def an_option(target: str, candidates: list[dict]) -> dict | None:
    """Plain texts of that name repeat down a list ("Nonstop" on every row) while one control's name begins
    with it ("Nonstop only"): the control is what can be chosen."""
    from .click_target import BUTTON_ROLES
    from .resolve import INTERACTIVE, exact_matches, once

    same = exact_matches(target, candidates)
    if len(same) < 2 or any(c.get("role") != "AXStaticText" for c in same):
        return None
    said = words(target)
    hits = once([c for c in candidates if c.get("role") in BUTTON_ROLES | set(INTERACTIVE) - {"AXStaticText"}
                 and c.get("role") not in ("AXTab", "AXLink") and c.get("w", 0) > 0 and c.get("h", 0) > 0
                 and len(words(str(c.get("title") or ""))) <= len(said) + 3
                 and words(str(c.get("title") or ""))[:len(said)] == said])
    return hits[0] if len(hits) == 1 else None


def holds_it(target: str, candidates: list[dict]) -> dict | None:
    """A field or pick-list asked for the way the screen text writes it ("From: Milan"), or by what it
    holds ("Milan"), when one alone does."""
    from .resolve import TEXT_ROLES, once

    said = words(target)
    live = [c for c in candidates if c.get("role") in {"AXCell"} | TEXT_ROLES | {"AXPopUpButton", "AXMenuButton", "AXComboBox"}
            and c.get("value") and c.get("w", 0) > 0 and c.get("h", 0) > 0]
    for shown in (lambda c: words(f"{c.get('title') or ''} {c['value']}"), lambda c: words(str(c["value"]))):
        hits = once([c for c in live if said and shown(c) == said])
        if hits:
            return hits[0] if len(hits) == 1 else None
    if ":" in target:  # "From: Milan", and it holds something else by now
        name = words(target.split(":", 1)[0])
        hits = once([c for c in candidates if c.get("role") in TEXT_ROLES | {"AXPopUpButton", "AXMenuButton", "AXComboBox"}
                     and c.get("w", 0) > 0 and c.get("h", 0) > 0 and name and words(str(c.get("title") or "")) == name])
        return hits[0] if len(hits) == 1 else None
    return None


def page_of(els: list[dict]) -> tuple[dict | None, dict | None]:
    """(address bar, page) of a browser window; no address bar: not a browser."""
    from .resolve import ADDRESS_BAR

    bar = next((e for e in els if e.get("role") in ("AXTextField", "AXComboBox")
                and ADDRESS_BAR.search(str(e.get("title") or ""))), None)
    pages = [e for e in els if e.get("role") == "document" and (bar is None or e.get("y", 0) >= bar.get("y", 0))]
    return bar, max(pages, key=lambda e: e.get("w", 0) * e.get("h", 0), default=None)


A_TEXT = 25  # a text this long is content, not "Loading..."


def page_is_in(els: list[dict]) -> bool:
    """False while a browser shows its own buttons but nothing yet of the page."""
    bar, page = page_of(els)
    if bar is None:
        # A web app in a window of its own has no address bar: its page listed, and not one thing in it, is still opening.
        doc = next((e for e in els if e.get("role") == "document"), None)
        return doc is None or any(e is not doc and e.get("w", 0) > 0 and e.get("role") != "document"
                                  and doc["x"] <= _centre(e)[0] <= doc["x"] + doc["w"]
                                  and doc["y"] <= _centre(e)[1] <= doc["y"] + doc["h"] for e in els)
    if page is None:
        # (An app with an address bar that isn't a browser, like a file manager, has its content there.)
        below = bar.get("y", 0) + 3 * bar.get("h", 0)
        return sum(bool(e.get("title") or e.get("label")) and _centre(e)[1] > below for e in els) >= 8
    inside = unnamed = 0
    for e in els:
        cx, cy = _centre(e)
        if e is not page and not (e.get("title") or e.get("label")) and e.get("w", 0) > 0 and e.get("h", 0) > 0 \
                and page["x"] <= cx <= page["x"] + page["w"] and page["y"] <= cy <= page["y"] + page["h"]:
            unnamed += 1  # (a page of icons and drawings names little: its controls are there all the same)
        if e.get("role") == "AXStaticText" and len(str(e.get("title") or "")) >= A_TEXT and cy > page["y"]:
            return True  # a page may hold a single text and nothing else
        if e is not page and (e.get("title") or e.get("label")) and page["x"] <= cx <= page["x"] + page["w"] \
                and page["y"] <= cy <= page["y"] + page["h"]:
            inside += 1
    return inside >= 2 or (inside >= 1 and unnamed >= 6)


def browsers_own(target: str, c: dict, candidates: list[dict]) -> bool:
    """A browser's own button ("Tab search") is meant only by its whole name: "Search" is the page's,
    even when the page hasn't drawn it yet."""
    from .click_target import BUTTON_ROLES

    bar, _ = page_of(candidates)
    if bar is not None and c is bar:  # "search field" is the page's; the address bar is asked for as such
        return not set(words(target)) & {"address", "addres", "url", "location", "omnibox", "bar"}
    if bar is None or c.get("role") not in BUTTON_ROLES or _centre(c)[1] > bar.get("y", 0) + bar.get("h", 0):
        return False
    return bool(set(words(str(c.get("title") or c.get("label") or ""))) - set(words(target)))


CLOSES = {"close", "chiudi", "fermer", "cerrar", "fechar", "sluiten"} | {"schliessen", "schließen", "zamknij"}


def closes_it(target: str, c: dict) -> bool:
    """"Directions" is not the button "Close directions": that does the opposite."""
    said, shown = set(words(target)), words(str(c.get("title") or c.get("label") or ""))
    return len(shown) > 1 and bool({shown[0], shown[-1]} & CLOSES) and not said & (CLOSES | {"x", "dismiss", "exit", "hide"})


def _match_ax_strict(target: str, candidates: list[dict], wants_field: bool | None) -> tuple[dict, float] | None:
    from .click_target import pick_for_click, scoped_pool, wants_close_control

    pool, _ = scoped_pool(target, candidates)
    same = exact_matches(target, pool)
    if len(same) > 1 and not (wants_close_control(target) or NEAR.search(target) or set(words(target)) & set(ORDINALS)):
        bar, page = page_of(candidates)
        if bar is not None and page is not None:  # the page's own "Reload", not the browser's beside the address
            inside = [c for c in same if _centre(c)[1] >= page["y"]]
            if len(inside) == 1 and all(c in inside or _centre(c)[1] <= bar["y"] + 2 * bar["h"] for c in same):
                return inside[0], 1.2
        pair = field_or_button(same, wants_field) or an_option(target, pool)
        if pair is not None:
            return pair, 1.2
        return None  # several controls with that very name: the model says which, Skyhand never guesses
    if not same:
        placed = beside_it(target, pool)
        if placed is not None:
            return placed, 1.2
        begun = in_passage(target, pool) or holds_it(target, pool) or begins_with(target, pool) or part_of_name(target, pool) \
            or tab_called(target, pool)
        if begun is not None:
            return begun, 1.2
    m = pick_for_click(target, candidates, strict=True)
    if m and m[1] >= 1.2:
        return m
    if m and m[1] < CLICK_MIN_SCORE:
        m = None
    if not m:
        m = match_ax(target, candidates, threshold=CLICK_MIN_SCORE)
    if not m:
        return None
    best_c, best_s = m
    toks = words(target)
    content = [t for t in toks if t not in {"the", "a", "an", "click", "tap", "press"} and t not in ROLE_WORDS]
    scored: list[tuple[float, dict]] = []
    for c in candidates:
        s = score_candidate(content, None, c)
        if s >= CLICK_MIN_SCORE:
            scored.append((s, c))
    if len(scored) < 2:
        return m
    scored.sort(key=lambda sc: sc[0], reverse=True)
    s0, c0 = scored[0]
    s1, c1 = scored[1]
    if s1 < CLICK_MIN_SCORE or s0 - s1 >= CLICK_AMBIGUITY_GAP:
        return m
    p0 = (round(c0.get("x", 0) / 16), round(c0.get("y", 0) / 16))
    p1 = (round(c1.get("x", 0) / 16), round(c1.get("y", 0) / 16))
    if p0 != p1:
        from .click_target import _inside_element, detect_foreground_modal

        modal = detect_foreground_modal(candidates)
        if modal and (_inside_element(c0, modal) ^ _inside_element(c1, modal)):
            return (c0, s0) if _inside_element(c0, modal) else (c1, s1)
        from .click_target import primary_action, score_action_button

        act = primary_action(target)
        if act:
            sa0, sa1 = score_action_button(act, c0), score_action_button(act, c1)
            if sa0 >= 0.85 and sa1 < 0.5:
                return c0, s0
            if sa1 >= 0.85 and sa0 < 0.5:
                return c1, s1
        if wants_close_control(target) or NEAR.search(target) or set(toks) & set(ORDINALS):
            return m  # already told apart by the tab, the text beside it, or its place in the list
        return None
    return m


def element_at_point(candidates: list[dict], x: int, y: int) -> dict | None:
    """Smallest interactive element under (x, y)."""
    from .click_target import BUTTON_ROLES, TEXT_ROLES, _ACTIONABLE, _area

    hits: list[tuple[bool, int, dict]] = []
    for c in candidates:
        bx, by = c.get("x", 0), c.get("y", 0)
        w, h = c.get("w", 0), c.get("h", 0)
        if w <= 0 or h <= 0:
            continue
        slack = CLICK_HIT_SLACK_PX
        if not (bx - slack <= x <= bx + w + slack and by - slack <= y <= by + h + slack):
            continue
        if c.get("role") not in _ACTIONABLE | TEXT_ROLES | BUTTON_ROLES:
            continue
        # One that holds the point comes before a neighbour the point is only close to.
        hits.append((not _inside_hit(c, x, y), _area(c), c))
    if not hits:
        return None
    hits.sort(key=lambda t: t[:2])
    return hits[0][2]


def affirm_grounder_point(
    target: str, x: int, y: int, candidates: list[dict], *, request: str = "",
) -> tuple[dict, float] | None:
    """Vision proposed a point: only accept if AX names a matching control there."""
    pool = [c for c in candidates if c.get("w", 0) and c.get("h", 0)]
    at = element_at_point(pool, x, y)
    if at is None:
        return None
    from .click_target import click_blocked_for_target, is_toolbar_control, pick_for_click, primary_action, score_action_button

    if click_blocked_for_target(target, at, request=request):
        return None
    act = primary_action(target)
    if act and is_toolbar_control(at):
        if score_action_button(act, at) < 0.85:
            return None
    local = [c for c in pool if element_at_point([c], x, y) is c or c is at]
    m = match_ax_strict(target, local) or pick_for_click(target, local, strict=True)
    if not m or m[1] < CLICK_MIN_SCORE:
        m = pick_for_click(target, [at], strict=True)
    if not m or m[1] < CLICK_MIN_SCORE:
        return None
    if click_blocked_for_target(target, m[0], request=request):
        return None
    return m


def click_proved_by_new_text(target: str, before: set[str], after: set[str]) -> bool:
    """A vision click on an icon: new words on screen that match what was asked for count as proof (no picture re-check)."""
    if not PICTURE.search(target) or not before or not after:
        return False
    new = after - before
    if not new:
        return False
    want = {w for w in words(target) if len(w) > 2} or set(words(target))
    if not want:
        return False
    blob = " ".join(new).casefold()
    return any(w.casefold() in blob for w in want)


def validate_resolved_click(
    desc: str,
    found,
    candidates: list[dict],
    request: str,
) -> str:
    """Return a reason to refuse acting on this resolve, or "" if OK."""
    from .click_target import (
        EDITABLE_ROLES,
        click_blocked_for_target,
        is_toolbar_control,
        pick_for_click,
        primary_action,
        score_action_button,
        typing_intent,
    )

    why = forbid_click(desc, request)
    if why:
        return why
    at = element_at_point(candidates, found.x, found.y) if candidates else None
    el = at
    if closes_the_window(el, candidates) and not ASKS_TO_CLOSE.search(request or ""):
        return ("that would close the window or tab itself, which the user did not ask for. To get back to another "
                "tab, click that tab; a pop-up has its own close button: name it by the text beside it.")
    if el is not None and click_blocked_for_target(desc, el, request=request):
        name = candidate_text(el)
        return (
            f"blocked {name!r}: that is not a place to type. "
            'Use @"message field" for typing, or name the exact button.'
        )
    if typing_intent(desc) and el is not None and el.get("role") not in EDITABLE_ROLES:
        if el.get("role") in ("AXButton", "AXComboBox", "AXMenuButton", "AXPopUpButton", "AXLink"):
            return (
                f"blocked {candidate_text(el)!r}: use the multiline message field "
                '(e.g. click @"message field"), not a menu or button.'
            )
    act = primary_action(desc)
    if act and el is not None and candidate_text(el).strip() and is_toolbar_control(el):  # (an unnamed icon: no say)
        if score_action_button(act, el) < 0.85:
            return (
                f"that control is {candidate_text(el)!r}, not {act}. Name the one you mean by its exact on-screen "
                "words (add \"near …\" when there are several)."
            )
    if found.via.startswith("grounder"):
        if found.score < GROUNDER_MIN_SCORE:
            return "vision match was too weak; read() and use the exact accessibility name with @\"…\"."
        if (candidates and "+unlisted" not in found.via and not PICTURE.search(desc)
                and affirm_grounder_point(desc, found.x, found.y, candidates, request=request) is None):
            return "vision pointed at the wrong control; read() and click @\"…\" using the on-screen name."
    elif found.score < CLICK_MIN_SCORE:
        return "match score too low — be more specific (near …, second …, exact label)."
    if candidates and el is not None:
        check = pick_for_click(desc, [el], strict=True)
        if not check or check[1] < 0.55:
            toks = set(words(desc))
            name = set(words(candidate_text(el)))
            row = found.via == "ax" and any(  # a column of the very row that was asked for
                c.get("role") in ("AXCell", "AXRow") and _inside_hit(c, found.x, found.y) and toks & set(words(str(c.get("title") or "")))
                for c in candidates)
            if toks and name and not row and not (toks & name) and not any(t in candidate_text(el).casefold() for t in toks if len(t) > 3):
                return (f"{desc!r} isn't on screen now (the closest thing is {candidate_text(el)!r}, a different "
                        "control). If it went away by itself (a picker closes once both dates are picked), check the "
                        "screen and go on; otherwise use the exact name from read().")
    return ""


def hit_at_point(candidates: list[dict], x: int, y: int, label: str) -> bool:
    """After a click, an interactive element at (x,y) should match the intended label."""
    from .click_target import primary_action, score_action_button

    want = {w for w in words(label) if len(w) > 1}
    if not want:
        want = {w for w in words(label)}
    at = element_at_point(candidates, x, y)
    if at is not None:
        name = set(words(candidate_text(at)))
        if want & name:
            return True
        act = primary_action(label)
        if act and score_action_button(act, at) >= 0.85:
            return True
    for c in candidates:
        cx, cy = _centre(c)
        hw = max(c.get("w", 0) / 2, 4) + CLICK_HIT_SLACK_PX
        hh = max(c.get("h", 0) / 2, 4) + CLICK_HIT_SLACK_PX
        if abs(cx - x) > hw or abs(cy - y) > hh:
            continue
        name = set(words(candidate_text(c)))
        if want & name:
            return True
        hint = str(c.get("context_hint") or "").lower()
        if hint and want and any(w in hint for w in want):
            return True
        if any(any(w.startswith(n) or n.startswith(w) for n in name) for w in want if len(w) > 2):
            return True
        # Tab × and unnamed chrome buttons: point is inside a small button on the target.
        if c.get("role") in ("AXButton", "AXMenuButton") and c.get("w", 99) <= 52 and c.get("h", 99) <= 52:
            if _centre(c) == (x, y) or _inside_hit(c, x, y):
                return True
    return False


def _inside_hit(c: dict, x: int, y: int) -> bool:
    bx, by = c.get("x", 0), c.get("y", 0)
    return bx <= x <= bx + c.get("w", 0) and by <= y <= by + c.get("h", 0)


ASKS_TO_CLOSE = re.compile(r"\b(clos\w*|quit|exit|shut|chiud\w*|ferme\w*|cerrar|schlie\S*)\b", re.I)
CAPTION = {"minimise", "minimize", "maximise", "maximize", "restore"}


def closes_the_window(el: dict | None, candidates: list[dict]) -> bool:
    """The x of a window or of a browser's tab (not of something inside the page or app)."""
    name = words(str((el or {}).get("title") or ""))
    if not name or el.get("role") != "AXButton" or not set(name[:1]) & CLOSES:
        return False
    cy, (bar, page) = _centre(el)[1], page_of(candidates)
    if bar is not None and page is not None and cy < bar.get("y", 0):
        return True
    return any(set(words(str(e.get("title") or ""))[:1]) & CAPTION and e.get("role") == "AXButton"
               and abs(_centre(e)[1] - cy) <= 12 for e in candidates)


# Controls that do what can't be taken back, and the words of a request that ask for that: clicked only when asked.
CONSEQUENTIAL = (
    (re.compile(r"^(?:add to (?:cart|basket|bag|trolley)|buy\b|purchase|place (?:the )?order|order now|check ?out|pay\b|"
                r"proceed to (?:checkout|payment))"),
     re.compile(r"\b(buy|purchase|order|check ?out|pay|add\b.{0,40}\b(?:cart|basket|bag|trolley))"), "buy something"),
    (re.compile(r"^(?:close|delete|deactivate|terminate|cancel) (?:my |your |the )?account"),
     re.compile(r"\b(close|delete|deactivate|terminate|cancel)\b.{0,30}\baccount"), "close an account"),
    (re.compile(r"^(?:delete|erase|empty (?:the )?trash|permanently delete)\b"),
     re.compile(r"\b(delete|erase|empty|wipe|get rid|clear|remove|tidy|clean)"), "delete something"),
    (re.compile(r"^(?:un)?subscribe\b"), re.compile(r"\b(?:un)?subscribe"), "change a subscription"),
    (re.compile(r"^(?:sign|log) ?out\b"), re.compile(r"\b(?:sign|log) ?out"), "sign out"),
    (re.compile(r"^(?:send|post|publish|tweet|share)\b(?! feedback form)"),
     re.compile(r"\b(send|post|publish|tweet|share|reply|email|e-mail|message|text|dm)\b"), "send or post something"),
    (re.compile(r"^(?:book|reserve|confirm (?:booking|reservation))\b"), re.compile(r"\b(book|reserv)"), "make a booking"),
)


def consequential(desc: str, request: str) -> str:
    """What the control called `desc` would do that the request doesn't ask for, or ""."""
    low = re.sub(r"^\W+", "", (desc or "").casefold()).strip()
    for control, asked, what in CONSEQUENTIAL:
        if control.search(low) and not asked.search((request or "").casefold()):
            return what
    return ""


def forbid_click(desc: str, request: str) -> str:
    """Block resolving a click to navigation chrome the user did not ask for, or to a control that does what
    can't be taken back (buy, delete, send...) when the request doesn't ask for that."""
    from .click_target import wants_message_field

    low = (desc or "").casefold()
    req = (request or "").casefold()
    what = consequential(desc, request)
    if what:
        return (f"{desc!r} would {what}, and the request doesn't ask for that: leave it alone and do only what was "
                "asked (to get past a pop-up, use its close or \"no thanks\" button).")
    if wants_message_field(desc) or re.search(r"\btype\b.{0,60}\b(?:here|chat|message|composer)\b", req):
        if re.match(r"(?:start |create |open )?(?:a )?new\b", low) and not re.search(r"\bnew\b", req):
            return (
                "that starts something new, and they asked to type in what is open. Use the text field there "
                '(e.g. click @"message field").'
            )
    return ""


def forbid_press(resolved_line: str, request: str) -> str:
    """Block navigation the user did not ask for; return a reason or ""."""
    low = resolved_line.strip().lower()
    if not low.startswith("press "):
        return ""
    key = low.split()[-1]
    if key not in FORBIDDEN_UNLESS_ASKED:
        return ""
    req = (request or "").lower()
    if key in NEW_TAB_KEYS and re.search(r"\bnew tabs?\b", req):
        return ""
    if key in {"ctrl+n", "cmd+n"} and re.search(r"\bnew (?:window|document)\b", req):
        return ""
    return "Skyhand will not open extra tabs or windows unless you asked for that."

# "but don't submit it", "without sending", "never pay": the request rules out what a form's last step does.
HELD_BACK = re.compile(r"\b(?:don'?t|do not|never|not|without|no)\b.{0,25}?\b(submit\w*|send\w*|book\w*|pay\w*|order\w*|"
                       r"buy\w*|purchas\w*|post\w*|publish\w*|confirm\w*|register\w*|sign\w* up|check\w* out|"
                       r"reserv\w*|appl(?:y|ying))\b", re.I)
DOES_IT = re.compile(r"^(?:submit|send|book(?: now)?|pay(?: now)?|place (?:your )?order|order now|buy(?: now)?|purchase|"
                     r"post|publish|confirm(?: booking| order| and pay)?|register|sign up|check ?out|reserve|apply(?: now)?|"
                     r"complete (?:booking|order|purchase))\b", re.I)


def held_back(request: str, *, button: str = "", enter_in_field: bool = False) -> str:
    """The request says not to submit (send, book, pay...): its button is not clicked, and Enter is not pressed in a
    one-line box (where Enter sends the form). Returns why, or ""."""
    m = HELD_BACK.search(request or "")
    if not m:
        return ""
    if button and DOES_IT.match(button.strip(" '\"")):
        return (f"the user said not to {m.group(1).lower()}: {button.strip()!r} would do it. Leave it unclicked; "
                "when everything else is done, finish and say it is ready to send.")
    if enter_in_field and re.match(r"(submit|send|post|publish|appl|register|sign)", m.group(1), re.I):
        # (Enter sends a form; "don't book or pay" is about buttons further on, not a search box's Enter)
        return ("the user said not to submit: Enter in this box would send the form. Press tab to move on, or click "
                "the suggestion you want from its list.")
    return ""
