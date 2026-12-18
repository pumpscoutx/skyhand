"""Settings > Live engine in the Skyhand app (desktop/live_engine.py)."""
from __future__ import annotations

import asyncio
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
                                      ask=lambda t: asked.append(t), _reflexed=True)
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False))
        e.agent = agent
        hold = {}
        res = await e.run("open youtube", hold)
        assert res["status"] == "done" and res["summary"] == "Opened youtube" and not asked
        assert hold["killswitch"] is e.host.killswitch and agent._reflexed is False
    asyncio.run(run())
