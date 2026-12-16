"""Minimal Chrome DevTools Protocol client: one browser-level WebSocket,
flat sessions per tab, safe to call from several threads.

Synchronous on purpose: the capture loop runs on a thread and executor
backends post events synchronously, so both can share one connection.
"""
from __future__ import annotations

import itertools
import json
import threading
from typing import Any, Callable


class CDPError(RuntimeError):
    pass


class CDP:
    def __init__(self, ws_url: str, timeout: float = 10.0):
        from websockets.sync.client import connect

        # Chrome only accepts DevTools connections from its own host; no Origin.
        self.ws = connect(ws_url, max_size=64 << 20, open_timeout=timeout, origin=None,
                          compression=None)
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._pending: dict[int, tuple[threading.Event, dict]] = {}
        self._listeners: list[Callable[[str, dict, str | None], None]] = []
        self.closed = False
        self._reader = threading.Thread(target=self._read, name="skyhand-cdp", daemon=True)
        self._reader.start()

    def on_event(self, fn: Callable[[str, dict, str | None], None]) -> None:
        """fn(method, params, session_id) for every event Chrome sends."""
        self._listeners.append(fn)

    def _read(self) -> None:
        try:
            for raw in self.ws:
                msg = json.loads(raw)
                if "id" in msg:
                    slot = self._pending.pop(msg["id"], None)
                    if slot:
                        slot[1].update(msg)
                        slot[0].set()
                    continue
                for fn in list(self._listeners):
                    try:
                        fn(msg.get("method", ""), msg.get("params") or {}, msg.get("sessionId"))
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            self.closed = True
            for done, box in list(self._pending.values()):
                box["error"] = {"message": "browser connection closed"}
                done.set()
            self._pending.clear()

    def send(self, method: str, params: dict | None = None, session: str | None = None,
             timeout: float = 15.0) -> dict[str, Any]:
        if self.closed:
            raise CDPError("browser connection closed (was the browser quit?)")
        msg_id = next(self._ids)
        done, box = threading.Event(), {}
        self._pending[msg_id] = (done, box)
        msg: dict[str, Any] = {"id": msg_id, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        with self._lock:
            self.ws.send(json.dumps(msg))
        if not done.wait(timeout):
            self._pending.pop(msg_id, None)
            raise CDPError(f"{method} timed out after {timeout:g}s (is the window minimized?)")
        if "error" in box:
            raise CDPError(f"{method}: {box['error'].get('message', box['error'])}")
        return box.get("result", {})

    def close(self) -> None:
        self.closed = True
        try:
            self.ws.close()
        except Exception:
            pass
