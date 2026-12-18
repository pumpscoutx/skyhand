"""skyhand run | doctor | replay | bench"""
from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import time
from contextlib import aclosing
from pathlib import Path

from . import __version__
from .config import Config, ConfigError, load_config, split_spec

DEFAULT_PING_MODELS = {
    "openai": "openai:gpt-6-luna",
    "anthropic": "anthropic:claude-haiku-5-5",
    "gemini": "gemini:gemini-3.1-flash-lite",
    "openrouter": "openrouter:google/gemini-3.1-flash-lite",
}


# --------------------------------------------------------------------- helpers
def _apply_key_envs(cfg: Config, pairs: list[str] | None) -> None:
    for pair in pairs or []:
        vendor, sep, env = pair.partition("=")
        if not sep or not env:
            raise SystemExit(f"--key-env expects VENDOR=ENV_NAME, got {pair!r}")
        cfg.set_key_env(vendor.strip().lower(), env.strip())


def _config_from_args(args) -> Config:
    overrides = {
        "provider": getattr(args, "provider", None),
        "decider": getattr(args, "decider", None),
        "max_turns": getattr(args, "max_turns", None),
        "fps": getattr(args, "fps", None),
        "display": getattr(args, "display", None),
        "stt": getattr(args, "stt", None),
        "runs_dir": getattr(args, "runs_dir", None),
        "pointer": getattr(args, "pointer", None),
    }
    cfg = load_config(getattr(args, "config", None), overrides)
    if getattr(args, "exclude_app", None):
        cfg.exclude_bundle_ids = list(cfg.exclude_bundle_ids) + list(args.exclude_app)
    _apply_key_envs(cfg, getattr(args, "key_env", None))
    return cfg


def _key_vendor(spec: str) -> str | None:
    """The vendor whose key a spec needs (None = no key needed)."""
    vendor, rest = split_spec(spec)
    if vendor in {"local", "heuristic", "none", "fake", "ollama", "lmstudio", "vllm", "openai-compatible",
                  "claude-plan", "chatgpt-plan"}:  # plans: the official program holds the sign-in
        return None
    if vendor == "structured":
        return _key_vendor(rest)
    if vendor in {"jev", "typesafe"} and rest.startswith("openrouter:"):
        return "openrouter"
    return {
        "openai-decisions": "openai", "decisions": "openai", "jev": "typesafe",
        "claude": "anthropic", "google": "gemini", "gemini-live": "gemini", "gemini-computer-use": "gemini",
        "openai-realtime": "openai", "realtime": "openai",
    }.get(vendor, vendor)


def _vendor_has_key(cfg: Config, spec: str) -> bool:
    key_vendor = _key_vendor(spec)
    return key_vendor is None or cfg.api_key(key_vendor) is not None


# ---------------------------------------------------------------------- doctor
def _win_checks() -> list[tuple[str, str, str]]:
    import ctypes

    rows = [("Platform", "Windows", "input: SendInput, capture: mss, interrupt: low-level hooks")]
    try:
        admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        admin = False
    rows.append(("Elevation", "admin" if admin else "standard",
                 "" if admin else "apps run as administrator ignore our input; run skyhand as admin to control them"))
    try:
        import sounddevice  # noqa: F401

        rows.append(("Microphone", "ok", "--voice"))
    except Exception:
        rows.append(("Microphone", "not installed", "pip install 'skyhand[voice]' for --voice"))
    return rows


def _perm_checks() -> list[tuple[str, str, str]]:
    from .osinfo import IS_WINDOWS

    if IS_WINDOWS:
        return _win_checks()
    rows = []
    try:
        import Quartz as Q

        rows.append(("Screen Recording", "ok" if Q.CGPreflightScreenCaptureAccess() else "MISSING", "capture"))
        rows.append(("Input Monitoring", "ok" if Q.CGPreflightListenEventAccess() else "MISSING", "user-input interrupt, Esc x2"))
        rows.append(("Post events", "ok" if Q.CGPreflightPostEventAccess() else "MISSING", "--live injection"))
    except Exception as exc:
        rows.append(("Quartz", f"ERROR {exc}", ""))
    from .act.ax import is_trusted

    rows.append(("Accessibility", "ok" if is_trusted() else "MISSING", "AX inspect, --live injection"))
    try:
        import AVFoundation as AV

        status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio)
        names = {0: "not asked yet", 1: "restricted", 2: "DENIED", 3: "ok"}
        rows.append(("Microphone", names.get(int(status), str(status)), "--voice"))
    except Exception as exc:
        rows.append(("Microphone", f"unknown ({type(exc).__name__})", "--voice"))
    return rows


async def _ping(spec: str, cfg: Config) -> str:
    from .providers import get_provider
    from .providers.base import Message

    try:
        p = get_provider(spec, cfg)
        t0 = time.perf_counter()
        first = None
        text = ""
        async for chunk in p.stream([Message("user", "Reply with the single word: ok")], max_tokens=20):
            if first is None:
                first = (time.perf_counter() - t0) * 1000
            text += chunk
        total = (time.perf_counter() - t0) * 1000
        return f"ok  first token {first or 0:.0f} ms, total {total:.0f} ms, reply {text.strip()[:20]!r}"
    except Exception as exc:
        return f"FAIL {type(exc).__name__}: {str(exc)[:160]}"


def _is_loopback(url: str) -> bool:
    import ipaddress
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").strip().lower()
    if host in {"localhost", "::1"} or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _local_server_status(r, url: str) -> str:
    if r.status_code != 200:
        return f"HTTP {r.status_code} ({url})"
    try:
        payload = r.json()
    except Exception:
        return f"unexpected response ({url})"
    if not isinstance(payload, dict) or "data" not in payload:
        return f"unexpected response ({url})"
    data = payload["data"]
    if data is None:
        return f"reachable at {url} (0 models)"
    if not isinstance(data, list):
        return f"unexpected response ({url})"
    return f"reachable at {url} ({len(data)} models)"


async def _local_servers(cfg: Config, transport=None) -> list[tuple[str, str]]:
    import httpx

    out = []
    # Loopback servers skip HTTP(S)_PROXY: a proxy cannot reach this Mac's localhost.
    async with (
        httpx.AsyncClient(timeout=0.5, trust_env=False, transport=transport) as local_c,
        httpx.AsyncClient(timeout=0.5, transport=transport) as remote_c,
    ):
        for vendor in ("ollama", "lmstudio", "vllm"):
            url = cfg.base_url(vendor)
            c = local_c if _is_loopback(url) else remote_c
            try:
                r = await c.get(f"{url}/models")
                out.append((vendor, _local_server_status(r, url)))
            except Exception:
                out.append((vendor, f"not running ({url})"))
    return out


KEY_ENV_FOR = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY",
               "openrouter": "OPENROUTER_API_KEY"}

# Skyhand.app: provider names in Settings -> brain vendor. Keys live in the
# login Keychain (service ai.skyhand.app, account = env var name) and reach
# only the brain the app starts, as that process's environment.
APP_ID = "ai.skyhand.app"
APP_PROVIDERS = {"openrouter": "openrouter", "openai": "openai", "anthropic": "anthropic", "gemini": "gemini",
                 "local": "ollama", "demo": "fake"}
# Set by Skyhand.app on the brain it starts: the key env var names it supplied
# from the Keychain (names only, never values). Present = the app started us.
APP_KEYS_ENV = "SKYHAND_APP_KEYS"


def app_keychain_service() -> str:
    return os.environ.get("SKYHAND_KEYCHAIN_SERVICE") or APP_ID


def _run_quiet(argv: list[str]):
    import subprocess

    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None


def app_selection(run=_run_quiet) -> tuple[str | None, bool | None]:
    """(provider picked in Skyhand.app, is its key saved in the Keychain).

    Reads the app's settings and asks the Keychain whether an item exists
    (`security find-generic-password` without -g/-w: attributes only, the key
    is never read or printed, and there is no prompt)."""
    r = run(["/usr/bin/defaults", "read", APP_ID, "provider"])
    if r is None or r.returncode != 0 or not r.stdout.strip():
        return None, None
    name = r.stdout.strip()
    account = KEY_ENV_FOR.get(APP_PROVIDERS.get(name.lower(), ""))
    if account is None:
        return name, None
    k = run(["/usr/bin/security", "find-generic-password", "-s", app_keychain_service(), "-a", account])
    return name, (None if k is None else k.returncode == 0)


def selected_key_report(cfg: Config, app_provider: str | None, app_key_saved: bool | None) -> list[str]:
    """Plain words: the selected model, and whether its key is available. Never a key value."""
    lines = []
    key_vendor = _key_vendor(cfg.provider)
    if key_vendor is None:
        lines.append(f"Selected model: {cfg.provider} (needs no key)")
    else:
        env = " or ".join(cfg.key_envs.get(key_vendor, [])) or f"a {key_vendor} key"
        src = cfg.api_key_source(key_vendor)
        lines.append(f"Selected model: {cfg.provider}. Its key {env} is "
                     + (f"available here (from ${src})." if src else "NOT set in this terminal."))
    if app_provider:
        account = KEY_ENV_FOR.get(APP_PROVIDERS.get(app_provider.lower(), ""))
        if account is None:
            lines.append(f"Skyhand.app uses {app_provider}, which needs no key.")
        elif app_key_saved:
            lines.append(f"Skyhand.app uses {app_provider}. Its key {account} is saved in the Keychain and goes "
                         "only to the brain the app starts. A brain you start here reads this terminal instead.")
        elif app_key_saved is False:
            lines.append(f"Skyhand.app uses {app_provider}, but no {account} is saved in the app yet. "
                         "Paste it in Skyhand > Settings > Models.")
        else:
            lines.append(f"Skyhand.app uses {app_provider}; could not check the Keychain for {account}.")
    return lines
PERM_PANES = {
    "Screen Recording": ("Privacy_ScreenCapture", "Screen & System Audio Recording",
                         "Skyhand cannot see the screen, so the model gets no frames."),
    "Accessibility": ("Privacy_Accessibility", "Accessibility",
                      "Skyhand cannot press buttons or type in live mode."),
    "Input Monitoring": ("Privacy_ListenEvent", "Input Monitoring",
                         "Esc twice (the stop key) and stop-on-touch do not work."),
    "Post events": ("Privacy_Accessibility", "Accessibility",
                    "live mode cannot post clicks or keys."),
}


def _host_app() -> str:
    """Plain name of the app that owns this terminal's permissions."""
    term = os.environ.get("TERM_PROGRAM", "")
    return {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm", "vscode": "Visual Studio Code (or Cursor)",
            "WezTerm": "WezTerm", "ghostty": "Ghostty", "WarpTerminal": "Warp"}.get(term, term or "your terminal app")


def doctor_fixes(perms: list[tuple[str, str, str]], key_vendors: set[str], local_up: set[str], cfg: Config,
                 host_app: str = "your terminal app") -> list[str]:
    """Plain-word fixes for what `doctor` found. Empty list = nothing to fix."""
    fixes: list[str] = []
    for name, status, _why in perms:
        if name == "Microphone":
            if status == "DENIED":
                fixes.append(f"Microphone is blocked for {host_app}. Only needed for --voice. Turn it on in "
                             "System Settings > Privacy & Security > Microphone, then restart the app.")
            continue
        if status == "ok" or name not in PERM_PANES:
            continue
        pane, label, effect = PERM_PANES[name]
        fixes.append(f"{name} is off, so {effect} Open System Settings > Privacy & Security > {label}, turn on "
                     f"{host_app}, then quit and reopen it. Shortcut: "
                     f"open 'x-apple.systempreferences:com.apple.preference.security?{pane}'")
    vendor, _ = split_spec(cfg.provider)
    usable = bool(key_vendors) or bool(local_up)
    if not usable:
        fixes.append("No model is reachable: no API key in the environment and no local server running. Pick one: "
                     "export OPENROUTER_API_KEY=... (one key, many models), or start Ollama (ollama serve). "
                     "Using the app instead? Paste the key in Skyhand.app > Settings > Models; the app hands it "
                     "only to the brain it starts, not to this terminal. To try it with no model at all: "
                     "skyhand run --provider fake:demo --text hi")
    elif not _vendor_has_key(cfg, cfg.provider):
        env = KEY_ENV_FOR.get(vendor, f"the {vendor} key")
        alt = next((DEFAULT_PING_MODELS[v] for v in DEFAULT_PING_MODELS if v in key_vendors), None)
        hint = f", or use a model you have a key for: --provider {alt}" if alt else ""
        fixes.append(f"The configured model {cfg.provider} needs {env}, which is not set. "
                     f"Export {env}=...{hint}.")
    return fixes


def doctor_notes(cfg: Config) -> list[str]:
    """Things that work but could be better. Not problems."""
    notes = []
    if not _vendor_has_key(cfg, cfg.decider):
        notes.append(f"The safety checker {cfg.decider} has no key, so Skyhand uses the offline 'local' checker. "
                     "That works; set OPENAI_API_KEY for a smarter one.")
    return notes


def pointer_check(cfg: Config, probe=None) -> tuple[str, str | None]:
    """(status line, fix or None) for the pointer lane. Sends no frames."""
    if not cfg.pointer or cfg.pointer.strip().lower() in ("off", "none"):
        return "off (optional: SKYHAND_POINTER=dexter and SKYHAND_DEXTER_URL=ws://host:port/ws)", None
    from .point import PointerError, pointer_url
    from .point.dexter import cleartext_remote
    from .point.dexter import probe as dexter_probe

    try:
        url = pointer_url(cfg.pointer, cfg)
    except PointerError as exc:
        return f"MISCONFIGURED: {exc}", f"The pointer lane is on but {exc}."
    try:
        status = asyncio.run((probe or dexter_probe)(url, cfg.api_key("dexter")))
    except PointerError as exc:
        return f"NOT REACHABLE: {exc}", (
            f"The pointer lane is on but no dexter-server answers at {url}. Start one (on a Mac: "
            "dexter-server serve --host 127.0.0.1 --port 8770 --device mlx), fix SKYHAND_DEXTER_URL, "
            "or unset SKYHAND_POINTER.")
    line = f"{url} ok, {status}"
    if cleartext_remote(url):
        line += " (WARNING: ws:// to another host sends app frames unencrypted; use wss:// or an SSH tunnel)"
    return line + ". Frames flow only from a client with a target app.", None


def _port_open(host: str, port: int) -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def cmd_doctor(args) -> int:
    cfg = _config_from_args(args)
    print(f"skyhand {__version__} doctor\n")
    print("Permissions (granted to the app that runs this terminal):")
    perms = _perm_checks()
    for name, status, why in perms:
        print(f"  {name:<17} {status:<14} {why}")
    try:
        from .capture.displays import cursor_position, list_displays

        print("\nDisplays:")
        for d in list_displays():
            main = " main" if d.is_main else ""
            print(f"  id {d.display_id}{main}: origin ({d.x:.0f},{d.y:.0f}) {d.width_pt:.0f}x{d.height_pt:.0f} pt @{d.scale:g}x")
        cx, cy = cursor_position()
        print(f"  cursor at ({cx:.0f},{cy:.0f})")
    except Exception as exc:
        print(f"\nDisplays: error {exc}")
    print("\nProvider keys (env var names only, values never printed):")
    for vendor in ("openai", "anthropic", "gemini", "openrouter", "openai-compatible", "typesafe", "deepgram"):
        src = cfg.api_key_source(vendor)
        status = f"found in ${src}" if src else "missing (" + " | ".join(cfg.key_envs.get(vendor, [])) + ")"
        print(f"  {vendor:<18} {status}")
    print("\nLocal OpenAI-compatible servers:")
    local = asyncio.run(_local_servers(cfg))
    for vendor, status in local:
        print(f"  {vendor:<18} {status}")
    print(f"\nConfigured: provider={cfg.provider} decider={cfg.decider} stt={cfg.stt}")
    for line in selected_key_report(cfg, *app_selection()):
        print(line)
    brain_up = _port_open("127.0.0.1", 8765)
    print("Brain on 127.0.0.1:8765: " + ("running" if brain_up else
          "not running (Skyhand.app starts one by itself; by hand: skyhand serve)"))
    if args.ping:
        print("\nPing (tiny text request, a fraction of a cent each):")
        specs = args.ping_spec or [s for v, s in DEFAULT_PING_MODELS.items() if cfg.api_key(v)]
        for spec in specs:
            print(f"  {spec:<40} {asyncio.run(_ping(spec, cfg))}")
    point_line, point_fix = pointer_check(cfg)
    print(f"Pointer lane: {point_line}")
    keys = {v for v in KEY_ENV_FOR if cfg.api_key(v)}
    up = {v for v, s in local if s.startswith("reachable")}
    fixes = doctor_fixes(perms, keys, up, cfg, _host_app())
    if point_fix:
        fixes.append(point_fix)
    for note in doctor_notes(cfg):
        print(f"\nNote: {note}")
    if not fixes:
        print("\nAll good. Try a safe dry run: skyhand run --text \"open the Downloads folder\"")
    else:
        print(f"\nTo fix ({len(fixes)}):")
        for i, fix in enumerate(fixes, 1):
            print(f"  {i}. {fix}")
    return 0


# ------------------------------------------------------------------------- run
async def _run_async(args, cfg: Config) -> int:
    from .act.executor import Executor
    from .act.backends import input_monitor, live_backend
    from .act.quartz import DryRunBackend
    from .brain import Brain, BrainConfig, Printer, timing_table
    from .capture.backends import make_backend
    from .capture.capturer import Capturer
    from .capture.displays import cursor_position, pick_display
    from .capture.gate import ChangeGate
    from .capture.ring import FrameRing
    from .clock import SessionClock
    from .decide import get_decider
    from .providers import get_provider
    from .providers._http import aclose_all
    from .safety import KillSwitch, SafetyGate, terminal_confirm
    from .tasks import TaskStore
    from .telemetry import Telemetry

    live = bool(args.live)
    clock = SessionClock()
    out = Printer(clock)
    tele = Telemetry(cfg.runs_dir, clock)
    out(f"skyhand {__version__} | mode={'LIVE' if live else 'dry-run (nothing is injected)'} | session {tele.session_id}")

    provider = get_provider(cfg.provider, cfg)
    decider_spec = cfg.decider
    if not _vendor_has_key(cfg, decider_spec):
        out(f"decider {decider_spec}: key missing, using offline 'local' decider")
        decider_spec = "local"
    decider = get_decider(decider_spec, cfg)
    out(f"provider={provider.name} decider={getattr(decider, 'name', decider_spec)}")
    tele.event("session", version=__version__, live=live, provider=provider.name, decider=decider_spec,
               config={k: v for k, v in cfg.public_dict().items() if k not in {"key_envs", "base_urls"}})

    browser = bool(getattr(args, "browser", False))
    tab = browser_proc = elements = None
    try:
        if browser:
            from .browser.chrome import attach_or_launch
            from .browser.lane import BrowserCapture, viewport_display
            from .browser.session import BrowserTab
            from .elements import ElementStore

            ws_url, browser_proc = attach_or_launch(args.browser_port, url=args.url or "about:blank",
                                                    headless=args.headless)
            tab = BrowserTab(ws_url)
            if args.url and browser_proc is None:
                tab.navigate(args.url)
            tab.screenshot(cfg.max_edge)  # learn the viewport
            display = viewport_display(tab)
            elements = ElementStore()
            backend = BrowserCapture(tab, elements, asyncio.get_running_loop())
            out(f"browser: {'started' if browser_proc else 'attached to'} the browser on 127.0.0.1:{args.browser_port}, "
                f"tab {tab.url()[:80] or 'about:blank'}")
        else:
            display = pick_display(cfg.display)
            backend = make_backend(args.capture_backend, cfg.exclude_bundle_ids)
    except Exception as exc:
        out(f"capture unavailable: {exc}")
        if tab:
            tab.close()
        tele.close()
        return 2
    ring = FrameRing(cfg.ring_size)
    capturer = Capturer(
        backend, display, clock, ring, fps=cfg.fps, max_edge=cfg.max_edge, jpeg_quality=cfg.jpeg_quality,
        gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s),
        on_frame=backend.on_frame if browser else None,
    )
    if browser:
        backend.capturer = capturer
    out(f"capture: {backend.name} display {display.display_id} {display.width_pt:.0f}x{display.height_pt:.0f} pt "
        f"@{display.scale:g}x, <= {cfg.max_edge} px, {cfg.fps:g} fps max, change-gated")
    capturer.start()

    killswitch = KillSwitch()
    if browser:
        from .browser.lane import BrowserExecutor, CDPInput

        executor = BrowserExecutor(tab, CDPInput(tab) if live else DryRunBackend(), clock, killswitch, live=live)
    else:
        exec_backend = live_backend() if live else DryRunBackend()
        executor = Executor(exec_backend, clock, killswitch, live=live)
    gate = SafetyGate(decider, threshold=cfg.risk_threshold, timeout_s=cfg.risk_timeout_s, mode=cfg.risk_check,
                      confirm=terminal_confirm, live=live)
    tasks = TaskStore(Path(cfg.data_dir) / "tasks.sqlite", session=tele.session_id, fresh=True)
    from .act.ax import element_chain

    brain = Brain(
        provider=provider, decider=decider, ring=ring, executor=executor, gate=gate, clock=clock,
        telemetry=tele, tasks=tasks, killswitch=killswitch, printer=out,
        cursor=None if browser else cursor_position, ax_chain=None if browser else element_chain,
        elements=elements,
        config=BrainConfig(max_turns=cfg.max_turns, done_threshold=cfg.done_threshold, max_seconds=cfg.max_seconds, max_tokens=cfg.max_tokens,
                           frames_per_turn=cfg.frames_per_turn, app_response_timeout_s=cfg.app_response_timeout_s,
                           coordinate_space=cfg.coordinate_space, browser=browser,
                           dry_run=not live, show_events=not args.quiet),
    )
    if browser:  # tab switches and where goto landed reach the planner next turn
        executor.on_note = lambda note: brain.feedback.append(note)

    monitor = None
    if not args.no_tap:
        # Browser mode never touches your mouse or keyboard, so using them does
        # not pause it (like Background mode); Esc twice still stops it.
        pause_on_touch = live and not browser
        monitor = input_monitor(
            killswitch,
            on_user_input=(lambda kind: brain.interrupt(f"user {kind}")) if pause_on_touch else None,
            on_kill=lambda: out("KILL SWITCH: Esc x2, stopping"),
        ).start()
        if not browser:
            brain.user_idle = monitor.idle_for
        if monitor.error:
            out(f"warning: {monitor.error}; Esc x2 and user-input interruption are OFF")
            if live and not browser:  # browser mode never touches your input; Ctrl+C still stops it
                out("refusing --live without the input tap (macOS: needs Input Monitoring). Use --no-tap to override.")
                capturer.stop()
                return 2
        else:
            out("input tap on: Esc twice within 1 s stops everything" + ("; your input pauses the agent" if live else ""))

    task_text = args.text
    voice_task = None
    try:
        if args.voice or args.voice_file:
            try:
                task_text = await _voice_start(args, cfg, decider, brain, out)
            except Exception as exc:
                out(f"voice input unavailable: {exc}")
                return 2
            if task_text is None:
                out("no utterance addressed to the agent; nothing to do")
                return 1
            voice_task = brain._voice_task  # type: ignore[attr-defined]
        if not task_text:
            out("nothing to do: pass --text or --voice/--voice-file")
            return 2
        out(f"task: {task_text}")
        result = await brain.run(task_text)
    except KeyboardInterrupt:
        killswitch.trigger("Ctrl+C")
        raise
    finally:
        executor.release_all()
        capturer.stop()
        if monitor:
            monitor.stop()
        if tab:
            tab.close()
        if browser_proc and args.headless:
            browser_proc.terminate()  # a visible browser stays open: your tabs and sign-ins stay put
        if voice_task:
            voice_task.cancel()
        await aclose_all()

    if result.status == "unverified":
        out(f"result: unverified after {result.turns} turn(s), {result.commands} command(s); "
            f"model claimed: {result.summary}")
        out(f"  why: {result.error}")
    else:
        out(f"result: {result.status} after {result.turns} turn(s), {result.commands} command(s)"
            + (f": {result.summary}" if result.summary else "") + (f" [{result.error}]" if result.error else ""))
    print("\nPer-action clocks (ms): obs=observation net=transport inf=inference line=writing the line "
          "disp=dispatch app=app response fb=feedback")
    print(timing_table(result.timings))
    cs = capturer.stats
    print(f"\ncapture: {cs['grabs']} grabs, {cs['kept']} kept by change gate, last grab {cs['grab_ms']} ms, "
          f"encode {cs['encode_ms']} ms" + (f", errors {cs['errors']} ({capturer.last_error})" if cs["errors"] else ""))
    print(f"log: {tele.path}")
    tele.close()
    tasks.close()
    ok = {"done", "max_turns"} | ({"unverified"} if not live else set())  # dry-run cannot verify
    return 0 if result.status in ok else 1


async def _voice_start(args, cfg: Config, decider, brain, out):
    """Start the voice pipeline; return the first utterance addressed to us
    (possibly a partial, before the user finished speaking)."""
    from .audio import VoicePipeline, make_stt, mic_chunks, wav_chunks

    stt = make_stt(cfg.stt, cfg)
    first: asyncio.Future = asyncio.get_running_loop().create_future()

    def on_intent(text: str) -> None:
        out(f"voice intent: {text!r}")
        brain.task_from_partial = True
        if not first.done():
            first.set_result(text)

    def on_final(text: str) -> None:
        out(f"voice final: {text!r}")
        brain.add_utterance(text)

    pipe = VoicePipeline(stt, decider, partial_every_s=cfg.partial_every_s, on_intent=on_intent, on_final=on_final)
    source = wav_chunks(args.voice_file, realtime=True) if args.voice_file else mic_chunks()
    out(f"voice: {'file ' + args.voice_file if args.voice_file else 'microphone'} -> VAD -> {stt.name}")

    async def run_pipe() -> None:
        try:
            async with aclosing(source):
                await pipe.run(source)
        except asyncio.CancelledError:
            first.cancel()
            raise
        except Exception as exc:
            if not first.done():
                first.set_exception(exc)
            elif not first.cancelled():
                out(f"voice input stopped: {exc}")
        else:
            if not first.done():
                first.set_result(None)

    worker = asyncio.create_task(run_pipe())
    brain._voice_task = worker  # type: ignore[attr-defined]
    try:
        return await first
    except asyncio.CancelledError:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        raise


def cmd_run(args) -> int:
    cfg = _config_from_args(args)
    if args.live:
        if split_spec(cfg.provider)[0] == "fake":
            print(f"refusing --live: {cfg.provider} is a scripted model that does not look at the screen, "
                  "so it runs in dry-run only. Pick a real model for --live.")
            return 2
        cfg.dry_run = False
        if not args.yes_live:
            if getattr(args, "browser", False):
                print("LIVE browser mode clicks and types in the controlled browser tab "
                      "(your own mouse and keyboard stay free). Esc twice stops it.")
            else:
                print("LIVE mode moves your mouse and types on this computer. Esc twice stops it.")
            try:
                answer = input("Type 'live' to continue: ")
            except EOFError:
                print("aborted: no terminal to type the confirmation in; use --yes-live to skip it")
                return 2
            if answer.strip() != "live":
                print("aborted")
                return 2
    try:
        return asyncio.run(_run_async(args, cfg))
    except KeyboardInterrupt:
        print("\nstopped (Ctrl+C); held keys released")
        return 130


# ---------------------------------------------------------------------- replay
def cmd_replay(args) -> int:
    from .brain import timing_table
    from .clock import ActionTiming
    from .telemetry import RunRecordError, iter_run

    path = Path(args.run)
    if path.is_dir():
        latest = max(
            (entry for entry in path.glob("*.jsonl") if entry.is_file()),
            key=lambda entry: (entry.stat().st_mtime_ns, entry.name),
            default=None,
        )
        if latest is None:
            print(f"no runs in {path}")
            return 1
        path = latest
    events = []
    incomplete = False
    try:
        for event in iter_run(path):
            events.append(event)
    except RunRecordError as exc:
        if not exc.unterminated or not events:
            print(f"cannot replay {path}: {exc}", file=sys.stderr)
            return 1
        incomplete = True
        print(
            f"warning: {path}: {exc} at the end of the log; showing complete records only",
            file=sys.stderr,
        )
    except OSError as exc:
        print(f"cannot replay {path}: {exc.strerror}", file=sys.stderr)
        return 1
    timings = []
    print(f"replay {path}")
    for ev in events:
        kind = ev["type"]
        if kind == "session":
            print(f"session: provider={ev.get('provider')} decider={ev.get('decider')} live={ev.get('live')}")
        elif kind == "turn":
            print(f"[{ev['t']:7.3f}] turn {ev['turn']} frame #{ev['frame_seq']}")
        elif kind == "turn_done":
            for line in (ev.get("text") or "").splitlines():
                if line.strip():
                    print(f"           | {line}")
        elif kind == "timing":
            fields = {k: ev.get(k) for k in ActionTiming.__dataclass_fields__}
            timings.append(ActionTiming(**fields))
        elif kind == "run_done":
            print(f"[{ev['t']:7.3f}] {ev['status']}: {ev.get('summary', '')}")
    if timings:
        print()
        print(timing_table(timings))
    return 1 if incomplete else 0


# ----------------------------------------------------------------------- bench
def cmd_bench(args) -> int:
    if args.target == "live":
        from .bench_live import bench_live

        cfg = _config_from_args(args)
        try:
            return asyncio.run(bench_live(args, cfg))
        except KeyboardInterrupt:
            return 130
    from .capture.backends import make_backend
    from .capture.displays import pick_display
    from .capture.gate import encode_jpeg

    cfg = _config_from_args(args)
    display = pick_display(cfg.display)
    backend = make_backend(args.capture_backend, cfg.exclude_bundle_ids)
    grabs, encs, sizes = [], [], []
    for _ in range(args.n):
        t0 = time.perf_counter()
        img = backend.grab(display, cfg.max_edge)
        t1 = time.perf_counter()
        jpeg = encode_jpeg(img, cfg.jpeg_quality)
        t2 = time.perf_counter()
        grabs.append((t1 - t0) * 1000)
        encs.append((t2 - t1) * 1000)
        sizes.append(len(jpeg))
    med = lambda xs: sorted(xs)[len(xs) // 2]  # noqa: E731
    print(f"capture {backend.name}: {img.width}x{img.height}, grab median {med(grabs):.1f} ms, "
          f"jpeg q{cfg.jpeg_quality} median {med(encs):.1f} ms, {med(sizes) // 1024} KB")
    if args.provider:
        for _ in range(args.provider_n):
            print(f"{args.provider}: {asyncio.run(_ping(args.provider, cfg))}")
    return 0


# ------------------------------------------------------------------------ main
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="skyhand", description="Voice-and-screen computer-use agent for macOS and Windows")
    p.add_argument("--version", action="version", version=f"skyhand {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--config", help="TOML config path")
        sp.add_argument("--key-env", action="append", metavar="VENDOR=ENV",
                        help="read VENDOR's key from env var ENV (e.g. anthropic=MY_CLAUDE_KEY)")
        sp.add_argument("--display", type=int, help="0 = display under cursor (default), N = Nth display")
        sp.add_argument("--exclude-app", action="append", metavar="BUNDLE_ID", help="hide an app from capture")
        sp.add_argument("--capture-backend", default="auto", choices=["auto", "sck", "mss"])

    r = sub.add_parser("run", help="run the agent loop")
    common(r)
    r.add_argument("--provider", help="vendor:model, e.g. openrouter:google/gemini-3.1-flash-lite")
    r.add_argument("--decider", help="local | openai:gpt-6-luna | structured:<provider> | jev")
    r.add_argument("--text", help="task text")
    r.add_argument("--voice", action="store_true", help="listen on the microphone")
    r.add_argument("--voice-file", help="use a 16-bit WAV file as the microphone")
    r.add_argument("--stt", help="speech-to-text spec, e.g. openai:gpt-4o-mini-transcribe")
    mode = r.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True, help="print commands, inject nothing (default)")
    mode.add_argument("--live", action="store_true", help="inject real input (or act in the browser with --browser)")
    r.add_argument("--yes-live", action="store_true", help="skip the interactive live-mode confirmation")
    r.add_argument("--max-turns", type=int)
    r.add_argument("--fps", type=float)
    r.add_argument("--runs-dir")
    r.add_argument("--no-tap", action="store_true", help="do not install the listen-only input tap")
    br = r.add_argument_group("browser mode (Chrome, Edge, Brave or Chromium over DevTools)")
    br.add_argument("--browser", action="store_true",
                    help="drive a browser tab instead of the whole screen: faster, and your mouse stays free")
    br.add_argument("--browser-port", type=int, default=9222, help="DevTools port to attach to or start on (9222)")
    br.add_argument("--url", help="page to open first")
    br.add_argument("--headless", action="store_true", help="start the browser without a window")
    r.add_argument("--quiet", action="store_true", help="hide mapped OS events")
    r.set_defaults(func=cmd_run)

    d = sub.add_parser("doctor", help="check permissions, keys and providers")
    common(d)
    d.add_argument("--ping", action="store_true", help="send a tiny request to each provider with a key")
    d.add_argument("--ping-spec", action="append", help="provider spec to ping (repeatable)")
    d.set_defaults(func=cmd_doctor)

    rp = sub.add_parser("replay", help="print a recorded run (JSONL) with its timing table")
    rp.add_argument("run", nargs="?", default="runs", help="run file or runs/ directory (latest)")
    rp.set_defaults(func=cmd_replay)

    b = sub.add_parser("bench", help="measure capture and provider latency, or Live mode vs the planner (bench live)")
    common(b)
    b.add_argument("target", nargs="?", default="capture", choices=["capture", "live"])
    b.add_argument("-n", type=int, default=10)
    b.add_argument("--provider", help="also ping this provider")
    b.add_argument("--provider-n", type=int, default=3)
    lb = b.add_argument_group("bench live (FixtureApp, background mode, scripted WAV request)")
    lb.add_argument("--runs", type=int, default=10)
    lb.add_argument("--modes", default="live,planner", help="comma list: live, planner")
    lb.add_argument("--live-provider", default="gemini-live:gemini-3.8-live")
    lb.add_argument("--planner", default="gemini-computer-use:gemini-3.5-flash-lite", help="provider for the planner loop")
    lb.add_argument("--decider", help="decider for the safety gate and check (default from config)")
    lb.add_argument("--stt", help="speech-to-text for the planner path")
    lb.add_argument("--skyhand", help="path to the native client (default app/build/skyhand-client)")
    lb.add_argument("--fixture", help="path to FixtureApp.app (default app/build/FixtureApp.app)")
    lb.add_argument("--wav", help="request WAV (16-bit mono); default: generated with `say`")
    lb.add_argument("--timeout", type=float, default=40.0, help="seconds per run")
    lb.add_argument("--pause", type=float, default=2.0, help="seconds between runs")
    lb.add_argument("--out-dir", help="logs and results.json (default: a temp dir)")
    lb.add_argument("--json", help="also copy results.json here")
    b.set_defaults(func=cmd_bench)
    serve = sub.add_parser("serve", help="listen for v1 app sessions")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    for key in ("provider", "decider", "stt", "config"):
        serve.add_argument("--" + key)
    serve.add_argument("--runs-dir", help="write a JSONL timing log per app session here (local only)")
    serve.add_argument("--pointer", help="pointer lane for `point` lines: dexter or dexter:ws://host:port/ws")
    serve.set_defaults(func=cmd_serve)
    mcp = sub.add_parser("mcp", help="expose local brain tools over stdio or HTTP")
    mcp.add_argument("--http", metavar="127.0.0.1:8766")
    mcp.set_defaults(func=cmd_mcp)
    app = sub.add_parser("app", help="the Skyhand app: tray icon, Ctrl+Shift+Space, progress card (Windows)")
    app.add_argument("--port", type=int, default=8765)
    app.add_argument("--background", action="store_true", help="start in the tray without opening the window")
    app.set_defaults(func=cmd_app)
    st = sub.add_parser("setup", help="install Skyhand for this user: browser extension link, Start menu, start-up")
    st.add_argument("--extension-id", action="append", default=[], help="also allow this extension id (repeatable)")
    st.add_argument("--start-at-login", action=argparse.BooleanOptionalAction, default=None)
    st.add_argument("--remove", action="store_true", help="undo everything setup did")
    st.set_defaults(func=cmd_setup)
    co = sub.add_parser("connect", help="connect a model: sign in, paste a key, or use one on this computer")
    co.add_argument("choice", nargs="?", help="openrouter | openai | anthropic | gemini | ollama | lmstudio | "
                                              "openai-compatible | fake")
    co.add_argument("--model")
    co.add_argument("--base-url")
    co.add_argument("--key-stdin", action="store_true", help="read the key from stdin (for scripts)")
    co.add_argument("--forget", action="store_true", help="remove the saved key")
    co.add_argument("--status", action="store_true", help="show what is connected")
    co.set_defaults(func=cmd_connect)
    pl = sub.add_parser("plan", help="use the Claude or ChatGPT plan you already have (through the official app)")
    pl.add_argument("action", choices=["status", "connect"])
    pl.add_argument("plan", nargs="?", choices=["claude-plan", "chatgpt-plan"])
    pl.add_argument("--json", action="store_true", help="one JSON object per line (for the Mac app)")
    pl.set_defaults(func=cmd_plan)
    return p


def serve_notes(cfg: Config) -> list[str]:
    """Adjust cfg for an unattended brain and say what changed, in plain words."""
    notes = []
    if not _vendor_has_key(cfg, cfg.decider):
        notes.append(f"safety checker {cfg.decider} has no key, using the offline 'local' checker")
        cfg.decider = "local"
    from_app = os.environ.get(APP_KEYS_ENV)
    key_vendor = _key_vendor(cfg.provider)
    if not _vendor_has_key(cfg, cfg.provider):
        env = KEY_ENV_FOR.get(key_vendor or "", f"a {key_vendor} key")
        if from_app is not None:
            notes.append(f"model {cfg.provider} needs {env}, which is not saved in Skyhand.app: tasks will fail "
                         "until you paste it in Settings > Models or pick another model")
        else:
            notes.append(f"model {cfg.provider} needs {env}, which is not set: tasks will fail until you export "
                         f"{env}=... before starting this brain, or pick another model. Keys saved in "
                         "Skyhand.app reach only the brain the app starts")
    elif key_vendor is not None:
        src = cfg.api_key_source(key_vendor)
        supplied = set(filter(None, (from_app or "").split(",")))
        where = "from Skyhand.app (Keychain)" if src in supplied else "from this environment"
        notes.append(f"model {cfg.provider} uses {src}, {where}")
    return notes


def exit_with_app(stdin=None) -> None:
    """Skyhand.app keeps our stdin open; when the app goes away (even a crash
    or force quit) stdin closes and the brain it started exits with it, so a
    stale brain with old keys never outlives the app."""
    import signal
    import threading

    stream = stdin or sys.stdin.buffer

    def watch():
        try:
            while stream.read(4096):
                pass
        except (OSError, ValueError):
            pass
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=watch, name="exit-with-app", daemon=True).start()


def cmd_serve(args):
    from .server import serve

    cfg = _config_from_args(args)
    if getattr(args, "runs_dir", None):
        cfg.log_sessions = True
    for note in serve_notes(cfg):
        print(f"note: {note}", flush=True)
    if os.environ.get("SKYHAND_EXIT_WITH_APP") == "1":
        exit_with_app()
    from .frozen import FROZEN

    if FROZEN and not os.environ.get("SKYHAND_NO_BROWSER_LINK"):  # the installed Mac app links the extension itself
        try:
            from .server import nativehost

            nativehost.install()
        except Exception as exc:
            print(f"note: browser link not registered ({exc})", flush=True)
    if cfg.pointer and cfg.pointer.strip().lower() not in ("off", "none"):
        from .point import PointerError, pointer_url

        try:
            print(f"pointer lane: {cfg.pointer} at {pointer_url(cfg.pointer, cfg)} "
                  "(used only by clients with a target app)", flush=True)
        except PointerError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    print(f"brain listening on ws://{args.host}:{args.port}/v1/session "
          f"(provider={cfg.provider} decider={cfg.decider})", flush=True)
    from .server.extension import pairing_token

    print(f"browser extension pairing code: {pairing_token()}  (paste it once in Skyhand > Settings)", flush=True)
    try:
        asyncio.run(serve(args.host, args.port, cfg))
    except OSError as exc:
        if exc.errno in (48, 98, 10048):  # EADDRINUSE on macOS, Linux, Windows
            check = f"netstat -ano | findstr :{args.port}" if sys.platform == "win32" else f"lsof -i :{args.port}"
            print(f"error: port {args.port} is already in use. Another brain may be running "
                  f"(check with: {check}), or pass --port.", file=sys.stderr)
            return 2
        raise
    except KeyboardInterrupt:
        return 0


def cmd_mcp(args):
    from .mcp import run
    run(args.http)


def cmd_app(args) -> int:
    if sys.platform == "win32":
        from .desktop.win_shell import main as app_main

        return app_main(["--port", str(args.port)] + (["--background"] if args.background else []))
    if sys.platform == "darwin":
        print("On a Mac, use Skyhand.app (make app). Opening the web app instead.")
    import asyncio
    import webbrowser

    from .desktop import DesktopApp
    from .server import serve

    cfg = load_config()

    async def main():
        app = DesktopApp(cfg)

        def ready(hub):
            app.port = hub.port
            print(f"Skyhand is running: {app.url()}")
            if not args.background:
                webbrowser.open(app.url())

        await serve("127.0.0.1", args.port, cfg, app=app, ready=ready)

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    return 0


def cmd_setup(args) -> int:
    from .server import nativehost

    if args.remove:
        for line in nativehost.uninstall():
            print(f"  {line}")
        if sys.platform == "win32":
            from .desktop import win_shell

            win_shell.set_start_at_login(False)
            win_shell.start_menu_shortcut(remove=True)
            print("  Start menu entry and start-up removed")
        print("Skyhand's setup is removed. Your keys stay in the credential store (skyhand connect --forget).")
        return 0
    print("Browser extension link (Chrome, Edge, Brave, Chromium):")
    try:
        for line in nativehost.install(args.extension_id):
            print(f"  {line}")
    except (OSError, FileNotFoundError) as exc:
        print(f"  failed: {exc}")
        return 1
    if sys.platform == "win32":
        from .desktop import win_shell

        try:
            print(f"Start menu: {win_shell.start_menu_shortcut()}")
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"Start menu: not added ({exc})")
        login = True if args.start_at_login is None else args.start_at_login
        win_shell.set_start_at_login(login)
        print(f"Start with Windows: {'on' if login else 'off'}")
        print("\nOpen Skyhand from the Start menu (or run `skyhand app`), then press Ctrl+Shift+Space anywhere.")
    else:
        print("\nRun `skyhand serve` (or open Skyhand.app on a Mac); the extension connects by itself.")
    print("Load the extension once: chrome://extensions > Developer mode > Load unpacked > the extension folder.")
    return 0


def cmd_plan(args) -> int:
    """`skyhand plan status [ID]` / `skyhand plan connect ID`: the official program owns
    the sign-in; this installs it if needed, starts its own sign-in and waits."""
    import json
    import time

    from .providers import plans

    def say(obj: dict, text: str) -> None:
        print(json.dumps(obj) if args.json else text, flush=True)

    ids = [args.plan] if args.plan else list(plans.PLANS)
    if args.action == "status":
        for i in ids:
            st = plans.status(i)
            say(st.public(), f"{st.name}: {'connected' if st.signed_in else 'not connected'}. {st.message}")
        return 0
    if not args.plan:
        print("say which plan: skyhand plan connect claude-plan | chatgpt-plan")
        return 2
    p = plans.PLANS[args.plan]
    st = plans.status(args.plan)
    if not st.installed:
        say({"step": "installing", "message": f"Installing {p['maker']}'s official {p['program']} app…"},
            f"Installing {p['maker']}'s official {p['program']} app…")
        try:
            code = plans.install(args.plan).wait()
        except FileNotFoundError as exc:
            say({"ok": False, "message": str(exc)}, str(exc))
            return 1
        st = plans.status(args.plan)
        if not st.installed:
            msg = f"Installing {p['program']} didn't finish (code {code}). Check your internet connection and try again."
            say({"ok": False, "message": msg}, msg)
            return 1
    if not st.signed_in:
        say({"step": "signing_in", "message": f"Sign in with your {p['plans']} plan in your browser."},
            f"Sign in with your {p['plans']} plan in your browser.")
        proc = plans.login(args.plan)
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            time.sleep(2)
            st = plans.status(args.plan)
            if st.signed_in or proc.poll() is not None:
                break
        st = plans.status(args.plan)
    msg = f"Your {p['name']} is connected." if st.signed_in else (st.message or "Signing in didn't finish. Try again.")
    say({"ok": st.signed_in, "message": msg, **st.public()}, msg)
    return 0 if st.signed_in else 1


def cmd_connect(args) -> int:
    import asyncio
    import getpass

    from . import keystore
    from .config import save_settings
    from .providers import catalog
    from .server import models_api

    cfg = load_config()

    async def status() -> int:
        st = await models_api.state(cfg)
        cur = st["current"]
        print(f"In use: {cur['name']} · {cur['model']}  ({'ready' if cur['ready'] else 'needs a key'})")
        for c in st["choices"]:
            mark = "running" if c["running"] else ("key saved " + c["key_hint"] if c["key_saved"] else "")
            print(f"  {c['id']:<18} {c['name']:<14} {mark}")
        print(f"Keys are kept in: {st['keystore']}")
        return 0

    if args.status or not args.choice:
        rc = asyncio.run(status())
        if not args.choice:
            print("\nConnect one: skyhand connect openrouter   (or openai, anthropic, gemini, ollama, ...)")
        return rc
    c = catalog.BY_ID.get(args.choice)
    if not c:
        print(f"unknown choice {args.choice!r}; pick one of: {', '.join(catalog.BY_ID)}")
        return 2
    if args.forget:
        if c.key_account:
            keystore.delete(c.key_account)
        print(f"Removed the saved {c.name} key.")
        return 0

    async def go() -> int:
        key = ""
        if c.kind == "signin" and not args.key_stdin:
            print("Sign in with OpenRouter in your browser (or press Ctrl+C and use --key-stdin to paste a key).")
            ok = await _signin_flow(cfg)
            if not ok:
                return 1
        elif c.kind in {"key", "custom", "signin"}:
            if args.key_stdin:
                key = sys.stdin.readline().strip()
            else:
                saved = bool(cfg.api_key(c.vendor if c.kind != "custom" else "openai-compatible"))
                if c.key_url and not saved:
                    print(f"Get a key at {c.key_url}")
                hint = " (Enter to keep the saved key)" if saved else " (Enter for none)" if c.kind == "custom" else ""
                key = getpass.getpass(f"{c.name} API key{hint}: ").strip()
        msg = {"choice": c.id, "key": key, "model": args.model or "", "base_url": args.base_url or ""}
        res = await models_api.test(cfg, msg)
        print(("OK  " if res["ok"] else "FAIL  ") + res["message"] + (f" · {res['credit']}" if res.get("credit") else ""))
        if not res["ok"]:
            return 1
        model = args.model or (c.default_model if c.default_model in res["models"] or not res["models"] else
                               (res["vision"] or res["models"])[0])
        await models_api.save(cfg, {**msg, "model": model})
        print(f"Skyhand now uses {c.name} · {model}. Change the model with: skyhand connect {c.id} --model <id>")
        return 0

    try:
        return asyncio.run(go())
    except KeyboardInterrupt:
        return 130


async def _signin_flow(cfg) -> bool:
    """OpenRouter sign-in from the terminal: a one-shot local server receives the browser's return."""
    import asyncio
    import webbrowser

    from .server import Hub, models_api
    from websockets.asyncio.server import serve as listen

    hub = Hub(cfg)
    done = asyncio.get_running_loop().create_future()
    models_api.listeners.add(lambda ev: done.done() or done.get_loop().call_soon_threadsafe(done.set_result, ev))
    async with listen(hub.websocket, "127.0.0.1", 0, process_request=hub.http) as server:
        hub.port = server.sockets[0].getsockname()[1]
        url = models_api.signin_url(hub.port)
        webbrowser.open(url)
        print(f"If no browser opened, visit:\n  {url}")
        try:
            ev = await asyncio.wait_for(done, models_api.SIGNIN_TTL_S)
        except TimeoutError:
            print("Sign-in timed out.")
            return False
    print(ev["message"])
    return bool(ev["ok"])


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
