import asyncio

from skyhand.live.brain import BrainBackend, first_json
from skyhand.types import ToolSpec


def test_the_first_json_object_is_taken_from_a_reply():
    assert first_json('Sure.\n```json\n{"tool": "act", "args": {"lines": ["click @\\"Go {now}\\""]}}\n```') == \
        {"tool": "act", "args": {"lines": ['click @"Go {now}"']}}
    assert first_json("no call here") is None


class Scripted:
    supports_images = False
    name = "scripted"
    model = "scripted"

    def __init__(self, replies):
        self.replies, self.seen = list(replies), []

    async def stream(self, messages, images=(), max_tokens=0):
        self.seen.append([m.content for m in messages])
        yield self.replies.pop(0)


def test_a_text_model_calls_the_live_tools_turn_by_turn():
    async def run():
        p = Scripted(['{"tool": "act", "args": {"lines": ["click @\\"Search\\""]}}',
                      '{"tool": "finish", "args": {"summary": "searched"}}'])
        b = BrainBackend(p)
        await b.connect("You are Skyhand.", [ToolSpec("act", "", {}), ToolSpec("finish", "", {})])
        await b.send_text("search for it\nscreen: button 'Search'")
        got = [await asyncio.wait_for(b.q.get(), 1) for _ in range(2)]
        assert got[0].kind == "tool_call" and got[0].name == "act" and got[0].args["lines"] == ['click @"Search"']
        await b.send_tool_result(got[0].call_id, "act", {"ok": True, "screen": "Results for it"})
        got = [await asyncio.wait_for(b.q.get(), 1) for _ in range(2)]
        assert got[0].name == "finish"
        assert "Results for it" in p.seen[1][-1] and "JSON" in p.seen[1][0]
    asyncio.run(run())


def test_a_reply_without_a_call_is_said_to_the_user():
    async def run():
        b = BrainBackend(Scripted(['{"tool": "ask", "args": {"text": "Which date?"}}']))
        await b.connect("x", [])
        await b.send_text("book it")
        ev = await asyncio.wait_for(b.q.get(), 1)
        assert ev.kind == "transcript_out" and ev.text == "Which date?"
    asyncio.run(run())
