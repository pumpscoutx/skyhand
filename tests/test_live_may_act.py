"""Live agent must not move the mouse or use tools unless a request is active."""
import asyncio
import types

from skyhand.live.agent import LiveAgent


def test_tools_are_refused_while_not_authorized():
    blocked: list[str] = []

    class Backend:
        name = "fake"

        async def send_tool_result(self, call_id, name, result):
            blocked.append(name)

    agent = LiveAgent.__new__(LiveAgent)
    agent.may_act = False
    agent.s = types.SimpleNamespace(clock=types.SimpleNamespace(now=lambda: 0.0))
    agent.backend = Backend()
    agent.metrics = types.SimpleNamespace(errors=[])

    async def run():
        from skyhand.live.base import LiveEvent

        ev = LiveEvent(kind="tool_call", name="act", args={"lines": ['click @"OK"']}, call_id="1")
        await agent._tool(ev)

    asyncio.run(run())
    assert blocked == ["act"]