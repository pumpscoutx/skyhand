import asyncio
import datetime

from skyhand.live.facts import contradictions, wanted
from test_live_finish import Judge, session

TODAY = datetime.date(2026, 12, 21)


def ctl(role, title, value="", y=10):
    return {"role": role, "title": title, "value": value, "x": 10, "y": y, "w": 80, "h": 20}


def test_the_requests_facts_are_read_without_a_model():
    f = wanted("a hotel for 2 adults and one child from Friday March 12 to Sunday March 14", TODAY)
    assert f.people == {"adults": 2, "children": 1, "total": 3}
    assert f.days == {(3, 12), (3, 14)}
    assert wanted("a new picture 800 by 600 pixels", TODAY).size == (800, 600)
    assert not wanted("open the news", TODAY)
    assert wanted("a room 4 x 3 m", TODAY).size is None  # (a size in metres is not a picture's)


def test_words_added_later_replace_the_count():
    assert wanted("flights for 2 adults\nAlso: make it 3 adults", TODAY).people == {"adults": 3, "total": 3}


def test_a_control_that_disagrees_is_named():
    f = wanted("plan a trip for 2 adults on Friday March 12, back Sunday March 14", TODAY)
    els = [ctl("AXButton", "Number of travelers. Current number of travelers is 3."),
           ctl("AXButton", "Friday, January 1, 2027, departure date.", y=40),
           ctl("AXStaticText", "Sleeps 4 adults", y=70),               # a description, not a choice
           ctl("AXButton", "Friday, March 5, 2027", y=100)]           # a calendar day, not a field
    wrong = contradictions(f, els)
    assert len(wrong) == 2
    assert "3 total" in wrong[0] and "Jan 1" in wrong[1]


def test_what_agrees_or_isnt_shown_says_nothing():
    f = wanted("2 adults, March 12 to March 14, 800 by 600", TODAY)
    els = [ctl("AXButton", "2 adult passengers"), ctl("AXButton", "Fri, Mar 12, departure", y=40),
           ctl("AXTextField", "Width", "800", y=70), ctl("AXTextField", "Height", "600", y=100)]
    assert contradictions(f, els) == []
    assert contradictions(f, [ctl("AXTextField", "Width", "1280")]) == ["width shows 1280, the request says 800"]


def test_the_mismatch_comes_with_the_act_and_finishing_waits_once():
    els = [ctl("AXButton", "3 adult passengers")]
    a, _ = session("find flights for 2 adults", els, els, Judge())
    r = asyncio.run(a.tool_act(['click @"3 adult passengers"']))
    assert "shows 3 adults, the request says 2" in r["mismatch"]
    again = asyncio.run(a.tool_act(['click @"3 adult passengers"']))
    assert "mismatch" not in again  # (said once)
    first = asyncio.run(a.tool_finish(summary="Found flights", answer="Found flights"))
    assert first["status"] == "not_done" and "disagrees" in first["why"]


def test_text_glued_in_front_of_what_was_typed_is_named():
    from skyhand.live.facts import leftovers

    box = ctl("AXComboBox", "Search for places, hotels and more", "AnconaParis Eiffel Tower")
    assert "held 'Ancona'" in leftovers(["Paris Eiffel Tower"], [box])[0]
    done = ctl("AXComboBox", "Where to?", "Paris, France")       # a suggestion completed it: fine
    spaced = ctl("AXTextField", "Note", "Hello Paris Eiffel Tower")  # a word of its own: left alone
    assert leftovers(["Paris"], [done]) == [] and leftovers(["Paris Eiffel Tower"], [spaced]) == []
    assert leftovers(["Paris Eiffel Tower"], [box], "append it to the end") == []


def test_the_leftover_comes_with_the_act():
    box = ctl("AXComboBox", "Search", "AnconaParis Eiffel Tower")
    a, _ = session("hotels near the Eiffel Tower", [box], [box], Judge())
    r = asyncio.run(a.tool_act(['click @"Search"', 'type "Paris Eiffel Tower"']))
    assert "held 'Ancona'" in r.get("mismatch", "")


def test_a_weekday_beside_its_date_adds_no_other_day():
    f = wanted("a flight on Friday March 12, back on Sunday March 14", TODAY)
    assert f.days == {(3, 12), (3, 14)}


def test_a_fields_hint_with_dots_is_not_a_menu_command():
    box = ctl("AXTextField", "Start typing your notes…")
    a, _ = session("write a note", [box], [box], Judge())
    line, why = asyncio.run(a._resolve_line('click @"Start typing your notes…"'))
    assert line is not None, why


CV = "Name: Lena Varga\nPhone: 0712345678\nDate of birth: 14 March 1994\nAddress: 12 Garden Lane\nSkills: English"


def lab(title, y):
    return {"role": "AXStaticText", "title": title, "x": 10, "y": y, "w": 90, "h": 20}


def box(value, y, title=""):
    return {"role": "AXTextField", "title": title, "value": value, "x": 120, "y": y, "w": 200, "h": 20}


def test_a_field_the_source_has_a_value_for_is_named_while_empty():
    from skyhand.live.facts import unfilled

    els = [lab("Mobile Number", 10), box("0712345678", 10), lab("Current Address", 50), box("", 50),
           lab("Date of Birth", 90), box("14 Mar 1994", 90), lab("State", 130), box("", 130)]
    left = unfilled("fill in the form with my details from the CV", CV, els)
    assert left == ["Address (the source says '12 Garden Lane')"]   # State: the CV has none, so not asked
    assert unfilled("read my CV", CV, els) == []                     # not asked to fill anything


def test_finishing_waits_for_an_empty_field_once():
    els = [lab("Address", 50), box("", 50)]
    a, _ = session("fill in the form with my details from the CV", els, els, Judge())
    a.seen_text = CV
    r = asyncio.run(a.tool_finish(summary="Filled", answer="Filled the form"))
    assert r["status"] == "not_done" and "Address" in r["why"]


def test_a_held_back_submit_is_not_clicked_nor_entered():
    from skyhand.live.click_guard import held_back

    req = "fill in the form with my details, but don't submit it"
    assert "not to submit" in held_back(req, button="'Submit'")
    assert "Enter in this box" in held_back(req, enter_in_field=True)
    assert held_back(req, button="'Subjects'") == ""
    assert held_back("fill in the form and submit it", button="'Submit'") == ""
    assert "not to book" in held_back("find a hotel, don't book anything", button="Book now")


def test_enter_after_typing_in_a_box_is_held_back():
    field = {"role": "AXTextField", "title": "Subjects", "value": "", "x": 10, "y": 10, "w": 200, "h": 20}
    a, _ = session("fill in the form from my CV but don't submit it", [field], [field], Judge())

    async def find(desc, wait_s=1.5, strict=False, **kw):
        from skyhand.live.resolve import Found

        return Found(110, 20, "AXTextField 'Subjects'", "ax", 1.0, 1.2, role="AXTextField", box=(10, 10, 200, 20))
    a.resolver.find = find
    r = asyncio.run(a.tool_act(['click @"Subjects"', 'type "English"', "press enter"]))
    assert not r["ok"] and "Enter in this box" in r["error"]


def test_a_total_or_a_price_for_two_is_worked_out_not_missing():
    from skyhand.live.agent import worked_out

    req = "plan a trip for 2 adults: flight, hotel for 2 nights, and a Louvre ticket. tell me each price and the total"
    claimed = ["230", "232", "44", "506"]
    assert worked_out(claimed, ["230", "232"], req, "Louvre ticket €22 per adult") == {"44", "506"}
    assert worked_out(["999"], ["230", "232"], req) == set()  # a number from nowhere stays missing


def test_enter_in_a_search_is_fine_when_only_booking_is_forbidden():
    from skyhand.live.click_guard import held_back

    assert held_back("find a hotel near the tower, don't book or pay anything", enter_in_field=True) == ""
