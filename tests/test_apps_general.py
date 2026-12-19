"""A running app is recognised by what its program or window calls itself, not from a list."""
from skyhand.act.apps import is_window_of, named


def test_a_window_is_known_by_its_program_or_its_title():
    assert is_window_of("Quill", "Minutes - Quill", "")
    assert is_window_of("Quill", "Quill", "")
    assert is_window_of("Quill", "Minutes", "Acme Quill")  # the program's own description
    assert not is_window_of("Quill", "How to use Quill - Acme Browser", "Acme Browser")
    assert is_window_of("Quill", "Minutes", "Acme Quill Host")
    assert not is_window_of("Draw", "Withdraw", "")
    assert not is_window_of("", "", "")


def test_a_short_name_means_an_app_only_when_one_fits():
    two = [("Acme Draw", "1"), ("Acme Paint", "2"), ("Other Paint", "3")]
    assert named("draw", two) == "Acme Draw"
    assert named("acme", two) is None and named("paint", two) is None
    assert named("acmedraw", two) == "Acme Draw"
    assert named("draw", []) is None
