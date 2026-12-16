"""Native messaging host "ai.skyhand.brain": the extension finds Skyhand by itself.

Chrome, Edge and Brave start this program when the Skyhand extension calls
chrome.runtime.sendNativeMessage("ai.skyhand.brain", {type: "connect"}). It
makes sure a brain is listening on this computer (starting the Skyhand app, or
`skyhand serve` where there is no app, when none is), then answers with the
brain's address and pairing code. Only the Skyhand extension's id is listed in
the host manifest, so no other extension or web page can ask.

`skyhand setup` registers it: a manifest under ~/.skyhand/native/ plus, per
browser, the HKCU registry key (Windows) or the NativeMessagingHosts folder
(macOS, Linux).
"""
from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

HOST_NAME = "ai.skyhand.brain"
EXTENSION_ID = "ldajdphlfghpmokgdjpckgljancdjpfm"  # fixed by "key" in extension/manifest.json
DEFAULT_PORT = 8765

BROWSERS_WIN = {
    "Chrome": r"Software\Google\Chrome\NativeMessagingHosts",
    "Edge": r"Software\Microsoft\Edge\NativeMessagingHosts",
    "Brave": r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts",
    "Chromium": r"Software\Chromium\NativeMessagingHosts",
}
BROWSERS_MAC = {
    "Chrome": "Google/Chrome", "Edge": "Microsoft Edge", "Brave": "BraveSoftware/Brave-Browser", "Chromium": "Chromium",
}
BROWSERS_LINUX = {
    "Chrome": ".config/google-chrome", "Edge": ".config/microsoft-edge", "Brave": ".config/BraveSoftware/Brave-Browser",
    "Chromium": ".config/chromium",
}


# ------------------------------------------------------------------ protocol
def read_message(stream) -> dict | None:
    raw = stream.read(4)
    if len(raw) < 4:
        return None
    (n,) = struct.unpack("<I", raw)
    if n > 1 << 20:
        return None
    return json.loads(stream.read(n).decode("utf-8"))


def write_message(stream, msg: dict) -> None:
    data = json.dumps(msg).encode("utf-8")
    stream.write(struct.pack("<I", len(data)) + data)
    stream.flush()


def _listening(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def _start_brain(port: int) -> None:
    """Start the brain detached, so it outlives this short-lived host."""
    if sys.platform == "win32":
        # The app: tray icon + brain. pythonw has no console window.
        from ..frozen import FROZEN, app_exe

        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe")
        argv = ([str(app_exe()), "--background", "--port", str(port)] if FROZEN else
                [str(pyw if pyw.exists() else exe), "-m", "skyhand", "app", "--background", "--port", str(port)])
        flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW
        try:
            subprocess.Popen(argv, creationflags=flags | 0x01000000, close_fds=True,  # BREAKAWAY_FROM_JOB
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:  # the browser's job object forbids breakaway
            subprocess.Popen(argv, creationflags=flags, close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        from ..frozen import FROZEN, brain_exe

        log = Path.home() / ".skyhand" / "brain.log"
        argv = ([str(brain_exe()), "serve", "--port", str(port)] if FROZEN else
                [sys.executable, "-m", "skyhand", "serve", "--port", str(port)])
        with open(log, "ab") as out:
            subprocess.Popen(argv, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=out, stderr=out, close_fds=True)


UPDATE_MARKER = ".updating"  # the installer's, in the app folder, while it replaces the files
UPDATE_STALE_S = 15 * 60  # a marker left by an installer that crashed stops counting


def updating(folder: Path | None = None) -> bool:
    """The installer is replacing Skyhand's files: starting the app now would lock
    them again (the extension retries every second or two)."""
    if folder is None:
        from ..frozen import FROZEN, app_exe

        if not FROZEN:
            return False
        folder = Path(app_exe()).parent
    try:
        return time.time() - (folder / UPDATE_MARKER).stat().st_mtime < UPDATE_STALE_S
    except OSError:
        return False


def handle(msg: dict, port: int = DEFAULT_PORT, wait_s: float = 15.0, start=_start_brain,
           is_updating=updating) -> dict:
    if not isinstance(msg, dict) or msg.get("type") != "connect":
        return {"type": "error", "error": "unknown request"}
    from .extension import pairing_token

    if not _listening(port):
        if is_updating():
            return {"type": "error", "error": "Skyhand is updating. It reconnects when the update finishes."}
        try:
            start(port)
        except OSError as exc:
            return {"type": "error", "error": f"Could not start Skyhand: {exc}"}
        end = time.monotonic() + wait_s
        while not _listening(port):
            if time.monotonic() > end:
                return {"type": "error", "error": "Skyhand is starting but did not answer in time. Try again."}
            time.sleep(0.2)
    return {"type": "connect.ok", "url": f"ws://127.0.0.1:{port}/v1/extension", "token": pairing_token()}


def main() -> int:
    """Entry point Chrome runs (skyhand-native-host). One request, one answer."""
    if sys.platform == "win32":
        import msvcrt

        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    try:
        msg = read_message(sys.stdin.buffer)
        port = int(os.environ.get("SKYHAND_PORT", DEFAULT_PORT))
        write_message(sys.stdout.buffer, handle(msg or {}, port))
    except Exception as exc:  # never a traceback on Chrome's pipe
        try:
            write_message(sys.stdout.buffer, {"type": "error", "error": str(exc)[:200]})
        except Exception:
            pass
        return 1
    return 0


# ------------------------------------------------------------------ install
def host_program() -> Path:
    """The executable Chrome runs. On Windows it must be a real .exe (a .bat drops the pipe)."""
    from ..frozen import FROZEN, host_exe

    if FROZEN:
        return host_exe()
    scripts = Path(sys.executable).parent
    if sys.platform == "win32":
        for d in (scripts, scripts / "Scripts"):
            p = d / "skyhand-native-host.exe"
            if p.exists():
                return p
        raise FileNotFoundError("skyhand-native-host.exe is missing: reinstall Skyhand (pip install -e .)")
    p = Path.home() / ".skyhand" / "native" / "skyhand-native-host"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m skyhand.server.nativehost "$@"\n')
    p.chmod(0o755)
    return p


def manifest(program: Path, extension_ids: list[str]) -> dict:
    return {"name": HOST_NAME, "description": "Skyhand: connects the browser extension to Skyhand on this computer",
            "path": str(program), "type": "stdio",
            "allowed_origins": [f"chrome-extension://{i}/" for i in extension_ids]}


def install(extension_ids: list[str] | None = None) -> list[str]:
    """Register the host for every supported browser. Returns what was done, in words."""
    ids = list(dict.fromkeys([EXTENSION_ID, *(extension_ids or [])]))
    program = host_program()
    data = json.dumps(manifest(program, ids), indent=2)
    done = []
    if sys.platform == "win32":
        import winreg

        mpath = Path.home() / ".skyhand" / "native" / f"{HOST_NAME}.json"
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(data, encoding="utf-8")
        for name, key in BROWSERS_WIN.items():
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{key}\{HOST_NAME}") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(mpath))
            done.append(f"{name}: registered")
    else:
        base = Path.home() / ("Library/Application Support" if sys.platform == "darwin" else "")
        table = BROWSERS_MAC if sys.platform == "darwin" else BROWSERS_LINUX
        for name, rel in table.items():
            d = base / rel / "NativeMessagingHosts"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{HOST_NAME}.json").write_text(data)
            done.append(f"{name}: registered")
    return done


def uninstall() -> list[str]:
    done = []
    if sys.platform == "win32":
        import winreg

        for name, key in BROWSERS_WIN.items():
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"{key}\{HOST_NAME}")
                done.append(f"{name}: removed")
            except FileNotFoundError:
                pass
        (Path.home() / ".skyhand" / "native" / f"{HOST_NAME}.json").unlink(missing_ok=True)
    else:
        base = Path.home() / ("Library/Application Support" if sys.platform == "darwin" else "")
        table = BROWSERS_MAC if sys.platform == "darwin" else BROWSERS_LINUX
        for name, rel in table.items():
            p = base / rel / "NativeMessagingHosts" / f"{HOST_NAME}.json"
            if p.exists():
                p.unlink()
                done.append(f"{name}: removed")
    return done


if __name__ == "__main__":
    raise SystemExit(main())
