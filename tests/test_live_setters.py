import asyncio
import datetime

from skyhand.live.setters import count_shown, day_control, months_shown, wanted_date
from test_live_finish import Judge, session

TODAY = datetime.date(2026, 12, 21)


def e(role, title, x=10, y=10, w=40, h=20, value=""):
    return {"role": role, "title": title, "value": value, "x": x, "y": y, "w": w, "h": h}


def test_dates_are_read_in_the_usual_ways():
    assert wanted_date("2027-03-12") == datetime.date(2027, 3, 12)
    assert wanted_date("March 12", TODAY) == datetime.date(2027, 3, 12)
    assert wanted_date("12 March 2027") == datetime.date(2027, 3, 12)
    assert wanted_date("25/12/2026") == datetime.date(2026, 12, 25)
    assert wanted_date("2") is None


def test_the_calendars_day_is_found_not_the_field():
    day = datetime.date(2027, 3, 12)
    els = [e("AXButton", "Friday, March 12, 2027, departure date."), e("AXButton", "Friday, March 12, 2027", y=300),
           e("AXButton", "Friday, March 12, 2026", y=200)]
    assert day_control(els, day)["y"] == 300
    heads = months_shown([e("AXStaticText", "April 2027", x=600), e("AXStaticText", "March 2027", x=200)])
    assert [d.month for d, _ in heads] == [3, 4]


def test_the_count_between_minus_and_plus_is_read():
    minus, plus = e("AXButton", "Remove adult", x=100), e("AXButton", "Add adult", x=200)
    assert count_shown([minus, e("AXStaticText", "1", x=160), plus], plus, minus, "Adults") == 1
    assert count_shown([e("AXButton", "2 adults", x=0, y=12), plus], plus, None, "Adults") == 2


def test_set_a_count_presses_until_it_shows():
    state = {"n": 1}

    def screen():
        return [e("AXButton", "Remove adult", x=100), e("AXStaticText", str(state["n"]), x=160), e("AXButton", "Add adult", x=200)]

    a, st = session("2 adults", screen(), screen(), Judge())

    async def act(lines):
        for l in lines:
            if l.startswith("click 220"):
                state["n"] += 1
            if l.startswith("click 120"):
                state["n"] -= 1
        st["els"] = screen()
        return [f"{l} (ok)" for l in lines]
    a.s.live_act = act

    async def read(**k):
        return screen()
    a._read_elements = read
    assert asyncio.run(a._set_count("Adults", 3)) == ("set Adults to 3 (2 presses)", "")
    assert state["n"] == 3


def test_set_a_date_turns_the_calendar_and_picks_the_day():
    state = {"month": 1, "picked": None}
    far_next = e("AXButton", "Next", x=1100, y=40)  # another "Next", far from the calendar

    def screen():
        m = state["month"]
        days = [e("AXButton", f"{datetime.date(2027, m, d):%A, %B} {d}, 2027", x=200 + d * 10, y=200) for d in (1, 12, 14)]
        return [e("AXButton", "Check-in", y=10), far_next, e("AXStaticText", f"{datetime.date(2027, m, 1):%B} 2027", x=200, y=100),
                e("AXButton", "Next month", x=420, y=100), *days]

    a, st = session("check in on March 12", screen(), screen(), Judge())

    async def act(lines):
        for l in lines:
            if l == "click 440 110":
                state["month"] += 1
            elif l.startswith("click 3") and l.endswith(" 210"):
                state["picked"] = (state["month"], l)
        return [f"{l} (ok)" for l in lines]
    a.s.live_act = act

    async def read(**k):
        return screen()
    a._read_elements = read

    async def find(desc, wait_s=1.5, strict=False, **kw):
        from skyhand.live.resolve import Found

        return Found(30, 20, "AXButton 'Check-in'", "ax", 1.0, 1.2, role="AXButton", box=(10, 10, 40, 20))
    a.resolver.find = find
    done, why = asyncio.run(a._set_date("Check-in", datetime.date(2027, 3, 12)))
    assert why == "" and state["picked"] == (3, "click 340 210"), (done, why, state)


def test_a_day_named_only_by_its_number_is_taken_under_its_month():
    from skyhand.live.setters import day_under_heading

    els = [e("AXStaticText", "February 2027", x=100, y=100, w=120), e("AXStaticText", "March 2027", x=500, y=100, w=120),
           e("AXButton", "12", x=110, y=200), e("AXButton", "12", x=520, y=200), e("AXStaticText", "12", x=900, y=50)]
    assert day_under_heading(els, datetime.date(2027, 3, 12))["x"] == 520
    assert day_under_heading(els, datetime.date(2027, 5, 12)) is None


def test_unnamed_arrows_beside_the_month_names_are_found():
    from skyhand.live.setters import side_arrows

    heads = [e("AXStaticText", "January 2027", x=300, y=200, w=120), e("AXStaticText", "February 2027", x=700, y=200, w=120)]
    els = heads + [e("AXButton", "", x=900, y=195, w=30, h=30), e("AXButton", "", x=250, y=195, w=30, h=30),
                   e("AXButton", "Done", x=900, y=600, w=60, h=30)]
    assert side_arrows(els, heads, True)[0]["x"] == 900
    assert side_arrows(els, heads, False)[0]["x"] == 250


def test_months_are_read_from_fully_named_days_when_headings_have_no_year():
    els = [e("AXStaticText", "December", x=519, y=303), e("AXButton", "Monday, December 21, 2026", x=419, y=497),
           e("AXButton", "Friday, January 1, 2027", x=899, y=367), e("AXButton", "Next", x=1031, y=438)]
    assert [d.month for d, _ in months_shown(els)] == [12, 1]


def test_a_day_that_lands_in_the_other_date_field_is_not_called_done():
    state = {"departure": ""}

    def screen():
        days = [e("AXButton", f"Sunday, March {d}, 2027".replace("Sunday", datetime.date(2027, 3, d).strftime("%A")),
                  x=200 + d * 10, y=200) for d in (12, 14)]
        return [e("AXTextField", "Departure", y=10, value=state["departure"]), e("AXTextField", "Return", x=100, y=10),
                e("AXStaticText", "March 2027", x=200, y=100), *days]

    a, st = session("return on March 14", screen(), screen(), Judge())

    async def act(lines):
        for l in lines:
            if l == "click 360 210":  # the 14th: this calendar was filling Departure
                state["departure"] = "Sun, Mar 14"
        return [f"{l} (ok)" for l in lines]
    a.s.live_act = act

    async def read(**k):
        return screen()
    a._read_elements = read

    async def find(desc, wait_s=1.5, strict=False, **kw):
        from skyhand.live.resolve import Found

        return Found(120, 20, "AXTextField 'Return'", "ax", 1.0, 1.2, role="AXTextField", box=(100, 10, 40, 20))
    a.resolver.find = find
    done, why = asyncio.run(a._set_date("Return", datetime.date(2027, 3, 14)))
    assert done == "" and "went into 'Departure'" in why and "Set 'Departure'" in why, (done, why)


def test_a_click_at_a_named_control_is_done_by_its_name():
    screen = [e("AXTextField", "Notes", x=100, y=150, w=400, h=200)]
    a, st = session("type the invoice into the notes", screen, screen, Judge())

    async def read(**k):
        return screen
    a._read_elements = read
    asked = []

    async def find(desc, wait_s=1.5, strict=False, **kw):
        from skyhand.live.resolve import Found

        asked.append(desc)
        return Found(300, 250, "AXTextField 'Notes'", "ax", 1.0, 1.0, role="AXTextField", box=(100, 150, 400, 200))
    a.resolver.find = find
    line, why = asyncio.run(a._resolve_line("click 120 170"))
    assert why is None and asked == ["Notes"] and line == "click 300 250", (line, why, asked)
