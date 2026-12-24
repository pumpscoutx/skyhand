"""Speaks Skyhand's short replies aloud.

Sky's own voice (audio/tts.py: a natural on-device model) when it is downloaded and this computer makes speech
faster than it plays; until then, and on a computer too slow for it, the voice built into Windows. The model is
fetched in the background the first time a reply is spoken.

For the Windows voice one hidden PowerShell process (System.Speech) is started on the first reply and
kept running, so later replies start in milliseconds. `speaking` is true while a
reply plays (and a moment after), so the microphone can ignore Skyhand's own voice.
Elsewhere (macOS: the Mac app speaks itself) `available` is False and nothing happens.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time

SCRIPT = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.Rate = 1
[Console]::InputEncoding = [Text.Encoding]::UTF8
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null) { break }
  if ($line -ne '') { try { $s.Speak($line) } catch {} }
  [Console]::Out.WriteLine('done'); [Console]::Out.Flush()
}
"""
TAIL_S = 0.4  # the room echo after the last word
MAX_CHARS = 300


def speakable(text: str) -> str:
    """Plain words for the voice: no markdown, links, or long runs."""
    t = re.sub(r"`{1,3}[^`]*`{1,3}", "", str(text))
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"[*_#>|]+", "", t)
    t = " ".join(t.split())
    if len(t) > MAX_CHARS:
        cut = t[:MAX_CHARS].rsplit(". ", 1)[0]
        t = cut if len(cut) > 40 else t[:MAX_CHARS]
    return t


class Speaker:
    available = sys.platform == "win32"

    def __init__(self, data_dir: str | None = None, voice=lambda: "female") -> None:
        self.data_dir = data_dir
        self.voice = voice  # () -> "female" | "male", read when the model is first loaded
        self.neural = None  # tts.NeuralVoice once its model is here
        self._fetching = False
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._busy_until = 0.0
        self._pending = 0

    @property
    def speaking(self) -> bool:
        return self._pending > 0 or time.monotonic() < self._busy_until

    def _start(self) -> None:
        self.proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), text=True, encoding="utf-8", bufsize=1)
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _read(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout:  # one "done" per reply
            if line.strip() == "done":
                with self._lock:
                    self._pending = max(0, self._pending - 1)
                    self._busy_until = time.monotonic() + TAIL_S
        with self._lock:
            self._pending = 0

    def _neural_ready(self):
        """Sky's own voice, if it is here and fast enough on this computer; starts fetching it otherwise."""
        n = self.neural
        if n is not None:
            return None if n.too_slow else n
        if not self.available or not self.data_dir or os.environ.get("SKYHAND_SYSTEM_VOICE"):  # (macOS speaks itself)
            return None
        try:
            from ..audio import local_stt, tts
        except Exception:
            return None
        if not local_stt.available():
            return None
        if tts.installed(self.data_dir):
            try:
                self.neural = tts.NeuralVoice(self.data_dir, self.voice(), on_done=self._done)
                threading.Thread(target=self.neural.load, daemon=True).start()  # ~2 s, off the reply's path
            except Exception:
                return None
            return None  # still loading: this reply uses the system voice
        if not self._fetching:
            self._fetching = True

            def fetch():
                import asyncio

                try:
                    asyncio.run(tts.ensure_model(self.data_dir))
                except Exception:
                    self._fetching = False  # try again on a later reply

            threading.Thread(target=fetch, daemon=True, name="sky-voice-fetch").start()
        return None

    def _done(self) -> None:
        with self._lock:
            self._pending = max(0, self._pending - 1)
            self._busy_until = time.monotonic() + TAIL_S

    def warm(self) -> None:
        """Start the voice ahead of the first reply (about a second, once)."""
        n = self._neural_ready()
        if n is not None or (self.neural is not None and not self.neural.too_slow):
            return
        if self.available and (self.proc is None or self.proc.poll() is not None):
            try:
                self._start()
            except OSError:
                self.available = False

    def say(self, text: str) -> None:
        text = speakable(text)
        if not text:
            return
        n = self._neural_ready()
        if n is not None and n._tts is not None:
            with self._lock:
                self._pending += 1
                self._busy_until = time.monotonic() + 3 + len(text) * 0.09  # until its audio has played
            n.say(text)
            return
        if not self.available:
            return
        if self.proc is None or self.proc.poll() is not None:
            try:
                self._start()
            except OSError:
                self.available = False
        if not self.available or self.proc is None:
            return
        with self._lock:
            self._pending += 1
            self._busy_until = time.monotonic() + 2 + len(text) * 0.09  # until "done" arrives
        try:
            self.proc.stdin.write(text.replace("\n", " ") + "\n")
            self.proc.stdin.flush()
        except OSError:
            with self._lock:
                self._pending = 0
            self.proc = None

    def stop(self) -> None:
        """Cut the reply short (you started talking, or pressed stop)."""
        if self.neural is not None:
            self.neural.stop()
        proc, self.proc = self.proc, None
        with self._lock:
            self._pending = 0
            self._busy_until = time.monotonic() + TAIL_S
        if proc is not None and proc.poll() is None:
            proc.kill()

    def close(self) -> None:
        self.stop()
