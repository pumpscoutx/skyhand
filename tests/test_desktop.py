"""Model connections, key storage, the native helper and the desktop app server."""
from __future__ import annotations

import asyncio
import io
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve as listen
from websockets.exceptions import ConnectionClosed

from skyhand import keystore
from skyhand.config import Config, load_config, save_settings
from skyhand.providers import catalog
from skyhand.server import models_api, nativehost

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("SKYHAND_KEYSTORE", "file")
    for name in ("OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("skyhand.config.settings_path", lambda: tmp_path / ".skyhand" / "settings.toml")
    return tmp_path


# ------------------------------------------------------------------ keys
def test_file_keystore_round_trip_is_private(home):
    keystore.set("OPENAI_API_KEY", "sk-test-1234567890")
    assert keystore.get("OPENAI_API_KEY") == "sk-test-1234567890"
    assert keystore.hint("sk-test-1234567890") == "…7890"
    if sys.platform != "win32":
        assert (home / ".skyhand" / "keys.json").stat().st_mode & 0o077 == 0
    keystore.delete("OPENAI_API_KEY")
    assert keystore.get("OPENAI_API_KEY") is None
    with pytest.raises(keystore.KeyStoreError):
        keystore.set("bad name", "x" * 20)
    with pytest.raises(keystore.KeyStoreError):
        keystore.set("OPENAI_API_KEY", "two\nlines")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager")
def test_windows_credential_manager_round_trip(monkeypatch):
    monkeypatch.delenv("SKYHAND_KEYSTORE", raising=False)
    monkeypatch.setattr(keystore, "SERVICE", "ai.skyhand.test")
    try:
        keystore.set("SKYHAND_TEST_KEY", "sk-cred-manager-ünï-0001")
        assert keystore.get("SKYHAND_TEST_KEY") == "sk-cred-manager-ünï-0001"
        assert keystore.has("SKYHAND_TEST_KEY")
    finally:
        keystore.delete("SKYHAND_TEST_KEY")
    assert keystore.get("SKYHAND_TEST_KEY") is None
    keystore.delete("SKYHAND_TEST_KEY")  # deleting what is gone is fine


def test_config_reads_stored_keys_and_env_still_wins(home, monkeypatch):
    cfg = Config()
    assert cfg.api_key("openrouter") is None
    keystore.set("OPENROUTER_API_KEY", "sk-or-v1-storedstoredstored")
    assert cfg.api_key("openrouter") == "sk-or-v1-storedstoredstored"
    assert "OPENROUTER_API_KEY" in cfg.api_key_source("openrouter")
    from skyhand.redact import redact

    assert "storedstored" not in redact("echo: sk-or-v1-storedstoredstored")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-fromenv000000")
    assert cfg.api_key("openrouter") == "sk-or-v1-fromenv000000"
    assert cfg.api_key_source("openrouter") == "OPENROUTER_API_KEY"


def test_app_settings_are_saved_merged_and_loaded(home):
    cfg = Config()
    path = save_settings({"provider": "gemini:gemini-3.1-flash-lite"}, cfg)
    save_settings({"base_urls": {"openai-compatible": "https://api.example.com/v1/"}}, cfg)
    assert cfg.provider == "gemini:gemini-3.1-flash-lite"
    assert cfg.base_urls["openai-compatible"] == "https://api.example.com/v1"
    loaded = load_config(path)
    assert loaded.provider == "gemini:gemini-3.1-flash-lite"
    assert loaded.base_urls["openai-compatible"] == "https://api.example.com/v1"
    assert loaded.base_urls["openai"] == "https://api.openai.com/v1"  # defaults kept
    with pytest.raises(ValueError):
        save_settings({"risk_check": "off"})  # safety settings are not app settings
    with pytest.raises(ValueError):
        save_settings({"fps": "fast"})


# ---------------------------------------------------------------- checks
def _transport(routes):
    def handler(request: httpx.Request):
        for (method, part), (status, body) in routes.items():
            if request.method == method and part in str(request.url):
                return httpx.Response(status, json=body)
        return httpx.Response(404, json={"error": {"message": "no route"}})

    return httpx.MockTransport(handler)


def test_check_reports_models_vision_credit_and_latency():
    t = _transport({
        ("GET", "/models"): (200, {"data": [
            {"id": "google/gemini-3.1-flash-lite", "architecture": {"input_modalities": ["text", "image"]}},
            {"id": "text/only", "architecture": {"input_modalities": ["text"]}}]}),
        ("GET", "/key"): (200, {"data": {"limit_remaining": 4.5}}),
    })
    res = asyncio.run(catalog.check(catalog.BY_ID["openrouter"], "sk-or-v1-x", "https://openrouter.ai/api/v1",
                                    transport=t))
    assert res.ok and res.ms is not None
    assert res.vision == ["google/gemini-3.1-flash-lite"] and len(res.models) == 2
    assert res.credit == "$4.50 left on this key"


@pytest.mark.parametrize("status,body,expect", [
    (401, {"error": {"message": "Incorrect API key provided"}}, "did not accept that key"),
    (402, {"error": {"message": "requires more credits"}}, "no credit left"),
    (429, {"error": {"message": "Rate limit reached"}}, "rate limiting"),
    (503, {"error": {"message": "overloaded"}}, "having trouble"),
])
def test_check_turns_failures_into_next_steps(status, body, expect):
    t = _transport({("GET", "/models"): (status, body)})
    res = asyncio.run(catalog.check(catalog.BY_ID["openai"], "sk-x", "https://api.openai.com/v1", transport=t))
    assert not res.ok and expect in res.message


def test_check_explains_a_local_server_that_is_not_running():
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    res = asyncio.run(catalog.check(catalog.BY_ID["ollama"], None, "http://localhost:11434/v1",
                                    transport=httpx.MockTransport(refuse)))
    assert not res.ok and "not running on this computer" in res.message
    t = _transport({("GET", "/api/tags"): (200, {"models": []})})
    res = asyncio.run(catalog.check(catalog.BY_ID["ollama"], None, "http://localhost:11434/v1", transport=t))
    assert not res.ok and "ollama pull" in res.message


def test_models_api_save_stores_key_and_switches(home, monkeypatch):
    cfg = Config()

    async def fake_check(choice, key, base_url, timeout=12.0, transport=None):
        return catalog.CheckResult(bool(key), "ok" if key else "no key", 12, ["claude-haiku-5-5"])

    async def no_local(base_urls):
        return {"ollama": False, "lmstudio": False}

    monkeypatch.setattr(catalog, "check", fake_check)
    monkeypatch.setattr(catalog, "detect_local", no_local)

    async def run():
        r = await models_api.handle(cfg, {"type": "models.test", "choice": "anthropic", "key": "sk-wrong-prefix"}, 1)
        assert r["type"] == "models.tested" and not r["ok"] and "sk-ant-" in r["message"]
        r = await models_api.handle(cfg, {"type": "models.save", "choice": "anthropic", "key": "sk-ant-abcdefgh1234",
                                          "model": "claude-haiku-5-5"}, 1)
        assert r["type"] == "models.saved"
        assert r["current"]["spec"] == "anthropic:claude-haiku-5-5" and r["current"]["ready"]
        row = next(c for c in r["choices"] if c["id"] == "anthropic")
        assert row["key_saved"] and row["key_hint"] == "…1234"
        assert "sk-ant-abcdefgh1234" not in json.dumps(r)  # the key never comes back
        r = await models_api.handle(cfg, {"type": "models.forget", "choice": "anthropic"}, 1)
        assert not r["current"]["ready"]
        with pytest.raises(ValueError):
            await models_api.handle(cfg, {"type": "models.save", "choice": "nope", "model": "x"}, 1)
        with pytest.raises(ValueError):
            await models_api.handle(cfg, {"type": "models.save", "choice": "openai", "model": "two words"}, 1)

    asyncio.run(run())
    assert load_config(home / ".skyhand" / "settings.toml").provider == "anthropic:claude-haiku-5-5"


def test_openrouter_signin_exchanges_the_code_once(home):
    cfg = Config(provider="fake:demo")
    url = models_api.signin_url(8765)
    assert url.startswith("https://openrouter.ai/auth?") and "code_challenge_method=S256" in url
    nonce = url.split("%2Foauth%2Fopenrouter%2F")[1].split("&")[0]
    seen = {}

    def exchange(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"key": "sk-or-v1-signedin0000000"})

    ok, msg = asyncio.run(models_api.finish_signin(cfg, nonce, "the-code", transport=httpx.MockTransport(exchange)))
    assert ok, msg
    assert seen["code"] == "the-code" and seen["code_challenge_method"] == "S256" and len(seen["code_verifier"]) > 40
    assert keystore.get("OPENROUTER_API_KEY") == "sk-or-v1-signedin0000000"
    assert cfg.provider.startswith("openrouter:")  # the demo model gives way to the real one
    ok, msg = asyncio.run(models_api.finish_signin(cfg, nonce, "the-code"))
    assert not ok and "expired" in msg  # a nonce works once


# ----------------------------------------------------------- native host
def test_native_messaging_framing_and_connect(home):
    buf = io.BytesIO()
    nativehost.write_message(buf, {"type": "connect"})
    buf.seek(0)
    assert nativehost.read_message(buf) == {"type": "connect"}
    assert nativehost.read_message(io.BytesIO(b"\x01")) is None

    started = []
    r = nativehost.handle({"type": "connect"}, port=1, wait_s=0.3, start=started.append)
    assert started == [1] and r["type"] == "error" and "did not answer" in r["error"]
    assert nativehost.handle({"type": "other"})["type"] == "error"


def test_native_host_manifest_allows_only_skyhand():
    m = nativehost.manifest(Path("C:/x/skyhand-native-host.exe"), [nativehost.EXTENSION_ID])
    assert m["name"] == "ai.skyhand.brain" and m["type"] == "stdio"
    assert m["allowed_origins"] == [f"chrome-extension://{nativehost.EXTENSION_ID}/"]
    manifest = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    assert "nativeMessaging" in manifest["permissions"]
    import base64
    import hashlib

    digest = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    assert "".join(chr(ord("a") + int(c, 16)) for c in digest) == nativehost.EXTENSION_ID


# ------------------------------------------------------------ desktop app
def test_shared_ui_files_are_identical():
    for name in ("format.js", "models.js", "app.css"):
        a = (ROOT / "extension" / "ui" / name).read_bytes()
        b = (ROOT / "src" / "skyhand" / "desktop" / "web" / name).read_bytes()
        assert a == b, f"{name} differs between the extension and the desktop app: copy it over"


def test_step_words_match_the_extension():
    from skyhand.desktop.steps import describe_step

    assert describe_step('type "hello"')["label"] == "Type “hello”"
    assert describe_step("press ctrl+shift+t")["label"] == "Press Ctrl + Shift + T"
    assert describe_step("scroll 10 10 0 300")["label"] == "Scroll down"
    assert describe_step("click 5 5 right")["label"] == "Right-click"
    assert describe_step("wait 1500")["label"] == "Wait 1.5 s"


@asynccontextmanager
async def desktop_brain(monkeypatch, cfg):
    from skyhand import server
    from skyhand.desktop import DesktopApp

    ready = asyncio.get_running_loop().create_future()

    @asynccontextmanager
    async def capture(*a, **kw):
        async with listen(*a, **kw) as srv:
            yield srv

    monkeypatch.setattr(server, "listen", capture)
    app = DesktopApp(cfg)
    task = asyncio.create_task(server.serve("127.0.0.1", 0, cfg, app=app, ready=lambda hub: ready.set_result(hub)))
    hub = await asyncio.wait_for(ready, 5)
    app.port = hub.port
    try:
        yield app, hub.port
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def test_desktop_app_pages_and_link_are_locked_to_this_computer(home, monkeypatch):
    async def run():
        async with desktop_brain(monkeypatch, Config(provider="fake:demo")) as (app, port):
            async with httpx.AsyncClient() as c:
                r = await c.get(f"http://127.0.0.1:{port}/app/")
                assert r.status_code == 200 and "Skyhand" in r.text
                assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
                assert (await c.get(f"http://127.0.0.1:{port}/app/models.js")).status_code == 200
                assert (await c.get(f"http://127.0.0.1:{port}/app/../server/__init__.py")).status_code == 404
                r = await c.get(f"http://127.0.0.1:{port}/app/", headers={"Host": f"evil.example:{port}"})
                assert r.status_code == 403  # DNS rebinding
            url = f"ws://127.0.0.1:{port}/v1/app"
            async with connect(url, origin="http://127.0.0.1:1", proxy=None) as ws:
                with pytest.raises(ConnectionClosed):
                    await ws.recv()
                assert ws.close_code == 1008
            async with connect(url, origin=f"http://127.0.0.1:{port}", proxy=None) as ws:
                await ws.send(json.dumps({"type": "hello", "token": "wrong"}))
                with pytest.raises(ConnectionClosed):
                    await ws.recv()
            async with connect(url, origin=f"http://127.0.0.1:{port}", proxy=None) as ws:
                await ws.send(json.dumps({"type": "hello", "token": app.token}))
                assert json.loads(await ws.recv())["type"] == "hello.ok"
                st = json.loads(await ws.recv())
                assert st["type"] == "state" and st["model"]["choice"] == "fake" and st["model"]["ready"]
                await ws.send(json.dumps({"type": "prefs.set", "values": {"mode": "preview", "hud": "nope"}}))
                st = json.loads(await ws.recv())
                assert st["prefs"]["mode"] == "preview" and st["prefs"]["hud"] is True

    asyncio.run(run())


@pytest.mark.skipif(sys.platform not in {"win32", "darwin"}, reason="needs a screen")
def test_desktop_preview_task_runs_end_to_end(home, monkeypatch):
    """The demo model plans on the real screen in preview: nothing is clicked or typed."""
    cfg = Config(provider="fake:demo", decider="local", runs_dir=str(home / "runs"), data_dir=str(home))

    async def run():
        async with desktop_brain(monkeypatch, cfg) as (app, port):
            async with connect(f"ws://127.0.0.1:{port}/v1/app", origin=f"http://127.0.0.1:{port}", proxy=None) as ws:
                await ws.send(json.dumps({"type": "hello", "token": app.token}))
                await ws.recv(), await ws.recv()
                await ws.send(json.dumps({"type": "task.start", "text": "say hello", "live": True}))
                last = None
                while True:
                    m = json.loads(await asyncio.wait_for(ws.recv(), 60))
                    if m["type"] == "state" and m["task"] and m["task"]["endedAt"]:
                        last = m["task"]
                        break
                return last, app.history

    task, hist = asyncio.run(run())
    assert task["status"] == "done", task
    assert task["live"] is False  # the demo model never acts
    assert [s["label"] for s in task["steps"] if s["kind"] == "action"][:3] == ["Point", "Click", "Type “hello from Skyhand”"]
    assert hist and hist[0]["text"] == "say hello"


def test_the_same_note_again_is_one_row_not_dozens():
    from skyhand.desktop.steps import TaskState

    t = TaskState("open youtube", True)
    for _ in range(30):  # every mouse move while you use the computer
        t.apply({"kind": "note", "text": "Paused while you use the computer"})
    t.apply({"kind": "note", "text": "You added: “music”"})
    t.apply({"kind": "note", "text": "Paused while you use the computer"})
    assert [s["label"] for s in t.d["steps"]] == [
        "Paused while you use the computer", "You added: “music”", "Paused while you use the computer"]


def test_the_extension_does_not_restart_skyhand_while_it_is_being_updated(tmp_path):
    import os
    import time

    from skyhand.server import nativehost

    assert not nativehost.updating(tmp_path)
    marker = tmp_path / nativehost.UPDATE_MARKER
    marker.write_text("installing")
    assert nativehost.updating(tmp_path)
    started = []
    out = nativehost.handle({"type": "connect"}, port=1, start=started.append, is_updating=lambda: True)
    assert out["type"] == "error" and "updating" in out["error"] and started == []
    old = time.time() - nativehost.UPDATE_STALE_S - 5  # left by an installer that crashed
    os.utime(marker, (old, old))
    assert not nativehost.updating(tmp_path)
