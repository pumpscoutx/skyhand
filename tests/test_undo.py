"""Undo: what the request before did is put back where that is safe; nothing is deleted outright."""
import asyncio

from skyhand.act import shell
from skyhand.live.agent import UNDO_ASK


def test_the_words():
    for r in ("undo that", "undo", "please undo what you just did", "put it back", "revert the changes", "take back that"):
        assert UNDO_ASK.search(r), r
    for r in ("undo the last email in gmail and resend it", "how do I undo in word"):
        assert not UNDO_ASK.search(r), r


def test_moves_and_renames_go_back_and_made_folders_go_when_empty(tmp_path):
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "Photos").mkdir()
    (tmp_path / "Photos" / "p.jpg").write_text("p")
    before = shell.snapshot(tmp_path)
    (tmp_path / "Text").mkdir()
    (tmp_path / "a.txt").rename(tmp_path / "Text" / "a.txt")
    (tmp_path / "Photos").rename(tmp_path / "Pictures")
    record = {}
    shell.what_changed(tmp_path, before, shell.snapshot(tmp_path), "Rename-Item Photos Pictures", record)
    done, not_done = shell.put_back(record)
    assert not not_done
    assert (tmp_path / "a.txt").exists() and (tmp_path / "Photos" / "p.jpg").exists()
    assert not (tmp_path / "Text").exists() and not (tmp_path / "Pictures").exists()


def test_nothing_is_overwritten(tmp_path):
    (tmp_path / "a.txt").write_text("a")
    before = shell.snapshot(tmp_path)
    (tmp_path / "Text").mkdir()
    (tmp_path / "a.txt").rename(tmp_path / "Text" / "a.txt")
    record = {}
    shell.what_changed(tmp_path, before, shell.snapshot(tmp_path), "", record)
    (tmp_path / "a.txt").write_text("new one the user made")
    done, not_done = shell.put_back(record)
    assert not_done and (tmp_path / "a.txt").read_text() == "new one the user made" and (tmp_path / "Text" / "a.txt").exists()


def test_undo_runs_at_once_and_says_what_it_did(tmp_path, monkeypatch):
    from skyhand.live.agent import LiveAgent
    from skyhand.live import memory

    monkeypatch.setenv("SKYHAND_MEMORY", str(tmp_path / "m.json"))
    memory.add("The user parks on level 3")
    a = LiveAgent.__new__(LiveAgent)
    a.acted, a._undo_prev = [], [("forget", "The user parks on level 3")]
    told, stopped = [], []

    async def finish(summary=""):
        told.append((summary, a._proven))
        return {"status": "confirmed"}

    a.tool_finish, a.stop_driving = finish, stopped.append
    asyncio.run(a._undo())
    assert memory.relevant("parks") == [] and told[0][1] and "let go of" in told[0][0] and stopped
