"""chatgpt-plan:<model>: ChatGPT Plus / Pro through OpenAI's official `codex` program.

Each turn runs `codex exec --json` in an empty folder with a read-only sandbox,
the screenshot attached as an image and Skyhand's prompt on stdin. The program
is told to answer with text only; Skyhand reads the final message from the
program's documented JSON event stream (item.completed / agent_message).
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import threading
from typing import AsyncIterator, Sequence

from ..commands import PIXELS
from . import plans
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from .claude_plan import flatten, reap

PLAN = "chatgpt-plan"
TEXT_ONLY = ("You are the planner inside Skyhand, a separate app that controls this computer itself. Do not run "
             "commands, read files or use any tool: answer with plain text only, following the instructions below.")


class CodexPlanProvider:
    supports_images = True
    supports_audio_in = False
    coordinate_space = PIXELS

    def __init__(self, model: str, config=None, program: str | None = None):
        self.model = model or plans.PLANS[PLAN]["default_model"]
        self.name = f"{PLAN}:{self.model}"
        self._program = program
        self.timing = StreamTiming()

    def _argv(self, image_paths: list[str]) -> list[str]:
        prog = self._program or plans.find_program("codex")
        if not prog:
            raise ProviderError("OpenAI's official program (codex) is not installed. Open Settings and connect your ChatGPT plan.")
        args = ["exec", "--json", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never",
                "-c", 'model_reasoning_effort="low"']
        if self.model not in {"", "default"}:  # "default": the model the user's Codex is set to
            args += ["--model", self.model]
        for path in image_paths:
            args += ["--image", path]
        return plans.argv_for(prog, args + ["-"])

    async def stream(self, messages: list[Message], *, images: Sequence[Frame] = (),
                     tools: Sequence[ToolSpec] = (), max_tokens: int = 800) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        system, text = flatten(messages)
        prompt = f"{TEXT_ONLY}\n\n{system}\n\n{text or 'Continue.'}"
        paths = []
        for i, f in enumerate(images):
            fd, path = tempfile.mkstemp(prefix=f"skyhand-shot-{i}-", suffix=".jpg", dir=plans.workdir())
            with os.fdopen(fd, "wb") as out:
                out.write(f.jpeg)
            paths.append(path)
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        proc = subprocess.Popen(self._argv(paths), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=plans.child_env(), cwd=plans.workdir(), creationflags=plans.NO_WINDOW)

        def pump():
            try:
                proc.stdin.write(prompt.encode("utf-8"))
                proc.stdin.close()
                for raw in proc.stdout:
                    loop.call_soon_threadsafe(q.put_nowait, raw)
            except (OSError, ValueError) as exc:
                loop.call_soon_threadsafe(q.put_nowait, exc)
            loop.call_soon_threadsafe(q.put_nowait, None)

        threading.Thread(target=pump, daemon=True).start()
        self.timing.mark_headers()
        answer, error = "", ""
        finished = False  # the answer was read to its end (else it was cancelled or failed)
        try:
            while True:
                raw = await q.get()
                if raw is None:
                    break
                if isinstance(raw, Exception):
                    error = str(raw)
                    break
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                kind = ev.get("type")
                item = ev.get("item") or {}
                if kind == "item.completed" and item.get("type") == "agent_message":
                    answer = item.get("text") or answer  # the last message before turn.completed is the answer
                elif kind == "turn.completed":
                    usage = ev.get("usage") or {}
                    self.timing.input_tokens = usage.get("input_tokens")
                    self.timing.output_tokens = usage.get("output_tokens")
                    break
                elif kind in {"turn.failed", "error"}:
                    err = ev.get("error") or {}
                    error = str(err.get("message") if isinstance(err, dict) else err or ev.get("message") or kind)
                    break
            finished = True
        finally:
            self.timing.mark_done()

            def clean() -> None:
                for path in paths:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass

            clean()  # now; a file the program still holds open goes once it exits
            if proc.poll() is None:
                reap(proc, 3.0, stop_now=not finished, after=clean)  # never blocks listening
        if error or not answer:
            if not error and proc.poll() is not None:  # reading a running program's output would block
                try:
                    error = (proc.stderr.read() or b"").decode("utf-8", "replace")[-500:]
                except (OSError, ValueError):
                    error = ""
            raise ProviderError(plans.friendly_error(PLAN, error))
        self.timing.mark_token()
        yield answer


def create(model: str, config=None) -> CodexPlanProvider:
    return CodexPlanProvider(model, config)
