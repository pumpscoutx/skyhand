"""Clicking the thing meant on a crowded screen: names the model made up, pop-ups in the way, look-alike buttons.

Plain code over the controls already read: no model call, no waiting.
"""
from __future__ import annotations

import re

# Words that mean the same on a button ("Plus button" is the "Add adult" button; an "X" closes).
SAME_MEANING = [
    {"add", "plus", "increase", "increment", "more", "+"},
    {"remove", "minus", "decrease", "decrement", "fewer", "less", "-", "−"},
    {"close", "x", "×", "✕", "dismiss", "exit"},
    {"next", "forward", "right", "›", "→", "▶"},
    {"previous", "prev", "back", "left", "‹", "←", "◀"},
    {"ok", "okay", "confirm", "apply", "done"},
    {"search", "find", "magnifier", "magnifying"},
    {"menu", "hamburger", "navigation"},
    {"settings", "preferences", "options", "gear", "cog"},
    {"delete", "trash", "bin"},
]
# What a made-up name says about the thing, not which thing ("the Plus button", "Add icon").
FILLER = {"the", "a", "an", "button", "btn", "icon", "link", "control", "arrow", "sign", "symbol", "tab", "of", "on",
          "in", "for", "to", "aria", "label", "labelled", "named", "called"}
# Extra words that make a guessed name a different, consequential thing: "Close" is never "Close account", "Plus"
# never "Add to cart". Such a control is clicked only when asked for by its own words.
CONSEQUENTIAL = re.compile(r"^(account|profile|subscription|membership|plan|order|orders|payment|purchase|card|cart|"
                           r"basket|checkout|delete|remove|erase|unsubscribe|cancel|sign|log|out|all|everything|data|"
                           r"history|password|friend|follow|block|report|send|post|share|buy|pay|book)$", re.I)
CLICKABLE = {"AXButton", "AXLink", "AXMenuItem", "AXCheckBox", "AXRadioButton", "AXTab", "AXPopUpButton",
             "AXComboBox", "AXMenuButton", "AXTextField", "AXSearchField", "AXCell", "AXIncrementor"}

# A pop-up's buttons, best way out first: the one that declines, closes or waits, never the one that signs up.
OUT_FIRST = re.compile(
    r"^(reject all|reject|decline(?: all)?|refuse(?: all)?|deny|necessary only|only necessary|essential only|"
    r"use necessary cookies only|do not consent|don'?t allow|no,? thanks?|no thank you|not now|maybe later|later|"
    r"skip|continue without\b.*|dismiss|close|×|✕|x)\b", re.I)
OUT_LAST = re.compile(r"\b(accept|agree|allow|subscribe|sign ?up|register|join|install|get the app|download|"
                      r"turn on|enable|consent|yes|continue with)\b", re.I)


def _norm(word: str) -> str:
    w = word.lower()
    for group in SAME_MEANING:
        if w in group:
            return min(group)
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]  # (one word for "adult" and "adults")
    return w


def _key(name: str) -> list[str]:
    raw = re.findall(r"[\w'+\-−×✕›‹→←▶◀]+", name.lower())
    return [_norm(w) for w in raw if w not in FILLER]


def _name(e: dict) -> str:
    return re.sub(r"\s+", " ", str(e.get("title") or e.get("label") or "")).strip()


def meant(desc: str, elements: list[dict]) -> list[dict]:
    """The listed controls a name that is not on screen most likely means: every word of it (as a meaning, so
    "plus" finds "Add") is in the control's name. Best first; [] when nothing fits."""
    want = set(_key(desc))
    if not want:
        return []
    from .resolve import _inside, _page_box

    page = _page_box(elements)  # in a browser: its own bar (Back, Forward, Reload) is only taken by its exact name
    hits = []
    for e in elements:
        name = _name(e)
        if e.get("role") not in CLICKABLE or not name or e.get("w", 0) <= 0 or e.get("h", 0) <= 0:
            continue
        if page is not None and not _inside(e, page):
            continue
        have = _key(name)
        if any(CONSEQUENTIAL.match(w) for w in set(have) - want):
            continue  # "Close" alone: not "Close account"
        if want <= set(have):
            hits.append((len(have) - len(want), len(name), e))  # the fewest extra words first
    hits.sort(key=lambda t: t[:2])
    return [e for *_, e in hits]


def hint(desc: str, elements: list[dict]) -> tuple[dict | None, str]:
    """(the one control meant, "") when one fits clearly; (None, "did you mean ...") when several do."""
    hits = meant(desc, elements)
    if not hits:
        return None, ""
    best = [e for e in hits if len(_key(_name(e))) == len(_key(_name(hits[0])))]
    if len(best) == 1:
        return best[0], ""
    names = "; ".join(f'"{_name(e)}" at {round(e["x"] + e["w"] / 2)},{round(e["y"] + e["h"] / 2)}' for e in hits[:3])
    return None, f"{desc!r} isn't a name on screen; it may be one of: {names}. Click the one you mean by that name."


def way_out(buttons: list[dict]) -> list[dict]:
    """A pop-up's buttons, the safest way out first (decline, close), the ones that sign up or accept last."""
    def rank(e: dict) -> tuple:
        name = _name(e)
        return (0 if OUT_FIRST.match(name) else 2 if OUT_LAST.search(name) else 1, len(name))

    return sorted([b for b in buttons if _name(b)], key=rank)
