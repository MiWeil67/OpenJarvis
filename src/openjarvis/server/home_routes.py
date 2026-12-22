"""Read-only snapshots of the user's day and home for the Jarvis screen.

Each section is fetched on its own, so a slow mailbox never delays the lights.
Only fixed, read-only tool actions are run here: nothing from the request
reaches a tool, and mail is reduced to a count (no sender, subject or text).
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Tuple

from fastapi import APIRouter, HTTPException, Request

from openjarvis.core.types import ToolResult

router = APIRouter(prefix="/v1/home", tags=["home"])

_MAX_REMINDERS = 5
_LIVE_SECONDS = 15.0
_MAIL_SECONDS = 300.0  # a mailbox login each time: keep it rare


class _NotReady(Exception):
    """The section cannot be read yet; the message says why."""


def _run(request: Request, tool: Any, params: Dict[str, Any]) -> ToolResult:
    from openjarvis.security.runtime import execute_secured_tool

    state = request.app.state
    result = execute_secured_tool(
        tool,
        params,
        # Not on the server bus: a chat streaming at the same moment would show
        # these background reads as tool calls of its own.
        bus=None,
        capability_policy=getattr(state, "capability_policy", None),
        rate_limiter=getattr(state, "rate_limiter", None),
        agent_id="server:api",
    )
    if not result.success:
        raise _NotReady(result.content)
    return result


def _lights(request: Request) -> Dict[str, Any]:
    from openjarvis.tools.homey_control import HomeyControlTool

    result = _run(request, HomeyControlTool(), {"action": "list_lights"})
    rooms: Dict[str, Dict[str, Any]] = {}
    for light in result.metadata.get("lights", []):
        if not light["available"]:
            continue
        path = light["zone"] or light["name"]
        room = rooms.setdefault(path, {"path": path, "on": 0, "total": 0})
        room["total"] += 1
        room["on"] += int(light["on"])
    names = [path.split(" > ")[-1] for path in rooms]
    for path, room in rooms.items():
        parts = path.split(" > ")
        # Same room name on two floors: keep the floor to tell them apart.
        twins = names.count(parts[-1]) > 1
        room["name"] = " > ".join(parts[-2:]) if twins else parts[-1]
    return {"rooms": sorted(rooms.values(), key=lambda r: (r["on"] == 0, r["name"]))}


def _music(request: Request) -> Dict[str, Any]:
    from openjarvis.tools.apple_music_control import AppleMusicControlTool

    meta = _run(request, AppleMusicControlTool(), {"action": "status"}).metadata
    return {
        "state": meta.get("state", ""),
        "track": meta.get("track", ""),
        "artist": meta.get("artist", ""),
    }


def _reminders(request: Request) -> Dict[str, Any]:
    from openjarvis.tools import apple_reminders

    # First use compiles a helper and opens a macOS permission dialog. That
    # belongs to an explicit request to Jarvis, not to a screen refreshing.
    if not apple_reminders._helper_path().exists():
        raise _NotReady("Ask Jarvis for your reminders once to set them up.")
    tool = apple_reminders.AppleRemindersTool()
    items: List[Dict[str, Any]] = _run(request, tool, {"action": "list"}).metadata.get(
        "reminders", []
    )
    return {
        "items": [{"title": i["title"], "due": i["due"]} for i in items][
            :_MAX_REMINDERS
        ],
    }


def _mail(request: Request) -> Dict[str, Any]:
    from openjarvis.tools.mail_inbox import MailInboxTool

    result = _run(request, MailInboxTool(), {"action": "unread", "count": 1})
    return {"unread": int(result.metadata.get("total", 0))}


_SECTIONS: Dict[str, Tuple[Callable[[Request], Dict[str, Any]], float]] = {
    "lights": (_lights, _LIVE_SECONDS),
    "music": (_music, _LIVE_SECONDS),
    "reminders": (_reminders, _LIVE_SECONDS),
    "mail": (_mail, _MAIL_SECONDS),
}
_guard = threading.Lock()


def _slot(request: Request, name: str) -> Dict[str, Any]:
    """Per-app cache entry; its lock keeps slow reads from piling up."""
    with _guard:
        state = request.app.state
        if not hasattr(state, "home_cache"):
            state.home_cache = {}
        return state.home_cache.setdefault(
            name, {"lock": threading.Lock(), "at": None, "data": None}
        )


# A plain ``def``: FastAPI runs it in its thread pool, as the tools block.
@router.get("/{section}")
def home_section(section: str, request: Request, fresh: bool = False):
    """Return one section; ``fresh`` skips the cache, except for mail."""
    if section not in _SECTIONS:
        raise HTTPException(status_code=404, detail="Unknown section")
    read, ttl = _SECTIONS[section]
    slot = _slot(request, section)
    with slot["lock"]:
        age = None if slot["at"] is None else time.monotonic() - slot["at"]
        if age is None or age >= ttl or (fresh and section != "mail"):
            try:
                slot["data"] = {"available": True, **read(request)}
            except _NotReady as exc:
                slot["data"] = {"available": False, "reason": str(exc)}
            slot["at"] = time.monotonic()
        return slot["data"]


__all__ = ["router"]
