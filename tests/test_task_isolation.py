"""A task an earlier run left unfinished must never become a new run's task."""
from skyhand.tasks import TaskStore


def test_a_fresh_run_ignores_tasks_and_notes_left_by_earlier_runs(tmp_path):
    db = tmp_path / "tasks.sqlite"
    old = TaskStore(db, session="old")
    old.add("Open Notepad", activate=True)
    old.note("typed into the wrong window")
    old.close()

    run = TaskStore(db, session="new", fresh=True)
    assert run.active() is None and run.summary() == "none" and run.notes() == []
    t = run.add("Book a table for 4", activate=True)
    assert run.active().title == "Book a table for 4" and run.summary() == f"#{t.id} [active] Book a table for 4"

    everything = TaskStore(db)  # history is kept
    assert [x.title for x in everything.list()] == ["Open Notepad", "Book a table for 4"]
