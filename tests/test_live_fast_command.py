"""Fast on-screen commands and continuous pill session."""
from skyhand.live import strategy


def test_open_and_click_never_act_done_when_click_in_request():
    st = strategy.plan("Hey Sky, open chess dot com. Play against the computer. Click play")
    assert st.mode != "act_done"


def test_continuing_finish_is_not_an_error():
    from skyhand.desktop.steps import TaskState

    t = TaskState("click play", live=True)
    item = t.finish({"status": "done", "summary": "Say the next step.", "continuing": True, "ms": 10})
    assert item["status"] == "done" and not item.get("error")