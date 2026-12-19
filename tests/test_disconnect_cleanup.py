import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from websockets.exceptions import ConnectionClosedOK

from skyhand.config import Config
from skyhand.server.session import Session


def test_closing_a_disconnected_session_releases_resources_without_sending():
    async def run():
        socket = SimpleNamespace(send=AsyncMock(side_effect=ConnectionClosedOK(None, None)))
        session = Session(Config(), socket)
        live = SimpleNamespace(close=AsyncMock(), abort_turn=AsyncMock(), backend=SimpleNamespace(name="fake"))
        session.live = live
        session.capture = SimpleNamespace(stop=Mock())
        session.telemetry = SimpleNamespace(close=Mock())

        await session.close()

        live.abort_turn.assert_awaited()
        live.close.assert_awaited_once()
        session.capture.stop.assert_called_once()
        session.telemetry.close.assert_called_once()
        socket.send.assert_not_awaited()

    asyncio.run(run())


def test_cleanup_finishes_even_when_the_backend_close_fails():
    async def run():
        session = Session(Config())
        session.live = SimpleNamespace(
            close=AsyncMock(side_effect=RuntimeError("close failed")),
            abort_turn=AsyncMock(),
        )
        session.capture = SimpleNamespace(stop=Mock())
        session.telemetry = SimpleNamespace(close=Mock())

        with pytest.raises(RuntimeError, match="close failed"):
            await session.close()

        session.capture.stop.assert_called_once()
        session.telemetry.close.assert_called_once()

    asyncio.run(run())


def test_the_live_session_closes_even_when_stopping_its_turn_fails():
    async def run():
        session = Session(Config())
        live = SimpleNamespace(close=AsyncMock(), abort_turn=AsyncMock(side_effect=RuntimeError("abort failed")),
                               backend=SimpleNamespace(name="fake"))
        session.live = live
        with pytest.raises(RuntimeError, match="abort failed"):
            await session.live_stop(notify=False)
        live.close.assert_awaited_once()
        assert session.live is None

    asyncio.run(run())
