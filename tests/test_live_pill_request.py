from skyhand.live.pill_request import is_follow_up, prepare


def test_continue_keeps_thread_goal():
    hold: dict = {"pill_thread": {"goal": "book a flight to Paris"}}
    text, follow = prepare("continue and finish it", hold)
    assert follow and "book a flight to Paris" in text and hold["pill_thread"]["goal"].startswith("book")


def test_click_step_is_follow_up_when_thread_exists():
    hold = {"pill_thread": {"goal": "set up the chess game"}}
    text, follow = prepare("click Play", hold)
    assert follow and "click Play" in text
    assert hold["_pill_raw"] == "click Play"


def test_new_command_starts_fresh_thread():
    hold = {"pill_thread": {"goal": "old task"}}
    text, follow = prepare("open youtube", hold)
    assert not follow
    assert hold["pill_thread"]["goal"] == "open youtube"
    assert text == "open youtube"


def test_download_after_image_task_is_new_not_follow_up():
    hold = {"pill_thread": {"goal": "download the image"}}
    assert not is_follow_up("open notepad and type hello", hold)
    text, follow = prepare("open notepad and type hello", hold)
    assert not follow
    assert hold["pill_thread"]["goal"].startswith("open notepad")


def test_now_click_chains_on_same_task():
    hold = {"pill_thread": {"goal": "fill the form"}}
    assert is_follow_up("now click Submit", hold)


def test_after_you_finish_is_follow_up():
    hold = {"pill_thread": {"goal": "download the image"}}
    assert is_follow_up("after you finish download the PDF too", hold)
    text, follow = prepare("after you finish download the PDF too", hold)
    assert follow and "download the image" in text