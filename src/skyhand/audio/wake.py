""""Hey Sky": the wake phrase, checked on this computer.

While Skyhand waits for its name, speech is only turned into words by the
on-device recognizer and compared with the phrase here: nothing is sent to a
model and nothing is shown. Only what comes after "Hey Sky" becomes a request.

"Hey Sky" on its own wakes Skyhand for `FOLLOW_S`: the next thing you say is
the request. The recognizer sometimes hears "sky" as "skye", "ski" or
"skype", and "hey" as "hi" or "a", so those count too.
"""
from __future__ import annotations

import time
from typing import Callable

FOLLOW_S = 8.0  # "Hey Sky" alone: how long Skyhand waits for the request
_GREETING = {"hey", "hay", "hi", "high", "hei", "heh", "a", "ok", "okay", "hello", "yo"}
_NAME = {"sky", "skye", "skies", "ski", "skype", "skyhand", "skai"}
_FILLER = {"um", "uh", "er", "erm", "so", "oh", "and", "well"}


def _words(text: str) -> list[str]:
    return "".join(c if c.isalnum() or c in " '" else " " for c in text.lower()).split()


def split_wake(text: str) -> tuple[bool, str]:
    """(said the wake phrase, the words after it)."""
    words = _words(text)
    i = 0
    while i < len(words) and i < 2 and words[i] in _FILLER:
        i += 1
    rest: list[str] | None = None
    if i + 1 < len(words) and words[i] in _GREETING and words[i + 1] in _NAME:
        rest = words[i + 2:]
    elif i < len(words) and words[i] == "skyhand":
        rest = words[i + 1:]
    if rest is None:
        return False, ""
    if rest[:1] == ["hand"]:  # "hey sky hand"
        rest = rest[1:]
    # Keep the request as the recognizer wrote it (case, punctuation), minus the phrase.
    original = text.split()
    return True, " ".join(original[len(original) - len(rest):]) if rest else ""


class WakeGate:
    """Decides which words are a request.

    direct: every utterance is a request (you opened Skyhand or pressed the talk
    key). Otherwise only words after "Hey Sky" are, or anything said within
    FOLLOW_S of "Hey Sky" on its own.
    """

    def __init__(self, direct: bool = False, on_wake: Callable[[], None] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.direct = direct
        self.on_wake = on_wake
        self.clock = clock
        self.follow_until = 0.0
        self._awake = False  # this utterance is a request

    def begin(self) -> None:
        """A new utterance starts."""
        self._awake = self.direct or self.clock() < self.follow_until

    def words(self, text: str) -> str | None:
        """The request in the words so far, or None while they aren't one."""
        if self.direct or self._awake:
            found, rest = split_wake(text)
            return rest if found else text
        found, rest = split_wake(text)
        if not found:
            return None
        self._awake = True
        if self.on_wake:
            self.on_wake()
        return rest

    def final(self, text: str) -> str | None:
        """The request in a finished utterance, or None."""
        request = self.words(text)
        self._awake = False
        if request is None:
            return None
        if not request.strip():
            self.follow_until = self.clock() + FOLLOW_S  # "Hey Sky" alone: listen for the request
            return None
        self.follow_until = 0.0
        return request
