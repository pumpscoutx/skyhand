"""A dropped connection to the model costs one retry, not the whole task."""
import asyncio

import httpx
import pytest

from test_brain import make


class Flaky:
    """Wraps a provider: the first `fail` calls drop before (or after) the first word."""

    def __init__(self, inner, fail=1, after_first_chunk=False, exc=None):
        self.inner, self.fail, self.after = inner, fail, after_first_chunk
        self.exc = exc or httpx.ReadError("")
        self.calls = 0
        self.name, self.supports_images, self.supports_audio_in = inner.name, True, False

    @property
    def timing(self):
        return self.inner.timing

    async def stream(self, messages, **kw):
        self.calls += 1
        if self.calls <= self.fail:
            if self.after:
                yield "click 10 10\n"
            raise self.exc
        async for c in self.inner.stream(messages, **kw):
            yield c


def test_a_reply_that_drops_before_its_first_word_is_asked_for_again():
    brain, provider, backend, _ = make('click 10 10\ndone "ok"\n')
    brain.provider = Flaky(provider, fail=2)
    result = asyncio.run(brain.run("test"))
    assert result.status == "done" and brain.provider.calls == 3


def test_a_reply_that_drops_part_way_keeps_its_commands_and_continues():
    brain, provider, backend, _ = make('done "ok"\n')
    brain.provider = Flaky(provider, fail=1, after_first_chunk=True)
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert [e.kind for e in backend.posted][:3] == ["mouse_move", "mouse_down", "mouse_up"]  # the click before the drop ran


def test_a_real_refusal_is_not_retried():
    from skyhand.providers.base import ProviderError

    brain, provider, backend, _ = make('done "ok"\n')
    brain.provider = Flaky(provider, fail=5, exc=ProviderError("OpenRouter did not accept that key"))
    result = asyncio.run(brain.run("test"))
    assert result.status == "error" and brain.provider.calls == 1


def test_an_online_model_that_never_answers_is_asked_again(monkeypatch):
    from skyhand.brain import loop

    class Silent(Flaky):
        base_url = "https://model.example/v1"

        async def stream(self, messages, **kw):
            self.calls += 1
            if self.calls == 1:
                await asyncio.sleep(30)
            async for c in self.inner.stream(messages, **kw):
                yield c

    monkeypatch.setattr(loop, "FIRST_WORD_S", (0.05, 5.0))
    brain, provider, backend, _ = make('click 10 10\ndone "ok"\n')
    brain.provider = Silent(provider)
    result = asyncio.run(brain.run("test"))
    assert result.status == "done" and brain.provider.calls == 2
