"""What the floating voice widget shows: the logic, apart from the drawing.

The widget sits at the top centre of the screen: the Skyhand logo glowing in
orange, and a small pill underneath with one line of status and a stop button.
Opening Skyhand shows it and starts listening; it keeps listening, one request
after another, until you stop it (or, if listen_until_stop is off, stay quiet for
`IDLE_S`). Then, with "Hey Sky" on, it hides and waits for "Hey Sky", which brings
it back.
"""
from __future__ import annotations

IDLE_S = 60.0  # when listen_until_stop is off: quiet this long → stop listening (privacy, battery)
DONE_S = 2.5  # how long a finished task's result stays in the pill before "Listening" again
MAX_CHARS = 46


def _tail(text: str, n: int = MAX_CHARS) -> str:
    """The newest words matter most while you speak."""
    text = " ".join(str(text).split())
    if len(text) <= n:
        return text
    tail = text[-(n - 1):]
    if " " in tail[:14]:
        tail = tail.split(" ", 1)[1]
    return "…" + tail


def _clip(text: str, n: int = MAX_CHARS) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


STARTING_S = 30.0  # after opening, the widget shows at once while the microphone starts


def _pill_pinned(snapshot: dict) -> bool:
    """Keep the pill up between messages when the user opened it and asked to listen until Stop."""
    return bool(snapshot.get("pill_open")) and bool((snapshot.get("prefs") or {}).get("listen_until_stop", True))


def orb_view(snapshot: dict, now: float, ended_at: float | None, opened_at: float | None = None) -> dict | None:
    """{mode, text, stop} for the widget, or None when there is nothing to show.

    mode: listening | working | done | failed | error (what the logo does)
    stop: what the stop button does: "task" (stop the task) or "voice" (stop listening).
    ended_at: monotonic time the current task was first seen finished.
    opened_at: when the widget was opened: until listening starts, it says so.
    """
    v = snapshot.get("voice") or {}
    t = snapshot.get("task") or None
    running = bool(t and not t.get("endedAt"))
    listening = bool(v.get("listening"))
    waiting = listening and bool(v.get("waiting"))  # only for "Hey Sky": nothing to show
    if running:
        if listening and not waiting and v.get("text") and not v.get("final") and not t.get("confirm"):
            # Talking while it works ("left", "...and play the first one"): your words, as you say them.
            return {"mode": "listening", "text": _clip(_tail(v["text"]), 60), "stop": "task"}
        if t.get("confirm"):
            text = "Needs your OK"
        else:
            text = t.get("phase") or "Working"
            if text in {"Starting", "Thinking"} and t.get("text"):
                text = _clip(t["text"])
        return {"mode": "working", "text": _clip(text), "stop": "task"}
    if t and ended_at is not None and now - ended_at < DONE_S:
        ok = t.get("status") == "done"
        if ok:
            text = t.get("summary") or "Done"
        elif t.get("status") == "stopped":
            text = "Stopped"
        else:
            text = f"Couldn't finish: {t['error']}" if t.get("error") else (t.get("phase") or "Couldn't finish")
        pin = _pill_pinned(snapshot)
        return {"mode": "done" if ok else "failed", "text": _clip(text),
                "stop": "voice" if (listening or pin) else "close"}
    if v.get("error") and not listening:
        return {"mode": "error", "text": _clip(v["error"]), "stop": "close"}
    pin = _pill_pinned(snapshot)
    if not listening or waiting:
        if opened_at is not None and now - opened_at < STARTING_S:
            return {"mode": "listening", "text": v.get("hint") or "Getting ready…", "stop": "voice"}
        if pin:
            return {"mode": "listening", "text": "Tap pill to type · speak anytime", "stop": "voice"}
        return None
    if v.get("text"):
        text = _tail(v["text"])
    elif v.get("preparing"):
        text = v.get("hint") or "Getting voice ready…"
    elif v.get("hint"):
        text = _first_sentence(v["hint"])
    else:
        text = "Tap pill to type · speak anytime"
    return {"mode": "listening", "text": _clip(text, 60), "stop": "voice"}


def _first_sentence(text: str) -> str:
    """A hint's first sentence: the pill has one line ("...isn't picking up any sound.")."""
    head = str(text).split(". ", 1)[0]
    return head if head.endswith((".", "?", "!")) else head + "."


def idle_too_long(snapshot: dict, quiet_since: float, now: float) -> bool:
    """Listening, nothing running, and no new words or task for IDLE_S
    (`quiet_since`: the last time either changed).

    When listen_until_stop is on (default), the pill stays until the user taps Stop."""
    prefs = snapshot.get("prefs") or {}
    if prefs.get("listen_until_stop", True):
        return False
    v = snapshot.get("voice") or {}
    t = snapshot.get("task") or None
    running = bool(t and not t.get("endedAt"))
    return bool(v.get("listening")) and not running and now - quiet_since >= IDLE_S
