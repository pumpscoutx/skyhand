"""Local WebSocket plumbing for tests that works on macOS, Linux and Windows.

On POSIX these are websockets' own unix_serve/unix_connect over a socket file.
Windows asyncio has no Unix sockets, so the same calls serve on a random
127.0.0.1 port instead, keyed by the "path" the test made up.
"""
from __future__ import annotations

import sys
import tempfile
from urllib.parse import urlsplit, urlunsplit

if sys.platform != "win32":
    from websockets.asyncio.client import unix_connect
    from websockets.asyncio.server import unix_serve

    def TemporaryDirectory(dir=None):  # noqa: N802  short paths: AF_UNIX limits them
        return tempfile.TemporaryDirectory(dir=dir)

else:
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve

    _ports: dict[str, int] = {}

    def TemporaryDirectory(dir=None):  # noqa: N802, ARG001  "/tmp" does not exist on Windows
        return tempfile.TemporaryDirectory()

    class unix_serve:  # noqa: N801  same name and shape as the websockets helper
        def __init__(self, handler, path, **kw):
            self.handler, self.path, self.kw = handler, path, kw
            self.server = None

        async def __aenter__(self):
            self.server = await serve(self.handler, "127.0.0.1", 0, **self.kw)
            _ports[self.path] = self.server.sockets[0].getsockname()[1]
            return self.server

        async def __aexit__(self, *exc):
            _ports.pop(self.path, None)
            self.server.close()
            await self.server.wait_closed()

    def unix_connect(path, uri="ws://localhost/", **kw):
        parts = urlsplit(uri)
        return connect(urlunsplit(parts._replace(netloc=f"127.0.0.1:{_ports[path]}")), **kw)
