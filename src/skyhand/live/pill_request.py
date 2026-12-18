"""Multi-turn pill chat: continue the same on-screen task across utterances."""
from __future__ import annotations

import re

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


def is_follow_up(text: str, hold: dict | None) -> bool:
    """True only when the user is extending the current on-screen task, not starting a new one."""
    raw = (text or "").strip()
    if not raw:
        return False
    thread = (hold or {}).get("pill_thread")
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
    return False


def prepare(text: str, hold: dict) -> tuple[str, bool]:
    """Expand a pill utterance; return (model text, is_follow_up). Updates pill_thread when new."""
    raw = (text or "").strip()[:2000]
    if not raw:
        return raw, False
    follow = is_follow_up(raw, hold)
    if follow:
        goal = (hold.get("pill_thread") or {}).get("goal") or ""
        goal = goal.strip()
        merged = (
            f"[Continue the task on screen. Original goal: {goal[:800]}]\n"
            f"User now: {raw}\n"
            "Call read(), then act with precise clicks and keys. Do not restart navigation unless asked."
        )
        hold["_pill_raw"] = raw
        return merged, True
    hold["pill_thread"] = {"goal": raw[:800]}
    hold["_pill_raw"] = raw
    return raw, False