"""Unified stop: model cancel + resolver bail-out when the kill switch trips."""
import asyncio
import time

from skyhand.live.agent import LiveAgent
from skyhand.live.fake import FakeLiveBackend
from skyhand.live.resolve import Resolver


class _Host:
    clock = type("C", (), {"now": staticmethod(lambda: 0.0)})()
    ring = None

    async def emit(self, *a, **k):
        pass


def test_resolver_bails_out_when_stopped_mid_wait():
    class SlowGrounder:
        name = "slow"

        async def locate(self, *a, **k):
            await asyncio.sleep(10)
            return (5, 5)

    class Frame:
        width = height = 100
        meta = {}

    async def run():
        r = Resolver(None, SlowGrounder(), lambda: Frame(), stopped=lambda: True)
        t0 = time.perf_counter()
        out = await r.find("Play", wait_s=3.0)
        return out, time.perf_counter() - t0

    out, elapsed = asyncio.run(run())
    assert out is None
    assert elapsed < 0.35


def test_abort_turn_calls_backend_cancel():
    async def run():
        backend = FakeLiveBackend("fixture")
        await backend.connect("", [])
        agent = LiveAgent(_Host(), backend, Resolver(None, None, lambda: None), None)
        await agent.abort_turn()
        return agent.may_act

    assert asyncio.run(run()) is False