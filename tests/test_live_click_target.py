"""Precise click targeting (tab close, dismiss controls)."""
from skyhand.live.click_target import (
    click_point,
    close_button_in,
    grounding_crop_bbox,
    match_message_field,
    match_tab_close,
    pick_for_click,
    wants_type_in_place,
)


def _tab(title: str, x: int, y: int, w: int = 200, h: int = 32) -> dict:
    return {"role": "AXTab", "title": title, "label": title, "x": x, "y": y, "w": w, "h": h}


def _btn(title: str, x: int, y: int, w: int = 16, h: int = 16) -> dict:
    return {"role": "AXButton", "title": title, "label": title, "x": x, "y": y, "w": w, "h": h}


def test_close_tab_clicks_tab_x_not_centre():
    tab = _tab("Example docs", 100, 10, w=220)
    close = _btn("", 296, 14, w=18, h=18)
    cands = [tab, close, _btn("Settings", 400, 400)]
    m = pick_for_click("close tab", cands, strict=True)
    assert m is not None
    c, _ = m
    assert c["role"] == "AXButton"
    x, y = click_point("close tab", c)
    assert x > tab["x"] + tab["w"] - 30
    assert abs(y - (tab["y"] + tab["h"] / 2)) < 12


def test_wide_tab_close_intent_uses_right_edge_when_no_button_node():
    tab = _tab("News", 50, 8, w=180)
    m = match_tab_close("close this tab", [tab])
    assert m is not None
    c, _ = m
    x, y = click_point("close this tab", c)
    assert x >= tab["x"] + tab["w"] - 20
    assert y == int(tab["y"] + tab["h"] / 2)


def test_close_button_in_finds_child_on_tab():
    tab = _tab("Mail", 0, 0, w=160)
    close = _btn("Close", 142, 6, w=14, h=14)
    assert close_button_in(tab, [tab, close]) is close


def test_popup_scopes_accept_not_background_duplicate():
    modal = {"role": "AXGroup", "title": "Cookie consent dialog", "x": 300, "y": 200, "w": 400, "h": 220}
    accept_bg = _btn("Accept", 100, 500, w=90, h=28)
    accept_pop = _btn("Accept", 380, 360, w=90, h=28)
    cands = [modal, accept_bg, accept_pop]
    m = pick_for_click("Accept", cands, strict=True)
    assert m is not None and m[0] is accept_pop


def test_row_container_refines_to_inner_button():
    row = {"role": "AXCell", "title": "Pulse Mini", "x": 10, "y": 100, "w": 400, "h": 80}
    cart = _btn("Add to cart", 320, 120, w=80, h=24)
    m = pick_for_click("Add to cart near Pulse Mini", [row, cart], strict=True)
    assert m is not None and m[0] is cart


def test_reply_under_this_post_picks_reply_not_share():
    def row(y: int):
        return [
            {"role": "AXStaticText", "title": f"Post at {y}", "x": 50, "y": y, "w": 420, "h": 36},
            _btn("Reply", 60, y + 70),
            _btn("Share", 130, y + 70),
            _btn("Like", 200, y + 70),
        ]

    cands = row(80) + row(380)
    m = pick_for_click("reply under this post", cands, strict=True)
    assert m is not None
    c, _ = m
    assert c["title"] == "Reply"
    assert c["y"] < 200  # top post, not the lower one


def test_grounding_crop_bbox_covers_toolbar():
    cands = [
        {"role": "AXStaticText", "title": "Hello", "x": 50, "y": 80, "w": 400, "h": 30},
        _btn("Reply", 60, 150),
        _btn("Share", 130, 150),
    ]
    box = grounding_crop_bbox("reply under this post", cands, 1280, 800)
    assert box is not None
    x, y, w, h = box
    assert x <= 60 and y <= 80 and x + w >= 180 and y + h >= 170


def test_reply_near_post_snippet():
    cands = [
        {"role": "AXStaticText", "title": "Cats are great", "x": 40, "y": 100, "w": 400, "h": 30},
        _btn("Reply", 50, 170),
        _btn("Share", 120, 170),
        {"role": "AXStaticText", "title": "Dogs run fast", "x": 40, "y": 300, "w": 400, "h": 30},
        _btn("Reply", 50, 370),
        _btn("Share", 120, 370),
    ]
    m = pick_for_click("reply near Cats are great", cands, strict=True)
    assert m is not None and m[0]["title"] == "Reply" and m[0]["y"] == 170


def test_icon_intent_prefers_small_control():
    bar = {"role": "AXGroup", "title": "toolbar", "x": 0, "y": 0, "w": 500, "h": 40}
    gear = _btn("Settings", 460, 8, w=20, h=20)
    m = pick_for_click("settings icon", [bar, gear], strict=True)
    assert m is not None and m[0] is gear


def test_composer_targets_message_area_not_model_menu():
    cands = [
        {"role": "AXComboBox", "title": "Composer", "x": 100, "y": 50, "w": 160, "h": 28},
        _btn("New Chat", 20, 50, w=80, h=28),
        {"role": "AXTextArea", "title": "", "x": 80, "y": 600, "w": 400, "h": 120, "focused": True},
    ]
    m = pick_for_click("chat input", cands, strict=True)
    assert m is not None and m[0]["role"] == "AXTextArea"


def test_new_chat_never_picked_for_message_field():
    from skyhand.live.click_target import click_blocked_for_target

    new_chat = _btn("New Chat", 20, 50, w=80, h=28)
    assert click_blocked_for_target("message field", new_chat, request="type hello in this chat")
    cands = [new_chat, {"role": "AXTextArea", "title": "Chat", "x": 50, "y": 500, "w": 500, "h": 100}]
    m = pick_for_click("message field", cands, strict=True)
    assert m is not None and m[0]["role"] == "AXTextArea"


def test_type_in_this_same_chat():
    assert wants_type_in_place("type hello in this same chat")
    cands = [
        _btn("New Chat", 10, 10, w=90, h=28),
        {"role": "AXTextArea", "title": "Chat", "x": 50, "y": 500, "w": 500, "h": 100, "focused": True},
    ]
    m = match_message_field("type hello in this same chat", cands)
    assert m is not None and m[0]["role"] == "AXTextArea"