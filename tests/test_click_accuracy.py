"""A click goes to the control that was named, or nowhere; and the code that gets it there starts."""
from __future__ import annotations

import builtins
import symtable
import sys
from pathlib import Path

import pytest

from skyhand.live.click_guard import element_at_point, match_ax_strict
from skyhand.live.click_target import click_point

SRC = Path(__file__).resolve().parents[1] / "src"


def el(role, title, x, y, w, h):
    return {"role": "AX" + role, "title": title, "x": x, "y": y, "w": w, "h": h}


NAMES = ("Share Send Save Bookmark Menu More Options Play Watch Reply Comments Like Dislike Follow Subscribe Join Settings "
         "Delete Edit Close Cancel OK Submit Search Filter Sort Download Upload Copy Back").split()
SCREENS = {
    "toolbar": [el("Button", n, 20 + (i % 10) * 90, 20 + (i // 10) * 50, 70, 30) for i, n in enumerate(NAMES)],
    "icons": [el("Button", n, 20 + (i % 10) * 40, 20 + (i // 10) * 40, 30, 30) for i, n in enumerate(NAMES)],
    "tabs": [el("Tab", "YouTube", 0, 0, 250, 41), el("Button", "Close", 220, 10, 20, 20),
             el("Tab", "Inbox", 250, 0, 250, 41), el("Button", "Close", 470, 10, 20, 20)],
    "rows": [c for i, n in enumerate(["Lofi hip hop radio", "Jazz for study", "Rain sounds"])
             for c in (el("Cell", n, 0, 100 + i * 110, 700, 100), el("Button", "More actions", 660, 110 + i * 110, 24, 24))],
    "dialog": [el("Button", "Save", 500, 400, 80, 30), el("Button", "Don't Save", 590, 400, 100, 30),
               el("Button", "Cancel", 700, 400, 80, 30), el("Button", "Save as", 10, 10, 80, 30)],
    "desktop": [el("Cell", n, 10 + i * 100, 50, 80, 90)
                for i, n in enumerate(["Adobe", "Adobe Photoshop", "Documents", "New folder", "New folder (2)"])],
}
KIND = {"AXButton": " button", "AXTab": " tab", "AXCell": " item"}


@pytest.mark.parametrize("screen", SCREENS)
def test_the_exact_name_lands_in_the_middle_of_that_control(screen):
    els = SCREENS[screen]
    for c in els:
        if sum(x["title"] == c["title"] for x in els) > 1:
            continue
        for said in (c["title"], c["title"].lower(), c["title"] + KIND[c["role"]], "the " + c["title"]):
            m = match_ax_strict(said, els)
            assert m is not None and m[0] is c, (said, m and m[0]["title"])
            assert click_point(said, m[0]) == (c["x"] + c["w"] // 2, c["y"] + c["h"] // 2), said


def test_look_alikes_are_never_guessed():
    for els in ([el("Button", "Like", 10, 10, 30, 30), el("Button", "Like", 10, 400, 30, 30)],
                [el("Button", "Delete", 10, 10, 20, 20), el("Button", "Delete", 300, 10, 60, 30)]):
        assert match_ax_strict(els[0]["title"], els) is None
        assert match_ax_strict(els[0]["title"] + " button", els) is None


def test_saving_is_not_the_opposite_of_saving():
    assert match_ax_strict("Save", [el("Button", "Don't Save", 0, 0, 90, 30)]) is None
    assert match_ax_strict("Don't save", [el("Button", "Save", 0, 0, 90, 30)]) is None


def test_the_control_under_the_point_wins_over_its_small_neighbour():
    big, small = el("Button", "Open report", 100, 100, 200, 40), el("Button", "x", 304, 110, 16, 16)
    assert element_at_point([big, small], 296, 118) is big


def test_a_link_and_the_row_holding_it_are_one_target():
    row, link = el("Cell", "Invoice 42", 0, 100, 600, 60), el("Link", "Invoice 42", 20, 115, 90, 20)
    assert match_ax_strict("Invoice 42", [row, link])[0] in (row, link)


def test_no_name_is_used_that_does_not_exist():
    """Live mode once shipped with `live` for `self.live`: every start failed, and tests with stand-ins passed."""
    ok = set(dir(builtins)) | {"__file__", "__name__", "__class__", "__path__", "__spec__", "__doc__",
                               "__conditional_annotations__"}
    bad = []
    for p in SRC.rglob("*.py"):
        top = symtable.symtable(p.read_text(encoding="utf-8"), str(p), "exec")
        known = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}

        def each(t):
            yield t
            for c in t.get_children():
                yield from each(c)

        for t in each(top):
            known |= {s.get_name() for s in t.get_symbols() if s.is_declared_global() and s.is_assigned()}
        for t in each(top):
            bad += [f"{p.name}:{t.get_lineno()} {t.get_name()}: {s.get_name()}" for s in t.get_symbols()
                    if s.is_referenced() and s.is_global() and s.get_name() not in known | ok]
    assert not bad, bad


def _uia():
    try:
        from skyhand.act import uia_win
    except (ImportError, ValueError, AttributeError):
        pytest.skip("needs Windows ctypes")
    return uia_win


def test_what_is_under_the_point_decides_whether_to_click():
    u = _uia()

    def hit(role, x, y, w, h):
        return u.Element(role, "", "", x, y, w, h, True, role in ("button", "link", "listitem"))

    button, row = (100, 100, 80, 30), (0, 100, 700, 100)
    assert u.lands(button, hit("button", 100, 100, 80, 30))
    assert u.lands(button, hit("text", 110, 105, 40, 15))        # its own label
    assert u.lands(button, hit("pane", 0, 0, 1900, 1000))        # an app that reports only the window
    assert not u.lands(button, hit("button", 90, 125, 300, 60))  # a banner's button over part of it
    assert not u.lands(button, hit("button", 400, 400, 80, 30))  # it moved
    assert not u.lands(row, hit("button", 660, 110, 24, 24))     # the row's own menu button


def test_other_places_on_a_control_are_tried_from_the_chosen_point_out():
    u = _uia()
    spots = u.click_spots((100, 100, 80, 30), (140, 115))
    assert spots[0] == (140, 115) and len(spots) > 4
    assert all(100 <= x <= 180 and 100 <= y <= 130 for x, y in spots)


def test_a_guessed_point_goes_to_the_middle_of_the_control_it_is_on():
    from skyhand.desktop.runner import snap
    from skyhand.elements import parse_table

    rows = [("button", 100, 100, 80, 30), ("textfield", 300, 100, 200, 30), ("listitem", 600, 100, 70, 80)]
    t = parse_table({"table": "t", "frame_seq": 1, "frame": [1280, 720], "elements": [
        {"n": i, "role": r, "title": r, "x": x, "y": y, "w": w, "h": h} for i, (r, x, y, w, h) in enumerate(rows, 1)]})
    assert snap(103, 102, t) == snap(96, 110, t) == (140, 115)  # at its edge, or just beside it
    assert snap(610, 170, t) == (635, 140)
    assert snap(320, 110, t) is None  # where in a text field matters
    assert snap(900, 500, t) is None and snap(900, 500, None) is None


@pytest.mark.skipif(sys.platform != "win32", reason="UI Automation")
def test_a_control_that_moved_away_is_not_clicked_through_the_page_behind_it(monkeypatch):
    import types

    from skyhand.act import uia_win as u

    def el(role, x, y, w, h, act=False):
        return u.Element(role, "", "", x, y, w, h, True, act)

    reader = next(c for c in vars(u).values() if isinstance(c, type) and hasattr(c, "_still_there"))
    r = reader.__new__(reader)
    r._lock = __import__("threading").RLock()
    r.user32 = types.SimpleNamespace(WindowFromPoint=lambda pt: 0)
    page, box = el("document", 0, 0, 1900, 1000), (1000, 250, 70, 26)
    monkeypatch.setattr(r, "_uia", lambda: None, raising=False)
    monkeypatch.setattr(r, "_at", lambda uia, pt: page, raising=False)
    monkeypatch.setattr(r, "_read", lambda h: [page, el("button", 1001, 251, 70, 26, True)], raising=False)
    assert r.landing(box, [(1035, 263)])[0] == 0  # the app only names the page, but the button is there
    monkeypatch.setattr(r, "_read", lambda h: [page, el("button", 1250, 330, 70, 26, True)], raising=False)
    assert r.landing(box, [(1035, 263)])[0] is None  # it moved


def test_the_thing_near_another_is_not_the_other():
    from skyhand.live.click_guard import match_ax_strict

    def link(name, x, y, w):
        return {"role": "AXLink", "title": name, "x": x, "y": y, "w": w, "h": 12, "enabled": True}

    rows = []
    for i, (head, n) in enumerate((("A garden in winter", 12), ("The lake is frozen", 40), ("Bread at home", 12))):
        rows += [link(head, 60, 100 + 36 * i, 300), link("hide", 200, 113 + 36 * i, 30), link(f"{n} comments", 300, 113 + 36 * i, 80)]
    pick = lambda t: match_ax_strict(t, rows)[0]  # noqa: E731
    assert pick("40 comments near The lake is frozen") is rows[5]
    assert pick("12 comments near Bread at home") is rows[8] and pick("12 comments near A garden in winter") is rows[2]
    assert pick("hide near The lake is frozen") is rows[4]


def test_a_wrapped_link_is_clicked_on_its_words():
    from skyhand.act.uia_win import Element, surrounds

    link = (100, 100, 400, 40)
    paragraph = Element("text", "long text", "", 100, 98, 700, 44, True, False)
    assert surrounds(link, paragraph)
    assert not surrounds(link, Element("link", "the link", "", 100, 100, 400, 40, True, True))
    assert not surrounds(link, Element("text", "part", "", 100, 100, 180, 20, True, False))


def test_nothing_typed_is_not_written():
    from skyhand.live import agent as ag

    assert ag.ASKS_TO_WRITE.search("put the ten longest rivers into the spreadsheet") and ag.ASKS_TO_WRITE.search("write this in a note")
    assert not ag.ASKS_TO_WRITE.search("put the kettle in the basket") and not ag.ASKS_TO_WRITE.search("open the note")
    assert ag.WROTE.match('type "x" -> ok') and not ag.WROTE.match('click @"x" -> ok')
