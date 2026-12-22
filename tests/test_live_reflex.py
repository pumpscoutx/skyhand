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


def test_playback_goes_to_the_player_in_front_never_the_media_keys(monkeypatch):
    monkeypatch.setattr(reflex, "IS_WINDOWS", True)
    assert match("pause").lines == ["media pause"] and match("pause the video").lines == ["media pause"]
    assert match("resume").lines == ["media play"] and match("mute this video").lines == ["media mute"]
    assert match("unmute").lines == ["media unmute"]
    assert match("skip this song") is None  # (no exact way to the player in front: the model's)
    assert match("turn it up").lines == ["press volumeup"] * 3
    for _, lines, _ in MEDIA:
        assert not any("playpause" in l or "nexttrack" in l or l == "press mute" for l in lines)
        assert all(l.startswith("media ") or parse_combo(l.split()[1])[0] in WINDOWS_VK for l in lines)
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
