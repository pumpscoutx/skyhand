"""The voice widget: what it says in each state, and when it stops listening."""
from skyhand.desktop.orb import IDLE_S, idle_too_long, orb_view


def test_nothing_to_show_when_not_listening():
    assert orb_view({}, 0, None) is None
    assert orb_view({"voice": {"listening": False}}, 0, None) is None


def test_listening_shows_your_newest_words():
    v = orb_view({"voice": {"listening": True}}, 0, None)
    assert v == {"mode": "listening", "text": "Tap pill to type · speak anytime", "stop": "voice"}
    long = "open notepad and write a thank you note to Ada for the lovely flowers she sent"
    text = orb_view({"voice": {"listening": True, "text": long}}, 0, None)["text"]
    assert text.startswith("…") and text.endswith("flowers she sent") and len(text) <= 46


def test_a_muted_mic_says_so_in_one_line():
    hint = "Your microphone isn't picking up any sound. Check it isn't muted (a mute key, or Settings)."
    assert orb_view({"voice": {"listening": True, "hint": hint}}, 0, None)["text"] == \
        "Your microphone isn't picking up any sound."


def test_working_then_done_then_back_to_listening():
    running = {"voice": {"listening": True}, "task": {"id": 1, "status": "running", "phase": "Opening Notepad"}}
    assert orb_view(running, 0, None) == {"mode": "working", "text": "Opening Notepad", "stop": "task"}
    asking = {"task": {"id": 1, "status": "running", "confirm": {"id": 3}}}
    assert orb_view(asking, 0, None)["text"] == "Needs your OK"
    done = {"voice": {"listening": True}, "task": {"id": 1, "status": "done", "summary": "Opened Notepad", "endedAt": 5}}
    assert orb_view(done, 10.0, 8.0)["text"] == "Opened Notepad"
    assert orb_view(done, 20.0, 8.0)["mode"] == "listening"  # the result fades, listening goes on
    failed = {"task": {"id": 1, "status": "error", "error": "no window", "endedAt": 5}}
    assert orb_view(failed, 9.0, 8.0) == {"mode": "failed", "text": "Couldn't finish: no window", "stop": "close"}


def test_pill_stays_visible_between_messages_when_listen_until_stop():
    idle = {"voice": {"listening": False, "waiting": True}, "prefs": {"listen_until_stop": True}, "pill_open": True}
    assert orb_view(idle, 0, None)["mode"] == "listening"
    assert "type" in orb_view(idle, 0, None)["text"].lower()


def test_it_stops_listening_after_a_quiet_minute_but_never_mid_task():
    listening = {"voice": {"listening": True}, "prefs": {"listen_until_stop": False}}
    assert not idle_too_long(listening, 100.0, 100.0 + IDLE_S - 1)
    assert idle_too_long(listening, 100.0, 100.0 + IDLE_S)
    assert not idle_too_long({"voice": {"listening": True}, "prefs": {"listen_until_stop": True}},
                             0.0, 1e6)
    working = {"voice": {"listening": True}, "task": {"id": 1, "status": "running"}}
    assert not idle_too_long(working, 0.0, 1e6)


def test_it_shows_at_once_while_the_microphone_starts():
    assert orb_view({}, 5.0, None, opened_at=4.0)["text"] == "Getting ready…"
    assert orb_view({}, 60.0, None, opened_at=4.0) is None  # never stuck there


def test_running_out_of_steps_says_so():
    t = {"id": 1, "status": "error", "error": "", "phase": "Not finished: ran out of steps", "endedAt": 5}
    assert orb_view({"task": t}, 9.0, 8.0)["text"] == "Not finished: ran out of steps"


def test_talking_while_it_works_shows_your_words_then_the_work_again():
    task = {"id": 1, "status": "running", "phase": "Checking the result"}
    talking = {"voice": {"listening": True, "text": "left"}, "task": task}
    assert orb_view(talking, 0, None) == {"mode": "listening", "text": "left", "stop": "task"}
    said = {"voice": {"listening": True, "text": "left", "final": True}, "task": task}
    assert orb_view(said, 0, None)["mode"] == "working"  # once said, the pill shows the work again
    waiting = {"voice": {"listening": True, "waiting": True, "text": "left"}, "task": task}
    assert orb_view(waiting, 0, None)["mode"] == "working"  # waiting for "Hey Sky": nothing heard is shown
