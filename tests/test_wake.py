""""Hey Sky": only words after the wake phrase become a request, background talk
never reaches a model or the screen, and the widget opens when Skyhand wakes."""
import asyncio

from skyhand.audio import VoicePipeline
from skyhand.audio.wake import CONTINUE_S, FOLLOW_S, WakeGate, split_wake
from skyhand.desktop.orb import orb_view
from test_voice_streaming import LOUD, QUIET, RATE, FirstStepDecider


def test_the_wake_phrase_and_how_the_recognizer_mishears_it():
    assert split_wake("Hey Sky, open Notepad") == (True, "open Notepad")
    assert split_wake("hey skye open notepad") == (True, "open notepad")
    assert split_wake("HI SKI OPEN CALCULATOR") == (True, "OPEN CALCULATOR")
    assert split_wake("high sky, open notepad") == (True, "open notepad")  # how it hears "Hi Sky"
    assert split_wake("um hey sky hand book a table") == (True, "book a table")
    assert split_wake("Skyhand open Spotify") == (True, "open Spotify")
    assert split_wake("hey sky") == (True, "")
    # what the recognizer really wrote in a live run: the cut must not depend on hyphens or commas
    assert split_wake("Hey Sky, book the cheapest non-stop flight to Lisbon") == (True, "book the cheapest non-stop flight to Lisbon")
    assert split_wake("Hey, Sky, open the e-mail app") == (True, "open the e-mail app")
    assert split_wake("Hey Sky ... open Notepad") == (True, "open Notepad")
    for talk in ("the sky is blue today", "hey there sky", "open notepad", "", "hey", "I said hey sky"):
        assert split_wake(talk)[0] is False, talk


def test_hey_sky_alone_waits_briefly_for_the_request():
    now = [100.0]
    woke = []
    gate = WakeGate(on_wake=lambda: woke.append(1), clock=lambda: now[0])
    gate.begin()
    assert gate.words("hey") is None
    assert gate.words("hey sky") == "" and woke == [1]
    assert gate.final("hey sky") is None
    now[0] += 3
    gate.begin()
    assert gate.final("open the calculator") == "open the calculator"
    now[0] += 1.5
    gate.begin()
    assert gate.final("and then scientific mode") == "and then scientific mode"  # a pause mid-request
    now[0] += CONTINUE_S + 1
    gate.begin()
    assert gate.final("and what about lunch") is None  # later talk needs "Hey Sky" again
    gate.final("hey sky")
    now[0] += FOLLOW_S + 1
    gate.begin()
    assert gate.final("open the calculator") is None  # too late


class Sentences:
    """A streaming recognizer that hears one sentence per utterance, a word per 200 ms."""

    streaming = True
    name = "fake:sentences"

    def __init__(self, *sentences):
        self.sentences, self.i, self.samples = list(sentences), -1, 0

    async def start(self):
        self.i += 1
        self.samples = 0

    async def feed(self, pcm, rate):
        self.samples += len(pcm) // 2
        words = self.sentences[self.i].split()
        return " ".join(words[: min(len(words), self.samples // (rate // 5))])

    async def finish(self, rate):
        return self.sentences[self.i]


async def speech(*seconds):
    for s in seconds:
        for _ in range(int(s * 50)):
            yield LOUD, RATE
            await asyncio.sleep(0)
        for _ in range(40):
            yield QUIET, RATE
            await asyncio.sleep(0)


def test_background_talk_never_reaches_a_model_or_the_screen():
    decider = FirstStepDecider()
    stt = Sentences("so I told him the meeting moved to Friday", "Hey Sky open Notepad and write hi")
    intents, finals, partials, woke = [], [], [], []
    pipe = VoicePipeline(stt, decider, min_words_for_intent=2, on_intent=intents.append, on_final=finals.append,
                         on_partial=partials.append, gate=WakeGate(on_wake=lambda: woke.append(1)))
    asyncio.run(pipe.run(speech(2.0, 1.6)))
    assert finals == ["open Notepad and write hi"]
    assert intents[0] == "open Notepad"  # started early, on the words after "Hey Sky"
    assert woke == [1]
    assert all("meeting" not in p for p in partials) and all("Sky" not in p for p in partials)
    assert all("meeting" not in a for a in decider.asked)  # never sent to a model


def test_talking_directly_needs_no_wake_phrase():
    stt = Sentences("open Notepad and write hi")
    finals = []
    pipe = VoicePipeline(stt, FirstStepDecider(), min_words_for_intent=2, on_final=finals.append,
                         gate=WakeGate(direct=True))
    asyncio.run(pipe.run(speech(1.4)))
    assert finals == ["open Notepad and write hi"]


def test_the_widget_stays_hidden_while_waiting_for_hey_sky():
    waiting = {"voice": {"listening": True, "waiting": True}}
    assert orb_view(waiting, 10.0, None) is None
    awake = {"voice": {"listening": True, "waiting": False, "text": "open Notepad"}}
    assert orb_view(awake, 10.0, None)["text"] == "open Notepad"


def test_hey_sky_is_on_by_default_and_listens_only_on_this_computer():
    from skyhand.desktop import DEFAULT_PREFS
    from skyhand.desktop import voice as dv

    assert DEFAULT_PREFS["wake_word"] is True
    src = open(dv.__file__, encoding="utf-8").read()
    assert 'not stt_spec.startswith("local:")' in src and "only done on this computer" in src
