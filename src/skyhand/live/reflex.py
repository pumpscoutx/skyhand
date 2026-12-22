"""Reflexes: what Skyhand does the instant a spoken command is clear, before the model answers.

The words of a request arrive as text while the user is still speaking. When they already make a
complete, harmless command ("open Calculator", "scroll down", "click Sign in", "pause"), Skyhand acts
at once: no waiting for the end-of-speech silence, no model turn. The model hears the same words
and is told what was done, so it only confirms, or carries on with the rest.

Only actions that are safe to get wrong are reflexes: opening and searching, moving around a page,
clicking a link or button whose name is on screen (never one that sends, buys, deletes, submits or
signs out), and the player in front. Everything else waits for the model and its checks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..osinfo import IS_WINDOWS
from . import shortcuts

RISKY = re.compile(r"\b(send|buy|purchase|order|pay|checkout|check out|delete|remove|discard|submit|confirm|post|"
                   r"publish|reply|forward|share|sign out|log ?out|unsubscribe|subscribe|cancel|transfer|install|"
                   r"accept|agree|allow|reset|erase|clear|empty|block|report|upload|download)\b", re.I)
CLICKABLE = {"AXButton", "AXLink", "AXTab", "AXMenuItem", "AXRadioButton", "AXCheckBox", "AXPopUpButton", "AXCell"}
LEAD = r"^(?:(?:hey|ok|okay)\s+)?(?:sky(?:hand)?[,\s]+)?(?:please\s+|can you\s+|could you\s+)*"
TAIL = r"\s*(?:please|now|for me)?[.!?\s]*$"


def _cmd(words: str) -> re.Pattern:
    return re.compile(LEAD + r"(?:" + words + r")" + TAIL, re.I)


# Moving around: key presses every browser and most apps understand.
NAV = [
    (_cmd(r"scroll down|page down|go down|down a bit"), ["press pagedown"], "scrolled down"),
    (_cmd(r"scroll up|page up|go up|up a bit"), ["press pageup"], "scrolled up"),
    (_cmd(r"(?:make |go )?full\s*screen|maximize(?:\s+(?:the\s+)?(?:window|screen))?|exit full\s*screen"),
     ["press f11"], "full screen"),
    (_cmd(r"(?:go |scroll )?(?:to the )?top(?: of the page)?"), ["press home"], "went to the top"),
    (_cmd(r"(?:go |scroll )?(?:to the )?bottom(?: of the page)?"), ["press end"], "went to the bottom"),
    (_cmd(r"go back|back|previous page"), ["press alt+left"], "went back"),
    (_cmd(r"go forward|forward|next page"), ["press alt+right"], "went forward"),
    (_cmd(r"refresh(?: the page)?|reload(?: the page)?"), ["press f5"], "reloaded the page"),
    (_cmd(r"(?:open a )?new tab"), ["press ctrl+t"], "opened a new tab"),
    (_cmd(r"close (?:this )?tab|close tab"), ["press ctrl+w"], "closed the tab"),
    (_cmd(r"next tab|switch tab"), ["press ctrl+tab"], "switched to the next tab"),
    (_cmd(r"previous tab|last tab"), ["press ctrl+shift+tab"], "switched to the previous tab"),
    (_cmd(r"zoom in|bigger"), ["press ctrl+="], "zoomed in"),
    (_cmd(r"zoom out|smaller"), ["press ctrl+-"], "zoomed out"),
]
# Sound and playback. The player meant is the one being looked at (the page or app in front; elsewhere only the one
# thing playing), so these go through the media line, never the keyboard's media keys: Windows sends those to a
# player of its own choosing (another tab's video while the user watches this one). Next and previous track have no
# exact way to the player in front: they are left to the model. Volume up and down are the PC's own sound.
MEDIA = [
    (_cmd(r"pause(?: (?:it|this|that|the (?:video|music|song|audio|podcast|clip)))?(?: (?:video|song|clip))?|stop (?:the )?(?:video|music|song)"),
     ["media pause"], "paused"),
    (_cmd(r"(?:resume|unpause|play)(?: (?:it|this|that|the (?:video|music|song|audio|podcast|clip)))?"),
     ["media play"], "playing"),
    (_cmd(r"unmute(?: (?:it|this|that|the (?:sound|video|audio)))?(?: (?:video|audio|clip|song))?"), ["media unmute"], "unmuted"),
    (_cmd(r"mute(?: (?:it|this|that|the (?:sound|video|audio)))?(?: (?:video|audio|clip|song))?"), ["media mute"], "muted"),
    (_cmd(r"turn (?:it|the volume) up|volume up|louder"), ["press volumeup"] * 3, "volume up"),
    (_cmd(r"turn (?:it|the volume) down|volume down|quieter"), ["press volumedown"] * 3, "volume down"),
]
CLICK = re.compile(LEAD + r"(?:click|press|tap|open|select|go to|choose|hit)\s+(?:on\s+)?(?:the\s+)?['\"]?(?P<name>.+?)['\"]?"
                   r"(?:\s+(?:button|link|tab))?" + TAIL, re.I)


@dataclass
class Reflex:
    kind: str  # "open" | "keys" | "click"
    did: str
    lines: list[str] | None = None
    shortcut: shortcuts.Shortcut | None = None
    point: tuple[int, int] | None = None  # where the named element is (a click needs no second read)
    box: tuple[int, int, int, int] | None = None  # the control at `point`, checked just before the click
    early: bool = True  # may fire before the user has finished speaking


# Longer commands a shorter one may be the start of: the short one waits for the final words.
LONGER = ["scroll up", "scroll down", "scroll to the top", "scroll to the bottom", "go forward",
          "go to the top", "go to the bottom", "next tab", "next page", "next video",
          "turn it up", "turn it down", "zoom in", "zoom out", "full screen", "exit full screen", "new tab"]


def _may_continue(t: str) -> bool:
    n = _norm(t)
    return len(n.split()) < 2 or any(p.startswith(n + " ") for p in LONGER)


def needs_screen(text: str) -> bool:
    """Only a click needs the names on screen; everything else is decided from the words alone."""
    return bool(CLICK.match(re.sub(r"\s+", " ", text or "").strip()))


def _norm(s: str) -> str:
    return re.sub(r"[^\w ]+", "", s.lower()).strip()


def match(text: str, elements: list[dict] | None = None, address: str = "") -> Reflex | None:
    """The reflex for these words on this screen, or None (the model decides)."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t or len(t) > 200:
        return None
    sc = shortcuts.plan(t)
    if sc is not None and not sc.then:  # opening and searching; an email waits for the model's checks
        # First step only while the user is still talking when more of the request is coming (sc.complete is False).
        # Single-step opens wait for the final transcript so a partial site name is not treated as the whole request.
        return Reflex("open", sc.did, shortcut=sc, early=not sc.complete)
    for rx, lines, did in (MEDIA if IS_WINDOWS else []) + NAV:
        if rx.match(t):
            return Reflex("keys", did, lines=list(lines), early=not _may_continue(t))
    m = CLICK.match(t)
    if m and elements:
        want = _norm(m.group("name"))
        if not want or RISKY.search(want):
            return None
        hits = [e for e in elements if e.get("role") in CLICKABLE and e.get("w", 0) > 0
                and _norm(str(e.get("title") or e.get("label") or "")) == want]
        from .resolve import exact_matches

        hits = exact_matches(want, hits)  # (a row and the link in it are one target)
        if len(hits) == 1:  # one clear target by that exact name
            e = hits[0]
            name = str(e.get("title") or e.get("label"))
            from .click_target import click_point

            px, py = click_point(want, e)
            return Reflex("click", f"clicked {name}", lines=[f'click @"{name}"'], early=not _may_continue(t),
                          point=(px, py), box=(e.get("x", 0), e.get("y", 0), e["w"], e.get("h", 0)))
    return None
