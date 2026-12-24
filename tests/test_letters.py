"""A page that lists its text letter by letter is read as words. The texts are made up."""
import asyncio

from skyhand.live import policy
from skyhand.live.click_guard import match_ax_strict
from skyhand.live.letters import join_letters
from skyhand.live.resolve import Resolver


def spelled(lines, x=100, y=200, spaces=False):
    out = []
    for r, line in enumerate(lines):
        for i, ch in enumerate(line):
            if ch != " " or spaces:
                out.append({"role": "AXStaticText", "title": ch, "x": x + 10 * i, "y": y + 30 * r, "w": 10, "h": 20})
    return out


PASSAGE = ["Seven green kites drifted", "over the quiet harbour."]
BUTTON = {"role": "AXButton", "title": "Restart", "x": 400, "y": 20, "w": 80, "h": 30}


def test_letters_become_the_passage_they_show():
    for spaces in (False, True):
        got = join_letters([BUTTON, *spelled(PASSAGE, spaces=spaces), BUTTON])
        assert [e["title"] for e in got] == ["Restart", "Seven green kites drifted over the quiet harbour.", "Restart"]
        assert (got[1]["x"], got[1]["y"], got[1]["w"], got[1]["h"]) == (100, 200, 250, 50)


def test_a_centred_last_line_and_a_narrow_space_belong_to_it():
    """Measured on a real page: letters 9 wide and 17 high, a last line in the middle, 2 pixels after a full stop."""
    els = []
    for line, x0, y in (("Nine red boats left.", 100, 0), ("At dusk the bay lay quiet and wide", 100, 24), ("under rain.", 220, 48)):
        x = x0
        for ch in line:
            if ch == " ":
                x += 2 if els[-1]["title"] == "." else 4
            else:
                els.append({"role": "AXStaticText", "title": ch, "x": x, "y": y, "w": 9, "h": 17})
                x += 9
    assert [e["title"] for e in join_letters(els)] == ["Nine red boats left. At dusk the bay lay quiet and wide under rain."]


def test_words_from_its_middle_find_it_and_two_words_do_not():
    joined = join_letters([BUTTON, *spelled(PASSAGE)])
    assert match_ax_strict("drifted over the quiet", joined)[0]["spelled"]
    assert match_ax_strict("purple kites drifted over", joined) is None


def test_the_first_words_of_a_long_passage_find_it():
    long = join_letters(spelled([*PASSAGE, "Nobody on the pier had seen", "so many of them at once", "since the old mill closed down."]))
    assert match_ax_strict("Seven green kites drifted", long)[0]["spelled"]
    plain = [{**long[0], "spelled": False}]
    assert match_ax_strict("Seven green kites drifted", plain) is None  # an ordinary long text only mentions them


def test_labels_along_a_board_and_short_runs_stay_as_they_are():
    files = [{"role": "AXStaticText", "title": c, "x": 60 * i, "y": 500, "w": 10, "h": 18} for i, c in enumerate("abcdefghijklmnop")]
    assert join_letters(files) is files
    pager = spelled(["12345678"])
    assert join_letters(pager) is pager
    plain = [BUTTON]
    assert join_letters(plain) is plain and join_letters(None) is None


def test_its_first_words_are_enough_to_click_it():
    async def listed(**_):
        return [BUTTON, *spelled(PASSAGE)]

    r = Resolver(listed, None, lambda: None)
    f = asyncio.run(r.find("Seven green kites drifted", wait_s=0.0, strict=True))
    assert f is not None and 100 <= f.x <= 350 and 200 <= f.y <= 250
    assert match_ax_strict("Seven green kites drifted", join_letters(spelled(PASSAGE))) is not None


def test_a_passage_typed_into_the_page_counts_when_the_page_answers():
    text = "Seven green kites drifted over the quiet harbour."
    before, after = {f"AXStaticText '{text}'"}, {"AXStaticText '312 wpm'"}
    assert policy.copied(text, "AXStaticText", before, after)
    assert not policy.copied(text, "AXStaticText", before, before)  # nothing happened
    assert not policy.copied(text, "AXTextField", before, after)  # a field shows what was typed into it
    assert not policy.copied("Something else entirely", "AXStaticText", before, after)


def test_keys_that_only_scrolled_the_page_did_not_arrive():
    def page(dy, *more):
        return [{"role": "document", "title": "Practice", "x": 0, "y": 80, "w": 900, "h": 600},
                *({"role": "AXStaticText", "title": t, "x": 9, "y": y + dy, "w": 90, "h": 20}
                  for t, y in (("Lessons", 300), ("Kites and boats", 420), ("How it counts", 560))), *more]

    assert policy.only_scrolled(page(0), page(-150))
    assert not policy.only_scrolled(page(0), page(0, BUTTON))
    moved = page(0)
    moved[2] = {**moved[2], "y": 700}  # a result took its place: the heading above it stands where it stood
    assert not policy.only_scrolled(page(0), moved)
    assert not policy.only_scrolled(None, page(0))


def test_a_web_app_window_with_nothing_in_its_page_is_still_opening():
    from skyhand.live.click_guard import page_is_in

    page = {"role": "document", "title": "Orchard", "x": 0, "y": 0, "w": 900, "h": 600}
    assert not page_is_in([page])
    assert not page_is_in([page, {"role": "AXButton", "title": "Close", "x": 880, "y": -30, "w": 20, "h": 20}])
    assert page_is_in([page, BUTTON]) and page_is_in([BUTTON]) and page_is_in([])
