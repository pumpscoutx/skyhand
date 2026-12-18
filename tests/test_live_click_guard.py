"""Strict clicks and navigation guards."""
from skyhand.live.click_guard import (
    CLICK_MIN_SCORE,
    forbid_click,
    forbid_press,
    hit_at_point,
    match_ax_strict,
)


def _btn(title: str, x: int, y: int) -> dict:
    return {"role": "AXButton", "title": title, "label": title, "x": x, "y": y, "w": 80, "h": 24}


def test_ambiguous_targets_are_rejected():
    cands = [_btn("Add to cart", 100, 100), _btn("Add to cart", 400, 100)]
    assert match_ax_strict("Add to cart", cands) is None


def test_clear_target_is_accepted():
    cands = [_btn("Play", 50, 50), _btn("Settings", 200, 50)]
    m = match_ax_strict("Play", cands)
    assert m is not None and m[1] >= CLICK_MIN_SCORE


def test_validate_blocks_composer_combo_for_chat_input():
    from skyhand.live.click_guard import validate_resolved_click
    from skyhand.live.resolve import Found

    combo = {"role": "AXComboBox", "title": "Composer", "x": 100, "y": 50, "w": 160, "h": 28}
    area = {"role": "AXTextArea", "title": "Chat", "x": 80, "y": 600, "w": 400, "h": 120}
    cands = [combo, area]
    f = Found(180, 64, "AXComboBox 'Composer'", "ax", 1.0, 0.95, "AXComboBox")
    assert validate_resolved_click("chat input", f, cands, "type in this chat")


def test_hit_at_point_matches_label():
    cands = [_btn("Play game", 60, 60)]
    assert hit_at_point(cands, 100, 72, "Play game")
    assert not hit_at_point(cands, 400, 400, "Play game")


def test_new_tab_blocked_without_asking():
    assert forbid_press("press ctrl+t", "open youtube")
    assert not forbid_press("press ctrl+t", "open a new tab in chrome")


def test_new_chat_blocked_when_typing_in_chat():
    assert forbid_click("New Chat", "type hello in this same chat")
    assert not forbid_click("chat input", "type hello in this same chat")