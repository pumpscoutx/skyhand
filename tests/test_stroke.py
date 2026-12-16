"""stroke: one continuous pen stroke through many points."""
import pytest

from skyhand.commands import Rejected, grid_to_frame, parse_line
from skyhand.act.events import plan_events
from skyhand.act.events import HeldState
from skyhand.act.mapping import Mapping


def test_a_stroke_parses_its_points():
    cmd = parse_line("stroke 10 10 50 10 30 40 10 10")
    assert cmd.verb == "stroke" and cmd.args["points"] == [(10, 10), (50, 10), (30, 40), (10, 10)]
    assert parse_line("draw 1 2 3 4").verb == "stroke"


@pytest.mark.parametrize("bad", ["stroke 10 10", "stroke 1 2 3", "stroke a b c d"])
def test_bad_strokes_are_rejected(bad):
    r = parse_line(bad)
    assert isinstance(r, Rejected)


def test_grid_points_are_scaled_to_the_frame():
    cmd = grid_to_frame(parse_line("stroke 0 0 500 1000"), 1280, 720)
    assert cmd.args["points"][0] == (0, 0) and cmd.args["points"][1][0] == 640 and cmd.raw.startswith("stroke ")


def test_a_stroke_is_one_press_down_through_every_point():
    from skyhand.types import Frame

    m = Mapping.for_frame(Frame(b"", 1000, 1000, 0.0))
    evs = plan_events(parse_line("stroke 100 100 200 100 200 200"), m, HeldState())
    kinds = [e.kind for e in evs if e.kind != "sleep"]
    assert kinds[0] == "mouse_move" and kinds[1] == "mouse_down" and kinds[-1] == "mouse_up"
    assert kinds.count("mouse_down") == 1 and kinds.count("mouse_drag") >= 2
