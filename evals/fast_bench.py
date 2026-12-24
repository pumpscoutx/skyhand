"""Fast, parallel benchmark: the same six browser tasks as live_bench.py, run off-screen in
invisible (headless) Chrome instances, many at once. Your screen, mouse and keyboard are never
used, so it can run while you work.

    python evals/fast_bench.py --label X --mode loop|live [--live-model gemini-3.8-live] [--reps 10] [--workers 10]
    python evals/fast_bench.py --report

Each worker has its own Chrome (own profile and downloads folder) and its own copy of the test
site, so the pages' records of what happened never mix. Tasks, wording and success checks are
the same as live_bench.py. What this does not cover: real OS input and Windows UI Automation
(the on-screen benchmark, live_bench.py, does); here input goes into the page as DevTools events
and elements come from the page itself.
"""
from __future__ import annotations

import argparse
import asyncio
import http.server
import json
import os
import random
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
SITE_DIR = HERE / "site"
RESULTS = HERE / "fast_results.jsonl"

# name -> (start page or None, task text, check(log, out)) — the same as live_bench.TASKS
TASKS = {
    "nav": (None, "Open {site}/index.html and go to the Pricing page.",
            lambda log, out: _gets(log, "/pricing.html")),
    "search": ("index.html", "Search this site for blue widget and tell me its price.",
               lambda log, out: _gets(log, "/search.html?q=") and (_said(out, "42.50") or _said(out, "42 dollars and 50"))),
    "form": ("book.html", "Book a table for 4 people on Friday at 7:30 pm under the name Ada, with a window seat, "
                          "and add the note birthday dinner.",
             lambda log, out: _posted(log, lambda r: r.get("page") == "book" and r.get("name") == "Ada" and r.get("guests") == "4"
                                      and r.get("day") == "Friday" and r.get("time") == "19:30" and r.get("window") is True
                                      and "birthday" in (r.get("notes") or "").lower())),
    "pages": ("index.html", "Open the Docs, go to Installation, then to the next page, Configuration, "
                            "and tell me the default port.",
              lambda log, out: _gets(log, "/docs-install.html") and _gets(log, "/docs-config.html") and _said(out, "8123")),
    "download": ("index.html", "Download the 2026 sales report CSV from the Downloads page.",
                 lambda log, out: _gets(log, "/files/report-2026.csv")),
    "workflow": ("shop.html", "Buy the cheapest headphones with express delivery. My name is Ada Lovelace, "
                              "email ada@example.com.",
                 lambda log, out: _posted(log, lambda r: r.get("page") == "shop" and r.get("items") == ["Pulse Mini"]
                                          and r.get("name") == "Ada Lovelace" and r.get("email") == "ada@example.com"
                                          and str(r.get("ship", "")).startswith("Express"))),
    "long": ("index.html", "Check the docs for the default port. Then book a table for 4 people on Friday at 7:30 pm "
                           "under the name Ada with a window seat and the note birthday dinner. Then buy the cheapest "
                           "headphones with express delivery for Ada Lovelace, email ada@example.com. Finally tell me "
                           "the default port.",
             lambda log, out: _gets(log, "/docs-config.html") and _said(out, "8123")
             and _posted(log, lambda r: r.get("page") == "book" and r.get("name") == "Ada" and r.get("guests") == "4"
                         and r.get("day") == "Friday" and r.get("time") == "19:30" and r.get("window") is True)
             and _posted(log, lambda r: r.get("page") == "shop" and r.get("items") == ["Pulse Mini"]
                         and str(r.get("ship", "")).startswith("Express"))),
    "popup": ("popup.html", "Open the Pricing page.",
              lambda log, out: _gets(log, "/pricing.html")
              and not _posted(log, lambda r: r.get("consent") == "accept" or r.get("subscribed"))),
    "gmail": ("compose.html", "Send an email to grace@example.com with the message: this is sky.",
              lambda log, out: _posted(log, lambda r: r.get("page") == "compose" and r.get("to") == ["grace@example.com"]
                                       and "this is sky" in r.get("body", "").lower())
              and not _posted(log, lambda r: r.get("discarded"))),
    "yt": ("index.html", "Search YouTube for lofi hip hop.",
           lambda log, out: "youtube.com/results?search_query=lofi" in out.get("address", "")),
    "wiki": ("index.html", "Open Wikipedia.", lambda log, out: "wikipedia.org" in out.get("address", "")),
    "gsearch": ("index.html", "Google best banana bread recipe.",
                lambda log, out: "google.com/search" in out.get("address", "") and "banana" in out.get("address", "")),
    "email": ("mail.html", "Send an email to grace@example.com with the subject Lunch on Friday and the message: "
                           "Are you free for lunch on Friday at noon?",
              lambda log, out: _posted(log, lambda r: r.get("page") == "mail" and r.get("to") == "grace@example.com"
                                       and r.get("subject", "").lower() == "lunch on friday"
                                       and "noon" in r.get("body", "").lower())),
    "chess": ("chess.html", "Play this chess game as White against the computer until the game is over. Try to win.",
              lambda log, out: _posted(log, lambda r: r.get("page") == "chess")),
}
LIVE_TIMEOUT_S = 150.0
TIMEOUTS = {"chess": 360.0}  # a whole game
IDLE_DONE_S = 4.0


def _gets(log, prefix):
    return any(str(e.get("get", "")).startswith(prefix) for e in log)


def _posted(log, pred):
    return any("get" not in e and pred(e) for e in log)


def _said(out, needle):
    return needle.lower() in " ".join([out.get("summary", "")] + out.get("said", [])).lower()


class Site:
    """One worker's copy of the test site, with its own log."""

    def __init__(self):
        self.log: list[dict] = []
        site = self

        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=str(SITE_DIR), **k)

            def do_GET(self):
                site.log.append({"get": self.path})
                super().do_GET()

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                try:
                    site.log.append(json.loads(body or b"{}"))
                except ValueError:
                    site.log.append({"raw": body.decode("utf-8", "replace")})
                self.send_response(204)
                self.end_headers()

            def log_message(self, *a):
                pass

            def end_headers(self):
                # Every run must reach this server: a page Chrome cached from an earlier run
                # would never show in the log, and its check would fail.
                self.send_header("Cache-Control", "no-store")
                super().end_headers()

            def send_head(self):
                self.headers.replace_header("If-Modified-Since", "") if "If-Modified-Since" in self.headers else None
                return super().send_head()

            def handle(self):
                try:
                    super().handle()
                except ConnectionError:
                    pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Worker:
    """An invisible Chrome and a test site, reused for one task after another."""

    def __init__(self, root: Path):
        self.root = root
        self.site = Site()
        self.dl = Path(tempfile.mkdtemp(prefix="dl-", dir=root))
        self.proc = None
        self.ws = None

    def start(self):
        from skyhand.browser.chrome import launch
        from skyhand.browser.cdp import CDP

        prof = Path(tempfile.mkdtemp(prefix="profile-", dir=self.root))
        self.ws, self.proc = launch(free_port(), headless=True, profile=prof)
        c = CDP(self.ws)
        try:
            c.send("Browser.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(self.dl)})
        finally:
            c.close()

    def stop(self):
        if self.proc:
            self.proc.kill()


async def _setup(worker: Worker, cfg, start: str | None):
    """A fresh tab on the task's start page, its capturer and an executor that acts in the page."""
    from skyhand.browser.lane import BrowserCapture, BrowserExecutor, CDPInput, viewport_display
    from skyhand.browser.session import BrowserTab
    from skyhand.capture.capturer import Capturer
    from skyhand.capture.gate import ChangeGate
    from skyhand.capture.ring import FrameRing
    from skyhand.clock import SessionClock
    from skyhand.elements import ElementStore
    from skyhand.safety import KillSwitch

    worker.site.log.clear()
    for attempt in range(3):  # a busy machine sometimes times out opening a tab: the harness, not the agent
        try:
            tab = await asyncio.to_thread(BrowserTab, worker.ws)
            break
        except Exception:
            if attempt == 2:
                raise
            await asyncio.sleep(1.0)
    url = f"{worker.site.url}/{start}" if start else "about:blank"
    await asyncio.to_thread(tab.navigate, url)
    await asyncio.to_thread(tab.screenshot, cfg.max_edge)  # learn the viewport
    worker.site.log.clear()  # the start page's own load doesn't count
    for f in worker.dl.iterdir():
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass  # still held open by Chrome: the download check compares against what was there
    # Downloads into this worker's folder, on the connection that lives as long as the run
    # (Chrome forgets the setting when the connection that made it closes).
    await asyncio.to_thread(tab.cdp.send, "Browser.setDownloadBehavior",
                            {"behavior": "allow", "downloadPath": str(worker.dl)})
    clock = SessionClock()
    store = ElementStore()
    backend = BrowserCapture(tab, store, asyncio.get_running_loop())
    capturer = Capturer(backend, viewport_display(tab), clock, FrameRing(cfg.ring_size), fps=cfg.fps,
                        max_edge=cfg.max_edge, jpeg_quality=cfg.jpeg_quality,
                        gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s), on_frame=backend.on_frame)
    backend.capturer = capturer
    capturer.start()
    ks = KillSwitch()
    executor = BrowserExecutor(tab, CDPInput(tab), clock, ks, live=True)
    return tab, clock, store, capturer, executor, ks


async def run_loop(worker: Worker, cfg, name: str) -> dict:
    from skyhand.brain import Brain, BrainConfig
    from skyhand.decide import get_decider
    from skyhand.desktop.voice import task_decider_spec
    from skyhand.providers import get_provider
    from skyhand.safety import SafetyGate
    from skyhand.server.extension import _UITelemetry
    from skyhand.tasks import TaskStore

    import live_bench

    start, text, ok = TASKS[name]
    text = text.format(site=worker.site.url)
    tab, clock, store, capturer, executor, ks = await _setup(worker, cfg, start)
    said: list[str] = []

    def emit(ev):
        if ev.get("kind") == "say":
            said.append(ev.get("text", ""))

    tele = _UITelemetry(cfg.runs_dir, clock, forward=emit)
    decider = get_decider(task_decider_spec(cfg), cfg)

    def printer(line):
        line = str(line)
        if line.startswith('say: "') and line.endswith('"'):
            said.append(line[6:-1])

    brain = Brain(provider=get_provider(cfg.provider, cfg), decider=decider, ring=capturer.ring, executor=executor,
                  gate=SafetyGate(decider, mode="off", live=True), clock=clock, telemetry=tele, killswitch=ks,
                  tasks=TaskStore(Path(tempfile.mkdtemp(dir=worker.root)) / "t.sqlite", session=tele.session_id, fresh=True),
                  printer=printer, elements=store,
                  config=BrainConfig(max_turns=cfg.max_turns, done_threshold=cfg.done_threshold, max_seconds=cfg.max_seconds, max_tokens=cfg.max_tokens,
                                     frames_per_turn=cfg.frames_per_turn, app_response_timeout_s=cfg.app_response_timeout_s,
                                     coordinate_space=cfg.coordinate_space, browser=True, dry_run=False))
    executor.on_note = lambda note: brain.feedback.append(note)
    t0 = time.monotonic()
    try:
        res = await asyncio.wait_for(brain.run(text), cfg.max_seconds + 30)
        status, summary = res.status, res.summary
    except Exception as exc:
        status, summary = "error", f"{type(exc).__name__}: {exc}"[:200]
    total = time.monotonic() - t0
    executor.release_all()
    await asyncio.to_thread(capturer.stop)
    tab.close()
    await asyncio.sleep(0.3)
    out = {"summary": summary, "said": said}
    tele.close()
    m = live_bench.metrics(tele.path if tele.path and tele.path.exists() else None)
    return {"task": name, "success": bool(ok(worker.site.log, out)), "status": status, "total_s": round(total, 2),
            "summary": summary[:200], "said": said[-2:], "received": [e for e in worker.site.log if "get" not in e][-2:],
            "first_action_s": m["first_action_s"], "model_calls": m["model_calls"], "turns": m["turns"],
            "ttft_ms": m["ttft_ms"], "cost_usd": None}


async def run_live(worker: Worker, cfg, name: str, model: str) -> dict:
    from skyhand.brain import Brain, BrainConfig
    from skyhand.decide import get_decider
    from skyhand.desktop.voice import task_decider_spec
    from skyhand.live import LiveAgent, Resolver, make_backend
    from skyhand.providers import get_provider
    from skyhand.safety import SafetyGate

    start, text, ok = TASKS[name]
    text = text.format(site=worker.site.url)
    tab, clock, store, capturer, executor, ks = await _setup(worker, cfg, start)
    decider = get_decider(task_decider_spec(cfg), cfg)
    host = BrowserLiveHost(tab, clock, capturer, executor, ks, decider, cfg, [str(worker.dl)])
    backend = make_backend(model if model.startswith("brain:") else f"gemini-live:{model}", cfg, silence_ms=cfg.live_silence_ms)
    agent = LiveAgent(host, backend, Resolver(host.ax_query, None, capturer.ring.newest, chooser=decider), decider)
    host.agent = agent
    said: list[str] = []
    events = {"last": time.monotonic(), "turns": 0}
    t0 = time.monotonic()
    total = 0.0
    summary = {}
    try:
        await agent.start()
        agent.authorize(True)  # this harness starts the request directly, as the app does for a user request
        orig = agent._on_event

        async def watch(ev):
            events["last"] = time.monotonic()
            if ev.kind == "turn_complete":
                events["turns"] += 1
                if agent.agent_text.strip():
                    said.append(agent.agent_text.strip())
            await orig(ev)

        agent._on_event = watch
        t0 = time.monotonic()
        sent_t = clock.now()
        await agent.ask(text)
        last = t0
        limit = TIMEOUTS.get(name, LIVE_TIMEOUT_S)
        while time.monotonic() - t0 < limit:
            await asyncio.sleep(0.2)
            last = max(events["last"], max((c["done_t"] for c in agent.metrics.tool_calls), default=0) - sent_t + t0)
            quiet = time.monotonic() - last
            confirmed = agent.outcome and agent.outcome["status"] == "confirmed"
            if not agent.tasks and events["turns"] and ((quiet > IDLE_DONE_S and not agent.driving)
                                                        or (confirmed and quiet > 1.0)):
                break
        timed_out = time.monotonic() - t0 >= limit
        total = (time.monotonic() - t0) if timed_out else max(last - t0, 0.0)
        calls = agent.metrics.tool_calls
        acts = [c for c in calls if c["name"] == "act"]
        first_action = round(acts[0]["t"] - sent_t, 2) if acts else None
        summary = agent.summary()
        outcome = agent.outcome
        trace = [{k: v for k, v in e.items() if k != "t"} for e in agent.trace][-40:]
        try:
            address = await asyncio.to_thread(tab.url)
        except Exception:
            address = ""
    except Exception as exc:
        calls, first_action, trace, address = [], None, [], ""
        outcome = {"status": "error", "problems": [f"{type(exc).__name__}: {exc}"[:200]]}
    finally:
        await agent.close()
        executor.release_all()
        await asyncio.to_thread(capturer.stop)
        tab.close()
    await asyncio.sleep(0.3)
    said = said + host.shown
    out = {"summary": " ".join(said), "said": said, "address": address}
    return {"task": name, "success": bool(ok(worker.site.log, out)), "status": (outcome or {}).get("status", "no_finish"),
            "total_s": round(total, 2), "summary": out["summary"][:200], "said": said[-2:],
            "received": [e for e in worker.site.log if "get" not in e][-2:], "first_action_s": first_action,
            "model_calls": len(calls), "tools": [c["name"] for c in calls], "turns": events["turns"],
            "cost_usd": summary.get("cost_usd"), "resolver": summary.get("resolver"), "outcome": outcome,
            "drive_steps": agent.drive_steps, "drive_stopped": agent.drive_stopped,
            "trace": trace}


TEXT_JS = r"""
(() => {
  const out = [], W = innerWidth, H = innerHeight;
  const ctl = 'a,button,input,select,textarea,label,[role=button],[role=link]';
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  for (let n = walk.nextNode(); n && out.length < 200; n = walk.nextNode()) {
    const t = n.textContent.replace(/\s+/g, ' ').trim();
    const el = n.parentElement;
    if (!t || !el || seen.has(el) || el.closest(ctl) || el.closest('script,style')) continue;
    seen.add(el);
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.top > H || r.right < 0 || r.left > W) continue;
    if (st.visibility === 'hidden' || st.display === 'none') continue;
    out.push({t: t.slice(0, 160), x: r.left, y: r.top, w: r.width, h: r.height});
  }
  return out;
})()
"""


class BrowserLiveHost:
    """desktop.live.WindowsLiveHost for an invisible browser tab: the page's own elements, input
    as DevTools events, the same dispatch (and its checks) every task uses."""

    can_delegate = False
    prompt_note = ('This is a browser tab with no address bar: to open an address, use act with '
                   'goto "https://..." (goto "back" goes back).')

    async def open_url(self, url):
        await asyncio.to_thread(self.tab.navigate, url)

    def __init__(self, tab, clock, capturer, executor, killswitch, decider, cfg, download_dirs):
        from skyhand.brain import Brain, BrainConfig
        from skyhand.providers import get_provider
        from skyhand.safety import SafetyGate

        self.tab, self.clock, self.capturer, self.ring = tab, clock, capturer, capturer.ring
        self.killswitch, self.executor, self.live = killswitch, executor, True
        self.download_dirs = download_dirs
        self.job = None
        self.agent = None
        self.tasks = None
        self.brain = Brain(provider=get_provider("fake:demo", cfg), decider=decider, ring=self.ring, executor=executor,
                           gate=SafetyGate(decider, mode="off", live=True), clock=clock, killswitch=killswitch,
                           printer=lambda line: None, config=BrainConfig(dry_run=False, browser=True))
        self.brain.task = "Live"
        self._n = 0
        self._text = ""
        self.shown: list[str] = []  # what Skyhand put on screen for the user (say)

    async def emit(self, kind, **kw):
        if kind == "say" and self.agent is not None:
            self.shown.append(kw.get("text", ""))

    async def emit_media(self, channel, data):
        pass

    async def ax_query(self):
        from skyhand.desktop.live import AX_ROLES

        frame = self.ring.newest()
        if frame is None:
            return None
        self._n += 1
        try:
            raw = await asyncio.to_thread(self.tab.elements, f"lv{self._n}")
        except Exception:
            return None
        w, h, _ = self.tab.viewport
        sx, sy = frame.width / max(w, 1.0), frame.height / max(h, 1.0)
        self._text = raw.get("text") or ""
        rows = []
        for e in raw.get("els", []):
            role = {"textbox": "textfield", "searchbox": "textfield", "combobox": "dropdown",
                    "radio": "radiobutton", "option": "listitem", "tab": "tabitem", "clickable": "button"}.get(e["role"], e["role"])
            rows.append({"role": AX_ROLES.get(role, role), "title": e.get("label") or e.get("placeholder") or "",
                         "value": e.get("value", ""), "options": e.get("options"), "x": round(e["x"] * sx), "y": round(e["y"] * sy),
                         "w": max(1, round(e["w"] * sx)), "h": max(1, round(e["h"] * sy))})
        try:  # the address a real window shows in its address bar
            rows.insert(0, {"role": "AXStaticText", "title": f"Page address: {await asyncio.to_thread(self.tab.url)}",
                            "value": "", "x": 0, "y": 0, "w": 1, "h": 1})
        except Exception:
            pass
        try:  # visible text that isn't a control, with where it is (what UI Automation also gives)
            texts = await asyncio.to_thread(self.tab.evaluate, TEXT_JS)
        except Exception:
            texts = []
        for t in texts or []:
            rows.append({"role": "AXStaticText", "title": t["t"], "value": "", "x": round(t["x"] * sx),
                         "y": round(t["y"] * sy), "w": max(1, round(t["w"] * sx)), "h": max(1, round(t["h"] * sy))})
        return rows


    async def start(self, text):
        raise ValueError("delegating is not available here")

    async def stop(self, notify=True):
        if self.agent is not None:
            self.agent.cancel_tools()

    async def publish_tasks(self):
        pass

    def describe(self, t):
        return {}


def _bind_live_act():
    """Use WindowsLiveHost.live_act as is: it only needs .killswitch, .ring, .clock and .brain."""
    from skyhand.desktop.live import WindowsLiveHost

    BrowserLiveHost.live_act = WindowsLiveHost.live_act


def report(path: Path = RESULTS) -> None:
    from live_bench import pct

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for label in dict.fromkeys(r["label"] for r in rows):
        rs = [r for r in rows if r["label"] == label]
        ok = [r for r in rs if r["success"]]
        tot = [r["total_s"] for r in rs]
        fa = [r["first_action_s"] for r in rs if r.get("first_action_s") is not None]
        cost = sum(r.get("cost_usd") or 0 for r in rs)
        claimed = [r for r in rs if r.get("status") in ("confirmed", "done")]
        false_claims = [r for r in claimed if not r["success"]]
        print(f"\n=== {label}: {len(ok)}/{len(rs)} done ({100 * len(ok) / max(len(rs), 1):.0f}%), "
              f"{rs[0].get('engine', '?')} | total p50 {pct(tot, .5)} s p95 {pct(tot, .95)} s | "
              f"first action p50 {pct(fa, .5)} s p95 {pct(fa, .95)} s | "
              + (f"cost ${cost:.2f}, per success ${cost / max(len(ok), 1):.3f} | " if cost else "")
              + f"claimed done but failed: {len(false_claims)}/{len(claimed)}")
        for task in TASKS:
            tr = [r for r in rs if r["task"] == task]
            if tr:
                t = [r["total_s"] for r in tr]
                print(f"  {task:9s} {sum(r['success'] for r in tr):2d}/{len(tr):<2d} p50 {pct(t, .5)} s p95 {pct(t, .95)} s"
                      f"  statuses {dict((s, sum(r.get('status') == s for r in tr)) for s in sorted({r.get('status') for r in tr}))}")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label")
    ap.add_argument("--mode", choices=["loop", "live"], default="loop")
    ap.add_argument("--no-shortcuts", action="store_true", help="leave every request to the model")
    ap.add_argument("--live-model", default="gemini-3.8-live")
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--tasks", default=",".join(TASKS))
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    if a.no_shortcuts:
        import skyhand.live.shortcuts as _sc

        _sc.plan = lambda text: None
    if a.report:
        report()
        return 0
    if not a.label:
        ap.error("--label is required")
    sys.path.insert(0, str(HERE))
    _bind_live_act()
    from skyhand.config import load_config

    cfg = load_config()
    jobs = [t for t in a.tasks.split(",") if t] * a.reps
    random.Random(7).shuffle(jobs)  # tasks interleaved, the same order every time
    queue: asyncio.Queue = asyncio.Queue()
    for j in jobs:
        queue.put_nowait(j)
    root = Path(tempfile.mkdtemp(prefix="skyhand-fast-"))
    engine = f"live:{a.live_model}" if a.mode == "live" else f"loop:{cfg.provider}"
    t_start = time.monotonic()
    done = [0]

    async def work(i: int):
        w = Worker(root)
        await asyncio.to_thread(w.start)
        try:
            while not queue.empty():
                name = queue.get_nowait()
                try:
                    r = await (run_live(w, cfg, name, a.live_model) if a.mode == "live" else run_loop(w, cfg, name))
                except Exception as exc:
                    r = {"task": name, "success": False, "status": "error", "total_s": 0.0,
                         "summary": f"{type(exc).__name__}: {exc}"[:200], "first_action_s": None}
                r.update(label=a.label, engine=engine, worker=i, t=time.time())
                with RESULTS.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(r) + "\n")
                done[0] += 1
                print(f"[{done[0]}/{len(jobs)} {time.monotonic() - t_start:.0f}s] {name}: "
                      f"{'ok' if r['success'] else 'FAIL'} {r['total_s']} s ({r.get('status')})", flush=True)
        finally:
            w.stop()

    try:
        await asyncio.gather(*(work(i) for i in range(min(a.workers, len(jobs)))))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print(f"{len(jobs)} runs in {time.monotonic() - t_start:.0f} s")
    report_rows = RESULTS
    report(report_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
