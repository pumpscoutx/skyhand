"""Use the AI plan you already pay for, through the maker's own official app.

  claude-plan:<model>   Claude Pro / Max, through the official `claude` program (Claude Code)
  chatgpt-plan:<model>  ChatGPT Plus / Pro, through the official `codex` program (Codex CLI)

Skyhand never sees, stores or forwards the plan's sign-in: the official program
owns it (the user signs in once with the program's own login, which opens the
maker's page in the browser). Skyhand only starts that program on this computer,
for this one person, with the program's own tools switched off, and reads the
reply. Each turn is the same Skyhand prompt and screenshot every other model
gets, so tasks behave the same; only the model behind them changes.

Plans are personal: Skyhand never offers them on a shared or hosted server.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

# What the official programs are called, how to install them (the maker's own
# installer) and how they sign in. Shown in the UI; `connect()` runs them.
PLANS = {
    "claude-plan": {
        "name": "Claude plan", "maker": "Anthropic", "program": "claude", "plans": "Claude Pro or Max",
        "install_win": ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                        "irm https://claude.ai/install.ps1 | iex"],
        "install_unix": ["/bin/sh", "-c", "curl -fsSL https://claude.ai/install.sh | bash"],
        "login": ["auth", "login"],
        "default_model": "sonnet", "models": ["sonnet", "haiku"],
    },
    "chatgpt-plan": {
        "name": "ChatGPT plan", "maker": "OpenAI", "program": "codex", "plans": "ChatGPT Plus or Pro",
        "install_win": ["npm", "install", "-g", "@openai/codex"],
        "install_unix": ["/bin/sh", "-c", "command -v brew >/dev/null && brew install --cask codex || npm install -g @openai/codex"],
        "login": ["login"],
        "default_model": "default", "models": ["default"],  # default: the model the user's Codex uses
    },
}

# Only these variables reach the official program: never an API key, so the
# program always uses the plan (with ANTHROPIC_API_KEY set, `claude` would bill
# that key instead) and never anything else of Skyhand's.
ENV_ALLOW = {"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR",
             "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
             "PROGRAMFILES", "PROGRAMFILES(X86)", "USERNAME", "USER", "LOGNAME", "LANG", "LC_ALL", "SHELL",
             "XDG_CONFIG_HOME", "XDG_DATA_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "NODE_EXTRA_CA_CERTS",
             "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy"}


def child_env(base: dict[str, str] | None = None) -> dict[str, str]:
    base = dict(os.environ if base is None else base)
    env = {k: v for k, v in base.items() if k.upper() in ENV_ALLOW or k in ENV_ALLOW}
    env["PATH"] = os.pathsep.join(dict.fromkeys(_search_path(base)))
    env["DISABLE_AUTOUPDATER"] = "1"
    return env


def _search_path(base: dict[str, str]) -> list[str]:
    """PATH plus where the official installers put the programs: an app started
    from the Start menu or Finder often has a shorter PATH than a terminal."""
    home = Path(base.get("USERPROFILE") or base.get("HOME") or Path.home())
    extra = [home / ".local" / "bin", home / ".claude" / "local", home / ".npm-global" / "bin"]
    if sys.platform == "win32":
        appdata = base.get("APPDATA")
        if appdata:
            extra.append(Path(appdata) / "npm")
    else:
        extra += [Path("/opt/homebrew/bin"), Path("/usr/local/bin"), home / ".volta" / "bin", home / ".bun" / "bin"]
    parts = [p for p in base.get("PATH", "").split(os.pathsep) if p]
    return parts + [str(p) for p in extra]


def find_program(name: str, env: dict[str, str] | None = None) -> str | None:
    env = env or child_env()
    return shutil.which(name, path=env["PATH"])


def argv_for(program: str, args: list[str]) -> list[str] | str:
    """npm installs `claude.cmd` / `codex.cmd` on Windows: those run through cmd,
    with the whole line quoted once, as subprocess's own shell=True does (so empty
    arguments such as --tools "" survive)."""
    if sys.platform == "win32" and program.lower().endswith((".cmd", ".bat")):
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        return f'"{comspec}" /d /c "{subprocess.list2cmdline([program, *args])}"'
    return [program, *args]


NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def workdir() -> str:
    """An empty folder: the official program runs there, so it sees no project files."""
    d = Path(tempfile.gettempdir()) / "skyhand-plan"
    d.mkdir(exist_ok=True)
    return str(d)


@dataclass
class PlanStatus:
    id: str
    name: str
    installed: bool
    signed_in: bool
    version: str = ""
    account: str = ""  # the plan type the program reports (e.g. "pro"), never an email
    message: str = ""

    def public(self) -> dict:
        return asdict(self)


def _run(program: str, args: list[str], timeout: float = 20) -> subprocess.CompletedProcess:
    return subprocess.run(argv_for(program, args), capture_output=True, text=True, timeout=timeout, env=child_env(),
                          cwd=workdir(), stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, encoding="utf-8",
                          errors="replace")


def status(plan_id: str) -> PlanStatus:
    p = PLANS[plan_id]
    prog = find_program(p["program"])
    if not prog:
        return PlanStatus(plan_id, p["name"], False, False,
                          message=f"Install {p['maker']}'s official {p['program']} program, then sign in with your {p['plans']} plan.")
    try:
        version = (_run(prog, ["--version"]).stdout or "").strip().splitlines()[0][:60]
    except (OSError, subprocess.SubprocessError, IndexError):
        version = ""
    try:
        if plan_id == "claude-plan":
            r = _run(prog, ["auth", "status", "--json"])
            d = json.loads(r.stdout or "{}")
            signed = bool(d.get("loggedIn"))
            via_plan = d.get("authMethod") in {"claude.ai", "oauth", None}
            account = str(d.get("subscriptionType") or "")
            if signed and not via_plan:
                return PlanStatus(plan_id, p["name"], True, False, version, "",
                                  "The claude program is signed in with an API key, not a plan. Sign in with your Claude plan instead.")
        else:
            r = _run(prog, ["login", "status"])
            out = (r.stdout + r.stderr).lower()
            signed = r.returncode == 0 and "not logged in" not in out
            via_key = "api key" in out
            account = "" if via_key else "chatgpt"
            if signed and via_key:
                return PlanStatus(plan_id, p["name"], True, False, version, "",
                                  "The codex program is signed in with an API key, not a plan. Sign in with ChatGPT instead.")
    except (OSError, subprocess.SubprocessError, ValueError):
        signed, account = False, ""
    msg = "Connected." if signed else f"Sign in with your {p['plans']} plan."
    return PlanStatus(plan_id, p["name"], True, signed, version, account, msg)


def install(plan_id: str) -> subprocess.Popen:
    """Start the maker's official installer (in the background, no window)."""
    p = PLANS[plan_id]
    argv = p["install_win"] if sys.platform == "win32" else p["install_unix"]
    if argv[0] == "npm":
        npm = shutil.which("npm", path=child_env()["PATH"])
        if not npm:
            raise FileNotFoundError(f"Installing {p['program']} needs Node.js (nodejs.org). Install it, then try again.")
        argv = argv_for(npm, argv[1:])
    return subprocess.Popen(argv, env=child_env(), cwd=workdir(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)


def login(plan_id: str) -> subprocess.Popen:
    """The official program's own sign-in. It opens the maker's sign-in page in the
    browser and keeps the result itself; Skyhand only waits for it to finish."""
    p = PLANS[plan_id]
    prog = find_program(p["program"])
    if not prog:
        raise FileNotFoundError(f"{p['program']} is not installed yet")
    flags = 0x00000010 if sys.platform == "win32" else 0  # CREATE_NEW_CONSOLE: the program may ask a question
    return subprocess.Popen(argv_for(prog, p["login"]), env=child_env(), cwd=workdir(), creationflags=flags)


def friendly_error(plan_id: str, text: str) -> str:
    """What the official program said, as a sentence with a next step."""
    p = PLANS[plan_id]
    t = (text or "").lower()
    if any(s in t for s in ("usage limit", "rate limit", "limit reached", "hit your limit", "quota", "429")):
        return f"Your {p['plans']} plan has reached its usage limit for now. It resets later; until then pick another model in Settings."
    if any(s in t for s in ("not logged in", "login", "authenticate", "unauthorized", "401", "credentials")):
        return f"Your {p['name']} is signed out. Open Settings and connect it again."
    if "model" in t and any(s in t for s in ("not found", "not available", "invalid", "does not exist", "unsupported")):
        return f"Your {p['plans']} plan doesn't include that model. Pick another one in Settings."
    from ..redact import redact

    return redact(text.strip() or f"The {p['program']} program stopped without an answer")[:240]
