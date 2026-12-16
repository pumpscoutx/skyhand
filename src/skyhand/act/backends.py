"""Pick the input backend and the user-input monitor for this OS."""
from __future__ import annotations

from ..osinfo import IS_WINDOWS


def live_backend():
    """The backend that really injects input on this machine."""
    if IS_WINDOWS:
        from .win32 import Win32Backend

        return Win32Backend()
    from .quartz import QuartzBackend

    return QuartzBackend()


def input_monitor(killswitch, on_user_input=None, on_kill=None):
    """An unstarted monitor: user input pauses the agent, Esc x2 kills it."""
    if IS_WINDOWS:
        from .interrupt_win import WinUserInputMonitor

        return WinUserInputMonitor(killswitch, on_user_input, on_kill)
    from .interrupt import UserInputMonitor

    return UserInputMonitor(killswitch, on_user_input, on_kill)
