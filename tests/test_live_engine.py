"""Settings > Live engine in the Skyhand app (desktop/live_engine.py)."""
from __future__ import annotations

import asyncio
import json
import time
import types

from skyhand.config import Config
from skyhand.desktop.live_engine import LiveEngine


async def _noop_fast(*_a, **_k):
    return None


def test_the_engine_setting_is_off_by_default_and_respects_ask_first(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("SKYHAND_KEYSTORE", "file")
    monkeypatch.setattr("skyhand.config.settings_path", lambda: tmp_path / ".skyhand" / "settings.toml")
    from skyhand.desktop import DesktopApp

    app = DesktopApp(Config(provider="fake:demo"))
    assert app.prefs["engine"] == "live" and app.prefs.get("live_turbo", True) and app._live_on()
    app.set_prefs({"engine": "loop"})
    assert not app._live_on()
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
        agent = types.SimpleNamespace(
            reflexed=lambda t: "scrolled down" if t.lower().startswith("scroll down") else "",
            _reflex_text="scroll down",
            ask=lambda t, **kw: asked.append(t),
            _reflexed=True,
            _reflex_checking=False,
            heard=lambda t, final=False: None,
            authorize=lambda _a: None,
            run_strategy=_noop_fast,
            fast_command=_noop_fast,
        )
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False))
        e.agent = agent
        hold = {}
        res = await e.run("Scroll down.", hold)
        assert res["status"] == "done" and res["summary"] == "Scrolled down" and not asked
        assert hold["killswitch"] is e.host.killswitch and agent._reflexed is False
    asyncio.run(run())


def test_unchanged_words_become_final_for_reflex(monkeypatch):
    finals: list[tuple[str, bool]] = []

    async def run():
        e = LiveEngine(Config(), lambda ev: None)
        e.busy = True
        e.agent = types.SimpleNamespace(
            user_text="",
            new_utterance=lambda: None,
            heard=lambda t, final=False: finals.append((t, final)),
        )
        e._last_words = "scroll down a bit"
        monkeypatch.setattr("skyhand.desktop.live_engine.STABLE_WORDS_S", 0.02)
        await e._when_stable("scroll down a bit")
        assert finals == [("scroll down a bit", True)]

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

    async def ask(t, **kwargs):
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
            authorize=lambda _a: None,
            may_act=True,
            drive_stopped="",
            trace=[],
            run_strategy=lambda *a, **k: False,
            fast_command=_noop_fast,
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


def test_run_skips_model_connect_when_shortcut_finishes(monkeypatch):
    connect_waited = []

    async def slow_connect():
        await asyncio.sleep(5)
        connect_waited.append(True)

    async def run_strategy(_t, _m):
        return True

    plan = types.SimpleNamespace(mode="act_done", reason="shortcut", shortcut=types.SimpleNamespace(did="Opened site"))

    async def run():
        monkeypatch.setattr("skyhand.live.strategy.plan", lambda *a, **k: plan)
        e = LiveEngine(Config(), lambda ev: None)
        e.agent = types.SimpleNamespace(
            reflexed=lambda t: "",
            heard=lambda t, final=False: None,
            authorize=lambda _a: None,
            run_strategy=run_strategy,
            fast_command=_noop_fast,
            outcome={"summary": "Opened site"},
            _reflex_checking=False,
            _shortcut_busy=False,
        )
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False), can_delegate=False)
        e._connecting = asyncio.create_task(slow_connect())
        t0 = time.monotonic()
        res = await e.run("open example", {})
        assert time.monotonic() - t0 < 0.5
        assert res["status"] == "done" and not connect_waited

    asyncio.run(run())


def test_pill_closed_stops_mic_and_live_session(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from skyhand.config import Config
    from skyhand.desktop import DesktopApp

    async def run():
        app = DesktopApp(Config(provider="fake:demo"))
        app.shell = MagicMock()
        app.shell.orb.open = False
        app.voice = MagicMock()
        app.voice.active = True
        app.voice.stop = AsyncMock()
        app.live_engine = MagicMock()
        app.live_engine.close = AsyncMock()
        app._task_queue.append(("queued", False, False))
        await app.pill_dormant()
        app.voice.stop.assert_awaited_once()
        app.live_engine.close.assert_awaited_once()
        assert app.voice_state == {"listening": False, "waiting": False}
        assert not app._task_queue

    asyncio.run(run())


def _session_agent(fast_calls: list, asked: list, fast_result=None):
    """Minimal LiveAgent for LiveEngine.run: records fast_command/ask calls."""
    async def fast_command(text, continue_session=False):
        fast_calls.append(text)
        return fast_result

    agent = types.SimpleNamespace(
        reflexed=lambda t: "",
        ask=None,
        heard=lambda t, final=False: None,
        _reflex_checking=False,
        _reflexed=False,
        _shortcut_busy=False,
        _last_event_t=0.0,
        _turn_ended=True,
        driving=False,
        last_tool_t=0.0,
        outcome={},
        agent_text="ok",
        failures=types.SimpleNamespace(counts=0),
        stop_driving=lambda *_a: None,
        authorize=lambda _a: None,
        may_act=True,
        drive_stopped="",
        trace=[],
        run_strategy=_noop_fast,
        fast_command=fast_command,
    )

    async def ask(text, **kwargs):
        asked.append(text)
        agent.outcome = {"status": "confirmed", "summary": "ok"}

    agent.ask = ask
    return agent


def test_plain_live_request_goes_straight_to_the_model_without_fast_command():
    async def run():
        fast_calls, asked = [], []
        e = LiveEngine(Config(), lambda ev: None)
        e.agent = _session_agent(fast_calls, asked)
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False), can_delegate=False)
        res = await e.run("summarize what is on the screen", {})
        assert fast_calls == []  # no wasted screen read or reflex guess before the model
        assert asked == ["summarize what is on the screen"] and res["status"] == "done"

    asyncio.run(run())


def test_on_screen_command_still_tries_the_fast_path_first():
    async def run():
        fast_calls, asked = [], []
        e = LiveEngine(Config(), lambda ev: None)
        e.agent = _session_agent(fast_calls, asked)
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False), can_delegate=False)
        await e.run("click play", {})
        assert fast_calls == ["click play"] and asked == ["click play"]  # fast_command missed, model finished

    asyncio.run(run())


def test_a_slow_connection_is_said(monkeypatch):
    monkeypatch.setattr("skyhand.desktop.live_engine.SLOW_CONNECT_S", 0.02)

    async def run(takes):
        said = []
        e = LiveEngine(Config(), said.append)
        e._connecting = asyncio.create_task(asyncio.sleep(takes))
        await e._await_model()
        return [s["text"] for s in said]

    assert "slow" in asyncio.run(run(0.1))[0] and asyncio.run(run(0)) == []


def test_a_request_that_says_it_does_not_follow_from_itself():
    async def run():
        asked = []
        e = LiveEngine(Config(), lambda ev: None)
        e.agent = _session_agent([], asked)
        async def ask(text, **_kw):  # the model says something and calls nothing: no outcome
            asked.append(text)
            e.agent.outcome = None

        e.agent.ask, e.agent.tasks = ask, set()
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False), can_delegate=False,
                                       clock=types.SimpleNamespace(now=time.monotonic))
        res = await asyncio.wait_for(e.run("sort the shelf until it's tidy", {}), 12)
        assert len(asked) == 1 and res["status"]

    asyncio.run(run())


def test_typed_request_uses_fast_path_even_without_a_shortcut():
    async def run():
        fast_calls, asked = [], []
        e = LiveEngine(Config(), lambda ev: None)
        e.agent = _session_agent(fast_calls, asked, fast_result={"ok": True, "summary": "clicked Play"})
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False), can_delegate=False)
        res = await e.run("do the thing", {"typed": True})
        assert fast_calls == ["do the thing"] and asked == []
        assert res["status"] == "done" and res["summary"] == "Clicked Play"

    asyncio.run(run())


def test_engine_begins_once_and_ask_does_not_reset_the_request(monkeypatch):
    calls = {}

    plan = types.SimpleNamespace(mode="live", reason="plain", shortcut=None)

    async def run():
        fast_calls, asked = [], []
        agent = _session_agent(fast_calls, asked)

        def begin(_text):
            calls["begin"] = calls.get("begin", 0) + 1

        async def ask(text, **kwargs):
            calls["ask_kwargs"] = kwargs
            asked.append(text)
            agent.outcome = {"status": "confirmed", "summary": "ok"}

        agent.begin = begin
        agent.ask = ask
        monkeypatch.setattr("skyhand.live.strategy.plan", lambda *a, **k: plan)
        e = LiveEngine(Config(), lambda ev: None)
        e.agent = agent
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False), can_delegate=False)
        res = await e.run("summarize the screen", {})
        assert res["status"] == "done"

    asyncio.run(run())
    assert calls["begin"] == 1
    assert calls["ask_kwargs"]["begin_request"] is False
    assert calls["ask_kwargs"]["skip_shortcut"] is True


def test_engine_does_not_try_the_fast_path_again_after_the_shortcut_phase(monkeypatch):
    fast_calls, strategy_calls = [], []
    plan = types.SimpleNamespace(mode="act_done", reason="shortcut", shortcut=types.SimpleNamespace(did="Opened site"))

    async def run_strategy(_t, _m):
        strategy_calls.append(_m)
        return False

    async def run():
        agent = _session_agent(fast_calls, [])
        agent.run_strategy = run_strategy
        monkeypatch.setattr("skyhand.live.strategy.plan", lambda *a, **k: plan)
        e = LiveEngine(Config(), lambda ev: None)
        e.agent = agent
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False), can_delegate=False)
        await e.run("open example", {})

    asyncio.run(run())
    assert strategy_calls == ["act_done"] and fast_calls == []


def test_engine_does_not_run_a_reflex_after_the_shortcut_already_acted(monkeypatch):
    heard = []
    plan = types.SimpleNamespace(mode="act_done", reason="shortcut", shortcut=types.SimpleNamespace(did="Opened site"))

    async def run_strategy(_t, _m):
        return False

    async def run():
        agent = _session_agent([], [])
        agent.run_strategy = run_strategy
        agent.acted = ["open example.com -> ok"]  # the shortcut phase already did something
        agent.heard = lambda t, final=False: heard.append(t)
        monkeypatch.setattr("skyhand.live.strategy.plan", lambda *a, **k: plan)
        e = LiveEngine(Config(), lambda ev: None)
        e.agent = agent
        e.host = types.SimpleNamespace(killswitch=types.SimpleNamespace(stopped=False), can_delegate=False)
        await e.run("open example", {})

    asyncio.run(run())
    assert heard == []  # no second reflex pass over a shortcut that already ran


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


def test_the_screen_is_kept_on_only_during_a_task(monkeypatch):
    import sys

    from skyhand.act import awake

    if sys.platform != "win32":
        assert awake.keep_awake(True) is False
        return
    calls = []
    import ctypes

    monkeypatch.setattr(ctypes.windll.kernel32, "SetThreadExecutionState", lambda f: calls.append(f) or 1)
    assert awake.keep_awake(True) and awake.keep_awake(False)
    assert calls == [awake.ES_CONTINUOUS | awake.ES_SYSTEM_REQUIRED | awake.ES_DISPLAY_REQUIRED, awake.ES_CONTINUOUS]


def test_a_claim_the_finish_check_turned_down_is_not_shown():
    from skyhand.desktop.live_engine import to_show

    claim = {"status": "not_done", "summary": "Done, the same way as last time.", "answer": "Done"}
    assert to_show(claim, "") == "" and to_show(claim, "The page is stuck.") == "The page is stuck."
    assert to_show({**claim, "status": "confirmed"}, "") == "Done"
