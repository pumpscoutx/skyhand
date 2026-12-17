"""Live computer-use benchmark: the app's own task runner drives a real, visible Chrome window
through six browser tasks on local test pages (evals/site, served on 127.0.0.1 only). The pages
record what was done, so success is checked from what happened, not from what the model says.

    python evals/live_bench.py --label before [--runs 3] [--tasks nav,search] [--provider SPEC]
    python evals/live_bench.py --report            (p50/p95 per label and task)

Each run: a fresh Chrome window (its own profile, downloads into a temp folder) on the start
page, then the task, live, with your keyboard and mouse left alone. Results go to
evals/live_results.jsonl, one line per run, with the per-step clocks from the run's log.
Windows only (the app's runner, real input).
"""
from __future__ import annotations

import argparse
import asyncio
import http.server
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE_DIR = HERE / "site"
RESULTS = HERE / "live_results.jsonl"
_src = next((sys.argv[i + 1] for i, x in enumerate(sys.argv[:-1]) if x == "--src"), str(HERE.parent / "src"))
sys.path.insert(0, _src)  # --src: run another checkout's Skyhand (a "before" baseline) on the same tasks

LOG: list[dict] = []
LAST_DOWNLOADS: Path | None = None  # the test window's own downloads folder  # what the pages saw: {"get": path} or a posted record
LOCK = threading.Lock()


class _Site(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(SITE_DIR), **k)

    def do_GET(self):
        with LOCK:
            LOG.append({"get": self.path})
        super().do_GET()

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            rec = json.loads(body or b"{}")
        except ValueError:
            rec = {"raw": body.decode("utf-8", "replace")}
        with LOCK:
            LOG.append(rec)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass  # Chrome closed while connected: not a result


def gets(prefix: str) -> bool:
    return any(str(e.get("get", "")).startswith(prefix) for e in LOG)


def posted(pred) -> bool:
    return any("get" not in e and pred(e) for e in LOG)


def said(out: dict, *needles: str) -> bool:
    text = " ".join([out.get("summary", "")] + out.get("said", [])).lower()
    return all(n.lower() in text for n in needles)


# name -> (start page or None for a new tab, task text with {site}, success check)
TASKS = {
    "nav": (None, "Open {site}/index.html and go to the Pricing page.",
            lambda out: gets("/pricing.html")),
    "search": ("index.html", "Search this site for blue widget and tell me its price.",
               lambda out: gets("/search.html?q=") and (said(out, "42.50") or said(out, "42 dollars and 50"))),
    "form": ("book.html", "Book a table for 4 people on Friday at 7:30 pm under the name Ada, with a window seat, "
                          "and add the note birthday dinner.",
             lambda out: posted(lambda r: r.get("page") == "book" and r.get("name") == "Ada" and r.get("guests") == "4"
                                and r.get("day") == "Friday" and r.get("time") == "19:30" and r.get("window") is True
                                and "birthday" in (r.get("notes") or "").lower())),
    "pages": ("index.html", "Open the Docs, go to Installation, then to the next page, Configuration, "
                            "and tell me the default port.",
              lambda out: gets("/docs-install.html") and gets("/docs-config.html") and said(out, "8123")),
    "download": ("index.html", "Download the 2026 sales report CSV from the Downloads page.",
                 lambda out: gets("/files/report-2026.csv")),
    "workflow": ("shop.html", "Buy the cheapest headphones with express delivery. My name is Ada Lovelace, "
                              "email ada@example.com.",
                 lambda out: posted(lambda r: r.get("page") == "shop" and r.get("items") == ["Pulse Mini"]
                                    and r.get("name") == "Ada Lovelace" and r.get("email") == "ada@example.com"
                                    and str(r.get("ship", "")).startswith("Express"))),
}

CHROME = next((p for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                           os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
                           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe") if os.path.exists(p)), None)


def open_chrome(url: str, root: Path) -> tuple[subprocess.Popen, Path]:
    """A fresh Chrome window on `url`: its own profile, downloads into a temp folder, maximized, in front."""
    prof = Path(tempfile.mkdtemp(prefix="profile-", dir=root))
    dl = Path(tempfile.mkdtemp(prefix="downloads-", dir=root))
    global LAST_DOWNLOADS
    LAST_DOWNLOADS = dl
    (prof / "Default").mkdir(parents=True)
    (prof / "Default" / "Preferences").write_text(json.dumps(
        {"download": {"default_directory": str(dl), "prompt_for_download": False},
         "profile": {"exit_type": "Normal"}, "browser": {"has_seen_welcome_page": True}}), encoding="utf-8")
    p = subprocess.Popen([CHROME, f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
                          "--disable-sync", "--lang=en-US", "--start-maximized", "--new-window", url])
    time.sleep(3.0)
    title = TITLES.get(url.rsplit("/", 1)[-1], "about:blank")
    for _ in range(3):
        _to_front(title)
        time.sleep(0.5)
        if title in _front_title():
            return p, prof
    close_chrome(prof)
    # Never run a task against whatever else is in front (your own browser).
    raise RuntimeError(f"the test window ({title}) did not come to the front; is someone using the computer?")


def _front_title() -> str:
    import ctypes

    u = ctypes.windll.user32
    buf = ctypes.create_unicode_buffer(256)
    u.GetWindowTextW(u.GetForegroundWindow(), buf, 256)
    return buf.value


TITLES = {"index.html": "Northwind Tools", "book.html": "Table booking", "shop.html": "Gearbox shop"}


def _to_front(title: str) -> None:
    import ctypes

    u = ctypes.windll.user32
    hits = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(h, _):
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        if u.IsWindowVisible(h) and buf.value.endswith("Google Chrome") and title in buf.value:
            hits.append(h)
        return True

    u.EnumWindows(each, 0)
    if hits:
        u.keybd_event(0x12, 0, 0, 0)  # a tap of Alt lets this process bring a window forward
        u.keybd_event(0x12, 0, 2, 0)
        u.ShowWindow(hits[0], 3)
        u.SetForegroundWindow(hits[0])


def close_chrome(prof: Path) -> None:
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | Where-Object {{ $_.CommandLine -like '*{prof}*' }}"
                    " | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"],
                   capture_output=True)


def metrics(log_path: Path | None) -> dict:
    """The per-step clocks of one run, from its log."""
    m = {"model_calls": 0, "turns": 0, "decisions": 0, "frames_sent": 0, "ttft_ms": [], "dispatch_ms": [],
         "app_response_ms": [], "wait_ms": 0.0, "between_turns_ms": [], "first_action_s": None, "interrupts": 0,
         "failed_actions": 0}
    if log_path is None:
        return m
    ev = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    turns = [e for e in ev if e.get("type") == "turn"]
    dones = [e for e in ev if e.get("type") == "turn_done"]
    decisions = [e for e in ev if e.get("type") == "decision"]
    m["turns"], m["decisions"] = len(turns), len(decisions)
    m["model_calls"] = len(turns) + len(decisions)
    m["frames_sent"] = len(turns) + sum(1 for d in decisions
                                        if any(a.get("name") in ("step_done", "needs_replan") for a in d.get("answers", [])))
    m["ttft_ms"] = [round(d["ttft_ms"]) for d in dones if d.get("ttft_ms")]
    m["interrupts"] = sum(1 for e in ev if e.get("type") == "interrupt")
    start = next((e for e in ev if e.get("type") == "startup"), None)
    if start:  # where the time before the first model request went (newer builds log it)
        m["startup"] = {k: v for k, v in start.items() if k not in ("t", "type")}
    first = next((e for e in turns), None)
    m["first_request_s"] = round(first["request_t"], 2) if first and first.get("request_t") else None
    firsts = []
    for e in ev:
        if e.get("type") != "timing":
            continue
        c = e.get("clocks") or {}
        verb = e.get("command", "").split(" ")[0]
        if c.get("dispatch") is not None:
            m["dispatch_ms"].append(round(c["dispatch"]))
        if c.get("app_response") is not None:
            m["app_response_ms"].append(round(c["app_response"]))
        if verb == "wait" and e.get("dispatched_t") and e.get("line_done_t"):
            m["wait_ms"] += (e["dispatched_t"] - e["line_done_t"]) * 1000
        if verb not in ("wait", "say", "done", "note", "task", "inspect") and e.get("dispatched_t"):
            firsts.append(e["dispatched_t"])
    m["first_action_s"] = round(min(firsts), 2) if firsts else None
    for d in dones:
        nxt = [t for t in turns if t["t"] > d["t"]]
        if nxt:
            m["between_turns_ms"].append(round((nxt[0].get("request_t", nxt[0]["t"]) - d["t"]) * 1000))
    m["wait_ms"] = round(m["wait_ms"])
    return m


async def run_one(name: str, cfg, site: str, root: Path) -> dict:
    from skyhand.desktop.runner import run_screen_task

    start, text, ok = TASKS[name]
    text = text.format(site=site)
    with LOCK:
        LOG.clear()
    chrome, prof = open_chrome(f"{site}/{start}" if start else "about:blank", root)
    with LOCK:
        LOG.clear()  # the start page's own load doesn't count
    said_lines: list[str] = []
    failed = [0]

    def emit(ev):
        if ev.get("kind") == "say":
            said_lines.append(ev.get("text", ""))
        if ev.get("kind") == "action.done" and ev.get("error"):
            failed[0] += 1

    async def confirm(*a, **k):
        return True

    before = set(Path(cfg.runs_dir).glob("*.jsonl"))
    t0 = time.monotonic()
    try:
        res = await run_screen_task(cfg, text, True, emit, confirm, {})
    finally:
        total = time.monotonic() - t0
    time.sleep(0.5)  # a last request (a download) reaches the server
    new = sorted(set(Path(cfg.runs_dir).glob("*.jsonl")) - before, key=lambda p: p.stat().st_mtime)
    out = {"summary": res.get("summary", ""), "said": said_lines}
    success = bool(ok(out))
    with LOCK:
        received = [e for e in LOG if "get" not in e][-3:]  # what the page was sent (forms), for failures
    close_chrome(prof)
    m = metrics(new[-1] if new else None)
    m["failed_actions"] = failed[0]
    return {"task": name, "success": success, "status": res.get("status"), "total_s": round(total, 2),
            "summary": out["summary"][:200], "said": said_lines[-3:], "received": received, "log": str(new[-1]) if new else None, **m}


IDLE_DONE_S = 4.0  # live mode: the model has been quiet this long after acting -> it has finished
LIVE_TIMEOUT_S = 60.0


async def run_one_live(name: str, cfg, site: str, root: Path) -> dict:
    """The same task, spoken to the realtime model as text; it watches the screen stream and acts."""
    from skyhand.desktop.live import close_live, open_live

    start, text, ok = TASKS[name]
    text = text.format(site=site)
    chrome, prof = open_chrome(f"{site}/{start}" if start else "about:blank", root)
    with LOCK:
        LOG.clear()
    said: list[str] = []
    failed = [0]

    def emit(ev):
        if ev.get("kind") == "action.done" and ev.get("error"):
            failed[0] += 1

    host = agent = None
    t0 = time.monotonic()
    events = {"last": t0, "turns": 0}
    try:
        host, agent = await open_live(cfg, emit)
        if os.environ.get("BENCH_DEBUG"):
            read = host.ax_query

            async def logged():
                els = await read()
                print(f"  ax {host.clock.now():.1f}s: {len(els or [])} elements, links "
                      f"{[e.get('title') for e in els or [] if e.get('role') == 'AXLink'][:5]}", flush=True)
                return els

            host.ax_query = logged
            agent.resolver.ax_query = logged
        orig = agent._on_event

        async def watch(ev):
            events["last"] = time.monotonic()
            if ev.kind == "turn_complete":
                events["turns"] += 1
                if agent.agent_text.strip():
                    said.append(agent.agent_text.strip())
            await orig(ev)

        agent._on_event = watch
        host.download_dirs = [str(LAST_DOWNLOADS)] if LAST_DOWNLOADS else []
        agent.begin(text)
        t0 = time.monotonic()
        sent_t = host.clock.now()
        await agent.backend.send_text(text)
        while time.monotonic() - t0 < LIVE_TIMEOUT_S:
            await asyncio.sleep(0.2)
            busy = bool(agent.tasks)
            last = max(events["last"], max((c["done_t"] for c in agent.metrics.tool_calls), default=0) - sent_t + t0)
            quiet = time.monotonic() - last
            if not busy and events["turns"] and (quiet > IDLE_DONE_S or
                                                 (agent.outcome and agent.outcome["status"] == "confirmed" and quiet > 1.0)):
                break
        total = max(last - t0, 0.0) if time.monotonic() - t0 < LIVE_TIMEOUT_S else time.monotonic() - t0
        calls = agent.metrics.tool_calls
        acts = [c for c in calls if c["name"] == "act"]
        gaps = [round((b["t"] - a["done_t"]) * 1000) for a, b in zip(calls, calls[1:])]
        summary = agent.summary()
        outcome = agent.outcome
        trace = [{k: (str(v)[:160] if k in ("args", "result") else v) for k, v in e.items()} for e in agent.trace[-40:]]
    finally:
        await close_live(host, agent)
    time.sleep(0.5)
    out = {"summary": " ".join(said), "said": said}
    success = bool(ok(out))
    with LOCK:
        received = [e for e in LOG if "get" not in e][-3:]  # what the page was sent (forms), for failures
    close_chrome(prof)
    return {"task": name, "success": success, "status": "live", "total_s": round(total, 2), "summary": out["summary"][:200], "received": received,
            "said": said[-3:], "log": None, "turns": events["turns"], "model_calls": len(calls),
            "tool_calls": [c["name"] for c in calls], "decisions": summary["decisions"],
            "frames_sent": summary["frames_sent"], "first_action_s": round(acts[0]["t"] - sent_t, 2) if acts else None,
            "between_tools_ms": gaps, "ttft_ms": [], "dispatch_ms": [], "app_response_ms": [], "wait_ms": 0,
            "between_turns_ms": gaps, "interrupts": host.user_interrupts if host else 0, "failed_actions": failed[0],
            "resolver": summary["resolver"], "cost_usd": summary["cost_usd"], "outcome": outcome, "errors": summary["errors"], "trace": trace}


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 2)


def report() -> None:
    rows = [json.loads(line) for line in RESULTS.read_text(encoding="utf-8").splitlines() if line.strip()]
    labels = list(dict.fromkeys(r["label"] for r in rows))
    fields = ("total_s", "first_request_s", "first_action_s", "model_calls", "turns", "frames_sent", "wait_ms")
    for label in labels:
        rs = [r for r in rows if r["label"] == label]
        print(f"\n=== {label}: {len(rs)} runs, success {sum(r['success'] for r in rs)}/{len(rs)}, "
              f"model {rs[0].get('provider', '?')}")
        allttft = [x for r in rs for x in r["ttft_ms"]]
        allbetween = [x for r in rs for x in r["between_turns_ms"]]
        alldisp = [x for r in rs for x in r["dispatch_ms"]]
        print(f"  all tasks: total p50 {pct([r['total_s'] for r in rs], .5)} s p95 {pct([r['total_s'] for r in rs], .95)} s | "
              f"model reply p50 {pct(allttft, .5)} ms p95 {pct(allttft, .95)} ms | between turns p50 {pct(allbetween, .5)} ms "
              f"p95 {pct(allbetween, .95)} ms | action start p50 {pct(alldisp, .5)} ms p95 {pct(alldisp, .95)} ms")
        for task in TASKS:
            tr = [r for r in rs if r["task"] == task]
            if not tr:
                continue
            cells = []
            for f in fields:
                vals = [r[f] for r in tr if r.get(f) is not None]
                cells.append(f"{f} p50 {pct(vals, .5)} p95 {pct(vals, .95)}")
            print(f"  {task:9s} ok {sum(r['success'] for r in tr)}/{len(tr)} | " + " | ".join(cells))


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--tasks", default=",".join(TASKS))
    ap.add_argument("--provider")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--mode", choices=["loop", "live"], default="loop",
                    help="loop: screenshot -> reply -> act (the task runner); live: the realtime model streams the screen")
    ap.add_argument("--src", help="the Skyhand source folder to run (default: this checkout)")
    a = ap.parse_args()
    if a.report:
        report()
        return 0
    if not a.label:
        ap.error("--label is required for a run")
    if CHROME is None:
        print("Google Chrome was not found")
        return 2
    from skyhand.config import load_config

    cfg = load_config()
    if a.provider:
        cfg.provider = a.provider
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_address[1]}"
    root = Path(tempfile.mkdtemp(prefix="skyhand-bench-"))
    names = [t for t in a.tasks.split(",") if t]
    try:
        for i in range(a.runs):
            for name in names:
                if a.mode == "live":
                    r = await run_one_live(name, cfg, site, root)
                    r.update(label=a.label, run=i + 1, provider=cfg.live_provider, t=time.time())
                else:
                    r = await run_one(name, cfg, site, root)
                    r.update(label=a.label, run=i + 1, provider=cfg.provider, t=time.time())
                with RESULTS.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(r) + "\n")
                print(f"{a.label} {name} #{i + 1}: {'ok' if r['success'] else 'FAIL'} {r['total_s']} s, "
                      f"{r['turns']} turns, {r['model_calls']} model calls, first action {r['first_action_s']} s",
                      flush=True)
    finally:
        server.shutdown()
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
