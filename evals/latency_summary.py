"""Summarize voice / live IRL logs (p50/p95 latency, hit rates).

  python evals/latency_summary.py
  python evals/latency_summary.py --live-debug %USERPROFILE%\\.skyhand\\live.jsonl
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
VOICE = HERE / "voice_irl_results.jsonl"
LIVE_DEBUG = Path.home() / ".skyhand" / "live.jsonl"


def pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    i = min(len(xs) - 1, max(0, int(round((p / 100) * (len(xs) - 1)))))
    return xs[i]


def summarize_voice(path: Path) -> None:
    if not path.exists():
        print(f"No voice log at {path}")
        return
    ms: list[float] = []
    ok = 0
    n = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        n += 1
        if r.get("ok"):
            ok += 1
        if r.get("ms") is not None:
            ms.append(float(r["ms"]))
    print(f"Voice IRL ({path.name}): {ok}/{n} ok")
    if ms:
        print(f"  task ms  p50={pct(ms, 50):.0f}  p95={pct(ms, 95):.0f}  mean={statistics.mean(ms):.0f}")


def summarize_live(path: Path) -> None:
    if not path.exists():
        print(f"No live debug at {path} (set SKYHAND_LIVE_DEBUG)")
        return
    requests: list[float] = []
    heard: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if "ms" in r and "request" in r:
            requests.append(float(r["ms"]))
        if "heard" in r:
            heard.append(str(r["heard"])[:80])
    print(f"Live debug ({path.name}): {len(requests)} requests, {len(heard)} heard events")
    if requests:
        print(f"  run ms   p50={pct(requests, 50):.0f}  p95={pct(requests, 95):.0f}  mean={statistics.mean(requests):.0f}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", type=Path, default=VOICE)
    ap.add_argument("--live-debug", type=Path, default=LIVE_DEBUG)
    a = ap.parse_args()
    summarize_voice(a.voice)
    summarize_live(a.live_debug)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())