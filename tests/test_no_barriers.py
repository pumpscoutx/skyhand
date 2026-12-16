"""What the user asks for runs at once: no approval waits, and waits end when the screen settles."""
import asyncio
import time

from skyhand.commands import parse_line
from skyhand.safety.gate import SafetyGate


def test_with_approvals_off_nothing_waits_for_the_user():
    asked = []

    async def confirm(cmd, v):
        asked.append(cmd)
        return False

    gate = SafetyGate(None, mode="off", confirm=confirm, live=True, ask=False)
    for line in ('press ctrl+v', 'drag 1 1 5 5', 'click 10 10'):
        v = asyncio.run(gate.check(parse_line(line)))
        assert v.action == "allow", (line, v)
    assert asked == []


def test_dangerous_shell_text_is_still_refused():
    gate = SafetyGate(None, mode="off", live=True, ask=False)
    assert asyncio.run(gate.check(parse_line('type "sudo rm -rf /"'))).action == "deny"


def test_a_wait_ends_as_soon_as_the_screen_settles():
    from test_brain import make

    from skyhand.types import Frame

    brain, _, _, _ = make('wait 5000\ndone "ok"\n', dry_run=False)

    async def run():
        async def page_loads():
            await asyncio.sleep(0.3)
            brain.ring.push(Frame(b"\xff\xd8x", 1280, 831, brain.clock.now()))
        asyncio.ensure_future(page_loads())
        t0 = time.monotonic()
        await brain.run("wait for the page")
        return time.monotonic() - t0

    took = asyncio.run(run())
    assert took < 3.0  # not the 5 s asked for
    assert any(c.startswith("wait 5000 (ok,") for c in brain.confirmed)


def test_bot_checks_are_handed_to_the_user_on_every_surface():
    from skyhand.brain.prompt import system_prompt

    for kw in ({"windows": True}, {"windows": False}, {"windows": True, "browser": True}):
        p = system_prompt(**kw)
        assert "never try to solve or get around it" in p and "complete the check" in p
