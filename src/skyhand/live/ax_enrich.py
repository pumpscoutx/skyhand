"""Enrich AX rows before click matching: unnamed buttons get nearby on-screen text as context."""
from __future__ import annotations

from .resolve import BUTTON_ROLES, _centre, candidate_text

_TEXT = "AXStaticText"
_NEAR_PX = 220


def enrich_candidates(candidates: list[dict]) -> list[dict]:
    if not candidates:
        return []
    texts = [c for c in candidates if c.get("role") == _TEXT and candidate_text(c).strip()]
    out: list[dict] = []
    for c in candidates:
        if c.get("role") not in BUTTON_ROLES | {"AXLink", "AXImage"}:
            out.append(c)
            continue
        name = candidate_text(c).strip()
        if name and not name.isdigit():
            out.append(c)
            continue
        cx, cy = _centre(c)
        best_label, best_score = "", -1.0
        for t in texts:
            tx, ty = _centre(t)
            dy, dx = cy - ty, abs(cx - tx)
            if dy < -12 or dy > 160 or dx > _NEAR_PX:
                continue
            snippet = candidate_text(t).strip()[:100]
            if not snippet or len(snippet) < 2:
                continue
            score = 1.0 - (dx / _NEAR_PX) * 0.4 - (dy / 160) * 0.3
            if score > best_score:
                best_score, best_label = score, snippet
        if best_label:
            row = dict(c)
            # Keep the real AX name empty; context is for anchoring only (avoids wrong fuzzy matches).
            row["context_hint"] = best_label
            out.append(row)
        else:
            out.append(c)
    return out