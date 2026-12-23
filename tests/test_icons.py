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


def test_new_on_screen_text_that_matches_the_icon_counts_as_proof():
    from skyhand.live.click_guard import click_proved_by_new_text

    before = {"AXStaticText 'Tools'"}
    after = before | {"AXStaticText 'Last clicked: bell'"}
    assert click_proved_by_new_text("bell icon", before, after)
    assert not click_proved_by_new_text("Save", before, after)


def test_an_icon_next_to_a_name_is_looked_for_in_that_row():
    from skyhand.live.resolve import anchored

    els = [{"role": "AXStaticText", "title": "Pulse Mini", "x": 30, "y": 150, "w": 90, "h": 20},
           {"role": "AXStaticText", "title": "Pulse Max", "x": 30, "y": 214, "w": 90, "h": 20}]
    thing, (x, y, w, h) = anchored("heart icon next to Pulse Mini", els, (0, 80, 1280, 600), 1280, 720)
    assert thing == "heart icon" and y <= 150 and y + h >= 170 and y + h < 214
    assert anchored("heart icon", els, None, 1280, 720) is None
    assert anchored("heart icon near Nobody", els, None, 1280, 720) is None


def test_a_grounder_pick_of_an_icon_is_not_blocked_by_accessibility_at_the_point():
    from skyhand.live.click_guard import validate_resolved_click
    from skyhand.live.resolve import Found

    cands = [{"role": "AXGroup", "title": "", "x": 10, "y": 10, "w": 200, "h": 40}]
    f = Found(30, 30, "trash can icon", "grounder:test", 1.0, 0.9)
    assert validate_resolved_click("trash can icon", f, cands, "click the trash can icon") == ""
