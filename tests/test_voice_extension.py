"""Voice through the browser extension: the link tells the extension when the
words are a complete request (the extension starts the task, so its panel
tracks it), then passes later words to the running task. One utterance never
starts twice."""
import asyncio
import json

from skyhand.config import Config
from skyhand.server.extension import ExtensionLink


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send(self, raw):
        self.sent.append(json.loads(raw))


class FakeBrain:
    def __init__(self):
        self.task_from_partial = False
        self.updates = []

    def add_utterance(self, text, final=True):
        self.updates.append((text, final, self.task_from_partial))


def kinds(ws):
    return [m["type"] for m in ws.sent]


async def _link():
    ws = FakeWS()
    return ExtensionLink(ws, Config()), ws


def test_intent_starts_once_and_later_words_correct_the_task():
    async def go():
        link, ws = await _link()
        link._voice_intent("open the pricing page")
        link._voice_intent("open the pricing page")  # same utterance: asked once
        await asyncio.sleep(0)
        assert kinds(ws).count("voice.intent") == 1
        # The extension starts the task; the brain is not up yet: the words wait.
        link.task = asyncio.ensure_future(asyncio.sleep(1))
        link._voice_partial("open the pricing page and compare plans")
        assert link._pending_utterance == ("open the pricing page and compare plans", False)
        brain = FakeBrain()
        link.brain = brain
        link._voice_final("open the pricing page and compare the pro plans")
        await asyncio.sleep(0)
        assert brain.updates == [("open the pricing page and compare the pro plans", True, True)]
        assert kinds(ws).count("voice.intent") == 1  # the final did not start a second task
        link.task.cancel()

    asyncio.run(go())


def test_final_without_early_start_starts_the_task():
    async def go():
        link, ws = await _link()
        link._voice_final("summarize this page")
        await asyncio.sleep(0)
        assert ws.sent[-1] == {"type": "voice.intent", "text": "summarize this page"}

    asyncio.run(go())


def test_voice_state_reaches_the_extension():
    async def go():
        link, ws = await _link()
        link._voice_changed({"listening": True, "level": 0.4, "text": "open", "final": False, "error": "", "stt": "x"})
        await asyncio.sleep(0)
        assert ws.sent[-1]["type"] == "voice.state" and ws.sent[-1]["listening"] is True

    asyncio.run(go())
