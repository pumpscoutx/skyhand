"""Drawing on the screen to show the user something: never a click, nothing in the app changes."""
import asyncio

from skyhand.act import screen_ink
from skyhand.live.agent import INK_CLEAR, INK_LINE, SHOW_ALSO_DOES, SHOW_ONLY


def test_the_lines():
    assert INK_LINE.match('circle @"Volume slider"').groups() == ("circle", "Volume slider", None, None, None)
    assert INK_LINE.match('label @"Country" "choose here" blue').groups() == ("label", "Country", None, "choose here", "blue")
    assert INK_LINE.match("arrow @t4").group(3) == "t4"
    assert INK_CLEAR.match("clear drawing") and INK_CLEAR.match("erase the marks")
    assert not INK_LINE.match('click @"Volume"')


def test_only_a_request_to_show_ends_on_the_drawing():
    for r in ("circle the volume slider", "please point at the country list", "highlight the total"):
        assert SHOW_ONLY.search(r) and not SHOW_ALSO_DOES.search(r)
    for r in ("circle the save button and then click it", "open settings"):
        assert not (SHOW_ONLY.search(r) and not SHOW_ALSO_DOES.search(r))


def test_shapes_render_on_a_transparent_picture():
    shapes = [screen_ink.Shape("circle", [(100, 100), (140, 100)]), screen_ink.Shape("label", [(10, 10)], text="here"),
              screen_ink.Shape("arrow", [(0, 0), (80, 80)]), screen_ink.Shape("marker", [(10, 150), (190, 150)])]
    img = screen_ink.render(shapes, (200, 200), (0, 0))
    assert img.getpixel((140, 100))[3] > 0  # the circle's edge
    assert img.getpixel((100, 100))[3] == 0  # its middle stays see-through
    assert img.getpixel((199, 5))[3] == 0


class _Clock:
    def now(self):
        return 0.0


def test_a_drawing_names_what_it_was_drawn_around_and_presses_nothing(monkeypatch):
    from skyhand.live.agent import LiveAgent
    from skyhand.live.resolve import Found

    drawn, pressed = [], []
    monkeypatch.setattr(screen_ink, "draw", lambda shapes: drawn.extend(shapes) or True)
    a = LiveAgent.__new__(LiveAgent)
    frame = type("F", (), {"width": 1000, "height": 800, "display": None})()
    a.s = type("S", (), {"clock": _Clock(), "ring": type("R", (), {"newest": lambda self: frame})(),
                         "live_act": lambda self, lines: pressed.append(lines)})()

    async def none(desc):
        return None

    class Res:
        async def find(self, desc, **k):
            return Found(300, 200, "Volume", "ax", 1.0, role="AXSlider", box=(200, 190, 200, 20))

    a._one_control, a.resolver = none, Res()
    status, err = asyncio.run(a._ink('circle @"volume slider"'))
    assert not err and "'Volume'" in status and drawn and drawn[0].kind == "circle" and not pressed
