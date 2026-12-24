"""Clicks on things all on screen at once are found from one look; a lone number names only a control showing it."""
import asyncio

from skyhand.live.agent import LiveAgent
from skyhand.live.resolve import score_candidate


def el(name, x, role="AXButton"):
    return {"title": name, "role": role, "x": x, "y": 100, "w": 40, "h": 40}


class Ring:
    def newest(self):
        return type("F", (), {"width": 1920, "height": 1080})()


def agent(els):
    a = LiveAgent.__new__(LiveAgent)
    a.request, a.user_text = "click the squares in order", ""
    a.s = type("S", (), {"ring": Ring()})()

    async def read(**kw):
        return els
    a._read_elements = read
    return a


def test_all_seen_at_once_are_found_before_the_first_click():
    a = agent([el("1", 100), el("2", 300), el("3", 500)])
    got = asyncio.run(a._seen_together(['click @"1"', 'click @"2"', 'click @"3"']))
    assert [got[i][0] for i in range(3)] == ["click 120 120", "click 320 120", "click 520 120"]


def test_one_not_plainly_there_leaves_the_batch_to_the_usual_way():
    a = agent([el("1", 100), el("2", 300)])
    assert asyncio.run(a._seen_together(['click @"1"', 'click @"7"'])) == {}
    assert asyncio.run(a._seen_together(['click @"1"', 'type "x"'])) == {}
    assert asyncio.run(a._seen_together(['click @"1"'])) == {}


def test_a_lone_number_is_not_part_of_a_longer_name():
    assert score_candidate(["4"], None, el("4 recent Esc", 0)) < 0.5
    assert score_candidate(["4"], None, el("4", 0)) >= 0.99


def test_keep_going_is_not_finished_by_one_step():
    from skyhand.live.agent import KEEP_GOING

    assert KEEP_GOING.search("Play this game as far as you can.")
    assert KEEP_GOING.search("keep going until you lose")
    assert not KEEP_GOING.search("play the first video")
