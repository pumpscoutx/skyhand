"""The thinking half. The live model sees and acts in a blink but reasons shallowly; for a decision that needs real
thought it asks here.

- think(question, context): a strong model (by default Claude through the user's plan) answers one hard question:
  the next move of a puzzle, which option fits, how to word something. A few seconds, any kind of problem.
- Solvers (skyhand/solvers): where a proven program exists for a well-known rule system it plays instead (faster and
  stronger than any model); a board no solver fits is left to think().
"""
from __future__ import annotations

import asyncio
import os

THINKER = os.environ.get("SKYHAND_THINKER", "claude-plan:claude-sonnet-5-5")
THINK_SYSTEM = ("You are the careful thinker behind a fast screen assistant. You get one question and what is on the "
                "screen. Think it through properly, then answer with only the decision, short and exact (a move, a "
                "choice, the words to type), the way the question asks for it. No preamble.")


async def think(question: str, context: str = "", config=None, spec: str = "") -> str:
    """One hard question to the strong model; its short answer."""
    from ..providers import get_provider
    from ..providers.base import Message

    provider = get_provider(spec or THINKER, config)
    text = question.strip() + (f"\n\nWhat is on the screen:\n{context.strip()[:12000]}" if context.strip() else "")
    out = []
    async for piece in provider.stream([Message("system", THINK_SYSTEM), Message("user", text)], max_tokens=600):
        out.append(piece)
    return "".join(out).strip()
