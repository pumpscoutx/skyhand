"""Muscle memory: a request done before is done again with the steps that worked, without the model, only when
that is certain; the finish check still decides."""
import asyncio

from skyhand.live.agent import LiveAgent
from skyhand.live.routines import Routine, adapt

R = Routine("program:files", "make a folder called Trips and move beach.txt into it",
            ("run \"New-Item -ItemType Directory 'Trips'; Move-Item 'beach.txt' 'Trips'\"",))


def test_the_same_request_replays_as_it_was():
    assert adapt(R, "Make a folder called Trips, and move beach.txt into it.") == list(R.lines)


def test_other_values_are_swapped_in():
    assert adapt(R, "make a folder called Work and move budget.txt into it") == [
        "run \"New-Item -ItemType Directory 'Work'; Move-Item 'budget.txt' 'Work'\""]


def test_other_words_of_what_to_do_never_replay():
    assert adapt(R, "make a folder called Work and copy budget.txt into it") is None
    assert adapt(R, "make a folder called Trips and move beach.txt into it, then rename it") is None


def test_steps_that_read_a_page_never_replay():
    r = Routine("x.com", "find the cheapest flight to Lisbon", ('click @"Search"', 'type "<from the page>"'))
    assert adapt(r, "find the cheapest flight to Lisbon") is None


def test_a_value_the_steps_dont_name_never_replays():
    r = Routine("x.com", "open the Reports folder", ('click @"Documents"', 'double @"first folder"'))
    assert adapt(r, "open the Music folder") is None


class _Clock:
    def now(self):
        return 0.0


def _agent(act_ok, fin_status):
    a = LiveAgent.__new__(LiveAgent)
    a._routine, a.may_act, a.trace, a.finish_rejections, a.outcome, a.acted = R, True, [], 0, None, []
    a.s = type("S", (), {"clock": _Clock()})()
    ran = []

    async def act(lines):
        ran.append(lines)
        return {"ok": act_ok, "done": ["run ... (ok)"] if act_ok else [], "error": "" if act_ok else "no folder"}

    async def finish(summary="", answer=""):
        a.outcome = {"status": fin_status}
        return {"status": fin_status, "problems": [] if fin_status == "confirmed" else ["not moved"]}

    a.tool_act, a.tool_finish = act, finish
    return a, ran


def test_a_replay_the_check_confirms_is_done_and_one_it_doesnt_goes_to_the_model():
    a, ran = _agent(True, "confirmed")
    assert asyncio.run(a._replay("make a folder called Work and move budget.txt into it")) == "done" and ran
    a, ran = _agent(True, "not_done")
    said = asyncio.run(a._replay("make a folder called Work and move budget.txt into it"))
    assert "not moved" in said and a.finish_rejections == 0
    a, ran = _agent(False, "confirmed")
    assert "It stopped: no folder" in asyncio.run(a._replay("make a folder called Work and move budget.txt into it"))


def test_a_routine_keeps_each_line_whole_though_the_record_shortens_it():
    a = LiveAgent.__new__(LiveAgent)
    long = "run \"New-Item -ItemType Directory 'Pictures','Documents','Music'; " + "Move-Item *.jpg 'Pictures'; " * 6 + "\""
    a._lines_sent = [long, 'click @"OK"']
    a.acted = [f"{long[:120]} -> (ok: exit 0; made Pictures/)", 'click @"OK" -> click 1 2 (ok)']
    whole = a._acted_whole()
    assert whole[0].startswith(long + " -> ") and whole[1] == a.acted[1]
    a.acted = [f"{long}"[:200]]  # the status cut off: never kept
    assert a._acted_whole() is None


def test_making_folders_with_force_is_no_overwrite():
    import pathlib

    from skyhand.act.shell import gate

    r = "sort the files into folders by type"
    assert gate("New-Item -ItemType Directory -Force 'A','B'; Move-Item *.jpg A", r, pathlib.Path(".")) == ""
    assert "overwrite" in gate("Move-Item *.jpg A -Force", r, pathlib.Path("."))


def test_the_finish_check_gets_the_folders_end_state_from_the_disk(tmp_path):
    (tmp_path / "Text").mkdir()
    (tmp_path / "Text" / "notes.txt").write_text("x")
    a = LiveAgent.__new__(LiveAgent)
    a._ran = [f"$ Move-Item notes.txt Text   (in {tmp_path})\n(no output)"]
    said = asyncio.run(a._folders_now())
    assert "read from the disk" in said and "Text/notes.txt" in said


def test_a_replay_reporting_the_same_changes_with_the_new_values_is_proven():
    from skyhand.live.routines import proven

    r = Routine(R.site, R.request, R.lines, ("(ok: exit 0; moved beach.txt → Trips/beach.txt; made Trips/)",))
    req = "make a folder called Work and move budget.txt into it"
    assert proven(r, req, ["(ok: exit 0; made Work/; moved budget.txt → Work/budget.txt)"])
    assert not proven(r, req, ["(ok: exit 0; made Work/)"])  # the file wasn't moved: the model checks
    assert not proven(Routine(R.site, R.request, R.lines), req, ["(ok: exit 0; made Work/)"])  # nothing kept to hold it to
    clicks = Routine(R.site, R.request, ('click @"New"',), (None,))
    assert not proven(clicks, R.request, ["click 1 2 (ok)"])
