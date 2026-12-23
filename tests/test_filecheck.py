from skyhand.live.filecheck import proven

REQ = "make two folders called Text and Old, move notes.txt and budget.txt into Text and beach.txt into Old, then rename the Photos folder to Pictures"


def _tidy(tmp_path, rename=True):
    for d in ("Text", "Old", "Pictures" if rename else "Photos"):
        (tmp_path / d).mkdir()
    for f, d in (("notes.txt", "Text"), ("budget.txt", "Text"), ("beach.txt", "Old")):
        (tmp_path / d / f).write_text("x")


def test_a_done_tidy_is_proven_from_the_disk(tmp_path):
    _tidy(tmp_path)
    assert "beach.txt is in Old" in proven(REQ, tmp_path)


def test_a_missed_part_is_not(tmp_path):
    _tidy(tmp_path, rename=False)
    assert proven(REQ, tmp_path) is None
    assert proven("make a folder called Trips and move beach into it", tmp_path) is None  # ("it": not read here)


def test_other_requests_are_left_to_the_checker(tmp_path):
    (tmp_path / "Trips").mkdir()
    assert proven("make a new folder called Trips and move beach.txt into it", tmp_path) is None
    assert proven("sort the files by type", tmp_path) is None
    (tmp_path / "Trips" / "beach.txt").write_text("x")
    assert proven("make a new folder called Trips, then move beach.txt into Trips", tmp_path)
