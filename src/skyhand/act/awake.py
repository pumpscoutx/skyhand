"""Keep the screen on while Skyhand is doing a task.

With the screen off, browsers stop drawing their pages (they count every window as covered), so a task left running
while the user steps away would stall on a blank page. Only for the length of a task, the way a video player does it.
"""
from __future__ import annotations

import sys

ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2


def keep_awake(on: bool) -> bool:
    """Ask for the screen to stay on (on=True) or let it sleep again; per thread: call both from the same one."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED if on else 0)
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except Exception:
        return False
