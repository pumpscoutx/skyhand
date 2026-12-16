"""The browser extension, shipped inside the app.

The Windows app carries a copy of the extension. "Set up" in Settings puts it in
a fixed folder, ~/.skyhand/extension, and opens that folder: in Chrome, Edge or
Brave you turn on Developer mode, click "Load unpacked" and pick it, once.

Every later start of the app refreshes that folder from the copy inside the app,
so an app update also updates the extension: the browser picks the new files up
the next time it starts (or at once with the reload arrow on its extensions page).
The extension's id is fixed by the public key in its manifest, so the helper the
app registers (nativehost) trusts this extension wherever it is loaded from.

Other ways in, for those who want them: Skyhand-extension.zip on every release
(unzip, Load unpacked), or the extension/ folder of a source checkout.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

SKIP = {"STORE.md"}


def bundled() -> Path | None:
    """The extension inside the app (or the source checkout's extension/ folder)."""
    from ..frozen import FROZEN

    base = Path(getattr(sys, "_MEIPASS", "")) if FROZEN else Path(__file__).resolve().parents[3]
    folder = base / "extension"
    return folder if (folder / "manifest.json").is_file() else None


def target() -> Path:
    return Path.home() / ".skyhand" / "extension"


def version(folder: Path | None) -> str:
    try:
        return str(json.loads((folder / "manifest.json").read_text(encoding="utf-8")).get("version", "")) if folder else ""
    except (OSError, ValueError):
        return ""


def sync(create: bool = False, src: Path | None = None, dst: Path | None = None) -> Path | None:
    """Copy the app's extension into the fixed folder when it is missing (create=True)
    or older. Returns the folder, or None when there is nothing to copy."""
    src = src or bundled()
    dst = dst or target()
    if src is None or (not create and not dst.exists()):
        return dst if dst.exists() else None
    if dst.exists() and version(dst) == version(src) and not create:
        return dst
    tmp = dst.with_name(dst.name + ".new")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp, ignore=lambda d, names: [n for n in names if n in SKIP or n == "__pycache__"])
    old = dst.with_name(dst.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if dst.exists():
        dst.replace(old)  # a browser holding a file open can't break the swap
    tmp.replace(dst)
    shutil.rmtree(old, ignore_errors=True)
    return dst


def info() -> dict:
    dst = target()
    return {"bundled": bundled() is not None, "path": str(dst), "ready": (dst / "manifest.json").is_file(),
            "version": version(dst) if dst.exists() else ""}


def reveal(folder: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(folder))  # noqa: S606 - our own folder in Explorer
