"""A second look at a longer request, side by side: never waited for, given once with a step's result."""
import asyncio
import sys

import pytest

from skyhand.live import planner
from skyhand.live.agent import LiveAgent


def test_only_requests_with_several_parts_get_a_plan():
    assert not planner.worth_planning("pause the video")
    assert not planner.worth_planning("open the second result")
    assert planner.worth_planning("sort all the files in this folder into three new folders called Pictures, Documents and Music")
    assert planner.worth_planning("compare the prices of these two laptops and tell me which one is cheaper and by how much")


def test_only_the_numbered_steps_are_kept():
    said = "Sure, here is the plan:\n1. goto \"https://example.org/a\"\n2) note \"the year\"\nThat's it.\n3. read"
    assert planner.tidy(said) == '1. goto "https://example.org/a"\n2) note "the year"\n3. read'


class Provider:
    def __init__(self, text, delay=0.0):
        self.text, self.delay = text, delay

    async def stream(self, messages, max_tokens=0, **kw):
        await asyncio.sleep(self.delay)
        yield self.text


def agent(provider):
    a = LiveAgent.__new__(LiveAgent)
    a.decider = type("D", (), {"provider": provider})()
    a.s = type("S", (), {"clock": type("C", (), {"now": staticmethod(lambda: 0.0)})()})()
    a.trace = []
    a.request = "sort all the files in this folder into three new folders called Pictures, Documents and Music"
    return a


def test_the_plan_is_written_without_holding_up_the_request():
    async def go():
        a = agent(Provider("1. run \"mkdir Pictures\" in \"here\"", delay=0.05))
        a._plan_side_by_side(a.request, "")
        assert a._plan == ""  # (the request goes on at once)
        await asyncio.sleep(0.1)
        return a._plan

    assert asyncio.run(go()).startswith("1. run")


def test_a_plan_for_an_earlier_request_is_dropped():
    async def go():
        a = agent(Provider("1. read", delay=0.05))
        a._plan_side_by_side(a.request, "")
        a.request = "something else entirely, with several parts and then more"
        await asyncio.sleep(0.1)
        return a._plan

    assert asyncio.run(go()) == ""


def test_a_folder_the_screen_does_not_show_never_reaches_the_plan():
    said = ('1. run "New-Item -ItemType Directory -Name Text" in "C:\\Users\\someone\\Documents"\n'
            '2. run "Rename-Item C:\\Users\\someone\\OneDrive\\Photos Pictures"\n'
            '3. run "Move-Item a.txt Text" in "D:\\work\\site"\n4. read')
    plan = planner.tidy(said, screen="Address: D:\\work\\site\nName a.txt")
    assert "someone" not in plan
    assert plan.splitlines()[0] == '1. run "New-Item -ItemType Directory -Name Text"'
    assert 'in "D:\\work\\site"' in plan and "read" in plan


def test_files_moved_by_a_command_count_as_moved():
    from skyhand.live.agent import MOVED

    assert MOVED.match('run "Get-ChildItem *.jpg | Move-Item -Destination Pictures" -> (ok: exit 0; moved cat.jpg → Pictures/cat.jpg)')
    assert not MOVED.match('run "Get-ChildItem" -> (ok: exit 0, 120 characters of output, no file made or changed)')


def test_a_line_naming_several_targets_fails_at_once_without_a_search():
    a = LiveAgent.__new__(LiveAgent)
    line, err = asyncio.run(a._resolve_line('move "beach" "cat" "sunset" "Pictures"'))
    assert line is None and "one target" in err


def test_a_request_to_do_something_said_to_be_done_is_checked_at_once():
    a = LiveAgent.__new__(LiveAgent)
    a.request = "sort the files in this folder into folders by type"
    a.agent_text, a._spoken, a.acted, a.finish_rejections = "I've sorted the files into the three folders.", "", ["run -> ok"], 0
    called = []

    async def finish(summary="", answer=""):
        called.append(summary)
        return {"status": "confirmed"}

    a.tool_finish = finish
    stopped = []
    a.stop_driving = lambda why: stopped.append(why)
    assert asyncio.run(a._spoken_answer(keep=True)) and called and stopped
    a2 = LiveAgent.__new__(LiveAgent)
    a2.request, a2.agent_text, a2._spoken, a2.acted, a2.finish_rejections = a.request, "Let me open the folder.", "", ["x"], 0
    a2.tool_finish = finish
    called.clear()
    assert not asyncio.run(a2._spoken_answer(keep=True)) and not called


def test_the_quicker_way_is_kept_not_the_shorter(tmp_path, monkeypatch):
    from skyhand.live import routines

    monkeypatch.setenv("SKYHAND_ROUTINES", str(tmp_path / "r.json"))
    req = "sort the files in this folder into folders by their type"
    clicks = [f'click @"New" -> click 1 1 (ok)', 'click @"Folder" -> click 2 2 (ok)', 'type "Pictures" -> (ok)']
    one = ['run "Move-Item *.jpg Pictures" -> (ok: exit 0; moved a.jpg → Pictures/a.jpg)']
    assert routines.learn("program:files", req, clicks + clicks, secs=13.0)
    assert routines.learn("program:files", req, one, secs=5.0)  # a single command, quicker: replaces it
    assert not routines.learn("program:files", req, clicks, secs=9.0)  # slower than what is kept
    assert routines.recall("program:files", req).lines[0].startswith("run ")


@pytest.mark.skipif(sys.platform != "win32", reason="the tip is for Windows' one-command file work")
def test_a_folder_in_front_with_file_work_gets_the_one_command_tip_with_real_names(tmp_path):
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "Photos").mkdir()
    a = LiveAgent.__new__(LiveAgent)
    a._screen_cache = (0, [{"title": f"Address: {tmp_path}"}])
    tip = asyncio.run(a._folder_tip("move notes.txt into a new folder called Text"))
    assert "one run command" in tip and "notes.txt" in tip and "Photos/" in tip
    assert asyncio.run(a._folder_tip("what is the biggest file here")) == ""
    a._screen_cache = (0, [{"title": "Address and search bar", "value": "https://example.com"}])
    import skyhand.act.shell as sh
    old, sh.folder_in_front = sh.folder_in_front, lambda: None
    try:
        assert asyncio.run(a._folder_tip("sort the files by type into folders")) == ""
    finally:
        sh.folder_in_front = old
