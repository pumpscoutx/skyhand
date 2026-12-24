"""The rules every live action follows, on any site and in any app.

They cost nothing when things go right: they read the element lists Skyhand takes anyway (a few
milliseconds, no model call, no screenshot) and only speak up when an action did not take effect,
the page reports a problem, the same failure is about to be repeated, or an action would abandon
work in progress.

1. Don't abandon the task: no reload, back, leave, discard or address-bar navigation while typed
   input has not been submitted, unless the request asks for it.
2. Check the effect: typed text must show in the field or appear on screen (an address that turns
   into a chip); a message the page shows (an error, an alert) is reported first.
3. Learn from failures: an action that failed twice is not tried a third time; after several
   failures in a row the request stops and the user is told.

Tool-level scope checks live in harness.py (navigation, delegation, finish-without-work, read loops).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# What the page says when something went wrong ("Please specify at least one recipient").
PAGE_PROBLEM = re.compile(
    r"\b(error|failed|invalid|(?:is|are|field) required|required(?=\s*(?:[.!:*)]|$|field|information))|please (?:specify|enter|select|fill|choose|provide|check)|"
    r"can'?t be (?:empty|blank)|must (?:be|have|contain)|not (?:valid|allowed|found|available)|"
    r"try again|declined|denied|missing|incorrect|too (?:short|long)|already (?:exists|taken))\b", re.I)

# A problem is told in text: the name of a button, a link, a picture or a tab is not one.
NOT_A_MESSAGE = re.compile(r"(?:AXButton|AXMenuButton|AXLink|AXImage|AXTab|AXMenuItem|document|image) ")

# Leaving the page or throwing away what was typed.
LEAVE_KEYS = {"ctrl+l", "cmd+l", "alt+d", "f6", "f5", "ctrl+r", "cmd+r", "ctrl+w", "cmd+w", "alt+left", "cmd+["}
LEAVE_BUTTONS = re.compile(r"^\s*(leave(?: page| site)?|discard(?: draft| changes)?|don'?t save|close without saving|"
                           r"reload|refresh|save & close|cancel)\s*$", re.I)
ASKS_TO_LEAVE = re.compile(r"\b(go to|open|navigate|visit|reload|refresh|discard|cancel|close|leave|another|new "
                           r"(?:page|tab|site)|back)\b", re.I)

REPEAT_FAILURES = 2  # an action that failed this often is not tried again as it is
FAILURES_TO_STOP = 6  # failed actions in a row: stop and tell the user


def batch_key(lines: list[str]) -> str:
    """The same intent written slightly differently ("wait 500" added) counts as the same action."""
    keep = [re.sub(r"\s+", " ", l.strip().lower()) for l in lines if not l.strip().lower().startswith("wait")]
    return " | ".join(keep)


def leaves_task(line: str, target_label: str, unsaved: bool, request: str) -> str:
    """Why this line would abandon work in progress, or "" when it is fine."""
    if not unsaved or ASKS_TO_LEAVE.search(request or ""):
        return ""
    low = line.strip().lower()
    verb = low.split(" ", 1)[0]
    if verb == "press" and low.split()[-1] in LEAVE_KEYS:
        return "it would leave or reload the page"
    if verb == "goto":
        return "it would open another page"
    if verb == "click" and LEAVE_BUTTONS.match(re.sub(r"^\S+ '?|'$", "", target_label or "").strip("'")):
        return f"{target_label} would close or discard it"
    return ""


# The site itself stumbled: loading the page once more usually helps, filling it in again does not.
WENT_WRONG = re.compile(r"\b(?:something went wrong|went wrong on our (?:end|side)|(?:couldn'?t|could not|failed to) (?:load|be loaded)|"
                        r"(?:an )?(?:unexpected|internal|server) error)\b", re.I)
def site_of(address: str) -> str:
    """The site (host) in an address-bar line, so one site's failures add up across its pages."""
    value = address.split(" = ", 1)[-1].strip().strip("'\"")
    m = re.match(r"(?:[a-z][a-z0-9+.-]*://)?([^/?#\s]+)", value, re.I)
    return (m.group(1).lower() if m else value)[:100]


RELOAD_HINT = "The site itself stumbled. Press f5 once to load this page again; don't start over or fill it in again."


def page_problems(before: set[str] | None, after: set[str] | None) -> list[str]:
    """Problems the page started reporting after the action (new text only, not ones already there)."""
    if before is None or after is None:
        return []
    out = []
    for line in sorted(after - before):
        if NOT_A_MESSAGE.match(line):
            continue
        text = re.sub(r"^\S+ '|'( = .*)?$", "", line)
        # A problem message is short; a long line is content that scrolled into view (an email
        # preview that happens to say "please check"), not the page answering the action.
        if PAGE_PROBLEM.search(text) and len(text) <= 120 and text.count(",") < 3:
            out.append(text.strip())
    return out[:3]


def text_took(want: str, field_value: str | None, before: set[str] | None, after: set[str] | None) -> bool:
    """Typed text took effect: it is in the field, or it appeared on screen (a chip, a tag, a row)."""
    w = want.strip().lower()
    if not w:
        return True
    if field_value is not None and w in field_value.lower():
        return True
    new = (after or set()) - (before or set())
    return any(w in line.lower() for line in new)


def only_scrolled(before: list[dict] | None, after: list[dict] | None) -> bool:
    """Everything still on the page moved up or down by the same distance: the keys went to the page, not into anything."""
    def places(els):
        page = next((e for e in els or () if e.get("role") == "document"), None)
        out: dict[str, int] = {}
        for e in els or ():
            name = str(e.get("title") or "")
            if len(name) > 2 and e is not page and (page is None or e.get("y", 0) + e.get("h", 0) > page.get("y", 0)):
                out[name] = -1 if name in out else e.get("y", 0)  # (a name used twice says nothing)
        return {k: y for k, y in out.items() if y != -1}

    a, b = places(before), places(after)
    moved = [b[k] - a[k] for k in a if k in b]
    return len(moved) >= 2 and abs(moved[0]) > 8 and max(moved) - min(moved) <= 3


def copied(want: str, role: str, before: set[str] | None, after: set[str] | None) -> bool:
    """A passage the page shows for typing it, typed into the page itself: no field holds it afterwards, and its words
    stood there before. That the page answered (a count, a result, the next passage) is the sign the keys arrived."""
    w = " ".join(want.lower().split())
    return len(w) >= 12 and role in ("AXStaticText", "document") and bool(before) and bool(after) and before != after \
        and any(w[:60] in " ".join(line.lower().split()) for line in before)


@dataclass
class FailureLog:
    """What failed during this request: never the same failure a third time on the same screen
    (once the screen has changed, it may work now), and stop after many in a row."""

    counts: dict[str, tuple[int, str, int | None]] = field(default_factory=dict)  # key -> (times, reason, screen)
    in_a_row: int = 0

    def blocked(self, key: str, screen: int | None = None) -> str:
        """The reason it failed, when it would fail again; "" when it may be tried."""
        n, reason, at = self.counts.get(key, (0, "", None))
        if n >= REPEAT_FAILURES and (screen is None or at is None or screen == at):
            return reason
        return ""

    def failed(self, key: str, reason: str, screen: int | None = None) -> None:
        n = self.counts.get(key, (0, "", None))[0]
        self.counts[key] = (n + 1, reason, screen)
        self.in_a_row += 1

    def worked(self) -> None:
        self.in_a_row = 0

    @property
    def give_up(self) -> bool:
        return self.in_a_row >= FAILURES_TO_STOP


def screen_key(snapshot: set[str] | None) -> int | None:
    """A fingerprint of what the screen shows, to tell "the same screen" from "it changed"."""
    return None if snapshot is None else hash(frozenset(snapshot))
