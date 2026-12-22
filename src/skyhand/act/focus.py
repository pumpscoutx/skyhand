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
    if there():
        return True
    # Still refused: the window in front holds on (one running as administrator, or always on top). It is moved
    # aside, never closed, and the window wanted is brought forward again.
    import os

    if fg and int(fg) != int(hwnd):
        pid, _, cls, _ = _window_info(user32, int(fg))
        if pid != os.getpid() and cls not in SHELL_CLASSES and move_aside(int(fg)):
            user32.keybd_event(0xFF, 0, 2, 0)
            user32.SetForegroundWindow(h)
            user32.BringWindowToTop(h)
    return there()


# Parts of Windows itself: never moved aside (the taskbar, the desktop, Start and the notification panes)
SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "NotifyIconOverflowWindow",
                 "Windows.UI.Core.CoreWindow", "TopLevelWindowForOverflowXamlIsland", "XamlExplorerHostIslandWindow",
                 "ForegroundStaging", "MultitaskingViewFrame", "TaskListThumbnailWnd"}


BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "vivaldi.exe", "firefox.exe", "arc.exe"}


def browser_windows() -> list[int]:
    """The browsers' own windows (titled, not owned by another window, not disabled by a dialog), front to back."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetWindow.restype = wintypes.HWND
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):  # (EnumWindows goes front to back)
        if (user32.IsWindowVisible(h) and user32.GetWindowTextLengthW(h) and not user32.GetWindow(h, 4)
                and user32.IsWindowEnabled(h)):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if process_name(int(pid.value)) in BROWSERS:
                found.append(int(h))
        return True

    user32.EnumWindows(each, 0)
    return found


def _window_info(user32, h) -> tuple[int, str, str, int]:
    """(process id, title, class, extended style) of a top-level window."""
    import ctypes
    from ctypes import wintypes

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
    title, cls = ctypes.create_unicode_buffer(200), ctypes.create_unicode_buffer(100)
    user32.GetWindowTextW(wintypes.HWND(h), title, 200)
    user32.GetClassNameW(wintypes.HWND(h), cls, 100)
    return int(pid.value), title.value, cls.value, int(user32.GetWindowLongW(wintypes.HWND(h), -20)) & 0xFFFFFFFF


def move_aside(h: int) -> bool:
    """Minimize a window that is in the way (never close it: it may hold someone's work, and one click on the
    taskbar brings it back). True when it really went. A window that runs as administrator may refuse the usual
    call, so its own minimize command is tried too."""
    import ctypes
    import time
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.ShowWindowAsync(wintypes.HWND(h), 6)  # SW_MINIMIZE, without waiting on that program
    for _ in range(15):
        if user32.IsIconic(wintypes.HWND(h)) or not user32.IsWindowVisible(wintypes.HWND(h)):
            return True
        time.sleep(0.02)
    user32.PostMessageW(wintypes.HWND(h), 0x0112, 0xF020, 0)  # WM_SYSCOMMAND, SC_MINIMIZE
    for _ in range(15):
        if user32.IsIconic(wintypes.HWND(h)) or not user32.IsWindowVisible(wintypes.HWND(h)):
            return True
        time.sleep(0.02)
    return False


def cover_at(x: float, y: float, looked_at: int = 0) -> tuple[int, str] | None:
    """An always-on-top window of another program over this point (physical pixels), when the program Skyhand
    looked at (process id) is not it: (handle, title). None when the point shows that program, Skyhand itself,
    an ordinary window (the front check deals with those) or a part of Windows."""
    if sys.platform != "win32":
        return None
    import ctypes
    import os
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.WindowFromPoint.argtypes = (wintypes.POINT,)
    user32.GetAncestor.restype = wintypes.HWND
    under = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    root = user32.GetAncestor(under, 2) if under else None  # GA_ROOT
    if not root:
        return None
    pid, title, cls, ex = _window_info(user32, root)
    if pid in (os.getpid(), looked_at) or not looked_at or cls in SHELL_CLASSES or not ex & 0x8:  # WS_EX_TOPMOST
        return None
    return int(root), title or "a window"


def elsewhere(x: float, y: float, looked_at: int = 0) -> str:
    """Where a click at this point (physical pixels) would land, when that is a window of another program than
    the one Skyhand looked at: its title ("" when the point shows that program, Skyhand itself, a part of
    Windows, or nothing is known). A click must land in the window it was meant for, never in one behind or
    beside it that happens to be at that spot."""
    if sys.platform != "win32" or not looked_at:
        return ""
    import ctypes
    import os
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.WindowFromPoint.argtypes = (wintypes.POINT,)
    user32.GetAncestor.restype = wintypes.HWND
    under = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    root = user32.GetAncestor(under, 2) if under else None
    if not root:
        return ""
    pid, title, cls, _ = _window_info(user32, root)
    if pid in (os.getpid(), looked_at) or cls in SHELL_CLASSES or cls.startswith("Skyhand"):
        return ""
    return title or cls or "another window"


def clear_cover(x: float, y: float, looked_at: int = 0) -> str:
    """Move aside an always-on-top window of another program that covers where Skyhand is about to click. Returns
    what happened, for the user ("" when nothing was in the way)."""
    hit = cover_at(x, y, looked_at)
    if hit is None:
        return ""
    h, title = hit
    if move_aside(h):
        return f"minimized “{title[:60]}”, which was in the way (one click on the taskbar brings it back)"
    return f"“{title[:60]}” is in the way and Windows won't let Skyhand move it: move it aside and say it again"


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
