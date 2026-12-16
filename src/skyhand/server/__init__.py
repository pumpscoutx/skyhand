"""WebSocket sessions and an owner-only local control channel."""

import asyncio
import json
import os
import re
import struct
from pathlib import Path

from websockets.asyncio.server import serve as listen
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response

from ..osinfo import IS_WINDOWS
from .control import control_server
from .dispatch import DryRunOnly
from .session import Session


# A Chromium extension's origin: chrome-extension://<32 letters a-p>.
EXTENSION_ORIGIN = re.compile(r"chrome-extension://[a-p]{32}")


def socket_path(port):
    directory = Path.home() / ".skyhand"
    directory.mkdir(mode=0o700, exist_ok=True)
    if IS_WINDOWS:
        # No POSIX modes or uids; the user profile is already private and the
        # control channel uses a token instead (see control.py).
        return directory / f"control-{port}.sock"
    info = directory.stat()
    if info.st_uid == os.getuid() and info.st_mode & 0o077 and not info.st_mode & 0o022:
        # Made earlier under the default umask: others could read it but never
        # write to it, so nothing can have been planted and tightening is safe.
        directory.chmod(0o700)
        info = directory.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("~/.skyhand must be private (0700)")
    return directory / f"control-{port}.sock"


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


class _QuietPreconnects:
    """Browsers open spare sockets and close them unused; that is not an error worth a traceback."""

    def filter(self, record):
        from websockets.exceptions import InvalidMessage

        exc = record.exc_info[1] if record.exc_info else None
        return not isinstance(exc, InvalidMessage)


import logging  # noqa: E402

logging.getLogger("websockets.server").addFilter(_QuietPreconnects())


def _http(status: int, body: str | bytes, ctype: str = "text/html; charset=utf-8", extra: dict | None = None) -> Response:
    data = body if isinstance(body, bytes) else body.encode("utf-8")
    headers = Headers({"Content-Type": ctype, "Content-Length": str(len(data)), "Cache-Control": "no-store",
                       "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                       "Connection": "close", **(extra or {})})
    reason = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found"}.get(status, "OK")
    return Response(status, reason, headers, data)


class Hub:
    def __init__(self, cfg, app=None):
        self.cfg = cfg
        self.sessions = set()
        self.port = 0
        self.app = app  # desktop app hooks (skyhand.desktop), when this brain belongs to the app

    async def http(self, conn, request):
        """Plain HTTP on the brain's port: the OpenRouter sign-in return and the desktop app's pages.
        Everything else continues to the WebSocket handshake."""
        path, _, query = request.path.partition("?")
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return None
        host = request.headers.get("Host", "").rsplit(":", 1)[0].lower()
        if host not in LOOPBACK_HOSTS:
            # A name that resolves to 127.0.0.1 (DNS rebinding) must not reach these pages.
            return _http(403, "forbidden", "text/plain")
        if path.startswith("/oauth/openrouter/"):
            from urllib.parse import parse_qs

            from . import models_api

            code = (parse_qs(query).get("code") or [""])[0]
            ok, message = await models_api.finish_signin(self.cfg, path.rsplit("/", 1)[-1], code)
            models_api._notify({"type": "models.signed_in", "ok": ok, "message": message})
            return _http(200 if ok else 400, models_api.signin_page(ok, message))
        if self.app is not None and (path == "/app" or path.startswith("/app/")):
            return self.app.serve_file(path, _http)
        return _http(404, "not found", "text/plain")

    async def websocket(self, ws):
        origin = ws.request.headers.get("Origin")
        if self.app is not None and ws.request.path == "/v1/app":
            await self.app.link(ws, self)
            return
        if ws.request.path == "/v1/extension":
            if not (origin and EXTENSION_ORIGIN.fullmatch(origin)):
                await ws.close(1008, "only the Skyhand extension may use /v1/extension")
                return
            from .extension import ExtensionLink

            try:
                await ExtensionLink(ws, self.cfg, port=self.port, app=self.app).run()
            except (ConnectionClosed, TimeoutError, ValueError, KeyError):
                pass
            return
        if origin is not None:
            # Only the native app (no Origin header) may open a session; a web
            # page must never reach the brain.
            await ws.close(1008, "browser origins are not allowed")
            return
        if ws.request.path != "/v1/session":
            await ws.close(1008, "expected /v1/session")
            return
        s = Session(self.cfg, ws)
        try:
            raw = await asyncio.wait_for(ws.recv(), 10)
            if not isinstance(raw, str):
                raise ValueError
            first = json.loads(raw)
            if not isinstance(first["data"], dict):
                raise ValueError
            if first["type"] != "session.create":
                raise ValueError
            await s.create(first["data"])
            self.sessions.add(s)
            async for msg in ws:
                try:
                    await s.receive(msg)
                except DryRunOnly as exc:
                    await s.emit("error", code="dry_run_only", message=str(exc))
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    AttributeError,
                    RecursionError,
                    OverflowError,
                    SyntaxError,
                    struct.error,
                    OSError,
                ):
                    await s.emit(
                        "error",
                        code="bad_event",
                        message="Invalid event or busy session",
                    )
        except (ValueError, TypeError, KeyError, IndexError, RecursionError, TimeoutError):
            await ws.close(1008, "invalid session.create or missing consent")
        except ConnectionClosed:
            pass
        finally:
            self.sessions.discard(s)
            await s.close()

    async def control(self, reader, writer):
        try:
            req = json.loads(await asyncio.wait_for(reader.readline(), 5))
            if not self.sessions:
                result = {"offline": True}
            elif len(self.sessions) > 1:
                raise ValueError("connect only one app for MCP control")
            else:
                result = {"value": await next(iter(self.sessions)).call(**req)}
        except ValueError as exc:
            result = {"error": str(exc)}
        except Exception:
            result = {"error": "control request failed"}
        try:
            writer.write(json.dumps(result).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()


async def _keep_model_warm(cfg) -> None:
    """Keep a connection to the chosen model open so the first step of a task
    doesn't pay for a fresh TLS handshake."""
    from ..providers._http import keep_warm

    def url() -> str:
        vendor = (cfg.provider or "").split(":", 1)[0]
        return cfg.base_url(vendor) if vendor and vendor != "fake" else ""

    await keep_warm(url)


def _preload_voice(cfg) -> None:
    """Load the on-device speech model in the background, so the first "talk" press is instant."""
    try:
        from ..audio.local_stt import preload

        preload(cfg.data_dir)
    except Exception:
        pass  # voice reports its own problems when used


async def serve(host, port, cfg, app=None, ready=None):
    hub = Hub(cfg, app)
    origins = [None, EXTENSION_ORIGIN]
    if app is not None:
        origins.append(re.compile(r"http://(127\.0\.0\.1|localhost):\d+"))
    async with listen(hub.websocket, host, port, max_size=8 << 20, origins=origins,
                      process_request=hub.http) as server:
        hub.port = server.sockets[0].getsockname()[1]
        if ready is not None:
            ready(hub)
        warm = asyncio.create_task(_keep_model_warm(cfg))
        asyncio.get_running_loop().run_in_executor(None, _preload_voice, cfg)
        from ..act import apps

        apps.preload()  # the Start menu's app list, for launch "Notepad"
        try:
            async with control_server(hub.control, hub.port, socket_path):
                await asyncio.Future()
        finally:
            warm.cancel()
