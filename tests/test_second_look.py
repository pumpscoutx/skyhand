"""Before "not done" is believed, the details are gone through: correct work was turned down by a bare number."""
import asyncio

from skyhand.live import second_look as sl


def test_names_stay_beside_their_prices_and_old_field_values_are_left_out():
    seen = "\n".join(["AXStaticText 'Lamp Uno'", "AXStaticText '$12.00'", "AXPopUpButton 'Guests' = '2'", "AXStaticText 'Lamp Due'",
                      "AXStaticText '$9.00'", "Lamp Uno", "Order placed."])
    assert sl.pages(seen).splitlines() == ["Lamp Uno", "$12.00", "Lamp Due", "$9.00", "Order placed."]


def test_the_verdict_is_read_from_the_reply():
    assert sl.verdict("port, 8123, ok\nCOMPLETE") == (True, "")
    assert sl.verdict("**COMPLETE**\nThe port is 8123.") == (True, "")
    assert sl.verdict("delivery, Standard, NOT\n**MISSING:** express delivery") == (False, "express delivery")
    assert sl.verdict("COMPLETE so far\nMISSING: the note") == (False, "the note")
    assert sl.verdict("cut off in the mid") == (None, "")


def test_no_answer_changes_nothing():
    class Broken:
        async def stream(self, *a, **k):
            raise ConnectionError
            yield ""

    assert asyncio.run(sl.look(Broken(), "evidence")) == (None, "")


def test_a_form_the_page_took_is_checked_by_its_steps_not_by_what_the_page_repeats():
    from skyhand.live.agent import sent_and_confirmed

    ask = "Book a room for 2 under the name Zed with a note: late arrival"
    assert sent_and_confirmed(ask, "Booked: 2 guests, Monday.")
    assert not sent_and_confirmed(ask, "Booked before? Error: the name is required")
    assert not sent_and_confirmed(ask, "Choose a day")
    assert not sent_and_confirmed("Turn on the big lamp", "Settings saved")
