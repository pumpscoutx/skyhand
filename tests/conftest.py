"""Errors the app would only write to its log fail the test that caused them, and never reach the real log."""
import sys

import pytest


@pytest.fixture(autouse=True)
def _nothing_hidden(monkeypatch):
    if sys.platform != "win32":
        yield
        return
    import traceback

    from skyhand.desktop import win_shell

    hidden = []
    monkeypatch.setattr(win_shell, "log_error", lambda where: hidden.append(f"{where}: {traceback.format_exc()}"))
    yield
    assert not hidden, hidden[0]
