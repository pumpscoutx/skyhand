"""Reflexes: harmless commands done the instant the words are clear (skyhand/live/reflex.py)."""
from skyhand.live.reflex import match

ELS = [{"role": "AXLink", "title": "Sign in", "w": 60, "h": 20}, {"role": "AXButton", "title": "Send", "w": 60, "h": 20},
       {"role": "AXLink", "title": "Pricing", "w": 60, "h": 20}, {"role": "AXButton", "title": "Delete account", "w": 9, "h": 9}]


def test_harmless_commands_fire_at_once():
    assert match("open YouTube").shortcut.url == "https://www.youtube.com"
    assert match("open YouTube").early
    assert match("scroll down").lines == ["press pagedown"]
    assert match("hey skyhand, go back").lines == ["press alt+left"]
    assert match("click sign in", ELS).lines == ['click @"Sign in"']
    assert match("open pricing", ELS).lines == ['click @"Pricing"']
    assert match("pause", [], "https://www.youtube.com/watch?v=x").lines == ["press k"]


def test_searches_wait_for_the_whole_query():
    r = match("search youtube for lofi")
    assert r is not None and not r.early


def test_risky_unknown_or_longer_requests_are_left_to_the_model():
    assert match("click send", ELS) is None  # sends: the model and its checks
    assert match("click delete account", ELS) is None
    assert match("click buy now", ELS) is None
    assert match("click the blue thing", ELS) is None  # no element by that name
    assert match("send an email to grace@example.com saying hi") is None  # Send is checked by the model's flow
    assert match("pause") is None  # not on YouTube: which player is unclear
    assert match("book a table for four") is None
