"""Talking to the desktop app: the task starts on the first complete partial,
later words correct it, and one utterance never runs twice."""
import asyncio

import pytest

from skyhand import desktop
from skyhand.config import Config
from skyhand.decide.base import Answer
from skyhand.desktop import voice as voice_mod
from skyhand.desktop.voice import VoiceSession, level, voice_setup


class GrowingSTT:
    """Each call hears a few more words of the sentence."""

    name = "fake:growing"

    def __init__(self, sentence: str):
        self.words = sentence.split()
        self.heard_s = 0.0

    async def transcribe(self, pcm, rate):
        self.heard_s += len(pcm) / 2 / rate
        n = min(len(self.words), max(1, int(self.heard_s * 3)))
        if n >= len(self.words) or self.heard_s >= len(self.words) / 2.8:
            return " ".join(self.words)
        return " ".join(self.words[:n])


class WordCountDecider:
    """Addressed to us; complete once it has 5 words."""

    async def decide(self, questions, *, text="", images=(), state=None):
        return [Answer(q.name, q.kind, probability=0.95 if q.name == "addressed_to_agent" or len(text.split()) >= 5 else 0.1)
                for q in questions]


def speech(seconds: float, rate=16000):
    """Audio at the pace a microphone delivers it: the pipeline paces its partials by
    wall time, so audio faster than real time made the test depend on machine speed."""
    loud = (b"\x00\x30" * int(rate * 0.02))
    quiet = b"\x00\x00" * int(rate * 0.02)

    async def gen():
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        chunks = [loud] * int(seconds / 0.02) + [quiet] * 60
        for i, pcm in enumerate(chunks):
            yield pcm, rate
            await asyncio.sleep(max(0.0, t0 + (i + 1) * 0.02 - loop.time()))

    return gen()


class FakeBrain:
    def __init__(self):
        self.task_from_partial = False
        self.updates = []

    def add_utterance(self, text, final=True):
        self.updates.append((text, final, self.task_from_partial))


@pytest.fixture(autouse=True)
def loudness_alone(tmp_path, monkeypatch):
    """The made-up speech here is a steady tone: the neural detector, where this PC has it, rightly hears no words in it."""
    monkeypatch.setattr("skyhand.audio.vad.silero_path", lambda data_dir: tmp_path / "none.onnx")


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    a = desktop.DesktopApp(Config())
    a.prefs["engine"] = "loop"  # the early start and its corrections are the loop's; live has its own test below
    started = []
    brain = FakeBrain()

    def fake_start(text, live, by_voice=False):
        started.append(text)

        async def work():
            a.hold["brain"] = brain
            try:
                await asyncio.sleep(6.0)
            finally:
                a.hold.pop("brain", None)

        a.runner = asyncio.ensure_future(work())

    a.start_task = fake_start
    a.quick = FakeQuick()  # never press real keys in tests
    a.eyes = FakeEyes([])  # nor read the real screen
    a._model_used_at = float("inf")  # nor wake a real model
    return a, started, brain


class FakeQuick:
    def __init__(self):
        self.pressed = []

    def why_not(self):
        return None

    def press(self, keys):
        self.pressed.append(keys)

    def click(self, x, y):
        self.pressed.append(("click", x, y))

    def click_element(self, el):
        self.click(el.x + el.w / 2, el.y + el.h / 2)


def test_task_starts_before_speech_ends_and_later_words_correct_it(app, monkeypatch):
    a, started, brain = app
    sentence = "in notepad write a thank you note to ada for the flowers please"  # not an obvious command: the judge decides

    monkeypatch.setattr("skyhand.audio.make_stt", lambda spec, cfg: GrowingSTT(sentence))
    monkeypatch.setattr("skyhand.decide.get_decider", lambda spec, cfg: WordCountDecider())
    monkeypatch.setattr(voice_mod, "voice_setup", lambda cfg: ("fake:x", "structured:fake"))
    monkeypatch.setattr(voice_mod, "PARTIAL_EVERY_S", 0.05)

    async def run():
        a.loop = asyncio.get_running_loop()
        s = VoiceSession(a.cfg, a._voice_changed, a._voice_intent, a._voice_final, chunks=speech(5.5),
                         on_partial=a._voice_partial)
        a.voice = s
        s.start()
        await s.task
        for _ in range(50):
            if brain.updates and brain.updates[-1][1]:
                break
            await asyncio.sleep(0.05)
        if a.runner and not a.runner.done():
            await a.runner

    asyncio.run(asyncio.wait_for(run(), 20))
    assert len(started) == 1, started  # one utterance, one task
    assert len(started[0].split()) >= 5
    assert len(started[0].split()) < len(sentence.split())  # it started before the sentence was complete
    assert brain.updates, "later words never reached the running task"
    assert brain.updates[-1][0] == sentence and brain.updates[-1][1] is True
    assert all(fp for _, _, fp in brain.updates)  # each update replaces the early request


def test_final_after_task_ended_does_not_run_it_again(app):
    a, started, brain = app

    async def run():
        a.loop = asyncio.get_running_loop()
        a._voice_intent("open notepad and write")
        await a.runner
        a._voice_final("open notepad and write a note")

    asyncio.run(run())
    assert started == ["open notepad and write"]


def test_the_live_engine_starts_once_on_the_finished_words(app, monkeypatch):
    a, started, brain = app
    a.prefs["engine"] = "live"

    class Engine:
        busy, agent = False, None

        async def warm(self):
            pass

    monkeypatch.setattr(a, "_engine", lambda: Engine())  # never open a real session

    async def run():
        a.loop = asyncio.get_running_loop()
        a._voice_intent("open notepad and write")
        assert started == []  # half a request never starts a live task
        a._voice_final("open notepad and write a note")
        await asyncio.sleep(0.01)
        a.runner.cancel()

    asyncio.run(run())
    assert started == ["open notepad and write a note"]


def test_more_words_after_a_pause_add_to_the_request(app):
    """Run 4 of the live voice test: "book the cheapest nonstop flight ... for two people." [pause]
    "Pick two window seats ..." The second sentence must reach the task while it's said, added to the first."""
    a, started, brain = app

    async def run():
        a.loop = asyncio.get_running_loop()
        a._voice_intent("book the cheapest nonstop flight")
        a._voice_partial("book the cheapest nonstop flight to Lisbon for two people")
        a._voice_final("book the cheapest nonstop flight to Lisbon for two people.")
        await asyncio.sleep(0.05)
        a._voice_partial("Pick two window")
        a._voice_partial("Pick two window seats and check out")
        a._voice_final("Pick two window seats and check out as Ada.")
        a.runner.cancel()

    asyncio.run(run())
    assert started == ["book the cheapest nonstop flight"]
    first = "book the cheapest nonstop flight to Lisbon for two people."
    texts = [u[0] for u in brain.updates]
    assert f"{first} Pick two window seats and check out" in texts  # heard while still being said
    assert brain.updates[-1] == (f"{first} Pick two window seats and check out as Ada.", True, True)
    assert all(t.startswith("book the cheapest") for t in texts)  # never replaced by the second sentence alone


def test_voice_setup_prefers_this_computer(monkeypatch):
    from skyhand.audio import local_stt

    cfg = Config()
    cfg.provider = "openrouter:openai/gpt-6-luna"
    monkeypatch.setattr(Config, "api_key", lambda self, v: "k" if v == "openrouter" else None)
    monkeypatch.setattr(local_stt, "available", lambda: True)
    stt, dec = voice_setup(cfg)
    assert stt == f"local:{local_stt.MODEL}" and dec == f"structured:openrouter:{voice_mod.OPENROUTER_INTENT}"
    # No key: speech still works on this computer; only the early start needs a model.
    monkeypatch.setattr(Config, "api_key", lambda self, v: None)
    assert voice_setup(cfg) == (f"local:{local_stt.MODEL}", None)


def test_voice_setup_online_when_not_installed(monkeypatch):
    from skyhand.audio import local_stt

    cfg = Config()
    cfg.provider = "openrouter:openai/gpt-6-luna"
    monkeypatch.setattr(local_stt, "available", lambda: False)
    monkeypatch.setattr(Config, "api_key", lambda self, v: "k" if v == "openrouter" else None)
    assert voice_setup(cfg)[0].startswith("openrouter:")
    monkeypatch.setattr(Config, "api_key", lambda self, v: None)
    with pytest.raises(ValueError, match="Install voice"):
        voice_setup(cfg)


def test_level_meter_range():
    assert level(b"\x00\x00" * 320) == 0.0
    assert 0.5 < level(b"\x00\x40" * 320) <= 1.0


def test_cursor_preference(app):
    a, _, _ = app
    assert a.prefs["cursor"] is True
    a.set_prefs({"cursor": False})
    assert a.prefs["cursor"] is False
    a.set_prefs({"cursor": "no"})  # wrong type: ignored
    assert a.prefs["cursor"] is False


def test_a_silent_microphone_is_reported(monkeypatch):
    monkeypatch.setattr(voice_mod, "MUTED_AFTER_S", 0.2)
    monkeypatch.setattr(voice_mod, "voice_setup", lambda cfg: ("fake:", None))
    states = []

    async def zeros():
        for _ in range(40):
            yield b"\x00\x00" * 320, 16000
            await asyncio.sleep(0.01)

    async def run():
        s = VoiceSession(Config(), states.append, lambda t: None, lambda t: None, chunks=zeros())
        s.start()
        await s.task

    asyncio.run(run())
    assert any(st.get("hint") == voice_mod.MIC_OFF for st in states)


def test_words_said_while_the_model_loads_are_kept(monkeypatch):
    import time as _time

    from test_voice_streaming import FakeStreamingSTT

    sentence = "fill the contact form for ada"

    def slow_stt(spec, cfg):
        _time.sleep(0.6)  # the speech model loading
        return FakeStreamingSTT(sentence)

    monkeypatch.setattr("skyhand.audio.make_stt", slow_stt)
    monkeypatch.setattr(voice_mod, "voice_setup", lambda cfg: ("fake:x", None))
    states, finals = [], []
    t0 = _time.monotonic()

    async def run():
        s = VoiceSession(Config(), lambda st: states.append((_time.monotonic() - t0, dict(st))), lambda t: None,
                         finals.append, chunks=speech(1.4))
        s.start()
        await s.task

    asyncio.run(asyncio.wait_for(run(), 15))
    first_listening = next(t for t, st in states if st.get("listening"))
    assert first_listening < 0.3  # "Listening" at once, not after the load
    assert finals == [sentence]  # and the start of the sentence wasn't lost


def test_key_words_press_at_once_and_other_words_join_the_task(app):
    """ "Hey Sky, open the 2048 game", then "left", "right": each is pressed the moment it's said,
    with no model call; "click try again" is more for the task, added to the request."""
    a, started, brain = app

    async def run():
        a.loop = asyncio.get_running_loop()
        a._voice_intent("open the 2048 game")
        a._voice_final("open the 2048 game")
        await asyncio.sleep(0.05)
        for said in ("left", "right"):
            a._voice_intent(said)
            a._voice_final(said)
        a._voice_final("click try again")
        await asyncio.sleep(0.1)
        a.runner.cancel()

    asyncio.run(run())
    assert a.quick.pressed == [["left"], ["right"]]
    assert started == ["open the 2048 game"]
    assert brain.updates[-1][0] == "open the 2048 game, click try again"


def test_key_words_when_idle_press_without_a_task(app):
    a, started, brain = app

    async def run():
        a.loop = asyncio.get_running_loop()
        a._voice_intent("up up")
        a._voice_final("up up")
        await asyncio.sleep(0.1)

    asyncio.run(run())
    assert a.quick.pressed == [["up", "up"]]
    assert started == []


class FakeEyes:
    def __init__(self, elements):
        self.els = elements

    def prefetch(self):
        pass

    async def elements(self):
        return self.els


def _el(name, x=100, y=200, role="button"):
    from skyhand.act.ax import SeenElement as Element

    return Element(role, name, "", x, y, 80, 30, True, True)


@pytest.mark.skipif(__import__("sys").platform not in ("win32", "darwin"), reason="clicks by name read the screen's elements")
def test_click_by_name_happens_at_once_or_goes_to_the_model(app):
    a, started, brain = app
    a.eyes = FakeEyes([_el("New Game", 10, 10), _el("Try again", 100, 200)])

    async def run():
        a.loop = asyncio.get_running_loop()
        a._voice_intent("Hey Sky, click try again")
        a._voice_final("Hey Sky, click try again")
        await asyncio.sleep(0.1)
        a._voice_intent("click the blue square")
        a._voice_final("click the blue square")
        await asyncio.sleep(0.1)
        if a.runner:
            a.runner.cancel()

    asyncio.run(run())
    assert a.quick.pressed == [("click", 140.0, 215.0)]
    assert started == ["click the blue square"]  # nothing on screen has that name: the model decides


def test_talking_wakes_an_idle_model_once(app, monkeypatch):
    a, started, brain = app
    calls = []

    class P:
        base_url = "https://example.invalid/v1"

        async def stream(self, messages, max_tokens=0, **kw):
            calls.append(max_tokens)
            yield "ok"

    monkeypatch.setattr("skyhand.providers.get_provider", lambda spec, cfg: P())
    a._model_used_at = -1e9

    async def run():
        a.loop = asyncio.get_running_loop()
        a._voice_partial("open the")
        a._voice_partial("open the settings")  # still warm: no second request
        await asyncio.sleep(0.05)

    asyncio.run(run())
    assert calls == [8]
