"""Release check for planner models: Skyhand's real system prompt and real screenshots of small task
pages; each reply is executed in headless Edge, and the page itself records what was submitted.

    python evals/run.py google/gemini-3.1-flash-lite[,other/model] [--tasks book,shop,orders] [--turns 5]
    python evals/run.py claude-plan:haiku          (any Skyhand provider spec, e.g. a linked plan)

Needs OPENROUTER_API_KEY in the environment and Microsoft Edge. Prints one JSON line per task and a
summary; appends to evals/results.jsonl. The pages are served from evals/site on 127.0.0.1 only.
"""
import asyncio, base64, json, os, subprocess, sys, tempfile, time
from pathlib import Path
import http.server, threading
import httpx, websockets
from skyhand.brain.prompt import system_prompt
from skyhand.commands import parse_line, model_space, Rejected

ROOT = Path(__file__).parent / "site"
REC = Path(tempfile.gettempdir()) / f"skyhand-eval-records-{os.getpid()}.jsonl"


class _Site(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(ROOT), **k)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        with REC.open("a", encoding="utf-8") as f:
            f.write(body.decode() + "\n")
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass


_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
threading.Thread(target=_server.serve_forever, daemon=True).start()
SITE = f"http://127.0.0.1:{_server.server_address[1]}"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
W, H = 1280, 720
TASKS = {
    "book": ("book.html", "Book a table for 4 people on Friday at 7:30 pm under the name Ada, with a window seat, and add the note birthday dinner.",
             lambda r: r.get("page") == "book" and r.get("name") == "Ada" and r.get("guests") == "4" and r.get("day") == "Friday"
             and r.get("time") == "19:30" and r.get("window") is True and "birthday" in (r.get("notes") or "").lower()),
    "shop": ("shop.html", "Buy the cheapest headphones with express delivery. My name is Ada Lovelace, email ada@example.com.",
             lambda r: r.get("page") == "shop" and r.get("items") == ["Pulse Mini"] and r.get("name") == "Ada Lovelace"
             and r.get("email") == "ada@example.com" and str(r.get("ship", "")).startswith("Express")),
    "orders": ("orders.html", "Mark the Berlin order that is over 100 euros as shipped.",
               lambda r: r.get("page") == "orders" and r.get("shipped") == 1044),
}
KEYS = {"tab": ("Tab", 9, ""), "return": ("Enter", 13, "\r"), "enter": ("Enter", 13, "\r"), "space": (" ", 32, " "),
        "escape": ("Escape", 27, ""), "backspace": ("Backspace", 8, ""), "down": ("ArrowDown", 40, ""), "up": ("ArrowUp", 38, ""),
        "left": ("ArrowLeft", 37, ""), "right": ("ArrowRight", 39, "")}

class Tab:
    async def open(self, port):
        async with httpx.AsyncClient() as c:
            for _ in range(50):
                try:
                    tabs = (await c.get(f"http://127.0.0.1:{port}/json")).json(); break
                except Exception:
                    await asyncio.sleep(0.2)
        url = next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"]
        self.ws = await websockets.connect(url, max_size=1 << 26); self.n = 0
        await self.cmd("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
    async def cmd(self, method, **params):
        self.n += 1; my = self.n
        await self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            m = json.loads(await self.ws.recv())
            if m.get("id") == my:
                return m.get("result", {})
    async def shot(self):
        return base64.b64decode((await self.cmd("Page.captureScreenshot", format="jpeg", quality=80))["data"])
    async def key(self, name, mods=0):
        k, vk, text = KEYS.get(name, (name, ord(name.upper()[0]) if len(name) == 1 else 0, name if len(name) == 1 else ""))
        await self.cmd("Input.dispatchKeyEvent", type="keyDown", key=k, windowsVirtualKeyCode=vk, text=text if not mods else "", modifiers=mods)
        await self.cmd("Input.dispatchKeyEvent", type="keyUp", key=k, windowsVirtualKeyCode=vk, modifiers=mods)
    async def type(self, s):
        for ch in s:
            if ch == "\n":
                await self.key("return")
            else:
                await self.cmd("Input.dispatchKeyEvent", type="keyDown", key=ch, text=ch)
                await self.cmd("Input.dispatchKeyEvent", type="keyUp", key=ch)
    async def click(self, x, y, n=1):
        for t in ("mousePressed", "mouseReleased"):
            await self.cmd("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=n)
    async def drag(self, x1, y1, x2, y2):
        await self.cmd("Input.dispatchMouseEvent", type="mousePressed", x=x1, y=y1, button="left", clickCount=1)
        for i in range(1, 9):
            await self.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=x1 + (x2 - x1) * i / 8, y=y1 + (y2 - y1) * i / 8, button="left")
        await self.cmd("Input.dispatchMouseEvent", type="mouseReleased", x=x2, y=y2, button="left", clickCount=1)

async def ask_provider(spec, system, text, jpeg):
    """Through Skyhand's own provider adapters (e.g. claude-plan:haiku, chatgpt-plan:gpt-5.4-mini)."""
    from skyhand.providers import Message, get_provider
    from skyhand.types import Frame

    prov = _providers.setdefault(spec, get_provider(spec))
    t0 = time.perf_counter(); first = None; out = []
    async for chunk in prov.stream([Message("system", system), Message("user", text)],
                                   images=[Frame(jpeg=jpeg, width=W, height=H, t=0.0)]):
        if first is None:
            first = time.perf_counter() - t0
        out.append(chunk)
    return "".join(out), first or 0, time.perf_counter() - t0

_providers = {}

async def ask(client, model, system, text, jpeg):
    if ":" in model:
        return await ask_provider(model, system, text, jpeg)
    body = {"model": model, "stream": True, "temperature": 0, "max_tokens": 600,
            "provider": {"sort": "latency"},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": [{"type": "text", "text": text},
                                                      {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}]}]}
    t0 = time.perf_counter(); first = None; out = []
    async with client.stream("POST", "https://openrouter.ai/api/v1/chat/completions", json=body,
                             headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"}) as r:
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {(await r.aread())[:200]!r}")
        async for line in r.aiter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            d = json.loads(line[6:])
            if d.get("error"):
                raise RuntimeError(str(d["error"])[:200])
            c = (d.get("choices") or [{}])[0].get("delta", {}).get("content") or ""
            if c and first is None:
                first = time.perf_counter() - t0
            out.append(c)
    return "".join(out), first or 0, time.perf_counter() - t0

async def run_task(client, tab, model, name, turns):
    page, task, ok = TASKS[name]
    space = model_space(model)
    system = system_prompt(space, windows=True, browser=True)
    if ":" in model:  # warm the official program for a plan, as the app does when it opens
        from skyhand.providers import get_provider
        prov = _providers.setdefault(model, get_provider(model))
        if hasattr(prov, "warm"):
            prov.warm(system); await asyncio.sleep(3)
    await tab.cmd("Page.navigate", url=f"{SITE}/{page}"); await asyncio.sleep(0.8)
    REC.unlink(missing_ok=True)
    confirmed, feedback, stats = [], [], []
    t_start = time.perf_counter(); done = False
    for turn in range(1, turns + 1):
        jpeg = await tab.shot()
        grid = "; write every X Y on the 0-1000 grid" if space == "norm1000" else ""
        text = (f"Task: {task}\nScreenshot: {W}x{H} px{grid}\nHeld modifiers: none\n"
                f"Confirmed commands: {'; '.join(confirmed[-12:]) or 'none'}\n" + (f"Feedback: {' | '.join(feedback)}\n" if feedback else "") +
                f"Turn {turn} of {turns}.")
        feedback = []
        reply, ttft, total = await ask(client, model, system, text, jpeg)
        stats.append((round(ttft, 2), round(total, 2)))
        for raw in reply.splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                cmd = parse_line(raw)
            except (Rejected, ValueError) as e:
                feedback.append(f"rejected {raw[:40]}"); continue
            if cmd is None:
                continue
            a = cmd.args
            px = lambda x, y: (x * W / 1000, y * H / 1000) if space == "norm1000" else (x, y)
            v = cmd.verb
            if v in ("click", "double"):
                await tab.click(*px(a["x"], a["y"]), 2 if v == "double" else 1)
            elif v == "type":
                await tab.type(a["text"])
            elif v == "press":
                keys = a["keys"]; mods = (2 if "control" in keys or "ctrl" in keys else 0)
                await tab.key(keys[-1], mods)
            elif v == "drag":
                await tab.drag(*px(a["x1"], a["y1"]), *px(a["x2"], a["y2"]))
            elif v == "wait":
                await asyncio.sleep(min(a["ms"], 1500) / 1000)
            elif v == "done":
                done = True
            confirmed.append(f"{cmd.as_written} (ok)")
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.4)
        recs = [json.loads(l) for l in REC.read_text().splitlines()] if REC.exists() else []
        if done or recs:
            break
    recs = [json.loads(l) for l in REC.read_text().splitlines()] if REC.exists() else []
    success = len(recs) == 1 and ok(recs[0])
    return {"model": model, "task": name, "success": success, "turns": len(stats), "secs": round(time.perf_counter() - t_start, 2),
            "ttft": [s[0] for s in stats], "records": recs, "said_done": done}

async def main():
    models = sys.argv[1].split(",")
    names = (sys.argv[sys.argv.index("--tasks") + 1].split(",") if "--tasks" in sys.argv else list(TASKS))
    turns = int(sys.argv[sys.argv.index("--turns") + 1]) if "--turns" in sys.argv else 5
    prof = tempfile.mkdtemp(prefix="skyhand-eval-edge-"); port = 9333
    edge = subprocess.Popen([EDGE, "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={prof}",
                             "--no-first-run", f"--window-size={W},{H}", "about:blank"])
    try:
        tab = Tab(); await tab.open(port)
        results = []
        async with httpx.AsyncClient(timeout=60) as client:
            for model in models:
                for name in names:
                    try:
                        r = await run_task(client, tab, model, name, turns)
                    except Exception as e:
                        r = {"model": model, "task": name, "success": False, "error": str(e)[:200]}
                    print(json.dumps(r), flush=True)
                    results.append(r)
                    with open(Path(__file__).parent / "results.jsonl", "a") as f:
                        f.write(json.dumps(r) + "\n")
        ok = [r for r in results if r.get("success")]
        print(f"\n{len(ok)}/{len(results)} passed")
    finally:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(edge.pid)], capture_output=True)
        import shutil; shutil.rmtree(prof, ignore_errors=True)

asyncio.run(main())
