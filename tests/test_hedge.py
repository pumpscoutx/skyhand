"""A slow model request gets a backup; the first one to answer wins."""
import asyncio

import pytest

from skyhand.providers import _http


@pytest.mark.parametrize("delays,expect", [((0.0, None), "a"), ((0.5, 0.0), "b"), ((None, 0.0), "b")])
def test_hedged_stream_uses_the_first_answer(monkeypatch, delays, expect):
    calls = []

    async def fake(url, *, headers, payload, timing=None, base_url=""):
        n = len(calls)
        calls.append(n)
        delay = delays[n]
        if delay is None:
            if n == 0 and expect == "b":
                await asyncio.sleep(0.15)
                raise _http.ProviderError("boom")
            await asyncio.sleep(10)
        await asyncio.sleep(delay)
        for i in range(3):
            yield {"who": "ab"[n], "i": i}

    monkeypatch.setattr(_http, "sse_json", fake)

    async def run():
        return [ev async for ev in _http.hedged_sse_json("u", headers={}, payload={}, hedge_after=0.1)]

    out = asyncio.run(asyncio.wait_for(run(), 5))
    assert [e["who"] for e in out] == [expect] * 3
    assert len(calls) == (1 if expect == "a" else 2)


def test_hedged_stream_raises_when_every_attempt_fails(monkeypatch):
    async def fake(url, **kw):
        raise _http.ProviderError("HTTP 401")
        yield  # pragma: no cover

    monkeypatch.setattr(_http, "sse_json", fake)

    async def run():
        return [ev async for ev in _http.hedged_sse_json("u", headers={}, payload={}, hedge_after=0.1)]

    with pytest.raises(_http.ProviderError):
        asyncio.run(asyncio.wait_for(run(), 5))
