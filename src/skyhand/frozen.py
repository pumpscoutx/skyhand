"""Where Skyhand's programs are when it runs as an installed app (a PyInstaller
bundle) rather than from a Python environment.

Windows: Skyhand.exe (the tray app) and skyhand-native-host.exe, side by side.
macOS:   Skyhand.app/Contents/Resources/brain/ holds skyhand-brain (the brain the
         Swift app starts) and skyhand-native-host, side by side.
"""
from __future__ import annotations

import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
WINDOWS = sys.platform == "win32"
APP_EXE = "Skyhand.exe"  # Windows tray app (no console)
BRAIN_EXE = "skyhand-brain"  # macOS: the brain the Swift app starts
HOST_EXE = "skyhand-native-host.exe" if WINDOWS else "skyhand-native-host"


def app_dir() -> Path:
    return Path(sys.executable).resolve().parent


def app_exe() -> Path:
    return app_dir() / APP_EXE


def brain_exe() -> Path:
    return app_dir() / BRAIN_EXE


def host_exe() -> Path:
    return app_dir() / HOST_EXE
