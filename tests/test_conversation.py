"""Talking on: words that point back, corrections and answers continue the task; a new goal in full starts one."""
import time

from skyhand.live.pill_request import THREAD_S, is_follow_up, prepare


def thread(goal="open the report and make the title bold"):
    return {"pill_thread": {"goal": goal, "t": time.monotonic()}}


def test_words_that_point_back_continue():
    for said in ["send it to Sam", "no, the other one", "make it bigger", "do that again", "a bit louder",
                 "actually use the second one", "what about tomorrow", "and save it"]:
        assert is_follow_up(said, thread()), said


def test_a_new_goal_in_full_starts_fresh():
    for said in ["open spotify and play lo-fi", "search for flights to Rome next friday"]:
        assert not is_follow_up(said, thread()), said
    assert not is_follow_up("send it to Sam", {})  # nothing going on: nothing to point back at


def test_an_answer_to_skys_question_continues_with_the_question():
    h = thread("email the report")
    h["pill_thread"]["said"] = "Which report, March or April?"
    h["sky_asked"] = True
    text, follow = prepare("April", h)
    assert follow and "You asked: Which report" in text and "The user answers: April" in text and "sky_asked" not in h


def test_an_old_thread_is_not_continued():
    h = thread()
    h["pill_thread"]["t"] = time.monotonic() - THREAD_S - 1
    assert not is_follow_up("make it bigger", h)
