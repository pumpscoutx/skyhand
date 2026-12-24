"""A one-line text box's editing, as in any chat box: a caret and a selection, words, undo. No drawing here
(win_shell.py draws the pill); this is the part that has to behave exactly like a normal text field."""
from __future__ import annotations

import re

MAX = 2000


def _word_left(t: str, i: int) -> int:
    while i > 0 and t[i - 1].isspace():
        i -= 1
    while i > 0 and not t[i - 1].isspace():
        i -= 1
    return i


def _word_right(t: str, i: int) -> int:
    n = len(t)
    while i < n and not t[i].isspace():
        i += 1
    while i < n and t[i].isspace():
        i += 1
    return i


class LineEdit:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.caret = len(text)
        self.anchor: int | None = None  # the other end of the selection, when there is one
        self._undo: list[tuple[str, int]] = []
        self._redo: list[tuple[str, int]] = []

    # ------------------------------------------------------------ reading
    def selection(self) -> tuple[int, int] | None:
        if self.anchor is None or self.anchor == self.caret:
            return None
        return (min(self.anchor, self.caret), max(self.anchor, self.caret))

    def selected(self) -> str:
        s = self.selection()
        return self.text[s[0]:s[1]] if s else ""

    # ------------------------------------------------------------ changing
    def _save(self) -> None:
        self._undo = (self._undo + [(self.text, self.caret)])[-100:]
        self._redo = []

    def _drop_selection(self) -> bool:
        s = self.selection()
        self.anchor = None
        if not s:
            return False
        self.text = self.text[:s[0]] + self.text[s[1]:]
        self.caret = s[0]
        return True

    def insert(self, s: str) -> None:
        s = re.sub(r"[\r\n\t]+", " ", s)  # one line: pasted lines join with a space
        s = "".join(c for c in s if c >= " ")
        if not s and not self.selection():
            return
        self._save()
        self._drop_selection()
        s = s[: max(0, MAX - len(self.text))]
        self.text = self.text[:self.caret] + s + self.text[self.caret:]
        self.caret += len(s)

    def backspace(self, word: bool = False) -> None:
        if self.selection():
            self._save()
            self._drop_selection()
            return
        if self.caret == 0:
            return
        self._save()
        to = _word_left(self.text, self.caret) if word else self.caret - 1
        self.text = self.text[:to] + self.text[self.caret:]
        self.caret = to

    def delete(self, word: bool = False) -> None:
        if self.selection():
            self._save()
            self._drop_selection()
            return
        if self.caret >= len(self.text):
            return
        self._save()
        to = _word_right(self.text, self.caret) if word else self.caret + 1
        self.text = self.text[:self.caret] + self.text[to:]

    def cut(self) -> str:
        got = self.selected()
        if got:
            self._save()
            self._drop_selection()
        return got

    def undo(self) -> None:
        if self._undo:
            self._redo.append((self.text, self.caret))
            self.text, self.caret = self._undo.pop()
            self.anchor = None

    def redo(self) -> None:
        if self._redo:
            self._undo.append((self.text, self.caret))
            self.text, self.caret = self._redo.pop()
            self.anchor = None

    def clear(self) -> None:
        self.text, self.caret, self.anchor = "", 0, None
        self._undo, self._redo = [], []

    # ------------------------------------------------------------ moving
    def _go(self, i: int, select: bool) -> None:
        if select:
            if self.anchor is None:
                self.anchor = self.caret
        else:
            self.anchor = None
        self.caret = max(0, min(len(self.text), i))

    def left(self, word: bool = False, select: bool = False) -> None:
        s = self.selection()
        if s and not select:
            return self._go(s[0], False)  # an arrow without Shift collapses the selection to its side
        self._go(_word_left(self.text, self.caret) if word else self.caret - 1, select)

    def right(self, word: bool = False, select: bool = False) -> None:
        s = self.selection()
        if s and not select:
            return self._go(s[1], False)
        self._go(_word_right(self.text, self.caret) if word else self.caret + 1, select)

    def home(self, select: bool = False) -> None:
        self._go(0, select)

    def end(self, select: bool = False) -> None:
        self._go(len(self.text), select)

    def select_all(self) -> None:
        self.anchor, self.caret = 0, len(self.text)

    def place(self, i: int, select: bool = False) -> None:
        """A click (or a drag, with select) at character `i`."""
        self._go(i, select)

    def select_word(self, i: int) -> None:
        """A double-click: the word under it."""
        t = self.text
        a = b = max(0, min(len(t), i))
        while a > 0 and not t[a - 1].isspace():
            a -= 1
        while b < len(t) and not t[b].isspace():
            b += 1
        self.anchor, self.caret = a, b
