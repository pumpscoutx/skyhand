"""The words drawn on screen, read by Windows' own text recognition (Windows.Media.Ocr), on this PC.

For what lists no controls to Windows: apps that draw their own screen, a game or a board drawn on a page, text in a
picture. A full-resolution picture of the window in front is read in about 0.1-0.3 s, where the picture-reading
model online takes seconds. Python has no direct way to Windows' recognizer, so a small Windows PowerShell helper
(on every Windows PC) is started once and kept ready.
"""
from __future__ import annotations

import atexit
import base64
import ctypes
import os
import re
import subprocess
import sys
import tempfile
import threading
from ctypes import wintypes

HELPER = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and
  $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { [Console]::Out.WriteLine('none'); exit }
[Console]::Out.WriteLine('ready'); [Console]::Out.Flush()
while ($null -ne ($path = [Console]::In.ReadLine())) {
  try {
    $bytes = [System.IO.File]::ReadAllBytes($path)  # (read whole and closed at once: the file is free again)
    $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream([System.IO.MemoryStream]::new($bytes))
    $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $n = 0
    $out = foreach ($l in $res.Lines) { $n++; foreach ($w in $l.Words) { $r = $w.BoundingRect
      '{0}|{1}|{2}|{3}|{4}|{5}' -f [int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height, $n, ($w.Text -replace '[\t\r\n|]', ' ') } }
    $stream.Dispose(); $bmp.Dispose()
    [Console]::Out.WriteLine('ok' + "`t" + (@($out) -join "`t")); [Console]::Out.Flush()
  } catch { [Console]::Out.WriteLine('ERR ' + ($_.Exception.Message -replace '[\r\n]', ' ')); [Console]::Out.Flush() }
}
"""
TIMEOUT_S = 2.5
PICTURES = [os.path.join(tempfile.gettempdir(), f"skyhand-seen-{os.getpid()}-{i}.bmp") for i in range(4)]
MAX_SIDE = 2600  # (a bigger window is read in its upper-left part: recognition time grows with the picture)


class _Helper:
    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.broken = False  # no recognizer on this PC: don't try again
        self.lock = threading.Lock()
        self.n = 0  # pictures go to a few files in turn: Windows may hold the last one open a moment longer

    def _start(self) -> bool:
        _sweep()
        cmd = base64.b64encode(HELPER.encode("utf-16-le")).decode("ascii")
        self.proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", cmd],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
            creationflags=0x08000000)  # (no console window)
        first = self._line(8.0)
        if first != "ready":
            self.broken = first == "none"
            self.stop()
            return False
        return True

    def _line(self, timeout: float) -> str | None:
        got: list[str] = []
        t = threading.Thread(target=lambda: got.append(self.proc.stdout.readline()), daemon=True)
        t.start()
        t.join(timeout)
        return got[0].rstrip("\r\n") if got else None

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
            except OSError:
                pass
            self.proc = None

    def read(self, image) -> list[tuple[int, int, int, int, int, str]] | None:
        """Words in a PIL image: (x, y, w, h, line number, text), or None when it can't be read."""
        with self.lock:
            if self.broken:
                return None
            if (self.proc is None or self.proc.poll() is not None) and not self._start():
                return None
            path = None
            for _ in range(len(PICTURES)):
                self.n = (self.n + 1) % len(PICTURES)
                try:
                    image.save(PICTURES[self.n], "BMP")
                    path = PICTURES[self.n]
                    break
                except OSError:
                    continue
            if path is None:
                return None
            try:
                self.proc.stdin.write(path + "\n")
                self.proc.stdin.flush()
            except (OSError, ValueError):
                self.stop()
                return None
            line = self._line(TIMEOUT_S)
            if line is not None:
                try:
                    os.remove(path)  # (read and closed by now: nothing is left behind)
                except OSError:
                    pass
            if line is None or not line.startswith("ok"):
                if line is None:
                    self.stop()  # stuck: a fresh one next time
                return None
            words = []
            for part in line.split("\t")[1:]:
                bits = part.split("|", 5)
                if len(bits) == 6:
                    try:
                        words.append((int(bits[0]), int(bits[1]), int(bits[2]), int(bits[3]), int(bits[4]), bits[5]))
                    except ValueError:
                        continue
            return words


def _sweep() -> None:
    """Pictures left by a Skyhand that ended abruptly (they are big)."""
    import glob
    import time as _time

    for path in glob.glob(os.path.join(tempfile.gettempdir(), "skyhand-seen-*.bmp")):
        try:
            if path not in PICTURES and _time.time() - os.path.getmtime(path) > 60:
                os.remove(path)
        except OSError:
            pass


_helper = _Helper()


def _close() -> None:
    _helper.stop()
    for path in PICTURES:
        try:
            os.remove(path)
        except OSError:
            pass


atexit.register(_close)


def front_window() -> tuple[int, int, int, int] | None:
    """The window in front, in real screen pixels (x, y, w, h)."""
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    was = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    try:
        r = wintypes.RECT()
        if not user32.GetWindowRect(user32.GetForegroundWindow(), ctypes.byref(r)):
            return None
        w, h = r.right - r.left, r.bottom - r.top
        return (r.left, r.top, w, h) if w > 40 and h > 40 else None
    finally:
        if was:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(was))


def phrases(words: list[tuple[int, int, int, int, int, str]], dx: int = 0, dy: int = 0) -> list[dict]:
    """Words joined into the phrases a screen shows: one line of text, cut where a wide gap parts two labels
    (a toolbar's "Open  Save" are two). Each: text, box, and its words' boxes, in screen pixels."""
    out: list[dict] = []
    cur: dict | None = None
    for x, y, w, h, line, text in words:
        x, y = x + dx, y + dy
        if cur is not None and cur["line"] == line and x - (cur["x"] + cur["w"]) <= max(1.0 * cur["h"], 10):
            cur["text"] += " " + text
            x1, y1 = max(cur["x"] + cur["w"], x + w), max(cur["y"] + cur["h"], y + h)
            cur["x"], cur["y"] = min(cur["x"], x), min(cur["y"], y)
            cur["w"], cur["h"] = x1 - cur["x"], y1 - cur["y"]
            cur["words"].append((text, x, y, w, h))
            continue
        cur = {"text": text, "x": x, "y": y, "w": w, "h": h, "line": line, "words": [(text, x, y, w, h)]}
        out.append(cur)
    return out


def read_window(box: tuple[int, int, int, int] | None = None) -> list[dict] | None:
    """The phrases drawn in the window in front (or in `box`), in screen pixels; None when they can't be read."""
    box = box or front_window()
    if box is None:
        return None
    x, y, w, h = box
    w, h = min(w, MAX_SIDE), min(h, MAX_SIDE)
    try:
        import mss
        from PIL import Image

        with mss.MSS() if hasattr(mss, "MSS") else mss.mss() as grab:
            shot = grab.grab({"left": x, "top": y, "width": w, "height": h})
        image = Image.frombytes("RGB", shot.size, shot.rgb)
    except Exception:
        return None
    words = _helper.read(image)
    return None if words is None else phrases(words, x, y)


WORD = re.compile(r"[\w'’]+", re.U)


def _key(text: str) -> list[str]:
    return [w.casefold().replace("’", "'") for w in WORD.findall(text)]


def find(target: str, seen: list[dict]) -> tuple[dict, float] | None:
    """The one place where these words are drawn: (box of just those words, score). None when they aren't, or when
    they are drawn in several places alike (the caller says so rather than guess)."""
    want = _key(target)
    if not want:
        return None
    best: list[tuple[float, dict]] = []
    for p in seen:
        have = [(_key(t), (t, x, y, w, h)) for t, x, y, w, h in p["words"]]
        flat = [(k, box) for ks, box in have for k in ks]
        names = [k for k, _ in flat]
        for i in range(len(names) - len(want) + 1):
            if names[i:i + len(want)] == want:
                boxes = [b for _, b in flat[i:i + len(want)]]
                x0, y0 = min(b[1] for b in boxes), min(b[2] for b in boxes)
                x1, y1 = max(b[1] + b[3] for b in boxes), max(b[2] + b[4] for b in boxes)
                score = 1.0 if len(names) == len(want) else 0.9 - 0.02 * min(len(names) - len(want), 10)
                best.append((score, {"text": " ".join(want), "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}))
                break
    if not best:
        return None
    best.sort(key=lambda t: -t[0])
    if len(best) > 1 and best[1][0] == best[0][0]:
        return None
    return best[0][1], best[0][0]
