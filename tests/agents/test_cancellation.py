"""An interrupted agent must not act any more."""

import threading
from unittest.mock import MagicMock

import pytest

from openjarvis.agents.cancellation import AgentCancelled, cancel_event
from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


class LightTool(BaseTool):
    tool_id = "light"
    used = 0

    @property
    def spec(self):
        return ToolSpec(name="light", description="Switch the light.")

    def execute(self, **params):
        self.used += 1
        return ToolResult(tool_name="light", content="done", success=True)


@pytest.mark.parametrize("stopped", [True, False])
def test_stop_while_thinking_prevents_the_action(stopped):
    event = threading.Event()
    call = {"id": "1", "name": "light", "arguments": "{}"}
    answers = [{"content": "", "tool_calls": [call]}, {"content": "Fait."}]

    def generate(*_args, **_kwargs):
        if stopped:
            event.set()  # the user interrupts during the inference
        return answers.pop(0)

    engine = MagicMock(engine_id="mock")
    engine.generate.side_effect = generate
    tool = LightTool()
    agent = OrchestratorAgent(engine, "m", tools=[tool])
    token = cancel_event.set(event)
    try:
        if stopped:
            with pytest.raises(AgentCancelled):
                agent.run("allume")
        else:
            assert agent.run("allume").content == "Fait."
    finally:
        cancel_event.reset(token)
    assert tool.used == (0 if stopped else 1)
