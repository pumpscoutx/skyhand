"""The Skyhand desktop app (Windows; the web UI also runs on any OS).

One process: the brain (server.serve) plus this object, which serves the
app's pages at http://127.0.0.1:<port>/app/, talks to them over /v1/app,
runs screen tasks, and drives a native shell when there is one (tray icon,
global hotkey and the on-screen progress card: desktop/win_shell.py).

Trust: pages are served only to a loopback Host (no DNS rebinding), /v1/app
accepts only this brain's own origin, and the page must present a token it
got in the URL fragment the shell opened (fragments never reach servers,
logs or Referer headers).

Wire (JSON over /v1/app):
  page -> app   hello{token} | task.start{text, live} | task.stop | confirm.reply{id, ok} | voice.start | voice.stop
                prefs.set{values} | history.get | history.clear | window.hide | open.url{url} | models.*
  app -> page   hello.ok | state{task, prefs, model, recent, ...} | history{items} | log{text}
                models.* | error{message}
"""
from __future__ import annotations

import asyncio
import hmac
import itertools
import json
import os
import re
import secrets
import threading
import time
import sys
import webbrowser
from pathlib import Path
from typing import Callable

from .steps import TaskState

WEB = Path(__file__).with_name("web")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".json": "application/json",
         ".ttf": "font/ttf"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src ws://127.0.0.1:* ws://localhost:*; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
CONFIRM_TIMEOUT_S = 30
MAX_HISTORY = 60
FINISHED = "Just finished: "  # how the voice check is told about the task before (not one still running)
MODEL_STATE_TTL_S = 1.0  # the window's model status is at most this old
CLICK_SEEN_S = 10.0  # "click X" ends early when X was on screen this recently
MODEL_WARM_S = 60.0  # the model replies fast this long after its last call
DEFAULT_PREFS = {"mode": "live", "theme": "auto", "hud": True, "hud_pin": False, "cursor": True, "hotkey": "ctrl+shift+space",
                 "voice_hotkey": "ctrl+alt+space", "start_at_login": False,
                 "listen_on_open": True, "listen_until_stop": True, "ask_first": False, "speak_replies": True,
                 "wake_word": True, "auto_update": True, "show_in_recordings": False, "engine": "live",
                 "live_turbo": True, "voice": "female"}


def _data(name: str) -> Path:
    d = Path.home() / ".skyhand"
    d.mkdir(mode=0o700, exist_ok=True)
    return d / name


def _join(base: str, more: str) -> str:
    """Words said after a request has started join it as a list: "open the 2048 game, left, right"
    reads as further instructions, and "book a table for 4, on Friday" still reads as one request."""
    base, more = base.rstrip(), more.strip()
    if base.endswith((".", "!", "?")):  # a finished sentence: the next one follows it
        return f"{base} {more}"
    return f"{base.rstrip(',')}, {more}"


def _load(name: str, default):
    try:
        return json.loads(_data(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(name: str, value) -> None:
    p = _data(name)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def spoken_result(item: dict) -> str:
    """What Skyhand says when a voice request ends: the result, short."""
    if item.get("continuing"):
        return ""
    if item.get("status") == "done":
        return item.get("summary") or "Done."
    if item.get("status") == "stopped":
        return "Stopped."
    return "I couldn't finish that." + (f" {item['error']}" if item.get("error") else "")


class DesktopApp:
    def __init__(self, cfg, shell=None):
        self.cfg = cfg
        self.shell = shell  # native hooks, optional (see win_shell.Shell)
        self.token = secrets.token_urlsafe(24)
        self.port = 0
        self.links: set[AppLink] = set()
        self.prefs = {**DEFAULT_PREFS, **_load("app.json", {})}
        # Hyper on by default; merge older app.json that omitted the key.
        if "live_turbo" not in self.prefs:
            self.prefs["live_turbo"] = True
            _save("app.json", self.prefs)
        if hasattr(cfg, "live_turbo"):
            self.cfg.live_turbo = bool(self.prefs.get("live_turbo", True))
        self.history: list[dict] = _load("app-history.json", [])
        self.task: TaskState | None = None
        self.runner: asyncio.Task | None = None
        self.hold: dict = {"killswitch": None}
        self._task_queue: list[tuple[str, bool, bool]] = []
        from .speaker import Speaker

        self.speaker = Speaker(str(cfg.data_dir), voice=lambda: self.prefs.get("voice", "female"))
        self.quick = None  # instant keys ("left", "up"), made on first use
        self.eyes = None  # the screen's elements, read ahead for instant clicks
        self.live_engine = None  # Settings > Live engine: the realtime model, made on first use
        if sys.platform == "win32":
            from ..act import apps

            apps.preload()  # Start-menu app list (~4 s once) for instant "open Chrome" etc.
        self._model_used_at = -1e9  # last model call (a task or a warm-up), for _warm_model
        self.task_by_voice = False
        self._confirms: dict[int, asyncio.Future] = {}
        self._cids = itertools.count(1)
        self.loop: asyncio.AbstractEventLoop | None = None
        self.listeners: list[Callable[[dict], None]] = []  # the shell's view of every state change
        self.voice = None  # VoiceSession while listening
        self.voice_for = None  # an extension link that asked to listen: its words go to the browser
        self._voice_for_live = False
        self.voice_state: dict = {"listening": False, "level": 0.0, "text": "", "final": False, "error": ""}
        self._model_cache: tuple | None = None
        from .. import __version__
        from .update import Updater

        self.updater = Updater(__version__, _data("updates"), on_change=self._update_changed,
                               enabled=lambda: bool(self.prefs.get("auto_update", True)), busy=self._busy)
        self.warm_plan()

    def start_updates(self) -> None:
        """(on the app's loop) Check for updates: only the installed app updates itself."""
        from ..frozen import FROZEN

        if FROZEN and sys.platform == "win32":
            self.updater.start()
        # An app update brings a newer extension: refresh the folder the browser loads it from.
        threading.Thread(target=self._refresh_extension, daemon=True).start()

    def _refresh_extension(self) -> None:
        from . import extension_setup

        try:
            extension_setup.sync()
        except OSError:
            pass

    def _extension_info(self) -> dict:
        from . import extension_setup

        return extension_setup.info()

    def _update_changed(self) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.broadcast)

    def warm_plan(self) -> None:
        """With a linked Claude plan, start its program now so the first task answers fast."""
        def go():
            try:
                from ..providers.claude_plan import warm_for

                warm_for(self.cfg)
            except Exception:
                pass
        threading.Thread(target=go, daemon=True).start()

    # ---------------------------------------------------------------- web
    def url(self, view: str = "") -> str:
        return f"http://127.0.0.1:{self.port}/app/{('#' + view + '&') if view else '#'}token={self.token}"

    def serve_file(self, path: str, http):
        rel = path.removeprefix("/app").lstrip("/") or "index.html"
        target = (WEB / rel).resolve()
        if WEB.resolve() not in target.parents or not target.is_file() or target.suffix not in TYPES:
            return http(404, "not found", "text/plain")
        return http(200, target.read_bytes(), TYPES[target.suffix], {"Content-Security-Policy": CSP})

    async def link(self, ws, hub) -> None:
        self.port = self.port or hub.port
        origin = ws.request.headers.get("Origin", "")
        if origin not in {f"http://127.0.0.1:{hub.port}", f"http://localhost:{hub.port}"}:
            await ws.close(1008, "only the Skyhand app may use /v1/app")
            return
        link = AppLink(self, ws, hub)
        try:
            await link.run()
        except Exception:
            pass

    # -------------------------------------------------------------- state
    def _model_state(self) -> dict:
        """The connected model, for the window. Reading it touches the system keystore
        (on macOS a `security` process), and voice level updates broadcast ~12 times a
        second: keep it for a moment instead of reading it every time."""
        from ..server import models_api

        now = time.monotonic()
        cached = self._model_cache
        if cached is None or now - cached[0] > MODEL_STATE_TTL_S or cached[1] != self.cfg.provider:
            cached = self._model_cache = (now, self.cfg.provider, models_api.current(self.cfg))
        return cached[2]

    def snapshot(self) -> dict:
        from .. import __version__

        pill_open = bool(self.shell and getattr(self.shell, "orb", None) and self.shell.orb.open)
        from ..live.perf import live_perf

        perf_mode = "hyper" if bool(self.prefs.get("live_turbo", True)) else "balanced"
        return {"type": "state", "task": self.task.d if self.task else None, "prefs": self.prefs,
                "perf": perf_mode, "perf_quiet_done_s": live_perf(self.cfg).quiet_done_s,
                "model": self._model_state(), "version": __version__, "platform": sys.platform,
                "recent": list(dict.fromkeys(h["text"] for h in self.history))[:6],
                "busy": bool(self.runner and not self.runner.done()), "voice": self.voice_state,
                "pill_open": pill_open, "update": self.updater.state, "extension": self._extension_info()}

    def broadcast(self, msg: dict | None = None) -> None:
        msg = msg or self.snapshot()
        for link in list(self.links):
            asyncio.ensure_future(link.send(**msg))
        if msg.get("type") == "state":
            for fn in list(self.listeners):
                try:
                    fn(msg)
                except Exception:
                    pass

    def on_event(self, ev: dict) -> None:
        """Runner events arrive here from any thread."""
        assert self.loop is not None

        def apply():
            if not self.task:
                return
            if ev.get("kind") == "say" and self.task_by_voice and self.prefs.get("speak_replies", True):
                self.speaker.say(ev.get("text", ""))
            if self.task.apply(ev):
                self.broadcast()
            elif ev.get("kind") == "log":
                self.broadcast({"type": "log", "text": ev.get("text", "")})

        self.loop.call_soon_threadsafe(apply)

    # -------------------------------------------------------------- live engine
    def _live_on(self) -> bool:
        """Requests go to the live engine: switched on, acting for real, and not asking before
        each step (live mode doesn't ask first yet, so that setting keeps the loop)."""
        return (self.prefs.get("engine") == "live" and self.prefs.get("mode") == "live"
                and not self.prefs.get("ask_first"))

    def _engine(self):
        from .live_engine import LiveEngine

        if self.live_engine is None:
            self.live_engine = LiveEngine(self.cfg, self.on_event, keep_open=self._keep_live_open)
        return self.live_engine

    def _voice_muted(self) -> bool:
        if self.speaker.speaking:
            return True
        if self.shell is not None and getattr(self.shell.orb, "typing", False):
            return True
        return False

    def _keep_live_open(self) -> bool:
        """Keep the realtime session while the listening pill or mic is active."""
        v = self.voice_state
        if v.get("listening") and not v.get("waiting"):
            return True
        if self.shell is not None and getattr(self.shell, "orb", None) and self.shell.orb.open:
            return True
        return False

    def submit_request(self, text: str, *, by_voice: bool = False, from_typing: bool = False) -> None:
        """One path for voice finals and pill chat: same live reflexes, then the same task runner."""
        text = text.strip()[:2000]
        if not text:
            raise ValueError("Tell Skyhand what to do first.")
        if self._live_on():
            asyncio.ensure_future(self._engine().warm())
        if from_typing:
            self.hold["typed"] = True
        self.start_task(text, self.prefs.get("mode") == "live", by_voice=by_voice or from_typing)

    # -------------------------------------------------------------- tasks
    def start_task(self, text: str, live: bool, by_voice: bool = False) -> None:
        from .runner import run_screen_task

        text = text.strip()[:2000]
        if not text:
            raise ValueError("Tell Skyhand what to do first.")
        if self.runner and not self.runner.done() and self.live_engine is not None and self.live_engine.busy:
            from ..live.pill_request import is_follow_up

            if is_follow_up(text, self.hold):
                asyncio.ensure_future(self.live_engine.add(text))
                if self.task:
                    self.task.apply({"kind": "note", "text": f"You added: “{text}”"})
                self.broadcast()
                return
            self._task_queue.append((text, live, by_voice))
            if self.task:
                self.task.apply({"kind": "note", "text": f"Queued next: “{text}”"})
            self.broadcast()
            return
        if self.runner and not self.runner.done():
            brain = self.hold.get("brain")
            if brain is not None:
                brain.follow_up(text)
                if self.task:
                    self.task.apply({"kind": "note", "text": f"You added: “{text}”"})
                self.broadcast()
                return
            if self.live_engine is not None and self.live_engine.busy:
                from ..live.pill_request import is_follow_up

                if is_follow_up(text, self.hold):
                    asyncio.ensure_future(self.live_engine.add(text))
                    if self.task:
                        self.task.apply({"kind": "note", "text": f"You added: “{text}”"})
                    self.broadcast()
                    return
            self._task_queue.append((text, live, by_voice))
            return
        self.loop = asyncio.get_running_loop()
        self.task_by_voice = bool(by_voice)
        self.task = TaskState(text, live)
        self.hold["continuous_pill"] = bool(self.prefs.get("listen_until_stop", True) and self.shell
                                            and getattr(self.shell, "orb", None) and self.shell.orb.open)
        self.hold.pop("brain", None)  # the last task's; this one's is set when it starts
        self.hold.pop("early_words", None)
        self.hold.pop("voice_base", None)  # the last task's spoken request
        self.hold.pop("voice_shown", None)
        self.broadcast()

        async def go():
            msg = None
            t0 = time.monotonic()
            user_stopped = False
            try:
                if self.shell:
                    await asyncio.to_thread(self.shell.task_starting)  # hide the window before the first screenshot
                if live and self._live_on():
                    msg = await self._engine().run(text, self.hold)
                    if msg.get("fallback"):  # no Gemini key or no connection: the loop does it
                        self.task.apply({"kind": "note", "text": msg.get("error") or "Live mode couldn't start"})
                        self.broadcast()
                        msg = None
                if msg is None:
                    msg = await run_screen_task(self.cfg, text, live, self.on_event, self.confirm, self.hold,
                                                prefs=self.prefs, hud=self.shell.card if self.shell else None)
                self._model_used_at = time.monotonic()  # the task kept the model warm
            except asyncio.CancelledError:
                user_stopped = True
                if not msg:
                    msg = {"status": "stopped", "summary": "", "ms": round((time.monotonic() - t0) * 1000)}
            finally:
                self.hold.pop("voice_started", None)
                self.hold.pop("_last_partial", None)
                if self.task and msg is not None and not (user_stopped and self.task.d.get("endedAt")):
                    item = self.task.finish(msg)
                    if not user_stopped:
                        self.history = [item, *self.history][:MAX_HISTORY]
                        _save("app-history.json", self.history)
                    if self.task_by_voice and self.prefs.get("speak_replies", True) and not user_stopped:
                        line = spoken_result(item)
                        if line:
                            self.speaker.say(line)
                if not (msg and msg.get("continuing")):
                    self.hold.pop("voice_shown", None)
                self.runner = None
                self._ensure_voice_listening()
                self.broadcast()
                if self._task_queue and not user_stopped:
                    qt, ql, qb = self._task_queue.pop(0)
                    self.start_task(qt, ql, by_voice=qb)

        self.runner = asyncio.create_task(go())

    # -------------------------------------------------------------- voice
    def _ensure_voice_listening(self) -> None:
        """After each task: keep the pill mic live for the next utterance."""
        if not self.prefs.get("listen_until_stop", True):
            return
        if not self._pill_open():
            return
        if self.voice and self.voice.active:
            self.voice.set_direct(True)
            self.voice.clear_transcript()
            return
        self.voice_start(direct=True)

    @staticmethod
    def _same_spoken(a: str, b: str) -> bool:
        na = re.sub(r"[^\w ]+", "", (a or "").lower()).strip()
        nb = re.sub(r"[^\w ]+", "", (b or "").lower()).strip()
        return bool(na and nb and (na == nb or na.startswith(nb) or nb.startswith(na)))

    def voice_start(self, direct: bool = True) -> None:
        """Listen until stopped. The task starts as soon as the request is clear.

        direct: everything you say is a request (you opened Skyhand or pressed the talk key).
        Otherwise Skyhand waits for "Hey Sky" (the wake_word setting) and shows nothing until then.
        """
        from .voice import VoiceSession

        self.loop = asyncio.get_running_loop()
        self.voice_for = None  # asked here (shortcut, window, "Hey Sky"): the words are the app's
        wake = bool(self.prefs.get("wake_word", True))
        if not direct and not wake:
            return
        if self.voice and self.voice.active:
            if direct or self.voice.wake:
                self.voice.set_direct(direct)
                return
            # listening without "Hey Sky": a fresh session below adds it
            asyncio.ensure_future(self.voice.stop())
        self.voice = VoiceSession(self.cfg, self._voice_changed, self._voice_intent, self._voice_final,
                                  on_partial=self._voice_partial, muted=self._voice_muted,
                                  wake=wake, direct=direct, context=self._doing, quick_end=self._complete_command)
        self.voice.start()
        if self.prefs.get("speak_replies", True):
            self.speaker.warm()  # so the first spoken reply starts at once

    def voice_start_for(self, link) -> None:
        """The browser extension's mic button: the same session and widget, its words go to the browser."""
        self.voice_start(direct=True)
        self.voice_for = link
        self._voice_for_live = bool(self.voice_state.get("listening")) and not self.voice_state.get("waiting")
        link._voice_changed(self.voice_state)

    async def voice_release(self, link) -> None:
        """The extension stopped listening (or went away): back to "Hey Sky", or quiet."""
        if self.voice_for is not link:
            return
        self.voice_for = None
        link._voice_changed({**self.voice_state, "listening": False})
        await self.voice_rest()

    def voice_wait_for_wake(self) -> None:
        """Listen in the background for "Hey Sky", when that's on and a model is ready."""
        if self.prefs.get("wake_word", True) and self.snapshot()["model"]["ready"]:
            self.voice_start(direct=False)

    def _pill_open(self) -> bool:
        return bool(self.shell and getattr(self.shell, "orb", None) and self.shell.orb.open)

    async def pill_dormant(self) -> None:
        """Pill hidden: no mic, no live session, no screen control until the user opens the pill again."""
        self.stop_task("pill closed")
        self._task_queue.clear()
        self.hold.pop("continuous_pill", None)
        self.hold.pop("pill_thread", None)
        self.task = None  # no progress card or "done" toast after the pill is closed
        self.speaker.stop()
        if self.voice:
            await self.voice.stop()
        self.voice_state = {"listening": False, "waiting": False}
        brain = self.hold.get("brain")
        if brain is not None:
            brain.speech_over()
        if self.live_engine is not None:
            try:
                await self.live_engine.close()
            except Exception:
                pass
        self.broadcast()

    async def voice_rest(self) -> None:
        """While the pill is open: back to waiting for "Hey Sky", or stop listening when that's off."""
        if not self._pill_open():
            await self.pill_dormant()
            return
        if self.voice and self.voice.active and self.voice.wake and self.prefs.get("wake_word", True):
            self.voice.set_direct(False)
            brain = self.hold.get("brain")
            if brain is not None:
                brain.speech_over()
            return
        await self.voice_stop()

    async def voice_stop(self) -> None:
        self.speaker.stop()
        if self.voice:
            await self.voice.stop()
        brain = self.hold.get("brain")
        if brain is not None:
            brain.speech_over()

    async def voice_toggle(self) -> None:
        if self.voice and self.voice.active:
            await self.voice_stop()
        else:
            self.voice_start()

    def _voice_changed(self, state: dict) -> None:
        if (self._pill_open() and self._live_on() and state.get("listening") and not state.get("waiting")
                and not (self.voice_state.get("listening") and not self.voice_state.get("waiting"))):
            # "Hey Sky" (or the shortcut): connect live mode now, so the first command finds it ready.
            asyncio.ensure_future(self._engine().warm())
        self.voice_state = state
        self.broadcast()
        link = self.voice_for
        if link is not None:
            heard = bool(state.get("listening")) and not state.get("waiting")
            # Done once listening has started and stopped (or gone back to waiting for "Hey Sky"),
            # or on an error; not while the microphone is still getting ready.
            done = (self._voice_for_live and not heard) or (bool(state.get("error")) and not state.get("listening"))
            self._voice_for_live = self._voice_for_live or heard
            link._voice_changed({**state, "listening": False} if done else state)
            if done:
                self.voice_for = None

    def _busy(self) -> bool:
        return bool(self.runner and not self.runner.done())

    def _doing(self) -> str:
        """What the running task was asked ("" when idle), for judging what is said."""
        if not self._busy():
            # Just after a task, what it was about: a follow-up on the same thing ("now send it to Sam") is for Sky.
            import time as _t

            from ..live.pill_request import THREAD_S

            th = self.hold.get("pill_thread") or {}
            if th.get("goal") and _t.monotonic() - th.get("t", 0) < THREAD_S:
                said = f" (Sky said: {th['said'][:160]})" if th.get("said") else ""
                return f"{FINISHED}{th['goal'][:240]}{said}"
            return ""
        return getattr(self.hold.get("brain"), "task", "") or (self.task.d.get("text", "") if self.task else "")

    def _quick(self, text: str) -> bool:
        """Only key words ("left", "up up", "press enter"): pressed at once in the window in front."""
        from .quick import QuickKeys, is_stop, quick_keys

        if self._busy() and is_stop(text):
            self.stop_task("stopped by voice")
            return True
        keys = quick_keys(text)
        if keys is None or self.prefs.get("mode") != "live" or not self.prefs.get("quick_keys", True):
            return False
        if self.quick is None:
            self.quick = QuickKeys()
        if self.quick.why_not():
            return False  # the brain handles it: it can bring the right window forward first
        asyncio.get_running_loop().run_in_executor(None, self.quick.press, keys)
        if self.task and self._busy():
            self.task.apply({"kind": "note", "text": f"Pressed {', '.join(keys)}"})
            self.broadcast()
        return True

    def _quick_on(self) -> bool:
        return self.prefs.get("mode") == "live" and bool(self.prefs.get("quick_keys", True))

    def _quick_click(self, text: str) -> bool:
        """ "Click try again": when exactly one thing on screen has that name, click it now.
        Otherwise (none, two, or the wrong window in front) the model takes the request as usual."""
        from .quick import QuickKeys, can_see_screen, click_target, find_target

        target = click_target(text)
        if target is None or not self._quick_on() or not can_see_screen():
            return False
        if self.quick is None:
            self.quick = QuickKeys()
        if self.quick.why_not():
            return False

        async def go():
            el = None
            try:
                el = find_target(target, await self._screen().elements())
            except Exception:
                el = None
            if el is None:
                self._voice_final_model(text)
                return
            await asyncio.get_running_loop().run_in_executor(None, self.quick.click_element, el)
            if self.task and self._busy():
                self.task.apply({"kind": "note", "text": f"Clicked “{el.name[:60]}”"})
                self.broadcast()

        asyncio.ensure_future(go())
        return True

    def _complete_command(self, text: str) -> bool:
        """The words so far are a whole instant command, so a short pause ends them:
        keys ("left"), "stop", or a click on a name that is on screen exactly as said."""
        from .quick import click_target, find_target, is_stop, quick_keys

        if not self._quick_on():
            return False
        if quick_keys(text) is not None or (self._busy() and is_stop(text)):
            return True
        target = click_target(text)
        if not target or self.eyes is None:
            return False
        snap = self.eyes.snapshot
        # To stop listening, a recent read is enough (the click itself reads the screen fresh).
        if snap is None or time.monotonic() - snap[0] > CLICK_SEEN_S:
            return False
        self.eyes.prefetch()  # fresh by the time the click looks
        return find_target(target, snap[2], exact=True) is not None

    def _screen(self):
        from .quick import ScreenEyes

        if self.eyes is None:
            self.eyes = ScreenEyes()
        return self.eyes

    def _voice_intent(self, text: str) -> None:
        """The words so far are already a complete request: start now."""
        if self.voice_for is not None:
            return self.voice_for._voice_intent(text)
        from .quick import click_target

        if self._quick(text):
            self.hold["quick_done"] = text
            return
        if click_target(text) is not None and self._quick_on():
            return  # "click try again": the finished words decide (a click now, or the model)
        if self._busy() or self._live_on():
            return  # (live: reflexes act on the words as they come; the finished words go to the model)
        try:
            self.submit_request(text, by_voice=True)
        except ValueError:
            return
        self.hold["voice_started"] = text  # this utterance already has its task

    def _live_follow_up(self, text: str, *, final: bool) -> bool:
        """Route pill speech into the live engine while a live request is running."""
        engine = self.live_engine
        if not (self._live_on() and engine is not None and engine.busy and engine.agent is not None):
            return False
        from ..live.pill_request import prepare

        if final:
            merged, follow = prepare(text, self.hold)
            if follow:
                engine.agent.begin_follow_up(merged, raw=text)
                asyncio.ensure_future(engine.agent._tell(merged))  # (with the screen as it is now)
                if self.task:
                    self.task.apply({"kind": "note", "text": f"You added: “{text}”"})
                    self.broadcast()
            else:
                return False
        else:
            engine.heard(text)
        return True

    def _correct(self, text: str, final: bool) -> None:
        """More of the request arrived after its task started: the task now works on the fuller words."""
        if not self._busy():
            return
        if self._live_follow_up(text, final=final):
            if final and self.task:
                self.task.apply({"kind": "note", "text": f"You said: “{text}”"})
                self.broadcast()
            return
        brain = self.hold.get("brain")
        if brain is None:
            # The task is still starting (the words came in a burst): it starts on these words.
            self.hold["early_words"] = (text, final)
            return
        brain.task_from_partial = True  # the fuller request replaces the early one
        brain.add_utterance(text, final=final)
        if final and self.task:
            self.task.apply({"kind": "note", "text": f"You said: “{text}”"})
            self.broadcast()

    def _warm_model(self) -> None:
        """You started talking: if the model sat idle, wake it with a tiny request now, so the real
        one finds it warm. After a few idle minutes the first reply took ~4.5 s, the next ~0.7 s."""
        now = time.monotonic()
        if self._busy() or now - self._model_used_at < MODEL_WARM_S:
            return
        self._model_used_at = now

        async def go():
            from ..providers import get_provider
            from ..providers.base import Message

            try:
                p = get_provider(self.cfg.provider, self.cfg)
                if not str(getattr(p, "base_url", "")).startswith("http"):
                    return  # a local app or CLI: nothing to wake over the network
                async for _ in p.stream([Message("system", "Reply with one word."), Message("user", "ok")],
                                        max_tokens=8):
                    break
            except Exception:
                pass

        asyncio.ensure_future(go())

    def _voice_partial(self, text: str) -> None:
        if self.voice_for is not None:
            return self.voice_for._voice_partial(text)
        if text:
            prev = self.hold.get("_last_partial") or ""
            if len(text.split()) >= len(prev.split()):
                self.hold["_last_partial"] = text
        self._warm_model()
        from .quick import can_see_screen, click_target, is_stop, quick_keys

        if self._live_on() and self._busy() and quick_keys(text) is None and not is_stop(text) and \
                not (click_target(text) is not None and self._quick_on()):
            self._engine().heard(text)  # a reflex may act on the words before they are finished

        if self._quick_on() and can_see_screen():
            self._screen().prefetch()  # what's on screen, read while you talk: ready when you finish
        if quick_keys(text) is not None or is_stop(text) or (click_target(text) is not None and self._quick_on()):
            return  # "left", "click Next": done at once when it's finished, never added to a running task
        started = self.hold.get("voice_started")
        if started:
            if len(text.split()) > len(started.split()):
                self.hold["voice_started"] = text
                self._correct(text, final=False)
            return
        base = self.hold.get("voice_base")
        if base and self._busy():
            # More of the request after a pause: the task hears it as it's said, added to what came before.
            full = _join(base, text)
            if len(full) > len(self.hold.get("voice_shown") or base) + 3:
                self.hold["voice_shown"] = full
                self._correct(full, final=False)

    def _voice_final(self, text: str) -> None:
        if self.voice_for is not None:
            return self.voice_for._voice_final(text)
        last = self.hold.pop("_last_partial", "") or ""
        if len(last.split()) > len((text or "").split()):
            text = last
        if self.hold.pop("quick_done", None) is not None or self._quick(text) or self._quick_click(text):
            return
        self._voice_final_model(text)

    def _voice_final_model(self, text: str) -> None:
        """A finished request for the model: a new task, or more for the running one."""
        last = self.hold.get("_last_partial") or ""
        if len(last.split()) > len((text or "").split()):
            text = last
        started = self.hold.pop("voice_started", None)
        if started is not None:
            if self._busy() or self.hold.get("brain") is not None:
                self._correct(text, final=True)
            elif not self._same_spoken(text, started):
                try:
                    self.submit_request(text, by_voice=True)
                except ValueError:
                    pass
            self.hold["voice_base"] = text
            return
        if self._busy():
            base = self.hold.get("voice_base")
            full = _join(base, text) if base else text
            if self._live_follow_up(full, final=True):
                self.hold["voice_base"] = full
                self.hold.pop("voice_shown", None)
                if self.task:
                    self.task.apply({"kind": "note", "text": f"You said: “{full}”"})
                self.broadcast()
                return
            # Loop planner task: merge into the running brain.
            self._correct(full, final=True)
            self.hold["voice_base"] = full
            self.hold.pop("voice_shown", None)
            return
        try:
            self.submit_request(text, by_voice=True)
        except ValueError:
            return
        self.hold["voice_base"] = text
        if self.voice and self.voice.active:
            self.voice.clear_transcript()

    def stop_task(self, why: str = "stopped") -> None:
        """Stop immediately: kill in-flight actions, cancel the runner, refresh the UI."""
        self.speaker.stop()
        self._task_queue.clear()
        ks = self.hold.get("killswitch")
        if ks and not ks.stopped:
            ks.trigger(why)
        if self.live_engine is not None:
            self.live_engine.stop()
        brain = self.hold.get("brain")
        if brain is not None:
            brain.interrupt(why)
        for fut in self._confirms.values():
            if not fut.done():
                fut.set_result(False)
        if self.task and not self.task.d.get("endedAt"):
            now = int(time.time() * 1000)
            self.task.d.update(status="stopped", phase="Stopped", confirm=None, endedAt=now,
                               summary="", ms=now - int(self.task.d.get("startedAt") or now))
            for s in self.task.d.get("steps") or []:
                if s.get("status") == "running":
                    s["status"] = "error"
            self.broadcast()
        run = self.runner
        if run is not None and not run.done():
            run.cancel()
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self._abort_live_turn)

    def _abort_live_turn(self) -> None:
        eng = self.live_engine
        if eng is None or eng.agent is None:
            return
        asyncio.create_task(eng.agent.abort_turn())

    async def confirm(self, cmd, verdict) -> bool:
        from ..commands import describe_command

        cid = next(self._cids)
        fut = asyncio.get_running_loop().create_future()
        self._confirms[cid] = fut
        self.hold["confirming"] = True
        if self.task:
            self.task.ask(cid, describe_command(cmd), verdict.reason, CONFIRM_TIMEOUT_S)
        self.broadcast()
        try:
            return await asyncio.wait_for(fut, CONFIRM_TIMEOUT_S)
        except TimeoutError:
            return False
        finally:
            self._confirms.pop(cid, None)
            self.hold["confirming"] = False
            if self.task:
                self.task.answered()
            self.broadcast()

    def reply(self, cid: int, ok: bool) -> None:
        fut = self._confirms.get(cid)
        if fut and not fut.done():
            fut.set_result(ok)

    def set_prefs(self, values: dict) -> None:
        clean = {k: v for k, v in values.items() if k in DEFAULT_PREFS and type(v) is type(DEFAULT_PREFS[k])}
        if "mode" in clean and clean["mode"] not in {"live", "preview"}:
            clean.pop("mode")
        if "theme" in clean and clean["theme"] not in {"auto", "light", "dark"}:
            clean.pop("theme")
        if "engine" in clean and clean["engine"] not in {"loop", "live"}:
            clean.pop("engine")
        if "voice" in clean:
            if clean["voice"] not in {"female", "male"}:
                clean.pop("voice")
            elif clean["voice"] != self.prefs.get("voice") and self.speaker.neural is not None:
                self.speaker.stop()
                self.speaker.neural = None  # the next reply loads the new voice
        if "live_turbo" in clean:
            self.cfg.live_turbo = bool(clean["live_turbo"])
            from ..live.perf import live_perf

            perf = live_perf(self.cfg)
            if self.live_engine is not None:
                self.live_engine._perf = perf
                self.live_engine._quiet_done_s = perf.quiet_done_s
                self.live_engine._stable_s = perf.stable_words_s
            agent = getattr(self.live_engine, "agent", None) if self.live_engine else None
            if agent is not None:
                agent.perf = perf
                agent.idle_gap_s = perf.idle_gap_s
                agent.busy_hold_s = perf.busy_hold_s
        old = dict(self.prefs)
        self.prefs.update(clean)
        if "wake_word" in clean and clean["wake_word"] != old.get("wake_word", True):
            if clean["wake_word"]:
                self.voice_wait_for_wake()
            elif self.voice and self.voice.active and self.voice.wake:
                asyncio.ensure_future(self.voice_stop())  # the microphone goes off
        if self.shell:
            if clean.get("start_at_login") is not None and clean["start_at_login"] != old["start_at_login"]:
                try:
                    self.shell.set_start_at_login(clean["start_at_login"])
                except OSError as exc:
                    self.prefs["start_at_login"] = old["start_at_login"]
                    raise ValueError(f"Could not change start-up: {exc}") from exc
            if clean.get("voice_hotkey") and clean["voice_hotkey"] != old["voice_hotkey"]:
                from .win_shell import VOICE_HOTKEY_ID

                if not self.shell.set_hotkey(clean["voice_hotkey"], VOICE_HOTKEY_ID):
                    self.prefs["voice_hotkey"] = old["voice_hotkey"]
                    raise ValueError("That shortcut is taken by another app or isn't valid. Try another.")
            if clean.get("hotkey") and clean["hotkey"] != old["hotkey"]:
                if not self.shell.set_hotkey(clean["hotkey"]):
                    self.prefs["hotkey"] = old["hotkey"]
                    raise ValueError("That shortcut is taken by another app or isn't valid. Try another.")
        _save("app.json", self.prefs)
        self.broadcast()


class AppLink:
    def __init__(self, app: DesktopApp, ws, hub):
        self.app, self.ws, self.hub = app, ws, hub

    async def send(self, **msg) -> None:
        try:
            await self.ws.send(json.dumps(msg, default=str))
        except Exception:
            pass

    async def run(self) -> None:
        from ..server import models_api

        first = json.loads(await asyncio.wait_for(self.ws.recv(), 10))
        token = str(first.get("token", "")) if first.get("type") == "hello" else ""
        if not hmac.compare_digest(token.encode(), self.app.token.encode()):
            await self.ws.close(1008, "open Skyhand from its tray icon")
            return
        self.app.loop = asyncio.get_running_loop()
        self.app.links.add(self)
        listener = lambda m: self.app.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.send(**m)))  # noqa: E731
        models_api.listeners.add(listener)
        await self.send(type="hello.ok")
        await self.send(**self.app.snapshot())
        try:
            async for raw in self.ws:
                if not isinstance(raw, str):
                    continue
                msg = json.loads(raw)
                try:
                    await self.receive(msg)
                except (ValueError, KeyError, TypeError) as exc:
                    await self.send(type="error", message=str(exc), rid=msg.get("rid"))
        finally:
            models_api.listeners.discard(listener)
            self.app.links.discard(self)

    async def receive(self, msg: dict) -> None:
        app, kind = self.app, msg.get("type", "")
        if kind.startswith("models."):
            from ..keystore import KeyStoreError
            from ..server import models_api

            try:
                reply = await models_api.handle(app.cfg, msg, self.hub.port)
            except (ValueError, KeyStoreError) as exc:
                reply = {"type": "models.error", "request": kind, "message": str(exc)}
            if reply is None:
                raise ValueError(f"unknown type {kind!r}")
            if reply["type"] == "models.signin":
                webbrowser.open(reply["url"])  # in the user's own browser, where they are signed in
            await self.send(**reply, rid=msg.get("rid"))
            if reply["type"] == "models.saved":
                app.warm_plan()
                if app.live_engine is not None and not app.live_engine.busy:
                    await app.live_engine.close()  # (it still holds the model connected before)
                app.voice_wait_for_wake()
                app.broadcast()
        elif kind == "task.start":
            app.submit_request(str(msg["text"]), from_typing=True)
        elif kind == "voice.start":
            app.voice_start()
        elif kind == "voice.stop":
            await app.voice_stop()
        elif kind == "task.stop":
            app.stop_task("stopped from Skyhand")
        elif kind == "confirm.reply":
            app.reply(int(msg["id"]), bool(msg.get("ok")))
        elif kind == "prefs.set":
            app.set_prefs(dict(msg["values"]))
        elif kind == "history.get":
            await self.send(type="history", items=app.history)
        elif kind == "history.clear":
            app.history = []
            _save("app-history.json", [])
            await self.send(type="history", items=[])
            app.broadcast()
        elif kind == "window.hide":
            if app.shell:
                await asyncio.to_thread(app.shell.hide_window)
        elif kind == "open.url":
            url = str(msg["url"])
            if url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
                webbrowser.open(url)
        elif kind == "update.check":
            asyncio.ensure_future(app.updater.check())
        elif kind == "update.apply":
            app.updater.install()
        elif kind == "extension.setup":
            from . import extension_setup

            folder = await asyncio.to_thread(extension_setup.sync, True)
            if folder is None:
                raise ValueError("This copy of Skyhand doesn't include the browser extension.")
            await asyncio.to_thread(extension_setup.reveal, folder)
            app.broadcast()
        elif kind == "ping":
            await self.send(type="pong")
        else:
            raise ValueError(f"unknown type {kind!r}")
