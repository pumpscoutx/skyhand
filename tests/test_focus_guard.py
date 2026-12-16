"""Clicks and keys only go to the app Skyhand looked at."""
import asyncio

from skyhand.act.focus import blocked

CALC = (1, "Calculator", 100)
CHAT = (2, "Community chat - Google Chrome", 200)


def test_actions_go_through_when_the_same_app_is_in_front():
    assert blocked(CALC, CALC) is None
    assert blocked(CALC, (9, "Save as", 100)) is None  # a dialog of the same app


def test_actions_are_refused_when_another_app_took_the_front():
    why = blocked(CALC, CHAT)
    assert why and "Community chat" in why and "wasn't done" in why


def test_an_app_our_own_action_brought_forward_is_fine():
    notepad = (3, "Untitled - Notepad", 300)
    assert blocked(CALC, notepad, own=notepad) is None


def test_our_own_click_does_not_excuse_a_different_app_appearing_later():
    # The test page closed; our click landed on whatever was under it, and that is not
    # what our action left in front a moment ago (the page's browser): refused.
    page = (4, "Gearbox shop - Edge", 400)
    assert blocked(page, CHAT, own=page)


def test_nothing_is_checked_where_the_front_window_is_unknown():
    assert blocked(None, CHAT) is None
    assert blocked(CALC, None) is None


def test_the_brain_refuses_typing_into_an_app_that_jumped_in_front():
    from test_brain import make

    brain, _, backend, _ = make('type "12*34"\ndone "typed"\n', dry_run=False)
    brain.ring.newest().meta["front"] = CALC
    brain.front = lambda: CHAT
    asyncio.run(brain.run("work out 12 times 34"))
    assert any("refused" in c and "Community chat" in c for c in brain.confirmed)
    assert not backend.posted  # nothing was typed


def test_the_brain_refuses_a_click_when_the_window_it_saw_is_gone():
    from test_brain import make

    brain, _, backend, _ = make('click 500 500\ndone "clicked"\n', dry_run=False)
    brain.ring.newest().meta["front"] = (4, "Gearbox shop - Edge", 400)
    brain.front = lambda: CHAT
    asyncio.run(brain.run("buy it"))
    assert not backend.posted


def test_typing_into_the_app_our_click_opened_is_allowed():
    from test_brain import make

    notepad = (3, "Untitled - Notepad", 300)
    fronts = iter([(1, "Desktop", 10)])  # the click's check sees the desktop; after it, Notepad
    brain, _, backend, _ = make('click 500 500\ntype "hello"\ndone "typed"\n', dry_run=False)
    brain.ring.newest().meta["front"] = (1, "Desktop", 10)
    brain.front = lambda: next(fronts, notepad)
    asyncio.run(brain.run("type hello"))
    assert not any("refused" in c for c in brain.confirmed)
