"""Whole spoken requests, start to finish, offline: what is done at once and what the model is left.

No app or site is special: the ones here are addresses, or places the user has been to before."""
from __future__ import annotations

import asyncio
import types

import pytest

from skyhand.act import apps
from skyhand.config import Config
from skyhand.desktop.live_engine import LiveEngine
from skyhand.live import places
from skyhand.live.agent import looks_like_address
from skyhand.live.reflex import match
from skyhand.live.shortcuts import SEARCH_FIELD, plan, request_has_more_work

OPEN = "Hey Sky, open example dot com."
SEARCHING = "Hey Sky, open Plumdeck and search for blue lamps"
SHOPPING = SEARCHING + " under one hundred dollars"


@pytest.fixture(autouse=True)
def this_computer(monkeypatch, tmp_path):
    monkeypatch.setattr(apps, "_apps", [])
    monkeypatch.setenv("SKYHAND_PLACES", str(tmp_path / "places.json"))
    assert places.learn("plumdeck", "https://www.plumdeck.example/", "Plumdeck")


@pytest.mark.parametrize("said,complete,then", [(OPEN, True, False), (SEARCHING, True, True), (SHOPPING, False, True)])
def test_what_a_request_leaves_to_the_model(said, complete, then):
    p = plan(said)
    assert p is not None and p.complete is complete and bool(p.then) is then
    if then:
        assert p.url == "https://www.plumdeck.example"  # the site itself, then its own search field
        assert p.then[0] == SEARCH_FIELD and p.then[-1] == "press enter"


@pytest.mark.parametrize("line,ok", [
    ('type "examplecom"', False), ('type "wireless headphones"', False), ('type "example.com"', True),
    ('type "https://www.example.com/play/computer"', True),
])
def test_address_guard_matrix(line, ok):
    assert looks_like_address(line) is ok


def test_questions_about_the_results_keep_the_model_on_them():
    for t in (SEARCHING + " and tell me the cheapest", "open plumdeck and search for flights and what is the price", SHOPPING):
        p = plan(t)
        assert p is not None and not p.complete, t


def test_multi_sentence_and_then_leave_shortcut_incomplete():
    t = "Open example.com. Then book a hotel nearby."
    assert request_has_more_work(t) and not plan(t).complete


def test_an_open_waits_for_the_final_words_and_a_search_is_never_a_reflex():
    r = match("open plumdeck")
    assert r is not None and r.shortcut.url.endswith("plumdeck.example") and not r.early
    assert match(SEARCHING) is None


def test_the_site_opens_while_the_search_is_still_being_said():
    early = plan("Hey Sky, open Plumdeck and search for")
    assert early is not None and not early.complete and not early.then


def test_a_request_a_reflex_did_needs_no_model_turn():
    async def run():
        e = LiveEngine(Config(), lambda ev: None)
        asked: list[str] = []

        class Agent:
            _reflex_checking = False
            _shortcut_busy = False
            _reflexed = True
            _reflex_text = OPEN
            _reflex_did = "opened example.com"
            _voice_turns = 0
            backend = types.SimpleNamespace(name="fake")

            def heard(self, text, final=False):
                pass

            def authorize(self, _a):
                pass

            def reflexed(self, text):
                if text.strip() == OPEN.strip():
                    return "Opened example.com"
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
        res = await e.run(OPEN, {})
        assert res["status"] == "done"
        assert "example.com" in res["summary"].lower()
        assert not asked

    asyncio.run(run())
