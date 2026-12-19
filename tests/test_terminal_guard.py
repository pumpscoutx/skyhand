"""Keys never go into a terminal unless the request is about one: typed text plus
Enter runs as a command there (seen in a demo: a browser address typed into a terminal)."""
from skyhand.act.focus import process_name, terminal_refusal

TERMINAL = (101, "Windows PowerShell", 7)
BROWSER = (102, "2048 - Google Chrome", 8)
names = {7: "windowsterminal.exe", 8: "chrome.exe"}.get


def test_keys_into_a_terminal_are_refused_when_the_task_is_elsewhere():
    why = terminal_refusal("type", TERMINAL, "open play2048.co", name_of=names)
    assert why and "terminal" in why and "nothing was typed" in why
    assert terminal_refusal("press", TERMINAL, "play 2048 in Chrome", name_of=names)
    assert terminal_refusal("el_type", TERMINAL, "search for flights", name_of=names)


def test_a_task_about_the_terminal_may_type_there():
    assert terminal_refusal("type", TERMINAL, "open PowerShell and list my files", name_of=names) is None
    assert terminal_refusal("type", TERMINAL, "run git status in the terminal", name_of=names) is None


def test_clicks_and_other_windows_are_not_affected():
    assert terminal_refusal("click", TERMINAL, "open play2048.co", name_of=names) is None  # clicking away is how it leaves
    assert terminal_refusal("type", BROWSER, "open play2048.co", name_of=names) is None
    assert terminal_refusal("type", None, "anything", name_of=names) is None


def test_process_name_of_this_process_is_python():
    import os
    import sys

    name = process_name(os.getpid())
    assert name.startswith("python") if sys.platform == "win32" else name == ""


def test_only_keys_that_leave_the_terminal_pass():
    def why(*keys):
        return terminal_refusal("press", TERMINAL, "open the notes app", name_of=names, keys=keys)

    assert why("cmd") is None and why("option", "tab") is None
    for keys in (("enter",), ("escape",), ("cmd", "v"), ("control", "c"), ("cmd", "r"), ()):
        assert why(*keys)


def test_a_result_is_judged_by_its_outcome_not_by_the_words_typed():
    from skyhand.act.focus import failed

    assert failed("press win (refused: a terminal is in front)") and failed('type "hi" (error: no field)')
    assert failed("click 5 5 (denied: no)") and failed("click 5 5 (skipped: interrupted)")
    assert not failed('type "the error was refused, \\"busy\\"" (ok)') and not failed("click 5 5 (ok)")
