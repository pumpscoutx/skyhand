"""claude-plan:<model>: Claude Pro / Max through the official `claude` program.

Each turn runs `claude -p` with stream-json in and out, the built-in tools,
settings, MCP servers and session saving all off, Skyhand's system prompt in
place of Claude Code's, and an empty working folder. The program starts in
about two seconds, so one is always kept started and waiting for its turn:
the reply then begins about as fast as a direct API call.
"""
from __future__ import annotations

import asyncio
import atexit
import hashlib
import json
import subprocess
import threading
from pathlib import Path
from typing import AsyncIterator, Sequence

from ..commands import PIXELS
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from . import plans


def reap(proc: subprocess.Popen, grace_s: float, stop_now: bool = False, after=None) -> None:
    """End a plan's program without ever blocking the event loop (a blocked loop froze
    listening for up to 2 s). A thread gives it `grace_s` to exit (none when `stop_now`:
    the answer is no longer wanted), kills it if needed, then runs `after`."""
    def run() -> None:
        try:
            if stop_now:
                proc.kill()
            try:
                proc.wait(grace_s)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)
        except Exception:
            pass
        if after is not None:
            after()

    threading.Thread(target=run, daemon=True, name="skyhand-reap").start()

PLAN = "claude-plan"
_lock = threading.Lock()
_warm: dict[tuple[str, str, str], subprocess.Popen] = {}  # (program, model, system hash) -> started, waiting process
_all: set[subprocess.Popen] = set()


def _cleanup() -> None:
    for p in list(_all):
        try:
            p.kill()
        except OSError:
            pass


atexit.register(_cleanup)


def flatten(messages: list[Message]) -> tuple[str, str]:
    """(system prompt, one user turn). The program takes one user message per
    turn, so the earlier turns of the task travel as text before the newest one."""
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    turns = [m for m in messages if m.role != "system"]
    if not turns:
        return system, ""
    *earlier, last = turns
    if not earlier:
        return system, last.content
    lines = ["Earlier in this task, oldest first:"]
    for m in earlier:
        lines.append(("[Your reply]\n" if m.role == "assistant" else "[Skyhand]\n") + m.content.strip())
    lines.append("[Now]\n" + last.content)
    return system, "\n\n".join(lines)


class ClaudePlanProvider:
    supports_images = True
    supports_audio_in = False
    coordinate_space = PIXELS

    def __init__(self, model: str, config=None, program: str | None = None):
        self.model = model or plans.PLANS[PLAN]["default_model"]
        self.name = f"{PLAN}:{self.model}"
        self._program = program
        self.timing = StreamTiming()

    # ---------------------------------------------------------- processes
    def _prog(self) -> str:
        prog = self._program or plans.find_program("claude")
        if not prog:
            raise ProviderError("Claude's official program (claude) is not installed. Open Settings and connect your Claude plan.")
        return prog

    def _system_file(self, system: str) -> tuple[str, Path]:
        digest = hashlib.sha256(system.encode()).hexdigest()[:16]
        path = Path(plans.workdir()) / f"system-{digest}.txt"
        if not path.exists():
            path.write_text(system, encoding="utf-8")
        return digest, path

    def _spawn(self, system_path: Path) -> subprocess.Popen:
        args = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--include-partial-messages",
                "--verbose", "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence",
                "--model", self.model, "--system-prompt-file", str(system_path)]
        p = subprocess.Popen(plans.argv_for(self._prog(), args), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=plans.child_env(), cwd=plans.workdir(),
                             creationflags=plans.NO_WINDOW)
        _all.add(p)
        return p

    def _take(self, key: tuple[str, str, str], system_path: Path) -> subprocess.Popen:
        with _lock:
            p = _warm.pop(key, None)
        if p is not None and p.poll() is None:
            return p
        return self._spawn(system_path)

    def _rewarm(self, key: tuple[str, str, str], system_path: Path) -> None:
        def go():
            try:
                p = self._spawn(system_path)
            except Exception:
                return
            with _lock:
                old = _warm.pop(key, None)
                _warm[key] = p
            if old is not None:
                old.kill()
        threading.Thread(target=go, daemon=True).start()

    def warm(self, system: str) -> None:
        """Start a program now, so the first turn of the next task is fast too."""
        digest, path = self._system_file(system)
        key = (self._prog(), self.model, digest)
        with _lock:
            ready = key in _warm and _warm[key].poll() is None
        if not ready:
            self._rewarm(key, path)

    # -------------------------------------------------------------- turn
    async def stream(self, messages: list[Message], *, images: Sequence[Frame] = (),
                     tools: Sequence[ToolSpec] = (), max_tokens: int = 800) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        system, text = flatten(messages)
        digest, path = self._system_file(system)
        key = (self._prog(), self.model, digest)
        proc = self._take(key, path)
        self._rewarm(key, path)  # the next turn's program starts while this one answers
        content = [{"type": "image", "source": {"type": "base64", "media_type": f.mime, "data": f.b64()}}
                   for f in images]
        content.append({"type": "text", "text": text or "Continue."})
        line = json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"

        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()

        def pump():
            try:
                proc.stdin.write(line.encode("utf-8"))
                proc.stdin.close()
                for raw in proc.stdout:
                    loop.call_soon_threadsafe(q.put_nowait, raw)
            except (OSError, ValueError) as exc:
                loop.call_soon_threadsafe(q.put_nowait, exc)
            loop.call_soon_threadsafe(q.put_nowait, None)

        threading.Thread(target=pump, daemon=True).start()
        self.timing.mark_headers()
        streamed = False
        error = ""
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
                if kind == "stream_event":
                    e = ev.get("event") or {}
                    d = e.get("delta") or {}
                    if e.get("type") == "content_block_delta" and d.get("type") == "text_delta" and d.get("text"):
                        streamed = True
                        self.timing.mark_token()
                        yield d["text"]
                elif kind == "assistant" and not streamed:
                    msg = ev.get("message") or {}
                    if msg.get("error") or ev.get("error"):
                        error = str(msg.get("error") or ev.get("error"))
                    for block in msg.get("content") or []:
                        if block.get("type") == "text" and block.get("text"):
                            streamed = True
                            self.timing.mark_token()
                            yield block["text"]
                elif kind == "result":
                    usage = ev.get("usage") or {}
                    self.timing.input_tokens = usage.get("input_tokens")
                    self.timing.output_tokens = usage.get("output_tokens")
                    if ev.get("is_error") or ev.get("subtype") not in (None, "success"):
                        error = str(ev.get("result") or ev.get("subtype") or "error")
                    break
            finished = True
        finally:
            self.timing.mark_done()
            _all.discard(proc)
            if proc.poll() is None:
                reap(proc, 2.0, stop_now=not finished)
        if error or not streamed:
            if not error and proc.poll() is not None:  # reading a running program's output would block
                try:
                    error = (proc.stderr.read() or b"").decode("utf-8", "replace")[-500:]
                except (OSError, ValueError):
                    error = ""
            raise ProviderError(plans.friendly_error(PLAN, error))


def create(model: str, config=None) -> ClaudePlanProvider:
    return ClaudePlanProvider(model, config)



def warm_for(cfg, browser: bool = False) -> bool:
    """Start the Claude program for the configured plan model with the prompt the
    brain's first turn will use (the Windows app calls this when it opens and when
    the model changes). False when the configured model is not a Claude plan."""
    from ..brain.prompt import system_prompt
    from ..commands import coordinate_space
    from ..config import split_spec

    vendor, model = split_spec(cfg.provider)
    if vendor != PLAN or not plans.find_program("claude"):
        return False
    prov = ClaudePlanProvider(model, cfg)
    prov.warm(system_prompt(coordinate_space(prov, cfg.coordinate_space), pointer=False, elements=False, browser=browser))
    return True
