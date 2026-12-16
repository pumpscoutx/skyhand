"""Some OpenRouter models refuse requests with reasoning off ("Reasoning is mandatory"):
Skyhand asks again with the least reasoning they allow, and remembers it."""
import asyncio

from skyhand.providers import openrouter
from skyhand.providers.base import Message, ProviderError
from skyhand.providers.openai_compatible import OpenAICompatibleProvider


def test_a_model_that_needs_reasoning_still_answers(monkeypatch):
    sent = []

    async def fake_stream(self, messages, *, images=(), tools=(), max_tokens=800):
        p = self.payload(messages, images, max_tokens)
        sent.append(p.get("reasoning"))
        if p.get("reasoning") == {"enabled": False}:
            raise ProviderError("openrouter error: Reasoning is mandatory for this endpoint and cannot be disabled.")
        yield "click 10 10"

    monkeypatch.setattr(OpenAICompatibleProvider, "stream", fake_stream)
    monkeypatch.setattr(openrouter, "NEEDS_REASONING", set())
    prov = openrouter.OpenRouterProvider("google/gemini-3.5-flash", "k", "https://openrouter.ai/api/v1")

    async def run():
        return [t async for t in prov.stream([Message("user", "hi")])]

    assert asyncio.run(run()) == ["click 10 10"]
    assert sent == [{"enabled": False}, {"effort": "low"}]
    asyncio.run(run())
    assert sent[-1] == {"effort": "low"}  # remembered: no second refusal
    fast = openrouter.OpenRouterProvider("google/gemini-3.1-flash-lite", "k", "https://openrouter.ai/api/v1")
    assert fast.payload([Message("user", "hi")], [], 50)["reasoning"] == {"enabled": False}
