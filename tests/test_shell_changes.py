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


def test_an_empty_folder_renamed_beside_new_folders_is_renamed_by_the_command(tmp_path):
    (tmp_path / "Photos").mkdir()
    before = snapshot(tmp_path)
    (tmp_path / "Text").mkdir()
    os.rename(tmp_path / "Photos", tmp_path / "Pictures")
    said = what_changed(tmp_path, before, snapshot(tmp_path), "New-Item Text; Rename-Item -Path 'Photos' -NewName 'Pictures'")
    assert "renamed Photos/ → Pictures/" in said and "removed" not in said


def test_a_step_that_failed_is_not_exit_0(tmp_path):
    import asyncio
    import sys

    import pytest
    from skyhand.act.shell import run

    if sys.platform != "win32":
        pytest.skip("PowerShell")
    code, out = asyncio.run(run("Move-Item 'nothere.txt' 'x.txt'; Write-Output 'zebra'", tmp_path))
    assert code == 1 and "FAILED STEP" in out and "zebra" not in out
    code, out = asyncio.run(run("Write-Output 'fine'", tmp_path))
    assert code == 0


def _fresh(tmp_path):
    for n in ("notes.txt", "budget.txt", "beach.jpg"):
        (tmp_path / n).write_text(n)
    return tmp_path


def _ps(command, folder):
    import asyncio
    import sys

    import pytest
    from skyhand.act.shell import run

    if sys.platform != "win32":
        pytest.skip("PowerShell")
    return asyncio.run(run(command, folder))


def test_a_move_into_a_folder_that_isnt_there_renames_nothing(tmp_path):
    d = _fresh(tmp_path)
    code, out = _ps("Move-Item 'notes.txt' 'Text'", d)
    assert code == 1 and "no folder 'Text'" in out and (d / "notes.txt").exists() and not (d / "Text").exists()


def test_a_failed_step_stops_the_steps_after_it(tmp_path):
    d = _fresh(tmp_path)
    code, out = _ps("New-Item -ItemType Directory -Name 'Text','Old'; Move-Item 'notes.txt' -Destination 'Text'", d)
    assert code == 1 and "FAILED STEP" in out and (d / "notes.txt").exists() and not (d / "Text").exists()


def test_ordinary_moves_pipelines_and_renames_still_work(tmp_path):
    d = _fresh(tmp_path)
    code, _ = _ps("New-Item -ItemType Directory 'Text','Pics' | Out-Null; Get-ChildItem *.txt | mv -Destination Text; "
                  "Move-Item beach.jpg Pics; Move-Item Text\\notes.txt Text\\list.txt", d)
    assert code == 0
    assert sorted(p.relative_to(d).as_posix() for p in d.rglob("*")) == [
        "Pics", "Pics/beach.jpg", "Text", "Text/budget.txt", "Text/list.txt"]


def test_a_name_without_its_hidden_extension_moves_the_one_file_of_that_name(tmp_path):
    d = _fresh(tmp_path)
    (d / "notes.md").write_text("two of them")
    code, out = _ps("New-Item -ItemType Directory 'Text' | Out-Null; Move-Item 'budget','beach' -Destination 'Text'", d)
    assert code == 0 and (d / "Text" / "budget.txt").exists() and (d / "Text" / "beach.jpg").exists()
    code, out = _ps("Move-Item 'notes' -Destination 'Text'", d)  # notes.txt and notes.md: which one isn't guessed
    assert code == 1 and (d / "notes.txt").exists() and (d / "notes.md").exists()


def test_a_file_renamed_without_an_extension_keeps_its_own(tmp_path):
    d = _fresh(tmp_path)
    (d / "Photos").mkdir()
    code, _ = _ps("Rename-Item 'notes.txt' 'shopping list'; Rename-Item -Path budget.txt -NewName money.csv; "
                  "Rename-Item Photos Pictures; Get-ChildItem *.jpg | Rename-Item -NewName 'sea'", d)
    assert code == 0
    assert sorted(p.name for p in d.iterdir()) == ["Pictures", "money.csv", "sea.jpg", "shopping list.txt"]


def test_the_kept_powershell_is_quick_and_keeps_nothing_between_commands(tmp_path):
    import time

    _ps("Write-Output 'warm'", tmp_path)
    t = time.perf_counter()
    code, out = _ps("$secret = 5; Write-Output $secret", tmp_path)
    assert code == 0 and out == "5" and time.perf_counter() - t < 0.5
    code, out = _ps("Write-Output \"[$secret]\"; (Get-Location).Path", tmp_path)
    assert out.splitlines()[0] == "[]" and out.splitlines()[-1] == str(tmp_path)


def test_a_command_that_runs_too_long_is_stopped_and_the_next_one_runs(tmp_path):
    import asyncio
    import sys

    import pytest
    from skyhand.act.shell import run

    if sys.platform != "win32":
        pytest.skip("PowerShell")
    code, out = asyncio.run(run("Start-Sleep 5", tmp_path, timeout=1))
    assert code is None and "stopped" in out
    assert _ps("Write-Output 'zebra'", tmp_path) == (0, "zebra")
