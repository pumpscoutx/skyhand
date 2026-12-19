"""Drawing on any canvas, and rows in any list. Names here are made up."""
from __future__ import annotations

import asyncio
import math

import pytest

from skyhand.commands import Command, parse_line
from skyhand.live import drawing
from skyhand.live.click_guard import match_ax_strict, validate_resolved_click
from skyhand.live.resolve import Resolver, name_part

W, H = 1280, 720
PAGE = {"role": "document", "title": "Plumpad", "x": 0, "y": 40, "w": 1280, "h": 640}


def button(name, x, y, w=80, h=30):
    return {"role": "AXButton", "title": name, "x": x, "y": y, "w": w, "h": h}


def test_strokes_stay_inside_the_free_part_of_the_canvas():
    tools = [button(f"Tool {i}", 20, 100 + 40 * i) for i in range(8)] + [button("Share", 1180, 50)]
    x, y, side = drawing.free_square([PAGE, *tools], W, H)
    assert side > 450 and y >= 40 and y + side <= 680
    for t in tools:
        assert t["x"] + t["w"] <= x or t["x"] >= x + side or t["y"] + t["h"] <= y or t["y"] >= y + side


def test_a_small_canvas_inside_a_window_is_used_not_the_window():
    canvas = {"role": "pane", "title": "Drawing canvas", "x": 300, "y": 200, "w": 500, "h": 300}
    x, y, side = drawing.free_square([PAGE, canvas], W, H)
    assert 300 <= x and x + side <= 800 and 200 <= y and y + side <= 500


@pytest.mark.parametrize("line", ["draw line 0 0 1000 1000", "draw curve 100 500 300 100 600 900 1000 500",
                                  "draw oval 200 200 800 800", "stroke 10 10 20 20", "draw circle (100, 100) (300, 300)",
                                  "draw line 500 500 500 500"])
def test_every_stroke_is_one_valid_press_in_its_square(line):
    square = (400.0, 100.0, 500.0)
    got, why = drawing.to_screen(line, square)
    assert why is None
    cmd = parse_line(got, width=W, height=H)
    assert isinstance(cmd, Command) and cmd.verb == "stroke"
    assert all(400 <= x <= 900 and 100 <= y <= 600 for x, y in cmd.args["points"][:1])


def test_an_oval_is_round_and_closed():
    pts = drawing.outline("oval", [(200, 200), (800, 800)])
    assert math.dist(pts[0], pts[36]) < 1e-6
    assert all(abs(math.dist(p, (500, 500)) - 300) < 1e-6 for p in pts)


def test_bad_strokes_say_what_is_wrong():
    for line in ("draw line 1 2 3", "draw line 0 0 2000 5", "draw oval 1 2 3 4 5 6", "draw a cat"):
        got, why = drawing.to_screen(line, (0, 0, 500))
        assert got is None and why


# ------------------------------------------------------------- rows in a list
ROWS = []
for i, name in enumerate(("Archive", "Ledgers", "Ledgers 2024")):
    y = 134 + 25 * i
    ROWS += [{"role": "AXCell", "title": name, "x": 145, "y": y, "w": 498, "h": 21},
             {"role": "AXTextField", "title": "Name", "value": name, "x": 164, "y": y + 3, "w": 196, "h": 16},
             {"role": "AXTextField", "title": "Changed on", "value": "12/19/2026", "x": 360, "y": y + 3, "w": 120, "h": 16}]


def find(target, rows):
    async def query(fresh=False):
        return rows

    return asyncio.run(Resolver(query, None, lambda: None).find(target, strict=True, wait_s=0.05))


def test_a_row_is_clicked_on_its_name_not_on_its_date():
    f = find("Ledgers", ROWS)
    assert f is not None and 164 <= f.x <= 260 and 159 <= f.y <= 180
    assert validate_resolved_click("Ledgers", f, ROWS, "open the Ledgers folder") == ""


def test_the_middle_of_the_right_row_is_accepted_and_of_another_row_is_not():
    from skyhand.live.resolve import Found

    assert validate_resolved_click("Ledgers", Found(394, 169, "Ledgers", "ax", 1, 1.2), ROWS, "open Ledgers") == ""
    assert validate_resolved_click("Ledgers", Found(394, 144, "Ledgers", "ax", 1, 1.2), ROWS, "open Ledgers") != ""


def test_only_rows_have_a_name_part():
    c, _ = match_ax_strict("Archive", ROWS)
    assert name_part(c, ROWS)["value"] == "Archive"
    assert name_part(button("Archive", 0, 0), ROWS) is None


def test_the_gate_lets_only_the_worked_out_stroke_through_and_only_once():
    import types

    from skyhand.desktop.live import WindowsLiveHost
    from skyhand.safety import SafetyGate

    host = WindowsLiveHost.__new__(WindowsLiveHost)
    host.agent = types.SimpleNamespace(pressable={"stroke 10 10 90 90"})
    gate = SafetyGate(None, mode="off", live=True, confirm=host._confirm)

    def verdict(line):
        return asyncio.run(gate.check(parse_line(line, width=W, height=H))).action

    assert verdict("stroke 10 10 80 80") != "allow"  # another one
    assert verdict("drag 10 10 90 90") != "allow"
    assert verdict("press ctrl+v") != "allow"
    assert verdict("stroke 10 10 90 90") == "allow"
    assert verdict("stroke 10 10 90 90") != "allow"


def test_a_click_counts_only_a_change_where_it_landed_and_never_waits():
    import io
    import types

    from PIL import Image, ImageDraw

    from skyhand.live.agent import LiveAgent
    from skyhand.live.resolve import Found

    def frame(t, *boxes):
        im = Image.new("RGB", (W, H), "white")
        for b in boxes:
            ImageDraw.Draw(im).rectangle(b, fill="black")
        out = io.BytesIO()
        im.save(out, "JPEG", quality=80)
        return types.SimpleNamespace(t=t, jpeg=out.getvalue(), width=W, height=H)

    def changed(after, acted=1.0):
        agent = LiveAgent.__new__(LiveAgent)
        agent.last_act_t = acted

        async def no_wait(*a, **k):
            raise AssertionError("a click must not wait for a frame")

        agent.s = types.SimpleNamespace(ring=types.SimpleNamespace(newest=lambda: after, wait_for=no_wait))
        f = Found(640, 360, "Bold", "ax", 1, box=(620, 345, 40, 30))
        return asyncio.run(agent._picture_changed(frame(0.5), f))

    assert changed(frame(2.0, (620, 345, 660, 375)))
    assert not changed(frame(2.0, (50, 50, 300, 300)))  # something moving elsewhere
    assert not changed(frame(0.8, (620, 345, 660, 375)))  # a picture from before the click
