"""~/.skyhand holds the brain's control socket, so it must stay private (0700)."""

import sys

import pytest

from skyhand.server import socket_path
from skyhand.tasks import TaskStore


posix_modes = pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits do not exist on Windows")


def mode(path):
    return path.stat().st_mode & 0o777


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Windows home
    return tmp_path


@posix_modes
def test_task_store_creates_a_private_data_dir(home):
    TaskStore(home / ".skyhand" / "tasks.sqlite").close()
    assert mode(home / ".skyhand") == 0o700


def test_cli_then_brain_works_on_a_fresh_home(home):
    TaskStore(home / ".skyhand" / "tasks.sqlite").close()
    assert socket_path(8765) == home / ".skyhand" / "control-8765.sock"


@posix_modes
def test_brain_tightens_a_dir_others_could_only_read(home):
    (home / ".skyhand").mkdir(mode=0o755)
    (home / ".skyhand").chmod(0o755)
    socket_path(8765)
    assert mode(home / ".skyhand") == 0o700


@posix_modes
@pytest.mark.parametrize("unsafe", [0o775, 0o777, 0o757])
def test_brain_still_refuses_a_dir_others_could_write(home, unsafe):
    (home / ".skyhand").mkdir()
    (home / ".skyhand").chmod(unsafe)
    with pytest.raises(PermissionError):
        socket_path(8765)
    assert mode(home / ".skyhand") == unsafe
