"""Windows support. Pure parts run everywhere; Win32 parts only on Windows.

Nothing here injects real input: SendInput is replaced by a recorder.
"""
from __future__ import annotations

import asyncio
import ctypes
import sys

import pytest

from skyhand.act.events import HeldState, OSEvent, plan_events
from skyhand.act.interrupt import ESC_KEYCODE
from skyhand.act.keys import KEY_CODES
from skyhand.act.keys import WINDOWS_VK as VK
from skyhand.act.quartz import OUR_TAG

try:  # ctypes.wintypes may not import off Windows on every Python
    from skyhand.act.interrupt_win import classify_key, classify_mouse
    from skyhand.act.win32 import normalize_abs, utf16_units
    WIN_IMPORTS = True
except (ImportError, ValueError, AttributeError):
    WIN_IMPORTS = False
needs_win_modules = pytest.mark.skipif(not WIN_IMPORTS, reason="ctypes.wintypes unavailable here")
from skyhand.brain.prompt import SYSTEM_PROMPT, WINDOWS_SWAPS, system_prompt
from skyhand.commands import parse_line
from skyhand.safety.killswitch import KillSwitch

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Win32 API")


# ---------------------------------------------------------------- pure parts
def test_every_named_key_has_a_windows_code():
    named = {k for k in KEY_CODES if len(k) > 1} - {"fn"}  # no Fn key event on Windows
    assert named <= set(VK), named - set(VK)


@needs_win_modules
def test_absolute_coordinates_span_the_virtual_desktop():
    # Two monitors: one left of the primary at x=-1920, 3840x1080 in total.
    assert normalize_abs(-1920, 0, -1920, 0, 3840, 1080) == (8, 30)
    assert normalize_abs(1919, 1079, -1920, 0, 3840, 1080) == (65527, 65505)
    assert normalize_abs(5000, -50, -1920, 0, 3840, 1080) == (65527, 30)  # clamped


@needs_win_modules
def test_text_is_sent_as_utf16_units():
    assert utf16_units("aé") == [0x61, 0xE9]
    assert utf16_units("😀") == [0xD83D, 0xDE00]  # surrogate pair, two units


@needs_win_modules
def test_hooks_ignore_our_own_input_and_spot_escape():
    assert classify_key(0x0100, 0x1B, 0) == ("key_down", ESC_KEYCODE, False)
    assert classify_key(0x0100, 0x41, OUR_TAG) == ("key_down", None, True)
    assert classify_key(0x0101, 0x41, 0) is None  # key up is not a touch
    assert classify_mouse(0x0201, 0) == ("mouse_down", None, False)
    assert classify_mouse(0x0200, OUR_TAG) == ("mouse_move", None, True)
    assert classify_mouse(0x0202, 0) is None  # button up


@needs_win_modules
def test_escape_twice_kills_through_the_windows_monitor():
    from skyhand.act.interrupt_win import WinUserInputMonitor

    killed = []
    m = WinUserInputMonitor(KillSwitch(), on_kill=lambda: killed.append(1))
    m.handle(*classify_key(0x0100, 0x1B, 0), now=10.0)
    m.handle(*classify_key(0x0100, 0x1B, 0), now=10.3)
    assert killed == [1]


def test_windows_prompt_uses_windows_shortcuts():
    assert all(mac in SYSTEM_PROMPT for mac, _ in WINDOWS_SWAPS), "a swap no longer matches the macOS prompt"
    w = system_prompt(windows=True)
    assert "Windows computer" in w and "ctrl+l" in w and "Spotlight" not in w
    assert system_prompt(windows=False) == SYSTEM_PROMPT


# ------------------------------------------------------------- Win32 backend
class Recorder:
    """Stands in for SendInput and records what would have been sent."""

    def __init__(self, backend):
        self.sent: list[tuple] = []
        real = backend.user32

        class Fake:
            def __getattr__(_, name):
                return getattr(real, name)

            def SendInput(_, n, arr, size):  # noqa: N802
                for i in range(n):
                    inp = arr[i]
                    if inp.type == 0:
                        self.sent.append(("mouse", inp.mi.dwFlags, inp.mi.mouseData, inp.mi.dwExtraInfo))
                    else:
                        self.sent.append(("key", inp.ki.wVk, inp.ki.wScan, inp.ki.dwFlags, inp.ki.dwExtraInfo))
                return n

            def GetCursorPos(_, p):
                p._obj.x, p._obj.y = -1, -1
                return 1

        backend.user32 = Fake()


@pytest.fixture
def win():
    if sys.platform != "win32":
        pytest.skip("Win32 API")
    from skyhand.act.win32 import Win32Backend

    b = Win32Backend()
    return b, Recorder(b)


@windows_only
def test_input_struct_matches_the_win32_abi():
    from skyhand.act.win32 import INPUT

    assert ctypes.sizeof(INPUT) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)


@windows_only
def test_click_moves_then_presses_and_every_event_is_tagged(win):
    b, rec = win
    b.post(OSEvent("mouse_down", 100, 200, button="right"))
    b.post(OSEvent("mouse_up", 100, 200, button="right"))
    flags = [s[1] for s in rec.sent]
    assert flags[0] & 0x8001 == 0x8001  # absolute move first
    assert 0x0008 in flags and 0x0010 in flags  # right down, right up
    assert all(s[-1] == OUR_TAG for s in rec.sent)


@windows_only
def test_shortcut_holds_ctrl_around_the_key(win):
    b, rec = win
    for e in plan_events(parse_line("press ctrl+l"), None, HeldState()):
        b.post(e)
    keys = [(s[1], bool(s[3] & 0x2)) for s in rec.sent]
    assert keys == [(0xA2, False), (0x4C, False), (0x4C, True), (0xA2, True)]


@windows_only
def test_shifted_character_adds_and_releases_shift(win):
    b, rec = win
    b.post(OSEvent("key_down", key="+"))
    b.post(OSEvent("key_up", key="+"))
    vks = [(s[1], bool(s[3] & 0x2)) for s in rec.sent]
    if b.vk_for("+")[1]:  # US layout: + is shift+=
        assert vks[0] == (0xA0, False) and vks[-1] == (0xA0, True)


@windows_only
def test_type_sends_unicode_and_newline_as_return(win):
    b, rec = win
    b.post(OSEvent("unicode", text="hi\n"))
    unicode_scans = [s[2] for s in rec.sent if s[3] & 0x4]
    assert unicode_scans == [ord("h"), ord("h"), ord("i"), ord("i")]
    assert [s[1] for s in rec.sent if not s[3] & 0x4] == [0x0D, 0x0D]


@windows_only
def test_scroll_down_is_a_negative_wheel(win):
    b, rec = win
    evs = plan_events(parse_line("scroll 10 10 0 120"), _identity_mapping(), HeldState())
    for e in evs:
        b.post(e)
    wheel = [s for s in rec.sent if s[1] == 0x0800]
    assert wheel and ctypes.c_int32(wheel[0][2]).value < 0


def _identity_mapping():
    from skyhand.act.mapping import Mapping

    return Mapping(shot_w=1000, shot_h=1000, origin_x=0, origin_y=0, width_pt=1000, height_pt=1000)


@windows_only
def test_displays_and_cursor_are_readable():
    from skyhand.capture.displays import cursor_position, list_displays, pick_display

    ds = list_displays()
    assert ds and sum(d.is_main for d in ds) == 1 and all(d.scale == 1.0 for d in ds)
    x, y = cursor_position()
    assert isinstance(x, float) and pick_display(0) in ds


@windows_only
def test_control_channel_round_trip_needs_the_token(tmp_path, monkeypatch):
    from skyhand.server import control

    monkeypatch.setattr(control.Path, "home", lambda: tmp_path)

    async def handler(reader, writer):
        writer.write(b"pong:" + await reader.readline())
        await writer.drain()
        writer.close()

    async def main():
        async with control.control_server(handler, 9999):
            reader, writer = await control.open_control(9999)
            writer.write(b"ping\n")
            assert await reader.readline() == b"pong:ping\n"
            writer.close()
            # A client without the token gets nothing.
            info = __import__("json").loads(control.ticket_path(9999).read_text())
            r2, w2 = await asyncio.open_connection("127.0.0.1", info["port"])
            w2.write(b"wrong-token\nping\n")
            assert await r2.read() == b""
            w2.close()
        assert not control.ticket_path(9999).exists()

    asyncio.run(main())
