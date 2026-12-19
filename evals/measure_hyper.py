"""Print Hyper vs Balanced local timing and speedup ratios (no API calls).

  set PYTHONPATH=src
  python evals/measure_hyper.py

After voice tests with SKYHAND_LIVE_DEBUG=%USERPROFILE%\\.skyhand\\live.jsonl:
  python evals/latency_summary.py --live-debug %USERPROFILE%\\.skyhand\\live.jsonl
"""
from __future__ import annotations

import json
from pathlib import Path

from skyhand.config import Config
from skyhand.live.perf import BALANCED_PERF, HYPER_PERF, live_perf

HERE = Path(__file__).resolve().parent
OUT = Path.home() / ".skyhand" / "hyper_measure.json"

# Fields that add up to perceived "local wait" on a typical multi-step task.
KEYS = [
    "quiet_done_s",
    "continuous_quiet_min_s",
    "drive_quiet_s",
    "drive_after_instruction_s",
    "drive_poll_s",
    "click_wait_strict_s",
    "grounder_crop_timeout_s",
    "stable_words_s",
    "scroll_settle_s",
    "pointer_settle_s",
    "verify_ax_click_s",
    "verify_grounder_click_s",
]


def ratio(bal: float, hyp: float) -> str:
    if bal == hyp:
        return "same"
    if hyp <= 0 < bal:
        return f"{bal:.3f}s saved (hyper=0)"
    if bal <= 0:
        return "—"
    return f"{bal / hyp:.2f}×" if hyp < bal else f"{hyp / bal:.2f}× slower"


def main() -> int:
    h = live_perf(Config())
    b = live_perf(Config(live_turbo=False))
    assert h.quiet_done_s == HYPER_PERF.quiet_done_s
    assert b.quiet_done_s == BALANCED_PERF.quiet_done_s

  # Rough local budget: one turn end + one drive cycle + one strict click + one grounder cap (worst case)
    local_bal = b.quiet_done_s + b.drive_quiet_s + b.click_wait_strict_s + b.pointer_settle_s
    local_hyp = h.quiet_done_s + h.drive_quiet_s + h.click_wait_strict_s + h.pointer_settle_s
    local_speedup = local_bal / local_hyp if local_hyp else 0

    rows = []
    for name in KEYS:
        hv, bv = getattr(h, name), getattr(b, name)
        rows.append(
            {
                "field": name,
                "hyper": hv,
                "balanced": bv,
                "hyper_saves_s": round(bv - hv, 4) if bv > hv else 0,
                "speedup_vs_balanced": ratio(bv, hv) if hv != bv else "same",
            }
        )

    report = {
        "profile_default": "hyper",
        "config_live_turbo": Config().live_turbo,
        "hyper_quiet_done_s": h.quiet_done_s,
        "balanced_quiet_done_s": b.quiet_done_s,
        "estimated_local_budget_1turn_hyper_s": round(local_hyp, 3),
        "estimated_local_budget_1turn_balanced_s": round(local_bal, 3),
        "estimated_local_speedup_vs_balanced": round(local_speedup, 2),
        "note": "Wall-clock tasks are still dominated by the live model; this measures Skyhand local waits only.",
        "fields": rows,
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("Skyhand Hyper measure (default live_turbo=true)\n")
    print(f"  Saved: {OUT}\n")
    print(f"  Local budget (1 turn + 1 drive + 1 click settle): "
          f"Hyper ~{local_hyp:.2f}s  vs  Balanced ~{local_bal:.2f}s  →  ~{local_speedup:.1f}× on local waits\n")
    print(f"  {'field':32}  {'hyper':>8}  {'balanced':>8}  speedup")
    for r in rows:
        if r["hyper"] == r["balanced"]:
            continue
        print(f"  {r['field']:32}  {r['hyper']:8.3f}  {r['balanced']:8.3f}  {r['speedup_vs_balanced']}")
    print("\nIRL: set SKYHAND_LIVE_DEBUG and run voice tasks, then:")
    print("  python evals/latency_summary.py --live-debug %USERPROFILE%\\.skyhand\\live.jsonl")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())