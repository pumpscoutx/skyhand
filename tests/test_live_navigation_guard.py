"""Live act guards: valid addresses, no address-bar loops after shortcuts."""
from skyhand.live.agent import looks_like_address


def test_looks_like_address_rejects_typos_and_search_queries():
    assert looks_like_address('type "https://www.amazon.com"')
    assert looks_like_address('type "amazon.com"')
    assert not looks_like_address('type "amazonlcom"')
    assert not looks_like_address('type "openchest.com"')
    assert looks_like_address('type "chess.com"')
    assert not looks_like_address('type "wireless headphones"')
    assert not looks_like_address('type "lofi hip hop"')
    assert looks_like_address('type "amazon.com/s?k=headphones"')
    assert looks_like_address('type "127.0.0.1:5000/search.html"')