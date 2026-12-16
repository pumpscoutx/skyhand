"""Find, start or attach to a Chromium browser (Chrome, Edge, Brave, Chromium)
with its DevTools endpoint on 127.0.0.1.

Skyhand starts the browser with its own profile in ~/.skyhand/browser-profile:
Chrome refuses remote debugging on your everyday profile, and a separate
profile keeps your normal browsing out of the agent's reach. Sign in to sites
there once; it is remembered.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

DEFAULT_PORT = 9222


class BrowserError(RuntimeError):
    pass


def candidates() -> list[str]:
    env = os.environ.get("SKYHAND_BROWSER")
    out = [env] if env else []
    if sys.platform == "win32":
        roots = [os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        for root in filter(None, roots):
            out += [
                rf"{root}\Google\Chrome\Application\chrome.exe",
                rf"{root}\Microsoft\Edge\Application\msedge.exe",
                rf"{root}\BraveSoftware\Brave-Browser\Application\brave.exe",
                rf"{root}\Chromium\Application\chrome.exe",
            ]
    elif sys.platform == "darwin":
        for app in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"):
            exe = app if app != "Brave Browser" else "Brave Browser"
            out += [f"/Applications/{app}.app/Contents/MacOS/{exe}",
                    str(Path.home() / f"Applications/{app}.app/Contents/MacOS/{exe}")]
    else:
        out += [shutil.which(n) or "" for n in
                ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser")]
    return [p for p in out if p]


def find_browser() -> str | None:
    return next((p for p in candidates() if Path(p).is_file()), None)


def endpoint(port: int, timeout: float = 1.0) -> str | None:
    """The browser-level DevTools WebSocket URL, or None if nothing listens."""
    try:
        r = httpx.get(f"http://127.0.0.1:{port}/json/version", timeout=timeout)
        return r.json().get("webSocketDebuggerUrl") if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def profile_dir() -> Path:
    d = Path.home() / ".skyhand" / "browser-profile"
    d.mkdir(parents=True, exist_ok=True)
    return d


def launch(port: int = DEFAULT_PORT, *, url: str = "about:blank", headless: bool = False,
           profile: Path | None = None, exe: str | None = None, wait_s: float = 15.0) -> tuple[str, subprocess.Popen]:
    exe = exe or find_browser()
    if not exe:
        raise BrowserError("no Chrome, Edge, Brave or Chromium found; install one or set SKYHAND_BROWSER to its path")
    args = [
        exe, f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={profile or profile_dir()}", "--no-first-run", "--no-default-browser-check",
        # Keep painting when the window is behind others, so screenshots and
        # timers stay live while you work in another app.
        "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
        "--disable-background-timer-throttling",
    ]
    if headless:
        args += ["--headless=new", "--window-size=1280,800"]
    proc = subprocess.Popen(args + [url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        ws = endpoint(port, timeout=0.5)
        if ws:
            return ws, proc
        if proc.poll() is not None:
            break
        time.sleep(0.15)
    proc.terminate()
    raise BrowserError(
        f"{Path(exe).name} did not open DevTools on port {port}. If that browser is already running "
        "with your normal profile, Skyhand's copy may have handed off to it: quit it or pass --browser-port."
    )


def attach_or_launch(port: int = DEFAULT_PORT, **kw) -> tuple[str, subprocess.Popen | None]:
    """Reuse a browser already listening on `port` (started by Skyhand before,
    or by you with --remote-debugging-port), else start one."""
    ws = endpoint(port)
    if ws:
        return ws, None
    return launch(port, **kw)
