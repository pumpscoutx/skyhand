"""Multi-turn pill chat: continue the same on-screen task across utterances."""
from __future__ import annotations

import re
import time

_CONTINUE = re.compile(
    r"^(?:(?:hey|ok|okay)\s+)?(?:sky(?:hand)?[,\s]+)?(?:please\s+|can you\s+)?"
    r"(?:continue|keep going|go on|carry on|finish(?:\s+it)?|next step|do the rest|complete it|"
    r"you finish|take it from here|finish the job)\b",
    re.I,
)
_STEP = re.compile(r"^(?:click|tap|press|scroll|select|choose|type|move)\b", re.I)
_CHAIN = re.compile(r"^(?:now|next|then|also)\s+", re.I)
_AFTER = re.compile(
    r"\b(?:after (?:you(?:'ve| have)? )?(?:done|finish(?:ed)?|that)|once (?:you(?:'ve| have)? )?"
    r"(?:done|finished|that)|when (?:you(?:'re| are)? )?done|then (?:do|click|type|open|download|go)|"
    r"and then|before you (?:stop|finish))\b",
    re.I,
)
_NEW_GOAL = re.compile(
    r"\b(?:download|save (?:the|this)|open|go to|launch|search for|find me|look up|create|send|"
    r"email|write a|post|upload|install|navigate|switch to|start a new)\b",
    re.I,
)


# Words that point back at what was just being done: "send it to Sam", "the other one", "do that again", "make it bigger".
_REFERS = re.compile(
    r"\b(?:it|its|it's|that|them|those|there|the same|again|instead|too|as well|"
    r"the (?:other|first|second|third|fourth|last|next|previous|top|bottom|left|right|same|new|old) (?:one|ones|tab|page|file|item|result|video|song|link|button|window)?|"
    r"(?:this|that|another|one more|the other) one)\b",
    re.I,
)
# A correction or a change to what was just done: "no, the blue one", "actually make it 5", "bigger", "a bit louder".
_TWEAK = re.compile(
    r"^(?:(?:no|nope|not that|wrong|wait|actually|instead|oops|sorry)\b|"
    r"(?:and|also|plus|what about|how about|but)\b|"
    r"(?:a (?:bit|little|lot) )?(?:bigger|smaller|larger|louder|quieter|softer|faster|slower|higher|lower|darker|lighter|"
    r"brighter|longer|shorter|more|less|up|down|back|undo)\b)",
    re.I,
)
THREAD_S = 600.0  # after ten quiet minutes a request is a new one, whatever its words


def is_follow_up(text: str, hold: dict | None) -> bool:
    """True only when the user is extending the current on-screen task, not starting a new one."""
    raw = (text or "").strip()
    if not raw:
        return False
    thread = (hold or {}).get("pill_thread")
    if thread and time.monotonic() - thread.get("t", time.monotonic()) > THREAD_S:
        thread = None
    if thread and (hold or {}).get("sky_asked"):
        return True  # Sky asked something: this is the answer
    if _CONTINUE.match(raw):
        return bool(thread)
    if thread and _AFTER.search(raw):
        return True
    if _STEP.match(raw) and thread:
        if _NEW_GOAL.search(raw):
            return False
        return True
    if thread and _CHAIN.match(raw):
        return not _NEW_GOAL.search(raw)
    if thread and (_TWEAK.match(raw) or _REFERS.search(raw)) and len(raw.split()) <= 14:
        return True  # short, and about what was just being done (a new goal names its own thing in full)
    return False


def prepare(text: str, hold: dict) -> tuple[str, bool]:
    """Expand a pill utterance; return (model text, is_follow_up). Updates pill_thread when new."""
    raw = (text or "").strip()[:2000]
    if not raw:
        return raw, False
    follow = is_follow_up(raw, hold)
    answer = follow and bool(hold.get("sky_asked"))
    hold.pop("sky_asked", None)
    if follow:
        goal = (hold.get("pill_thread") or {}).get("goal") or ""
        goal = goal.strip()
        said = (hold.get("pill_thread") or {}).get("said") or ""
        merged = (
            f"[Continue the task on screen. Original goal: {goal[:800]}]\n"
            + (f"You asked: {said[:300]}\nThe user answers: {raw}\n" if answer else f"User now: {raw}\n")
            +
            "Call read(), then act with precise clicks and keys. Do not restart navigation unless asked."
        )
        hold["_pill_raw"] = raw
        if hold.get("pill_thread"):
            hold["pill_thread"]["t"] = time.monotonic()
        return merged, True
    hold["pill_thread"] = {"goal": raw[:800], "t": time.monotonic()}
    hold["_pill_raw"] = raw
    return raw, False