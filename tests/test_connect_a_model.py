"""What a new user connects is enough: any Google key is taken, and a plan alone drives everything the live engine can do."""
import asyncio

import pytest

from skyhand.config import Config
from skyhand.desktop.live import live_spec
from skyhand.live import make_backend
from skyhand.live import think as thinker
from skyhand.providers import catalog, plans
from skyhand.redact import redact
from skyhand.server import models_api


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    monkeypatch.setenv("SKYHAND_NO_KEYSTORE", "1")
    for name in ("OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("key", ["AIza" + "x" * 35, "AQ." + "x" * 50])
def test_every_kind_of_google_key_is_tried(monkeypatch, key):
    tried = []

    async def check(choice, k, base_url, model=""):
        tried.append(k)
        return catalog.CheckResult(True, "ok")

    monkeypatch.setattr(catalog, "check", check)
    got = asyncio.run(models_api.test(Config(), {"choice": "gemini", "key": key}))
    assert got["ok"] and tried == [key]
    assert key not in redact(f"refused {key} today")


def test_a_plan_alone_drives_the_live_engine(monkeypatch):
    cfg = Config(provider="claude-plan:haiku")
    assert live_spec(cfg) == "brain:claude-plan:haiku"
    assert make_backend(live_spec(cfg), cfg).name.startswith("brain:claude-plan")
    assert live_spec(Config(provider="ollama:small")) == Config().live_provider  # (the loop takes over)
    assert live_spec(Config(provider="openrouter:a/b")) == Config().live_provider  # (no key for it)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-0000")
    assert live_spec(Config(provider="openrouter:a/b")) == "brain:openrouter:a/b"
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.test-0000")
    assert live_spec(cfg) == cfg.live_provider  # (the realtime model is faster)


def test_the_thinker_is_what_the_user_has(monkeypatch):
    monkeypatch.setattr(thinker, "THINKER", "claude-plan:strong")
    monkeypatch.setattr(plans, "find_program", lambda name, env=None: None)
    assert thinker._thinker(Config(provider="chatgpt-plan:default")) == "chatgpt-plan:default"
    monkeypatch.setattr(plans, "find_program", lambda name, env=None: "claude.exe")
    assert thinker._thinker(Config(provider="chatgpt-plan:default")) == "claude-plan:strong"
