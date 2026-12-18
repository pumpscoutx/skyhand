"""Settings > Live engine in the Skyhand app (desktop/live_engine.py)."""
from __future__ import annotations

import asyncio
import json
import time
import types

from skyhand.config import Config
from skyhand.desktop.live_engine import LiveEngine


def test_the_engine_setting_is_off_by_default_and_respects_ask_first(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("SKYHAND_KEYSTORE", "file")
    monkeypatch.setattr("skyhand.config.settings_path", lambda: tmp_path / ".skyhand" / "settings.toml")
    from skyhand.desktop import DesktopApp

    app = DesktopApp(Config(provider="fake:demo"))
    assert app.prefs["engine"] == "loop" and not app._live_on()
    app.set_prefs({"engine": "live"})
    assert app._live_on()
    app.set_prefs({"engine": "warp"})  # not a choice: ignored
    assert app.prefs["engine"] == "live"
    app.set_prefs({"ask_first": True})
    assert not app._live_on()  # live mode doesn't ask first yet: the loop keeps that promise
    app.set_prefs({"ask_first": False, "mode": "preview"})
    assert not app._live_on()


def test_no_session_means_the_loop_runs_the_request():
    async def run():
        e = LiveEngine(Config(), lambda ev: None)

        async def fail():
            raise RuntimeError("no Gemini key")
        e._open = fail
        res = await e.run("open the pricing page", {})
        assert res["fallback"] and "no Gemini key" in res["error"]
    asyncio.run(run())


def test_a_request_a_reflex_already_did_ends_at_once_with_no_model_turn():
    async def run():
        e = LiveEngine(Config(), lambda ev: None)
        asked = []
        agent = types.SimpleNamespace(reflexed=lambda t: "opened youtube" if t == "open youtube" else "",
                                      ask=lambda t: asked.append(t), _reflexed=True, _reflex_checking=False,
                                      heard=lambda t, final=False: None)
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False))
        e.agent = agent
        hold = {}
        res = await e.run("open youtube", hold)
        assert res["status"] == "done" and res["summary"] == "Opened youtube" and not asked
        assert hold["killswitch"] is e.host.killswitch and agent._reflexed is False
    asyncio.run(run())


def test_unchanged_words_become_final_for_reflex(monkeypatch):
    finals: list[tuple[str, bool]] = []

    async def run():
        e = LiveEngine(Config(), lambda ev: None)
        e.agent = types.SimpleNamespace(
            user_text="",
            new_utterance=lambda: None,
            heard=lambda t, final=False: finals.append((t, final)),
        )
        e._last_words = "search for blue widget"
        monkeypatch.setattr("skyhand.desktop.live_engine.STABLE_WORDS_S", 0.02)
        await e._when_stable("search for blue widget")
        assert finals == [("search for blue widget", True)]

        finals.clear()
        e._last_words = "search for red widget"
        monkeypatch.setattr("skyhand.desktop.live_engine.STABLE_WORDS_S", 0.02)
        asyncio.create_task(e._when_stable("search for blue widget"))
        await asyncio.sleep(0.05)
        assert finals == []

    asyncio.run(run())


def test_open_readies_the_host_before_the_model_connects(monkeypatch):
    started: list[str] = []

    class Agent:
        async def start(self):
            started.append("model")

    async def fake_open_live(cfg, emit=None, live=True, connect=True, **_kw):
        assert connect is False
        return types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False)), Agent()

    monkeypatch.setattr("skyhand.desktop.live.open_live", fake_open_live)

    async def run():
        e = LiveEngine(Config(), lambda ev: None)
        await e._open()
        await e._connecting

    asyncio.run(run())
    assert started == ["model"]


def test_run_waits_for_a_reflex_check_before_asking_the_model():
    asked: list[str] = []

    async def ask(t):
        asked.append(t)

    def agent_ns(reflex_checking: bool):
        return types.SimpleNamespace(
            reflexed=lambda t: "",
            ask=ask,
            heard=lambda t, final=False: None,
            _reflex_checking=reflex_checking,
            _reflexed=False,
            _shortcut_busy=False,
            _last_event_t=0.0,
            _turn_ended=True,
            driving=False,
            tasks=set(),
            last_tool_t=0.0,
            outcome={},
            agent_text="ok",
            failures=types.SimpleNamespace(counts=0),
            stop_driving=lambda *_a: None,
            trace=[],
        )

    async def run():
        e = LiveEngine(Config(), lambda ev: None)
        agent = agent_ns(True)
        e.agent = agent
        e.host = types.SimpleNamespace(
            killswitch=types.SimpleNamespace(stopped=False),
            clock=types.SimpleNamespace(now=lambda: time.time()),
        )
        e._connecting = asyncio.create_task(asyncio.sleep(0))

        async def release():
            await asyncio.sleep(0.12)
            agent._reflex_checking = False

        asyncio.create_task(release())
        t0 = time.monotonic()
        res = await e.run("click save", {})
        assert time.monotonic() - t0 >= 0.1
        assert asked == ["click save"] and res["status"] == "done"

    asyncio.run(run())


def test_live_debug_writes_json_lines(tmp_path, monkeypatch):
    log = tmp_path / "live.jsonl"
    monkeypatch.setenv("SKYHAND_LIVE_DEBUG", str(log))

    async def run():
        from skyhand.desktop import live_engine as le

        le._debug(heard="open youtube")
        le._debug(request="open youtube", ms=42)

    asyncio.run(run())
    lines = [json.loads(ln) for ln in log.read_text(encoding="utf-8").splitlines()]
    assert lines[0]["heard"] == "open youtube"
    assert lines[1]["request"] == "open youtube" and lines[1]["ms"] == 42
