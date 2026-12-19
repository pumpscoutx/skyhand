"""Open an installed app by name, in one step.

Windows: the Start menu's own list (`Get-StartApps`: classic and Store apps
alike), opened through `shell:AppsFolder\\<AppID>`, the way the Start menu
opens them. Listing takes a few seconds, so it is read once in the background
(`preload()`) and kept. macOS: `open -a`.

This replaces "press win, type the name, press return, look again": three
model turns become one command.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time

from ..osinfo import IS_MAC, IS_WINDOWS

_apps: list[tuple[str, str]] | None = None  # (name, AppID)
_loading: threading.Thread | None = None
_lock = threading.Lock()
_NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
# Everyday words for parts of Windows itself. Other apps are known only from the Start menu's list.
ALIASES = {
    "files": "File Explorer", "explorer": "File Explorer", "calc": "Calculator", "cmd": "Command Prompt",
    "windows terminal": "Terminal",
}


def _list_windows() -> list[tuple[str, str]]:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
         "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
        capture_output=True, timeout=30, creationflags=_NO_WINDOW,
    ).stdout.decode("utf-8", "replace")
    rows = json.loads(out or "[]")
    if isinstance(rows, dict):
        rows = [rows]
    return [(r["Name"], r["AppID"]) for r in rows if r.get("Name") and r.get("AppID")]


def preload() -> None:
    """Read the app list in the background (Windows takes ~4 s)."""
    global _loading
    if not IS_WINDOWS:
        return
    with _lock:
        if _apps is not None or (_loading and _loading.is_alive()):
            return
        _loading = threading.Thread(target=_load, daemon=True, name="skyhand-apps")
        _loading.start()


def _load() -> None:
    global _apps
    try:
        apps = _list_windows()
    except Exception:
        apps = []
    with _lock:
        _apps = apps


def installed(wait_s: float = 8.0) -> list[tuple[str, str]]:
    preload()
    t = _loading
    if _apps is None and t is not None:
        t.join(wait_s)
    return list(_apps or [])


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w\s+#]", " ", s.lower()).split())  # keep Notepad++, C#


def find(name: str, apps: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The app a person means by `name`: exact name, then the name the app
    starts with, then every word present. Shortest name wins a tie
    ("Notepad" over "Notepad++ Uninstall")."""
    want = _norm(ALIASES.get(_norm(name), name))
    if not want:
        return None
    by = [(_norm(n), n, a) for n, a in apps]
    for test in (
        lambda n: n == want,
        lambda n: n.startswith(want + " ") or n.startswith(want),
        lambda n: all(w in n.split() for w in want.split()),
    ):
        hits = [(len(n), name_, app) for n, name_, app in by if test(n)]
        hits = [h for h in hits if not re.search(r"\b(uninstall|readme|help|documentation|release notes)\b", h[1].lower())]
        if hits:
            _, name_, app = min(hits)
            return name_, app
    return None


def exact(name: str, apps: list[tuple[str, str]]) -> tuple[str, str] | None:
    """Only a name that is the app's own name (or a known alias): no guessing."""
    want = _norm(ALIASES.get(_norm(name), name))
    return next(((n, a) for n, a in apps if _norm(n) == want), None)


def named(name: str, apps: list[tuple[str, str]] | None = None) -> str | None:
    """The one installed app `name` plainly means, or None: its whole name, or the end of only one
    app's name ("Chrome" for "Google Chrome"; a word several apps share names none of them).
    Never waits for the list."""
    apps = _apps if apps is None else apps
    if not apps:
        return None
    if _norm(name) in ("browser", "web browser", "internet browser"):
        return default_browser(apps)
    hit = exact(name, apps)
    if hit:
        return hit[0]
    want = _norm(ALIASES.get(_norm(name), name))
    if not want:
        return None
    joined = want.replace(" ", "")
    hits = ({n for n, _ in apps if _norm(n).endswith(" " + want)}
            or {n for n, _ in apps if _norm(n).replace(" ", "") == joined})
    return hits.pop() if len(hits) == 1 else None


def default_browser(apps: list[tuple[str, str]]) -> str | None:
    """The app that opens web links on this PC."""
    if not IS_WINDOWS:
        return None
    import winreg

    choice = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, choice) as k:
            prog = winreg.QueryValueEx(k, "ProgId")[0]
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog + r"\Application") as k:
            app = winreg.QueryValueEx(k, "ApplicationName")[0]
    except OSError:
        return None
    hit = exact(app, apps)
    return hit[0] if hit else None


_OPEN = re.compile(r"^\s*(?:(?:hey\s+)?skyhand[,\s]+)?(?:please\s+|can you\s+|could you\s+)*(?:open|launch|start)\s+"
                   r"(?:up\s+)?(?:the\s+|my\s+)?(?P<name>[\w .+'&-]+?)(?:\s+app)?\s*(?:[,.;!?]|\s+(?:and|then|to|so)\b|$)", re.I)


def quick_target(task: str) -> str | None:
    """The app a request opens first, when it plainly starts with one:
    "Open Notepad and write..." -> "Notepad". None unless the list is already
    loaded and the name is exactly an installed app's (Windows)."""
    if not IS_WINDOWS or _apps is None:
        return None
    m = _OPEN.match(task)
    if not m:
        return None
    hit = exact(m.group("name"), _apps)
    return hit[0] if hit else None


WINDOW_WAIT_S = 8.0  # apps that take longer still open; Skyhand just stops waiting
SETTLE_S = 0.6  # a new window needs a moment before it takes typing


def _top_windows() -> set[int]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: set[int] = set()
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(
        lambda h, _: found.add(int(h)) or True if user32.IsWindowVisible(h) else True)
    user32.EnumWindows(proc, 0)
    return found


def _foreground() -> int:
    import ctypes

    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


def _program_name(pid: int) -> str:
    """What a running program calls itself (its file description: "Google Chrome"), or ""."""
    import ctypes
    from ctypes import wintypes

    k32, ver = ctypes.WinDLL("kernel32"), ctypes.WinDLL("version")
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        path, size = ctypes.create_unicode_buffer(520), wintypes.DWORD(520)
        if not k32.QueryFullProcessImageNameW(wintypes.HANDLE(h), 0, path, ctypes.byref(size)):
            return ""
    finally:
        k32.CloseHandle(wintypes.HANDLE(h))
    n = ver.GetFileVersionInfoSizeW(path.value, None)
    if not n:
        return ""
    data, p, ln = ctypes.create_string_buffer(n), ctypes.c_void_p(), wintypes.UINT()
    if not ver.GetFileVersionInfoW(path.value, 0, n, data):
        return ""
    if not ver.VerQueryValueW(data, r"\VarFileInfo\Translation", ctypes.byref(p), ctypes.byref(ln)) or ln.value < 4:
        return ""
    lang, page = (ctypes.c_ushort * 2).from_address(p.value)
    if not ver.VerQueryValueW(data, rf"\StringFileInfo\{lang:04x}{page:04x}\FileDescription", ctypes.byref(p),
                              ctypes.byref(ln)) or not ln.value:
        return ""
    return ctypes.wstring_at(p.value).strip()


def is_window_of(app: str, title: str, program: str) -> bool:
    """Whether a window belongs to `app`: its program says so, or its title is the app's name or ends
    with it ("Report - Word"). A title that only mentions the app doesn't count."""
    want = _norm(app)
    prog = re.sub(r" (?:host|application|launcher)$", "", _norm(program))  # ("Windows Terminal Host")
    title = re.sub("[\u200b-\u200f\u202a-\u202e]", "", title or "").strip()
    if not want:
        return False
    return (prog == want or prog.endswith(" " + want) or _norm(title) == want
            or _norm(re.split("\\s[-\u2013\u2014|]\\s", title)[-1]) == want)


def _running(name: str) -> tuple[int, str] | None:
    """The front-most window of the app called `name`, as (handle, the app's name)."""
    import ctypes
    from ctypes import wintypes

    want = named(name) or ALIASES.get(_norm(name), name.strip())
    user32 = ctypes.windll.user32
    best = 0
    names: dict[int, str] = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        nonlocal best
        h = wintypes.HWND(hwnd)
        if not user32.IsWindowVisible(h):
            return True
        title = _title(int(hwnd))
        if not title or user32.GetWindowLongW(h, -20) & 0x80:  # a tool window is not the app's own
            return True
        cloaked = wintypes.DWORD()  # "visible" but not shown: suspended, or on another desktop
        ctypes.windll.dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value not in names:
            names[pid.value] = _program_name(pid.value)
        if is_window_of(want, title, names[pid.value]):
            best = int(hwnd)
            return False
        return True

    user32.EnumWindows(visit, 0)
    return (best, want) if best else None


def _focus_running(name: str) -> str | None:
    """Bring an already-running app forward (~milliseconds). Returns its name or None."""
    if not IS_WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes

    hit = _running(name)
    if hit is None:
        return None
    user32, h = ctypes.windll.user32, wintypes.HWND(hit[0])
    if user32.IsIconic(h):  # (restoring a maximized window would shrink it)
        user32.ShowWindow(h, 9)
    user32.SetForegroundWindow(h)
    time.sleep(0.12)
    return hit[1]


def _title(hwnd: int) -> str:
    import ctypes

    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def wait_in_front(before: set[int], was_front: int, timeout: float = WINDOW_WAIT_S,
                  front=None, sleep=time.sleep, clock=time.monotonic, name: str = "", title=None) -> bool:
    """After starting an app: wait until its window is the one in front, so typing
    goes there and not into whatever was in front before (or a window the app
    restored from last time). A new window in front counts, and so does one titled
    with the app's name (Store apps like Calculator reuse a host window); any other
    existing one counts only at the end (an app that was already open came forward)."""
    front = front or _foreground
    title = title or _title
    want = name.casefold()
    end = clock() + timeout
    while clock() < end:
        fg = front()
        if fg and (fg not in before or (want and fg != was_front and want in title(fg).casefold())):
            sleep(SETTLE_S)
            return True
        sleep(0.1)
    fg = front()
    return bool(fg and fg != was_front)


def launch(name: str) -> str:
    """Open the app and wait (up to 8 s) for its window to be in front; return the
    name it was found under. Raises LookupError if it isn't installed, or
    TimeoutError if it started but no window of it came to the front."""
    name = name.strip()
    if IS_MAC:
        r = subprocess.run(["open", "-a", name], capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            raise LookupError(f'no app named "{name}"')
        return name
    if not IS_WINDOWS:
        raise LookupError("launch works on Windows and macOS")
    focused = _focus_running(name)
    if focused:
        return focused
    hit = find(name, installed())
    if hit is None:
        raise LookupError(f'no app named "{name}" in the Start menu: open it another way')
    shown, app_id = hit
    before, was_front = _top_windows(), _foreground()
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], creationflags=_NO_WINDOW)
    if not wait_in_front(before, was_front, name=shown):
        raise TimeoutError(f"{shown} was started, but its window hasn't come to the front yet. "
                           "Look at the screen before typing; don't launch it again.")
    return shown


def launch_timed(name: str) -> tuple[str, float]:
    t0 = time.perf_counter()
    return launch(name), (time.perf_counter() - t0) * 1000
