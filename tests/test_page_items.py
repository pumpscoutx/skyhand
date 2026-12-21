import asyncio

from skyhand.act.uia_win import Element
from skyhand.live.page_items import merged, script_text, to_elements

PAGE = {"vw": 1000, "vh": 500, "items": [
    {"role": "button", "name": "12", "value": "", "x": 100, "y": 50, "w": 40, "h": 40, "enabled": True, "top": True},
    {"role": "text", "name": "Price 12 euros", "x": 10, "y": 300, "w": 120, "h": 20},
    {"role": "button", "name": "Behind", "x": 500, "y": 50, "w": 60, "h": 30, "top": False},
    {"role": "link", "name": "Half out", "x": -20, "y": 480, "w": 60, "h": 40},
    {"role": "dialog", "name": "dialog Filters", "x": 300, "y": 100, "w": 400, "h": 300},
    {"role": "weird", "name": "skip", "x": 1, "y": 1, "w": 9, "h": 9}]}


def test_page_items_land_on_screen_in_windows_pixels():
    els = {e.name: e for e in to_elements(PAGE, (0, 100, 2000, 1000))}  # a 2x screen, page 100 px down
    day = els["12"]
    assert (day.role, day.x, day.y, day.w, day.h, day.actionable) == ("button", 200, 200, 80, 80, True)
    assert els["Price 12 euros"].role == "text" and not els["Price 12 euros"].actionable
    assert not els["Behind"].actionable  # covered where it would be clicked
    assert (els["Half out"].x, els["Half out"].h) == (0, 40)  # cut to what is in view
    assert els["dialog Filters"].role == "group" and "skip" not in els


def test_the_page_replaces_windows_list_inside_its_area_only():
    win = [Element("button", "Reload", "", 100, 50, 30, 30, True, True),
           Element("document", "Page", "", 0, 100, 2000, 1000, True, False),
           Element("text", "12", "", 210, 210, 20, 20, True, False)]
    out = merged(win, to_elements(PAGE, (0, 100, 2000, 1000)), (0, 100, 2000, 1000))
    names = [(e.role, e.name) for e in out]
    assert ("button", "Reload") in names and ("document", "Page") in names
    assert ("text", "12") not in names and ("button", "12") in names


def test_the_script_is_runnable_text():
    s = script_text()
    assert s.startswith("(function(){") and "export " not in s and "return readPage();" in s


def test_the_server_asks_the_extension_and_gets_the_page():
    from skyhand.server import extension as ext

    class Link:
        loop = None

        async def ask_page(self, timeout):
            return {"items": [], "title": "t"}

    async def main():
        link = Link()
        link.loop = asyncio.get_running_loop()
        ext._links.append(link)
        try:
            return await ext.read_page(0.3)
        finally:
            ext._links.remove(link)

    assert asyncio.run(main()) == {"items": [], "title": "t"}
    assert asyncio.run(ext.read_page(0.1)) is None  # nobody connected


def test_windows_list_stands_inside_frames_the_page_cant_read():
    from skyhand.live.page_items import frames

    page = dict(PAGE, items=PAGE["items"] + [{"role": "frame", "x": 600, "y": 300, "w": 200, "h": 100}])
    vp = (0, 100, 2000, 1000)
    holes = frames(page, vp)
    assert holes == [(1200, 700, 400, 200)]
    win = [Element("button", "Accept all", "", 1300, 750, 80, 30, True, True),
           Element("button", "Old page copy", "", 210, 210, 20, 20, True, True)]
    names = [e.name for e in merged(win, to_elements(page, vp), vp, holes)]
    assert "Accept all" in names and "Old page copy" not in names
    assert "" not in [e.name for e in to_elements(page, vp) if e.role == "frame"]  # frames aren't elements


def test_a_silent_extension_is_left_alone_for_a_moment():
    from skyhand.server import extension as ext

    class Link:
        calls = 0

        async def ask_page(self, timeout):
            Link.calls += 1
            return None

    async def main():
        link = Link()
        link.loop = asyncio.get_running_loop()
        ext._links.append(link)
        try:
            return await ext.read_page(0.1), await ext.read_page(0.1)
        finally:
            ext._links.remove(link)

    assert asyncio.run(main()) == (None, None) and Link.calls == 1


def test_the_page_area_is_known_before_windows_knows_the_page():
    from skyhand.live.popups import meant

    vp = (0, 100, 2000, 1000)
    win = [Element("button", "Tab search", "", 5, 5, 24, 24, True, True)]  # the browser's own bar
    out = merged(win, to_elements(PAGE, vp), vp, title="Flights")
    doc = [e for e in out if e.role == "document"]
    assert len(doc) == 1 and (doc[0].x, doc[0].y, doc[0].w, doc[0].h) == vp and doc[0].name == "Flights"
    rows = [{"role": {"button": "AXButton", "document": "document"}.get(e.role, e.role), "title": e.name,
             "x": e.x, "y": e.y, "w": e.w, "h": e.h} for e in out]
    assert not meant("search", rows)  # a guess never lands on the browser's bar
