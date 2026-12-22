"""The screen is read while a request is said, so the request goes to the model without waiting for a read."""
import asyncio
import time

from skyhand.live.agent import AHEAD_GOOD_S, LiveAgent


class Clock:
    def __init__(self):
        self.t = 100.0

    def now(self):
        return self.t


def agent():
    a = LiveAgent.__new__(LiveAgent)
    a.s = type("S", (), {"clock": Clock(), "user_input_t": 0.0})()
    a.last_act_t = 0.0
    reads = []

    async def prefetch(fresh=False):
        reads.append(a.s.clock.now())
        a._screen_cache = (a.s.clock.now(), [{"role": "AXButton", "title": "OK"}])
        return a._screen_cache[1]

    a._prefetch_screen = prefetch
    return a, reads


def test_one_read_at_a_time_and_not_more_often_than_needed():
    async def go():
        a, reads = agent()
        a.read_ahead(); a.read_ahead()
        await asyncio.sleep(0)
        a.s.clock.t += 0.1
        a.read_ahead()
        await asyncio.sleep(0)
        a.s.clock.t += 0.5
        a.read_ahead()
        await asyncio.sleep(0)
        return reads

    assert len(asyncio.run(go())) == 2


def test_a_read_from_while_it_was_said_stands_only_if_nothing_was_done_since():
    a, _ = agent()
    a._screen_cache = (100.0, [{"role": "AXButton", "title": "OK"}])
    a.s.clock.t = 101.5
    assert a._read_still_good()
    a.last_act_t = 101.0  # Skyhand acted since
    assert not a._read_still_good()
    a.last_act_t = 0.0
    a.s.user_input_t = time.monotonic() - 0.2  # the user clicked since
    assert not a._read_still_good()
    a.s.user_input_t = 0.0
    a.s.clock.t = 100.0 + AHEAD_GOOD_S + 0.1  # too old
    assert not a._read_still_good()
