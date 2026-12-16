""""Hey Sky": the wake phrase, checked on this computer.

While Skyhand waits for its name, speech is only turned into words by the
on-device recognizer and compared with the phrase here: nothing is sent to a
model and nothing is shown. Only what comes after "Hey Sky" becomes a request.

"Hey Sky" on its own wakes Skyhand for `FOLLOW_S`: the next thing you say is
the request. After a request, what you add within `CONTINUE_S` (people pause
mid-sentence) still reaches it. The recognizer sometimes hears "sky" as "skye", "ski" or
"skype", and "hey" as "hi" or "a", so those count too.
"""
from __future__ import annotations

import time
from typing import Callable

FOLLOW_S = 8.0  # "Hey Sky" alone: how long Skyhand waits for the request
CONTINUE_S = 4.0  # after a request: a pause, then more of it, still counts (no second "Hey Sky")
_GREETING = {"hey", "hay", "hi", "high", "hei", "heh", "a", "ok", "okay", "hello", "yo"}
_NAME = {"sky", "skye", "skies", "ski", "skype", "skyhand", "skai"}
_FILLER = {"um", "uh", "er", "erm", "so", "oh", "and", "well"}


def _norm(token: str) -> str:
    return "".join(c for c in token.lower() if c.isalnum() or c == "'")


def split_wake(text: str) -> tuple[bool, str]:
    """(said the wake phrase, the words after it, as the recognizer wrote them)."""
    tokens = text.split()
    # (position in tokens, normalized word) for each real word: punctuation alone is skipped,
    # and "non-stop" stays one word, so the cut lands exactly after the phrase.
    words = [(i, _norm(tok)) for i, tok in enumerate(tokens) if _norm(tok)]
    k = 0
    while k < len(words) and k < 2 and words[k][1] in _FILLER:
        k += 1
    if k + 1 < len(words) and words[k][1] in _GREETING and words[k + 1][1] in _NAME:
        k += 2
    elif k < len(words) and words[k][1] == "skyhand":
        k += 1
    else:
        return False, ""
    if k < len(words) and words[k][1] == "hand":  # "hey sky hand"
        k += 1
    if k >= len(words):
        return True, ""
    rest = " ".join(tokens[words[k][0]:]).lstrip(",.;:!?- ")
    return True, rest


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
        self.follow_until = self.clock() + CONTINUE_S
        return request
