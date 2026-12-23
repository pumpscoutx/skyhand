"""Lines Skyhand used to refuse, each costing a turn of the model, with nothing gained in safety."""
import asyncio

from skyhand.live.agent import SET_LINE, LiveAgent


def test_set_takes_a_ref():
    assert SET_LINE.match('set @t3 "73"').groups() == (None, "t3", "73")
    assert SET_LINE.match('set @"Volume" "73"').groups() == ("Volume", None, "73")


class _Res:
    def _found(self, c, via, t, conf, desc):
        return ("found", c["role"], desc)


def test_a_control_and_the_words_naming_it_are_not_two_choices():
    a = LiveAgent.__new__(LiveAgent)
    a.resolver = _Res()
    a.s = type("S", (), {"clock": type("C", (), {"now": lambda self: 0.0})()})()
    els = [{"role": "AXStaticText", "title": "Volume", "x": 30, "y": 198, "w": 50, "h": 18},
           {"role": "AXSlider", "title": "Volume", "value": "10", "x": 89, "y": 198, "w": 300, "h": 18}]

    async def read(**k):
        return els

    a._read_elements = read
    assert asyncio.run(a._one_control("Volume")) == ("found", "AXSlider", "Volume")
    els.append({"role": "AXSlider", "title": "Volume", "x": 89, "y": 400, "w": 300, "h": 18})
    assert asyncio.run(a._one_control("Volume")) is None  # two sliders: still asked which

