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

import re
import sys

GUARDED = {"click", "double", "drag", "stroke", "type", "press", "hold", "el_type"}  # land in whatever is in front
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


def bring_forward(hwnd: int) -> bool:
    """Make a window the one in front; True only when Windows really did it. Windows refuses a program
    that hasn't had the last input, so on a refusal a key that means nothing is sent first (which counts
    as input), then the front window's input queue is borrowed for a moment. Never "always on top"."""
    if sys.platform != "win32" or not hwnd:
        return False
    import ctypes
    import time
    from ctypes import wintypes

    user32, me = ctypes.windll.user32, ctypes.windll.kernel32.GetCurrentThreadId()
    h = wintypes.HWND(hwnd)
    user32.GetForegroundWindow.restype = wintypes.HWND

    def there() -> bool:
        for _ in range(6):
            if int(user32.GetForegroundWindow() or 0) == int(hwnd):
                return True
            time.sleep(0.01)
        return False

    if user32.IsIconic(h):  # (restoring a maximized window would shrink it)
        user32.ShowWindow(h, 9)
    user32.SetForegroundWindow(h)
    if there():
        return True
    user32.keybd_event(0xFF, 0, 2, 0)  # the release of a key no keyboard has
    user32.SetForegroundWindow(h)
    if there():
        return True
    fg = user32.GetForegroundWindow()
    other = user32.GetWindowThreadProcessId(wintypes.HWND(fg), None) if fg else 0
    joined = bool(other and other != me and user32.AttachThreadInput(me, other, True))
    try:
        user32.SetForegroundWindow(h)
        user32.BringWindowToTop(h)
    finally:
        if joined:
            user32.AttachThreadInput(me, other, False)
    return there()


def _same(a: Front, b: Front) -> bool:
    return a[0] == b[0] or (len(a) > 2 and len(b) > 2 and a[2] == b[2] and a[2] != 0)


# Keys typed into a terminal run as commands. Skyhand sends keys there only when the
# request is about a terminal; anywhere else a terminal in front means the wrong window.
TERMINALS = {"windowsterminal.exe", "wt.exe", "openconsole.exe", "conhost.exe", "cmd.exe", "powershell.exe",
             "pwsh.exe", "mintty.exe", "alacritty.exe", "wezterm-gui.exe", "hyper.exe", "tabby.exe", "warp.exe"}
KEY_VERBS = {"type", "press", "el_type"}
TERMINAL_WORDS = ("terminal", "command prompt", "cmd", "powershell", "shell", "console", "command line", "bash")


def process_name(pid: int) -> str:
    """The executable name of a process ("chrome.exe"), or "" where unknown."""
    if sys.platform != "win32" or not pid:
        return ""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        size = wintypes.DWORD(520)
        if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
    finally:
        k32.CloseHandle(h)


LEAVES_WINDOW = ({"cmd"}, {"option", "tab"})  # Windows key, Alt+Tab: Windows takes them, the terminal gets nothing
FAILED = re.compile(r"\b(denied|error|skipped|busy|refused)\b", re.I)


def failed(status: str) -> bool:
    """Did this action's result line say it didn't run? Words typed or named by the action don't count."""
    return bool(FAILED.search(re.sub(r'"(?:\\.|[^"\\])*"', '""', status)))


def terminal_refusal(verb: str, now: Front | None, task: str, name_of=process_name, keys=()) -> str | None:
    """Why keys must not go to the window in front: it is a terminal and the request isn't about one."""
    if verb not in KEY_VERBS or now is None or len(now) < 3:
        return None
    if verb == "press" and set(keys) in LEAVES_WINDOW:
        return None
    if name_of(now[2]) not in TERMINALS:
        return None
    if any(w in (task or "").lower() for w in TERMINAL_WORDS):
        return None
    title = now[1] or "A terminal"
    return (f"“{title[:60]}” is a terminal: keys typed there run as commands, and this task isn't about a terminal, "
            "so nothing was typed. Bring the right window to the front first (click it, or open it).")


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
