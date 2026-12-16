"""Spoken replies: plain words, and the microphone ignores Skyhand's own voice."""
import asyncio
import sys

import pytest

from skyhand.config import Config
from skyhand.desktop import spoken_result
from skyhand.desktop.speaker import Speaker, speakable
from skyhand.desktop.voice import VoiceSession


def test_replies_are_read_as_plain_words():
    assert speakable("**Done.** See [the doc](https://x.y) or `code` https://a.b") == "Done. See the doc or"
    assert len(speakable("word. " * 200)) <= 300


def test_the_result_is_short_and_honest():
    assert spoken_result({"status": "done", "summary": "Opened Notepad"}) == "Opened Notepad"
    assert spoken_result({"status": "error", "error": "no window"}) == "I couldn't finish that. no window"


def test_the_microphone_hears_silence_while_skyhand_speaks(monkeypatch):
    from skyhand.desktop import voice as voice_mod

    monkeypatch.setattr(voice_mod, "voice_setup", lambda cfg: ("fake:", None))
    seen = []

    class Ears:
        name = "fake:ears"

        async def transcribe(self, pcm, rate):
            seen.append(max(pcm, default=0))
            return ""

    monkeypatch.setattr("skyhand.audio.make_stt", lambda spec, cfg: Ears())

    async def loud():
        for _ in range(60):
            yield b"\x00\x40" * 320, 16000
            await asyncio.sleep(0.002)

    async def run():
        s = VoiceSession(Config(), lambda st: None, lambda t: None, lambda t: None, chunks=loud(), muted=lambda: True)
        s.start()
        await s.task

    asyncio.run(run())
    assert all(v == 0 for v in seen)  # it only ever heard silence


@pytest.mark.skipif(sys.platform != "win32" or not __import__("os").environ.get("SKYHAND_AUDIO_TESTS"),
                    reason="plays sound: set SKYHAND_AUDIO_TESTS=1")
def test_the_windows_voice_speaks_and_reports_when_done():
    import time

    sp = Speaker()
    sp.say("Done.")
    assert sp.speaking
    t0 = time.monotonic()
    while sp.speaking and time.monotonic() - t0 < 30:
        time.sleep(0.05)
    sp.close()
    assert not sp.speaking
