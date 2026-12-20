"""Apple Music playback control — drives the local Music.app via AppleScript.

The read-only ``apple_music`` connector indexes the library; this tool lets an
agent *act* on it: play, pause, skip, start a playlist, set the volume, and
report what is playing.

Every value from the model reaches AppleScript as an ``argv`` item of
``on run argv`` — never spliced into the script source — so a playlist name
cannot inject AppleScript. macOS only; elsewhere the tool fails cleanly.
"""

from __future__ import annotations

import subprocess
import sys
from typing import Any, List

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

_TIMEOUT_SECONDS = 15

# Separator for multi-field replies; a tab cannot appear in what we print.
# Note: AppleScript reserves short words such as ``st`` (as in "1st"), so the
# scripts below use spelled-out variable names.
_SEP = "\t"

_STATUS_SCRIPT = """
on run argv
    if application "Music" is not running then return "not_running"
    tell application "Music"
        set pstate to (player state as string)
        set vol to (sound volume as string)
        if pstate is "stopped" then return pstate & tab & "" & tab & "" & tab & vol
        set trk to current track
        return pstate & tab & (name of trk) & tab & (artist of trk) & tab & vol
    end tell
end run
"""

_SIMPLE_SCRIPTS = {
    "play": 'tell application "Music" to play',
    "pause": 'tell application "Music" to pause',
    "toggle": 'tell application "Music" to playpause',
    "next": 'tell application "Music" to next track',
    "previous": 'tell application "Music" to previous track',
}

_PLAYLIST_SCRIPT = """
on run argv
    set wanted to item 1 of argv
    tell application "Music"
        set matches to (every playlist whose name is wanted)
        if (count of matches) is 0 then
            set matches to (every playlist whose name contains wanted)
        end if
        if (count of matches) is 0 then return "not_found"
        set p to item 1 of matches
        play p
        return "ok" & tab & (name of p)
    end tell
end run
"""

_VOLUME_SCRIPT = """
on run argv
    tell application "Music" to set sound volume to ((item 1 of argv) as integer)
    return "ok"
end run
"""

_ACTIONS = (
    "status",
    "play",
    "pause",
    "toggle",
    "next",
    "previous",
    "playlist",
    "volume",
)


def _run_osascript(script: str, args: List[str] | None = None) -> str:
    """Run *script* with ``osascript``; extra *args* arrive as ``argv``."""
    cmd = ["osascript", "-e", script, *(args or [])]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_SECONDS,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "osascript failed").strip())
    return proc.stdout.strip()


@ToolRegistry.register("apple_music_control")
class AppleMusicControlTool(BaseTool):
    """Control playback in the macOS Music app."""

    tool_id = "apple_music_control"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="apple_music_control",
            description=(
                "Control Apple Music on this Mac: report what is playing, "
                "play, pause, toggle, skip to the next or previous track, "
                "start a playlist by name, or set the Music app volume (0-100)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(_ACTIONS),
                        "description": "What to do.",
                    },
                    "playlist": {
                        "type": "string",
                        "description": (
                            "Playlist name, for action 'playlist'. An exact "
                            "match wins; otherwise the first name containing it."
                        ),
                    },
                    "volume": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100,
                        "description": "Music app volume, for action 'volume'.",
                    },
                },
                "required": ["action"],
            },
            category="media",
            cost_estimate=0.0,
            latency_estimate=0.5,
            timeout_seconds=float(_TIMEOUT_SECONDS + 5),
            metadata={"platform": "darwin"},
        )

    def _fail(self, message: str) -> ToolResult:
        return ToolResult(tool_name=self.tool_id, content=message, success=False)

    def _ok(self, message: str, **metadata: Any) -> ToolResult:
        return ToolResult(
            tool_name=self.tool_id,
            content=message,
            success=True,
            metadata=metadata,
        )

    def execute(self, **params: Any) -> ToolResult:
        if sys.platform != "darwin":
            return self._fail("Apple Music control is only available on macOS.")

        action = str(params.get("action", "")).strip().lower()
        if action not in _ACTIONS:
            return self._fail(
                f"Unknown action '{action}'. Use one of: {', '.join(_ACTIONS)}."
            )

        try:
            if action == "status":
                return self._status()
            if action in _SIMPLE_SCRIPTS:
                _run_osascript(_SIMPLE_SCRIPTS[action])
                return self._ok(f"Apple Music: {action} done.", action=action)
            if action == "playlist":
                return self._playlist(params.get("playlist"))
            return self._volume(params.get("volume"))
        except subprocess.TimeoutExpired:
            return self._fail("Apple Music did not answer in time.")
        except (OSError, RuntimeError) as exc:
            return self._fail(f"Apple Music control failed: {exc}")

    def _status(self) -> ToolResult:
        out = _run_osascript(_STATUS_SCRIPT)
        if out == "not_running":
            return self._ok("The Music app is not running.", state="not_running")
        parts = (out.split(_SEP) + ["", "", "", ""])[:4]
        state, name, artist, volume = parts
        if state == "stopped" or not name:
            text = f"Apple Music is stopped (volume {volume})."
        else:
            text = f"Apple Music is {state}: {name} — {artist} (volume {volume})."
        return self._ok(text, state=state, track=name, artist=artist, volume=volume)

    def _playlist(self, raw: Any) -> ToolResult:
        name = str(raw or "").strip()
        if not name:
            return self._fail("A playlist name is required for action 'playlist'.")
        out = _run_osascript(_PLAYLIST_SCRIPT, [name])
        if out == "not_found":
            return self._fail(f"No Apple Music playlist matches '{name}'.")
        played = out.split(_SEP, 1)[1] if _SEP in out else name
        return self._ok(f"Playing playlist '{played}'.", playlist=played)

    def _volume(self, raw: Any) -> ToolResult:
        try:
            level = int(raw)
        except (TypeError, ValueError):
            return self._fail("A volume between 0 and 100 is required.")
        level = max(0, min(level, 100))
        _run_osascript(_VOLUME_SCRIPT, [str(level)])
        return self._ok(f"Apple Music volume set to {level}.", volume=level)


__all__ = ["AppleMusicControlTool"]
