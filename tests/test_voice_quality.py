"""Sky's voice: phrases for quick speech, the speech detector, and background talk while a task runs."""
import asyncio
from pathlib import Path

import pytest

from skyhand.audio import tts
from skyhand.audio.vad import EnergyVAD, make_vad
from skyhand.audio.voice import VoicePipeline, related_words


def test_a_reply_is_cut_into_short_phrases_so_speech_starts_at_once():
    parts = tts.phrases("Done. I opened your downloads folder, and sorted every file by the date it was changed.")
    assert parts[0] == "Done."
    assert len(parts) >= 3 and all(len(p) <= 60 for p in parts)
    assert " ".join(parts) == "Done. I opened your downloads folder, and sorted every file by the date it was changed."


def test_pcm_drops_the_silence_at_both_ends():
    out = tts.pcm16([0.0] * 5000 + [0.5] * 100 + [0.0] * 9000)
    assert len(out) // 2 < 5000 + 100 + 9000
    assert len(out) // 2 >= 100


def test_without_its_model_the_detector_is_loudness(tmp_path):
    assert type(make_vad(16000, tmp_path)) is EnergyVAD
    assert type(make_vad(44100, tmp_path)) is EnergyVAD


def test_words_that_sound_meant_for_sky():
    assert related_words("stop")
    assert related_words("Sky, what's the weather like")
    assert related_words("now the second one")
    assert not related_words("yeah I told him we'd be there around eight or so")


class _STT:
    name = "fake"

    async def transcribe(self, pcm, rate):
        return ""


class _Decider:
    def __init__(self, p):
        self.p = p

    async def decide(self, questions, text=""):
        from types import SimpleNamespace

        return [SimpleNamespace(probability=self.p) for _ in questions]


def _finals(p, doing, text):
    got = []
    pipe = VoicePipeline(_STT(), _Decider(p) if p is not None else None, on_final=got.append, context=lambda: doing)
    pipe._fired = False  # (set by run() before any speech)
    asyncio.run(pipe._finish_text(text, 0.0))
    return got


def test_background_talk_does_not_cut_into_a_running_task():
    chatter = "yeah I told him we'd be there around eight or so"
    assert _finals(0.65, "open my email", chatter) == []  # unsure while busy: left alone
    assert _finals(0.65, "", chatter) == [chatter]  # idle: the usual bar
    assert _finals(0.9, "open my email", "and reply to the one from Sam") == ["and reply to the one from Sam"]


def test_without_a_judge_only_command_like_words_cut_in():
    assert _finals(None, "open my email", "yeah I told him we'd be there around eight or so") == []
    assert _finals(None, "open my email", "stop") == ["stop"]
    assert _finals(None, "", "yeah I told him we'd be there around eight or so") != []


def test_right_after_a_task_a_follow_up_uses_the_usual_bar():
    assert _finals(0.6, "Just finished: open my email", "now reply to Sam") == ["now reply to Sam"]


MODELS = Path.home() / ".skyhand" / "models"


@pytest.mark.skipif(not (MODELS / "silero_vad_v5.onnx").is_file(), reason="speech detector not downloaded")
def test_the_neural_detector_ignores_loud_noise():
    import array
    import random

    vad = make_vad(16000, MODELS.parent)
    rnd = random.Random(1)
    noise = array.array("h", (int(rnd.uniform(-1, 1) * 0.3 * 32767) for _ in range(32000))).tobytes()
    starts = sum(1 for i in range(0, len(noise), 640) for e in vad.feed(noise[i:i + 640]) if e.kind == "start")
    assert starts == 0
