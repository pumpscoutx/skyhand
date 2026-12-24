"""Searching the page in front: its address was opened with the words "Page address:" before it, which a browser
looks up on the web instead."""
from skyhand.live import shortcuts


def test_a_search_here_uses_the_page_in_front_without_opening_it_again():
    sc = shortcuts.plan("search this site for lamps", "Page address: https://shop.example/home")
    assert sc.url == "https://shop.example/home"
    assert sc.here and sc.then[0] == shortcuts.SEARCH_FIELD


def test_a_search_somewhere_else_is_opened():
    assert not shortcuts.plan("search the web for lamps", "Page address: https://shop.example/home").here


def test_only_a_page_address_and_no_address_at_all_gives_no_shortcut():
    assert shortcuts.plan("search this site for lamps", "Page address: ") is None
