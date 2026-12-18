"""Long requests delegate to the planner (skyhand/live/delegate.py)."""
from skyhand.live.delegate import should_delegate


def test_short_requests_stay_in_live_mode():
    assert not should_delegate("open youtube")
    assert not should_delegate("book a table for four on friday at 7:30 pm under Ada")


def test_multi_step_requests_delegate():
    t = ("Check the docs for the default port. Then book a table for 4 on Friday at 7:30 pm "
         "under Ada. Then buy the cheapest headphones with express delivery.")
    assert should_delegate(t)