"""Model connections for every Skyhand surface (extension, Windows app, CLI).

Messages (JSON, over /v1/extension or /v1/app):
  models.state                                  -> models.state{current, choices, local, ...}
  models.test{choice, key?, model?, base_url?}  -> models.tested{choice, ok, message, ms, models, vision, credit}
  models.save{choice, model, key?, base_url?}   -> models.saved{...state}   (key -> OS credential store)
  models.forget{choice}                         -> models.saved{...state}
  models.signin{choice:"openrouter"}            -> models.signin{url}; later, to every open UI: models.signed_in{ok, message}
  models.plan.connect{choice}                   -> models.plan{choice, step, message}; installs the maker's official
                                                   program if needed and runs its own sign-in; when done, to every
                                                   open UI: models.signed_in{ok, message, choice}

Keys travel once, from the UI to this process on the same computer, and
go straight into the credential store; they are never sent back (the UI
gets "…abcd" at most).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode

import httpx

from .. import keystore
from ..config import Config, save_settings, split_spec
from ..providers import catalog
from ..redact import redact

OPENROUTER_AUTH = "https://openrouter.ai/auth"
OPENROUTER_EXCHANGE = "https://openrouter.ai/api/v1/auth/keys"
SIGNIN_TTL_S = 900

# nonce -> (verifier, created); shared by all links in this process
_pending: dict[str, tuple[str, float]] = {}
# callbacks told when a sign-in finishes: fn(dict)
listeners: set = set()


def _notify(event: dict) -> None:
    for fn in list(listeners):
        try:
            fn(event)
        except Exception:
            pass


def _key_for(choice: catalog.Choice, cfg: Config) -> str | None:
    if not choice.key_account:
        return None
    vendor = choice.vendor
    if choice.id == "openai-compatible":
        vendor = "openai-compatible"
    return cfg.api_key(vendor)


def current(cfg: Config) -> dict:
    vendor, model = split_spec(cfg.provider)
    choice = catalog.choice_for(cfg.provider)
    key = _key_for(choice, cfg)
    needs_key = choice.kind in {"key", "signin"}  # a plan's sign-in lives in its official program
    return {
        "spec": cfg.provider,
        "choice": choice.id,
        "name": choice.name,
        "model": model,
        "vendor": vendor,
        "ready": bool(key) or not needs_key,
        "key_source": cfg.api_key_source(vendor) if needs_key else None,
    }


async def _plan_states() -> dict[str, dict]:
    from ..providers import plans

    ids = [c.id for c in catalog.CATALOG if c.kind == "plan"]
    found = await asyncio.gather(*(asyncio.to_thread(plans.status, i) for i in ids), return_exceptions=True)
    return {i: (s.public() if not isinstance(s, BaseException) else
                {"id": i, "installed": False, "signed_in": False, "message": "Couldn't check this plan."})
            for i, s in zip(ids, found)}


async def state(cfg: Config) -> dict:
    local, plan_rows = await asyncio.gather(catalog.detect_local(cfg.base_urls), _plan_states())
    rows = []
    for c in catalog.CATALOG:
        row = catalog.public(c)
        key = _key_for(c, cfg)
        row["key_saved"] = bool(key)
        row["key_hint"] = keystore.hint(key)
        row["base_url"] = cfg.base_url(c.vendor)
        row["running"] = local.get(c.id) if c.kind == "local" else None
        row["plan"] = plan_rows.get(c.id)
        rows.append(row)
    return {"current": current(cfg), "choices": rows, "local": local, "not_possible": catalog.NOT_POSSIBLE,
            "keystore": keystore.backend_name()}


def _choice(msg: dict) -> catalog.Choice:
    c = catalog.BY_ID.get(str(msg.get("choice", "")))
    if not c:
        raise ValueError("unknown model provider")
    return c


def _base_url(c: catalog.Choice, msg: dict, cfg: Config) -> str:
    raw = str(msg.get("base_url") or "").strip().rstrip("/")
    if raw:
        if not raw.startswith(("http://", "https://")) or len(raw) > 300:
            raise ValueError("the server address must start with http:// or https://")
        return raw
    return cfg.base_url(c.vendor)


async def test(cfg: Config, msg: dict) -> dict:
    c = _choice(msg)
    key = str(msg.get("key") or "").strip() or _key_for(c, cfg)
    if key and c.key_prefix and msg.get("key") and not key.startswith(c.key_prefix):
        return {"choice": c.id, "ok": False, "ms": None, "models": [], "vision": [], "credit": "",
                "message": f"{c.name} keys start with “{c.key_prefix}”. Check you copied the right key."}
    res = await catalog.check(c, key, _base_url(c, msg, cfg), model=str(msg.get("model") or "").strip()[:200])
    return {"choice": c.id, **res.public()}


async def save(cfg: Config, msg: dict) -> dict:
    c = _choice(msg)
    model = str(msg.get("model") or c.default_model).strip()
    if not model or len(model) > 200 or any(ch.isspace() for ch in model):
        raise ValueError("pick a model")
    key = str(msg.get("key") or "").strip()
    if key and c.key_account:
        keystore.set(c.key_account, key)
    if c.kind == "custom":
        url = _base_url(c, msg, cfg)
        if not url:
            raise ValueError("add the server's address")
        save_settings({"base_urls": {c.vendor: url}}, cfg)
    save_settings({"provider": f"{c.vendor}:{model}"}, cfg)
    return await state(cfg)


async def forget(cfg: Config, msg: dict) -> dict:
    c = _choice(msg)
    if c.key_account:
        keystore.delete(c.key_account)
    return await state(cfg)


# ----------------------------------------------------------- linked plans
_connecting: dict[str, asyncio.Task] = {}
PLAN_WAIT_S = 600


async def connect_plan(plan_id: str) -> dict:
    """Install the official program if it's missing, then run its own sign-in. Skyhand
    only watches for the result: the sign-in itself stays with the program."""
    from ..providers import plans

    if plan_id not in plans.PLANS:
        raise ValueError("unknown plan")
    p = plans.PLANS[plan_id]
    st = await asyncio.to_thread(plans.status, plan_id)
    if st.installed and st.signed_in:
        return {"choice": plan_id, "step": "connected", "message": st.message}
    running = _connecting.get(plan_id)
    if running and not running.done():
        return {"choice": plan_id, "step": "waiting", "message": "Finish signing in in your browser."}
    step = "signing_in" if st.installed else "installing"
    if not st.installed:
        proc = await asyncio.to_thread(plans.install, plan_id)
    else:
        proc = await asyncio.to_thread(plans.login, plan_id)
    _connecting[plan_id] = asyncio.create_task(_watch_plan(plan_id, proc, installing=not st.installed))
    msg = (f"Installing {p['maker']}'s official {p['program']} app. Your browser opens to sign in when it's ready."
           if step == "installing" else f"Sign in with your {p['plans']} plan in the browser window that opened.")
    return {"choice": plan_id, "step": step, "message": msg}


async def _watch_plan(plan_id: str, proc, installing: bool) -> None:
    from ..providers import plans

    p = plans.PLANS[plan_id]
    deadline = time.monotonic() + PLAN_WAIT_S
    try:
        if installing:
            code = await asyncio.to_thread(proc.wait)
            st = await asyncio.to_thread(plans.status, plan_id)
            if not st.installed:
                _notify({"type": "models.signed_in", "choice": plan_id, "ok": False,
                         "message": f"Installing {p['program']} didn't finish (code {code}). Check your internet connection and try again."})
                return
            if st.signed_in:
                _notify({"type": "models.signed_in", "choice": plan_id, "ok": True, "message": st.message})
                return
            proc = await asyncio.to_thread(plans.login, plan_id)
        while time.monotonic() < deadline:
            await asyncio.sleep(2)
            st = await asyncio.to_thread(plans.status, plan_id)
            if st.signed_in:
                _notify({"type": "models.signed_in", "choice": plan_id, "ok": True,
                         "message": f"Your {p['name']} is connected."})
                return
            if proc.poll() is not None and not st.signed_in:
                _notify({"type": "models.signed_in", "choice": plan_id, "ok": False,
                         "message": st.message or "Signing in didn't finish. Try again."})
                return
        _notify({"type": "models.signed_in", "choice": plan_id, "ok": False, "message": "Signing in timed out. Try again."})
    except Exception as exc:
        _notify({"type": "models.signed_in", "choice": plan_id, "ok": False, "message": redact(str(exc))[:200]})


# ------------------------------------------------------- OpenRouter sign-in
def signin_url(port: int) -> str:
    """Start OpenRouter's PKCE sign-in; the browser comes back to this brain."""
    now = time.time()
    for n, (_, t) in list(_pending.items()):
        if now - t > SIGNIN_TTL_S:
            _pending.pop(n, None)
    nonce = secrets.token_urlsafe(16)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    _pending[nonce] = (verifier, now)
    callback = f"http://localhost:{port}/oauth/openrouter/{nonce}"
    return f"{OPENROUTER_AUTH}?" + urlencode({"callback_url": callback, "code_challenge": challenge,
                                             "code_challenge_method": "S256"})


async def finish_signin(cfg: Config, nonce: str, code: str, transport=None) -> tuple[bool, str]:
    """Exchange the code for a key, store it, and switch to OpenRouter if nothing works yet."""
    entry = _pending.pop(nonce, None)
    if not entry or time.time() - entry[1] > SIGNIN_TTL_S:
        return False, "This sign-in link has expired. Start again from Skyhand."
    if not code or len(code) > 500:
        return False, "OpenRouter did not send a sign-in code. Start again from Skyhand."
    try:
        async with httpx.AsyncClient(timeout=20, transport=transport) as c:
            r = await c.post(OPENROUTER_EXCHANGE, json={"code": code, "code_verifier": entry[0],
                                                        "code_challenge_method": "S256"})
        if r.status_code >= 400:
            return False, catalog.friendly(r.status_code, r.text, catalog.BY_ID["openrouter"])
        key = str(r.json().get("key") or "")
        if not key:
            return False, "OpenRouter did not return a key. Try again."
        keystore.set("OPENROUTER_API_KEY", key)
    except (httpx.HTTPError, ValueError, keystore.KeyStoreError) as exc:
        return False, redact(f"Sign-in failed: {exc}")[:200]
    if not current(cfg)["ready"] or catalog.choice_for(cfg.provider).id in {"fake", "openrouter"}:
        model = split_spec(cfg.provider)[1] if catalog.choice_for(cfg.provider).id == "openrouter" else ""
        save_settings({"provider": f"openrouter:{model or catalog.BY_ID['openrouter'].default_model}"}, cfg)
    return True, "Signed in with OpenRouter. Skyhand is ready."


async def handle(cfg: Config, msg: dict, port: int) -> dict | None:
    """One models.* request -> the reply message (or None if not a models message)."""
    kind = msg.get("type")
    if kind == "models.state":
        return {"type": "models.state", **(await state(cfg))}
    if kind == "models.test":
        return {"type": "models.tested", **(await test(cfg, msg))}
    if kind == "models.save":
        return {"type": "models.saved", **(await save(cfg, msg))}
    if kind == "models.forget":
        return {"type": "models.saved", **(await forget(cfg, msg))}
    if kind == "models.plan.connect":
        return {"type": "models.plan", **(await connect_plan(str(msg.get("choice", ""))))}
    if kind == "models.signin":
        if msg.get("choice", "openrouter") != "openrouter":
            raise ValueError("only OpenRouter supports sign-in")
        return {"type": "models.signin", "url": signin_url(port)}
    return None


SIGNIN_PAGE = """<!doctype html><meta charset=utf-8><title>Skyhand</title>
<style>body{{font:16px system-ui,sans-serif;display:grid;place-items:center;height:100vh;margin:0;background:#0f1015;color:#eef}}
main{{max-width:420px;padding:32px;border-radius:18px;background:#1a1b23;box-shadow:0 20px 60px #0008;text-align:center}}
b{{display:block;font-size:20px;margin-bottom:8px}}p{{color:#a9abb8;margin:0}}
i{{display:inline-grid;place-items:center;width:44px;height:44px;border-radius:50%;margin-bottom:14px;font-style:normal;
background:{color};color:#fff;font-size:22px}}</style>
<main><i>{icon}</i><b>{title}</b><p>{body}</p></main>"""


def signin_page(ok: bool, message: str) -> str:
    import html

    return SIGNIN_PAGE.format(color="#22c55e" if ok else "#ef4444", icon="✓" if ok else "!",
                              title="You're connected" if ok else "Sign-in didn't finish",
                              body=html.escape(message) + (" You can close this tab." if ok else ""))
