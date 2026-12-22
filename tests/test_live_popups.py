import asyncio

from skyhand.live.agent import inner_quotes
from skyhand.live.popups import hint, meant, way_out
from test_live_finish import Judge, session


def b(title, x=10, y=10, role="AXButton", w=60, h=20):
    return {"role": role, "title": title, "x": x, "y": y, "w": w, "h": h}


def test_a_made_up_name_finds_the_control_it_means():
    els = [b("Add adult", y=10), b("Remove adult", y=40), b("Done", y=70)]
    assert hint("Plus button", els)[0]["title"] == "Add adult"
    assert hint("minus", els)[0]["title"] == "Remove adult"
    assert hint("OK button", els)[0]["title"] == "Done"
    assert hint("Wifi", els) == (None, "")


def test_several_that_fit_are_offered_not_guessed():
    els = [b("Add adult"), b("Add child", y=40), b("Add infant", y=70)]
    one, why = hint("Plus button", els)
    assert one is None and '"Add adult"' in why and '"Add child"' in why


def test_the_fewest_extra_words_win():
    assert meant("Close", [b("Close account", y=10), b("Close", y=40)])[0]["title"] == "Close"


def test_a_popups_way_out_comes_first():
    names = [e["title"] for e in way_out([b("Accept all"), b("Subscribe"), b("No thanks"), b("Settings")])]
    assert names[0] == "No thanks" and names[-1] in ("Accept all", "Subscribe")
    assert way_out([b("Allow"), b("Reject all")])[0]["title"] == "Reject all"


def test_lines_written_a_little_wrong_are_put_right():
    assert inner_quotes("click click at 408 385") == "click 408 385"
    assert inner_quotes("click 16 85 (ok)") == "click 16 85"
    assert inner_quotes('click aria-label="Add"') == 'click @"Add"'
    assert inner_quotes("refresh") == "press f5"
    assert inner_quotes('type "hello (ok)"') == 'type "hello (ok)"'  # typed words stay as they are


def test_a_made_up_name_is_clicked_as_the_one_it_means():
    els = [b("Add adult", x=100, y=100), b("Done", x=100, y=200)]
    a, _ = session("2 adults", els, els, Judge())

    async def find(desc, wait_s=1.5, strict=False, **kw):
        return None  # nothing called that
    a.resolver.find = find
    line, why = asyncio.run(a._resolve_line('click @"Plus button"'))
    assert line == "click 130 110" and "Add adult" in a._rewrote


def test_a_popups_close_is_not_the_windows():
    els = [b("Minimize", x=1100, y=0), b("Close", x=1220, y=0), b("Close", x=600, y=500)]
    a, _ = session("fill in the form", els, els, Judge())

    async def find(desc, wait_s=1.5, strict=False, **kw):
        from skyhand.live.resolve import Found

        return Found(1250, 10, "AXButton 'Close'", "ax", 1.0, 1.2, role="AXButton", box=(1220, 0, 60, 20))
    a.resolver.find = find
    line, why = asyncio.run(a._resolve_line('click @"Close"'))
    assert line == "click 630 510", why


def test_a_target_further_down_is_scrolled_to_before_the_click():
    import types

    els = [b("A long headline about the news of the day", x=400, y=870, role="AXLink", w=200)]
    a, _ = session("open the top story", els, els, Judge())
    a.s.ring = types.SimpleNamespace(newest=lambda: types.SimpleNamespace(width=1280, height=720, display=None))
    spots = iter([(500, 880), (500, 300)])

    async def find(desc, wait_s=1.5, strict=False, **kw):
        from skyhand.live.resolve import Found

        x, y = next(spots)
        return Found(x, y, f"AXLink {desc!r}", "ax", 1.0, 1.2, role="AXLink", box=(x - 100, y - 10, 200, 20))

    a.resolver.find = find
    line, why = asyncio.run(a._resolve_line('click @"A long headline about the news of the day"'))
    assert line == "click 500 300", why


def test_a_near_name_on_the_page_beats_the_browsers_own_button():
    from skyhand.live.resolve import match_ax

    els = [{"role": "AXButton", "title": "Tab search", "x": 8, "y": 8, "w": 36, "h": 36},
           {"role": "document", "title": "Flights", "x": 0, "y": 109, "w": 1920, "h": 900},
           {"role": "AXButton", "title": "Search flights", "x": 600, "y": 500, "w": 90, "h": 36}]
    c, _ = match_ax("Search", els)
    assert c["title"] == "Search flights"


def test_next_means_the_pages_arrow_not_the_browsers_forward():
    from skyhand.live.popups import meant

    els = [{"role": "AXButton", "title": "Forward", "x": 53, "y": 58, "w": 43, "h": 43},
           {"role": "document", "title": "Hotels", "x": 0, "y": 109, "w": 1920, "h": 900},
           {"role": "AXButton", "title": "Forward", "x": 900, "y": 300, "w": 30, "h": 30}]
    assert [e["y"] for e in meant("Next", els)] == [300]


def test_done_near_something_behind_a_dialog_is_the_dialogs_done():
    from skyhand.live.resolve import match_ax

    els = [{"role": "AXButton", "title": "Stops", "x": 300, "y": 240, "w": 70, "h": 30},
           {"role": "AXButton", "title": "Done", "x": 380, "y": 365, "w": 40, "h": 30},  # behind, near Stops
           {"role": "AXGroup", "title": "Stops dialog", "x": 500, "y": 200, "w": 500, "h": 400},
           {"role": "AXCheckBox", "title": "Nonstop only", "x": 520, "y": 300, "w": 200, "h": 30},
           {"role": "AXButton", "title": "Clear", "x": 700, "y": 550, "w": 60, "h": 30},
           {"role": "AXButton", "title": "Done", "x": 900, "y": 550, "w": 60, "h": 30}]
    c, _ = match_ax("Done near Stops", els)
    assert c["x"] == 900


def test_a_bare_close_never_means_close_account():
    from skyhand.live.popups import meant

    els = [{"role": "AXButton", "title": "Close account", "x": 10, "y": 10, "w": 90, "h": 30},
           {"role": "AXButton", "title": "Close dialog", "x": 300, "y": 10, "w": 30, "h": 30}]
    assert [e["title"] for e in meant("Close", els)] == ["Close dialog"]
    assert meant("Close", els[:1]) == []
    assert [e["title"] for e in meant("plus adults", [{"role": "AXButton", "title": "Increase number of adults", "x": 1, "y": 1, "w": 9, "h": 9}])]
