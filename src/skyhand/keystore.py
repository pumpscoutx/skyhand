"""API keys in the operating system's credential store.

  Windows  Credential Manager (generic credential "ai.skyhand.app/<ACCOUNT>")
  macOS    login Keychain (service "ai.skyhand.app", account <ACCOUNT>), the
           same items the Skyhand Mac app writes
  other    ~/.skyhand/keys.json, readable only by you (0600)

An account is the environment variable name the key would otherwise come
from (OPENAI_API_KEY, ...), so a key in the environment always wins and the
store is only the fallback. Values never go to config files, logs or the
command line (on macOS they reach `security` through stdin).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

SERVICE = os.environ.get("SKYHAND_KEYCHAIN_SERVICE", "ai.skyhand.app")
ACCOUNT = re.compile(r"[A-Z][A-Z0-9_]{1,63}")


class KeyStoreError(RuntimeError):
    pass


def _check(account: str) -> str:
    if not ACCOUNT.fullmatch(account or ""):
        raise KeyStoreError(f"bad key name {account!r}")
    return account


# ----------------------------------------------------------------- Windows
def _win():
    import ctypes
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
        ]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
    adv.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
    adv.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    adv.CredFree.argtypes = [ctypes.c_void_p]
    return ctypes, CREDENTIAL, adv


CRED_TYPE_GENERIC, CRED_PERSIST_LOCAL_MACHINE, ERROR_NOT_FOUND = 1, 2, 1168


def _win_target(account: str) -> str:
    return f"{SERVICE}/{account}"


def _win_get(account: str) -> str | None:
    ctypes, CREDENTIAL, adv = _win()
    out = ctypes.POINTER(CREDENTIAL)()
    if not adv.CredReadW(_win_target(account), CRED_TYPE_GENERIC, 0, ctypes.byref(out)):
        return None
    try:
        c = out.contents
        return bytes(c.CredentialBlob[: c.CredentialBlobSize]).decode("utf-8")
    finally:
        adv.CredFree(out)


def _win_set(account: str, value: str) -> None:
    ctypes, CREDENTIAL, adv = _win()
    blob = value.encode("utf-8")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    cred = CREDENTIAL()
    cred.Type = CRED_TYPE_GENERIC
    cred.TargetName = _win_target(account)
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = account
    if not adv.CredWriteW(ctypes.byref(cred), 0):
        raise KeyStoreError(f"Credential Manager refused the key (error {ctypes.get_last_error()})")


def _win_delete(account: str) -> None:
    ctypes, _, adv = _win()
    if not adv.CredDeleteW(_win_target(account), CRED_TYPE_GENERIC, 0) and ctypes.get_last_error() != ERROR_NOT_FOUND:
        raise KeyStoreError(f"Credential Manager could not remove the key (error {ctypes.get_last_error()})")


# ------------------------------------------------------------------- macOS
def _mac_get(account: str) -> str | None:
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", account, "-w"],
                       capture_output=True, text=True, timeout=10)
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def _mac_set(account: str, value: str) -> None:
    if any(c in value for c in "\n\r\"\\"):
        raise KeyStoreError("that key has characters the Keychain helper cannot take")
    # `security -i` reads its commands from stdin, so the key never shows in `ps`.
    cmd = f'add-generic-password -U -s {SERVICE} -a {account} -w "{value}"\n'
    r = subprocess.run(["/usr/bin/security", "-i"], input=cmd, capture_output=True, text=True, timeout=10)
    if r.returncode != 0 or "error" in (r.stderr or "").lower():
        raise KeyStoreError("the Keychain refused the key")


def _mac_delete(account: str) -> None:
    subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", SERVICE, "-a", account],
                   capture_output=True, timeout=10)


# -------------------------------------------------------------------- file
def _file() -> Path:
    return Path.home() / ".skyhand" / "keys.json"


def _file_load() -> dict[str, str]:
    try:
        return json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}


def _file_save(data: dict[str, str]) -> None:
    p = _file()
    p.parent.mkdir(mode=0o700, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(data, fh)
    os.replace(tmp, p)


# --------------------------------------------------------------------- api
def backend_name() -> str:
    if os.environ.get("SKYHAND_KEYSTORE") == "file":
        return "file"
    return {"win32": "Windows Credential Manager", "darwin": "macOS Keychain"}.get(sys.platform, "file")


def get(account: str) -> str | None:
    _check(account)
    try:
        b = backend_name()
        if b == "file":
            return _file_load().get(account) or None
        return (_win_get if sys.platform == "win32" else _mac_get)(account) or None
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return None


def set(account: str, value: str) -> None:  # noqa: A001 - mirrors get/delete
    _check(account)
    value = (value or "").strip()
    if not value or len(value) > 4096 or any(ord(c) < 32 for c in value):
        raise KeyStoreError("that does not look like an API key")
    b = backend_name()
    if b == "file":
        data = _file_load()
        data[account] = value
        _file_save(data)
    elif sys.platform == "win32":
        _win_set(account, value)
    else:
        _mac_set(account, value)


def delete(account: str) -> None:
    _check(account)
    b = backend_name()
    if b == "file":
        data = _file_load()
        if data.pop(account, None) is not None:
            _file_save(data)
    elif sys.platform == "win32":
        _win_delete(account)
    else:
        _mac_delete(account)


def has(account: str) -> bool:
    return get(account) is not None


def hint(value: str | None) -> str:
    """A key as the UI may show it: last four characters only."""
    return f"…{value[-4:]}" if value and len(value) >= 12 else ("saved" if value else "")
