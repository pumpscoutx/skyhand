"""Where to click: one pipeline for tabs, popups, icons, and crowded screens.

Rules (in order):
  1. Scope to the foreground popup when one is up and the words sound like a dialog action.
  2. Map intent (close tab, ×, dismiss) to the real chrome control.
  3. Match by name/role, then descend from large containers to the leaf button/link/icon inside.
  4. Prefer the smallest clear hit target for icons and duplicate names.
  5. Choose a click point inside the control (not always the bbox centre).
"""
from __future__ import annotations

import re

from .resolve import (BUTTON_ROLES, NEAR, TEXT_ROLES, _centre, candidate_text, describe, exact_matches, match_ax,
                      score_candidate, words)

TAB_CLOSE = re.compile(
    r"\b(?:close|shut)\s+(?:this\s+)?(?:tab|page)\b|\btab\s+close\b|\bclose\s+tab\b",
    re.I,
)
POPUP_HINT = re.compile(
    r"\b(?:dialog|popup|pop[- ]?up|modal|alert|confirm|confirmation|consent|cookie|banner|sheet|"
    r"overlay|prompt|notice|warning)\b",
    re.I,
)
MODAL_ACTION = re.compile(
    r"\b(?:accept|agree|allow|deny|decline|reject|ok(?:ay)?|got it|dismiss|continue|not now|"
    r"maybe later|save|don't save|discard|install|uninstall|yes|no|submit|cancel)\b",
    re.I,
)
CLOSE_WORDS = {"close", "dismiss", "remove"}
DISMISS_NAMES = frozenset({"close", "dismiss", "cancel", "x", "×", "✕", "close tab", "close button"})
ICON_HINT = re.compile(
    r"\b(?:icon|glyph|image|overflow|kebab|meatball|ellipsis|three dots|more options|"
    r"hamburger|menu|gear|cog|settings|star|heart|pin|trash|delete|edit|pencil|"
    r"plus|minus|expand|collapse|chevron|arrow|download|upload|copy|filter|sort)\b",
    re.I,
)
POST_ANCHOR = re.compile(r"\b(?:this|the)\s+(?:post|tweet|thread|video|message|article|card|item)\b", re.I)
MESSAGE_FIELD_HINT = re.compile(
    r"\b(?:chat|composer|message|prompt|input(?:\s+box)?|text(?:\s+box|field)?|reply\s+box|ask\s+box|"
    r"where\s+i(?:'m| am)\s+typing|(?:this\s+)?same\s+chat|this\s+chat|type\s+here|writing\s+here)\b",
    re.I,
)
TYPE_IN_PLACE = re.compile(
    r"\b(?:type|write|enter|paste|say|dictate)\b.{0,100}\b(?:here|(?:this\s+)?same\s+chat|this\s+chat|chat\s+box|"
    r"message|composer|prompt|what\s+i(?:'m| am)\s+typing)\b|"
    r"\b(?:here|(?:this\s+)?same\s+chat|this\s+chat|chat\s+box|message\s+box)\b.{0,100}\b(?:type|write|enter|paste|say)\b",
    re.I,
)
NEW_CHAT_HINT = re.compile(r"\bnew\s+chat\b", re.I)
MODEL_CHROME_HINT = re.compile(
    r"\b(?:composer|new\s+chat|model(?:\s+picker)?|agent(?:\s+mode)?|gpt|claude|sonnet|opus|"
    r"dropdown|pick\s+a\s+model|switch\s+model)\b",
    re.I,
)
EDITABLE_ROLES = frozenset({"AXTextField", "AXTextArea", "AXSearchField", "AXDocument"})

# Toolbar verbs (X, Facebook, LinkedIn, Reddit, YouTube, …). One key per intent; names must not overlap.
ACTION_SYNONYMS: dict[str, frozenset[str]] = {
    "reply": frozenset({"reply", "comment", "comments", "respond", "response", "answers", "replies"}),
    "share": frozenset({"share", "repost", "retweet", "forward", "shared"}),
    "like": frozenset({"like", "favorite", "favourite", "heart", "love", "upvote", "likes"}),
    "dislike": frozenset({"dislike", "downvote"}),
    "bookmark": frozenset({"bookmark", "saved", "readinglist"}),
    "follow": frozenset({"follow", "subscribe", "join"}),
    "view": frozenset({"view", "views", "play", "watch", "listen"}),
    "more": frozenset({"more", "options", "menu"}),
}
ACTION_STOP = frozenset(
    {"the", "a", "an", "on", "in", "of", "to", "at", "for", "this", "that", "it", "post", "tweet",
     "thread", "video", "message", "article", "card", "item", "button", "icon", "click", "tap", "under", "below"},
)

_SMALL_BTN_MAX = 52
_TOOLBAR_BTN_MAX = 80
_LARGE_AREA = 120 * 80  # prefer a child control inside anything bigger than this
_CONTAINER_ROLES = frozenset(
    {"AXGroup", "AXCell", "AXRow", "AXTab", "AXList", "AXDocument", "AXRadioButton", "AXStaticText"},
)
_ACTIONABLE = BUTTON_ROLES | TEXT_ROLES | {"AXImage", "AXCell", "AXRow", "AXMenuBarItem", "AXDisclosureTriangle"}


def wants_message_field(target: str) -> bool:
    return bool(MESSAGE_FIELD_HINT.search(target or ""))


def wants_type_in_place(request: str) -> bool:
    return bool(TYPE_IN_PLACE.search(request or ""))


def spoken_type_payload(request: str) -> str | None:
    """Text the user asked to type from a spoken/typed command (no model)."""
    m = re.search(r'"((?:[^"\\]|\\.)*)"', request or "")
    if m:
        return re.sub(r"\\(.)", lambda e: "\n" if e.group(1) == "n" else e.group(1), m.group(1)).strip()
    m = re.search(r"\b(?:type|write|say|enter|paste)\s+(.+)$", request or "", re.I)
    if not m:
        return None
    rest = m.group(1).strip()
    rest = re.split(r"\s+(?:in|into|here)\b", rest, maxsplit=1, flags=re.I)[0].strip()
    rest = rest.strip("\"'")
    return rest if rest and not rest.lower().startswith(("in ", "into ")) else None


def typing_intent(target: str, request: str = "") -> bool:
    """User wants the chat/message box, not navigation chrome."""
    blob = f"{target or ''} {request or ''}"
    return bool(
        wants_message_field(blob)
        or wants_type_in_place(blob)
        or re.search(r"\b(?:send|submit)\b.{0,40}\b(?:message|chat)\b", blob, re.I),
    )


def click_blocked_for_target(target: str, c: dict, *, request: str = "") -> bool:
    """Chrome that must not be clicked when the user meant a message/composer field."""
    name = candidate_text(c).casefold()
    req = (target or "") + " " + (request or "")
    if NEW_CHAT_HINT.search(name) and not NEW_CHAT_HINT.search(req):
        return True
    if MODEL_CHROME_HINT.search(name) and typing_intent(target, request) and not MODEL_CHROME_HINT.search(req):
        return True
    if typing_intent(target, request):
        role = c.get("role", "")
        if role in ("AXComboBox", "AXMenuButton", "AXPopUpButton", "AXMenuBarItem", "AXMenuItem"):
            return True
        if role in BUTTON_ROLES and role not in EDITABLE_ROLES:
            if MODEL_CHROME_HINT.search(name) or NEW_CHAT_HINT.search(name):
                return True
            # "Composer" toolbar button (not the text area).
            if "composer" in name and role != "AXTextArea":
                return True
    if wants_message_field(target) and c.get("role") == "AXComboBox" and not re.search(r"\bmodel\b", target or "", re.I):
        return True
    if wants_message_field(target) and c.get("role") in BUTTON_ROLES and NEW_CHAT_HINT.search(name):
        return True
    return False


def _field_area(c: dict) -> int:
    return max(0, int(c.get("w", 0))) * max(0, int(c.get("h", 0)))


def match_message_field(target: str, candidates: list[dict]) -> tuple[dict, float] | None:
    """IDE/chat composer: focused text area, not New Chat or the model dropdown."""
    if not wants_message_field(target):
        return None
    pool = [
        c
        for c in candidates
        if c.get("role") in EDITABLE_ROLES and c.get("w", 0) >= 60 and c.get("h", 0) >= 20
        and not click_blocked_for_target(target, c, request=target)
    ]
    if not pool:
        return None
    focused = [c for c in pool if c.get("focused")]
    if focused:
        pick = max(focused, key=_field_area)
        return pick, 0.96
    # Large multiline field low on the panel (Cursor/Slack/Teams-style chat input).
    pool.sort(key=lambda c: (_field_area(c), _centre(c)[1], _centre(c)[0]), reverse=True)
    pick = pool[0]
    if _field_area(pick) >= 80 * 28 or pick.get("role") in ("AXTextArea", "AXDocument"):
        return pick, 0.9
    if re.search(r"\b(?:chat|message|composer|prompt)\b", target or "", re.I):
        return pick, 0.82
    return None


def wants_close_control(target: str) -> bool:
    toks = set(words(target))
    return bool(TAB_CLOSE.search(target) or (toks & CLOSE_WORDS) or toks <= {"x"})


def wants_icon(target: str) -> bool:
    return bool(ICON_HINT.search(target)) or primary_action(target) is not None


def primary_action(target: str) -> str | None:
    """Social/toolbar verb in the description ('reply', 'share', …)."""
    toks = set(words(target))
    best_key, best_n = None, 0
    for key, syns in ACTION_SYNONYMS.items():
        n = len(toks & syns)
        if n > best_n:
            best_key, best_n = key, n
    return best_key


def _action_words(action_key: str) -> frozenset[str]:
    return ACTION_SYNONYMS.get(action_key, frozenset())


def score_action_button(action_key: str, c: dict) -> float:
    """Score how well a control matches one toolbar intent (not another)."""
    if c.get("enabled", True) is False:
        return 0.0
    text = candidate_text(c).casefold()
    if not text:
        return 0.0
    name = set(words(text))
    want = _action_words(action_key)
    if name & want:
        return 1.0
    if any(n.startswith(w) for n in name for w in want if len(w) > 3):  # "Liked", not "Dislike"
        return 0.88
    for key, syns in ACTION_SYNONYMS.items():
        if key == action_key:
            continue
        if name & syns:
            return 0.0
    return 0.0


def _said_first(target: str, pool: list[dict]) -> list[dict]:
    """Controls showing the very word that was said; the others (synonyms) only when none does:
    "Subscribe" is not the Follow button while a Subscribe button is there."""
    said = {w for w in words(target) if w not in ACTION_STOP} & set().union(*ACTION_SYNONYMS.values())
    return [c for c in pool if said & set(words(candidate_text(c)))] or pool


def anchor_phrase(target: str) -> str | None:
    parts = NEAR.split(target, maxsplit=1)
    if len(parts) == 2:
        return parts[1].strip()
    if POST_ANCHOR.search(target):
        return "this post"
    return None


def is_toolbar_control(c: dict) -> bool:
    if c.get("role") not in BUTTON_ROLES | {"AXLink", "AXImage"}:
        return False
    w, h = c.get("w", 0), c.get("h", 0)
    return 0 < w <= _TOOLBAR_BTN_MAX and 0 < h <= _TOOLBAR_BTN_MAX


def _cluster_toolbars(candidates: list[dict]) -> list[tuple[float, list[dict]]]:
    """Rows of small controls (reply / share / like …) keyed by y band."""
    small = [c for c in candidates if is_toolbar_control(c)]
    bands: dict[int, list[dict]] = {}
    for c in small:
        bands.setdefault(int(round(_centre(c)[1] / 10)), []).append(c)
    out: list[tuple[float, list[dict]]] = []
    for band in sorted(bands):
        row = sorted(bands[band], key=lambda c: c.get("x", 0))
        if len(row) < 2:
            continue
        span = row[-1].get("x", 0) + row[-1].get("w", 0) - row[0].get("x", 0)
        if span > 700:
            continue
        out.append((float(band * 10), row))
    return out


def _card_from_toolbar(row: list[dict], candidates: list[dict]) -> dict:
    xs = [c.get("x", 0) for c in row]
    ys = [c.get("y", 0) for c in row]
    ws = [c.get("x", 0) + c.get("w", 0) for c in row]
    hs = [c.get("y", 0) + c.get("h", 0) for c in row]
    top = min(ys) - 220
    bottom = max(hs) + 12
    left = min(xs) - 16
    right = max(ws) + 16
    # Pull in any static text for this post sitting just above the toolbar.
    for c in candidates:
        if c.get("role") != "AXStaticText":
            continue
        cx, cy = _centre(c)
        if left <= cx <= right and top <= cy < min(ys):
            top = min(top, c.get("y", 0) - 8)
    return {"role": "AXGroup", "title": "post", "x": left, "y": top, "w": max(right - left, 40), "h": max(bottom - top, 24)}


def detect_post_cards(candidates: list[dict]) -> list[dict]:
    return [_card_from_toolbar(row, candidates) for _, row in _cluster_toolbars(candidates)]


def _screen_mid_y(candidates: list[dict]) -> float:
    if not candidates:
        return 0.0
    mids = [c.get("y", 0) + c.get("h", 0) / 2 for c in candidates if c.get("h", 0) > 0]
    return sum(mids) / len(mids) if mids else 0.0


def locate_post_card(anchor: str | None, candidates: list[dict]) -> dict | None:
    cards = detect_post_cards(candidates)
    if not cards:
        return None
    if anchor and not POST_ANCHOR.search(anchor):
        m = match_ax(anchor, candidates, threshold=0.45, near=False)
        if m:
            hit = m[0]
            inside = [card for card in cards if _inside_element(hit, card)]
            if len(inside) == 1:
                return inside[0]
            if inside:
                hx, hy = _centre(hit)
                return min(inside, key=lambda c: abs(_centre(c)[0] - hx) + abs(_centre(c)[1] - hy))
    if anchor and (POST_ANCHOR.search(anchor) or anchor.casefold() in ("this post", "the post", "post")):
        return min(cards, key=lambda c: c.get("y", 0))
    card_mid = sum(_centre(c)[1] for c in cards) / len(cards)
    return min(cards, key=lambda c: (abs(_centre(c)[1] - card_mid), c.get("y", 0)))


def match_action_on_card(action_key: str, card: dict, candidates: list[dict], *, strict: bool, target: str = "") -> tuple[dict, float] | None:
    pool = _said_first(target, [c for c in candidates if _inside_element(c, card) and is_toolbar_control(c)])
    scored = [(score_action_button(action_key, c), c) for c in pool]
    scored = [(s, c) for s, c in scored if s >= 0.85]
    if not scored:
        # Toolbar labels often sit in a strip just under the card text.
        band_y = card.get("y", 0) + card.get("h", 0) - 40
        pool = [
            c
            for c in candidates
            if is_toolbar_control(c)
            and abs(_centre(c)[1] - band_y) < 36
            and card.get("x", 0) - 24 <= _centre(c)[0] <= card.get("x", 0) + card.get("w", 0) + 24
        ]
        scored = [(score_action_button(action_key, c), c) for c in pool]
        scored = [(s, c) for s, c in scored if s >= 0.85]
    if not scored:
        return None
    scored.sort(key=lambda sc: (-sc[0], sc[1].get("x", 0)))
    if strict and len(scored) >= 2 and scored[0][0] - scored[1][0] < 0.12:
        return None
    return scored[0][1], scored[0][0]


def match_contextual_action(target: str, candidates: list[dict], *, strict: bool = False) -> tuple[dict, float] | None:
    """'Reply under this post' / 'share on the tweet about …' — toolbar verb + post anchor."""
    action_key = primary_action(target)
    if not action_key:
        return None
    anchor = anchor_phrase(target)
    card = locate_post_card(anchor, candidates)
    if card is not None:
        m = match_action_on_card(action_key, card, candidates, strict=strict, target=target)
        if m:
            return m
    # Unique action on screen (only one Reply button).
    hits = [(score_action_button(action_key, c), c)
            for c in _said_first(target, [c for c in candidates if is_toolbar_control(c)])]
    hits = [(s, c) for s, c in hits if s >= 0.88]
    if strict and len(hits) >= 2:
        hits.sort(key=lambda sc: -sc[0])
        if hits[0][0] - hits[1][0] < 0.15:
            return None
    if len(hits) == 1:
        return hits[0][1], hits[0][0]
    if hits and not strict:
        s, c = max(hits, key=lambda sc: sc[0])
        return c, s
    content = [w for w in words(target) if w not in ACTION_STOP]
    if content:
        m = match_ax(" ".join(content), candidates, 0.6 if strict else 0.5, near=False)
        if m:
            c, s = m
            if score_action_button(action_key, c) >= 0.85:
                return c, max(s, 0.9)
    return None


def _area(c: dict) -> int:
    return max(0, int(c.get("w", 0))) * max(0, int(c.get("h", 0)))


def _inside_point(x: float, y: float, box: dict, pad: int = 2) -> bool:
    return (
        box.get("x", 0) - pad <= x <= box.get("x", 0) + box.get("w", 0) + pad
        and box.get("y", 0) - pad <= y <= box.get("y", 0) + box.get("h", 0) + pad
    )


def _inside_element(inner: dict, outer: dict) -> bool:
    cx, cy = _centre(inner)
    return _inside_point(cx, cy, outer, pad=4)


def _screen_area(candidates: list[dict]) -> int:
    if not candidates:
        return 1
    mx = max(c.get("x", 0) + c.get("w", 0) for c in candidates)
    my = max(c.get("y", 0) + c.get("h", 0) for c in candidates)
    return max(mx * my, 1)


def detect_foreground_modal(candidates: list[dict]) -> dict | None:
    """Likely popup: named dialog/consent, or a compact island that holds several buttons."""
    if not candidates:
        return None
    full = _screen_area(candidates)
    tagged: list[dict] = []
    for c in candidates:
        if _area(c) < 4000:
            continue
        if POPUP_HINT.search(candidate_text(c)):
            tagged.append(c)
    if tagged:
        return min(tagged, key=_area)
    buttons = [b for b in candidates if b.get("role") in BUTTON_ROLES and b.get("enabled", True) is not False]
    best: dict | None = None
    best_key = (1e18, 0)
    for c in candidates:
        area = _area(c)
        if area < 6000 or area > full * 0.55:
            continue
        inner_btns = sum(1 for b in buttons if _inside_element(b, c))
        if inner_btns < 2:
            continue
        key = (area, -inner_btns)
        if key < best_key:
            best_key, best = key, c
    return best


def scoped_pool(target: str, candidates: list[dict]) -> tuple[list[dict], dict | None]:
    """When a popup is in front, search inside it for dialog actions and explicit popup wording."""
    modal = detect_foreground_modal(candidates)
    if modal is None:
        return candidates, None
    if POPUP_HINT.search(target) or MODAL_ACTION.search(target):
        inside = [c for c in candidates if _inside_element(c, modal)]
        if inside:
            return inside, modal
    return candidates, modal


def _inside_band(x: float, y: float, box: dict, pad: int = 6) -> bool:
    return _inside_point(x, y, box, pad=pad)


def close_button_in(container: dict, candidates: list[dict]) -> dict | None:
    """Small close/dismiss on the right edge of a tab, dialog title bar, or card."""
    right = container.get("x", 0) + container.get("w", 0)
    cy = container.get("y", 0) + container.get("h", 0) / 2
    best: dict | None = None
    best_s = 0.0
    for c in candidates:
        if c.get("role") not in BUTTON_ROLES:
            continue
        w, h = c.get("w", 0), c.get("h", 0)
        if w <= 0 or h <= 0 or w > _SMALL_BTN_MAX or h > _SMALL_BTN_MAX:
            continue
        cx, cy2 = _centre(c)
        if abs(cy2 - cy) > max(container.get("h", 24), h) * 0.75 + 6:
            continue
        if cx < container.get("x", 0) - 4 or cx > right + 24:
            continue
        name = candidate_text(c).casefold().strip()
        s = 0.7
        if not name or name in DISMISS_NAMES:
            s += 0.25
        if cx >= right - 22:
            s += 0.2
        if _inside_band(cx, cy2, container, pad=2):
            s += 0.15
        if s > best_s:
            best_s, best = s, c
    return best


def _tab_strip(tabs: list[dict]) -> list[dict]:
    if not tabs:
        return []
    ys = [c.get("y", 0) for c in tabs]
    band = min(ys) + 8
    return [t for t in tabs if t.get("y", 0) <= band + max(t.get("h", 28) for t in tabs)]


def _active_tab(tabs: list[dict]) -> dict | None:
    if not tabs:
        return None
    strip = _tab_strip(tabs)
    if len(strip) == 1:
        return strip[0]
    return max(strip, key=lambda t: (t.get("h", 0), t.get("w", 0)))


def match_tab_close(target: str, candidates: list[dict], threshold: float = 0.65) -> tuple[dict, float] | None:
    if not TAB_CLOSE.search(target):
        return None
    tabs = [c for c in candidates if c.get("role") == "AXTab" and c.get("w", 0) > 0]
    tab = _active_tab(tabs)
    if tab is None:
        top = min((c.get("y", 0) for c in candidates if c.get("h", 0) > 0), default=0)
        tiny = [
            c
            for c in candidates
            if c.get("role") in BUTTON_ROLES
            and c.get("y", 0) <= top + 56
            and c.get("w", 99) <= _SMALL_BTN_MAX
            and c.get("h", 99) <= _SMALL_BTN_MAX
        ]
        btn = close_button_in({"x": 0, "y": top, "w": 4000, "h": 48}, tiny) if tiny else None
        return (btn, 0.9) if btn else None
    btn = close_button_in(tab, candidates)
    if btn:
        return btn, 0.92
    m = match_ax(target, candidates, threshold)
    if m and m[0].get("role") in BUTTON_ROLES:
        return m
    return tab, 0.75


def match_dismiss(target: str, candidates: list[dict]) -> tuple[dict, float] | None:
    if TAB_CLOSE.search(target):
        return None
    toks = [t for t in words(target) if t not in {"the", "a", "an", "button", "icon", "click", "tap"}]
    if not toks or len(toks) > 4:
        return None
    if not (set(toks) & CLOSE_WORDS or set(toks) <= {"x"}):
        return None
    buttons = [c for c in candidates if c.get("role") in BUTTON_ROLES and c.get("w", 0) > 0]
    named = []
    for c in buttons:
        name = candidate_text(c).casefold()
        if name in DISMISS_NAMES or (len(toks) == 1 and toks[0] == "x" and not name and c.get("w", 0) <= _SMALL_BTN_MAX):
            named.append(c)
    if len(named) == 1:
        return named[0], 0.88
    if len(named) > 1:
        if set(toks) <= {"x"}:
            return min(named, key=_area), 0.85
    modal = detect_foreground_modal(candidates)
    if modal and named:
        in_modal = [c for c in named if _inside_element(c, modal)]
        if len(in_modal) == 1:
            return in_modal[0], 0.9
        if len(in_modal) > 1 and set(toks) <= {"x"}:
            return min(in_modal, key=_area), 0.88
    return match_ax(target, candidates, threshold=0.72)


def match_icon_target(target: str, candidates: list[dict], *, strict: bool = False) -> tuple[dict, float] | None:
    """Small buttons/images when the user asked for an icon or a very short control name."""
    act = match_contextual_action(target, candidates, strict=strict)
    if act:
        return act
    toks = [t for t in words(target) if t not in {"the", "a", "an", "click", "tap", "press", "icon", "button"}]
    if not wants_icon(target) and len(toks) > 3:
        return None
    small = [
        c
        for c in candidates
        if c.get("role") in _ACTIONABLE
        and c.get("w", 0) <= _SMALL_BTN_MAX + 12
        and c.get("h", 0) <= _SMALL_BTN_MAX + 12
        and _area(c) > 0
    ]
    if not small:
        return None
    if toks:
        m = match_ax(target, small, threshold=0.55)
        if m:
            return m
    if wants_icon(target) and not strict:  # a guess: never clicked on its own
        # Unnamed chrome icons: smallest plausible control near top chrome or in modal.
        modal = detect_foreground_modal(candidates)
        pool = small
        if modal:
            pool = [c for c in small if _inside_element(c, modal)] or small
        if len(pool) == 1:
            return pool[0], 0.72
    return None


def _descendants(container: dict, candidates: list[dict]) -> list[dict]:
    return [c for c in candidates if c is not container and _inside_element(c, container)]


def refine_to_actionable(chosen: dict, target: str, candidates: list[dict], score: float) -> dict:
    """Don't click the middle of a row/tab/card when a child button/link/icon is what they meant."""
    if _area(chosen) < _LARGE_AREA and chosen.get("role") not in _CONTAINER_ROLES:
        if chosen.get("role") != "AXStaticText":
            return chosen
    kids = _descendants(chosen, candidates)
    if not kids:
        return chosen
    content = [t for t in words(target) if t not in {"the", "a", "an", "icon", "button", "link", "tab"}]
    actionable = [c for c in kids if c.get("role") in _ACTIONABLE and _area(c) > 0]
    if wants_close_control(target):
        btn = close_button_in(chosen, candidates)
        if btn:
            return btn
    if wants_icon(target):
        m = match_icon_target(target, actionable)
        if m:
            return m[0]
    if content:
        scored = [(score_candidate(content, None, c), c) for c in actionable]
        scored = [(s, c) for s, c in scored if s >= max(0.5, score - 0.2)]
        if scored:
            best_s, best_c = max(scored, key=lambda sc: (sc[0], -_area(sc[1])))
            if best_s >= score - 0.15 or _area(best_c) < _area(chosen) // 2:
                return best_c
    if chosen.get("role") == "AXStaticText":
        cx, cy = _centre(chosen)
        near = [
            c
            for c in actionable
            if c.get("role") in BUTTON_ROLES | {"AXLink", "AXImage"}
            and abs(_centre(c)[0] - cx) + abs(_centre(c)[1] - cy) < 120
        ]
        if len(near) == 1:
            return near[0]
    return chosen


def _prefer_modal_tie(cands: list[tuple[float, dict]], modal: dict | None, target: str) -> tuple[dict, float]:
    scored = sorted(cands, key=lambda sc: (-sc[0], _area(sc[1]) if wants_icon(target) else 0))
    if modal is None or len(scored) < 2:
        return scored[0][1], scored[0][0]
    s0, c0 = scored[0]
    s1, c1 = scored[1]
    if s0 - s1 > 0.08:
        return c0, s0
    in0, in1 = _inside_element(c0, modal), _inside_element(c1, modal)
    if in0 and not in1:
        return c0, s0
    if in1 and not in0:
        return c1, s1
    pick = min((c0, c1), key=_area)
    return pick, max(s0, s1)


def _match_ax_safe(target: str, pool: list[dict], threshold: float) -> tuple[dict, float] | None:
    m = match_ax(target, pool, threshold)
    if m and click_blocked_for_target(target, m[0], request=target):
        toks = [t for t in words(target) if t not in ACTION_STOP]
        scored = [(score_candidate(toks, None, c), c) for c in pool]
        scored = [(s, c) for s, c in scored if s >= threshold and not click_blocked_for_target(target, c, request=target)]
        if not scored:
            return None
        scored.sort(key=lambda sc: -sc[0])
        return scored[0][1], scored[0][0]
    return m


def pick_for_click(target: str, candidates: list[dict], *, strict: bool = False) -> tuple[dict, float] | None:
    threshold = 0.68 if strict else 0.5
    pool, modal = scoped_pool(target, candidates)
    for where in (pool, candidates) if modal is not None else (candidates,):
        exact = [c for c in exact_matches(target, where) if not click_blocked_for_target(target, c, request=target)]
        if len(exact) == 1:  # the name as it is on screen: nothing to interpret
            return exact[0], 1.2
        if exact:
            break
    msg = match_message_field(target, pool)
    if msg:
        c, s = msg
        return refine_to_actionable(c, target, candidates, s), s
    ctx = match_contextual_action(target, pool, strict=strict)
    if ctx:
        c, s = ctx
        return refine_to_actionable(c, target, candidates, s), s
    for fn in (match_tab_close, match_dismiss, match_icon_target):
        m = (fn(target, pool, threshold) if fn is match_tab_close
             else fn(target, pool, strict=strict) if fn is match_icon_target else fn(target, pool))
        if m:
            c, s = m
            return refine_to_actionable(c, target, candidates, s), s
    m = _match_ax_safe(target, pool, threshold)
    if not m:
        return None
    c, s = m
    if strict and c.get("role") == "AXTab" and wants_close_control(target):
        btn = close_button_in(c, candidates)
        if btn:
            c, s = btn, max(s, 0.9)
    c = refine_to_actionable(c, target, candidates, s)
    if strict and modal is not None:
        content = [t for t in words(target) if t not in {"the", "a", "an", "click", "tap"}]
        ties = [(score_candidate(content, None, x), x) for x in pool if score_candidate(content, None, x) >= threshold]
        if len(ties) >= 2:
            c, s = _prefer_modal_tie(ties, modal, target)
            c = refine_to_actionable(c, target, candidates, s)
    return c, s


def click_point(target: str, c: dict) -> tuple[int, int]:
    x, y, w, h = c.get("x", 0), c.get("y", 0), c.get("w", 0), c.get("h", 0)
    role = c.get("role", "")
    name = candidate_text(c).casefold()

    if w <= _SMALL_BTN_MAX and h <= _SMALL_BTN_MAX:
        return int(x + w / 2), int(y + h / 2)

    if role in ("AXCheckBox", "AXRadioButton", "AXImage"):
        return int(x + w / 2), int(y + h / 2)

    if role == "AXTab" and (TAB_CLOSE.search(target) or wants_close_control(target)):
        inset = min(14, max(8, w // 8))
        return int(x + w - inset), int(y + h / 2)

    if role not in BUTTON_ROLES and (wants_close_control(target) or name in DISMISS_NAMES):  # its × corner
        inset_x = min(16, max(10, w // 6))
        inset_y = min(14, max(8, h // 4))
        return int(x + w - inset_x), int(y + inset_y)

    return int(x + w / 2), int(y + h / 2)


def found_label(c: dict, target: str) -> str:
    return describe(c)


def grounding_crop_bbox(target: str, candidates: list[dict], frame_w: int, frame_h: int) -> tuple[int, int, int, int] | None:
    """Tight JPEG crop for vision grounding (post card or toolbar row), in frame pixels."""
    if frame_w <= 0 or frame_h <= 0 or not candidates:
        return None
    pad = 20

    def clamp(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int] | None:
        x0 = max(0, x - pad)
        y0 = max(0, y - pad)
        x1 = min(frame_w, x + w + pad)
        y1 = min(frame_h, y + h + pad)
        if x1 - x0 < 48 or y1 - y0 < 32:
            return None
        return x0, y0, x1 - x0, y1 - y0

    card = locate_post_card(anchor_phrase(target), candidates)
    if card is not None:
        return clamp(card.get("x", 0), card.get("y", 0), card.get("w", 0), card.get("h", 0))
    rows = _cluster_toolbars(candidates)
    if rows:
        mid = _screen_mid_y(candidates)
        _, row = min(rows, key=lambda r: abs(r[0] - mid))
        xs = [c.get("x", 0) for c in row]
        ys = [c.get("y", 0) for c in row]
        ws = [c.get("x", 0) + c.get("w", 0) for c in row]
        hs = [c.get("y", 0) + c.get("h", 0) for c in row]
        top = min(ys) - 120
        return clamp(min(xs), top, max(ws) - min(xs), max(hs) - top)
    if primary_action(target):
        act = primary_action(target)
        hits = [c for c in candidates if is_toolbar_control(c) and score_action_button(act, c) >= 0.5]
        if hits:
            xs = [c.get("x", 0) for c in hits]
            ys = [c.get("y", 0) for c in hits]
            ws = [c.get("x", 0) + c.get("w", 0) for c in hits]
            hs = [c.get("y", 0) + c.get("h", 0) for c in hits]
            return clamp(min(xs), min(ys), max(ws) - min(xs), max(hs) - min(ys))
    return None