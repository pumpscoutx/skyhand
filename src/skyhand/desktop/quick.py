"""Instant keys: "left", "up up", "press enter", "space" go straight to the window
in front, with no model call, so a game or a slideshow moves the moment you say it.

Anything that is not only key words ("click try again", "left menu") is a normal
request and goes to the brain as before.
"""
from __future__ import annotations

import os
import sys
import threading
import time

# A spoken word -> the key it means.
KEY_WORDS = {
    "left": "left", "right": "right", "up": "up", "down": "down",
    "top": "up", "bottom": "down",
    "enter": "return", "return": "return", "space": "space", "spacebar": "space",
    "escape": "escape", "tab": "tab", "backspace": "delete",
    "pagedown": "pagedown", "pageup": "pageup",
}
# Words around the keys that change nothing: "hey sky, press left and up".
FILLER = {"press", "hit", "go", "move", "and", "then", "the", "key", "arrow", "please", "now", "again",
          "sky", "skye", "hey", "hi", "ok", "okay", "one", "more", "a"}
TIMES = {"twice": 2, "two": 2, "three": 3, "thrice": 3, "four": 4, "five": 5}
MAX_KEYS = 12
GAP_S = 0.06  # between presses: fast, but each move still lands (games animate)


def quick_keys(text: str) -> list[str] | None:
    """The keys to press when the words are only key names, else None."""
    words = "".join(c if c.isalnum() else " " for c in (text or "").lower()).split()
    for two in ("page down", "page up"):  # one key, said as two words
        words = " ".join(words).replace(two, two.replace(" ", "")).split()
    keys: list[str] = []
    saw_key = False
    for w in words:
        if w in KEY_WORDS:
            keys.append(KEY_WORDS[w])
            saw_key = True
        elif w in TIMES and keys:
            keys += [keys[-1]] * (TIMES[w] - 1)
        elif w == "times" or w in FILLER:
            continue
        else:
            return None  # another word: this is a request for the brain
    if not saw_key or len(keys) > MAX_KEYS:
        return None
    return keys


# macOS terminals, by bundle id: instant keys never go there.
MAC_TERMINALS = {"com.apple.Terminal", "com.googlecode.iterm2", "dev.warp.Warp-Stable", "io.alacritty",
                 "com.github.wez.wezterm", "net.kovidgoyal.kitty", "co.zeit.hyper", "com.mitchellh.ghostty"}


class QuickKeys:
    """Presses keys in the window in front, off the event loop."""

    def __init__(self, backend_factory=None, front=None, refusal=None):
        self._backend = None
        self._factory = backend_factory
        self._front = front
        self._refusal = refusal
        self._lock = threading.Lock()

    def _get_backend(self):
        if self._backend is None:
            if self._factory is None:
                from ..act.backends import live_backend

                self._factory = live_backend
            self._backend = self._factory()
        return self._backend

    def why_not(self) -> str | None:
        """Why keys must not be pressed now, or None if they may."""
        from ..act import focus

        if self._front is None and sys.platform == "darwin":
            from ..act.ax import front_app

            pid, bundle = front_app()
            if pid == os.getpid():
                return "Skyhand's own window is in front."
            if bundle in MAC_TERMINALS:
                return "A terminal is in front: keys typed there run as commands."
            return None
        now = (self._front or focus.front_window)()
        if now is None:
            return None
        if len(now) > 2 and now[2] == os.getpid():
            return "Skyhand's own window is in front."
        return (self._refusal or focus.terminal_refusal)("press", now, "")

    def click_element(self, el) -> None:
        """Click a matched element: pressed through accessibility where it can be (macOS; the
        pointer stays where you left it), else a mouse click at its centre."""
        ref = getattr(el, "ref", None)
        if ref is not None and sys.platform == "darwin":
            from ..act.ax import AXElement, press

            if press(AXElement(ref=ref)):
                return
        self.click(el.x + el.w / 2, el.y + el.h / 2)

    def click(self, x: float, y: float) -> None:
        from ..act.events import OSEvent

        with self._lock:
            b = self._get_backend()
            b.post(OSEvent(kind="mouse_move", x=x, y=y))
            b.post(OSEvent(kind="mouse_down", x=x, y=y))
            b.post(OSEvent(kind="mouse_up", x=x, y=y))

    def press(self, keys: list[str]) -> None:
        from ..act.events import OSEvent

        with self._lock:
            b = self._get_backend()
            for i, k in enumerate(keys):
                if i:
                    time.sleep(GAP_S)
                b.post(OSEvent(kind="key_down", key=k))
                b.post(OSEvent(kind="key_up", key=k))


STOP_WORDS = {"stop", "cancel", "enough", "pause", "halt", "abort"}
STOP_FILLER = {"hey", "sky", "skye", "ok", "okay", "please", "now", "it", "that", "that's", "thats", "s",
               "is", "right", "there", "playing", "all", "just"}


def is_stop(text: str) -> bool:
    """ "Stop", "hey Sky, stop it", "that's enough": end the running task now."""
    words = "".join(c if c.isalnum() or c == "'" else " " for c in (text or "").lower()).split()
    return any(w in STOP_WORDS for w in words) and all(w in STOP_WORDS or w in STOP_FILLER for w in words)


# ---------------------------------------------------------------- instant clicks
# "Click try again", "press sign in", "tap Next": when exactly one thing on screen has
# that name, it is clicked at once from the accessibility tree, with no model call.
# Anything unsure (no match, two matches) goes to the model as before.
CLICK_VERBS = {"click", "tap", "press", "hit", "select", "choose", "push"}
_WAKE = {"hey", "hay", "hi", "a", "ok", "okay", "sky", "skye", "ski", "skyhand", "please", "now", "just", "and"}
_LEAD = {"on", "the", "a", "an"}
_TAIL = {"button", "link", "please", "now"}
MAX_TARGET_WORDS = 6
FRESH_S = 1.5  # a screen read this recent is used as is


def _words(text: str) -> list[str]:
    return "".join(c if c.isalnum() or c == "'" else " " for c in (text or "").lower()).split()


def _squash(text: str) -> str:
    return "".join(c for c in (text or "").lower() if c.isalnum())


def click_target(text: str) -> str | None:
    """ "Hey Sky, click try again" -> "try again"; None when it isn't a click on a name."""
    w = _words(text)
    while w and w[0] in _WAKE:
        w = w[1:]
    if len(w) < 2 or w[0] not in CLICK_VERBS:
        return None
    w = w[1:]
    while w and w[0] in _LEAD:
        w = w[1:]
    while w and w[-1] in _TAIL:
        w = w[:-1]
    if not w or len(w) > MAX_TARGET_WORDS:
        return None
    if all(x in KEY_WORDS for x in w):
        return None  # "press enter": a key, not a button
    return " ".join(w)


def find_target(target: str, elements, exact: bool = False) -> object | None:
    """The one element named `target`, or None when there is none or more than one."""
    t = _squash(target)
    if not t:
        return None
    live = [e for e in elements if e.enabled and e.name]

    def one(found):
        spots = {(e.x, e.y, e.w, e.h) for e in found}
        return found[0] if len(spots) == 1 else None  # the same thing reported twice is one thing

    for pool in ([e for e in live if e.actionable], live):
        exact = [e for e in pool if _squash(e.name) == t]
        if exact:
            return one(exact)
    # "sign in" for a button named "Sign in to GitHub": whole words, only one such button
    if len(t) >= 4 and not exact:
        tw = target.split()
        near = [e for e in live if e.actionable and _contains(_words(e.name), tw)]
        if near:
            return one(near)
    return None


def _contains(words: list[str], part: list[str]) -> bool:
    n = len(part)
    return any(words[i:i + n] == part for i in range(len(words) - n + 1))


class ScreenEyes:
    """Reads the window in front on its own thread, ahead of need: reading starts while
    you're still talking, so when you finish the list of what's on screen is ready."""

    def __init__(self, read=None, front=None):
        from concurrent.futures import ThreadPoolExecutor

        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="skyhand-eyes")
        self._read = read
        self._front = front
        self._job = None
        self.snapshot = None  # (time, window handle, elements)

    def _do_read(self):
        if self._read is None:
            self._read = screen_reader()
        now = self._which_window()
        els = self._read()
        self.snapshot = (time.monotonic(), now, els)
        return self.snapshot

    def _which_window(self):
        """What is in front (a window handle, or on macOS the app's process id)."""
        from ..act import focus

        if self._front is None and sys.platform == "darwin":
            from ..act.ax import front_app

            return front_app()[0] or None
        now = (self._front or focus.front_window)()
        return now[0] if now else None

    def prefetch(self) -> None:
        if self._job is not None and not self._job.done():
            return
        if self.snapshot and time.monotonic() - self.snapshot[0] < 0.3:
            return
        self._job = self._pool.submit(self._do_read)

    async def elements(self):
        import asyncio

        handle = self._which_window()
        job = self._job
        if job is not None and not job.done():
            await asyncio.wrap_future(job)
        snap = self.snapshot
        if snap is None or time.monotonic() - snap[0] > FRESH_S or snap[1] != handle:
            snap = await asyncio.get_running_loop().run_in_executor(self._pool, self._do_read)
        return snap[2]


def screen_reader():
    """This system's reader of the named elements in front."""
    if sys.platform == "darwin":
        from ..act.ax import read_front_app

        return read_front_app
    if sys.platform == "win32":
        from ..act.uia_win import read_foreground

        return read_foreground
    return lambda: []


def can_see_screen() -> bool:
    return sys.platform in ("win32", "darwin")
