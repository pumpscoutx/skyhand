"""Playing media, controlled directly instead of by its buttons: jump to a time, play, pause, speed.

Two ways, both general (no site or app is named here):
- the web page in front, through the extension: every page's <video>/<audio> has the same controls;
- any desktop app that plays sound or video, through Windows' own media controls (the ones the volume
  flyout and the keyboard's media keys use). Browsers register there too, so it also backs the first.

Each answer says where the player now stands, read back after the change, so the result is checked.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading

OPS = ("seek", "play", "pause", "toggle", "speed", "volume", "mute", "unmute", "state")
LINE = re.compile(r"^\s*media\s+(seek|skip|jump|go|play|pause|toggle|resume|stop|speed|rate|volume|mute|unmute|state)"
                  r"(?:\s+(?:to\s+)?\"?([^\"]*?)\"?)?\s*$", re.I)
ALIASES = {"skip": "seek", "jump": "seek", "go": "seek", "resume": "play", "stop": "pause", "rate": "speed"}


def seconds(text: str) -> tuple[float, bool] | None:
    """'1:23' -> (83, False); '+10' -> (10, True); '-1:00' -> (-60, True); '2m5s' -> (125, False); '90s', '83'."""
    t = (text or "").strip().lower().replace(" ", "")
    if not t:
        return None
    rel = t[0] in "+-"
    sign = -1.0 if t.startswith("-") else 1.0
    t = t.lstrip("+-")
    if re.fullmatch(r"\d+(?::\d{1,2}){1,2}(?:\.\d+)?", t):
        total = 0.0
        for part in t.split(":"):
            total = total * 60 + float(part)
        return sign * total, rel
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m(?:in)?)?(?:(\d+(?:\.\d+)?)s(?:ec)?)?", t)
    if m and any(m.groups()):
        h, mi, s = (float(g or 0) for g in m.groups())
        return sign * (h * 3600 + mi * 60 + s), rel
    if re.fullmatch(r"\d+(?:\.\d+)?", t):
        return sign * float(t), rel
    return None


def parse(line: str) -> tuple[dict | None, str]:
    """A `media ...` line -> ({op, value, relative}, "") or (None, why)."""
    m = LINE.match(line or "")
    if not m:
        return None, 'write it as media seek 1:23 (or +10 / -30), media play, media pause, media speed 1.5, media volume 50'
    op = ALIASES.get(m.group(1).lower(), m.group(1).lower())
    arg = (m.group(2) or "").strip()
    if op == "seek":
        got = seconds(arg)
        if got is None:
            return None, f"media seek needs a time like 1:23, 83, +10 or -30, not {arg!r}"
        return {"op": "seek", "value": got[0], "relative": got[1]}, ""
    if op in ("speed", "volume"):
        num = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(%|x)?", arg)
        if not num:
            return None, f"media {op} needs a number" + (" like 1.5" if op == "speed" else " from 0 to 100")
        v = float(num.group(1))
        if op == "speed" and not 0.1 <= v <= 16:
            return None, "media speed goes from 0.1 to 16"
        if op == "volume":
            v = max(0.0, min(100.0, v))
        return {"op": op, "value": v, "relative": False}, ""
    return {"op": op, "value": None, "relative": False}, ""


def clock(s: float | None) -> str:
    if s is None or s != s or s < 0:
        return "?"
    s = int(round(s))
    h, rest = divmod(s, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"


def describe(st: dict) -> str:
    """Where the player stands, in a few words: 'at 1:23 of 10:05, playing, speed 1.5 (web page)'."""
    bits = [f"at {clock(st.get('current'))}" + (f" of {clock(st.get('duration'))}" if st.get("duration") else "")]
    bits.append("paused" if st.get("paused") else "playing")
    if st.get("rate") and abs(float(st["rate"]) - 1.0) > 1e-3:
        bits.append(f"speed {float(st['rate']):g}")
    if st.get("volume") is not None:
        bits.append("muted" if st.get("muted") or float(st["volume"]) <= 0.001 else f"volume {round(float(st['volume']) * 100)}")
    where = st.get("where") or ""
    return ", ".join(bits) + (f" ({where})" if where else "")


def check(cmd: dict, before: dict | None, after: dict) -> str:
    """'' when the player now shows what was asked, else what it shows instead."""
    op, v = cmd["op"], cmd["value"]
    if op == "seek":
        start = float((before or {}).get("current") or 0.0)
        want = start + v if cmd["relative"] else v
        dur = after.get("duration")
        if dur:
            want = max(0.0, min(float(dur), want))
        cur = after.get("current")
        if cur is None or abs(float(cur) - max(0.0, want)) > 2.5:
            return f"it is at {clock(cur)}, not {clock(max(0.0, want))}"
    elif op in ("play", "pause") and bool(after.get("paused")) != (op == "pause"):
        return "it is still " + ("paused" if after.get("paused") else "playing")
    elif op == "speed" and after.get("rate") is not None and abs(float(after["rate"]) - v) > 0.01:
        return f"its speed is {after['rate']}"
    return ""


PLAY_WORD = re.compile(r"\b(play(?:ing)?|resume|unpause|start it|keep it going)\b(?!\s*list)", re.I)
PAUSE_WORD = re.compile(r"\b(pause|stop|hold)\b", re.I)
MUTE_WORD = re.compile(r"\b(un)?mute\b", re.I)


def disagrees(request: str, acted: list[str]) -> list[str]:
    """What the player's last state, as the media lines read it back, says against the request: asked to play and
    it is paused, asked to pause and it plays, asked to mute and it isn't. Of play and pause, the later word counts."""
    last = next((a for a in reversed(acted or []) if re.match(r"\s*media\b", a, re.I) and "(ok:" in a), "")
    if not last:
        return []
    out = []
    plays, pauses = list(PLAY_WORD.finditer(request or "")), list(PAUSE_WORD.finditer(request or ""))
    if plays or pauses:
        want_play = bool(plays) and (not pauses or plays[-1].start() > pauses[-1].start())
        if want_play and ", paused" in last:
            out.append("the player is paused, and the request says to play it (media play)")
        elif not want_play and ", playing" in last:
            out.append("the player is still playing, and the request says to pause it (media pause)")
    mute = list(MUTE_WORD.finditer(request or ""))
    if mute:
        want_muted = not mute[-1].group(1)
        if want_muted and "muted" not in last:
            out.append("the player isn't muted, and the request says to mute it (media mute)")
        elif not want_muted and "muted" in last:
            out.append("the player is still muted, and the request says to unmute it (media unmute)")
    return out


MEDIA_WORDS = re.compile(
    r"\b(skip|seek|jump|go|move|rewind|fast|forward|ahead|back(?:wards?)?|to|by|the|this|that|it|its|a|an|and|then|"
    r"video|song|music|audio|track|clip|movie|film|podcast|episode|sound|player|playback|minutes?|mins?|seconds?|secs?|"
    r"hours?|play(?:ing)?|pause|resume|stop|mute|unmute|speed|rate|double|half|normal|times|x|volume|louder|quieter|"
    r"up|down|start|beginning|end|from|at|in|on|please|can|you|could|sky|skyhand|now|again|set|make|turn|put|percent)\b"
    r"|\d+(?::\d+)*(?:\.\d+)?(?:%|(?:x|s|m|h)\b)?|[,.!?:%+\-]", re.I)


def only_media(request: str) -> bool:
    """Is the request nothing but things a player does (times, play, pause, speed, volume)? Then the player's
    own state, read back, is the whole proof."""
    rest = MEDIA_WORDS.sub(" ", request or "")
    return not re.search(r"[^\W\d_]{2,}", rest)


# ------------------------------------------------------------- desktop: Windows' media controls

HELPER = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and
  $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(5000) | Out-Null; $task.Result }
$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
function State($s) {
  $tl = $s.GetTimelineProperties(); $pi = $s.GetPlaybackInfo()
  $cur = $tl.Position.TotalSeconds
  # (the position is as of LastUpdatedTime; while playing it has moved on since)
  if ($pi.PlaybackStatus -eq 'Playing') { $cur += ([DateTimeOffset]::Now - $tl.LastUpdatedTime).TotalSeconds * $(if ($pi.PlaybackRate) { $pi.PlaybackRate } else { 1 }) }
  $end = $tl.EndTime.TotalSeconds
  @{ ok = $true; current = $cur; duration = $(if ($end -gt 0) { $end } else { $null }); paused = ($pi.PlaybackStatus -ne 'Playing');
     rate = $pi.PlaybackRate; app = $s.SourceAppUserModelId; seekable = $pi.Controls.IsPlaybackPositionEnabled }
}
[Console]::Out.WriteLine('ready'); [Console]::Out.Flush()
while ($null -ne ($line = [Console]::In.ReadLine())) {
  try {
    $c = $line | ConvertFrom-Json
    $sessions = @($mgr.GetSessions())
    $s = $null
    if ($c.app) { $s = $sessions | Where-Object { $_.SourceAppUserModelId -like ('*' + $c.app + '*') } | Select-Object -First 1 }
    if (-not $s) { $s = $mgr.GetCurrentSession() }
    if (-not $s) { [Console]::Out.WriteLine('{"ok":false,"error":"nothing is playing or paused in any app"}'); [Console]::Out.Flush(); continue }
    $before = State $s
    $done = $true
    switch ($c.op) {
      'seek'  { $t = [double]$c.value; if ($c.relative) { $t += $before.current }; if ($t -lt 0) { $t = 0 }
                if ($before.duration -and $t -gt $before.duration) { $t = $before.duration }
                $done = Await ($s.TryChangePlaybackPositionAsync([long]($t * 10000000))) ([bool]) }
      'play'  { $done = Await ($s.TryPlayAsync()) ([bool]) }
      'pause' { $done = Await ($s.TryPauseAsync()) ([bool]) }
      'toggle' { $done = Await ($s.TryTogglePlayPauseAsync()) ([bool]) }
      'speed' { $done = Await ($s.TryChangePlaybackRateAsync([double]$c.value)) ([bool]) }
      default { }
    }
    Start-Sleep -Milliseconds $(if ($c.op -eq 'state') { 0 } else { 250 })
    $after = State $s
    $after.before = $before; $after.accepted = $done
    [Console]::Out.WriteLine(($after | ConvertTo-Json -Compress)); [Console]::Out.Flush()
  } catch { [Console]::Out.WriteLine((@{ ok = $false; error = ($_.Exception.Message -replace '[\r\n]', ' ') } | ConvertTo-Json -Compress)); [Console]::Out.Flush() }
}
"""


class _Desktop:
    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.broken = False

    def _start(self) -> bool:
        if self.proc is not None and self.proc.poll() is None:
            return True
        if self.broken or sys.platform != "win32":
            return False
        try:
            self.proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", "-"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.proc.stdin.write(HELPER.replace("\r", "") + "\n")
            self.proc.stdin.flush()
            first = self.proc.stdout.readline().strip()
            if first != "ready":
                raise OSError(first or "Windows' media controls did not answer")
            return True
        except Exception:
            self.broken = True
            self.close()
            return False

    def ask(self, cmd: dict, app: str = "") -> dict:
        with self.lock:
            if not self._start():
                return {"ok": False, "error": "Windows' media controls aren't available here"}
            try:
                self.proc.stdin.write(json.dumps({**cmd, "app": app}) + "\n")
                self.proc.stdin.flush()
                out = self.proc.stdout.readline()
                got = json.loads(out) if out.strip() else {"ok": False, "error": "no answer"}
            except Exception as exc:
                self.close()
                return {"ok": False, "error": f"Windows' media controls failed: {exc}"}
        if got.get("ok"):
            got["where"] = "app " + str(got.get("app") or "").split("!")[-1].split("\\")[-1][:40]
        return got

    def close(self) -> None:
        p, self.proc = self.proc, None
        if p is not None:
            try:
                p.kill()
            except Exception:
                pass


DESKTOP = _Desktop()


def warm() -> None:
    """Start Windows' helper ahead of time (it takes a second the first time), off the caller's thread."""
    threading.Thread(target=DESKTOP._start, daemon=True).start()


async def control(cmd: dict, *, page=None, front_is_browser: bool = False) -> tuple[str, str]:
    """Carry out a media command -> (status for the act result, error). `page` is an async callable that
    asks the web page in front (the extension) and returns its answer or None."""
    import asyncio

    web = None
    for attempt in range(3):  # a page still loading has no player yet: a moment's patience saves a whole turn
        if page is None:
            break
        try:
            web = await page(cmd)
        except Exception:
            web = None
        if isinstance(web, dict) and web.get("ok"):
            break
        if not (front_is_browser or (isinstance(web, dict) and web.get("focused"))) or attempt == 2:
            break
        await asyncio.sleep(1.0)
    use_web = isinstance(web, dict) and web.get("ok") and (web.get("focused", True) or front_is_browser)
    page_in_front = isinstance(web, dict) and (web.get("focused") or front_is_browser)
    if not use_web and page_in_front and cmd["op"] not in ("play", "pause", "toggle", "state"):
        # The page in front has no player: a time or speed meant for it must not move another app's sound.
        return "", (f"media {cmd['op']}: {web.get('error') or 'no player on this page'} (the video may not have "
                    "loaded yet, or a box on the page is in front of it: close that, then try again)")
    if use_web:
        before, after = web.get("before") or {}, web
        after.setdefault("where", "web page")
    else:
        got = await asyncio.to_thread(DESKTOP.ask, cmd)
        if not got.get("ok"):
            why = got.get("error") or "no player answered"
            if isinstance(web, dict) and web.get("error") and front_is_browser:
                why = f"{web['error']}; {why}"
            return "", f"media {cmd['op']}: {why}"
        before, after = got.get("before") or {}, got
        if cmd["op"] == "seek" and after.get("seekable") is False:
            return "", f"media seek: that player doesn't let anyone jump to a time ({describe(after)})"
        if cmd["op"] == "volume":
            return "", "media volume: Windows' media controls have no volume; use the app's own volume control"
    wrong = check(cmd, before, after)
    if wrong:
        return "", f"media {cmd['op']} didn't take: {wrong} ({describe(after)})"
    return f"ok: {describe(after)}", ""
