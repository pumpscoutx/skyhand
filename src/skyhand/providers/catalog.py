"""The models people can connect, as every Skyhand surface shows them.

One list feeds the Windows app, the browser extension and `skyhand connect`
(the Mac app keeps its own copy in app/Sources/SkyhandCore/BrainLaunch.swift:
keep the two in step). Each entry says how you connect it:

  plan     the Claude or ChatGPT plan you already pay for, through the maker's
           official program (claude, codex), which keeps the sign-in (providers/plans.py)
  signin   sign in with an account you already have (OpenRouter, PKCE)
  key      paste an API key; it goes to the OS credential store
  local    a model server on this computer (Ollama, LM Studio); no key
  custom   any OpenAI-compatible server: base URL, optional key
  demo     the scripted model, for a first look

`check()` proves a connection works and how fast it answers, and turns
provider failures into sentences a person can act on.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass, field

import httpx

from ..redact import redact


@dataclass(frozen=True)
class Choice:
    id: str
    name: str
    vendor: str  # spec prefix
    kind: str  # plan | signin | key | local | custom | demo
    blurb: str
    default_model: str = ""
    key_account: str = ""  # env var name = credential store account
    key_url: str = ""  # where to create a key
    key_prefix: str = ""  # what a key starts with, to catch paste mistakes
    # Fast vision models, best first. Only a starting point: the UI lists what
    # the account really offers after check(), and any model id can be typed.
    suggested: tuple[str, ...] = field(default_factory=tuple)
    badge: str = ""


CATALOG: tuple[Choice, ...] = (
    Choice("gemini", "Google Gemini", "gemini", "key",
           "A live model that watches your screen. Paste a key from Google AI Studio.",
           # (no key_prefix: AI Studio gives out more than one kind of key, "AIza..." and "AQ....")
           "gemini-3.1-flash-lite", "GEMINI_API_KEY", "https://aistudio.google.com/apikey", "",
           ("gemini-3.1-flash-lite",), "Fastest"),
    Choice("claude-plan", "Claude plan", "claude-plan", "plan",
           "Use the Claude Pro or Max plan you already have, through Claude's official app.",
           "sonnet", suggested=("sonnet", "haiku"), badge="Your plan"),
    Choice("chatgpt-plan", "ChatGPT plan", "chatgpt-plan", "plan",
           "Use the ChatGPT Plus or Pro plan you already have, through OpenAI's official Codex app.",
           "default", suggested=("default",), badge="Your plan"),
    Choice("openrouter", "OpenRouter", "openrouter", "signin",
           "Sign in with your OpenRouter account. One account, hundreds of models, pay as you go.",
           "google/gemini-3.1-flash-lite", "OPENROUTER_API_KEY", "https://openrouter.ai/settings/keys", "sk-or-",
           ("google/gemini-3.1-flash-lite", "google/gemini-3.5-flash", "openai/gpt-6-luna",
            "anthropic/claude-haiku-5-5")),
    Choice("openai", "OpenAI", "openai", "key", "GPT models with your OpenAI API key.",
           "gpt-6-luna", "OPENAI_API_KEY", "https://platform.openai.com/api-keys", "sk-",
           ("gpt-6-luna",)),
    Choice("anthropic", "Anthropic", "anthropic", "key", "Claude models with your Anthropic API key.",
           "claude-haiku-5-5", "ANTHROPIC_API_KEY", "https://console.anthropic.com/settings/keys", "sk-ant-",
           ("claude-haiku-5-5", "claude-sonnet-5-5")),
    Choice("ollama", "Ollama", "ollama", "local", "Runs on this computer. Private and free; speed depends on your GPU.",
           "qwen2.5vl:7b", suggested=("qwen2.5vl:7b", "gemma3:12b", "llama3.2-vision:11b"),
           badge="On this computer"),
    Choice("lmstudio", "LM Studio", "lmstudio", "local", "Runs on this computer with LM Studio's local server.",
           "", badge="On this computer"),
    Choice("openai-compatible", "Other server", "openai-compatible", "custom",
           "Any OpenAI-compatible endpoint: Groq, Cerebras, Together, vLLM or your own server.",
           "", "OPENAI_COMPATIBLE_API_KEY"),
    Choice("fake", "Demo", "fake", "demo", "A scripted model for a first look. No key, no network, never clicks.",
           "demo"),
)

BY_ID = {c.id: c for c in CATALOG}
# Vendors that share a choice (spec prefix -> catalog id)
VENDOR_TO_ID = {"openrouter": "openrouter", "openai": "openai", "openai-responses": "openai",
                "anthropic": "anthropic", "claude": "anthropic", "gemini": "gemini", "google": "gemini",
                "ollama": "ollama", "lmstudio": "lmstudio", "openai-compatible": "openai-compatible",
                "vllm": "openai-compatible", "groq": "openai-compatible", "cerebras": "openai-compatible",
                "together": "openai-compatible", "fake": "fake",
                "claude-plan": "claude-plan", "chatgpt-plan": "chatgpt-plan"}

# What you cannot connect, and why: shown in the UI instead of a dead button.
NOT_POSSIBLE = (
    "Claude and ChatGPT plans connect above, through their makers' own apps. Google doesn't let other apps use "
    "Gemini subscriptions (Google AI Pro or Ultra): use a free Gemini API key from Google AI Studio instead."
)


def choice_for(spec: str) -> Choice:
    vendor = spec.partition(":")[0].strip().lower()
    return BY_ID.get(VENDOR_TO_ID.get(vendor, ""), BY_ID["openai-compatible"])


def public(choice: Choice) -> dict:
    d = asdict(choice)
    d["suggested"] = list(choice.suggested)
    return d


# ------------------------------------------------------------------ errors
def friendly(status: int | None, body: str, choice: Choice) -> str:
    """A provider failure as a sentence with a next step (never the raw JSON)."""
    text = (body or "").lower()
    name = choice.name
    if "terms of use" in text or "flagged for suspicious" in text:
        return (f"The company behind this model refused the request: it says the account was flagged. "
                f"Check the email on your {name} account, or pick a model from another company.")
    if status in (401, 403) or "invalid api key" in text or "incorrect api key" in text or "api_key_invalid" in text:
        where = f" Create a new one at {choice.key_url.split('//', 1)[-1]}." if choice.key_url else ""
        return f"{name} did not accept that key. Check it was copied whole.{where}"
    if status == 402 or any(s in text for s in ("insufficient_quota", "credit", "billing", "requires more credits")):
        return f"Your {name} account has no credit left. Add credit or a payment method in your {name} account, then try again."
    if status == 404 or "model_not_found" in text or "does not exist" in text or "no endpoints found" in text:
        return f"{name} does not offer that model to this account. Pick one from the list."
    if status == 429 or "rate limit" in text:
        return f"{name} is rate limiting this account right now. Wait a minute, or use a key with higher limits."
    if status and status >= 500:
        return f"{name} is having trouble right now (error {status}). Try again shortly."
    return redact(body or f"{name} returned an error")[:240]


# ------------------------------------------------------------------- check
@dataclass
class CheckResult:
    ok: bool
    message: str
    ms: int | None = None  # round trip of the check
    models: list[str] = field(default_factory=list)
    vision: list[str] = field(default_factory=list)  # models that accept images, when the provider says
    credit: str = ""  # remaining credit, when the provider says

    def public(self) -> dict:
        return asdict(self)


def _models_request(choice: Choice, key: str | None, base_url: str) -> tuple[str, dict]:
    if choice.vendor == "anthropic":
        return f"{base_url}/models?limit=100", {"x-api-key": key or "", "anthropic-version": "2023-06-01"}
    if choice.vendor == "gemini":
        return f"{base_url}/models?pageSize=200", {"x-goog-api-key": key or ""}
    if choice.vendor == "ollama":
        return base_url.removesuffix("/v1") + "/api/tags", {}
    headers = {"authorization": f"Bearer {key}"} if key else {}
    return f"{base_url}/models", headers


def _parse_models(choice: Choice, data: dict) -> tuple[list[str], list[str]]:
    if choice.vendor == "ollama":
        names = [m.get("name", "") for m in data.get("models", [])]
        vision = [m["name"] for m in data.get("models", [])
                  if any(t in (m.get("details", {}).get("families") or []) for t in ("clip", "mllama", "qwen25vl", "qwen3vl"))
                  or any(s in m.get("name", "") for s in ("vl", "vision", "llava", "gemma3", "minicpm-v"))]
        return [n for n in names if n], vision
    if choice.vendor == "gemini":
        rows = [m for m in data.get("models", []) if "generateContent" in (m.get("supportedGenerationMethods") or [])]
        names = [m["name"].removeprefix("models/") for m in rows if m.get("name")]
        return names, names
    rows = data.get("data") or []
    names = [str(m.get("id")) for m in rows if m.get("id")]
    vision = [str(m["id"]) for m in rows
              if "image" in ((m.get("architecture") or {}).get("input_modalities") or [])]
    return names, vision


CHAT_VENDORS = {"openrouter", "openai", "groq", "cerebras", "together", "openai-compatible", "ollama", "lmstudio"}


async def _try_model(c: httpx.AsyncClient, choice: Choice, key: str | None, base_url: str, model: str) -> str | None:
    """One tiny real request to `model`. None when it answered, else a sentence."""
    headers = {"authorization": f"Bearer {key}"} if key else {}
    payload = {"model": model, "max_tokens": 16, "messages": [{"role": "user", "content": "Reply with: ok"}]}
    if choice.vendor == "openai":
        payload["max_completion_tokens"] = payload.pop("max_tokens")
    r = await c.post(f"{base_url}/chat/completions", headers=headers, json=payload)
    if r.status_code < 400:
        return None
    # OpenRouter wraps the real provider's answer in metadata.raw.
    return friendly(r.status_code, r.text, choice)


async def check(choice: Choice, key: str | None, base_url: str, timeout: float = 12.0, transport=None,
                model: str = "") -> CheckResult:
    """Can we reach this provider with this key, how fast, and which models are there?"""
    if choice.kind == "demo":
        return CheckResult(True, "The demo model is ready. It never clicks or types.", 0, ["demo"])
    if choice.kind == "plan":
        return await check_plan(choice, model or choice.default_model)
    if choice.kind in {"key", "signin"} and not key:
        return CheckResult(False, f"Add your {choice.name} key first.")
    if choice.kind == "custom" and not base_url:
        return CheckResult(False, "Add the server's address, e.g. https://api.groq.com/openai/v1")
    url, headers = _models_request(choice, key, base_url)
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout, headers={"user-agent": "skyhand/0.1"}, transport=transport) as c:
            r = await c.get(url, headers=headers)
            ms = round((time.perf_counter() - t0) * 1000)
            if r.status_code >= 400:
                return CheckResult(False, friendly(r.status_code, r.text, choice), ms)
            models, vision = _parse_models(choice, r.json())
            credit = ""
            if choice.vendor == "openrouter":
                k = await c.get(f"{base_url}/key", headers=headers)
                if k.status_code in (401, 403):
                    return CheckResult(False, friendly(k.status_code, k.text, choice), ms)
                if k.status_code == 200:
                    d = k.json().get("data") or {}
                    if d.get("limit_remaining") is not None:
                        credit = f"${float(d['limit_remaining']):.2f} left on this key"
                    elif d.get("is_free_tier"):
                        credit = "free tier: add credit for paid models"
            if model and choice.vendor in CHAT_VENDORS and (not models or model in models):
                problem = await _try_model(c, choice, key, base_url, model)
                if problem:
                    return CheckResult(False, problem, ms, models[:400], vision[:400], credit)
    except httpx.ConnectError:
        if choice.kind == "local":
            return CheckResult(False, f"{choice.name} is not running on this computer. Start it, then try again.")
        return CheckResult(False, f"Could not reach {choice.name}. Check your internet connection or the address.")
    except httpx.TimeoutException:
        return CheckResult(False, f"{choice.name} did not answer within {timeout:g} seconds.")
    except (httpx.HTTPError, ValueError) as exc:
        return CheckResult(False, redact(f"{choice.name}: {exc}")[:240])
    if choice.kind == "local" and not models:
        return CheckResult(False, f"{choice.name} is running but has no models. Download a vision model first "
                                  f"(for example: ollama pull {choice.suggested[0] if choice.suggested else 'qwen2.5vl:7b'}).", ms)
    msg = f"Connected to {choice.name} in {ms} ms."
    return CheckResult(True, msg, ms, models[:400], vision[:400], credit)


async def check_plan(choice: Choice, model: str, timeout: float = 45.0) -> CheckResult:
    """Is the official program installed and signed in with a plan, and does one real turn answer?"""
    from ..providers import Message, get_provider
    from . import plans

    st = await asyncio.to_thread(plans.status, choice.id)
    if not (st.installed and st.signed_in):
        return CheckResult(False, st.message)
    t0 = time.perf_counter()
    try:
        prov = get_provider(f"{choice.vendor}:{model}")
        reply = ""

        async def turn():
            nonlocal reply
            async for chunk in prov.stream([Message("system", "Reply with the single word: ok"),
                                            Message("user", "Say ok.")]):
                reply += chunk

        await asyncio.wait_for(turn(), timeout)
    except asyncio.TimeoutError:
        return CheckResult(False, f"Your {choice.name} didn't answer within {timeout:g} seconds. Try again.")
    except Exception as exc:  # ProviderError carries a friendly sentence already
        return CheckResult(False, str(exc)[:240])
    ms = round((time.perf_counter() - t0) * 1000)
    plan = f" ({st.account})" if st.account and st.account not in {"chatgpt"} else ""
    return CheckResult(True, f"Connected to your {choice.name}{plan} in {ms} ms.", ms, list(choice.suggested))


async def detect_local(base_urls: dict[str, str]) -> dict[str, bool]:
    """Which local model servers are running right now."""
    async def up(cid: str) -> tuple[str, bool]:
        choice = BY_ID[cid]
        url, _ = _models_request(choice, None, base_urls.get(choice.vendor, ""))
        try:
            async with httpx.AsyncClient(timeout=0.8) as c:
                return cid, (await c.get(url)).status_code < 500
        except httpx.HTTPError:
            return cid, False

    return dict(await asyncio.gather(up("ollama"), up("lmstudio")))
