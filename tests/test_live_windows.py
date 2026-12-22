"""Live mode on a host without a planner (desktop.live.WindowsLiveHost) and the read tool."""
import asyncio

from skyhand.live.agent import LiveAgent, _whole_view
from skyhand.live.base import LiveEvent
from skyhand.osinfo import IS_WINDOWS

SELECT_ALL = "press ctrl+a" if IS_WINDOWS else "press cmd+a"


class Resolver:
    def __init__(self, els):
        self.els = els

    async def ax_query(self):
        return self.els


def agent_with(els):
    a = LiveAgent.__new__(LiveAgent)
    a.resolver = Resolver(els)
    return a


def test_read_gives_the_exact_text_in_reading_order():
    a = agent_with([
        {"role": "AXStaticText", "title": "$42.50", "x": 300, "y": 101, "w": 40, "h": 10},
        {"role": "AXStaticText", "title": "Blue Widget", "x": 10, "y": 100, "w": 60, "h": 10},
        {"role": "AXLink", "title": "Pricing", "x": 10, "y": 10, "w": 40, "h": 10},
        {"role": "AXTextField", "title": "Search", "value": "blue widget", "x": 10, "y": 50, "w": 90, "h": 10},
    ])
    r = asyncio.run(a.tool_read())
    assert r["ok"] and r["text"].splitlines() == ["Pricing", "Search: blue widget", "Blue Widget", "$42.50"]


def test_read_without_an_element_list_says_so():
    assert asyncio.run(agent_with(None).tool_read())["ok"] is False


def test_scrolling_the_page_needs_no_element():
    assert _whole_view("the page") and _whole_view("webpage") and not _whole_view("results list")


def test_no_delegate_tool_where_the_host_cannot_delegate():
    seen = {}

    class Backend:
        async def connect(self, prompt, tools):
            seen["prompt"], seen["tools"] = prompt, [t.name for t in tools]

        async def events(self):
            if False:
                yield

    class Host:
        can_delegate = False

        class clock:
            @staticmethod
            def now():
                return 0.0

    a = LiveAgent(Host(), Backend(), Resolver([]), None)
    a._frames = a._audio = a._events = lambda: asyncio.sleep(0)
    asyncio.run(a.start())
    assert "task" not in seen["tools"] and "read" in seen["tools"]
    assert "- task(op" not in seen["prompt"]


def test_html_select_comboboxes_choose_like_dropdowns():
    from skyhand.live.resolve import Found

    sent = []

    class Host:
        class ring:
            @staticmethod
            def newest():
                return None

        class clock:
            @staticmethod
            def now():
                return 0.0

        async def live_act(self, lines):
            sent.append(lines)
            return [f"{l} (ok)" for l in lines]

    class Res:
        async def find(self, desc, wait_s=1.5, strict=False, **kw):
            if desc == "Guests":
                return Found(10, 10, "AXComboBox 'Guests'", "ax", 1.0, role="AXComboBox",
                             options=["1", "2", "3", "4"])
            return Found(20, 20, "AXTextField 'Name'", "ax", 1.0, role="AXTextField")

    a = LiveAgent(Host(), None, Res(), None)
    r = asyncio.run(a.tool_act(['click @"Guests"', 'type "4"', 'click @"Name"', 'type "Ada"']))
    assert r["ok"]
    assert sent == [["click 10 10"], ['type "4"', "press enter"], ["click 20 20"], [SELECT_ALL, 'type "Ada"']]


def test_typing_into_a_dropdown_chooses_with_enter():
    from skyhand.live.resolve import Found

    sent = []

    class Host:
        class ring:
            @staticmethod
            def newest():
                return None

        class clock:
            @staticmethod
            def now():
                return 0.0

        async def live_act(self, lines):
            sent.append(lines)
            return [f"{l} (ok)" for l in lines]

    class Res:
        async def find(self, desc, wait_s=1.5, strict=False, **kw):
            role = "AXPopUpButton" if desc == "Day" else "AXTextField"
            return Found(10, 10, desc, "ax", 1.0, role=role)

    a = LiveAgent(Host(), None, Res(), None)
    r = asyncio.run(a.tool_act(['click @"Day"', "press ctrl+a", 'type "Friday"', 'click @"Name"', 'type "Ada"']))
    assert r["ok"]
    assert sent == [["click 10 10"], ['type "Friday"', "press enter"], ["click 10 10"], [SELECT_ALL, 'type "Ada"']]


def test_an_exact_name_beats_a_longer_one_that_starts_the_same():
    from skyhand.live.resolve import match_ax

    els = [{"role": "AXTab", "title": "Table booking", "x": 100, "y": 10, "w": 90, "h": 20},
           {"role": "AXButton", "title": "Book", "x": 100, "y": 400, "w": 60, "h": 30}]
    assert match_ax("Book", els)[0]["title"] == "Book"
    assert match_ax("Book button", els)[0]["title"] == "Book"
    assert match_ax("booking tab", els)[0]["title"] == "Table booking"


def test_a_name_beats_a_value_that_contains_the_word():
    from skyhand.live.resolve import match_ax

    els = [{"role": "AXTextField", "title": "Address and search bar", "value": "http://x/book.html",
            "x": 150, "y": 40, "w": 900, "h": 20},
           {"role": "AXButton", "title": "Book", "x": 50, "y": 430, "w": 400, "h": 35}]
    assert match_ax("Book", els)[0]["title"] == "Book"


def _finish_agent(els, decider=None, request="", dirs=()):
    class Host:
        download_dirs = list(dirs)
        shown = []

        async def emit(self, kind, **kw):
            self.shown.append(kw.get("text"))

        class ring:
            @staticmethod
            def newest():
                return None

        class clock:
            @staticmethod
            def now():
                return 0.0

    a = LiveAgent(Host(), None, Resolver(els), decider)
    a.begin(request)
    return a


PAGE = [{"role": "AXStaticText", "title": "Blue Widget", "x": 10, "y": 100, "w": 60, "h": 10},
        {"role": "AXStaticText", "title": "$42.50", "x": 300, "y": 100, "w": 40, "h": 10}]


def test_finish_refuses_a_value_that_is_not_on_screen():
    a = _finish_agent(PAGE, request="tell me the price of the blue widget")
    r = asyncio.run(a.tool_finish("found it", answer="$15"))
    assert r["status"] == "not_done" and "15" in r["why"]


def test_finish_confirms_a_value_that_is_on_screen_and_a_done_screen():
    from skyhand.decide.fake import FakeDecider

    a = _finish_agent(PAGE, decider=FakeDecider({"step_done": 0.9}), request="tell me the price of the blue widget")
    assert asyncio.run(a.tool_finish("found it", answer="$42.50"))["status"] == "confirmed"


def test_finish_shows_the_judge_confirmations_seen_earlier_in_a_long_request():
    from skyhand.decide.base import Answer

    class Capture:
        text = ""

        async def decide(self, questions, *, text="", images=(), state=None):
            self.text = text
            return [Answer(questions[0].name, questions[0].kind, probability=0.9)]

    dec = Capture()
    a = _finish_agent([{"role": "AXStaticText", "title": "8123", "x": 0, "y": 0, "w": 10, "h": 10}],
                      decider=dec, request="Book a table, then buy headphones, then tell me the port.")
    a.seen_text = "Booked: 4 guests, Friday 19:30.\nOrder placed. Thank you, Ada Lovelace!\n8123\n"
    r = asyncio.run(a.tool_finish("booked and ordered", answer="8123"))
    assert r["status"] == "confirmed"
    assert "Booked: 4 guests" in dec.text and "Order placed" in dec.text


def test_finish_says_not_done_when_the_screen_disagrees():
    from skyhand.decide.fake import FakeDecider

    a = _finish_agent(PAGE, decider=FakeDecider({"step_done": 0.2}), request="book a table")
    assert asyncio.run(a.tool_finish("booked"))["status"] == "not_done"


def test_finish_needs_a_new_file_for_a_download(tmp_path):
    from skyhand.decide.fake import FakeDecider

    (tmp_path / "old.csv").write_text("x")
    a = _finish_agent(PAGE, decider=FakeDecider({"step_done": 0.9}), request="download the report", dirs=[tmp_path])
    assert asyncio.run(a.tool_finish("downloaded"))["status"] == "not_done"
    (tmp_path / "report.csv.crdownload").write_text("x")
    assert asyncio.run(a.tool_finish("downloaded"))["status"] == "not_done"  # still downloading
    (tmp_path / "report.csv").write_text("x")
    assert asyncio.run(a.tool_finish("downloaded"))["status"] == "confirmed"


def _act_agent(request, role_by_name):
    from skyhand.live.resolve import Found

    sent = []

    class Host:
        class ring:
            @staticmethod
            def newest():
                return None

        class clock:
            @staticmethod
            def now():
                return 0.0

        async def live_act(self, lines):
            sent.append(lines)
            return [f"{l} (ok)" for l in lines]

    class Res:
        async def find(self, desc, wait_s=1.5, strict=False, **kw):
            return Found(10, 10, role_by_name.get(desc, desc), "ax", 1.0, role="AXTextField")

    a = LiveAgent(Host(), None, Res(), None)
    a.begin(request)
    return a, sent


def test_no_web_search_from_the_address_bar_unless_asked():
    names = {"address bar": "AXTextField 'Address and search bar'"}
    a, sent = _act_agent("search this site for blue widget", names)
    r = asyncio.run(a.tool_act(['click @"address bar"', 'type "blue widget"', "press enter"]))
    assert not r["ok"] and "not a valid address" in r["error"] and ['type "blue widget"'] not in sent
    r = asyncio.run(a.tool_act(["press ctrl+l", 'type "127.0.0.1:5000/search.html"', "press enter"]))
    assert r["ok"]
    a, sent = _act_agent("search google for blue widget", names)
    assert asyncio.run(a.tool_act(['click @"address bar"', 'type "blue widget"']))["ok"]


SHOP = [{"role": "AXStaticText", "title": "Arc Pro Wireless", "x": 10, "y": 100, "w": 100, "h": 12},
        {"role": "AXButton", "title": "Add to cart", "x": 10, "y": 140, "w": 80, "h": 20},
        {"role": "AXStaticText", "title": "Pulse Mini", "x": 300, "y": 100, "w": 100, "h": 12},
        {"role": "AXButton", "title": "Add to cart", "x": 300, "y": 140, "w": 80, "h": 20},
        {"role": "AXStaticText", "title": "Studio Max", "x": 10, "y": 300, "w": 100, "h": 12},
        {"role": "AXButton", "title": "Add to cart", "x": 10, "y": 340, "w": 80, "h": 20}]


def test_same_named_buttons_told_apart_by_the_text_beside_them():
    from skyhand.live.resolve import match_ax

    for target in ("Add to cart near Pulse Mini", "Pulse Mini Add to cart", "Add to cart for Studio Max"):
        c, _ = match_ax(target, SHOP)
        want = 300 if "Pulse" in target else 10
        assert c["role"] == "AXButton" and c["x"] == want, target
    assert match_ax("Add to cart near Studio Max", SHOP)[0]["y"] == 340
    assert match_ax("Pulse Mini", SHOP)[0]["role"] == "AXStaticText"  # plain names still match as before


def _driving_agent(monkeypatch):
    import time as _t

    import skyhand.live.agent as A

    monkeypatch.setattr(A, "DRIVE_QUIET_S", 0.05)
    sent = []

    class Backend:
        async def send_text(self, text):
            sent.append(text)

    class Host:
        download_dirs = []

        class clock:
            @staticmethod
            def now():
                return _t.monotonic()

        async def emit(self, kind, **kw):
            pass

    a = LiveAgent(Host(), Backend(), Resolver([]), None)
    return a, sent


def test_a_quiet_model_is_asked_for_the_next_step_with_the_request_restated(monkeypatch):
    a, sent = _driving_agent(monkeypatch)

    async def go():
        a.begin("play chess until the game is over")
        task = asyncio.create_task(a._drive())
        await a._on_event(LiveEvent("turn_complete"))
        await asyncio.sleep(0.5)
        a.closed = True
        await task

    asyncio.run(go())
    assert len(sent) == 1 and "play chess until the game is over" in sent[0] and "next move" in sent[0]


def test_driving_stops_when_confirmed_asked_or_taken_over(monkeypatch):
    a, sent = _driving_agent(monkeypatch)

    async def go(setup):
        a.begin("book a table")
        setup()
        task = asyncio.create_task(a._drive())
        await a._on_event(LiveEvent("turn_complete"))
        await asyncio.sleep(0.4)
        a.closed = True
        await task
        a.closed = False

    asyncio.run(go(lambda: setattr(a, "outcome", {"status": "confirmed"})))
    assert not sent and not a.driving
    a.outcome = None
    a.agent_text = "Which day should I book?"
    asyncio.run(go(lambda: None))
    assert not sent and a.drive_stopped == "waiting for the user's answer"
    a.agent_text = ""
    asyncio.run(go(a.cancel_tools))
    assert not sent and a.drive_stopped == "the user took over"


def test_a_spoken_request_is_driven_and_stop_ends_it(monkeypatch):
    a, _ = _driving_agent(monkeypatch)

    async def go():
        a.authorize(True)
        await a._on_event(LiveEvent("transcript_in", text="open the pricing page please", final=True))
        assert a.driving and a.request == "open the pricing page please"
        await a._on_event(LiveEvent("transcript_in", text="stop", final=True))
        assert not a.driving

    asyncio.run(go())


def test_driving_stops_after_the_finish_check_disagrees_twice(monkeypatch):
    a, sent = _driving_agent(monkeypatch)

    async def go():
        a.begin("buy the headphones")
        a.finish_rejections = 2
        a.outcome = {"status": "not_done", "problems": ["the screen does not show it"]}
        task = asyncio.create_task(a._drive())
        await a._on_event(LiveEvent("turn_complete"))
        await asyncio.sleep(0.4)
        a.closed = True
        await task

    asyncio.run(go())
    assert not sent and a.drive_stopped == "the finish check disagreed twice"


def test_repeating_a_noop_batch_is_refused_before_it_runs_again():
    names = {"Search": "AXButton 'Search'"}
    a, sent = _act_agent("search this site for blue widget", names)
    first = asyncio.run(a.tool_act(['click @"Search"']))
    second = asyncio.run(a.tool_act(['click @"Search"']))
    assert first["ok"] and not second["ok"]
    assert "Nothing changed" in second["error"] and len(sent) == 1  # the second click never ran


def _miss_agent(request: str, label: str, *, reply: str | None = None):
    from skyhand.live.agent import LiveAgent
    from skyhand.live.perf import LivePerf
    from skyhand.live.resolve import Found

    els = [{"role": "AXStaticText", "title": "Something else", "x": 300, "y": 300, "w": 50, "h": 10}]
    sent = []

    class Host:
        download_dirs = []

        class ring:
            @staticmethod
            def newest():
                return None

        class clock:
            @staticmethod
            def now():
                return 0.0

        async def live_act(self, lines):
            sent.append(list(lines))
            if reply is not None:
                return [reply]
            return [f"{line} (ok)" for line in lines]

        async def emit(self, kind, **kw):
            pass

    class Res:
        async def ax_query(self, *, fresh: bool = False):
            return els

        async def find(self, desc, wait_s=1.5, strict=False, **kw):
            return Found(10, 10, label, "ax", 1.0, role="AXButton")

    perf = LivePerf(still_give_up_s=0.01, change_poll_s=0.002, change_wait_s=0.01,
                    click_change_wait_s=0.01, pointer_settle_s=0.0, verify_ax_click_s=0.0)
    a = LiveAgent(Host(), None, Res(), None, perf=perf)
    a.begin(request)
    return a, sent


def test_a_missed_safe_single_click_retries_once():
    a, sent = _miss_agent("play the video", "Play")
    r = asyncio.run(a.tool_act(['click @"Play"']))
    assert not r["ok"] and "missed" in r["error"]
    assert sent == [["click 10 10"], ["click 10 10"]]  # only the harmless click retried


def test_a_missed_click_in_a_batch_does_not_rerun_the_batch():
    a, sent = _miss_agent("play the video", "Play")
    r = asyncio.run(a.tool_act(['click @"Play"', 'type "unwanted text"', "press enter"]))
    assert not r["ok"]
    assert sum(1 for batch in sent if batch == ["click 10 10"]) == 1  # never a second click
    assert all(batch != ["click 10 10"] for batch in sent[1:])


def test_a_missed_submit_click_is_never_retried_automatically():
    a, sent = _miss_agent("buy the headphones", "Submit")
    r = asyncio.run(a.tool_act(['click @"Submit"']))
    assert not r["ok"] and "missed" in r["error"]
    assert sent == [["click 10 10"]]  # no second click that could submit twice


def test_a_denied_click_is_not_retried_even_when_it_looks_like_a_miss():
    a, sent = _miss_agent("play the video", "Play", reply="denied: stopped")
    r = asyncio.run(a.tool_act(['click @"Play"']))
    assert not r["ok"] and "denied" in r["error"]
    assert sent == [["click 10 10"]]


def test_tool_read_ignores_a_stale_cached_element_list():
    from skyhand.live.agent import LiveAgent

    class Res:
        async def ax_query(self, *, fresh: bool = False):
            return [{"role": "AXStaticText", "title": "NEW", "x": 0, "y": 0, "w": 20, "h": 10}]

    a = LiveAgent.__new__(LiveAgent)
    a.resolver = Res()
    a._screen_cache = (0.0, [{"role": "AXStaticText", "title": "OLD", "x": 0, "y": 0, "w": 20, "h": 10}])
    a._screen_text_cache = None
    a.seen_text = ""
    r = asyncio.run(a.tool_read())
    assert r["ok"] and "NEW" in r["text"] and "OLD" not in r["text"]


def test_resolver_retry_passes_bypass_the_frame_mark_cache():
    from skyhand.live.resolve import Resolver

    flags = []

    async def ax_query(*, fresh: bool = False):
        flags.append(fresh)
        if len(flags) == 1:
            return []
        return [{"role": "AXButton", "title": "Save", "label": "Save", "x": 0, "y": 0, "w": 30, "h": 12}]

    r = Resolver(ax_query, None, lambda: None, still_give_up_s=0.02, ax_find_poll_s=0.001)
    found = asyncio.run(r.find("Save", wait_s=0.05))
    assert found is not None
    assert flags[0] is False and True in flags[1:]  # the retry asked for a fresh tree


def test_a_confirmed_shortcut_finishes_act_then_live_without_a_model_turn():
    from skyhand.live.agent import LiveAgent

    async def shortcut(_request, **_kw):
        a.outcome = {"status": "confirmed", "summary": "did it"}
        return "did it"

    a = LiveAgent.__new__(LiveAgent)
    a.outcome = None
    a._run_shortcut = shortcut
    a._strategy_phase_done = None
    assert asyncio.run(a.run_strategy("do it", "act_then_live")) is True


def test_submit_must_match_guests_and_day_not_page_defaults():
    from skyhand.live.agent import submit_matches_request

    req = "Book a table for 4 people on Friday at 7:30 pm"
    assert submit_matches_request(req, "Booked: 4 guests, Friday 19:30.")
    assert not submit_matches_request(req, "Booked: 2 guests, Thursday 18:00.")


def test_a_page_confirmation_after_a_submit_confirms_without_a_model_call():
    from skyhand.live.agent import confirmation

    acted = ['type "4" -> press enter (ok) (now shows \'4\')', 'type "19:30" -> press enter (ok) (now shows \'19:30\')',
             'click @"Book" -> click 322 456 (ok)']
    req = "Book a table for 4 people on Friday at 7:30 pm"
    assert confirmation(acted, "Book a table\nBooked: 4 guests, Friday 19:30.", req)
    assert not confirmation(acted, "Booked: 2 guests, Thursday 18:00.", req)  # not what was entered: ask the judge
    assert not confirmation(acted, "Booked: 4 guests.\nError: name is required", req)
    assert not confirmation(acted[:-1], "Booked: 4 guests, Friday 19:30.", req)  # no submit last
    assert confirmation(['click @"Place order" -> ok'], "Order placed. Thank you, Ada Lovelace!", "buy headphones")


def test_typing_after_clicking_a_field_replaces_its_text():
    a, sent = _act_agent("book a table under Ada", {})
    asyncio.run(a.tool_act(['click @"Name"', 'type "Ada"']))
    flat = [l for batch in sent for l in batch]
    assert flat[1] in ("press ctrl+a", "press cmd+a") and flat[2] == 'type "Ada"'
    sent.clear()
    asyncio.run(a.tool_act(['click @"Notes"', "press ctrl+a", 'type "x"']))
    assert [l for b in sent for l in b].count("press ctrl+a") + [l for b in sent for l in b].count("press cmd+a") == 1


def test_the_same_batch_right_after_it_worked_is_refused():
    a, _ = _act_agent("buy the cheapest headphones", {})
    a._last_batch = (['click @"Add to cart near Pulse Mini"'], 0.0, "The screen now shows AXButton 'Cart (1)'.")
    r = asyncio.run(a.tool_act(['click @"Add to cart near Pulse Mini"']))
    assert not r["ok"] and "already done" in r["error"]
    a.request = "add two of them to the cart"
    assert asyncio.run(a.tool_act(['click @"Add to cart near Pulse Mini"']))["ok"]


def test_pop_ups_have_a_safe_way_out_and_requests_about_them_are_left_alone():
    from skyhand.live.agent import blocker

    els = [{"role": "AXStaticText", "title": "We use cookies to improve your experience", "x": 0, "y": 0, "w": 300, "h": 20},
           {"role": "AXButton", "title": "Accept all", "x": 0, "y": 40, "w": 80, "h": 20},
           {"role": "AXButton", "title": "Reject all", "x": 100, "y": 40, "w": 80, "h": 20}]
    screen = " ".join(e["title"] for e in els)
    assert blocker(els, screen, "open the pricing page")["title"] == "Reject all"  # never Accept
    assert blocker(els, screen, "accept the cookies") is None
    news = [{"role": "AXStaticText", "title": "Join our newsletter", "x": 0, "y": 0, "w": 200, "h": 20},
            {"role": "AXButton", "title": "No thanks", "x": 0, "y": 40, "w": 80, "h": 20}]
    assert blocker(news, "Join our newsletter No thanks", "open docs")["title"] == "No thanks"
    assert blocker([{"role": "AXButton", "title": "Skip", "x": 0, "y": 0, "w": 9, "h": 9}], "Skip", "open docs") is None


def test_a_choice_like_the_cheapest_is_never_confirmed_by_the_page_alone():
    from skyhand.live.agent import confirmation

    assert not confirmation(['click @"Place order" -> ok'], "Order placed. Thank you, Ada!", "buy the cheapest headphones")


def test_a_target_written_without_its_at_sign_is_still_a_target():
    asked = []

    async def run():
        a = LiveAgent.__new__(LiveAgent)

        class Find:
            async def find(self, target, **kw):
                asked.append(target)

        class Ring:
            @staticmethod
            def newest():
                return None
        a.resolver, a.refs, a.request, a.user_text = Find(), {}, "press save", ""
        a.perf = type("P", (), {"click_wait_strict_s": 0, "click_wait_loose_s": 0})
        a.s = type("S", (), {"ring": Ring})
        return await a._resolve_line('click "Save"')
    line, err = asyncio.run(run())
    assert asked == ["Save"] and line is None and "could not find" in err
