"""The browser extension's link to the brain (/v1/extension).

Security tests need no browser. The end-to-end test plays the extension in
Python: it relays the brain's DevTools calls to a real headless Chromium the
way extension/background.js does with chrome.debugger (tab ids in, Target.*
answered from tabs), and checks that a live task types and clicks in the page.
"""
from __future__ import annotations

import asyncio
import http.server
import json
import subprocess
import threading
from contextlib import asynccontextmanager

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve as listen
from websockets.exceptions import ConnectionClosed, InvalidStatus

from skyhand.config import Config

EXT_ORIGIN = "chrome-extension://" + "a" * 32


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


@asynccontextmanager
async def brain(monkeypatch, cfg):
    from skyhand import server

    ready = asyncio.get_running_loop().create_future()

    @asynccontextmanager
    async def capture_port(*args, **kwargs):
        async with listen(*args, **kwargs) as listener:
            ready.set_result(listener.sockets[0].getsockname()[1])
            yield listener

    monkeypatch.setattr(server, "listen", capture_port)
    task = asyncio.create_task(server.serve("127.0.0.1", 0, cfg))
    try:
        yield await asyncio.wait_for(ready, 5)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def closed_reason(ws) -> tuple[int, str]:
    with pytest.raises(ConnectionClosed):
        while True:
            await ws.recv()
    return ws.close_code, ws.close_reason


def test_only_the_paired_extension_gets_in(home, monkeypatch):
    from skyhand.server.extension import pairing_token

    token = pairing_token()
    assert len(token) >= 16 and pairing_token() == token  # stable once made

    async def run():
        async with brain(monkeypatch, Config()) as port:
            url = f"ws://127.0.0.1:{port}"
            # A web page cannot reach either endpoint.
            for path in ("/v1/extension", "/v1/session"):
                with pytest.raises(InvalidStatus):
                    await connect(url + path, origin="https://evil.example", proxy=None)
            # No origin (a local process) cannot use the extension path...
            async with connect(url + "/v1/extension", proxy=None) as ws:
                assert (await closed_reason(ws))[0] == 1008
            # ...and the extension cannot open an app session.
            async with connect(url + "/v1/session", origin=EXT_ORIGIN, proxy=None) as ws:
                assert (await closed_reason(ws))[0] == 1008
            # The extension with the wrong code is told to pair.
            async with connect(url + "/v1/extension", origin=EXT_ORIGIN, proxy=None) as ws:
                await ws.send(json.dumps({"type": "hello", "token": "nope"}))
                code, reason = await closed_reason(ws)
                assert code == 1008 and "pairing" in reason
            # With the code it is welcomed and answered.
            async with connect(url + "/v1/extension", origin=EXT_ORIGIN, proxy=None) as ws:
                await ws.send(json.dumps({"type": "hello", "token": token}))
                assert json.loads(await ws.recv())["type"] == "hello.ok"
                await ws.send(json.dumps({"type": "ping"}))
                got = json.loads(await ws.recv())
                if got["type"] == "page.read":  # (the warm-up read the app asks for once linked)
                    got = json.loads(await ws.recv())
                assert got["type"] == "pong"

    asyncio.run(run())


# ------------------------------------------------------------------ end to end
PAGE = b"""<!doctype html><title>form</title>
<input id=name placeholder=Name>
<button id=go onclick="document.getElementById('out').textContent='Hi '+document.getElementById('name').value">Go</button>
<div id=out></div>"""
SCRIPT = 'type #1 "Ada"\npress #2\n---\ndone "greeted Ada"\n'
FORWARD = {"Page.domContentEventFired", "Page.navigatedWithinDocument", "Page.frameNavigated",
           "Runtime.executionContextsCleared"}


@pytest.fixture(scope="module")
def page_url():
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()


@pytest.fixture(scope="module")
def chromium(page_url, tmp_path_factory):
    """Headless Chromium, started before any test changes HOME (it needs the real profile env)."""
    import socket

    from skyhand.browser.chrome import find_browser, launch

    if not find_browser():
        pytest.skip("no Chromium-based browser installed")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    ws_url, proc = launch(port, headless=True, url=page_url, profile=tmp_path_factory.mktemp("profile"))
    yield ws_url
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(10)


def test_extension_runs_a_live_task_in_the_users_tab(chromium, home, monkeypatch, page_url):
    from skyhand.browser.cdp import CDP
    from skyhand.server.extension import pairing_token

    script = home / "script.txt"
    script.write_text(SCRIPT)
    monkeypatch.setenv("SKYHAND_FAKE_SCRIPT_FILE", str(script))
    # The extension refuses live mode for scripted models; this test scripts on purpose.
    import skyhand.config as config_mod

    real_split = config_mod.split_spec
    monkeypatch.setattr(config_mod, "split_spec", lambda s: ("scripted", "") if s.startswith("fake") else real_split(s))
    cfg = Config(provider="fake:script", decider="local", runs_dir=str(home / "runs"), data_dir=str(home))

    chrome = CDP(chromium)
    try:
        page = next(t for t in chrome.send("Target.getTargets")["targetInfos"] if t["type"] == "page")
        tabs = {"7": page["targetId"]}  # extension tab id -> real target
        events: list[dict] = []

        async def run():
            loop = asyncio.get_running_loop()
            async with brain(monkeypatch, cfg) as port, connect(
                f"ws://127.0.0.1:{port}/v1/extension", origin=EXT_ORIGIN, proxy=None, max_size=None
            ) as ws:

                def on_event(method, params, session):
                    if method in FORWARD:
                        asyncio.run_coroutine_threadsafe(
                            ws.send(json.dumps({"type": "cdp.event", "method": method, "params": params, "sessionId": session})), loop)

                chrome.on_event(on_event)

                async def relay(msg):
                    method, params = msg["method"], dict(msg.get("params") or {})
                    try:
                        if method == "Target.getTargets":
                            result = {"targetInfos": [{"targetId": "7", "type": "page", "url": page_url}]}
                        elif method in {"Target.attachToTarget", "Target.activateTarget"}:
                            params["targetId"] = tabs[params["targetId"]]
                            result = await asyncio.to_thread(chrome.send, method, params)
                        else:
                            result = await asyncio.to_thread(chrome.send, method, params, msg.get("sessionId"))
                        await ws.send(json.dumps({"type": "cdp.result", "id": msg["id"], "result": result}))
                    except Exception as exc:
                        await ws.send(json.dumps({"type": "cdp.result", "id": msg["id"], "error": str(exc)}))

                await ws.send(json.dumps({"type": "hello", "token": pairing_token()}))
                assert json.loads(await ws.recv())["type"] == "hello.ok"
                await ws.send(json.dumps({"type": "task.start", "text": "greet Ada", "tabId": 7, "live": True}))
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 60))
                    if msg["type"] == "cdp.call":
                        asyncio.create_task(relay(msg))
                    elif msg["type"] == "confirm.request":
                        await ws.send(json.dumps({"type": "confirm.reply", "id": msg["id"], "ok": True}))
                    elif msg["type"] == "task.event":
                        events.append(msg)
                    elif msg["type"] == "task.done":
                        return msg

        done = asyncio.run(run())
        assert done["status"] in {"done", "unverified"}, done
        session = chrome.send("Target.attachToTarget", {"targetId": page["targetId"], "flatten": True})["sessionId"]
        out = chrome.send("Runtime.evaluate", {"expression": "document.getElementById('out').textContent",
                                               "returnByValue": True}, session)["result"]["value"]
        assert out == "Hi Ada"
        kinds = [e["kind"] for e in events]
        assert "started" in kinds and "thinking" in kinds
        actions = [e for e in events if e["kind"] == "action"]
        # The UI gets where each element action lands, to draw its cursor there.
        assert [a["verb"] for a in actions] == ["el_type", "el_press"]
        assert all(a["x"] > 0 and a["rect"]["w"] > 0 for a in actions)
        assert 'type #1 "Ada"' in actions[0]["text"] and "Name" in actions[0]["text"]
    finally:
        chrome.close()
