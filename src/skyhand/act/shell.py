"""Commands run directly in a folder of the user's, instead of typed into a terminal window by sight.

`run "command"` or `run "command" in "folder"`. The command runs in PowerShell (Windows) or sh, in that
folder, and its output comes back as text. Rules, none naming a program or a site:
- only folders of the user's: inside their home folder or on another drive, never system folders;
- what can't be taken back or reaches outside this PC (deleting, moving, overwriting, installing,
  sending) runs only when the request itself asks for that kind of change;
- what changes the PC itself (disks, the registry, security, admin rights, shutting down, running text
  fetched from the internet) never runs.
"""
from __future__ import annotations

import asyncio
import os
import queue
import re
import subprocess
import threading
import time
import sys
from pathlib import Path

LINE = re.compile(r'^\s*run\s+"(.+?)"(?:\s+in\s+"?(.+?)"?)?\s*$', re.I | re.S)
TIMEOUT_S = 120.0
OUTPUT_MAX = 2000

NEVER = re.compile(
    r"\b(format(?![-\w])|format-volume|diskpart|bcdedit|reg(?:\.exe)?\s+(?:add|delete|import)|set-itemproperty\s+.*hk(?:lm|cu)|"
    r"remove-itemproperty|set-executionpolicy|shutdown|stop-computer|restart-computer|logoff|cipher\s+/w|takeown|icacls|"
    r"netsh|set-mppreference|add-mppreference|schtasks|new-service|sc(?:\.exe)?\s+(?:create|delete|config)|"
    r"invoke-expression|iex|runas|vssadmin|wbadmin|mountvol|attrib\s+.*\+s|bitsadmin|certutil)\b"
    r"|-verb\s+runas|\|\s*(?:sh|bash|iex|powershell|pwsh|cmd)\b|\bdownloadstring\b|\bencodedcommand\b|\s-enc\s",
    re.I)
KINDS = {
    "delete": (re.compile(r"\b(remove-item|rm|rmdir|rd|del|erase|clear-content|clear-recyclebin|git\s+(?:clean|rm)|"
                          r"git\s+reset\s+--hard|unlink|shred)\b", re.I),
               re.compile(r"\b(delete|remove|clean|clear|erase|wipe|trash|get rid|empty)\b", re.I)),
    "move": (re.compile(r"\b(move-item|mv|move|ren|rename|rename-item)\b", re.I),
             re.compile(r"\b(move|rename|organi[sz]e|sort|put|tidy|reorgani[sz]e|file (?:them|it) )\b", re.I)),
    "install": (re.compile(r"\b(install|uninstall|winget|choco|scoop|msiexec|add-appxpackage|npm\s+(?:i|install|add)|"
                           r"pip3?\s+install|cargo\s+install|apt|brew)\b", re.I),
                re.compile(r"\b(install|uninstall|set up|setup|update|upgrade)\b", re.I)),
    "send": (re.compile(r"\b(git\s+push|publish|deploy|scp|ftp|send-mailmessage|curl\s+.*(?:-d|--data|-F|--form|-T|"
                        r"--upload|-X\s*(?:POST|PUT|DELETE|PATCH))|invoke-(?:webrequest|restmethod)\s+.*-method\s+(?:post|put|delete|patch))\b", re.I),
             re.compile(r"\b(push|upload|send|publish|deploy|post|share)\b", re.I)),
    "overwrite": (re.compile(r"(?:^|\s)-y(?:\s|$)|\s-force\b|\s/y\b", re.I),
                  re.compile(r"\b(overwrite|replace|in place|same file|update the file|edit the file|save over)\b", re.I)),
}
SYSTEM_DIRS = ("windows", "program files", "program files (x86)", "programdata", "$recycle.bin", "system volume information",
               "recovery", "boot")


def home() -> Path:
    return Path(os.path.expanduser("~")).resolve()


KNOWN = {"home": "", "my folder": "", "user folder": "", "downloads": "Downloads", "documents": "Documents",
         "desktop": "Desktop", "pictures": "Pictures", "music": "Music", "videos": "Videos"}


def folder_of(text: str | None) -> tuple[Path | None, str]:
    """'Downloads', '~/x', 'C:\\work\\site', 'Documents/notes' -> the folder, or (None, why)."""
    raw = (text or "").strip().strip("'\"")
    h = home()
    if raw in ("", ".", "here", "this folder", "the folder", "current folder"):
        front = folder_in_front()
        return (front, "") if front is not None and not not_theirs(front) else (h, "")
    key = raw.lower().rstrip("/\\")
    if key in KNOWN:
        p = h / KNOWN[key]
    else:
        first, _, rest = raw.replace("\\", "/").partition("/")
        if first.lower() in KNOWN and not re.match(r"^[a-z]:", raw, re.I):
            p = h / KNOWN[first.lower()] / rest
        else:
            p = Path(os.path.expandvars(os.path.expanduser(raw)))
            if not p.is_absolute():
                p = h / p
    try:
        p = p.resolve()
    except OSError:
        return None, f"no folder {raw!r}"
    if not p.is_dir():
        return None, f"no folder {raw!r} ({p})"
    why = not_theirs(p)
    return (None, why) if why else (p, "")


def folder_in_front() -> Path | None:
    """The folder shown in the File Explorer window in front, or None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        import pythoncom
        import win32com.client

        fg = ctypes.windll.user32.GetForegroundWindow()
        pythoncom.CoInitialize()
        try:
            for w in win32com.client.Dispatch("Shell.Application").Windows():
                try:
                    if int(w.HWND) == int(fg):
                        path = w.Document.Folder.Self.Path
                        return Path(path) if path and Path(path).is_dir() else None
                except Exception:
                    continue
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        return None
    return None


TOOLS = ("ffmpeg", "ffprobe", "python", "py", "git", "node", "npm", "magick", "7z", "sox", "pandoc", "yt-dlp", "curl", "tar")
_tools_said = [False]


_tools: list[str] = []


def tools_here() -> str:
    """The command-line tools this PC has, from the usual list (looked up once)."""
    import shutil

    if not _tools:
        _tools.append(", ".join(t for t in TOOLS if shutil.which(t)))
    return _tools[0]


def warm() -> None:
    """Start the shell once and look up the tools in the background, so the first command doesn't pay for a cold
    start (~1 s)."""
    import subprocess
    import threading

    def go() -> None:
        try:
            if sys.platform == "win32":
                with _Server.lock:
                    _server_up()  # the kept PowerShell first: ready before the first command
                with _Server.lock:  # (and past its own start: the first command doesn't wait for that)
                    _server_run_locked("Write-Output ready", home(), 20)
            tools_here()
            folder_in_front()  # (loads Windows' shell objects: the first lookup took ~0.4 s)
        except Exception:
            pass

    threading.Thread(target=go, daemon=True, name="shell-warm").start()


def not_theirs(p: Path) -> str:
    """'' for a folder of the user's; else why not."""
    h = home()
    parts = [x.lower() for x in p.parts]
    if sys.platform == "win32":
        if len(parts) <= 1:
            return f"{p} is a whole drive: name a folder in it"
        if parts[1] in SYSTEM_DIRS:
            return f"{p} is a system folder: commands run only in your own folders"
        if p.drive.lower() == h.drive.lower() and parts[1] == "users" and not (p == h or h in p.parents):
            return f"{p} belongs to another user or to Windows"
        if p == h or h in p.parents:
            rel = [x.lower() for x in p.relative_to(h).parts]
            if rel[:1] == ["appdata"] and rel[:3] != ["appdata", "local", "temp"]:  # (the temp folder holds files, not settings)
                return f"{p} holds the settings of your apps: commands run only in your own folders"
    elif p == Path("/") or (not (p == h or h in p.parents) and parts[1:2] in (["etc"], ["usr"], ["bin"], ["sbin"], ["System"], ["Library"])):
        return f"{p} is a system folder: commands run only in your own folders"
    return ""


def gate(command: str, request: str, folder: Path) -> str:
    """'' when the command may run for this request; else why not."""
    if NEVER.search(command):
        return ("that command changes the PC itself (disks, settings, security, admin rights) or runs text from the "
                "internet: Skyhand never runs those")
    for kind, (does, asks) in KINDS.items():
        said = command
        if kind == "overwrite":  # a folder made with -Force overwrites nothing (it is there, or it is made)
            said = ";".join(re.sub(r"\s-force\b", " ", part, flags=re.I)
                            if re.search(r"\b(?:new-item\b.*-itemtype\s+['\"]?directory|mkdir|md)\b", part, re.I) else part
                            for part in re.split(r"(?<=[;|])", command))
        if does.search(said) and not asks.search(request or ""):
            return (f"that command would {kind} something, and the request doesn't ask to {kind}: do it without that "
                    f"(write results to new files, never over the originals)")
    targets = re.findall(r"(?<![0-9&])>{1,2}\s*[\"']?([^\s\"'|;&]+)", command)
    targets += re.findall(r"\b(?:set-content|add-content|out-file)\s+(?:-(?:literal)?(?:file)?path\s+)?[\"']?([^\s\"'|;&]+)", command, re.I)
    for target in targets:  # > file, Set-Content file: only a new file, or one the request says to change
        if target.lower() in ("$null", "nul", "/dev/null"):
            continue
        tp = (folder / target) if not Path(target).is_absolute() else Path(target)
        if tp.exists() and not KINDS["overwrite"][1].search(request or ""):
            return f"that would write over {target}, which already exists: write to a new file instead"
    for p in re.findall(r"(?<![\\\w])(?:[A-Za-z]:\\|\\\\[A-Za-z0-9][\w.-]*\\)[^\s\"';|&]*", command):  # every other path it names: also the user's own
        why = not_theirs(Path(p))
        if why:
            return why
    return ""


# Run before each command. A step that fails stops the rest (a folder not made, then files "moved" into it, would be
# files renamed to the folder's name). A move into a name with no extension that is no folder is refused: PowerShell
# would rename the file to it (notes.txt becoming a file called "Text"), and the user's file seems gone.
GUARD = (
    "$ErrorActionPreference='Stop'; "
    "function Move-Item { [CmdletBinding()] param("
    "[Parameter(ValueFromPipelineByPropertyName=$true)][Alias('PSPath','LP')][string[]]$LiteralPath, "
    "[Parameter(Position=0)][string[]]$Path, [Parameter(Position=1)][string]$Destination, "
    "[switch]$Force, [switch]$PassThru) "
    "begin { if ($Destination -and -not (Test-Path -LiteralPath $Destination -PathType Container) "
    "-and -not [IO.Path]::GetExtension($Destination)) { throw \"no folder '$Destination' here: make it first "
    "(nothing was moved into it)\" } } "
    "process { $a = @{ Destination = $Destination; Force = $Force; PassThru = $PassThru }; "
    "if ($LiteralPath) { Microsoft.PowerShell.Management\\Move-Item -LiteralPath $LiteralPath @a } "
    "elseif ($Path) { $Path = @($Path | ForEach-Object { $p = $_; "
    # "beach" when the window hides extensions: the one file called beach.<something>, when there is exactly one
    "if (-not (Test-Path -Path $p) -and $p -notmatch '[*?\\[]' -and -not [IO.Path]::GetExtension($p)) { "
    "$m = @(Get-ChildItem -File -Filter ($p + '.*') -ErrorAction SilentlyContinue); "
    "if ($m.Count -eq 1) { $m[0].FullName } else { $p } } else { $p } }); "
    "Microsoft.PowerShell.Management\\Move-Item -Path $Path @a } } }; "
    # A file renamed to a name with no extension keeps its own, as the file window (which hides extensions) does:
    # "shopping list" for notes.txt is shopping list.txt, not a file nothing opens.
    "function Rename-Item { [CmdletBinding()] param("
    "[Parameter(Position=0, ValueFromPipelineByPropertyName=$true)][Alias('PSPath','LiteralPath')][string]$Path, "
    "[Parameter(Position=1)][string]$NewName, [switch]$Force, [switch]$PassThru) "
    "process { $i = Get-Item -LiteralPath $Path -ErrorAction SilentlyContinue; "
    "if (-not $i) { $i = Get-Item -Path $Path } "
    "if (-not $i.PSIsContainer -and $i.Extension -and -not [IO.Path]::GetExtension($NewName)) { $NewName += $i.Extension } "
    "Microsoft.PowerShell.Management\\Rename-Item -LiteralPath $i.FullName -NewName $NewName -Force:$Force -PassThru:$PassThru } }; "
)


# One PowerShell kept running: a new one takes 0.6-0.7 s to start, every command. Each command runs in its own
# scope (nothing it defines stays), in its folder, with the same guards, one at a time. When it is busy, when a
# command ends with exit (that would end it), or after a command ran too long (it is stopped and started again), a
# new PowerShell runs the command as before.
_SERVER_LOOP = r"""
[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'
while ($true) {
  $l = [Console]::In.ReadLine(); if ($null -eq $l) { break }
  $p = $l.Split(' ')
  $dir = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($p[1]))
  $src = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($p[2]))
  $global:__rc = 0; $Error.Clear(); $global:LASTEXITCODE = 0
  try {
    Set-Location -LiteralPath $dir; [Environment]::CurrentDirectory = $dir
    & ([scriptblock]::Create($src)) | Out-String -Width 160 -Stream | ForEach-Object { [Console]::Out.WriteLine($_) }
    if ($global:__rc -eq 0 -and $global:LASTEXITCODE) { $global:__rc = $global:LASTEXITCODE }
  } catch { [Console]::Out.WriteLine('FAILED STEP (the steps after it were not run): ' + $_.Exception.Message); $global:__rc = 1 }
  [Console]::Out.WriteLine(''); [Console]::Out.WriteLine('@@SKYHAND-DONE ' + $p[0] + ' ' + $global:__rc); [Console]::Out.Flush()
}
"""
_DONE = re.compile(r"^@@SKYHAND-DONE (\S+) (-?\d+)\s*$")


class _Busy(Exception):
    pass


class _Server:
    lock = threading.Lock()
    proc: "subprocess.Popen | None" = None
    lines: "queue.Queue | None" = None


def _server_up() -> None:
    """Start the kept PowerShell when it isn't running (under _Server.lock)."""
    if _Server.proc is not None and _Server.proc.poll() is None:
        return
    import base64

    enc = base64.b64encode(_SERVER_LOOP.encode("utf-16-le")).decode()
    proc = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                             "-EncodedCommand", enc], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    q: queue.Queue = queue.Queue()

    def pump() -> None:
        for raw in iter(proc.stdout.readline, b""):
            q.put(raw.decode("utf-8", "replace"))
        q.put(None)

    threading.Thread(target=pump, daemon=True, name="shell-out").start()
    _Server.proc, _Server.lines = proc, q


def _server_stop() -> None:
    proc, _Server.proc = _Server.proc, None
    if proc is not None and proc.poll() is None:
        _kill_tree(proc.pid)


def _server_run(body: str, folder: Path, timeout: float) -> tuple[int | None, str]:
    if not _Server.lock.acquire(blocking=False):
        raise _Busy
    try:
        return _server_run_locked(body, folder, timeout)
    finally:
        _Server.lock.release()


def _server_run_locked(body: str, folder: Path, timeout: float) -> tuple[int | None, str]:
    import base64
    import uuid

    _server_up()
    tag = uuid.uuid4().hex
    b64 = lambda t: base64.b64encode(t.encode("utf-8")).decode()
    _Server.proc.stdin.write(f"{tag} {b64(str(folder))} {b64(body)}\n".encode())
    _Server.proc.stdin.flush()
    out, end = [], time.monotonic() + timeout
    while True:
        left = end - time.monotonic()
        try:
            line = _Server.lines.get(timeout=max(0.01, left)) if left > 0 else None
        except queue.Empty:
            line = None
        if line is None:  # too long, or it ended: stopped, and started again next time
            _server_stop()
            if time.monotonic() >= end:
                return None, f"(still running after {int(timeout)} s, so it was stopped)"
            raise _Busy
        m = _DONE.match(line.strip())
        if m and m.group(1) == tag:
            return int(m.group(2)), "".join(out)
        out.append(line)


def _body(command: str, kept: bool) -> str:
    """The command with its guards. kept: for the kept PowerShell (no exit: that would end it)."""
    fail = "$global:__rc = 1; return" if kept else "exit 1"
    return ("$Error.Clear(); " + GUARD + "try {\n" + command + "\n} catch { [Console]::Out.WriteLine('FAILED STEP (the "
            "steps after it were not run): ' + $_.Exception.Message); " + fail + " }"
            # a step that failed doesn't stop the rest, and PowerShell still says exit 0: said, at the end
            "\n; if ($Error.Count) { [Console]::Out.WriteLine('FAILED STEPS: ' + (($Error | ForEach-Object "
            "{ $_.Exception.Message }) -join ' | ')); " + fail + " }")


async def run(command: str, folder: Path, timeout: float = TIMEOUT_S) -> tuple[int | None, str]:
    """-> (exit code, or None when it ran too long and was stopped; the output's last part)."""
    if sys.platform == "win32" and not re.search(r"\bexit\b", command, re.I):
        try:
            code, raw = await asyncio.to_thread(_server_run, _body(command, True), folder, timeout)
            text = raw.replace("\r\n", "\n").strip()
            return code, ("…" + text[-OUTPUT_MAX:]) if len(text) > OUTPUT_MAX else text
        except asyncio.CancelledError:
            _server_stop()
            raise
        except (_Busy, OSError, ValueError):
            pass  # (busy, or it couldn't be reached: a new PowerShell, as before)
    if sys.platform == "win32":
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; "
                + _body(command, False)]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        argv, flags = ["/bin/sh", "-c", command], 0
    proc = await asyncio.create_subprocess_exec(*argv, cwd=str(folder), stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                creationflags=flags)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        code = proc.returncode
    except (asyncio.TimeoutError, TimeoutError, asyncio.CancelledError) as exc:
        _kill_tree(proc.pid)
        if isinstance(exc, asyncio.CancelledError):
            raise
        return None, f"(still running after {int(timeout)} s, so it was stopped)"
    text = out.decode("utf-8", "replace").replace("\r\n", "\n").strip()
    if len(text) > OUTPUT_MAX:
        text = "…" + text[-OUTPUT_MAX:]
    return code, text


def _kill_tree(pid: int) -> None:
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=5)
        else:
            os.kill(pid, 9)
    except Exception:
        pass


MEDIA_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"}
SNAP_MAX = 2000


def snapshot(folder: Path) -> dict[str, tuple[int, float]]:
    """name -> (size, modified) for what is in the folder and in the folders right inside it ("Pictures/cat.jpg"),
    to see what a command made, changed or moved (a file moved into a new folder is not a file removed)."""
    got = {}

    def scan(where: Path, prefix: str, deeper: bool) -> None:
        try:
            entries = list(os.scandir(where))
        except OSError:
            return
        for e in entries:
            if len(got) >= SNAP_MAX:
                return
            try:
                st = e.stat()
                is_dir = e.is_dir()
            except OSError:
                continue
            got[prefix + e.name + ("/" if is_dir else "")] = (0 if is_dir else st.st_size, st.st_mtime)
            if is_dir and deeper:
                scan(Path(e.path), prefix + e.name + "/", False)

    scan(folder, "", True)
    return got


def length_s(path: Path) -> float | None:
    """How long a sound or video file plays, when the PC has ffprobe to say."""
    import shutil

    probe = shutil.which("ffprobe")
    if not probe or path.suffix.lower() not in MEDIA_EXT:
        return None
    try:
        out = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        return float(out) if out else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _size(n: int) -> str:
    return f"{n} B" if n < 1024 else f"{n / 1024:.0f} KB" if n < 1 << 20 else f"{n / (1 << 20):.1f} MB"


RENAMING = re.compile(r"\b(?:rename(?:-item)?|ren|mv|move(?:-item)?)\b", re.I)


UNDO: list[dict] = []  # what each command changed, for putting it back (the agent takes them per request)


def to_recycle_bin(path: Path) -> bool:
    """Into the Recycle Bin (it can be restored from there), never deleted outright. False where that can't be done."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    op = SHFILEOPSTRUCTW(None, 3, str(path) + "\0", None, 0x0040 | 0x0010 | 0x0004 | 0x0400, False, None, None)
    # FO_DELETE with FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted and not path.exists()


def put_back(record: dict) -> tuple[list[str], list[str]]:
    """Undo one command's moves and renames, newest first, and take away the folders it made once they are empty
    again. Nothing is deleted that has anything in it, and nothing is overwritten. -> (put back, could not)."""
    folder: Path = record["folder"]
    done, not_done = [], []
    for now, was in reversed(record.get("back") or []):
        src, dst = folder / now.rstrip("/"), folder / was.rstrip("/")
        if not src.exists():
            not_done.append(f"{now} (not there any more)")
        elif dst.exists():
            not_done.append(f"{now} ({was} is there again)")
        else:
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(src, dst)
                done.append(f"{now} → {was}")
            except OSError as exc:
                not_done.append(f"{now} ({exc.strerror or exc})")
    made = record.get("made_files") or {}
    for n, info in made.items():  # files it made, untouched since: to the Recycle Bin, where they can be got back
        p = folder / n
        try:
            st = p.stat()
        except OSError:
            continue
        if (st.st_size, round(st.st_mtime, 1)) != tuple(info) and (st.st_size, st.st_mtime) != tuple(info):
            not_done.append(f"{n} (changed since: kept)")
        elif to_recycle_bin(p):
            done.append(f"{n} to the Recycle Bin")
        else:
            not_done.append(f"{n} (kept)")
    for d in sorted(record.get("made_dirs") or [], key=lambda n: -n.count("/")):
        try:
            (folder / d.rstrip("/")).rmdir()  # (only when empty)
            done.append(f"took away the empty folder {d}")
        except OSError:
            pass
    return done, not_done


def what_changed(folder: Path, before: dict, after: dict, command: str, record: dict | None = None) -> str:
    """'made talk_trimmed.wav (64 KB, plays 2.0 s); talk.wav plays 13.0 s': the outcome to judge the command by.
    record, when given, gets what undoing it takes: the moves and renames back, the folders it made, and what
    can't be put back (content changed or removed)."""
    made = [n for n in after if n not in before]
    changed = [n for n in after if n in before and after[n] != before[n] and not n.endswith("/")]
    gone = [n for n in before if n not in after]
    bits = []
    renamed = []

    def inside(d: str, names) -> set:
        return {n[len(d):] for n in names if n.startswith(d) and n != d}

    for g in [n for n in gone if n.endswith("/") and "/" not in n[:-1]]:  # a folder renamed: the same things in it
        had = inside(g, before)
        hit = [n for n in made if n.endswith("/") and "/" not in n[:-1] and had and inside(n, after) == had]
        if len(hit) == 1:
            renamed.append(f"{g} → {hit[0]}")
            for n in [g, *(g + x for x in had)]:
                gone.remove(n)
            for n in [hit[0], *(hit[0] + x for x in had)]:
                made.remove(n)
    moved = []
    for g in [n for n in gone if not n.endswith("/")]:
        base = g.rsplit("/", 1)[-1]
        to = next((n for n in made if not n.endswith("/") and n.rsplit("/", 1)[-1] == base
                   and after[n][0] == before[g][0]), None)
        if to:
            moved.append(f"{g} → {to}")
            made.remove(to)
            gone.remove(g)
    if moved:
        bits.append("moved " + ", ".join(moved[:12]) + (f" and {len(moved) - 12} more" if len(moved) > 12 else ""))

    def parent(n: str) -> str:
        return n.rstrip("/").rpartition("/")[0]

    for g in [n for n in gone if "/" not in n.rstrip("/")]:  # one thing gone and one new beside it, of its kind
        kind_dir = g.endswith("/")
        same = [n for n in made if parent(n) == parent(g) and n.endswith("/") == kind_dir
                and (kind_dir or after[n][0] == before[g][0])]
        others_gone = [n for n in gone if parent(n) == parent(g) and n.endswith("/") == kind_dir]
        if len(same) > 1 and RENAMING.search(command):  # the command (or request) names which: "Rename-Item Photos Pictures"
            gaps = {}
            for n in same:  # the new name said closest after the old one ("Rename-Item 'Photos' 'Pictures'")
                ms = re.finditer(rf"\b{re.escape(g.rstrip('/'))}\b(.{{0,80}}?)\b{re.escape(n.rstrip('/'))}\b", command, re.I | re.S)
                gap = min((len(x.group(1)) for x in ms), default=None)
                if gap is not None:
                    gaps[n] = gap
            best = sorted(gaps, key=gaps.get)
            if best and (len(best) == 1 or gaps[best[0]] < gaps[best[1]]):
                same, others_gone = best[:1], [g]
        if len(same) == 1 and len(others_gone) == 1:
            renamed.append(f"{g} → {same[0]}")
            made.remove(same[0])
            gone.remove(g)
            inside = [n for n in gone if n.startswith(g)]  # what was in a renamed folder is in it still
            for n in inside:
                gone.remove(n)
                new = same[0] + n[len(g):]
                if new in made:
                    made.remove(new)
    if renamed:
        bits.append("renamed " + ", ".join(renamed[:10]))

    def one(n: str) -> str:
        if n.endswith("/"):
            return n
        info = [_size(after[n][0])]
        ln = length_s(folder / n)
        if ln is not None:
            info.append(f"plays {ln:.1f} s")
        return f"{n} ({', '.join(info)})"

    if record is not None:
        pairs = [x.split(" → ") for x in renamed + moved]
        record.update(folder=folder, back=[(b, a) for a, b in pairs],
                      made_dirs=[n for n in made if n.endswith("/")], made_files={n: after[n] for n in made if not n.endswith("/")},
                      lost=changed + gone)
    if made:
        bits.append("made " + ", ".join(one(n) for n in made[:10]) + (f" and {len(made) - 10} more" if len(made) > 10 else ""))
    if changed:
        bits.append("changed " + ", ".join(one(n) for n in changed[:10]))
    if gone:
        bits.append("removed " + ", ".join(gone[:10]))
    if made or changed:  # the files it started from, to compare with
        for n in after:
            if n not in made and n not in changed and not n.endswith("/") and n.lower() in command.lower():
                ln = length_s(folder / n)
                if ln is not None:
                    bits.append(f"{n} plays {ln:.1f} s")
    return "; ".join(bits)


async def carry_out(line: str, request: str) -> tuple[str, str, str]:
    """A `run` line -> (status, output for the model, error)."""
    m = LINE.match(line or "")
    if not m:
        return "", "", 'write it as run "command" in "folder" (the folder is optional: your home folder)'
    command, where = m.group(1).strip(), m.group(2)
    folder, why = await asyncio.to_thread(folder_of, where)
    if folder is None:
        return "", "", f"run: {why}"
    why = gate(command, request, folder)
    if why:
        return "", "", f"run: {why}"
    before = await asyncio.to_thread(snapshot, folder)
    code, out = await run(command, folder)
    record: dict = {}
    change = await asyncio.to_thread(what_changed, folder, before, await asyncio.to_thread(snapshot, folder),
                                     command + " " + request, record)
    if record:
        UNDO.append(record)
    shown = f"$ {command}   (in {folder})\n{out or '(no output)'}" + (f"\nIn the folder: {change}." if change else "")
    if not _tools_said[0]:  # once: what the PC can do from the command line, so the model reaches for a tool
        _tools_said[0] = True
        shown += f"\n(Command-line tools on this PC: {await asyncio.to_thread(tools_here) or 'none of the usual ones'}.)"
    if code is None:
        return "", shown, f"run: {out}"
    if code != 0:
        return "", shown, (f"run: exit code {code}: {out[-400:] or 'no output'}"
                           + (f" (what it did do: {change})" if change else ""))
    return (f"ok: exit 0; {change}" if change else f"ok: exit 0, {len(out)} characters of output, no file made or changed"), shown, ""
