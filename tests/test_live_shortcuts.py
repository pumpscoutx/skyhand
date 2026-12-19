"""Opening and searching with no model turn, for whatever this user has: no app or site is named in the code
(skyhand/live/shortcuts.py, places.py). The names here are made up on purpose."""
import re
from pathlib import Path

import pytest

from skyhand.act import apps
from skyhand.live import places
from skyhand.live.shortcuts import names_a_place, normalize_spoken, plan

APPS = [("Zephyr Notes", "z"), ("Quill", "q"), ("Quill Studio", "qs"), ("Acme Draw", "ad"), ("Acme Paint", "ap"),
        ("Calculator", "c"), ("File Explorer", "f")]
SEARCH = 'click @"search field"'


@pytest.fixture(autouse=True)
def this_computer(monkeypatch, tmp_path):
    monkeypatch.setattr(apps, "_apps", APPS)
    monkeypatch.setenv("SKYHAND_PLACES", str(tmp_path / "places.json"))


def test_an_installed_app_is_opened_by_its_own_name():
    assert plan("open quill").app == "Quill"  # its whole name, not the longer one
    assert plan("Hey Sky, can you open Zephyr Notes please").app == "Zephyr Notes"
    assert plan("open notes").app == "Zephyr Notes"  # the end of only one app's name
    assert plan("open acme") is None  # two apps: not a guess
    p = plan("open quill in full screen")
    assert p.app == "Quill" and p.then == ["wait 550", "press f11"] and p.complete


def test_an_address_is_opened_as_said():
    assert plan("open example.org").url == "https://example.org"
    assert plan("go to example dot com").url == "https://example.com"
    assert normalize_spoken("open example dot com") == "open example.com"
    assert plan("open report.pdf") is None  # a file, not a site


def test_an_unknown_name_is_left_to_the_model_then_remembered():
    assert plan("open plumdeck") is None
    assert names_a_place("Hey Sky, open Plum Deck please") == "Plum Deck"
    assert places.learn("Plum Deck", "https://www.plumdeck.example/home?user=7#top", "Home - Browser")
    p = plan("open plumdeck")  # however speech splits it
    assert p.url == "https://www.plumdeck.example/home" and p.complete  # no query, nothing personal
    s = plan("search plum deck for blue lamps")
    assert s.url == p.url and s.then == [SEARCH, 'type "blue lamps"', "press enter"] and s.complete
    both = plan("open plumdeck and search for blue lamps under ten dollars")
    assert both.then[1] == 'type "blue lamps under ten dollars"' and not both.complete  # the model reads the results
    assert plan("open plumdeck and play the newest one").complete is False


def test_only_a_page_that_is_that_place_is_remembered():
    assert not places.learn("plumdeck", "https://search.example/find?q=plumdeck", "plumdeck - Search")
    assert not places.learn("plumdeck", "https://other.example/", "Something else")
    assert not places.learn("the second tab", "https://tab.example/", "tab")
    assert not places.learn("plumdeck", "file:///c:/plumdeck.html", "plumdeck")
    assert not places.learn("plumdeck", "https://me:secret@plumdeck.example/", "plumdeck")
    assert plan("open plumdeck") is None


def test_searching_inside_an_app_or_the_page_in_front():
    p = plan("search quill for meeting minutes")
    assert p.app == "Quill" and p.then == [SEARCH, 'type "meeting minutes"', "press enter"]
    here = plan("search this site for blue widget", "http://127.0.0.1:8080/index.html")
    assert here.then[0] == SEARCH and here.complete
    assert not plan("search this site for blue widget and tell me its price", "http://127.0.0.1:8080/").complete
    web = plan("search the web for banana bread")
    assert web.url.endswith("banana+bread") and web.complete


def test_anything_else_is_left_to_the_model():
    for said in ("book a table for four on friday", "reply to the email from grace saying yes", "open the reports folder",
                 "search my files for the tax form", "send an email to ada@example.com saying hi", "open the first email"):
        assert plan(said) is None, said


def test_no_app_or_site_is_named_in_the_live_code():
    """What a person uses is looked up when they say it; it is never written into the code."""
    src = Path(places.__file__).parents[1]
    names = re.compile(r"youtube|gmail|\bchess|amazon|netflix|spotify|discord|reddit|linkedin|twitter|"
                       r"facebook|instagram|whatsapp|wikipedia|github\.com|ebay|chatgpt|photoshop|vs ?code", re.I)
    files = [*(src / "live").glob("*.py"), src / "act" / "apps.py", src / "desktop" / "live_engine.py"]
    found = [f"{p.name}:{n} {line.strip()[:90]}" for p in files
             for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if names.search(line)]
    assert not found, found
