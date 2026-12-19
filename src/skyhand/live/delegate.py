"""When a spoken request is long enough, the planner loop runs it instead of many live turns."""
from __future__ import annotations

import re

_STEP = re.compile(r"\b(and then|then|after that|finally|next)\b", re.I)
_BULLET = re.compile(r"(?:^|\n)\s*[-*•]\s+", re.M)
_HEAVY = re.compile(
    r"\b(research|find (?:three|two|\d+)|download .{0,40} then|fill .{0,40} (?:and )?save|"
    r"book .{0,40} (?:and )?buy|docs?.{0,20} (?:then|and).{0,20} book)\b",
    re.I,
)


_ASKS = re.compile(r"\b(delegate|use the planner|in the background)\b", re.I)


def asks_to_delegate(text: str) -> bool:
    """The user wants the planner to do it on the side. Everything else, however long, is done live:
    the planner looks at a new screenshot for every step and is several times slower."""
    return bool(_ASKS.search(text or ""))


def should_delegate(text: str) -> bool:
    """True for multi-step requests that cost too many live round-trips."""
    t = re.sub(r"\s+", " ", (text or "").strip())
    if len(t) < 48:
        return False
    steps = len(_STEP.findall(t))
    sentences = len(re.findall(r"[.!?]+", t)) + (1 if t and t[-1] not in ".!?" else 0)
    bullets = len(_BULLET.findall(text or ""))
    if _HEAVY.search(t):
        return True
    if bullets >= 2:
        return True
    if steps >= 2:
        return True
    if steps >= 1 and len(t) > 110:
        return True
    if sentences >= 3 and len(t) > 90:
        return True
    if t.count(".") >= 2 and len(t) > 85:
        return True
    # Comma-chained imperatives: "open X, search Y, buy Z"
    if t.count(",") >= 2 and len(t) > 100 and steps >= 1:
        return True
    return False