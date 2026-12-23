"""Let a caller stop an agent run between two steps.

A thread cannot be killed, so an agent whose user pressed "stop" used to carry
on and act: switching lights or creating reminders after the fact. The caller
sets an event here, and the agent checks it before each step.
"""

from __future__ import annotations

import threading
from contextvars import ContextVar
from typing import Optional

cancel_event: ContextVar[Optional[threading.Event]] = ContextVar(
    "agent_cancel_event", default=None
)


class AgentCancelled(Exception):
    """The caller no longer wants the result of this run."""


def raise_if_cancelled() -> None:
    """Stop here if the current run was cancelled."""
    event = cancel_event.get()
    if event is not None and event.is_set():
        raise AgentCancelled


__all__ = ["AgentCancelled", "cancel_event", "raise_if_cancelled"]
