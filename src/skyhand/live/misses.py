"""Targets Skyhand couldn't find, kept on this PC only (~/.skyhand/misses/): the request, the name looked for, what
was said, the names on screen and a small picture of the screen, the newest 30. Read to fix kinds of misses, not
cases; never sent anywhere."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

KEEP = 30
_lock = threading.Lock()


def folder() -> Path:
    return Path(os.environ.get("SKYHAND_MISSES") or Path.home() / ".skyhand" / "misses")


def note(request: str, target: str, why: str, els: list[dict] | None, jpeg: bytes | None) -> None:
    try:
        d = folder()
        d.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() // 1000 % 1_000_000:06d}"  # µs: two misses never share a name
        names = [f"{e.get('role', '')} {str(e.get('title') or e.get('label') or '')[:40]!r}" for e in (els or [])][:80]
        with _lock:
            (d / f"{stamp}.json").write_text(json.dumps({"request": request[:300], "target": target[:120],
                                                         "why": why[:300], "on_screen": names}, ensure_ascii=False,
                                                        indent=1), encoding="utf-8")
            if jpeg:
                (d / f"{stamp}.jpg").write_bytes(jpeg)
            old = sorted(p for p in d.iterdir() if p.suffix == ".json")[:-KEEP]
            for p in old:
                p.unlink(missing_ok=True)
                p.with_suffix(".jpg").unlink(missing_ok=True)
    except OSError:
        pass
