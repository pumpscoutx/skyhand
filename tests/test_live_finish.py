"""The last action ends the request: what should show is looked for by Skyhand itself. Names are made up."""
from __future__ import annotations

import asyncio
import re
import time
import types

import pytest

from skyhand.live import agent as ag
from skyhand.live.agent import LiveAgent
from skyhand.live.click_guard import match_ax_strict
from skyhand.live.harness import build_scope, check_act_line


def item(role, title, x=10, y=10, w=80, h=20, **kw):
    return {"role": role, "title": title, "x": x, "y": y, "w": w, "h": h, **kw}


class Judge:
    def __init__(self, p=0.9):
        self.asked, self.p = 0, p

    async def decide(self, questions, *, text="", images=(), state=None):
        from skyhand.decide.base import Answer

        self.asked += 1
        return [Answer(questions[0].name, questions[0].kind, probability=self.p)]


def session(request, before, after, judge=None):
    """An agent whose one action turns the screen from `before` into `after`."""
    state = {"els": before, "says": []}

    class Host:
        class ring:
            @staticmethod
            def newest():
                return None

            @staticmethod
            async def wait_for(*a, **k):
                return None

        clock = types.SimpleNamespace(now=time.monotonic)

        async def emit(self, kind, **kw):
            state["says"].append((kind, kw.get("text")))

        async def live_act(self, lines):
            state["els"] = after
            return [f"{l} (ok)" for l in lines]

    class Res:
        wants_field = None
        stats: dict = {}

        async def ax_query(self, fresh=False):
            return state["els"]

        async def find(self, desc, wait_s=1.5, strict=False, **kw):
            from skyhand.live.resolve import Found

            return Found(20, 20, desc, "ax", 1.0, 1.2, role="AXButton")

    a = LiveAgent(Host(), None, Res(), judge)
    a.begin(request)
    return a, state


LIST = [item("AXButton", "Ferns"), item("AXStaticText", "Plants", y=60)]
OPENED = [item("AXStaticText", "Ferns of the north", y=60), item("AXButton", "Back")]


def test_the_last_action_ends_the_request_without_asking_anyone():
    judge = Judge()
    a, _ = session("open Ferns", LIST, OPENED, judge)
    r = asyncio.run(a.tool_act(['click @"Ferns"'], done="Opened Ferns", expect="Ferns of the north"))
    assert r["finished"] and a.outcome["status"] == "confirmed" and judge.asked == 0


def test_it_does_not_end_while_the_expected_words_are_missing(monkeypatch):
    monkeypatch.setattr(ag, "EXPECT_WAIT_S", 0.05)
    a, _ = session("open Ferns", LIST, OPENED, Judge())
    r = asyncio.run(a.tool_act(['click @"Ferns"'], done="Opened Ferns", expect="Mosses of the south"))
    assert "finished" not in r and a.outcome is None and "isn't newly on screen" in r["next"]


def test_a_question_is_not_done_before_it_is_answered():
    a, _ = session("open Ferns and tell me how tall they get", LIST, [*OPENED, item("AXStaticText", "Up to 90 cm", y=90)], Judge())

    async def go():
        r = await a.tool_act(['click @"Ferns"'], done="Opened Ferns", expect="Ferns")
        assert "finished" not in r and "answer" in r["next"]
        wrong = await a.tool_finish("done", answer="Up to 70 cm")
        right = await a.tool_finish("done", answer="Up to 90 cm")
        return wrong, right

    wrong, right = asyncio.run(go())
    assert wrong["status"] == "not_done" and right["status"] == "confirmed" and a.decider.asked == 0


async def _at(x, desc):
    from skyhand.live.resolve import Found

    return Found(x, 20, desc, "ax", 1.0, 1.2, role="AXButton")


@pytest.mark.parametrize("request_, button", [("send the note to Ada", "Send"), ("tidy this up", "Delete note")])
def test_what_cannot_be_taken_back_still_gets_a_second_look(request_, button):
    judge = Judge(0.1)
    a, _ = session(request_, [*LIST, item("AXButton", button, x=200)], OPENED, judge)
    a.resolver.find = lambda desc, **k: _at(210, desc)
    r = asyncio.run(a.tool_act([f'click @"{button}"'], done="Done", expect="Ferns"))
    assert judge.asked == 1 and "finished" not in r and a.outcome["status"] == "not_done"


# ------------------------------------------------------------- which control is meant
def test_a_sentence_that_mentions_a_button_is_not_the_button():
    text = item("AXStaticText", "If you choose Agree to everything we will also use your data to build things", w=400)
    assert match_ax_strict("Agree to everything", [text]) is None
    button = item("AXButton", "Agree to everything", y=200)
    assert match_ax_strict("Agree to everything", [text, button])[0] is button


def test_a_field_and_its_button_with_one_name_are_told_apart():
    field, button = item("AXTextField", "Look up", w=300), item("AXButton", "Look up", x=320, w=30)
    assert match_ax_strict("Look up", [field, button], True)[0] is field
    assert match_ax_strict("Look up", [field, button])[0] is field  # empty: it wants text first
    assert match_ax_strict("Look up", [{**field, "value": "ferns"}, button])[0] is button
    assert match_ax_strict("Look up", [button, {**button, "y": 300}]) is None  # two buttons: never guess


def test_a_page_the_task_needs_may_be_opened_but_wandering_stops():
    scope = build_scope("get directions to Plum Street")

    def why(n, unsaved=False):
        line = f'goto "https://site{n}.example"'
        return check_act_line(line, line, scope=scope, request=scope.request, unsaved=unsaved)

    assert not any(why(n) for n in range(3)) and not why(1)
    assert why(4)
    assert check_act_line('goto "https://site1.example"', 'goto "https://site1.example"', scope=scope, request=scope.request, unsaved=True)


def test_a_control_further_down_is_scrolled_to_and_found():
    a, state = session("open Ferns", LIST, OPENED)
    calls = []

    async def reveal(name):
        calls.append(name)
        return True

    async def find(desc, wait_s=1.5, strict=False, **kw):
        from skyhand.live.resolve import Found

        return Found(20, 20, desc, "ax", 1.0, 1.2, role="AXButton") if calls else None

    a.s.reveal, a.resolver.find = reveal, find
    assert asyncio.run(a.tool_act(['click @"Ferns"']))["ok"] and calls == ["Ferns"]


def test_waiting_is_never_shown_as_a_step():
    from skyhand.desktop.steps import TaskState

    t = TaskState("open Ferns", True)
    t.apply({"kind": "started", "live": True})
    t.apply({"kind": "action", "id": 1, "verb": "point", "text": 'click @"AXButton \'Ferns\'"'})
    t.apply({"kind": "action", "id": 2, "verb": "click", "text": "click 20 20"})
    for turn in (1, 2, 3):
        t.apply({"kind": "thinking", "turn": turn})
        assert t.d["phase"] == "Click \u201cFerns\u201d"


def test_the_page_comes_before_the_browsers_own_buttons():
    a, _ = session("read", [], [])
    els = [item("AXButton", "Reload", y=5), item("AXTextField", "Address and search bar", y=5, value="ferns.example"),
           {"role": "document", "title": "Ferns", "x": 0, "y": 40, "w": 800, "h": 600}, item("AXStaticText", "Up to 90 cm", y=90)]
    text = a._format_elements(els).splitlines()
    assert text[0].startswith("Address") and text.index("Up to 90 cm") < text.index("Reload")


def test_a_lost_connection_is_said_plainly_and_at_once(monkeypatch):
    from skyhand.config import Config
    from skyhand.desktop import live_engine as le

    async def offline():
        return False, "No internet connection."

    monkeypatch.setattr(le, "_why_lost", offline)

    async def go():
        a, _ = session("open Ferns", LIST, OPENED)
        e = le.LiveEngine(Config(), lambda ev: None)
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False), can_delegate=False,
                                       clock=types.SimpleNamespace(now=time.monotonic))

        async def ask(*a_, **k):
            a.lost = True

        a.ask, e.agent = ask, a
        e._connecting = asyncio.create_task(asyncio.sleep(0))
        t0 = time.monotonic()
        res = await e.run("look after the ferns on this page", {})
        assert time.monotonic() - t0 < 2
        assert res["status"] == "error" and "internet" in res["error"] and not res.get("fallback")

    asyncio.run(go())


def test_words_that_were_there_before_prove_nothing(monkeypatch):
    monkeypatch.setattr(ag, "EXPECT_WAIT_S", 0.05)
    a, _ = session("open Ferns", LIST, [*LIST, item("AXStaticText", "1 item selected", y=300)], Judge())
    r = asyncio.run(a.tool_act(['double @"Ferns"'], done="Opened Ferns", expect="Ferns"))
    assert "finished" not in r and a.outcome is None  # only selected, not opened


def test_button_and_link_names_are_not_error_messages():
    from skyhand.live.policy import page_problems

    assert page_problems(set(), {"AXButton 'Action required'", "AXLink 'Missing descriptions'"}) == []
    assert page_problems(set(), {"AXStaticText 'This field is required'"})


def test_closing_something_is_not_opening_it():
    shut = item("AXButton", "Chiudi indicazioni stradali")
    assert match_ax_strict("Indicazioni", [shut]) is None
    assert match_ax_strict("Chiudi indicazioni stradali", [shut])[0] is shut


@pytest.mark.parametrize("name, yes", [("Reject the use of cookies and other data for the purposes described", True),
                                       ("Rifiuta tutto", True), ("Accept the use of cookies and other data", False),
                                       ("Reject the proposal", False)])
def test_the_private_choice_of_a_cookie_banner_is_known_by_meaning(name, yes):
    assert bool(ag.COOKIE_DECLINE.match(name)) is yes


BAR = {"role": "AXTextField", "title": "Address and search bar", "x": 100, "y": 40, "w": 600, "h": 30, "enabled": True}
TAB_SEARCH = {"role": "AXButton", "title": "Tab search", "x": 5, "y": 5, "w": 24, "h": 24, "enabled": True}
PAGE = {"role": "document", "title": "Videos", "x": 0, "y": 80, "w": 1200, "h": 700, "enabled": True}


def test_the_browsers_own_button_is_meant_only_by_its_whole_name():
    assert match_ax_strict("Search", [BAR, TAB_SEARCH]) is None
    assert match_ax_strict("Tab search", [BAR, TAB_SEARCH])[0] is TAB_SEARCH
    toolbar = [{**TAB_SEARCH, "title": "Search mail"}]  # not a browser: as before
    assert match_ax_strict("Search", toolbar) is not None


def test_a_page_is_in_once_it_shows_something():
    from skyhand.live.click_guard import page_is_in

    assert not page_is_in([BAR, TAB_SEARCH]) and not page_is_in([BAR, TAB_SEARCH, PAGE])
    assert page_is_in([BAR, PAGE, item("AXButton", "Play", y=200), item("AXLink", "Home", y=300)])
    assert page_is_in([TAB_SEARCH])  # not a browser


def test_a_name_with_quotes_in_it_is_one_name():
    assert ag.inner_quotes('click @"Say \\"hi\\" now"') == ag.inner_quotes('click @"Say "hi" now"') == "click @\"Say 'hi' now\""
    assert ag.inner_quotes('type "a \\"b\\""') == 'type "a \\"b\\""'
    assert ag.inner_quotes('drag @"a" @"b"') == 'drag @"a" @"b"'


def test_fields_without_a_name_get_one():
    from skyhand.act.uia_win import Element, name_fields

    def e(role, name, x, y, w=100, h=20):
        return Element(role, name, "", x, y, w, h, True, True, False)

    els = [e("text", "From:", 10, 10, 40), e("textfield", "", 60, 10), e("text", "City", 10, 60, 40),
           e("combobox", "", 10, 84), e("textfield", "", 500, 400), e("textfield", "Named", 500, 500)]
    name_fields(els)
    assert [x.name for x in els if x.role != "text"] == ["From", "City", "unnamed field 1", "Named"]


def test_words_in_any_alphabet():
    from skyhand.live.resolve import words

    assert words("Schließen") == ["schließen"] and words("Найти") == ["найти"]


def test_a_long_name_without_its_end_is_the_one_that_begins_so():
    video = item("AXLink", "Calm Piano Music for Sleep 122 3 hours, 36 minutes", y=200)
    mix = item("AXLink", "Mix - Calm Piano Music for Sleep 122", y=300)
    tab = item("AXTab", "Calm Piano Music for Sleep 122 - Videos", y=5)
    assert match_ax_strict("Calm Piano Music for Sleep 122", [tab, video, mix])[0] is video
    twin = item("AXLink", "Calm Piano Music for Sleep 122 1 hour", y=400)
    from skyhand.live.click_guard import begins_with
    assert begins_with("Calm Piano Music for Sleep 122", [video, twin]) is None


def test_a_search_field_is_the_pages_not_the_address_bar():
    assert match_ax_strict("search field", [BAR, TAB_SEARCH]) is None
    assert match_ax_strict("address bar", [BAR, TAB_SEARCH])[0] is BAR


def test_a_page_that_never_answered_is_asked_again_until_it_is_read(monkeypatch):
    import sys

    if sys.platform != "win32":
        return
    from skyhand.act import uia_win as u

    asked, clock = [], [100.0]

    class User32:
        def EnumChildWindows(self, h, each, _):
            each(7, 0)

        def GetClassNameW(self, h, buf, n):
            buf.value = "Chrome_RenderWidgetHostHWND"

        def SendMessageTimeoutW(self, *a):
            asked.append(clock[0])

    r = u._Reader.__new__(u._Reader)
    r.user32 = User32()
    monkeypatch.setattr(u.time, "monotonic", lambda: clock[0])
    for clock[0] in (100.0, 100.1, 100.7):
        r._wake_web(1)
    assert sorted(set(asked)) == [100.0, 100.7]
    r._answered.add(1)  # its page has been read
    clock[0] = 200.0
    r._wake_web(1)
    assert 200.0 not in asked


def test_several_things_of_one_name_are_offered_to_choose_from():
    twins = [item("AXButton", "Search", y=100), item("AXButton", "Search", y=300)]
    a, host = session("click search", twins, twins, Judge())
    from skyhand.live.resolve import Resolver

    async def none(*_, **__):
        return None

    a.resolver.find = none
    a.resolver._found = types.MethodType(Resolver._found, a.resolver)
    r = asyncio.run(a.tool_act(['click @"Search"']))
    assert not r["ok"] and "2 things are called 'Search'" in r["error"] and "could not find" not in r["error"]
    ref = re.findall(r"@(t\d+)", r["error"])[1]
    assert abs(a.refs[ref].y - 300) < 60


def test_a_plan_of_thirteen_steps_is_allowed():
    a, _ = session("do it", LIST, LIST, Judge())
    assert "too many lines" not in str(asyncio.run(a.tool_act(["wait 1"] * 13)).get("error", ""))


def test_a_links_address_preview_is_not_its_page():
    assert ag.LINK_PREVIEW.match("AXStaticText 'https://example.com/a-story.html'")
    assert ag.LINK_PREVIEW.match("AXStaticText 'example.com/blog/…/story'")
    assert not ag.LINK_PREVIEW.match("AXStaticText 'Read https://example.com first'")
    a, _ = session("open the story", LIST, LIST, Judge())
    reads, preview = [], item("AXStaticText", "https://example.com/story", y=700)
    page = [item("AXStaticText", "The whole story", y=90)]

    async def read(fresh=False, recent=False):
        reads.append(1)
        return [*LIST, preview] if len(reads) < 5 else page

    a._read_elements, a.last_act_t = read, time.monotonic()
    said = asyncio.run(a._what_changed(a._snap_of(LIST)))
    assert "The whole story" in said


@pytest.mark.parametrize("request_, asks", [("open the top story", 0), ("open the cheapest story", 1)])
def test_choosing_by_place_needs_no_second_opinion_but_comparing_does(request_, asks):
    judge = Judge()
    a, _ = session(request_, LIST, [item("AXStaticText", "The whole story", y=90)], judge)
    asyncio.run(a.tool_act(['click @"Ferns"'], done="Opened it", expect="The whole story"))
    assert judge.asked == asks


def test_a_headline_with_pay_in_it_is_not_a_pay_button():
    a, _ = session("open the story", LIST, LIST, Judge())
    a.request, a._changes = "open the story", ["The screen changed a lot (a new page or view)."]
    a.acted = ['click @"Why you should pay less for music" -> ok']
    assert not a._seen_to_work(a.request, "")
    a._titles = frozenset({"Why you should pay less for music"})
    assert a._seen_to_work(a.request, "")
    a.acted.append('click @"Pay" -> ok')
    assert not a._seen_to_work(a.request, "")


def test_what_an_action_brought_up_counts_as_seen():
    a, _ = session("find the price", LIST, [*LIST, item("AXTab", "Cheapest from 44 euros", y=90)], Judge())
    asyncio.run(a.tool_act(['click @"Ferns"']))
    assert "44 euros" in a.seen_text


def test_what_was_seen_is_kept_in_page_order():
    """Sorted by letter, "8123" stood far from "listens on port" and right answers were turned down."""
    from skyhand.live.agent import LiveAgent

    a = LiveAgent.__new__(LiveAgent)
    els = [{"role": "AXStaticText", "title": t} for t in ("The server listens on port", "8123", "by default.", "A footer")]
    a._screen_cache = (0.0, els)
    got = a._as_read(a._snap_of(els))
    assert [g.split("'")[1] for g in got] == ["The server listens on port", "8123", "by default.", "A footer"]
    assert a._as_read({"AXStaticText 'gone'"}) == ["AXStaticText 'gone'"]


def test_a_file_that_arrives_shows_that_the_click_worked(tmp_path):
    import asyncio

    from skyhand.live.agent import LiveAgent

    a = LiveAgent.__new__(LiveAgent)
    (tmp_path / "old.csv").write_text("x")
    a._downloads_before, a._files_told = {str(tmp_path): {"old.csv"}}, set()
    assert asyncio.run(a._came_down()) == ""
    (tmp_path / "report.csv").write_text("x")
    assert asyncio.run(a._came_down()) == "Downloaded: report.csv."
    assert asyncio.run(a._came_down()) == ""  # said once
    (tmp_path / "big.crdownload").write_text("x")
    assert asyncio.run(a._came_down()) == "A download has started."
