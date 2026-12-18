"""Offline tests for evals/voice_real_irl.py helpers (no desktop)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals"))
import voice_real_irl as irl  # noqa: E402


def test_busy_row_detection():
    assert irl._busy({"status": "", "ms": 600}) is False
    assert irl._busy({"status": "running", "ms": 10}) is False
    assert irl._busy({"status": "", "ms": 10}) is True


def test_task_metrics_from_history_shape():
    row = {
        "steps": [
            {"kind": "action", "label": "Press Enter"},
            {"kind": "note", "label": "Opening Youtube, searching for 'jazz'"},
            {"kind": "action", "label": "Type “jazz”"},
        ],
        "ms": 4200,
    }
    m = irl.task_metrics(row)
    assert m["action_count"] == 2
    assert m["step_count"] == 3
    assert "Youtube" in m["first_note"]
    assert "Press" in m["first_action"]