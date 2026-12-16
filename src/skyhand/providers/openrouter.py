"""OpenRouter: one key, most models. Any model id OpenRouter lists works,
e.g. openrouter:google/gemini-3.1-flash-lite or openrouter:qwen/qwen2.5-vl-72b-instruct."""
from __future__ import annotations

from typing import AsyncIterator, Sequence

from .base import Frame, Message, ProviderError, ToolSpec
from .openai_compatible import OpenAICompatibleProvider

# Models that refuse a request with reasoning off ("Reasoning is mandatory"): learned on the first
# refusal, so each is asked for the least reasoning it allows from then on.
NEEDS_REASONING: set[str] = set()


class OpenRouterProvider(OpenAICompatibleProvider):
    vendor = "openrouter"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no OpenRouter API key (set OPENROUTER_API_KEY)")
        h = super().headers()
        h["x-title"] = "Skyhand"
        return h

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        # Keep latency low: no reasoning tokens unless the model requires them.
        # Not for OpenAI models: there, turning reasoning off measured ~9x slower
        # (6.5 s vs 0.74 s for gpt-6-luna, 2026-12); their default is already fast.
        if self.model in NEEDS_REASONING:
            p["reasoning"] = {"effort": "low"}
        elif not self.model.startswith("openai/"):
            p["reasoning"] = {"enabled": False}
        p["usage"] = {"include": True}
        return p

    async def stream(self, messages: list[Message], *, images: Sequence[Frame] = (),
                     tools: Sequence[ToolSpec] = (), max_tokens: int = 800) -> AsyncIterator[str]:
        try:
            async for text in super().stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                yield text
        except ProviderError as exc:
            if "reasoning is mandatory" not in str(exc).lower() or self.model in NEEDS_REASONING:
                raise
            NEEDS_REASONING.add(self.model)  # nothing was written yet: ask again, with reasoning on
            async for text in super().stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                yield text


async def list_models(base_url: str = "https://openrouter.ai/api/v1") -> list[dict]:
    """Public model list (no key needed)."""
    from ._http import client

    resp = await client(base_url).get(f"{base_url}/models")
    resp.raise_for_status()
    return resp.json().get("data", [])


def create(model: str, config) -> OpenRouterProvider:
    return OpenRouterProvider(model, config.api_key("openrouter"), config.base_url("openrouter"))
