"""Long requests: no model guesses at names, one look serves all checks, waits end when something comes."""
import asyncio
import re
import time
import types

import pytest

import skyhand.live.agent as ag
from skyhand.live.click_guard import match_ax_strict
from skyhand.live.resolve import Resolver

from test_live_finish import LIST, Judge, item, session


def test_a_click_on_a_readable_screen_asks_no_second_model():
    els = [item("AXButton", f"Item number {i}", y=30 * i) for i in range(12)]
    asked = []

    class Chooser:
        async def decide(self, *a, **k):
            asked.append(1)
            return []

    async def query(fresh=False, max_age=0.0):
        return els

    r = Resolver(query, None, lambda: None, chooser=Chooser(), still_give_up_s=0.02, ax_strict_wait_s=0.02)
    assert asyncio.run(r.find("trip type", wait_s=0.02, strict=True)) is None
    assert not asked


def test_a_field_is_found_the_way_the_screen_text_writes_it():
    field, other = item("AXComboBox", "From", value="Milan"), item("AXComboBox", "To", y=60, value="Rome")
    assert match_ax_strict("From: Milan", [field, other])[0] is field
    assert match_ax_strict("Rome", [field, other])[0] is other


def test_a_cell_and_the_button_in_it_count_once():
    cell = item("AXCell", "Friday, March 12, 2027, departure date.", x=10, y=100, w=60, h=60)
    button = item("AXButton", "Friday, March 12, 2027, departure date.", x=15, y=105, w=50, h=50)
    assert match_ax_strict("Friday, March 12, 2027", [cell, button])[0] in (cell, button)


def test_what_was_not_found_is_answered_with_what_is_there():
    a, _ = session("pick one way", [item("AXButton", "Round trip"), item("AXButton", "Done", y=60)], LIST, Judge())

    async def none(*_, **__):
        return None

    a.resolver.find = none
    r = asyncio.run(a.tool_act(['click @"Zebra"']))
    assert '"Round trip"' in r["error"] and '"Done"' in r["error"]


@pytest.mark.parametrize("appears, shown, least, most", [(0.2, "Results", 0.1, 1.0), (None, "Ready", 1.0, 2.0)])
def test_waiting_ends_when_something_new_is_there(appears, shown, least, most):
    a, _ = session("wait for it", LIST, LIST, Judge())
    t0 = time.monotonic()

    async def read(fresh=False, recent=False):
        come = appears is not None and time.monotonic() - t0 > appears
        return [*LIST, item("AXStaticText", shown, y=500)] if come else LIST

    a._read_elements = read
    r = asyncio.run(a.tool_act(["wait 3000"]))
    assert r["ok"] and least <= time.monotonic() - t0 <= most
    assert ("Results" in r["changed"]) == (appears is not None)
    assert not a.failures.counts if getattr(a, "failures", None) else True


def test_next_may_be_pressed_again_once_its_result_was_seen():
    yes = ['click @"Next"', 'click @"Next month"', 'click @"+"', 'click @"Load more"']
    no = ['click @"Add to cart"', 'click @"Send"', 'click @"Next steps for your order"', 'click @"Place order"']
    assert all(ag.STEPPER.match(l) for l in yes) and not any(ag.STEPPER.match(l) for l in no)


def test_a_list_read_before_the_last_input_is_never_reused():
    from skyhand.desktop.live import WindowsLiveHost

    h = WindowsLiveHost.__new__(WindowsLiveHost)
    frame = types.SimpleNamespace(display=object(), seq=1)
    h.ring = types.SimpleNamespace(newest=lambda: frame, last_changed_t=1)
    now = time.monotonic()
    h._elements, h._read_done_t, h._elements_fresh_s = (now - 0.1, 1, ["list"]), now, 0.9
    h._input_t = now - 1
    import sys

    if sys.platform != "win32":
        return
    assert asyncio.run(h.ax_query(fresh=True, max_age=5)) == ["list"]
    h._input_t = now  # an input since that list was begun: it must be read again
    h._pool = None
    h.ring.newest = lambda: None
    assert asyncio.run(h.ax_query(fresh=True, max_age=5)) is None


def test_a_step_is_repeated_until_its_goal_shows():
    assert ag.UNTIL.match('click @"Next" until @"March 12"').groups() == ('click @"Next"', "March 12")
    assert ag.inner_quotes('click @"Next" until @"March 12"') == 'click @"Next" until @"March 12"'
    month = [0]
    a, host = session("pick March 12", LIST, LIST, Judge())

    async def read(fresh=False, recent=False):
        names = ["January", "February", "March 12"]
        return [item("AXButton", "Next"), item("AXStaticText", names[min(month[0], 2)], y=90)]

    ran = []

    async def act(lines):
        ran.append(lines)
        month[0] += lines == ['click @"Next"']
        return {"ok": True, "done": [lines[0]], "changed": "The screen changed a lot (a new page or view)."}

    a._read_elements = read
    do = a._do_act
    a._do_act = act
    a._press_again = lambda step: act([step])
    r = asyncio.run(do(['click @"Date"', 'click @"Next" until @"March 12"', 'click @"March 12"']))
    assert r["ok"] and ran == [['click @"Date"'], ['click @"Next"'], ['click @"Next"'], ['click @"March 12"']]


def test_until_stops_when_it_can_go_no_further():
    a, _ = session("pick a month", LIST, LIST, Judge())

    async def act(lines):
        return {"ok": True, "done": lines, "changed": "Nothing on screen changed after these actions"}

    do, a._do_act = a._do_act, act
    r = asyncio.run(do(['click @"Next" until @"Never"']))
    assert not r["ok"] and "Never" in r["error"]


def test_a_field_is_found_by_name_when_its_value_has_changed():
    field = item("AXComboBox", "From", value="Lisbon")
    assert match_ax_strict("From: Milan", [field, item("AXComboBox", "To", y=60)])[0] is field


def test_the_same_call_again_while_it_runs_is_not_run_twice():
    a, _ = session("open Ferns", LIST, LIST, Judge())
    ran = []

    async def slow(lines):
        ran.append(lines)
        await asyncio.sleep(0.05)
        return {"ok": True, "done": lines}

    a._do_act = slow

    async def go():
        return await asyncio.gather(a.tool_act(['click @"Ferns"']), a.tool_act(['click @"Ferns"']), a.tool_act(['click @"Moss"']))

    one, two, three = asyncio.run(go())
    assert one["ok"] and not two["ok"] and three["ok"] and len(ran) == 2


def talk(script):
    """Feed tool calls to an agent as the model sends them; returns (what ran, what was sent back, agent)."""
    from skyhand.live.base import LiveEvent

    a, _ = session("open Ferns", LIST, LIST, Judge())
    sent, ran = [], []

    class Backend:
        name = "test"

        async def send_tool_result(self, *one):
            sent.append([one])

        async def send_tool_results(self, many):
            sent.append(many)

    async def act(lines=(), done="", expect=""):
        ran.append(lines[0])
        await asyncio.sleep(0.3)
        return {"ok": True, "done": lines}

    async def go():
        a.backend, a.tool_act, a.may_act = Backend(), act, True
        a._calls, a._held, a.tasks = set(), [], set()
        for i, (pause, kind, line) in enumerate(script):
            await asyncio.sleep(pause)
            ev = LiveEvent("tool_call", call_id=str(i), name="act", args={"lines": [line]}) if kind == "call" \
                else LiveEvent("transcript_in", text=line, final=False)
            await a._on_event(ev)
        await asyncio.gather(*a._calls)
    asyncio.run(go())
    return ran, sent, a


def test_a_step_sent_before_the_last_result_is_not_carried_out_and_one_answer_goes_back():
    ran, sent, a = talk([(0, "call", "one"), (0.2, "call", "two")])
    assert ran == ["one"]
    assert len(sent) == 1 and len(sent[0]) == 2  # one message, so one turn of the model
    assert a._owed_t > 0  # and its answer is awaited before any nudge


def test_calls_of_one_message_both_run_and_so_does_one_after_the_user_spoke():
    assert talk([(0, "call", "one"), (0, "call", "two")])[0] == ["one", "two"]
    assert talk([(0, "call", "one"), (0.1, "said", "no, the other"), (0.1, "call", "two")])[0] == ["one", "two"]


def test_the_one_control_whose_name_holds_the_words_asked_for():
    day = item("AXButton", "Friday, March 12, 2027", x=200, y=100)
    others = [item("AXButton", "Friday, March 19, 2027", x=200, y=140), item("AXTextField", "Departure", x=10, y=20)]
    assert match_ax_strict("March 12", [day, *others])[0] is day
    assert match_ax_strict("Friday, March 12, 2027, departure date.", [day, *others])[0] is day
    assert match_ax_strict("March 12", [day, item("AXButton", "March 12 and 13", x=10, y=300)]) is None


def test_typing_goes_to_the_field_that_has_the_keyboard():
    field = item("AXTextField", "Where to?", focused=True)
    a, _ = session("write London there", [field], [item("AXTextField", "Where to?", value="London", focused=True)], Judge())
    from skyhand.live.resolve import Resolver

    a.resolver._found = types.MethodType(Resolver._found, a.resolver)
    a._focus_field = None
    r = asyncio.run(a.tool_act(['type "London"']))
    assert r["ok"], r


def test_until_looks_for_the_words_anywhere_in_the_page():
    days = [item("AXButton", "Monday, March 1, 2027", y=200), item("AXButton", "Tuesday, March 2, 2027", y=200, x=90)]
    assert ag.shows_words("March", days) and ag.shows_words("March 2", days) and not ag.shows_words("April", days)
    bar = {"role": "AXTextField", "title": "Address and search bar", "x": 9, "y": 40, "w": 600, "h": 30}
    page = {"role": "document", "title": "March sale", "x": 0, "y": 80, "w": 1200, "h": 700}
    assert not ag.shows_words("March", [bar, page, item("AXTab", "March sale", y=5), item("AXButton", "March deals", y=50)])


def test_a_key_without_the_word_press_is_still_a_key():
    assert ag.inner_quotes("ctrl+a") == "press ctrl+a" and ag.inner_quotes("enter") == "press enter"
    assert ag.inner_quotes('type "enter"') == 'type "enter"' and ag.inner_quotes("press tab") == "press tab"


def test_a_drag_counts_only_when_the_thing_has_moved(monkeypatch):
    monkeypatch.setattr(ag, "DRAG_WAIT_S", 0.1)
    file, box = item("AXCell", "budget", x=100, y=100), (100, 100, 80, 20)
    a, _ = session("move budget", [file], [file], Judge())
    a._dragged = ("budget", types.SimpleNamespace(box=box, x=110, y=110, role="AXCell"))
    a._before_drag = [file]
    els = [[file]]

    async def read(fresh=False, recent=False):
        return els[0]

    a._read_elements = read
    assert asyncio.run(a._drag_took()) is False
    els[0] = [item("AXCell", "notes", x=100, y=100)]
    assert asyncio.run(a._drag_took()) is True
    els[0] = [file, item("AXStaticText", "budget", x=700, y=100)]  # only its name in a side panel
    assert asyncio.run(a._drag_took()) is False
    els[0] = [file, item("AXCell", "budget", x=700, y=100)]  # copied to another window
    assert asyncio.run(a._drag_took()) is True


def test_page_text_is_tidied():
    from skyhand.act.uia_win import tidy_text

    assert tidy_text("\ufffc\nTagus\n\n  Length\xa01,007 km \r\n\ufffc") == "Tagus\nLength 1,007 km"


def test_a_button_called_something_else_than_it_shows():
    real = item("AXButton", "Reject the use of cookies for the purposes described")
    a, _ = session("open Ferns", [real], [], Judge())

    async def reveal(name):
        return real["title"] if name == "Reject all" else ""

    a.s.reveal = reveal
    line, why = asyncio.run(a._resolve_line('click @"Reject all"'))
    assert line and not why


def test_words_of_the_request_do_not_turn_every_button_into_a_message_field():
    from skyhand.live.click_guard import validate_resolved_click

    new = item("AXButton", "New")
    at = types.SimpleNamespace(x=new["x"] + 2, y=new["y"] + 2, via="ax", label="New", role="AXButton", score=1.0, box=None)
    assert not validate_resolved_click("New", at, [new], "write a message: make two folders and send the message")


def test_a_file_manager_is_not_a_page_that_is_still_opening():
    from skyhand.live.click_guard import page_is_in

    bar = {"role": "AXTextField", "title": "Address bar", "x": 100, "y": 40, "w": 600, "h": 30}
    assert page_is_in([bar, *(item("AXCell", f"file {n}", y=200 + 20 * n) for n in range(9))])
    assert not page_is_in([bar, item("AXButton", "Reload", y=40)])


def test_the_same_refused_step_over_and_over_ends_the_task():
    from skyhand.live import policy

    a, _ = session("open Nothing", LIST, LIST, Judge())
    a.authorize = lambda on: setattr(a, "may_act", on)
    a.may_act, n = True, 0

    async def go():
        nonlocal n
        while a.may_act and n < 40:
            n += 1
            last = await a.tool_act(['click @"Nothing"'])
        return last
    last = asyncio.run(go())
    assert n <= policy.FAILURES_TO_STOP + 4 and "No more tools" in last["error"]


def test_what_a_price_includes_is_not_an_error():
    from skyhand.live.policy import PAGE_PROBLEM

    assert not PAGE_PROBLEM.search("Prices include required taxes + fees for 1 adult.")
    for said in ("This field is required", "Email required", "Required field", "Required: name"):
        assert PAGE_PROBLEM.search(said) and ag.FAILURE.search(said), said


def test_between_requests_the_screen_is_watched_slowly_and_at_once_again_when_needed():
    from skyhand.capture.capturer import BOOST_FPS, REST_FPS, Capturer

    c = Capturer(None, None, None, fps=10.0)
    assert c.pace() == 10.0
    c.rest(True)
    assert c.pace() == REST_FPS
    c.boost(5)  # words are heard
    assert c.pace() == BOOST_FPS and c._wake.is_set()
    c._boost_until = 0.0
    c._wake.clear()
    c.rest(False)  # a request
    assert c.pace() == 10.0 and c._wake.is_set()
