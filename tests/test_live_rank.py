"""The most or the least of a list is compared by Skyhand, over the whole page."""
from skyhand.live.rank import amount, ranking

PAGE = "\n".join(f"Story {c}\n{c} points by someone 2 hours ago | hide | {n} comments" for c, n in
                 (("10", "350"), ("11", "12"), ("12", "1,204"), ("13", "692")))


def test_the_most_comments_wherever_it_is_on_the_page():
    r = ranking(PAGE, "open the story with the most comments")
    assert r.index("1,204 comments") < r.index("692 comments") < r.index("350 comments") and "Story 12" in r


def test_the_cheapest():
    r = ranking("Ferry A\n€ 52\nFerry B\n€44.50\nFerry C\n€1.049,00", "what is the cheapest ferry")
    assert r.index("€44.50") < r.index("€ 52") and "Ferry B" in r


def test_nothing_to_compare():
    assert not ranking(PAGE, "open the second story")
    assert not ranking("Only 3 comments", "the most comments")
    assert not ranking("", "the cheapest")


def test_amounts():
    assert [amount(t) for t in ("1,204", "1.204", "12.5k", "44.50", "1.049,00", "3M", "7")] == \
        [1204, 1204, 12500, 44.5, 1049, 3e6, 7]


def test_a_better_price_on_the_page_is_pointed_out():
    from skyhand.live.rank import better_than

    page = "From 44 euros. Direct with Blue, leaves at 4:45 PM today\nFrom 40 euros. Direct with Blue, leaves at 6:50 PM today\nBags from 52 euros"
    ask = "the cheapest direct one after 2 pm and its price"
    assert better_than(page, ask, "Blue, 4:45 PM, €44").startswith("40 (in: From 40 euros. Direct with Blue, leaves at 6:50")
    assert not better_than(page, ask, "Blue, 6:50 PM, €40") and not better_than(page, "what does it cost?", "€44")
    assert better_than(page, "the most expensive price", "€44").startswith("52")


def test_an_answer_with_several_prices_is_not_compared():
    from skyhand.live.rank import better_than

    assert not better_than("From 27 euros", "the cheapest flight and the cheapest hotel", "flight €84, hotel €117")
