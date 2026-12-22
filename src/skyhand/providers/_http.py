"""Small shared HTTP helpers for adapters (httpx only, no vendor SDKs)."""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

import httpx

from ..redact import redact
from .base import ProviderError, StreamTiming

DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)
# A new HTTPS connection can stall for seconds when a packet is lost: Windows
# resends a lost SYN after 3 s, and on networks with a smaller path MTU than the
# adapter's (common with PPPoE and tunnels) the server's first full-size packets
# are dropped until a resend, so the TLS handshake with Cloudflare-fronted model
# APIs takes ~3.4 s every time. The first limit must outlast those stalls: a
# shorter one aborts a handshake that was about to finish and pays the stall
# again on the retry (2.5 s + 3.4 s). Later limits are for real outages.
CONNECT_STEPS = (4.5, 8.0, 12.0)
# Keep connections to the model open between tasks: a cold one costs a TLS
# handshake (and, on a lossy network, seconds) on the first turn of every task.
LIMITS = httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=300.0)
USER_AGENT = "skyhand/0.1"
try:  # HTTP/2 runs parallel requests (speech, planner, checks) over one warm connection
    import h2  # noqa: F401

    HTTP2 = True
except ImportError:
    HTTP2 = False

# base URL -> (event loop, pooled client). An httpx.AsyncClient belongs to
# the loop that first used it (its pool holds loop-owned sockets and locks),
# so a client from a finished loop must never be handed to the next one: the
# CLI runs several asyncio.run() blocks in one process.
_clients: dict[str, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}


def client(base_url: str = "") -> httpx.AsyncClient:
    """One pooled client per base URL and event loop so TLS sessions are reused."""
    loop = asyncio.get_running_loop()
    entry = _clients.get(base_url)
    if entry is None or entry[0] is not loop or entry[1].is_closed:
        c = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, headers={"user-agent": USER_AGENT}, limits=LIMITS, http2=HTTP2)
        _clients[base_url] = (loop, c)
    else:
        c = entry[1]
    return c


async def warm(base_url: str) -> None:
    """Open the pooled connection to this address now (one HEAD request, no model call), so the first real
    request doesn't pay for the connection and TLS setup."""
    if not base_url.startswith("https://"):
        return
    try:
        await client(base_url).head(base_url, timeout=5.0)
    except Exception:
        pass


async def aclose_all() -> None:
    """Close this loop's pooled clients. Clients from another loop cannot be
    closed safely from here; they are dropped and reclaimed by the GC."""
    loop = asyncio.get_running_loop()
    for key in [k for k, (owner, _) in _clients.items() if owner is loop]:
        await _clients.pop(key)[1].aclose()


def _safe_error_text(body: bytes, limit: int = 400) -> str:
    """Error message only, with credentials scrubbed. Drops account ids and
    other echoed fields; keeps the error code when the body has one."""
    text = body.decode("utf-8", "replace")
    try:
        data = json.loads(text)
        err = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(err, list) and err and isinstance(err[0], dict):
            err = err[0].get("error", err[0])
        if isinstance(err, dict):
            text = str(err.get("message") or err.get("type") or err.get("status") or err)
            code = err.get("code") or err.get("status")
            if isinstance(code, (str, int)) and str(code) not in text:
                text = f"{code}: {text}"
        else:
            text = str(err)
    except (ValueError, AttributeError):
        pass
    # Scrub before cutting, so a key is never left half-visible at the limit.
    return redact(text)[:limit]


def _timeout(connect: float) -> httpx.Timeout:
    return httpx.Timeout(connect=connect, read=DEFAULT_TIMEOUT.read, write=DEFAULT_TIMEOUT.write, pool=DEFAULT_TIMEOUT.pool)


async def prewarm(base_url: str) -> float | None:
    """Open (or refresh) the pooled connection to `base_url` ahead of the first model call.
    Returns how long it took in ms, or None if the server could not be reached."""
    if not base_url.startswith(("https://", "http://")):
        return None
    import time

    c = client(base_url)
    t0 = time.perf_counter()
    for connect in CONNECT_STEPS:
        try:
            await c.head(base_url.rstrip("/") + "/", timeout=_timeout(connect))
            return (time.perf_counter() - t0) * 1000
        except httpx.ConnectTimeout:
            continue
        except httpx.HTTPError:
            return None
    return None


async def keep_warm(base_url_fn, every_s: float = 45.0, look_s: float = 1.0) -> None:
    """Keep a connection to the current model open (long-running brains). A
    model connected in Settings is warmed at once, not at the next refresh,
    so a new user's first request doesn't pay for the handshake."""
    import time

    last_url, last_t = None, 0.0
    while True:
        try:
            url = base_url_fn()
            if url and (url != last_url or time.monotonic() - last_t >= every_s):
                last_url, last_t = url, time.monotonic()
                await prewarm(url)
        except Exception:
            pass
        await asyncio.sleep(look_s)


async def _sse_data(resp: httpx.Response) -> AsyncIterator[str | None]:
    """Mark event boundaries with None, including a missing final blank line."""
    done = False
    async for line in resp.aiter_lines():
        # After [DONE], keep reading to the end of the body (a few bytes): a
        # response closed half-read takes its connection down with it, and the
        # next model call would pay for a new TLS handshake.
        if done:
            continue
        if not line:
            yield None
        elif line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                done = True
                continue
            if data:
                yield data
    yield None


async def sse_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timing: StreamTiming | None = None,
    base_url: str = "",
) -> AsyncIterator[dict[str, Any]]:
    """POST `payload` and yield each SSE `data:` JSON object as it arrives."""
    c = client(base_url)
    for i, connect in enumerate(CONNECT_STEPS):
        # Nothing has been sent when connecting times out, so a retry cannot repeat a request.
        stream = c.stream("POST", url, headers=headers, json=payload, timeout=_timeout(connect))
        try:
            resp = await stream.__aenter__()
            break
        except httpx.ConnectTimeout:
            if i == len(CONNECT_STEPS) - 1:
                raise
    try:
        if timing:
            timing.mark_headers()
        if resp.status_code >= 400:
            body = await resp.aread()
            raise ProviderError(f"HTTP {resp.status_code} from {httpx.URL(url).host}: {_safe_error_text(body)}")
        pending: list[str] = []
        async for data in _sse_data(resp):
            if data is None:
                if not pending:
                    continue
                raw = "\n".join(pending)
                pending.clear()
            elif pending:
                pending.append(data)
                continue
            else:
                # Some compatible servers omit separators between complete objects.
                raw = data
            try:
                event = json.loads(raw)
            except json.JSONDecodeError as exc:
                # Only an incomplete first line can continue after a newline.
                if data is not None and exc.pos == len(raw):
                    pending.append(data)
                continue
            if isinstance(event, dict):
                yield event
    finally:
        await stream.__aexit__(None, None, None)


_END = object()


async def hedged_sse_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timing: StreamTiming | None = None,
    base_url: str = "",
    hedge_after: float = 2.0,
) -> AsyncIterator[dict[str, Any]]:
    """Like sse_json, but if nothing has arrived after `hedge_after` seconds a
    second identical request is sent and whichever answers first is used.

    Only for requests without side effects (a model call): the slower one is
    cancelled, at the cost of a few tokens. It cuts the multi-second stalls a
    lost packet or a slow server instance cause on some networks."""
    queues: list[asyncio.Queue] = []
    tasks: list[asyncio.Task] = []
    arrived = asyncio.Event()

    def start() -> None:
        q: asyncio.Queue = asyncio.Queue()

        async def pump() -> None:
            try:
                async for ev in sse_json(url, headers=headers, payload=payload, base_url=base_url):
                    await q.put(ev)
                    arrived.set()
                await q.put(_END)
            except BaseException as exc:  # noqa: BLE001 - handed to the reader
                await q.put(exc)
            arrived.set()

        queues.append(q)
        tasks.append(asyncio.create_task(pump()))

    start()
    winner: asyncio.Queue | None = None
    try:
        try:
            await asyncio.wait_for(arrived.wait(), timeout=hedge_after)
        except asyncio.TimeoutError:
            start()
        while winner is None:
            await arrived.wait()
            arrived.clear()
            failed = 0
            for q in queues:
                if q.empty():
                    continue
                if isinstance(q._queue[0], BaseException):  # an attempt that failed: wait for the other
                    failed += 1
                    continue
                winner = q
                break
            if winner is None and failed == len(queues):
                raise queues[0].get_nowait()
        for q, task in zip(queues, tasks):
            if q is not winner:
                task.cancel()
        if timing:
            timing.mark_headers()
        while True:
            ev = await winner.get()
            if ev is _END:
                return
            if isinstance(ev, BaseException):
                raise ev
            yield ev
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def post_json(
    url: str, *, headers: dict[str, str], payload: dict[str, Any], base_url: str = "", timeout: float | None = None
) -> dict[str, Any]:
    c = client(base_url)
    resp = await c.post(url, headers=headers, json=payload, timeout=timeout or DEFAULT_TIMEOUT)
    if resp.status_code >= 400:
        raise ProviderError(f"HTTP {resp.status_code} from {httpx.URL(url).host}: {_safe_error_text(resp.content)}")
    return resp.json()
