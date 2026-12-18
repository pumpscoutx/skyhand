"""Voice tasks: demo (offline pytest) by default, or opt-in real desktop IRL.

Default — no browser, no mouse on your machine:

    python evals/voice_real_irl.py

Real desktop (you must opt in; drives Chrome and live Gemini):

    python evals/voice_real_irl.py --real-desktop --tasks youtube --timeout 120
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "src"))
WAV_DIR = HERE / "voice_tasks"
HISTORY = Path.home() / ".skyhand" / "app-history.json"
RESULTS = HERE / "voice_irl_results.jsonl"

TASKS = {
    "youtube": "Hey Sky, open YouTube and search for lofi hip hop",
    # Multi-utterance demo WAV (if present); not the default youtube task.
    "youtube_long": None,
    "chess": "Hey Sky, open chess dot com. Play against the computer. No sign up.",
    "shopping": "Hey Sky, open Amazon and search for wireless headphones under one hundred dollars",
}


def sapi_wav(text: str, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".raw.wav")
    ps = (
        f'Add-Type -AssemblyName System.Speech; '
        f'$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; '
        f'$s.Rate = 1; '
        f'$s.SetOutputToWaveFile("{tmp}"); '
        f'$s.Speak("{text.replace(chr(34), chr(39))}"); '
        f'$s.Dispose()'
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    from skyhand.audio.sources import read_wav, resample, write_wav

    pcm, rate = read_wav(tmp)
    if rate != 16000:
        pcm = resample(pcm, rate, 16000)
        rate = 16000
    write_wav(out, pcm, rate)
    tmp.unlink(missing_ok=True)
    return out


def ensure_wavs(names: list[str]) -> dict[str, Path]:
    out = {}
    for name in names:
        if TASKS.get(name) is None:
            path = ROOT / "long.wav"  # youtube_long only
            if not path.exists():
                raise SystemExit(f"missing {path} for task {name}")
            out[name] = path
            with wave.open(str(path), "rb") as w:
                dur = w.getnframes() / w.getframerate()
            print(f"  {path.name}: {dur:.1f}s (repo demo)")
            continue
        text = TASKS[name]
        path = WAV_DIR / f"{name}.wav"
        if not path.exists() or path.stat().st_mtime < time.time() - 86400 * 7:
            print(f"  generating {path.name}: {text[:60]}...")
            sapi_wav(text, path)
        with wave.open(str(path), "rb") as w:
            dur = w.getnframes() / w.getframerate()
        out[name] = path
        print(f"  {path.name}: {dur:.1f}s")
    return out


def history_top() -> list[dict]:
    if not HISTORY.exists():
        return []
    return json.loads(HISTORY.read_text(encoding="utf-8"))


def wait_multi(before_id: int | None, timeout: float) -> list[dict]:
    """Several voice commands in one WAV (e.g. long.wav)."""
    t0 = time.monotonic()
    last_new = t0
    got: list[dict] = []
    while time.monotonic() - t0 < timeout:
        rows = history_top()
        new = [r for r in rows if before_id is None or r.get("id", 0) > before_id]
        if len(new) > len(got):
            got = new
            last_new = time.monotonic()
        if got and time.monotonic() - last_new > 10.0:
            return got
        time.sleep(0.8)
    return got


def wait_task(before_id: int | None, timeout: float, hint: str = "") -> dict | None:
    t0 = time.monotonic()
    seen_new = False
    while time.monotonic() - t0 < timeout:
        rows = history_top()
        for row in rows:
            rid = row.get("id")
            if before_id is not None and rid == before_id:
                continue
            if before_id is not None and rid is not None and rid < before_id:
                continue
            seen_new = True
            st = row.get("status")
            if st in ("done", "error", "stopped", "unverified") and not _busy(row):
                return row
            if seen_new and st in ("done", "error", "stopped") and (time.monotonic() - t0) > 20:
                return row
            if seen_new and st == "error" and row.get("ms", 0) < 5000:
                return row  # provider limit, etc.
            break  # only consider newest history row per poll
        time.sleep(0.8)
    return None


def task_metrics(row: dict) -> dict:
    """Summarize a finished app-history row (for IRL logs; no desktop required to unit-test)."""
    steps = row.get("steps") or []
    notes = [s for s in steps if s.get("kind") == "note"]
    acts = [s for s in steps if s.get("kind") == "action"]
    return {
        "step_count": len(steps),
        "action_count": len(acts),
        "first_note": (notes[0].get("label") or "")[:200] if notes else "",
        "first_action": (acts[0].get("label") or "")[:120] if acts else "",
    }


def _busy(row: dict) -> bool:
    """Runner still going when status empty and ms tiny."""
    return row.get("status") in (None, "") and row.get("ms", 0) < 500


def stop_installed_tray() -> None:
    subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Stop-Process -Name Skyhand -Force -ErrorAction SilentlyContinue"],
        capture_output=True,
    )


def kill_test_apps() -> None:
    for pat in ("python.exe",):
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -like '*skyhand.cli app*' } | "
             "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"],
            capture_output=True,
        )


async def run_task(name: str, wav: Path, timeout: float) -> dict:
    before = history_top()
    before_id = before[0]["id"] if before else None
    env = os.environ.copy()
    env["SKYHAND_VOICE_FILE"] = str(wav)
    env["PYTHONPATH"] = str(ROOT / "src")
    env.pop("SKYHAND_LIVE_DEBUG", None)
    stop_installed_tray()
    kill_test_apps()
    await asyncio.sleep(1.0)
    proc = subprocess.Popen(
        [sys.executable, "-m", "skyhand.cli", "app", "--background"],
        cwd=str(ROOT),
        env=env,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
    )
    print(f"  app pid {proc.pid}, listening for WAV ({wav.name})...")
    warmup_s = float(os.environ.get("SKYHAND_IRL_WARMUP_S", "8"))
    # STT connect + first listen (SKYHAND_VOICE_FILE uses direct mode from win_shell).
    await asyncio.sleep(warmup_s)
    if name == "youtube_long" and wav.name == "long.wav":
        rows = await asyncio.to_thread(wait_multi, before_id, timeout)
        kill_test_apps()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        if not rows:
            return {"task": name, "ok": False, "error": "timeout", "wav": str(wav)}
        ok = all(r.get("status") == "done" for r in rows)
        return {
            "task": name,
            "ok": ok,
            "commands": len(rows),
            "status": rows[0].get("status"),
            "ms_total": sum(r.get("ms") or 0 for r in rows),
            "per_command": [{"text": r.get("text"), "ms": r.get("ms"), "status": r.get("status")} for r in rows],
            "wav": str(wav),
            "t": time.time(),
        }
    row = await asyncio.to_thread(wait_task, before_id, timeout, TASKS.get(name) or name)
    kill_test_apps()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    if row is None:
        return {"task": name, "ok": False, "error": "timeout", "wav": str(wav)}
    m = task_metrics(row)
    return {
        "task": name,
        "ok": row.get("status") == "done",
        "status": row.get("status"),
        "ms": row.get("ms"),
        "live": row.get("live"),
        "text": row.get("text"),
        "summary": (row.get("summary") or "")[:300],
        "metrics": m,
        "wav": str(wav),
        "warmup_s": warmup_s,
        "t": time.time(),
    }


def run_demo(task_names: list[str] | None = None) -> int:
    """Offline live/shortcut checks (fake backend); does not start the tray app or act on the desktop."""
    shared = [
        "tests/test_voice_eval_helpers.py",
        "tests/test_live_navigation_guard.py",
        "tests/test_live_reflex.py",
        "tests/test_live_engine.py",
        "tests/test_live_shortcuts.py",
        "tests/test_live_windows.py",
        "tests/test_live_delegate.py",
        "tests/test_live_policy.py",
    ]
    by_task = {
        "youtube": ["tests/test_voice_task_demos.py", "tests/test_live.py"],
        "chess": ["tests/test_voice_task_demos.py"],
        "shopping": ["tests/test_voice_task_demos.py"],
    }
    if task_names:
        tests = ["tests/test_voice_task_demos.py"]
        for n in task_names:
            tests.extend(by_task.get(n, []))
        # stable order, no dupes
        tests = list(dict.fromkeys(tests + shared))
        title = f"Demo mode — tasks: {', '.join(task_names)} (no browser/mouse on your PC)\n"
    else:
        tests = shared + ["tests/test_voice_task_demos.py", "tests/test_live.py"]
        title = "Demo mode (offline tests; your browser and desktop are not used):\n"
    env = os.environ.copy()
    env.setdefault("PYTHONPATH", str(ROOT / "src"))
    print(title)
    rc = subprocess.call([sys.executable, "-m", "pytest", *tests, "-q"], cwd=str(ROOT), env=env)
    log = HERE / "voice_demo_results.jsonl"
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"tasks": task_names or "all", "ok": rc == 0, "t": time.time()}) + "\n")
    return rc


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="youtube,chess,shopping")
    ap.add_argument("--timeout", type=float, default=150.0)
    ap.add_argument(
        "--real-desktop",
        action="store_true",
        help="drive this PC (browser, mouse, keys). Default is demo pytest only.",
    )
    a = ap.parse_args()
    names = [x.strip() for x in a.tasks.split(",") if x.strip()]
    for n in names:
        if n not in TASKS:
            ap.error(f"unknown task {n!r}")
    if not a.real_desktop and os.environ.get("SKYHAND_IRL_OK") != "1":
        return run_demo(names)
    print("WAV files:")
    wavs = ensure_wavs(names)
    print("\nReal desktop voice IRL (dev app, live engine from ~/.skyhand/app.json)\n")
    lines = []
    for name in names:
        print(f"=== {name} ===")
        r = await run_task(name, wavs[name], a.timeout)
        lines.append(r)
        with RESULTS.open("a", encoding="utf-8") as f:
            f.write(json.dumps(r) + "\n")
        flag = "OK" if r.get("ok") else r.get("status") or r.get("error")
        print(f"  -> {flag} | {r.get('ms')} ms | {(r.get('summary') or '')[:120]}\n")
    ok = sum(1 for r in lines if r.get("ok"))
    print(f"Done: {ok}/{len(lines)} succeeded. Log: {RESULTS}")
    return 0 if ok == len(lines) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))