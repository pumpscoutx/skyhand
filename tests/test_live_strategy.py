"""Single execution strategy (skyhand/live/strategy.py)."""
import pytest

from skyhand.act import apps
from skyhand.live import strategy


@pytest.fixture(autouse=True)
def this_computer(monkeypatch, tmp_path):
    monkeypatch.setattr(apps, "_apps", [("Quill", "q")])
    monkeypatch.setenv("SKYHAND_PLACES", str(tmp_path / "places.json"))


def test_opening_or_searching_is_the_whole_request():
    assert strategy.plan("Hey Sky, open quill").mode == "act_done"
    st = strategy.plan("Hey Sky, open example dot com and search for blue lamps")
    assert st.mode == "act_done" and st.shortcut.then


def test_more_to_do_goes_on_with_the_model():
    for said in ("open example dot com. Find the opening hours.", "open example.com and search for lamps under ten dollars"):
        st = strategy.plan(said)
        assert st.mode == "act_then_live" and not st.shortcut.complete


def test_unknown_is_live():
    assert strategy.plan("click the blue button").mode == "live"
    assert strategy.plan("open plumdeck").mode == "live"
