"""Windows element tables: scaling to the screenshot, desktop item kinds, element clicks."""
from __future__ import annotations

import asyncio

import pytest

from skyhand.elements import parse_table

try:  # off Windows, ctypes may lack wintypes or WINFUNCTYPE
    from skyhand.act.uia_win import Element, desktop_kinds, table_payload
except (ImportError, ValueError, AttributeError):
    pytest.skip("Windows UI Automation module needs Windows ctypes", allow_module_level=True)


def test_rects_are_scaled_to_the_screenshot_and_actionable_items_come_first():
    els = [Element("text", "Title", "", 0, 0, 300, 30, True, False),
           Element("listitem", "Android", "File folder", 960, 540, 96, 72, True, True)]
    t = parse_table(table_payload(els, 3, 1280, 720, (0, 0), (1920, 1080), "uia1"))
    assert t.lines() == ['#1 listitem "Android" = "File folder" @672,384', '#2 text "Title" @100,10']


def test_desktop_icons_get_their_kind_from_the_files_behind_them(tmp_path):
    (tmp_path / "Android").mkdir()
    (tmp_path / "Telegram.lnk").write_text("")
    (tmp_path / "notes.txt").write_text("")
    (tmp_path / "desktop.ini").write_text("")
    k = desktop_kinds([str(tmp_path)])
    assert k["android"] == "File folder" and k["telegram"] == "Shortcut"
    assert k["notes.txt"] == k["notes"] == "File" and "desktop.ini" not in k


def test_click_by_id_is_a_click_at_the_element_centre():
    from skyhand.act.quartz import DryRunBackend
    from skyhand.clock import SessionClock
    from skyhand.commands import parse_line
    from skyhand.desktop.runner import AnnouncingExecutor

    t = parse_table(table_payload([Element("button", "Save", "", 100, 200, 40, 20, True, True)],
                                  1, 1920, 1080, (0, 0), (1920, 1080), "uia1"))
    events = []
    ex = AnnouncingExecutor(DryRunBackend(), SessionClock(), live=False, on_action=events.append)
    cmd = parse_line('type #1 "hello"', width=1920, height=1080, index=0, elements=t)
    from skyhand.types import DisplayGeometry, Frame

    frame = Frame(b"", 1920, 1080, 0.0, seq=1, display=DisplayGeometry(0, 0.0, 0.0, 1920.0, 1080.0, 1.0))
    res = asyncio.run(ex.execute(cmd, frame))
    assert res.error is None and res.command is cmd
    actions = [e for e in events if e["kind"] == "action"]
    assert [e["verb"] for e in actions] == ["click", "type"]
    assert (actions[0]["gx"], actions[0]["gy"]) == (120, 210)  # the button's centre on screen


def test_typing_into_a_dropdown_chooses_with_enter():
    """A pick-list (an HTML <select>): the click opens it, typing moves to the option that
    starts with the text, and Enter chooses it. A text field gets no Enter."""
    from skyhand.act.quartz import DryRunBackend
    from skyhand.clock import SessionClock
    from skyhand.commands import parse_line
    from skyhand.desktop.runner import AnnouncingExecutor
    from skyhand.types import DisplayGeometry, Frame

    t = parse_table(table_payload([Element("dropdown", "Day", "Thursday", 100, 200, 120, 24, True, True),
                                   Element("textfield", "Name", "", 100, 260, 120, 24, True, True)],
                                  1, 1920, 1080, (0, 0), (1920, 1080), "uia1"))
    frame = Frame(b"", 1920, 1080, 0.0, seq=1, display=DisplayGeometry(0, 0.0, 0.0, 1920.0, 1080.0, 1.0))
    for n, want in ((1, ["click", "type", "press"]), (2, ["click", "type"])):
        events = []
        ex = AnnouncingExecutor(DryRunBackend(), SessionClock(), live=False, on_action=events.append)
        cmd = parse_line(f'type #{n} "Fri"', width=1920, height=1080, index=0, elements=t)
        res = asyncio.run(ex.execute(cmd, frame))
        assert res.error is None and res.command is cmd
        assert [e["verb"] for e in events if e["kind"] == "action"] == want
