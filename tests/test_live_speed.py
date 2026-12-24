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


def test_drags_to_one_place_are_made_together():
    lines = ['drag @"a" @"Box"', 'drag @"b" @"Box"', 'drag @"c" @"Bag"', 'press enter', 'drag @"d" @"Bag"']
    assert ag.together(lines) == ['drag @"a" @"b" @"Box"', 'drag @"c" @"Bag"', 'press enter', 'drag @"d" @"Bag"']


def test_lines_written_a_little_differently():
    assert ag.inner_quotes("press alt+left arrow") == "press alt+left" and ag.inner_quotes("press arrow down") == "press down"
    assert ag.inner_quotes('click @"Reload" near the "Oops" message') == 'click @"Reload near Oops message"'
    assert ag.inner_quotes('click @"Reload"') == 'click @"Reload"'


def test_the_option_not_the_same_word_on_every_row():
    from skyhand.live.click_guard import match_ax_strict as match

    rows = [item("AXStaticText", "Vegan", y=100 * n, x=300) for n in (1, 2, 3)]
    option = item("AXRadioButton", "Vegan only", x=20, y=20)
    assert match("Vegan", [*rows, option])[0] is option
    assert match("Vegan", rows) is None


def test_several_things_are_selected_then_moved_in_one_go(monkeypatch):
    names = {"a": 100, "b": 140, "Box": 300}
    a, _ = session("move a and b into Box", [], [], Judge())
    sent = []

    async def live_act(lines):
        sent.extend(lines)
        return [f"{l} (ok)" for l in lines]

    async def find(desc, wait_s=0, strict=False, **kw):
        return types.SimpleNamespace(box=(10, names[desc], 80, 20), x=50, y=names[desc] + 10, role="AXCell", label=desc)

    async def nothing(*a, **k):
        return None

    a.s.live_act, a.resolver.find, a._land = live_act, find, nothing
    line, why = asyncio.run(a._resolve_drag('drag @"a" @"b" @"Box"'))
    key = "ctrl" if ag.IS_WINDOWS else "cmd"
    assert not why and line == "drag 50 110 50 310"
    assert sent == ["click 50 110", f"hold {key}", "click 50 150", f"release {key}"]


def test_a_menu_is_not_a_place_to_type():
    menu = [item("AXMenuItem", "System", y=1), item("AXButton", "New", y=5), item("AXMenuItem", "Folder", y=40), item("AXMenuItem", "Shortcut", y=60)]
    a, _ = session("make a folder called Box", menu, menu, Judge())
    assert asyncio.run(a._menu_instead_of_a_field({"AXMenuItem 'System'"})) == '"Folder", "Shortcut"'
    field, _ = session("make a folder called Box", [*menu, item("AXTextField", "Name", y=90, focused=True)], menu, Judge())
    assert asyncio.run(field._menu_instead_of_a_field({"AXMenuItem 'System'"})) == ""


def test_only_the_key_for_selecting_may_be_held_and_once():
    from skyhand.desktop.live import WindowsLiveHost

    host = types.SimpleNamespace(agent=types.SimpleNamespace(pressable={"hold ctrl", "hold shift"}))
    ask = lambda raw: asyncio.run(WindowsLiveHost._confirm(host, types.SimpleNamespace(verb="hold", raw=raw), None))  # noqa: E731
    assert ask("hold ctrl") and not ask("hold ctrl") and not ask("hold shift")


def test_a_dead_line_is_renewed_and_the_request_goes_on():
    from skyhand.live.agent import MAX_RESUMES

    a, _ = session("open Ferns", LIST, LIST, Judge())
    kept, texts = [], []

    class Backend:
        name = "test"

        async def renew(self, keep):
            kept.append(keep)

        async def send_text(self, text):
            texts.append(text)

    async def idle():
        await asyncio.sleep(60)

    async def go():
        a.backend, a.may_act, a.closed, a.acted = Backend(), True, False, ['click @"Ferns" -> click 5 5 (ok)']
        a._events = a._frames = idle
        a.loops = [asyncio.create_task(idle()) for _ in range(4)]
        for _ in range(MAX_RESUMES):
            a.lost = True
            assert await a.resume() and not a.lost and a.driving
        assert not await a.resume()  # enough
        for t in a.loops:
            t.cancel()
    asyncio.run(go())
    assert kept == [True, False, False] and "open Ferns" in texts[0] and "Everything done so far" in texts[1]


def test_the_result_names_the_page_that_opened():
    many = {f"AXLink 'Link {n}'" for n in range(20)}
    said = ag.LiveAgent._describe_change(set(), many | {"document 'Ferns - Garden Wiki' = 'https://garden.example/ferns'"})
    assert "Ferns - Garden Wiki" in said and "garden.example" not in said
    assert "changed a lot" in ag.LiveAgent._describe_change(set(), many)


def test_a_connection_that_hangs_is_tried_again(monkeypatch):
    from skyhand.live import gemini

    tries = []

    class Session:
        def __init__(self, **kw):
            pass

        async def connect(self):
            tries.append(self)
            if len(tries) < 3:
                await asyncio.sleep(5)

        async def close(self):
            closed.append(self)

    closed = []
    monkeypatch.setattr(gemini, "GeminiLiveSession", Session)
    monkeypatch.setattr(gemini, "CONNECT_AT_S", (0.0, 0.02, 0.04, 9.0))

    async def run():
        b = gemini.GeminiLiveBackend("m", api_key="k")
        await b.connect("", [])
        await asyncio.sleep(0.02)
        return b

    b = asyncio.run(run())
    assert len(tries) == 3 and b.session is tries[2]  # the first that is ready, and no more are started
    assert closed == tries[:2]  # the others don't stay open


def test_a_slow_connection_still_wins_and_a_dead_one_ends(monkeypatch):
    import pytest

    from skyhand.live import gemini

    class Session:
        def __init__(self, **kw):
            made.append(self)
            self.n = len(made)

        async def connect(self):
            await asyncio.sleep(0.06 if self.n == 1 and slow else 9)

        async def close(self):
            pass

    monkeypatch.setattr(gemini, "GeminiLiveSession", Session)
    monkeypatch.setattr(gemini, "CONNECT_AT_S", (0.0, 0.02))
    monkeypatch.setattr(gemini, "CONNECT_LIMIT_S", 0.2)
    made, slow = [], True
    b = gemini.GeminiLiveBackend("m", api_key="k")
    asyncio.run(b.connect("", []))
    assert b.session is made[0] and len(made) == 2
    made, slow = [], False
    with pytest.raises(TimeoutError):
        asyncio.run(gemini.GeminiLiveBackend("m", api_key="k").connect("", []))


def test_bare_names_in_a_drag_are_things_to_move_too():
    assert ag.inner_quotes('drag @"a one" "b" @"Box"') == 'drag @"a one" @"b" @"Box"'


def test_after_another_line_the_very_name_is_waited_for():
    import time as _t

    from skyhand.live.resolve import Resolver

    t0, filler = _t.perf_counter(), [item("AXButton", f"Tool {n}", y=200 + n * 20) for n in range(12)]
    like = [*filler, item("AXCell", "New folder", y=90)]

    async def ax(*a, **k):
        return [*like, item("AXMenuItem", "Folder", y=40)] if _t.perf_counter() - t0 > 0.15 else like

    r = Resolver(ax, None, lambda: None)
    r.still_s = 0.5
    f = asyncio.run(r.find("Folder", wait_s=1.0, strict=True))
    assert f is not None and f.role == "AXMenuItem"


def test_a_selecting_click_is_let_through_only_because_ctrl_is_held():
    from skyhand.desktop.live import WindowsLiveHost
    from skyhand.safety.gate import Verdict

    def ask(reason, lines):
        host = types.SimpleNamespace(agent=types.SimpleNamespace(pressable=set(lines)))
        cmd = types.SimpleNamespace(verb="click", raw="click 5 5")
        return asyncio.run(WindowsLiveHost._confirm(host, cmd, Verdict("confirm", reason)))

    assert ask("held input: control", ["click 5 5"])
    assert not ask("risk 0.9", ["click 5 5"]) and not ask("held input: control", [])


def test_cookies_are_declined_where_that_is_offered():
    notice = [item("AXStaticText", "We use cookies and data", y=10), item("AXButton", "Accept all", y=90)]
    both = [*notice, item("AXButton", "Reject all", y=40)]
    for els, y in ((both, 40), (notice, 20)):  # (20: where this stand-in finds "Accept all")
        a, _ = session("find a flight", els, els, Judge())
        line, err = asyncio.run(a._resolve_line('click @"Accept all"'))
        assert err is None and y <= int(line.split()[-1]) <= y + 30, (line, err)
    assert not ag.COOKIE_ACCEPT.match("Accept invitation") and not ag.COOKIE_ACCEPT.match("Allow access")


def test_the_same_address_is_not_opened_over_and_over():
    a, _ = session("find a flight", LIST, LIST, Judge())
    a._opened = {}
    said = []
    for _ in range(ag.MAX_STARTS_OVER + 1):
        a._last_batch = None
        said.append(asyncio.run(a._act(['goto "https://shop.example/"'])))
    assert "already" in str(said[-1].get("error")) and "opened this address" not in str(said[:2])


def test_several_pages_are_read_in_one_go():
    a, _ = session("which of these is the odd one?", LIST, LIST, Judge())
    texts = iter(["first page", "second page"])

    async def here(was):
        return next(texts)

    a._read_here = here
    res = asyncio.run(a._act(["read", "wait 1", "read"]))
    assert res["read"] == ["first page", "second page"] and res["ok"]


def test_a_page_with_a_single_text_is_in():
    from skyhand.live.click_guard import page_is_in

    bar = {"role": "AXTextField", "title": "Address and search bar", "x": 100, "y": 40, "w": 600, "h": 30}
    page = {"role": "document", "title": "", "x": 0, "y": 80, "w": 1200, "h": 600}
    assert page_is_in([bar, page, item("AXStaticText", "Minutes of the meeting held on Monday", y=120)])
    assert not page_is_in([bar, page, item("AXStaticText", "Loading", y=120)])


def test_a_site_that_stumbled_is_reloaded_not_filled_in_again():
    a, _ = session("find a flight", LIST, LIST, Judge())
    a._stumbles = {}
    say = lambda t: a._site_stumbled(t, "https://x.example/")  # noqa: E731
    assert "f5" in say("Results\nOops, something went wrong.") and not say("All good")
    again = say("Something went wrong")
    assert "Go back once" in again and "Don't start the whole task over" in again  # then the request, from where it was made
    assert "Stop: tell the user" in say("Something went wrong")  # then it says so, rather than going round
    assert a._site_stumbled("ok", "https://other.example/") == ""


def test_a_failure_page_is_noticed_even_when_the_result_had_no_screen_text():
    from skyhand.live.policy import site_of

    assert site_of("AXTextField 'Address and search bar' = 'google.com/travel/flights?x=1'") == "google.com"
    assert site_of("AXTextField 'Address' = 'https://www.example.org/a'") == "www.example.org"


def test_the_date_is_told():
    import datetime

    assert str(datetime.date.today().year) in ag.today()


def test_a_question_about_a_purchase_is_not_a_purchase():
    assert not ag.has_consequence("one purchase was paid twice. which one, and how much was it?")
    assert not ag.has_consequence("what does this order cost?")
    assert ag.has_consequence("find the cheapest one and buy it, then tell me the price") and ag.has_consequence("Order it. How long does it take?")
    assert ag.has_consequence("send the mail") and ag.has_consequence("pay this bill")


def test_a_field_that_moved_and_rewrote_the_words_took_them():
    old = [item("AXTextField", "Date", y=400)]
    new = [item("AXTextField", "Date", y=100, value="Fri, Mar 12")]
    found = types.SimpleNamespace(label="AXTextField 'Date'", x=10, y=405)
    a, _ = session("find a flight", new, new, Judge())
    took, _ = asyncio.run(a._typed_took(found, "03/12/2027", ag.LiveAgent._snap_of(old), None))
    assert took and "Fri, Mar 12" in a._rewrote
    b, _ = session("find a flight", new, new, Judge())
    took, _ = asyncio.run(b._typed_took(found, "03/12/2027", ag.LiveAgent._snap_of(new), None))
    assert not took  # it held that before


def _grid():
    from skyhand.act.uia_win import Element

    def e(name, x, y, role="dataitem"):
        return Element(role, name, "", x, y, 100, 20, True, True, False)

    heads = [e(c, 40 + 100 * i, 0) for i, c in enumerate("ABC")]
    rows = [Element("dataitem", str(n), "", 0, 20 * n, 40, 20, True, True, False) for n in (1, 2, 3)]
    inside = [e("", 40 + 100 * i, 20 * n) for n in (1, 2, 3) for i in range(3)]
    inside[4].name = "Ferns"
    return heads + rows + inside, inside


def test_cells_of_a_spreadsheet_have_their_usual_names():
    from skyhand.act.uia_win import column_after, name_cells

    els, inside = _grid()
    name_cells(els)
    assert [c.name for c in inside] == ["A1", "B1", "C1", "A2", "B2", "C2", "A3", "B3", "C3"]
    assert inside[4].value == "Ferns" and els[0].name == "A" and els[3].name == "1"
    assert (column_after("A", 2), column_after("Z", 1), column_after("AZ", 1)) == ("C", "AA", "BA")


def test_a_table_is_typed_in_one_step_and_checked():
    cells = {f"{c}{r}": {"role": "AXCell", "title": f"{c}{r}", "value": "", "x": 100 * i, "y": 20 * r, "w": 100, "h": 20}
             for r in (1, 2) for i, c in enumerate("AB")}
    a, _ = session("put this in the sheet", list(cells.values()), list(cells.values()), Judge())
    typed = []

    async def act(lines):
        typed.append(lines)
        row = len(typed)
        for k, l in zip("AB", [l for l in lines if l.startswith("type")]):
            cells[f"{k}{row}"]["value"] = "6" if l[6:-1] == "=2*3" else l[6:-1]
        return ["ok"] * len(lines)

    a.s.live_act = act
    status, err = asyncio.run(a._fill('fill @"A1" name | amount\\nFerns | =2*3'))
    assert "2 rows (ok)" in status and not err and "B2 = 6" in status
    assert typed[0] == ["click 50 30", "press f2", 'type "name"', "press tab", "press f2", 'type "amount"', "press enter"]
    assert asyncio.run(a._fill('fill @"K1" x'))[1].startswith("there is no cell K1")


def test_a_window_is_not_closed_unasked():
    from skyhand.live.click_guard import closes_the_window

    caption = [item("AXButton", "Minimise", y=0), item("AXButton", "Close", y=0)]
    inside = item("AXButton", "Close", y=300)
    assert closes_the_window(caption[1], [*caption, inside]) and not closes_the_window(inside, [*caption, inside])


def test_a_tab_is_found_although_the_browser_added_to_its_name():
    from skyhand.live.click_guard import tab_called

    tabs = [item("AXTab", "Budget - Memory usage - 87.3 MB"), item("AXTab", "Garden Wiki")]
    assert tab_called("Budget", tabs) is tabs[0] and tab_called("Wiki", tabs) is None
    other = {**item("AXTab", "Budget 2025"), "x": 900}
    assert tab_called("Budget", [*tabs, other]) is None


def test_figures_that_were_never_read_are_not_put_in_a_table():
    a, _ = session("put the towns in the sheet", LIST, LIST, Judge())
    a.seen_text, a._unread = "Oakham 12,500", []
    line = 'fill @"A1" Oakham | 12500\\nElmley | 98700'
    _, why = asyncio.run(a._fill(line))
    assert "98700" in why and "12500" not in why and "nothing was typed" in why
    assert "98700" in str(a._unread)  # and finish will say so if it is typed all the same
    a.s.live_act = lambda lines: asyncio.sleep(0, ["ok"] * len(lines))
    cell = {"role": "AXCell", "title": "A1", "value": "Oakham", "x": 0, "y": 0, "w": 50, "h": 20}
    a._read_elements = lambda **_: asyncio.sleep(0, [cell])
    asyncio.run(a._fill('fill @"A1" Oakham | 12500'))
    assert not a._unread  # put right


def test_sorted_is_checked_where_it_can_be():
    cell = lambda n, v: {"role": "AXCell", "title": n, "value": v}  # noqa: E731
    mixed = [cell("B1", "Size"), cell("B2", "5"), cell("B3", "9"), cell("B4", "7")]
    assert ag.unsorted(mixed) and not ag.unsorted(mixed[:3]) and not ag.unsorted([])
    assert not ag.unsorted([*mixed, cell("C2", "1.5"), cell("C3", "20"), cell("C4", "1,000")])


def test_a_page_frame_without_content_has_not_answered():
    from skyhand.act.uia_win import Element, page_has_content

    page = Element("document", "Page", "", 0, 100, 800, 600, True, False, False)
    tab = Element("tabitem", "Page", "", 0, 0, 80, 20, True, True, False)
    text = Element("text", "Hello", "", 10, 200, 80, 20, True, False, False)
    assert not page_has_content([tab, page]) and page_has_content([tab, page, text]) and not page_has_content([tab])


def test_a_filled_table_is_sorted_with_its_formulas():
    els = [{"role": "AXCell", "title": k, "value": v} for k, v in
           {"A1": "Town", "B1": "Size", "C1": "Twice", "A2": "Oakham", "B2": "5", "C2": "10", "A3": "Elmley", "B3": "9", "C3": "18"}.items()]
    a, _ = session("sort the towns by size", els, els, Judge())
    a._filled = {"A1": "Town", "B1": "Size", "C1": "Twice", "A2": "Oakham", "B2": "5", "C2": "=B2*2", "A3": "Elmley", "B3": "9", "C3": "=B3*2"}
    lines = []

    async def fill(line):
        lines.append(line)
        return "fill: 2 rows (ok)", ""

    a._fill = fill
    assert "still not in order" not in asyncio.run(a._sort('sort @"C1" ascending'))[1]  # 10, 18: in order already
    lines.clear()
    values = dict(zip(("C2", "C3"), ("18", "10")))

    async def fill_and_show(line):
        for e in els:
            e["value"] = values.get(e["title"], e["value"])
        return await fill(line)

    a._fill = fill_and_show
    status, err = asyncio.run(a._sort('sort @"C1" descending'))
    assert lines == ['fill @"A2" Elmley | 9 | =B2*2\nOakham | 5 | =B3*2'] and not err and "sorted by C" in status
    a._filled = {}
    assert "its Data menu" in asyncio.run(a._sort('sort @"C1"'))[1]


def test_a_page_that_stays_blank_is_woken(monkeypatch):
    bar = {"role": "AXTextField", "title": "Address and search bar", "value": "a.example", "x": 100, "y": 40, "w": 600, "h": 30}
    page = {"role": "document", "title": "", "x": 0, "y": 80, "w": 1200, "h": 600}
    monkeypatch.setattr(ag, "NUDGE_AFTER_S", 0.05)
    monkeypatch.setattr(ag, "OPENING_WAIT_S", 0.5)
    a, _ = session("read this", [bar], [bar], Judge())
    a._nudged, shown, woken = {}, [bar], []

    async def els(**_):
        return list(shown)

    async def nudge(times):
        woken.append(1)
        shown.extend([page, item("AXButton", "Play", y=200), item("AXLink", "Home", y=300)])

    a._read_elements, a.s.nudge_page = els, nudge
    assert any("Play" in l for l in asyncio.run(a._page_in())) and woken == [1]
    shown[:] = [bar]
    a.s.nudge_page = lambda times: asyncio.sleep(0, woken.append(1))
    asyncio.run(a._page_in())
    asyncio.run(a._page_in())
    assert 2 <= len(woken) <= ag.NUDGES  # again, but not for ever


def test_an_answer_that_was_only_said_is_checked_at_once():
    a, _ = session("how many seats are left?", [item("AXStaticText", "Seats left: 34")], [], Judge())
    a.acted, a._filled, a._unread, a.seen_text = ['click @"Seats" -> ok'], {}, [], "Seats left: 34"
    stopped = []
    a.stop_driving = stopped.append
    a.agent_text = "I'll look at the 34 rows next."
    assert not asyncio.run(a._spoken_answer())
    a.agent_text = "There are 99 seats left."  # seen nowhere
    assert not asyncio.run(a._spoken_answer()) and a.outcome["status"] == "not_done" and not stopped  # (its reason goes with the next word)
    a.agent_text = "There are 34 seats left."
    assert asyncio.run(a._spoken_answer()) and stopped


def test_a_page_is_given_once_part_by_part():
    a, _ = session("which is the largest?", LIST, LIST, Judge())
    a._given = {}
    text = "".join(f"row {n}\n1\n" for n in range(20))
    first = a._next_part(text, "a.example", 60)
    assert first.startswith("row 0\n1\nrow 1\n1\n") and "read gives the next part" in first
    got = first.split("(there")[0]
    while len(got) < len(text):
        got += a._next_part(text, "a.example", 60).split("before)\n")[1].split("(there")[0]
    assert got == text and a._next_part(text, "a.example", 60) == ag.ALL_GIVEN
    assert a._next_part("another page", "a.example", 60) == "another page"


def test_files_that_were_not_moved_are_not_sorted():
    assert ag.ASKS_TO_FILE.search("sort the files into two folders by type") and not ag.ASKS_TO_FILE.search("open the folder")
    assert ag.MOVED.match('drag @"a" @"b" (ok)') and not ag.MOVED.match('click @"New" -> ok')


def test_a_window_is_not_closed_by_ref_either():
    els = [item("AXButton", "Minimise", y=0), item("AXButton", "Close", y=0)]
    els[0]["x"] = 400
    a, _ = session("find a flight", els, els, Judge())
    a.refs["t4"] = types.SimpleNamespace(x=els[1]["x"] + 2, y=2, label="AXButton 'Close'", role="AXButton")
    line, err = asyncio.run(a._resolve_line("click @t4"))
    assert line is None and "close the window" in err


def test_coming_back_to_a_page_gives_its_text_again():
    a, _ = session("which is the largest?", LIST, LIST, Judge())
    a._given = {}
    assert a._next_part("one", "a.example", 60) == "one" and a._next_part("one", "a.example", 60) == ag.ALL_GIVEN
    a._next_part("two", "b.example", 60)
    assert a._next_part("one", "a.example", 60) == "one"


def test_the_tab_the_user_needs_is_kept():
    bar = {"role": "AXTextField", "title": "Address and search bar", "value": "sheet.example/a", "x": 100, "y": 40, "w": 600, "h": 30}
    a, _ = session("put this in the sheet in the other tab", [bar], [bar], Judge())
    a._mine, pressed = set(), []
    act = a.s.live_act

    async def live_act(lines):
        pressed.extend(lines)
        return await act(lines)

    a.s.live_act = live_act
    a.s.open_url = lambda url: asyncio.sleep(0, pressed.append(url))
    asyncio.run(a._act(['goto "https://other.example/"']))
    assert pressed[0] == "press ctrl+t" and pressed[-1] == "https://other.example/"
    assert ag._site("AXTextField 'Address' = 'https://a.example/x/y'") == "a.example"
    b, _ = session("look up the river", [bar], [bar], Judge())
    b._mine, opened = set(), []
    b.s.open_url = lambda url: asyncio.sleep(0, opened.append(url))
    asyncio.run(b._act(['goto "https://other.example/"']))
    assert opened == ["https://other.example/"]


def test_a_step_on_the_way_is_no_failed_finish():
    a, _ = session("sort the files into folders", LIST, LIST, Judge())
    a.finish_rejections = 0
    res = asyncio.run(a.tool_act(['click @"Ferns"'], done="Opened the list."))
    assert a.finish_rejections == 0 and ("Go on" in str(res.get("next")) or res.get("finished"))



def test_what_the_user_has_in_a_sheet_is_not_lost():
    cell = {"role": "AXCell", "title": "A1", "value": "My budget", "x": 100, "y": 100, "w": 80, "h": 20}
    a, _ = session("put the towns in the sheet", [cell], [cell], Judge())
    a._filled, a._unread = {}, []
    assert "already hold" in asyncio.run(a._fill('fill @"A1" Oakham'))[1]
    b, _ = session("put the towns in the sheet", [cell], [cell], Judge())
    res = asyncio.run(b._act(["press ctrl+a", "press delete"]))
    assert not res["ok"] and "Nothing was deleted" in res["error"]
    c, _ = session("clear this sheet", [cell], [cell], Judge())
    assert "Nothing was deleted" not in str(asyncio.run(c._act(["press ctrl+a", "press delete"])))


def test_an_app_is_not_opened_when_the_work_is_in_a_tab():
    assert ag.opens_elsewhere('launch "Paint"', "draw a tree in the other tab")
    assert not ag.opens_elsewhere('launch "Paint"', "draw a tree") and not ag.opens_elsewhere('launch "Paint"', "copy the picture from this page into Paint")
    assert not ag.opens_elsewhere('click @"Paint"', "draw a tree in the other tab")


def test_a_word_on_the_way_is_no_claim_to_be_done():
    assert ag.UNDER_WAY.search("I'm opening the list") and ag.UNDER_WAY.search("I'll read it next")
    assert not ag.UNDER_WAY.search("The folder was made") and not ag.UNDER_WAY.search("I'm done") and not ag.UNDER_WAY.search("I've moved the files")


def test_formulas_are_about_their_own_row():
    rows = [["Town", "Size", "Twice"], ["Oakham", "5", "=B2*2"], ["Elmley", "9", "=B4*2"]]  # a row was left out
    assert [r[2] for r in ag.own_rows(rows, 1)] == ["Twice", "=B2*2", "=B3*2"]
    running = [["1", "=A1"], ["2", "=B1+A2"], ["3", "=B2+A3"]]
    assert ag.own_rows(running, 1) == running
    same = [["1", "=A1/B9"], ["2", "=A2/B9"]]
    assert ag.own_rows(same, 1) == same


def test_words_are_found_in_a_page_across_lines():
    text = "Head\n1\nOakham\n12,500\n2\nElmley\n"
    assert ag.text_around(text, "1 Oakham", 0, 12).startswith("1\nOakham") and not ag.text_around(text, "Norton")


def test_a_column_with_gaps_is_not_sorted():
    els = [{"role": "AXCell", "title": k, "value": v} for k, v in {"A1": "Size", "A2": "5", "A3": "NaN", "A4": "7"}.items()]
    a, _ = session("sort it", els, els, Judge())
    a._filled = {"A1": "Size", "A2": "5", "A3": "=B9", "A4": "7"}
    status, err = asyncio.run(a._sort('sort @"A1"'))
    assert not status and "A3" in err


def test_a_note_takes_down_only_what_the_page_says():
    from skyhand.live import notes

    page = "Oakham\n12,500 (4,800)\nElmley\n9,100"

    class Model:
        async def stream(self, messages, **_):
            assert "Oakham" in messages[0].content
            yield "Town | People\nOakham | 12,500\n"
            yield "Norton | 77,000\nElmley | 9100"

    text, bad = asyncio.run(notes.take(Model(), "people of each town", page))
    assert text == "Town | People\nOakham | 12,500\nElmley | 9100" and bad == ["Norton | 77,000"]

    a, _ = session("put the towns in the sheet", LIST, LIST, Judge())
    a._notes, a.seen_text = [], ""
    a.s.read_below = lambda n: asyncio.sleep(0, page)
    a.decider = types.SimpleNamespace(provider=Model())
    res = asyncio.run(a._act(['note "people of each town"']))
    assert res["ok"] and "Oakham | 12,500" in res["notes"] and "12,500" in a.seen_text
    assert "Oakham" in asyncio.run(a._act(["wait 1"]))["notes"]  # they stay


def test_a_sort_that_changed_nothing_says_so():
    els = [{"role": "AXCell", "title": f"A{n}", "value": v} for n, v in enumerate(("Size", "5", "9", "7"), 1)]
    a, _ = session("sort it", els, els, Judge())
    a._filled = {"A1": "Size", "A2": "5", "A3": "9", "A4": "7"}
    a._fill = lambda line: asyncio.sleep(0, ("fill: 3 rows (ok)", ""))
    assert "still not in order" in asyncio.run(a._sort('sort @"A1"'))[1]


def test_a_note_knows_what_was_noted_before():
    from skyhand.live import notes

    asked = []

    class Model:
        async def stream(self, messages, **_):
            asked.append(messages[0].content)
            yield "Oakham | 12"

    asyncio.run(notes.take(Model(), "their people", "Oakham 12", "towns by size", "Oakham\nElmley"))
    assert "towns by size" in asked[0] and "Elmley" in asked[0]


def test_a_cell_that_lost_a_keystroke_is_typed_again():
    cells = {k: {"role": "AXCell", "title": k, "value": "", "x": 100 * i, "y": 20, "w": 100, "h": 20} for i, k in enumerate(("A1", "B1"))}
    a, _ = session("put this in the sheet", list(cells.values()), list(cells.values()), Judge())
    a._filled, a._unread, typed = {}, [], []

    async def act(lines):
        typed.append(lines)
        if len(typed) == 1:
            cells["A1"]["value"], cells["B1"]["value"] = "2", "="
        else:
            cells["B1"]["value"] = "4"
        return ["ok"] * len(lines)

    a.s.live_act = act
    status, err = asyncio.run(a._fill('fill @"A1" 2 | =A1*2'))
    assert not err and len(typed) == 2 and 'type "=A1*2"' in typed[1] and "B1 = 4" in status


def test_this_note_is_the_one_on_screen():
    assert ag.opens_elsewhere('launch "Note"', "check this note and correct it") and ag.opens_elsewhere('launch "Notepad"', "check this note")
    assert not ag.opens_elsewhere('launch "Notepad"', "write this down in Notepad") and not ag.opens_elsewhere('launch "Mail"', "open mail")
    assert ag.needs_what_is_open("fix this sheet") and not ag.needs_what_is_open("what happens this week in town?")


def test_a_plan_needs_facts_and_times():
    ask = "plan a day in Oakham with two gardens"
    assert "none were noted" in ag.plan_lacks(ask, "Go to the gardens", [])
    assert "no times" in ag.plan_lacks(ask, "Go to the gardens", ["Rose Garden | 9:00-17:00"])
    assert not ag.plan_lacks(ask, "10:00-11:30 Rose Garden, 12 pm Lake", ["Rose Garden | 9:00-17:00"])
    assert not ag.plan_lacks("how much is the Basic plan?", "12", []) and not ag.plan_lacks("open the schedule", "", [])


def test_until_is_reached_only_when_the_picture_shows_it():
    assert ag.ASKS_UNTIL.search("play until there is a 64 tile").group(1) == "there is a 64 tile"
    assert not ag.ASKS_UNTIL.search("book a table until 10 pm") and not ag.ASKS_UNTIL.search("wait until tomorrow")
    a, _ = session("press next until the lake shows", LIST, LIST, Judge())

    async def missing(goal):
        return "the lake isn't there" if goal == "the lake shows" else ""

    a._missing, a.acted = missing, ['click @"Next" -> ok']
    res = asyncio.run(a.tool_finish(summary="The lake shows."))
    assert res["status"] == "not_done" and "not reached yet" in res["why"] and not a.finish_rejections


def test_keys_that_move_nothing_ask_for_other_keys():
    a, _ = session("play this game", LIST, LIST, Judge())
    a._notes = []
    res = asyncio.run(a._act(["press down", "press right"]))
    assert "press another one (left, up)" in res["changed"] and not res.get("no_progress")


def test_the_answer_comes_in_the_language_of_the_request():
    from skyhand.live import notes

    ask = "plan a day in the town and tell me the plan"
    assert notes.other_language(ask, "Inizia alle 10 al museo, prosegui al parco alle 12 e finisci al lago")
    assert not notes.other_language(ask, "Start at the museum at 10, then the park at 12 and the lake") and not notes.other_language(ask, "Oakham, 34")

    class Model:
        def __init__(self, said):
            self.said = said

        async def stream(self, messages, **_):
            yield self.said

    go = lambda said: asyncio.run(notes.in_the_language_of(Model(said), ask, "Inizia alle 10"))  # noqa: E731
    assert go("Start at 10") == "Start at 10" and go("Start at 11") == "Inizia alle 10"  # a changed figure is not taken


def test_the_only_text_field_is_the_one_meant():
    field, head = item("AXTextField", "Text", y=200, value="old words"), item("AXStaticText", "My list", y=90)
    assert ag.LiveAgent._only_field([head, field]) is field
    assert ag.LiveAgent._only_field([head, field, item("AXTextField", "Other", y=300)]) is None
    assert ag.LiveAgent._only_field([head, {"role": "AXTextField", "title": "Address and search bar", "x": 0, "y": 5, "w": 90, "h": 9}]) is None


def test_every_message_carries_the_screen_as_it_is():
    from skyhand.live.gemini import GeminiLiveBackend
    from skyhand.types import Frame

    sent = []
    backend = GeminiLiveBackend("m", api_key="k")

    class Session:
        async def send_tool_response(self, answers):
            sent.append(answers)

        async def send_turn(self, text, frame):
            sent.append((text, frame.seq))

        async def send_text(self, text):
            sent.append(text)

    backend.session = Session()
    frames = [Frame(b"one", 10, 10, 1.0, seq=1)]
    a, _ = session("play this game", LIST, LIST, Judge())
    a.backend, a._held, a._calls, a.last_act_t, a._pictured = backend, [], set(), None, None

    async def wait_for(predicate, timeout):
        return next((f for f in frames if predicate(f)), None)

    a.s.ring = types.SimpleNamespace(newest=lambda: frames[-1], wait_for=wait_for)

    async def go():
        await a._tell("play this game")
        call = types.SimpleNamespace(call_id="1", name="act")
        await a._reply(call, {"ok": True})  # the same picture is not sent twice
        frames.append(Frame(b"two", 10, 10, 2.0, seq=2))
        await a._reply(call, {"ok": True})

    asyncio.run(go())
    assert sent[0] == ("play this game", 1) and "parts" not in sent[1][0]
    assert sent[2][0]["parts"][0]["inlineData"]["mimeType"] == "image/jpeg"


def test_a_button_that_is_only_a_picture_can_be_asked_for():
    from skyhand.act.uia_win import Element, name_buttons

    def e(role, name, x, y, w, h):
        return Element(role, name, "", x, y, w, h, True, True, False)

    els = [e("text", "All done", 100, 100, 200, 30), e("button", "", 330, 95, 30, 30), e("button", "Save", 100, 200, 80, 30), e("button", "", 110, 240, 30, 30)]
    name_buttons(els)
    assert [x.name for x in els if x.role == "button"] == ["unnamed button right of All done", "Save", "unnamed button below Save"]


def test_the_days_meant_are_worked_out():
    import datetime

    from skyhand.live.dates import named_days

    now = datetime.date(2026, 12, 20)  # a Sunday
    say = lambda t: named_days(t, now)  # noqa: E731
    assert say("fly on March 12") == "March 12 = Friday, March 12, 2027" and say("on the 24th of December") == "24th of December = Thursday, December 24, 2026"
    assert say("in March 2028") == "" and say("March 12, 2028") == "" and say("version 12 may fail") == ""
    assert say("dinner next Friday") == "next Friday = Friday, December 25, 2026" and "Monday, December 21" in say("tomorrow")
    assert "February 29, 2028" in say("Feb 29")


def test_a_tool_that_lets_go_is_taken_up_again():
    canvas = [item("AXButton", "Rectangle", y=10), item("AXButton", "Pencil", y=40)]
    a, _ = session("draw two boxes", canvas, canvas, Judge())
    a._square, acted = (0, 0, 1000), []
    act = a.s.live_act

    async def live_act(lines):
        acted.append([l.split()[0] for l in lines])
        return await act(lines)

    a.s.live_act = live_act
    asyncio.run(a._act(['click @"Rectangle"', "draw rectangle 1 1 200 200", "draw rectangle 300 300 500 500"]))
    assert acted[-2:] == [["stroke"], ["click", "stroke"]]


def test_the_pages_own_button_is_meant_not_the_browsers():
    from skyhand.live.click_guard import match_ax_strict

    bar = {"role": "AXTextField", "title": "Address and search bar", "x": 100, "y": 40, "w": 600, "h": 30}
    page = {"role": "document", "title": "Trips", "x": 0, "y": 80, "w": 1200, "h": 600}
    own, theirs = item("AXButton", "Reload", y=45), item("AXButton", "Reload", y=300)
    assert match_ax_strict("Reload", [bar, page, own, theirs])[0] is theirs


def test_an_unchanged_screen_is_not_read_again():
    import time as _t

    from skyhand.desktop import live

    now = _t.monotonic()
    host = types.SimpleNamespace(ring=types.SimpleNamespace(looked_at=now, still_since=now - 2), _elements=(now - 1, 0, [item("AXButton", "Save")]),
                                 _read_done_t=now - 0.5, _input_t=now - 1.5)
    same = lambda: live.WindowsLiveHost._same_screen(host)  # noqa: E731
    assert same()
    host.ring.still_since = now - 0.7  # it changed after the list was read
    assert not same()
    host.ring.still_since, host._input_t = now - 2, now - 0.2  # something was clicked since
    assert not same()
    host._input_t, host._read_done_t = now - 1.5, now - 0.95  # cheap to read: read it
    assert not same()



def test_the_screen_is_looked_at_before_it_is_done():
    a, _ = session("draw a boat with a sail", LIST, LIST, Judge())
    a.backend = types.SimpleNamespace(pictures_in_messages=True)
    asked = []

    async def missing(goal):
        asked.append(goal)
        return "the sail" if len(asked) == 1 else ""

    a._missing, a.acted, a._looks = missing, ["draw line 1 1 2 2 -> ok"], 0
    first = asyncio.run(a.tool_finish(summary="Drawn."))
    assert first["status"] == "not_done" and "missing the sail" in first["why"] and "a boat with a sail" in asked[0]
    assert "missing" not in asyncio.run(a.tool_finish(summary="Drawn."))["why"]


def test_the_look_is_told_the_steps_no_screen_shows_any_more():
    a, _ = session("look up Mira Holt, then open the page on her boat", LIST, LIST, Judge())
    a.backend, asked = types.SimpleNamespace(pictures_in_messages=True), []

    async def missing(goal):
        asked.append(goal)
        return ""

    a._missing, a._looks = missing, 0
    a.acted = ['type "Mira Holt" -> type "Mira Holt" (ok)', 'click @"Other" -> click 5 5 (error: not there)',
               'click @"The Heron" -> click 90 40 (ok)']
    asyncio.run(a.tool_finish(summary="Opened."))
    assert 'type "Mira Holt"' in asked[0] and "Other" not in asked[0] and "The Heron" not in asked[0]
    a.acted = ["draw line 1 1 2 2 -> (ok)", "draw line 2 2 3 3 -> (ok)"]
    asyncio.run(a.tool_finish(summary="Drawn."))
    assert "earlier steps" not in asked[1]  # a drawing must still show all of itself


def test_the_look_says_what_is_missing():
    a, _ = session("draw a boat", LIST, LIST, Judge())
    frames = [types.SimpleNamespace(t=5.0)]
    a.s.ring = types.SimpleNamespace(newest=lambda: frames[0], wait_for=lambda *_, **__: asyncio.sleep(0))
    a.last_act_t = None

    def model(said):
        class M:
            async def stream(self, messages, images=(), **_):
                assert images
                yield said
        return types.SimpleNamespace(provider=M())

    a.decider = model("MISSING: the sail and the sun")
    assert asyncio.run(a._missing("a boat with a sail")) == "the sail and the sun"
    a.decider = model("DONE")
    assert asyncio.run(a._missing("a boat")) == ""


def test_a_bare_day_is_the_day_meant():
    a, _ = session("fly to Oakham on March 12", LIST, LIST, Judge())
    assert ag.re.match(r"\w+, March 12, 20\d\d$", a._day_meant("12")) and a._day_meant("March 12") == a._day_meant("12")
    assert a._day_meant("13") == "" and a._day_meant("April 12") == "" and a._day_meant("Search") == ""



def test_a_name_is_typed_once_its_box_is_there(monkeypatch):
    a, _ = session("make a folder called Box", [], [], Judge())
    looks = []

    async def els(**_):
        looks.append(1)
        return [item("AXTextField", "Name", focused=len(looks) > 2)]

    a._read_elements = els
    asyncio.run(a._name_box_ready())
    assert len(looks) == 3



def test_the_square_is_placed_in_the_picture():
    a, _ = session("draw a boat", LIST, LIST, Judge())
    a.s.ring = types.SimpleNamespace(newest=lambda: types.SimpleNamespace(width=1000, height=500))
    a._square = (200, 100, 400)
    assert "from 200 200 to 600 1000" in a._square_note() and "(X - 200) / 0.400" in a._square_note()
    a._square = None
    assert a._square_note() == ""


def test_a_shape_tool_draws_from_one_drag():
    from skyhand.live import drawing

    pen, _ = drawing.to_screen("draw oval 0 0 1000 1000", (0, 0, 100))
    shaped, _ = drawing.to_screen("draw oval 0 0 1000 1000", (0, 0, 100), "AXRadioButton 'Ellipse'")
    assert len(pen.split()) > 40 and shaped == "stroke 0 0 100 100"
    box, _ = drawing.to_screen("draw rectangle 0 0 1000 500", (0, 0, 100))
    assert box == "stroke 0 0 100 0 100 50 0 50 0 0"


def test_a_key_can_be_pressed_many_times_and_a_slider_set():
    assert ag.times(["press right 3 times", "wait 1"]) == ["press right"] * 3 + ["wait 1"] and len(ag.times(["press up 500 times"])) == 60
    assert ag.slider_value("2:00 PM") == 840 and ag.slider_value("12:00 AM") == 0 and ag.slider_value("14:30") == 870 and ag.slider_value("45 %") == 45
    slider = {"role": "AXSlider", "title": "Earliest", "value": "12:00 AM", "x": 100, "y": 100, "w": 20, "h": 20}
    a, _ = session("leave after 2 pm", [slider], [slider], Judge())
    presses = []

    async def act(lines):
        presses.extend(lines)
        if lines[-1] == "press right":
            slider["value"] = f"{(ag.slider_value(slider['value']) // 60 + 1) % 12 or 12}:00 {'PM' if len([p for p in presses if p == 'press right']) >= 12 else 'AM'}"
        return ["ok"] * len(lines)

    a.s.live_act = act
    a.resolver.find = lambda *_, **__: asyncio.sleep(0, types.SimpleNamespace(x=110, y=110, role="AXSlider"))
    status, err = asyncio.run(a._set('set @"Earliest" "2:00 PM"'))
    assert not err and "now 840" in status and presses.count("press right") == 14


def test_things_picked_with_a_key_held_are_moved_together():
    lines = ['click @"a"', "press ctrl", 'click @"b"', 'click @"c"', "release ctrl", "wait 300", 'drag @"a" @"Box"', 'click @"x"']
    assert ag.picked_together(lines) == ['drag @"a" @"b" @"c" @"Box"', 'click @"x"']
    assert ag.picked_together(['click @"a"', 'click @"b"']) == ['click @"a"', 'click @"b"']
    keep = ['click @"a"', "press ctrl", 'click @"b"', "release ctrl", 'click @"Cut"']
    assert ag.picked_together(keep) == keep


def test_a_line_drawn_with_a_box_tool_is_refused():
    from skyhand.live import drawing

    stroke, why = drawing.to_screen("draw line 0 500 600 510", (0, 0, 100), "AXRadioButton 'Rectangle'")
    assert stroke is None and "Line tool" in why  # a flat box: a line was meant
    assert drawing.to_screen("draw line 0 0 500 500", (0, 0, 100), "AXRadioButton 'Rectangle'")[0] == "stroke 0 0 50 50"  # corners
    assert drawing.to_screen("draw line 0 0 500 500", (0, 0, 100), "AXRadioButton 'Line'")[0] == "stroke 0 0 50 50"


def test_going_in_circles_is_stopped():
    from skyhand.live import policy

    a, _ = session("open Ferns", LIST, LIST, Judge())
    here = policy.screen_key(asyncio.run(a._page_in()))
    step = policy.batch_key(['click @"Ferns"'])
    a._batches, a._last_batch = [(step, here)] * ag.ROUNDS, None
    assert "going in circles" in asyncio.run(a._do_act(['click @"Ferns"']))["error"]
    a._batches, a._last_batch = [(step, here)] * (ag.ROUNDS - 1), None
    assert "going in circles" not in str(asyncio.run(a._do_act(['click @"Ferns"'])))


def test_the_same_step_on_a_new_screen_each_time_is_progress():
    from skyhand.live import policy

    a, _ = session("open Ferns", LIST, LIST, Judge())
    step = policy.batch_key(['click @"Ferns"'])
    a._batches, a._last_batch = [(step, k) for k in range(ag.ROUNDS + 2)], None  # (Continue on level after level)
    assert "going in circles" not in str(asyncio.run(a._do_act(['click @"Ferns"'])))



def test_words_typed_into_a_named_field():
    assert ag.typed_into(['type "Varga" into @"Last Name"', 'type "x"']) == ['click @"Last Name"', 'type "Varga"', 'type "x"']
    assert ag.typed_into(['type "a" in "Email"']) == ['click @"Email"', 'type "a"']


def test_the_box_beside_a_label_takes_the_words():
    from skyhand.live.click_guard import match_ax_strict

    label = {"role": "AXStaticText", "title": "Mobile", "x": 100, "y": 100, "w": 60, "h": 20}
    box = {"role": "AXTextField", "title": "unnamed field 3", "x": 250, "y": 98, "w": 300, "h": 24}
    other = {"role": "AXTextField", "title": "Email", "x": 250, "y": 300, "w": 300, "h": 24}
    assert match_ax_strict("Mobile", [label, box, other], wants_field=True)[0] is box
    assert match_ax_strict("Mobile", [label, box, other])[0] is label


def test_what_only_the_picture_shows_is_found_there():
    from skyhand.live.resolve import Resolver

    page = [item("AXButton", f"Tool {n}", y=20 * n) for n in range(10)] + [{"role": "document", "title": "Notes", "x": 0, "y": 300, "w": 900, "h": 500}]

    class Eyes:
        name = "eyes"

        async def locate(self, target, frame, crop_bbox=None):
            return (450, 600)

    async def ax(*a, **k):
        return page

    r = Resolver(ax, Eyes(), lambda: object())
    f = asyncio.run(r.find("Accept all and visit", wait_s=0.1, strict=True))
    assert f is not None and (f.x, f.y) == (450, 600) and "+unlisted" in f.via
    assert asyncio.run(r.find("Tool 3", wait_s=0.1, strict=True)).via == "ax"

    class Wrong(Eyes):
        async def locate(self, target, frame, crop_bbox=None):
            return (20, 61)  # on a listed button with another name

    assert asyncio.run(Resolver(ax, Wrong(), lambda: object()).find("Accept all and visit", wait_s=0.1, strict=True)) is None


def test_a_square_of_a_drawn_board_is_found_by_its_labels():
    from skyhand.live.click_guard import grid_cell

    board = {"role": "AXImage", "title": None, "x": 100, "y": 100, "w": 800, "h": 800}
    letters = [{"role": "AXStaticText", "title": c, "x": 105 + 100 * i, "y": 880, "w": 9, "h": 18} for i, c in enumerate("abcdefgh")]
    numbers = [{"role": "AXStaticText", "title": str(8 - i), "x": 888, "y": 102 + 100 * i, "w": 9, "h": 18} for i in range(8)]
    els = [board, *letters, *numbers]
    assert grid_cell("e2", els)[:2] == (550, 750) and grid_cell("a8", els)[:2] == (150, 150) and grid_cell("h1", els)[:2] == (850, 850)
    flipped = [board, *[{**e, "title": c} for e, c in zip(letters, "hgfedcba")], *[{**e, "title": str(9 - int(e["title"]))} for e in numbers]]
    assert grid_cell("e2", flipped)[:2] == (450, 250)  # seen from the other side
    assert grid_cell("e2", [board]) is None and grid_cell("Search", els) is None


def test_a_board_square_is_clicked_and_dragged_by_name():
    board = {"role": "AXImage", "title": None, "x": 100, "y": 100, "w": 800, "h": 800}
    letters = [{"role": "AXStaticText", "title": c, "x": 105 + 100 * i, "y": 880, "w": 9, "h": 18} for i, c in enumerate("abcdefgh")]
    numbers = [{"role": "AXStaticText", "title": str(8 - i), "x": 888, "y": 102 + 100 * i, "w": 9, "h": 18} for i in range(8)]
    els = [board, *letters, *numbers]
    a, _ = session("play a game against the computer", els, els, Judge())
    assert asyncio.run(a._resolve_line('click @"the pawn on e2"')) == ("click 550 750", None)
    assert asyncio.run(a._resolve_line('drag @"e2" @"e4"')) == ("drag 550 750 550 550", None)


def test_a_label_sticking_out_of_its_square_still_names_it():
    from skyhand.live.click_guard import grid_cell

    board = {"role": "AXImage", "title": None, "x": 0, "y": 100, "w": 800, "h": 800}
    letters = [{"role": "AXStaticText", "title": c, "x": 5 + 100 * i, "y": 880, "w": 9, "h": 18} for i, c in enumerate("hgfedcba")]
    numbers = [{"role": "AXStaticText", "title": str(i + 1), "x": 788, "y": 97 + 100 * i, "w": 9, "h": 18} for i in range(8)]  # 3 px above
    assert grid_cell("d7", [board, *letters, *numbers])[:2] == (450, 750)


def test_a_trip_priced_is_not_a_timetable():
    assert not ag.plan_lacks("plan a trip: the cheapest flight and hotel, tell me each price and the total", "€84 and €117", [])
    assert ag.plan_lacks("plan a day in Oakham with two gardens", "Go", [])


def test_the_calendars_next_is_the_one_beside_the_months():
    els = [item("AXButton", "Next", y=40), {"role": "AXButton", "title": "Next", "x": 700, "y": 400, "w": 20, "h": 20},
           {"role": "AXStaticText", "title": "January 2027", "x": 600, "y": 400, "w": 90, "h": 20}]
    a, _ = session("pick a day in March", els, els, Judge())
    line = asyncio.run(a._nearest_to_goal('click @"Next"', "March 2027"))
    ref = line.split("@")[1]
    assert a.refs[ref].y > 300


def test_loose_words_after_a_name_are_dropped():
    from skyhand.live.agent import inner_quotes

    assert inner_quotes('click @"near Eiffel Tower" in the dropdown') == 'click @"near Eiffel Tower"'
    assert inner_quotes('click @"Friday, March 12" until it is selected') == 'click @"Friday, March 12"'
    assert inner_quotes('click @"Next" until @"March 2027"') == 'click @"Next" until @"March 2027"'


def test_a_day_with_its_year_or_weekday_is_the_requests_day():
    a, _ = session("a hotel from Friday March 12 to Sunday March 14", [], [], Judge())
    a.request = "a hotel from Friday March 12 to Sunday March 14"
    for d in ("12 March 2027", "March 12, 2027", "Fri 12 Mar", "12", "March 12", "Friday, March 12, 2027"):
        assert a._day_meant(d).startswith("Friday, March 12"), d
    assert a._day_meant("12 March 2031") == ""


def test_a_point_on_something_unnamed_is_clicked_by_its_place():
    canvas = {"role": "AXGroup", "title": "", "x": 100, "y": 100, "w": 600, "h": 400}
    ok = {"role": "AXButton", "title": "OK", "x": 800, "y": 600, "w": 60, "h": 30}
    els = [canvas, ok]
    a, _ = session("draw on the picture", els, els, Judge())
    assert asyncio.run(a._resolve_line("click 300 300")) == ("click 300 300", None)
    asked = []
    find = a.resolver.find

    async def by_name(desc, *k, **kw):
        asked.append(desc)
        return await find(desc, *k, **kw)
    a.resolver.find = by_name
    line, why = asyncio.run(a._resolve_line("click 820 610"))  # a named control: clicked by that name, with its checks
    assert why is None and line is not None and asked == ["OK"], (line, why, asked)


def test_a_dotted_menu_command_is_not_taken_for_a_lookalike():
    fill = {"role": "AXTextField", "title": "Fill", "x": 900, "y": 340, "w": 40, "h": 20}
    menu = {"role": "AXButton", "title": "Edit", "x": 40, "y": 80, "w": 30, "h": 20}
    els = [fill, menu]
    a, _ = session("fill the picture with blue", els, els, Judge())

    async def nothing(*_a):
        return None
    a.resolver._seen_only = nothing
    line, why = asyncio.run(a._resolve_line('click @"Fill..."'))
    assert line is None and "open the menu" in why
    els.append({"role": "AXMenuItem", "title": "Fill...", "x": 60, "y": 200, "w": 80, "h": 20})
    assert asyncio.run(a._resolve_line('click @"Fill..."'))[0] is not None  # listed with its dots: found as usual


def test_an_address_is_opened_and_the_page_worked_on_in_one_go():
    a, _ = session("find a flight", LIST, LIST, Judge())
    a._mine, a._opened = set(), {}
    a.s.open_url = lambda url: asyncio.sleep(0)
    got = asyncio.run(a._act(['goto "https://shop.example/"', "press tab", "press enter"]))
    assert len(got["done"]) == 3, got
