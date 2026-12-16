"""The installed app (PyInstaller bundle) finds its own programs."""
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows app")


def test_sign_in_start_runs_the_installed_app(monkeypatch, tmp_path):
    from skyhand import frozen
    from skyhand.desktop import win_shell

    monkeypatch.setattr(frozen, "FROZEN", True)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Skyhand.exe"))
    assert win_shell.app_command(background=True) == f'"{tmp_path / "Skyhand.exe"}" --background'


def test_the_browser_helper_is_the_bundled_exe(monkeypatch, tmp_path):
    from skyhand import frozen
    from skyhand.server import nativehost

    monkeypatch.setattr(frozen, "FROZEN", True)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Skyhand.exe"))
    assert nativehost.host_program() == tmp_path / "skyhand-native-host.exe"


def test_the_helper_starts_the_installed_app(monkeypatch, tmp_path):
    from skyhand import frozen
    from skyhand.server import nativehost

    monkeypatch.setattr(frozen, "FROZEN", True)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "skyhand-native-host.exe"))
    started = []
    monkeypatch.setattr(nativehost.subprocess, "Popen", lambda argv, **kw: started.append(argv))
    nativehost._start_brain(8765)
    assert started[0][:2] == [str(tmp_path / "Skyhand.exe"), "--background"]
