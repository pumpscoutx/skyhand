"""Long requests delegate to the planner (skyhand/live/delegate.py)."""
from skyhand.live.delegate import should_delegate


def test_short_requests_stay_in_live_mode():
    assert not should_delegate("open youtube")
    assert not should_delegate("book a table for four on friday at 7:30 pm under Ada")


def test_multi_step_requests_delegate():
    t = ("Check the docs for the default port. Then book a table for 4 on Friday at 7:30 pm "
         "under Ada. Then buy the cheapest headphones with express delivery.")
    assert should_delegate(t)


def test_research_and_bench_long_wording_delegate():
    assert should_delegate(
        "Check the docs for the default port. Then book a table for 4 people on Friday at 7:30 pm "
        "under the name Ada with a window seat and the note birthday dinner. Then buy the cheapest "
        "headphones with express delivery for Ada Lovelace, email ada@example.com. Finally tell me "
        "the default port."
    )
    assert should_delegate("Find three genuine wireless headphones and compare battery life then buy the best one")