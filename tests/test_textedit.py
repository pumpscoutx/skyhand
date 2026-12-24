"""The pill's text box edits like any chat box."""
from skyhand.desktop.textedit import LineEdit


def test_typing_in_the_middle_and_moving_by_words():
    e = LineEdit("open notepad")
    e.home()
    e.right(word=True)
    e.insert("my ")
    assert e.text == "open my notepad"
    e.end()
    e.left(word=True)
    assert e.caret == len("open my ")


def test_shift_selects_and_typing_replaces_the_selection():
    e = LineEdit("open notepad")
    e.end()
    e.left(word=True, select=True)
    assert e.selected() == "notepad"
    e.insert("chrome")
    assert e.text == "open chrome"


def test_cut_paste_undo_redo():
    e = LineEdit("send it to Sam")
    e.select_all()
    got = e.cut()
    assert got == "send it to Sam" and e.text == ""
    e.insert("line one\nline two")  # pasted lines join on one line
    assert e.text == "line one line two"
    e.undo()
    assert e.text == ""
    e.undo()
    assert e.text == "send it to Sam"
    e.redo()
    assert e.text == ""


def test_backspace_and_delete_by_character_and_word():
    e = LineEdit("click the blue button")
    e.backspace(word=True)
    assert e.text == "click the blue "
    e.home()
    e.delete(word=True)
    assert e.text == "the blue "
    e.delete()
    assert e.text == "he blue "


def test_an_arrow_collapses_a_selection_to_its_side():
    e = LineEdit("hello world")
    e.select_all()
    e.left()
    assert e.caret == 0 and e.selection() is None
    e.select_word(8)
    assert e.selected() == "world"
    e.right()
    assert e.caret == len("hello world")


def test_a_click_places_the_caret_and_a_drag_selects():
    e = LineEdit("hello world")
    e.place(2)
    e.place(7, select=True)
    assert e.selected() == "llo w"
