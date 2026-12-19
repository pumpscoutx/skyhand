"""Reflexes: harmless commands done the instant the words are clear (skyhand/live/reflex.py)."""
import pytest

from skyhand.act import apps
from skyhand.act.keys import WINDOWS_VK, parse_combo
from skyhand.live import reflex
from skyhand.live.reflex import MEDIA, match


def el(role, title, y):
    return {"role": role, "title": title, "x": 0, "y": y, "w": 60, "h": 20}


ELS = [el("AXLink", "Sign in", 0), el("AXButton", "Send", 30), el("AXLink", "Pricing", 60), el("AXButton", "Delete account", 90)]


@pytest.fixture(autouse=True)
def this_computer(monkeypatch, tmp_path):
    monkeypatch.setattr(apps, "_apps", [("Quill", "q")])
    monkeypatch.setenv("SKYHAND_PLACES", str(tmp_path / "places.json"))


def test_harmless_commands_fire_at_once():
    assert match("open Quill").shortcut.app == "Quill"
    assert not match("open Quill").early  # wait for final words so longer requests aren't cut off
    assert match("scroll down").lines == ["press pagedown"]
    assert match("scroll") is None  # partial utterance must not page the screen
    assert match("full screen").lines == ["press f11"]
    assert match("hey skyhand, go back").lines == ["press alt+left"]
    assert match("click sign in", ELS).lines == ['click @"Sign in"']
    assert match("open pricing", ELS).lines == ['click @"Pricing"']


def test_playback_uses_the_systems_media_keys_for_any_player(monkeypatch):
    monkeypatch.setattr(reflex, "IS_WINDOWS", True)
    assert match("pause").lines == ["press playpause"]
    assert match("skip this song").lines == ["press nexttrack"]
    assert match("turn it up").lines == ["press volumeup"] * 3
    for _, lines, _ in MEDIA:
        assert all(parse_combo(l.split()[1])[0] in WINDOWS_VK for l in lines)
    monkeypatch.setattr(reflex, "IS_WINDOWS", False)
    assert match("pause") is None


def test_two_controls_with_that_name_are_not_a_reflex():
    assert match("click pricing", [*ELS, el("AXLink", "Pricing", 400)]) is None


def test_searches_wait_for_the_whole_query():
    assert match("search quill for minutes") is None


def test_risky_unknown_or_longer_requests_are_left_to_the_model():
    assert match("click send", ELS) is None  # sends: the model and its checks
    assert match("click delete account", ELS) is None
    assert match("click buy now", ELS) is None
    assert match("click the blue thing", ELS) is None  # no element by that name
    assert match("send an email to grace@example.com saying hi") is None
    assert match("book a table for four") is None
