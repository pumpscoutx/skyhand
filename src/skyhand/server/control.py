"""Owner-only local control channel between the brain and `skyhand mcp`.

macOS/Linux: a Unix socket in ~/.skyhand (0700), so only this user can connect.
Windows: asyncio has no Unix sockets there, so the brain listens on a random
127.0.0.1 port and writes {port, token} to ~/.skyhand/control-<port>.json
(inside the user's profile, which other users cannot read). A client must send
the token as its first line before anything else is read.
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import secrets
from pathlib import Path

from ..osinfo import IS_WINDOWS


def control_dir() -> Path:
    directory = Path.home() / ".skyhand"
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def ticket_path(port: int) -> Path:
    return control_dir() / f"control-{port}.json"


@contextlib.asynccontextmanager
async def control_server(handler, port: int, socket_path=None):
    """Serve `handler(reader, writer)` for local clients until the block exits."""
    if not IS_WINDOWS:
        path = socket_path(port) if socket_path else None
        async with await asyncio.start_unix_server(handler, path):
            yield
        return

    token = secrets.token_urlsafe(32)

    async def guarded(reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), 5)
        except (TimeoutError, ConnectionError):
            writer.close()
            return
        if not hmac.compare_digest(line.strip(), token.encode()):
            writer.close()
            return
        await handler(reader, writer)

    server = await asyncio.start_server(guarded, "127.0.0.1", 0)
    ticket = ticket_path(port)
    ticket.write_text(json.dumps({"port": server.sockets[0].getsockname()[1], "token": token}))
    try:
        async with server:
            yield
    finally:
        ticket.unlink(missing_ok=True)


async def open_control(port: int, socket_path=None, limit: int = 16 << 20):
    """(reader, writer) to the running brain. Raises FileNotFoundError or
    ConnectionRefusedError when no brain is listening."""
    if not IS_WINDOWS:
        return await asyncio.open_unix_connection(socket_path(port), limit=limit)
    try:
        info = json.loads(ticket_path(port).read_text())
    except (ValueError, OSError) as exc:
        raise FileNotFoundError("no running brain") from exc
    reader, writer = await asyncio.open_connection("127.0.0.1", int(info["port"]), limit=limit)
    writer.write(info["token"].encode() + b"\n")
    return reader, writer
