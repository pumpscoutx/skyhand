"""What a command did to a folder, said as what it is: moved, renamed, made, removed."""
import os
import shutil

from skyhand.act.shell import snapshot, what_changed


def test_files_moved_into_a_new_folder_are_moved_not_removed(tmp_path):
    (tmp_path / "cat.jpg").write_bytes(b"x" * 10)
    before = snapshot(tmp_path)
    (tmp_path / "Pictures").mkdir()
    shutil.move(tmp_path / "cat.jpg", tmp_path / "Pictures" / "cat.jpg")
    said = what_changed(tmp_path, before, snapshot(tmp_path), "")
    assert "moved cat.jpg → Pictures/cat.jpg" in said and "removed" not in said


def test_a_renamed_folder_is_renamed(tmp_path):
    (tmp_path / "Photos").mkdir()
    (tmp_path / "Photos" / "a.jpg").write_bytes(b"x")
    before = snapshot(tmp_path)
    os.rename(tmp_path / "Photos", tmp_path / "Pictures")
    said = what_changed(tmp_path, before, snapshot(tmp_path), "")
    assert said == "renamed Photos/ → Pictures/"


def test_a_renamed_file_is_renamed(tmp_path):
    (tmp_path / "notes.txt").write_text("abc")
    before = snapshot(tmp_path)
    os.rename(tmp_path / "notes.txt", tmp_path / "shopping list.txt")
    assert what_changed(tmp_path, before, snapshot(tmp_path), "") == "renamed notes.txt → shopping list.txt"
