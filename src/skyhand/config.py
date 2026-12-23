"""Typed configuration from TOML + environment + CLI overrides.

Lookup order (later wins): defaults, ~/.config/skyhand/config.toml,
~/.skyhand/settings.toml (written by the apps and `skyhand connect`),
./skyhand.toml, environment (SKYHAND_*), CLI flags.

API keys are never stored in config. Config only names the environment
variable that holds each key; when that variable is not set, the key comes
from the OS credential store (keystore.py) under the same name.
"""
from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

# vendor -> env var names tried in order
DEFAULT_KEY_ENVS: dict[str, list[str]] = {
    "openai": ["OPENAI_API_KEY"],
    "anthropic": ["ANTHROPIC_API_KEY", "CLAUDE_API_KEY"],
    "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
    "openrouter": ["OPENROUTER_API_KEY"],
    "openai-compatible": ["OPENAI_COMPATIBLE_API_KEY"],
    "deepgram": ["DEEPGRAM_API_KEY"],
    "typesafe": ["TYPESAFE_API_KEY"],
    "dashscope": ["DASHSCOPE_API_KEY"],
    "groq": ["GROQ_API_KEY"],
    "cerebras": ["CEREBRAS_API_KEY"],
    "together": ["TOGETHER_API_KEY"],
    # Bearer key of a dexter-server started with DEXTER_SERVER_KEY (optional).
    "dexter": ["SKYHAND_DEXTER_KEY"],
}

DEFAULT_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "openrouter": "https://openrouter.ai/api/v1",
    "ollama": "http://localhost:11434/v1",
    "lmstudio": "http://localhost:1234/v1",
    "vllm": "http://localhost:8000/v1",
    "openai-compatible": "http://localhost:8000/v1",
    "groq": "https://api.groq.com/openai/v1",
    "cerebras": "https://api.cerebras.ai/v1",
    "together": "https://api.together.xyz/v1",
}

SKYHAND_ENVS = {
    "SKYHAND_POINTER": "pointer",
    "SKYHAND_DEXTER_URL": "dexter_url",
    "SKYHAND_POINTER_GUARD_BOX": "pointer_guard_box",
    "SKYHAND_DEXTER_ALLOW_CLEARTEXT": "dexter_allow_cleartext",
    "SKYHAND_PRESS_DIRECT": "live_press_direct",
}

def settings_path() -> Path:
    """The settings file the apps and `skyhand connect` write."""
    return Path.home() / ".skyhand" / "settings.toml"


CONFIG_PATHS = [
    Path.home() / ".config" / "skyhand" / "config.toml",
    settings_path(),
    Path("skyhand.toml"),
]

# Fields the apps may change. Everything else stays hand-edited.
APP_SETTINGS = ("provider", "decider", "stt", "live_provider", "fps", "max_edge", "base_urls")


@dataclass
class Config:
    provider: str = "openrouter:google/gemini-3.1-flash-lite"
    decider: str = "openai:gpt-6-luna"
    dry_run: bool = True

    # capture
    max_edge: int = 1280
    fps: float = 4.0
    jpeg_quality: int = 70
    change_threshold: float = 1.5  # mean abs diff (0..255) on a small gray thumbnail
    heartbeat_s: float = 2.0  # keep a frame at least this often even if unchanged
    ring_size: int = 8
    display: int = 0  # 0 = display under the cursor, else CGDirectDisplayID index (1-based)
    exclude_bundle_ids: list[str] = field(default_factory=list)

    # brain
    max_turns: int = 20  # a cap against loops, not a speed limit: forms take several turns
    max_seconds: float = 120.0
    max_tokens: int = 600
    frames_per_turn: int = 1
    app_response_timeout_s: float = 1.5
    coordinate_space: str = "auto"  # how the planner writes X Y: auto (per provider) | pixels | norm1000

    # safety
    risk_threshold: float = 0.6  # normalized 0..1; at or above needs confirmation
    done_threshold: float = 0.7  # the independent done check must be this sure, or the task goes on
    risk_timeout_s: float = 2.5
    risk_check: str = "mutating"  # "mutating" | "off"

    # pointer lane: the planner writes `point "Click the Apply button"` and a
    # pointer model does the mouse work. Off unless set. SKYHAND_POINTER and
    # SKYHAND_DEXTER_URL set these from the environment.
    pointer: str = ""  # "" | "dexter" | "dexter:ws://host:port/ws"
    dexter_url: str = ""
    pointer_max_seconds: float = 20.0
    # When the screen does not show the effect, Dexter presses again. Cap it.
    pointer_max_presses: int = 2
    # "x0,y0,x1,y1" in frame pixels (with a target app the frame is the app
    # crop, so these are crop-relative): refuse any frame lit outside this box
    # (privacy.check). For benches and tests against one fixture app.
    pointer_guard_box: str = ""
    # ws:// to a host that is not this Mac is refused unless this is set.
    dexter_allow_cleartext: bool = False

    # voice
    stt: str = "openai:gpt-4o-mini-transcribe"
    partial_every_s: float = 0.18  # how often online STT re-transcribes while you talk (local STT streams)

    # live mode — Hyper default (live_perf.HYPER_PERF when live_turbo is true)
    live_turbo: bool = True
    live_press_direct: bool = False  # press buttons, boxes and items through Windows' accessibility, mouse unmoved (off)
    live_provider: str = "gemini-live:gemini-3.8-live"  # fastest and cheapest in evals/fast_bench.py (Dec 2026)
    grounder: str = "gemini-computer-use:gemini-3.5-flash-lite"  # "" = AX only
    live_silence_ms: int = 95  # end-of-speech silence before the live model answers (lower = snappier)
    live_stable_words_s: float = 0.14  # partial transcript unchanged this long → treat as final for reflexes
    live_quiet_done_s: float = 0.68  # ignored when live_turbo; live_engine uses live_perf
    live_fps: float = 10.0  # screen capture rate while the live session is open (Windows host)
    live_busy_hold_s: float = 1.6  # keep sending frames this long after a tool call
    live_idle_gap_s: float = 0.95  # min seconds between frames when idle
    live_frame_busy_s: float = 0.10  # max gap between frames while busy (caps backend fps)
    live_elements_cache_s: float = 0.85  # reuse UIA lists when the screen hasn't changed
    live_ax_wait_s: float = 0.24
    live_screen_cache_s: float = 8.0
    live_click_wait_strict_s: float = 0.30
    live_click_wait_loose_s: float = 0.48
    live_tool_find_wait_s: float = 0.36
    live_grounder_crop_s: float = 1.6
    live_continuous_quiet_s: float = 1.75
    live_driving_quiet_s: float = 2.4
    live_drive_poll_s: float = 0.08
    live_drive_quiet_s: float = 0.65
    live_drive_after_instruction_s: float = 1.55
    live_reflex_slot_s: float = 0.12
    live_change_wait_s: float = 0.045
    live_verify_click_s: float = 0.018
    live_dismiss_settle_s: float = 0.05
    # How sharp the screen video is for the live model: LOW is faster; MEDIUM reads small text better.
    live_media_resolution: str = "MEDIA_RESOLUTION_LOW"

    # storage
    runs_dir: str = "runs"
    log_sessions: bool = False  # serve: write one JSONL timing log per app session to runs_dir
    data_dir: str = str(Path.home() / ".skyhand")

    key_envs: dict[str, list[str]] = field(default_factory=lambda: {k: list(v) for k, v in DEFAULT_KEY_ENVS.items()})
    base_urls: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_BASE_URLS))

    # ---- secrets (read at call time: environment first, then the OS store) ----
    def api_key(self, vendor: str) -> str | None:
        names = self.key_envs.get(vendor, [])
        for name in names:
            value = os.environ.get(name)
            if value:
                return value
        if names and os.environ.get("SKYHAND_NO_KEYSTORE") != "1":
            from . import keystore
            from .redact import remember_value

            value = keystore.get(names[0])
            if value:
                remember_value(value)  # scrubbed from provider errors like env keys are
                return value
        return None

    def api_key_source(self, vendor: str) -> str | None:
        """Where the key comes from (never the value): an env var name, or the OS store."""
        names = self.key_envs.get(vendor, [])
        for name in names:
            if os.environ.get(name):
                return name
        if names and os.environ.get("SKYHAND_NO_KEYSTORE") != "1":
            from . import keystore

            if keystore.has(names[0]):
                return f"{keystore.backend_name()} ({names[0]})"
        return None

    def base_url(self, vendor: str) -> str:
        env = os.environ.get(f"SKYHAND_{vendor.upper().replace('-', '_')}_BASE_URL")
        return (env or self.base_urls.get(vendor) or "").rstrip("/")

    def set_key_env(self, vendor: str, env_name: str) -> None:
        from .redact import remember_env

        remember_env(env_name)  # its value is scrubbed from provider errors
        envs = self.key_envs.setdefault(vendor, [])
        if env_name in envs:
            envs.remove(env_name)
        envs.insert(0, env_name)

    def public_dict(self) -> dict[str, Any]:
        """Config for logs. Contains env var names only, never values."""
        return {f.name: getattr(self, f.name) for f in fields(self)}


def _checked(key: str, current: Any, value: Any) -> Any:
    """Validate one TOML value against the field it sets.

    tomllib keeps strings, numbers and booleans apart, so without this a
    quoted number is stored as a str and only crashes where it is used
    (range(max_turns + 1), deque(maxlen=...), asyncio.timeout(...),
    risk >= threshold). Ints are allowed for float fields: TOML users write
    fps = 4, not 4.0.
    """
    if isinstance(current, bool):
        expected, ok = "a boolean", isinstance(value, bool)
    elif isinstance(current, int):
        expected, ok = "an integer", isinstance(value, int) and not isinstance(value, bool)
    elif isinstance(current, float):
        expected, ok = "a number", isinstance(value, (int, float)) and not isinstance(value, bool)
        if ok:
            value = float(value)
    elif isinstance(current, str):
        expected, ok = "a string", isinstance(value, str)
    elif isinstance(current, list):
        expected, ok = (
            "a list of strings",
            isinstance(value, list) and all(isinstance(item, str) for item in value),
        )
    elif isinstance(current, dict):
        expected, ok = "a table", isinstance(value, dict)
    else:
        return value
    if not ok:
        raise ValueError(f"config {key!r} must be {expected}, got {value!r}")
    return value


def _apply(cfg: Config, data: dict[str, Any]) -> None:
    names = {f.name for f in fields(cfg)}
    for key, value in data.items():
        key = key.replace("-", "_")
        if key == "keys" and isinstance(value, dict):
            for vendor, env_name in value.items():
                cfg.set_key_env(vendor, str(env_name))
        elif key == "base_urls" and isinstance(value, dict):
            cfg.base_urls.update({k: str(v) for k, v in value.items()})
        elif key in names:
            setattr(cfg, key, _checked(key, getattr(cfg, key), value))


def _coerce(current: Any, raw: str) -> Any:
    if isinstance(current, bool):
        return raw.lower() in {"1", "true", "yes", "on"}
    if isinstance(current, int):
        return int(raw)
    if isinstance(current, float):
        return float(raw)
    if isinstance(current, list):
        return [p for p in raw.split(",") if p]
    return raw


class ConfigError(ValueError):
    """A config file could not be opened or parsed."""


def load_config(path: str | Path | None = None, overrides: dict[str, Any] | None = None) -> Config:
    cfg = Config()
    paths = [Path(path).expanduser()] if path is not None else CONFIG_PATHS
    for p in paths:
        if path is None and not p.is_file():
            continue
        try:
            with p.open("rb") as fh:
                _apply(cfg, tomllib.load(fh))
        except (OSError, ValueError) as exc:
            detail = exc.strerror if isinstance(exc, OSError) else str(exc)
            raise ConfigError(f"cannot read config {p}: {detail}") from exc
    for f in fields(cfg):
        raw = os.environ.get(f"SKYHAND_{f.name.upper()}")
        if raw is not None and not isinstance(getattr(cfg, f.name), dict):
            setattr(cfg, f.name, _coerce(getattr(cfg, f.name), raw))
    for env, name in SKYHAND_ENVS.items():
        if os.environ.get(env):
            setattr(cfg, name, _coerce(getattr(cfg, name), os.environ[env]))
    if overrides:
        _apply(cfg, {k: v for k, v in overrides.items() if v is not None})
    return cfg


def split_spec(spec: str) -> tuple[str, str]:
    """"openrouter:google/gemini-2.5-flash" -> ("openrouter", "google/gemini-2.5-flash")."""
    vendor, sep, rest = spec.partition(":")
    if not sep:
        return vendor.strip().lower(), ""
    return vendor.strip().lower(), rest.strip()


def _toml_value(v: Any) -> str:
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{json.dumps(str(k))} = {_toml_value(x)}" for k, x in v.items()) + " }"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return json.dumps(str(v))  # a JSON string is a valid TOML basic string


def save_settings(changes: dict[str, Any], cfg: Config | None = None) -> Path:
    """Merge app-chosen settings into ~/.skyhand/settings.toml (and `cfg`, if given)."""
    bad = set(changes) - set(APP_SETTINGS)
    if bad:
        raise ValueError(f"not an app setting: {', '.join(sorted(bad))}")
    p = settings_path()
    current: dict[str, Any] = {}
    if p.is_file():
        try:
            with p.open("rb") as fh:
                current = {k: v for k, v in tomllib.load(fh).items() if k in APP_SETTINGS}
        except (OSError, ValueError):
            current = {}
    probe = Config()
    for k, v in changes.items():
        v = _checked(k, getattr(probe, k), v)
        if k == "base_urls":  # merged, and only the overrides are stored
            v = {**current.get("base_urls", {}), **{str(a): str(b).rstrip("/") for a, b in v.items()}}
        current[k] = v
    p.parent.mkdir(mode=0o700, exist_ok=True)
    body = "# Written by Skyhand (apps and `skyhand connect`). Hand edits are kept only for these keys.\n"
    body += "".join(f"{k} = {_toml_value(current[k])}\n" for k in APP_SETTINGS if k in current)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, p)
    if cfg is not None:
        for k in changes:
            if k == "base_urls":
                cfg.base_urls.update(current[k])
            else:
                setattr(cfg, k, current[k])
    return p
