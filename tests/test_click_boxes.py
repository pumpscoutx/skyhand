from skyhand.act.uia_win import CLICK_BOX, Element, name_click_boxes


def el(role, name, x, y, w, h, actionable=False):
    return Element(role, name, "", x, y, w, h, True, actionable)


def page():  # read from Chrome: <div onclick> days, a delegated listener on the calendar, a page-wide one
    return [el("document", "probe page", 0, 109, 1920, 912), el("text", "March 2027", 10, 135, 1900, 48),
            el(CLICK_BOX, "", 0, 109, 1920, 912), el(CLICK_BOX, "", 10, 209, 1900, 85),
            el(CLICK_BOX, "", 10, 255, 65, 39), el("text", "11", 17, 263, 20, 23),
            el(CLICK_BOX, "", 75, 255, 65, 39), el("text", "12", 82, 263, 21, 23),
            el("text", "13 (no handler)", 147, 217, 68, 69),
            el("text", "Price 12 euros", 10, 313, 115, 23),
            el("button", "Real button", 174, 356, 105, 28, True),
            el(CLICK_BOX, "", 10, 406, 1900, 24), el("image", "Settings icon", 10, 406, 124, 24),
            el("text", "Settings", 133, 406, 71, 23)]


def test_a_clickable_day_is_a_button_and_a_price_stays_text():
    out = name_click_boxes(page())
    by = {(e.role, e.name): e for e in out}
    assert ("button", "12") in by and ("text", "12") not in by
    assert (by["button", "12"].x, by["button", "12"].w) == (75, 65)  # the box, not just the digits
    assert ("text", "Price 12 euros") in by and ("text", "13 (no handler)") in by  # nothing makes these clickable
    assert ("button", "Settings") in by
    assert not any(e.role == CLICK_BOX for e in out)
    assert not any(e.role == "button" and e.w >= 1900 and e.h >= 85 for e in out)  # not the calendar or the page
