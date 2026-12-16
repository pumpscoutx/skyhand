"""Which app is in front, so clicks and keys only go where Skyhand looked.

Each screenshot records the window in front (handle, title, process) when it was
taken. Before a click, drag, typing or a key press, Skyhand checks that the same
app is still in front. Two things count as "the same":
  - the window or its app (process) from the screenshot: a dialog or a new window
    of that app is fine;
  - the app that came to the front right after Skyhand's own last action (its
    click or launch brought it forward).
Anything else (an app that closed, a pop-up from another program, a window you
switched to) refuses the action and the model looks again. Windows only for
now; elsewhere `front_window` returns None and nothing is checked.
"""
from __future__ import annotations

import sys

GUARDED = {"click", "double", "drag", "stroke", "type", "press", "hold"}  # land in whatever is in front
FOCUS_MOVERS = {"click", "double", "drag", "stroke", "launch", "press", "type", "hold"}  # ours; may bring an app forward

Front = tuple  # (handle, title, process id)


def front_window() -> Front | None:
    """(handle, title, process id) of the window in front, or None where unknown."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    h = int(user32.GetForegroundWindow() or 0)
    if not h:
        return None
    buf = ctypes.create_unicode_buffer(200)
    user32.GetWindowTextW(h, buf, 200)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return h, buf.value, int(pid.value)


def _same(a: Front, b: Front) -> bool:
    return a[0] == b[0] or (len(a) > 2 and len(b) > 2 and a[2] == b[2] and a[2] != 0)


def blocked(seen: Front | None, now: Front | None, own: Front | None = None) -> str | None:
    """Why the action must not run now, or None if it may.

    seen: what was in front in the screenshot the model acted on.
    now: what is in front right now.
    own: what was in front right after Skyhand's own last action since that screenshot (None if none).
    """
    if seen is None or now is None or _same(now, seen) or (own is not None and _same(now, own)):
        return None
    title = now[1] or "another window"
    return (f"“{title[:60]}” is in front now, not the window in your screenshot, so this wasn't done. "
            "Look at the new screenshot first.")
