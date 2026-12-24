"""The finish check's second look: before "not done" is believed, every detail of the request is held against the evidence.

A judge that may only give a number is unsure of long requests (correct work got 0.12); asked to go through the details it
is right, and when something is missing it says what, which is what the model needs to put it right."""
from __future__ import annotations

import asyncio
import re

LOOK_WAIT_S = 12.0
PAGES_CHARS = 3500
FIELD_ROLES = {"AXPopUpButton", "AXTextField", "AXTextArea", "AXComboBox", "AXCheckBox", "AXRadioButton"}
SEEN_LINE = re.compile(r"\s*(AX\w+) '(.*?)'(?: = '(.*)')?\s*$")
HOW = (
    "\n\nTake the request apart into every detail it asks for (each value, each choice, each step). For each detail write one "
    "line of at most 14 words: what was asked, the value the evidence shows for it, then ok or NOT. A value typed or chosen in "
    "an action counts, and replaces what a field showed before; a box or option clicked once counts as chosen; a page's confirmation counts for the whole form that was "
    "sent; what a page simply doesn't repeat is fine. Compare values exactly, times on the same clock (3:15 pm is 15:15, not "
    "14:15). Check a choice (cheapest, latest) against the values shown, and an answer against the text it came from.\n"
    "Then one last line: COMPLETE, or MISSING: and in a few words what was not done, was done differently, or is wrong in the "
    "answer.")


def pages(seen: str, cap: int = PAGES_CHARS) -> str:
    """What the pages said, in reading order and once each: the names stay beside their prices. Fields are left out, as
    what one held before it was filled in reads like a wrong value."""
    out: list[str] = []
    had: set[str] = set()
    for line in (seen or "").splitlines():
        m = SEEN_LINE.match(line)
        if m:
            if m.group(1) in FIELD_ROLES:
                continue
            line = m.group(2) + (f": {m.group(3)}" if m.group(3) else "")
        line = line.strip()
        if line and line not in had:
            had.add(line)
            out.append(line)
    return "\n".join(out)[-cap:]


def verdict(said: str) -> tuple[bool | None, str]:
    """(complete?, what is missing); None when it didn't say either."""
    m = None
    for m in re.finditer(r"\bMISSING\b\W*:\s*(.+)", said or ""):
        pass
    if m is not None:
        return False, " ".join(m.group(1).split()).strip(" *")[:240]
    return (True, "") if re.search(r"^\W*COMPLETE\b", said or "", re.M) else (None, "")


async def look(provider, evidence: str) -> tuple[bool | None, str]:
    from ..types import Message

    async def ask() -> str:
        return "".join([d async for d in provider.stream([Message("user", evidence + HOW)], max_tokens=800)])

    try:
        return verdict(await asyncio.wait_for(ask(), LOOK_WAIT_S))
    except Exception:
        return None, ""
