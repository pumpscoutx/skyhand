"""Offline demos for voice IRL task scripts (chess, shopping, youtube).

Matches evals/voice_real_irl.py TASK strings; no tray app, browser, or live API."""
from __future__ import annotations

import asyncio
import types

import pytest

from skyhand.config import Config
from skyhand.desktop.live_engine import LiveEngine
from skyhand.live import shortcuts
from skyhand.live.agent import looks_like_address
from skyhand.live.reflex import match
from skyhand.live.shortcuts import SEARCH, SITE_SEARCH_CLICK, normalize_spoken, plan, request_has_more_work

CHESS = "Hey Sky, open chess dot com. Play against the computer. No sign up."
SHOPPING = "Hey Sky, open Amazon and search for wireless headphones under one hundred dollars"
YOUTUBE = "Hey Sky, open YouTube and search for lofi hip hop"
CHESS_STT = "Openchest.com and play against the computer. No sign up."


@pytest.mark.parametrize(
    "utterance,host_sub,complete,needs_then",
    [
        (CHESS, "play/computer", True, False),
        (YOUTUBE, "youtube.com", True, True),
        (SHOPPING, "amazon.com", False, True),
    ],
)
def test_voice_task_scripts(utterance, host_sub, complete, needs_then):
    p = plan(utterance)
    assert p is not None and host_sub in p.url
    assert p.complete is complete
    assert bool(p.then) is needs_then


@pytest.mark.parametrize("site", sorted(SEARCH.keys()))
def test_every_search_site_has_homepage_browse_then_search(site):
    p = plan(f"open {site} and search for demo query")
    assert p is not None
    assert p.url.split("?")[0].startswith("http")
    assert "?" not in p.url  # homepage, not direct results URL
    assert len(p.then) == 3
    assert p.then[-1] == "press enter"
    step0 = SITE_SEARCH_CLICK.get(site, 'click @"Search"')
    assert p.then[0] == step0


@pytest.mark.parametrize(
    "raw,needle",
    [
        ("open you tube and search for jazz", "youtube"),
        ("open amazon dot com and search for mugs", "amazon"),
        ("amazonlcom and search for hats", "amazon.com"),
        ("open chess dot com play computer", "chess.com"),
    ],
)
def test_normalize_spoken_stt(raw, needle):
    assert needle in normalize_spoken(raw).lower()


@pytest.mark.parametrize(
    "line,ok",
    [
        ('type "amazonlcom"', False),
        ('type "openchest.com"', False),
        ('type "wireless headphones"', False),
        ('type "amazon.com"', True),
        ('type "https://www.chess.com/play/computer"', True),
    ],
)
def test_address_guard_matrix(line, ok):
    assert looks_like_address(line) is ok


def test_price_questions_keep_live_model_on_results():
    for t in (
        "open amazon and search for headphones and tell me the cheapest",
        "open google and search for flights and what is the price",
        SHOPPING,
    ):
        p = plan(t)
        assert p is not None and not p.complete


def test_multi_sentence_and_then_leave_shortcut_incomplete():
    t = "Open chess.com. Then book a hotel nearby."
    assert request_has_more_work(t)
    p = plan(t)
    assert p is None or not p.complete


def test_chess_reflex_single_open_waits_for_final_words():
    r = match("open chess")
    assert r is not None and r.shortcut.url.endswith("chess.com") and not r.early


def test_shopping_reflex_uses_shortcut_runner_not_open_reflex():
    partial = "Hey Sky, open Amazon and search for wireless headphones"
    sc = plan(partial)
    assert sc is not None and sc.then
    assert match(partial) is None


def test_shopping_open_first_early_homepage_only():
    early = plan("Hey Sky, open Amazon and search for")
    assert early is not None and early.url == "https://www.amazon.com" and not early.complete and not early.then
    full = plan("Hey Sky, open Amazon and search for headphones")
    assert full is not None and full.then and "headphones" in full.then[1]


def test_chess_engine_demo_reflex_done_without_model_turn():
    async def run():
        e = LiveEngine(Config(), lambda ev: None)
        asked: list[str] = []

        class Agent:
            _reflex_checking = False
            _shortcut_busy = False
            _reflexed = True
            _reflex_text = CHESS
            _reflex_did = "opened chess.com play vs the computer"
            _voice_turns = 0
            backend = types.SimpleNamespace(name="fake")

            def heard(self, text, final=False):
                pass

            def authorize(self, _a):
                pass

            def reflexed(self, text):
                if text.strip() == CHESS.strip():
                    return "Opened Chess.com play vs the computer"
                return ""

            async def run_strategy(self, *a, **k):
                return False

            async def fast_command(self, *a, **k):
                return None

            async def ask(self, t, **kw):
                asked.append(t)

        agent = Agent()
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False))
        e.agent = agent
        res = await e.run(CHESS, {})
        assert res["status"] == "done"
        assert "chess" in res["summary"].lower()
        assert not asked

    asyncio.run(run())


def test_extra_site_phrases_demo():
    assert plan("search wikipedia for Ada Lovelace").then[1] == 'type "Ada Lovelace"'
    assert plan("look up rust on github").url == "https://github.com"
    assert plan("play jazz on spotify").then[0] == 'click @"Search"'
    assert plan("google search for skyhand docs").url == "https://www.google.com"