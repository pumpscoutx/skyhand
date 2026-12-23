"""Facts the user asks Skyhand to remember: kept across sessions, sent only with a request they are about."""
import asyncio

import pytest

from skyhand.live import memory


@pytest.fixture(autouse=True)
def _own_file(tmp_path, monkeypatch):
    monkeypatch.setenv("SKYHAND_MEMORY", str(tmp_path / "memory.json"))


def test_kept_across_sessions_and_sent_only_when_it_is_about_the_request():
    memory.add("The user's locker number is 12")
    memory.add("The user's dentist is Dr. Alvarez on Main Street")
    assert memory.relevant("what's my locker number?") == ["The user's locker number is 12"]
    assert memory.relevant("open the weather") == []
    assert len(memory.relevant("what do you remember about me?")) == 2


def test_a_new_value_replaces_the_old_and_forget_lets_go():
    memory.add("The user's locker number is 12")
    memory.add("The user's locker number is 40")
    assert memory.relevant("locker") == ["The user's locker number is 40"]
    assert memory.forget("locker number") == ["The user's locker number is 40"]
    assert memory.relevant("locker") == [] and memory.forget("locker") == []


def test_remember_is_done_at_once_and_changes_nothing_in_the_app():
    from skyhand.live.agent import LiveAgent, MEMO_ASK, MEMO_LINE

    assert MEMO_LINE.match('remember "The user parks on level 3"').groups() == ("remember", "The user parks on level 3")
    assert MEMO_ASK.search("remember that I park on level 3") and MEMO_ASK.search("please forget my parking spot")
    a = LiveAgent.__new__(LiveAgent)
    a.request, a.user_text, a.acted = "remember that I park on level 3", "", []
    res = asyncio.run(a._do_act(['click @"Notes"']))
    assert not res["ok"] and "only asks to remember" in res["error"]
