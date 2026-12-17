"""Streaming speech: words go to the recognizer as they arrive, the task can start
on a clear first step, the end of speech finishes at once, and nothing starts twice."""
import asyncio
import io
import tarfile

import pytest

from skyhand.audio import VoicePipeline
from skyhand.audio.local_stt import _safe_extract
from skyhand.decide.base import Answer

RATE = 16000
LOUD = b"\x00\x30" * (RATE // 50)  # 20 ms
QUIET = b"\x00\x00" * (RATE // 50)


class FakeStreamingSTT:
    """Hears one more word for every 200 ms of speech fed to it."""

    streaming = True
    name = "fake:streaming"

    def __init__(self, sentence):
        self.words = sentence.split()
        self.pos = 0  # words already finished
        self.samples = 0
        self.starts = self.finishes = 0

    async def start(self):
        self.starts += 1
        self.samples = 0

    async def feed(self, pcm, rate):
        self.samples += len(pcm) // 2
        return " ".join(self.words[self.pos: min(len(self.words), self.pos + self.samples // (rate // 5))])

    async def split(self, rate):  # the words so far, finished; listening goes on afresh
        self.samples = 0
        return await self.finish(rate)

    async def finish(self, rate):
        self.finishes += 1
        # the flush brings out the last words; a fresh stream goes on after the words already finished
        heard = self.words[self.pos:]
        self.pos = len(self.words)
        return " ".join(heard)

    async def transcribe(self, pcm, rate):  # pragma: no cover - not used when streaming
        raise AssertionError("streaming recognizers are fed chunk by chunk")


class FirstStepDecider:
    def __init__(self):
        self.asked = []

    async def decide(self, questions, *, text="", images=(), state=None):
        self.asked.append(text)
        ok = text.lower().startswith("open notepad")
        return [Answer(q.name, q.kind, probability=0.95 if q.name == "addressed_to_agent" or ok else 0.1)
                for q in questions]


async def chunks(speech_s, silence_s=0.8):
    for _ in range(int(speech_s * 50)):
        yield LOUD, RATE
        await asyncio.sleep(0)
    for _ in range(int(silence_s * 50)):
        yield QUIET, RATE
        await asyncio.sleep(0)


def test_streaming_starts_on_the_first_step_and_finishes_once():
    stt = FakeStreamingSTT("Open Notepad and write a thank you note to Ada")
    decider = FirstStepDecider()
    intents, finals, partials = [], [], []
    pipe = VoicePipeline(stt, decider, min_words_for_intent=2, on_intent=intents.append,
                         on_final=finals.append, on_partial=partials.append)
    asyncio.run(pipe.run(chunks(2.4)))
    assert intents == ["Open Notepad"]  # started after two words, long before the end
    assert finals == ["Open Notepad and write a thank you note to Ada"]
    assert stt.starts == 1 and stt.finishes == 1
    assert partials[0] == "Open" and partials[-1].endswith("to Ada")
    assert "Open" not in decider.asked  # one word is never enough


def test_streaming_without_early_start_still_delivers_the_request():
    stt = FakeStreamingSTT("Find the cheapest flight to Denver")
    intents, finals = [], []
    pipe = VoicePipeline(stt, FirstStepDecider(), min_words_for_intent=2, on_intent=intents.append,
                         on_final=finals.append)
    asyncio.run(pipe.run(chunks(1.6)))
    assert finals == ["Find the cheapest flight to Denver"]
    assert intents == ["Find the cheapest flight to Denver"]  # started once, from the final words


def test_cloud_final_reuses_a_partial_that_heard_everything():
    class CountingSTT:
        name = "fake:count"
        calls = 0

        async def transcribe(self, pcm, rate):
            CountingSTT.calls += 1
            return "turn on dark mode"

    pipe = VoicePipeline(CountingSTT(), None, partial_every_s=0.2)
    finals = []
    pipe.on_final = finals.append

    async def slow():
        for _ in range(60):  # 1.2 s speech, real time so partials run
            yield LOUD, RATE
            await asyncio.sleep(0.02)
        for _ in range(40):
            yield QUIET, RATE
            await asyncio.sleep(0.02)

    asyncio.run(pipe.run(slow()))
    partial_calls = sum(1 for e in pipe.events if e.kind == "partial")
    assert finals == ["turn on dark mode"]
    assert CountingSTT.calls == partial_calls  # no extra whole-clip transcription at the end


def test_model_download_refuses_paths_outside_the_folder(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo("../evil.txt")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    buf.seek(0)
    with tarfile.open(fileobj=buf) as tar, pytest.raises(ValueError):
        _safe_extract(tar, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_without_a_judge_nothing_starts_before_the_sentence_ends():
    stt = FakeStreamingSTT("Fill the contact form for Ada and send it")
    intents, finals = [], []
    pipe = VoicePipeline(stt, None, min_words_for_intent=2, on_intent=intents.append, on_final=finals.append)
    asyncio.run(pipe.run(chunks(2.0)))
    assert intents == finals == ["Fill the contact form for Ada and send it"]


class CountingDecider(FirstStepDecider):
    pass


def test_an_obvious_command_starts_without_asking_a_model():
    stt = FakeStreamingSTT("Open Spotify and play some jazz")
    decider = CountingDecider()
    intents, finals = [], []
    pipe = VoicePipeline(stt, decider, min_words_for_intent=2, on_intent=intents.append, on_final=finals.append)
    events = asyncio.run(pipe.run(chunks(1.6)))
    assert intents == ["Open Spotify"] and decider.asked == []
    (intent,) = [e for e in events if e.kind == "intent"]
    assert intent.decide_ms == 0.0
    assert finals == ["Open Spotify and play some jazz"]


def test_obvious_commands_also_start_early_without_a_judge():
    stt = FakeStreamingSTT("go to github.com and open my repositories")
    intents = []
    pipe = VoicePipeline(stt, None, min_words_for_intent=2, on_intent=intents.append)
    asyncio.run(pipe.run(chunks(1.8)))
    assert intents[0] == "go to github.com and"


@pytest.mark.parametrize("text, ok", [
    ("open Notepad", True), ("hey Skyhand, open the calculator", True), ("Can you close Teams", True),
    ("scroll down", True), ("new tab please", True), ("go to example.org now", True),
    ("open spot", False),  # a word still being heard
    ("open google", False),  # Google what? Docs, Drive...
    ("go to github.com", False),  # the address may still be growing
    ("open the", False), ("search YouTube for cats", False), ("open the contact form", False), ("open", False),
])
def test_what_counts_as_obvious(text, ok):
    from skyhand.audio.voice import obvious_command

    assert obvious_command(text) is ok


def _quiet_chunks_until_final(sentence, quick_end):
    """How many 20 ms chunks of silence pass before the final words arrive."""
    quiet = [0]
    finals = []

    async def mic():
        for _ in range(20):  # 0.4 s of speech: one or two words
            yield LOUD, RATE
            await asyncio.sleep(0)
        for _ in range(50):
            if not finals:
                quiet[0] += 1
            yield QUIET, RATE
            await asyncio.sleep(0)

    pipe = VoicePipeline(FakeStreamingSTT(sentence), None, on_final=finals.append, quick_end=quick_end)
    asyncio.run(pipe.run(mic()))
    return finals, quiet[0]


def test_a_whole_instant_command_ends_after_a_short_pause():
    finals, quiet = _quiet_chunks_until_final("left", lambda words: words == "left")
    assert finals == ["left"]
    assert quiet <= 10  # ~160 ms, not the usual 500


def test_other_words_wait_the_usual_pause():
    finals, quiet = _quiet_chunks_until_final("left menu", lambda words: words == "left")
    assert finals == ["left menu"]
    assert quiet >= 24  # "left" was heard first, but more followed: the usual wait


def test_words_before_a_pause_are_kept_once():
    """ "Hey Sky, [pause] open the settings": the words finished at the pause start the final, once."""
    finals = []

    async def mic():
        for n, loud in ((10, True), (10, False), (20, True), (40, False)):
            for _ in range(n):
                yield (LOUD if loud else QUIET), RATE
                await asyncio.sleep(0)

    pipe = VoicePipeline(FakeStreamingSTT("open the settings"), None, on_final=finals.append,
                         quick_end=lambda words: False)
    asyncio.run(pipe.run(mic()))
    assert finals == ["open the settings"]
