import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_uia_watch_marks_dirty_and_clears():
    from skyhand.act import uia_watch

    seen = []

    w = uia_watch.start(lambda: seen.append(1))
    try:
        w._mark(0)  # debounced ping
        assert w.peek_dirty()
        w.clear_dirty()
        assert not w.peek_dirty()
    finally:
        w.stop()


def test_uia_watch_absent_off_windows():
    if sys.platform == "win32":
        pytest.skip("covered above")
    from skyhand.act import uia_watch

    assert uia_watch.start is None