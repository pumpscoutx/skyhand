"""Automatic updates for the installed Windows app.

Releases are published on GitHub (the public download repository) with two
files the updater relies on:

  SkyhandSetup.exe   the installer (a stable name: "latest" always points at it)
  SHA256SUMS.txt     "<sha256>  <file name>" per file of the release

The app checks a few seconds after it starts and then every few hours. A newer
version is downloaded in the background and verified against SHA256SUMS.txt;
an installer whose checksum is missing or wrong is deleted, never run. A
verified update installs when you click "Update now", or by itself the next
time Skyhand starts. Never while a task is running.

The installer runs silently, closes Skyhand, replaces the files and starts
Skyhand again (installer.iss: the [Run] entry for silent installs). Settings,
keys and history live in ~/.skyhand and are untouched.

Environment: SKYHAND_UPDATE_REPO=owner/name to follow another repository (a fork),
SKYHAND_NO_UPDATE=1 to turn checking off entirely.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

REPO = "pumpscoutx/skyhand-app"
INSTALLER = "SkyhandSetup.exe"
SUMS = "SHA256SUMS.txt"
FIRST_CHECK_S = 20  # after start: let Skyhand settle first
EVERY_S = 6 * 3600
MAX_BYTES = 300 * 1024 * 1024
SILENT_ARGS = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"]


def repo() -> str:
    r = os.environ.get("SKYHAND_UPDATE_REPO", "").strip()
    return r if re.fullmatch(r"[\w.-]+/[\w.-]+", r) else REPO


def parse_version(s: str) -> tuple[int, ...] | None:
    """'v0.3.1' or '0.3.1' -> (0, 3, 1); pre-releases ('0.4.0-beta') are not offered."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (s or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    return bool(a and b and a > b)


@dataclass
class Release:
    version: str
    installer_url: str
    sums_url: str
    page_url: str


def pick_release(data: dict) -> Release | None:
    """The parts of a GitHub 'latest release' answer the updater needs, or None."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    version = str(data.get("tag_name") or "").lstrip("v")
    if not parse_version(version):
        return None
    assets = {a.get("name"): a.get("browser_download_url") for a in data.get("assets") or [] if isinstance(a, dict)}
    inst, sums = assets.get(INSTALLER), assets.get(SUMS)
    if not (isinstance(inst, str) and isinstance(sums, str) and inst.startswith("https://") and sums.startswith("https://")):
        return None
    return Release(version, inst, sums, str(data.get("html_url") or ""))


def expected_sha256(sums_text: str, name: str = INSTALLER) -> str | None:
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].lstrip("*") == name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    return None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Updater:
    """Checks, downloads and verifies in the background; installs on request or at start."""

    def __init__(self, current: str, folder: Path, on_change=None, enabled=lambda: True, busy=lambda: False):
        self.current = current
        self.folder = folder  # where a verified installer waits (~/.skyhand/updates)
        self.on_change = on_change or (lambda: None)
        self.enabled = enabled
        self.busy = busy
        self.state: dict = {"status": "idle", "version": "", "error": "", "checked": 0}
        self._task: asyncio.Task | None = None
        self.transport = None  # tests: an httpx transport instead of the internet

    # -------------------------------------------------------------- state
    def _set(self, **kw) -> None:
        self.state.update(kw)
        self.on_change()

    def _pending(self) -> tuple[str, Path] | None:
        """A verified installer for a newer version, downloaded earlier."""
        meta = self.folder / "pending.json"
        try:
            d = json.loads(meta.read_text(encoding="utf-8"))
            path = self.folder / d["file"]
            if is_newer(d["version"], self.current) and path.is_file() and sha256_file(path) == d["sha256"]:
                return d["version"], path
        except (OSError, KeyError, ValueError, TypeError):
            pass
        return None

    def clear(self) -> None:
        for p in self.folder.glob("*"):
            try:
                p.unlink()
            except OSError:
                pass

    # ---------------------------------------------------------------- run
    def start(self) -> None:
        if os.environ.get("SKYHAND_NO_UPDATE") == "1" or self._task:
            return
        pending = self._pending()
        if pending is None:
            self.clear()  # leftovers from an older version, or a download that never finished
        elif self.enabled() and not self.busy():
            self.state.update(status="ready", version=pending[0])
            self.install()  # downloaded last time: install now, at start, before any task
            return
        else:
            self.state.update(status="ready", version=pending[0])
        self._task = asyncio.ensure_future(self._loop())

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_CHECK_S)
        while True:
            if self.enabled():
                await self.check()
            await asyncio.sleep(EVERY_S)

    async def check(self) -> None:
        """Look for a newer release; download and verify it when there is one."""
        if self.state["status"] in {"checking", "downloading", "installing"}:
            return
        if self.state["status"] == "ready":
            return
        import httpx

        self._set(status="checking", error="")
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=True, transport=self.transport,
                                         headers={"Accept": "application/vnd.github+json",
                                                  "User-Agent": f"Skyhand/{self.current}"}) as http:
                r = await http.get(f"https://api.github.com/repos/{repo()}/releases/latest")
                if r.status_code == 404:  # no release published yet
                    return self._set(status="current", checked=time.time())
                r.raise_for_status()
                rel = pick_release(r.json())
                if rel is None or not is_newer(rel.version, self.current):
                    return self._set(status="current", checked=time.time())
                self._set(status="downloading", version=rel.version)
                sums = await http.get(rel.sums_url)
                sums.raise_for_status()
                want = expected_sha256(sums.text)
                if not want:
                    raise ValueError("the release has no checksum for the installer")
                self.folder.mkdir(parents=True, exist_ok=True)
                part = self.folder / f"SkyhandSetup-{rel.version}.part"
                size = 0
                with open(part, "wb") as f:
                    async with http.stream("GET", rel.installer_url) as dl:
                        dl.raise_for_status()
                        async for chunk in dl.aiter_bytes(1 << 16):
                            size += len(chunk)
                            if size > MAX_BYTES:
                                raise ValueError("the installer is larger than expected")
                            f.write(chunk)
            if sha256_file(part) != want:
                part.unlink(missing_ok=True)
                raise ValueError("the download didn't match its checksum, so it was deleted")
            final = part.with_suffix(".exe")
            part.replace(final)
            (self.folder / "pending.json").write_text(
                json.dumps({"version": rel.version, "file": final.name, "sha256": want}), encoding="utf-8")
            self._set(status="ready", checked=time.time())
        except Exception as exc:
            self._set(status="error", error=_plain(exc), checked=time.time())

    def install(self) -> bool:
        """Run the verified installer silently (it closes and restarts Skyhand)."""
        pending = self._pending()
        if pending is None:
            self._set(status="error", error="The update isn't downloaded yet.")
            return False
        if self.busy():
            self._set(error="Skyhand is working on a task. Update when it's done.")
            return False
        if sys.platform != "win32":
            return False
        self._set(status="installing", error="")
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP: outlives Skyhand
        try:
            subprocess.Popen([str(pending[1]), *SILENT_ARGS], creationflags=flags, close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            self._set(status="error", error=_plain(exc))
            return False
        (self.folder / "pending.json").unlink(missing_ok=True)  # never twice; the next start cleans up
        return True


def _plain(exc: Exception) -> str:
    s = str(exc) or type(exc).__name__
    if "ConnectError" in type(exc).__name__ or "getaddrinfo" in s:
        return "No internet connection."
    return s[:200]
