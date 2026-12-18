"""Single execution strategy (skyhand/live/strategy.py)."""
from skyhand.live import strategy

CHESS = "Hey Sky, open chess dot com. Play against the computer. No sign up."
SHOP = "Hey Sky, open Amazon and search for wireless headphones under one hundred dollars"
YT = "Hey Sky, open YouTube and search for lofi hip hop"


def test_chess_is_act_done():
    st = strategy.plan(CHESS)
    assert st.mode == "act_done" and st.shortcut is not None and st.shortcut.complete


def test_youtube_is_act_done():
    st = strategy.plan(YT)
    assert st.mode == "act_done" and st.shortcut.then


def test_shopping_is_act_then_live():
    st = strategy.plan(SHOP)
    assert st.mode == "act_then_live" and st.shortcut and not st.shortcut.complete


def test_unknown_is_live():
    assert strategy.plan("click the blue button").mode == "live"