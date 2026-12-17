"""Instant keys: "left", "up up", "press enter", "space" go straight to the window
in front, with no model call, so a game or a slideshow moves the moment you say it.

Anything that is not only key words ("click try again", "left menu") is a normal
request and goes to the brain as before.
"""
from __future__ import annotations

import os
import threading
import time

# A spoken word -> the key it means.
KEY_WORDS = {
    "left": "left", "right": "right", "up": "up", "down": "down",
    "top": "up", "bottom": "down",
    "enter": "return", "return": "return", "space": "space", "spacebar": "space",
    "escape": "escape", "tab": "tab", "backspace": "delete",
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

        now = (self._front or focus.front_window)()
        if now is None:
            return None
        if len(now) > 2 and now[2] == os.getpid():
            return "Skyhand's own window is in front."
        return (self._refusal or focus.terminal_refusal)("press", now, "")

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
