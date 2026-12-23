"""Icons with no name are found in the picture, close up, inside the page; the browser's own bar isn't the page."""
import asyncio

from skyhand.live.resolve import PICTURE, area_of


def test_names_that_describe_a_picture():
    for t in ("trash can icon", "gear", "notification bell", "padlock icon", "magnifying glass", "🔔", "star icon"):
        assert PICTURE.search(t), t
    for t in ("Save", "Country", "Add to cart"):
        assert not PICTURE.search(t), t


def test_looked_for_only_in_the_page():
    els = [{"role": "AXTextField", "title": "Address and search bar", "x": 100, "y": 40, "w": 800, "h": 24},
           {"role": "document", "title": "Photo editor", "x": 0, "y": 75, "w": 1280, "h": 600}]
    from skyhand.live import click_guard

    bar, page = click_guard.page_of(els)
    if page is not None:
        assert area_of(els, 1280, 720)[1] >= 75


def test_a_miss_is_kept_on_this_pc_only(tmp_path, monkeypatch):
    from skyhand.live import misses

    monkeypatch.setenv("SKYHAND_MISSES", str(tmp_path))
    for i in range(35):
        misses.note("click the bell", f"bell {i}", "could not find", [{"role": "AXButton", "title": "Save"}], b"jpg")
    assert len(list(tmp_path.glob("*.json"))) == misses.KEEP
