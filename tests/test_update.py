"""Automatic updates: only newer, only verified, never mid-task."""
from __future__ import annotations

import asyncio
import hashlib
import json

import httpx

from skyhand.desktop import update as up

INSTALLER = b"MZ fake installer bytes"


def release(version="0.3.1", sha=None, with_sums=True):
    assets = [{"name": "SkyhandSetup.exe", "browser_download_url": "https://dl.example/SkyhandSetup.exe"}]
    if with_sums:
        assets.append({"name": "SHA256SUMS.txt", "browser_download_url": "https://dl.example/SHA256SUMS.txt"})
    return {"tag_name": f"v{version}", "html_url": "https://github.com/x/y/releases/tag/v" + version,
            "draft": False, "prerelease": False, "assets": assets}, sha or hashlib.sha256(INSTALLER).hexdigest()


def transport(data, sha):
    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/releases/latest"):
            return httpx.Response(200, json=data)
        if req.url.path.endswith("SHA256SUMS.txt"):
            return httpx.Response(200, text=f"{sha}  SkyhandSetup.exe\n")
        return httpx.Response(200, content=INSTALLER)
    return httpx.MockTransport(handle)


def test_versions_and_release_parts():
    assert up.is_newer("v0.3.1", "0.3.0") and not up.is_newer("0.3.0", "0.3.0") and not up.is_newer("0.2.9", "0.3.0")
    assert not up.is_newer("0.4.0-beta", "0.3.0")  # pre-releases are never offered
    data, _ = release()
    assert up.pick_release(data).version == "0.3.1"
    assert up.pick_release({**data, "draft": True}) is None
    assert up.pick_release(release(with_sums=False)[0]) is None  # no checksums: no update
    assert up.expected_sha256("ab" * 32 + "  SkyhandSetup.exe\n") == "ab" * 32


def test_a_newer_release_is_downloaded_verified_and_waits(tmp_path):
    u = up.Updater("0.3.0", tmp_path)
    u.transport = transport(*release())
    asyncio.run(u.check())
    assert u.state["status"] == "ready" and u.state["version"] == "0.3.1"
    meta = json.loads((tmp_path / "pending.json").read_text())
    assert (tmp_path / meta["file"]).read_bytes() == INSTALLER


def test_a_download_that_does_not_match_its_checksum_is_deleted(tmp_path):
    u = up.Updater("0.3.0", tmp_path)
    data, _ = release()
    u.transport = transport(data, "0" * 64)
    asyncio.run(u.check())
    assert u.state["status"] == "error" and "checksum" in u.state["error"]
    assert not list(tmp_path.glob("*.exe")) and not (tmp_path / "pending.json").exists()


def test_same_version_is_current(tmp_path):
    u = up.Updater("0.3.1", tmp_path)
    u.transport = transport(*release())
    asyncio.run(u.check())
    assert u.state["status"] == "current" and not list(tmp_path.glob("*"))


def test_never_installs_during_a_task(tmp_path, monkeypatch):
    u = up.Updater("0.3.0", tmp_path, busy=lambda: True)
    u.transport = transport(*release())
    asyncio.run(u.check())
    ran = []
    monkeypatch.setattr(up.subprocess, "Popen", lambda *a, **k: ran.append(a))
    assert u.install() is False and ran == [] and "task" in u.state["error"]
