"""Closing a chat stream stops the agent before its next action."""

import asyncio
import threading
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from openjarvis.agents.cancellation import cancel_event  # noqa: E402
from openjarvis.server import routes  # noqa: E402


def test_closing_the_stream_cancels_the_run(monkeypatch):
    started, closed, seen = threading.Event(), threading.Event(), []

    def handle(*_args, **_kwargs):
        started.set()
        closed.wait(5)
        seen.append(cancel_event.get().is_set())

    monkeypatch.setattr(routes, "_handle_agent", handle)

    async def scenario():
        request = MagicMock(messages=[])
        response = await routes._handle_agent_stream(MagicMock(), "m", request)

        async def read():
            async for _ in response.body_iterator:
                pass

        reader = asyncio.create_task(read())
        await asyncio.to_thread(started.wait, 5)
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        closed.set()

    asyncio.run(scenario())
    assert seen == [True]
