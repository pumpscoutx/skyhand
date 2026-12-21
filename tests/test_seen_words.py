import asyncio

from skyhand.act.ocr_win import find, phrases
from skyhand.live.resolve import Resolver

# (x, y, w, h, line, text) as Windows' recognizer gives them
WORDS = [(10, 10, 40, 16, 1, "Play"), (56, 10, 60, 16, 1, "online"), (300, 10, 50, 16, 1, "Settings"),
         (10, 60, 40, 16, 2, "Play"), (56, 60, 70, 16, 2, "computer"), (10, 120, 60, 16, 3, "Resign")]


def test_words_become_the_phrases_the_screen_shows():
    got = phrases(WORDS, dx=100, dy=200)
    assert [p["text"] for p in got] == ["Play online", "Settings", "Play computer", "Resign"]  # a wide gap parts labels
    assert (got[0]["x"], got[0]["y"], got[0]["w"]) == (110, 210, 106)


def test_the_words_are_found_once_or_not_at_all():
    seen = phrases(WORDS)
    box, score = find("Resign", seen)
    assert (box["x"], box["y"], score) == (10, 120, 1.0)
    box, _ = find("play computer", seen)
    assert (box["x"], box["w"]) == (10, 116)
    assert find("Play", seen) is None  # only inside longer labels: not a control of its own
    assert find("Offer draw", seen) is None
    line = phrases([(10, 10, 50, 16, 1, "Scroll"), (64, 10, 40, 16, 1, "down"), (108, 10, 20, 16, 1, "to"),
                    (132, 10, 50, 16, 1, "search.")])
    assert find("Search", line) is None  # a word in a sentence is text, not the Search button
    twice = phrases([(10, 10, 50, 16, 1, "Resign"), (10, 300, 50, 16, 2, "Resign")])
    assert find("Resign", twice) is None  # drawn twice alike: the caller says so rather than guess


def test_the_resolver_clicks_drawn_words_only_where_nothing_listed_is_called_otherwise():
    seen = phrases(WORDS)

    async def listed(**_):
        return [{"role": "AXButton", "title": "Settings menu", "x": 290, "y": 5, "w": 80, "h": 30}]

    async def drawn(fresh=False):
        return seen

    r = Resolver(listed, None, lambda: None)
    r.seen_text = drawn
    f = asyncio.run(r.find("Resign", wait_s=0.0, strict=True))
    assert f is not None and (f.x, f.y, f.via) == (40, 128, "seen")
    f = asyncio.run(r.find("Settings", wait_s=0.0, strict=True))
    assert f is None or f.via != "seen"  # a listed control is there: the drawn word doesn't decide


def test_a_drawing_that_reacts_to_clicks_doesnt_hide_its_words():
    seen = phrases(WORDS)

    async def listed(**_):  # the board itself, listed as one unnamed control
        return [{"role": "AXButton", "title": "", "x": 0, "y": 0, "w": 900, "h": 500}]

    async def drawn(fresh=False):
        return seen

    r = Resolver(listed, None, lambda: None)
    r.seen_text = drawn
    f = asyncio.run(r.find("Play computer", wait_s=0.0, strict=True))
    assert f is not None and f.via == "seen" and (f.x, f.y) == (68, 68)
