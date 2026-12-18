"""launch "App": open an installed app in one step, and before the first model turn
when the request plainly starts with one."""
import asyncio

import pytest

from skyhand.act import apps
from skyhand.commands import MUTATING, Rejected, parse_line

APPS = [("Notepad", "Microsoft.WindowsNotepad!App"), ("Notepad++ Uninstall", "npp-u"), ("Notepad++", "npp"),
        ("Calculator", "Calc!App"), ("Microsoft Edge", "MSEdge"), ("Settings", "settings!App"),
        ("File Explorer", "Microsoft.Windows.Explorer"), ("Google Chrome", "Chrome")]


@pytest.fixture
def windows_apps(monkeypatch):
    monkeypatch.setattr(apps, "IS_WINDOWS", True)
    monkeypatch.setattr(apps, "IS_MAC", False)
    monkeypatch.setattr(apps, "_apps", list(APPS))
    launched = []
    monkeypatch.setattr(apps.subprocess, "Popen", lambda args, **kw: launched.append(args))
    monkeypatch.setattr(apps, "_top_windows", lambda: {1, 2})
    monkeypatch.setattr(apps, "_foreground", lambda: 1)
    monkeypatch.setattr(apps, "wait_in_front", lambda before, was, name="": True)
    monkeypatch.setattr(apps, "_focus_running", lambda name: None)
    return launched


def test_the_line_parses_and_counts_as_an_action():
    cmd = parse_line('launch "Notepad"')
    assert cmd.verb == "launch" and cmd.args == {"text": "Notepad"} and "launch" in MUTATING
    assert parse_line('open_app "Paint"').verb == "launch"
    assert isinstance(parse_line('launch ""'), Rejected)


def test_names_people_say_find_the_right_app():
    assert apps.find("notepad", APPS) == ("Notepad", "Microsoft.WindowsNotepad!App")
    assert apps.find("edge", APPS)[0] == "Microsoft Edge"  # spoken alias
    assert apps.find("chrome", APPS)[0] == "Google Chrome"
    assert apps.find("files", APPS)[0] == "File Explorer"
    assert apps.find("notepad++", APPS)[0] == "Notepad++"  # never the uninstaller
    assert apps.find("spotify", APPS) is None


def test_launch_opens_through_the_start_menu(windows_apps):
    assert apps.launch("calculator") == "Calculator"
    assert windows_apps == [["explorer.exe", "shell:AppsFolder\\Calc!App"]]
    with pytest.raises(LookupError, match="Spotify"):
        apps.launch("Spotify")


@pytest.mark.parametrize("task, app", [
    ("Open Notepad and write a thank you note", "Notepad"), ("hey Skyhand, open the calculator", "Calculator"),
    ("please open file explorer.", "File Explorer"), ("Start Microsoft Edge then go to github", "Microsoft Edge"),
    ("open the contact form", None), ("open my email", None), ("fill in the form", None),
    ("open note", None),  # only an exact name: no guessing before the model has looked
])
def test_quick_target(windows_apps, task, app):
    assert apps.quick_target(task) == app


def test_quick_target_never_waits_for_the_app_list(monkeypatch):
    monkeypatch.setattr(apps, "IS_WINDOWS", True)
    monkeypatch.setattr(apps, "_apps", None)
    assert apps.quick_target("open notepad") is None


def test_the_app_opens_before_the_first_model_turn(windows_apps):
    from test_brain import make

    brain, provider, backend, _ = make('done "opened"\n')
    brain.executor.live = True
    result = asyncio.run(brain.run("open notepad and write hello"))
    assert windows_apps == [["explorer.exe", "shell:AppsFolder\\Microsoft.WindowsNotepad!App"]]
    assert brain.confirmed[0].startswith('launch "Notepad" (ok')
    assert result.timings[0].command == 'launch "Notepad"'
    first_turn = "\n".join(m.content for m in provider.calls[0]["messages"])
    assert "Already done before this turn: opened Notepad" in first_turn


def test_preview_shows_the_step_without_opening_anything(windows_apps):
    from test_brain import make

    brain, *_ = make('done "opened"\n', dry_run=True)
    asyncio.run(brain.run("open notepad"))
    assert windows_apps == [] and brain.confirmed[0].startswith('launch "Notepad"')


def test_a_web_page_cannot_launch_apps():
    from skyhand.browser.lane import BrowserExecutor

    assert BrowserExecutor.can_launch is False


def test_a_newly_connected_model_is_warmed_at_once(monkeypatch):
    from skyhand.providers import _http

    warmed = []

    async def fake_prewarm(url):
        warmed.append(url)

    monkeypatch.setattr(_http, "prewarm", fake_prewarm)
    url = ["https://a.example/v1"]

    async def run():
        task = asyncio.create_task(_http.keep_warm(lambda: url[0], every_s=60, look_s=0.01))
        await asyncio.sleep(0.05)
        url[0] = "https://b.example/v1"  # the user connects another model
        await asyncio.sleep(0.05)
        task.cancel()

    asyncio.run(run())
    assert warmed == ["https://a.example/v1", "https://b.example/v1"]


def test_words_that_arrive_before_the_run_starts_become_the_task():
    from skyhand.brain.loop import Brain

    b = Brain.__new__(Brain)
    b.transcript, b.feedback, b.task_from_partial = [], [], True
    b.speaking = True
    import asyncio as _a
    b._said = _a.Event()
    b.add_utterance("open notepad and write hello from skyhand", final=True)
    assert b._fuller == "open notepad and write hello from skyhand"


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_launch_waits_for_the_new_window_to_be_in_front():
    clock = _Clock()
    seq = iter([5, 5, 5, 9])  # your file's window stays in front a moment, then the new window
    assert apps.wait_in_front({5, 6}, 5, front=lambda: next(seq, 9), sleep=clock.sleep, clock=clock)
    assert clock.t >= apps.SETTLE_S  # and a moment more before anything is typed


def test_a_restored_old_window_in_front_is_not_enough():
    clock = _Clock()
    # Only windows that were already open come forward: wait the whole time, and report
    # the app as not in front only if nothing changed at all.
    assert not apps.wait_in_front({5, 6}, 5, timeout=1.0, front=lambda: 5, sleep=clock.sleep, clock=clock)
    assert clock.t >= 1.0
    clock2 = _Clock()
    assert apps.wait_in_front({5, 6}, 5, timeout=1.0, front=lambda: 6, sleep=clock2.sleep, clock=clock2)  # already open, came forward


def test_a_launch_whose_window_never_comes_forward_is_reported(monkeypatch):
    monkeypatch.setattr(apps, "IS_WINDOWS", True)
    monkeypatch.setattr(apps, "IS_MAC", False)
    monkeypatch.setattr(apps, "_apps", [("Notepad", "Microsoft.WindowsNotepad!App")])
    monkeypatch.setattr(apps.subprocess, "Popen", lambda args, **kw: None)
    monkeypatch.setattr(apps, "_top_windows", lambda: {1})
    monkeypatch.setattr(apps, "_foreground", lambda: 1)
    monkeypatch.setattr(apps, "wait_in_front", lambda before, was, name="": False)
    monkeypatch.setattr(apps, "_focus_running", lambda name: None)
    with pytest.raises(TimeoutError, match="don't launch it again"):
        apps.launch("notepad")


def test_a_store_app_reusing_its_host_window_counts_once_it_is_in_front():
    clock = _Clock()
    seq = iter([5, 7])  # 7 existed before (the reused host window), now in front titled "Calculator"
    assert apps.wait_in_front({5, 7}, 5, front=lambda: next(seq, 7), sleep=clock.sleep, clock=clock,
                              name="Calculator", title=lambda h: "Calculator" if h == 7 else "X - Chrome")
    assert clock.t < 1.5  # right away, not after the whole wait
