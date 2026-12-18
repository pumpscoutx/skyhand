"""When a spoken request is long enough, the planner loop runs it instead of many live turns."""
from __future__ import annotations

import re

_STEP = re.compile(r"\b(and then|then|after that|finally)\b", re.I)


def should_delegate(text: str) -> bool:
    """True for multi-step requests that cost too many live round-trips."""
    t = re.sub(r"\s+", " ", (text or "").strip())
    if len(t) < 60:
        return False
    steps = len(_STEP.findall(t))
    if steps >= 2:
        return True
    if steps >= 1 and len(t) > 140:
        return True
    if t.count(".") >= 2 and len(t) > 100:
        return True
    return False