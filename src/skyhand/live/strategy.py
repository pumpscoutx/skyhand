"""One execution strategy for every live / voice request.

Sky does not mix contradictory drivers (shortcut + model both navigating, new tab +
address bar again, planner + live video, hidden browser APIs). Each final utterance
gets exactly one path:

  DELEGATE  — Long multi-step jobs: planner screenshot loop only (no live tool spam).
  ACT_DONE  — Shortcut fully satisfies the request: visible acts only, then stop (no model turn).
  ACT_THEN_LIVE — Shortcut opens and does on-page steps; live model continues on *this* page only.
  LIVE      — No shortcut: live model from the current screen.

Rules (same for chess, YouTube, Amazon, everything else):
  • All navigation uses visible keyboard/mouse via the host (one tab, no Ctrl+T opens).
  • At most one shortcut run per final transcript.
  • After ACT_DONE, the model must not act or re-open URLs.
  • After ACT_THEN_LIVE, the model must not use the address bar (nav_hint).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from . import shortcuts
from .delegate import should_delegate

Mode = Literal["delegate", "act_done", "act_then_live", "live"]


@dataclass(frozen=True)
class Strategy:
    mode: Mode
    shortcut: shortcuts.Shortcut | None
    reason: str = ""


def plan(text: str, *, can_delegate: bool = False) -> Strategy:
    t = (text or "").strip()
    if not t:
        return Strategy("live", None, reason="empty")
    # Short on-screen commands ("click Play", "move the knight") are never a full shortcut open.
    low = re.sub(r"[^\w ]+", "", t.lower()).strip()
    if low.startswith(("click ", "tap ", "press ", "scroll ", "move ", "select ", "choose ")):
        return Strategy("live", None, reason="on_screen_command")
    if can_delegate and should_delegate(t):
        return Strategy("delegate", shortcuts.plan(t), reason="multi_step")
    sc = shortcuts.plan(t)
    if sc is None:
        return Strategy("live", None, reason="no_shortcut")
    if sc.complete and re.search(r"\b(click|tap|press)\b", low):
        return Strategy("act_then_live", sc, reason="nav_plus_action")
    if sc.complete:
        return Strategy("act_done", sc, reason="shortcut_complete")
    return Strategy("act_then_live", sc, reason="shortcut_partial")