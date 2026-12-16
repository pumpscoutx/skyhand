"""Which OS we run on, plus one-time per-OS process setup. No heavy imports."""
from __future__ import annotations

import sys

IS_MAC = sys.platform == "darwin"
IS_WINDOWS = sys.platform == "win32"

_dpi_done = False


def ensure_dpi_aware() -> None:
    """Windows: work in physical pixels on every monitor.

    Without this, Windows scales coordinates for us on high-DPI screens and
    clicks land in the wrong place. Must run before any window or capture
    call; safe to call many times. No-op elsewhere."""
    global _dpi_done
    if _dpi_done or not IS_WINDOWS:
        return
    _dpi_done = True
    import ctypes

    try:  # Windows 10 1703+: per-monitor v2
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:  # Windows 8.1+
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def os_name() -> str:
    return "Windows" if IS_WINDOWS else "macOS" if IS_MAC else sys.platform
