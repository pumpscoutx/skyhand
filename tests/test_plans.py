"""Linked plans: the official program is driven, never an API, and never with a key."""
import asyncio
import json
import sys
import textwrap

import pytest

from skyhand.providers import Message, get_provider, plans
from skyhand.providers.claude_plan import ClaudePlanProvider, flatten
from skyhand.providers.codex_plan import CodexPlanProvider
from skyhand.types import Frame

PY = sys.executable


def fake_program(tmp_path, name, body):
    """A stand-in for claude/codex: a Python script, with a .cmd wrapper on Windows."""
    script = tmp_path / f"{name}.py"
    script.write_text(textwrap.dedent(body), encoding="utf-8")
    if sys.platform == "win32":
        exe = tmp_path / f"{name}.cmd"
        exe.write_text(f'@"{PY}" "{script}" %*\n', encoding="utf-8")
    else:
        exe = tmp_path / name
        exe.write_text(f'#!/bin/sh\nexec "{PY}" "{script}" "$@"\n')
        exe.chmod(0o755)
    return str(exe)


CLAUDE = """
import json, os, sys
args = sys.argv[1:]
log = os.path.join(os.path.dirname(__file__), "claude-calls.jsonl")
msg = json.loads(sys.stdin.readline())
with open(log, "a") as f:
    f.write(json.dumps({"args": args, "msg": msg, "has_key": "ANTHROPIC_API_KEY" in os.environ,
                        "has_or": "OPENROUTER_API_KEY" in os.environ}) + "\\n")
for piece in ["click 320 ", "200\\n", "done"]:
    print(json.dumps({"type": "stream_event", "event": {"type": "content_block_delta",
                      "delta": {"type": "text_delta", "text": piece}}}), flush=True)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "usage": {"input_tokens": 9, "output_tokens": 4}}))
"""

CLAUDE_LIMIT = """
import json, sys
sys.stdin.readline()
print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Claude AI usage limit reached|1765000000"}))
"""

CODEX = """
import json, os, sys
args = sys.argv[1:]
prompt = sys.stdin.read()
imgs = [args[i + 1] for i, a in enumerate(args) if a == "--image"]
with open(os.path.join(os.path.dirname(__file__), "codex-calls.jsonl"), "a") as f:
    f.write(json.dumps({"args": args, "prompt": prompt, "images_exist": [os.path.exists(p) for p in imgs]}) + "\\n")
print(json.dumps({"type": "thread.started", "thread_id": "t"}))
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "thinking"}}))
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "click 10 20"}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 2}}))
"""


def frame():
    return Frame(jpeg=b"\xff\xd8fakejpeg\xff\xd9", width=640, height=400, t=0.0)


async def collect(prov, messages):
    return "".join([c async for c in prov.stream(messages, images=[frame()])])


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(plans, "workdir", lambda: str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-never-reach-the-plan")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-should-never-reach-the-plan")


def test_claude_plan_streams_the_reply_with_tools_off_and_no_keys(tmp_path):
    prov = ClaudePlanProvider("haiku", program=fake_program(tmp_path, "claude", CLAUDE))
    out = asyncio.run(collect(prov, [Message("system", "SYSTEM PROMPT"), Message("user", "Task: press Submit")]))
    assert out == "click 320 200\ndone"
    call = json.loads((tmp_path / "claude-calls.jsonl").read_text().splitlines()[0])
    a = call["args"]
    assert a[a.index("--tools") + 1] == "" and a[a.index("--setting-sources") + 1] == ""
    assert "--no-session-persistence" in a and "--strict-mcp-config" in a and a[a.index("--model") + 1] == "haiku"
    assert open(a[a.index("--system-prompt-file") + 1], encoding="utf-8").read() == "SYSTEM PROMPT"
    blocks = call["msg"]["message"]["content"]
    assert blocks[0]["type"] == "image" and blocks[-1]["text"] == "Task: press Submit"
    assert call["has_key"] is False and call["has_or"] is False  # the plan pays, never a key
    assert prov.timing.output_tokens == 4


def test_claude_plan_keeps_the_next_program_ready(tmp_path):
    prov = ClaudePlanProvider("haiku", program=fake_program(tmp_path, "claude", CLAUDE))
    msgs = [Message("system", "S"), Message("user", "one")]
    asyncio.run(collect(prov, msgs))
    asyncio.run(collect(prov, [Message("system", "S"), Message("user", "two")]))
    lines = (tmp_path / "claude-calls.jsonl").read_text().splitlines()
    assert [json.loads(x)["msg"]["message"]["content"][-1]["text"] for x in lines] == ["one", "two"]


def test_plan_limit_is_explained(tmp_path):
    prov = ClaudePlanProvider("haiku", program=fake_program(tmp_path, "claude", CLAUDE_LIMIT))
    with pytest.raises(Exception, match="usage limit"):
        asyncio.run(collect(prov, [Message("system", "S"), Message("user", "go")]))


def test_codex_plan_reads_the_final_message_and_cleans_up(tmp_path):
    prov = CodexPlanProvider("default", program=fake_program(tmp_path, "codex", CODEX))
    out = asyncio.run(collect(prov, [Message("system", "SYSTEM PROMPT"), Message("user", "Task: x")]))
    assert out == "click 10 20"
    call = json.loads((tmp_path / "codex-calls.jsonl").read_text().splitlines()[0])
    a = call["args"]
    assert a[:2] == ["exec", "--json"] and a[a.index("--sandbox") + 1] == "read-only" and "--model" not in a
    assert call["images_exist"] == [True] and "SYSTEM PROMPT" in call["prompt"] and "Do not run" in call["prompt"]
    assert not list(tmp_path.glob("skyhand-shot-*"))  # screenshots removed after the turn


def test_flatten_keeps_earlier_turns_in_order():
    system, text = flatten([Message("system", "S"), Message("user", "a"), Message("assistant", "b"), Message("user", "c")])
    assert system == "S" and text.index("a") < text.index("b") < text.index("[Now]\nc")


def test_plans_are_in_the_registry_and_need_no_key():
    from skyhand.cli import _key_vendor
    from skyhand.providers import catalog

    assert get_provider("claude-plan:haiku").name == "claude-plan:haiku"
    assert get_provider("chatgpt-plan:default").name == "chatgpt-plan:default"
    assert _key_vendor("claude-plan:haiku") is None and _key_vendor("structured:chatgpt-plan:default") is None
    assert catalog.choice_for("claude-plan:sonnet").id == "claude-plan"
    assert "Gemini" in catalog.NOT_POSSIBLE


def test_child_env_drops_every_key():
    env = plans.child_env({"PATH": "x", "ANTHROPIC_API_KEY": "k", "OPENAI_API_KEY": "k", "CODEX_API_KEY": "k",
                           "OPENROUTER_API_KEY": "k", "HOME": "/h"})
    assert not any("KEY" in k for k in env) and env["HOME"] == "/h"


def test_missing_program_is_explained(monkeypatch):
    monkeypatch.setattr(plans, "find_program", lambda name, env=None: None)
    st = plans.status("claude-plan")
    assert not st.installed and "Install" in st.message


def test_a_plan_judges_tasks_when_there_is_no_key(monkeypatch):
    from skyhand.config import Config
    from skyhand.desktop.voice import task_decider_spec

    monkeypatch.delenv("OPENROUTER_API_KEY")
    cfg = Config(provider="claude-plan:haiku", decider="local")
    monkeypatch.setattr(cfg, "api_key", lambda vendor: None)
    assert task_decider_spec(cfg) == "structured:claude-plan:haiku"


def test_ending_a_plan_program_never_blocks_the_caller():
    """A cancelled voice check used to wait up to 2 s for the program on the event loop,
    freezing listening; now a thread waits."""
    import subprocess
    import threading
    import time

    from skyhand.providers.claude_plan import reap

    done = threading.Event()

    class Slow:
        killed = False

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            if not self.killed:
                time.sleep(timeout)
                raise subprocess.TimeoutExpired("x", timeout)

    p = Slow()
    t = time.perf_counter()
    reap(p, 2.0, after=done.set)
    assert time.perf_counter() - t < 0.1
    assert done.wait(5) and p.killed
    q = Slow()
    reap(q, 2.0, stop_now=True)
    time.sleep(0.05)
    assert q.killed  # not wanted any more: stopped at once
