"""Typing in the Windows pill: click to type, one character per keystroke."""
from __future__ import annotations

import sys
import types

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows voice widget")


def _win_shell():
    from skyhand.desktop import win_shell

    return win_shell


class _Orb:
    def __init__(self, zones=None, typing=False):
        self.zones = zones or {}
        self.typing = typing
        self.started = 0
        self.typed = []

    def hit(self, x, y):
        return self.zones.get((x, y), "")

    def start_typing(self):
        self.started += 1
        self.typing = True

    def key(self, ch):
        self.typed.append(ch)

    def nav(self, vk):
        return False


def _lp(x: int, y: int) -> int:
    return (y << 16) | (x & 0xFFFF)


def test_pressing_on_the_pill_starts_typing_before_the_mouse_comes_up():
    ws = _win_shell()
    orb = _Orb({(120, 90): "pill"})
    shell = types.SimpleNamespace(orb=orb)
    ws.Shell._orb_msg(shell, None, ws.WM_LBUTTONDOWN, 0, _lp(120, 90))
    assert orb.started == 1 and orb.typing
    # pressing the logo is not the pill
    orb2 = _Orb({(200, 40): "orb"})
    ws.Shell._orb_msg(types.SimpleNamespace(orb=orb2), None, ws.WM_LBUTTONDOWN, 0, _lp(200, 40))
    assert orb2.started == 0 and not orb2.typing


def test_typed_characters_arrive_once_and_held_keys_do_not_repeat_text():
    ws = _win_shell()
    orb = _Orb(typing=True)
    shell = types.SimpleNamespace(orb=orb)

    def char(ch, repeat=1):
        ws.Shell._orb_msg(shell, None, ws.WM_CHAR, ch, repeat | (0x1E << 16))

    char(ord("a"))
    char(ord("a"), repeat=2)  # holding a letter down: no extra a
    char(8, repeat=2)  # holding Backspace still deletes
    char(8, repeat=1)
    char(127)  # Ctrl+Backspace deletes a word
    assert orb.typed == [ord("a"), 8, 8, 127]


def test_key_down_does_not_insert_text_on_top_of_its_character(monkeypatch):
    ws = _win_shell()
    monkeypatch.setattr(ws, "user32", types.SimpleNamespace(DefWindowProcW=lambda *a: 0))
    orb = _Orb(typing=True)
    shell = types.SimpleNamespace(orb=orb)
    ws.Shell._orb_msg(shell, None, 0x0100, 0x41, 1)  # WM_KEYDOWN for "A"
    assert orb.typed == []
    ws.Shell._orb_msg(shell, None, ws.WM_CHAR, ord("a"), 1)
    assert orb.typed == [ord("a")]


def test_characters_are_ignored_when_the_pill_is_not_typing():
    ws = _win_shell()
    orb = _Orb(typing=False)
    ws.Shell._orb_msg(types.SimpleNamespace(orb=orb), None, ws.WM_CHAR, ord("a"), 1)
    assert orb.typed == []
