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

_LIST_OUTPUTS_SCRIPT = """
on run argv
    tell application "Music"
        set lines_ to {}
        repeat with dev in AirPlay devices
            set end of lines_ to (name of dev) & tab & (kind of dev as string) ¬
                & tab & (available of dev as string) & tab & (selected of dev as string)
        end repeat
        set AppleScript's text item delimiters to linefeed
        return lines_ as string
    end tell
end run
"""

# Each argv item names one output; several items mean multi-room playback.
# Matching is case-insensitive (AppleScript's default): an exact name wins,
# otherwise the first name containing the text.
_SET_OUTPUT_SCRIPT = """
on run argv
    tell application "Music"
        set chosen to {}
        set missing to {}
        repeat with wantedItem in argv
            set wanted to wantedItem as string
            set hits to (every AirPlay device whose name is wanted)
            if (count of hits) is 0 then
                set hits to (every AirPlay device whose name contains wanted)
            end if
            if (count of hits) is 0 then
                set end of missing to wanted
            else
                set end of chosen to item 1 of hits
            end if
        end repeat
        set AppleScript's text item delimiters to tab
        if (count of missing) > 0 then return "not_found" & tab & (missing as string)
        set current AirPlay devices to chosen
        set chosenNames to {}
        repeat with dev in chosen
            set end of chosenNames to (name of dev)
        end repeat
        return "ok" & tab & (chosenNames as string)
    end tell
end run
"""

# Actions that start sound: an optional ``output`` is applied first.
_PLAYBACK_ACTIONS = ("play", "toggle", "playlist")

_ACTIONS = (
    "status",
    "play",
    "pause",
    "toggle",
    "next",
    "previous",
    "playlist",
    "volume",
    "outputs",
    "set_output",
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
                "start a playlist by name, set the Music app volume (0-100), "
                "list the AirPlay outputs (HomePods, Apple TV, this Mac) or "
                "choose where the music plays. Pass 'output' with play, "
                "toggle or playlist to pick the speakers in the same call."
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
                    "output": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Speaker name(s) to play on, e.g. ['Salon'] or "
                            "['Salon', 'Cuisine'] for several rooms. Required "
                            "for 'set_output'; optional with play, toggle and "
                            "playlist. Use action 'outputs' to see the names."
                        ),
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
            if action == "outputs":
                return self._list_outputs()
            if action == "set_output" or (
                action in _PLAYBACK_ACTIONS and params.get("output")
            ):
                switched = self._set_output(params.get("output"))
                if action == "set_output" or not switched.success:
                    return switched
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

    def _list_outputs(self) -> ToolResult:
        out = _run_osascript(_LIST_OUTPUTS_SCRIPT)
        outputs = []
        for line in out.splitlines():
            parts = (line.split(_SEP) + ["", "", "", ""])[:4]
            if not parts[0]:
                continue
            outputs.append(
                {
                    "name": parts[0],
                    "kind": parts[1],
                    "available": parts[2] == "true",
                    "selected": parts[3] == "true",
                }
            )
        if not outputs:
            return self._ok("No AirPlay outputs found.", outputs=[])
        lines = [
            f"- {o['name']} ({o['kind']})"
            + (" [playing here]" if o["selected"] else "")
            + ("" if o["available"] else " [unavailable]")
            for o in outputs
        ]
        return self._ok("Apple Music outputs:\n" + "\n".join(lines), outputs=outputs)

    def _set_output(self, raw: Any) -> ToolResult:
        if isinstance(raw, str):
            raw = [raw]
        names = [str(n).strip() for n in (raw or []) if str(n).strip()]
        if not names:
            return self._fail("At least one output name is required.")
        out = _run_osascript(_SET_OUTPUT_SCRIPT, names)
        if out.startswith("not_found"):
            missing = out.split(_SEP)[1:] or names
            return self._fail(
                f"No AirPlay output matches: {', '.join(missing)}. "
                "Use action 'outputs' to list them."
            )
        chosen = out.split(_SEP)[1:] or names
        return self._ok(
            f"Apple Music now plays on: {', '.join(chosen)}.", outputs=chosen
        )

    def _volume(self, raw: Any) -> ToolResult:
        try:
            level = int(raw)
        except (TypeError, ValueError):
            return self._fail("A volume between 0 and 100 is required.")
        level = max(0, min(level, 100))
        _run_osascript(_VOLUME_SCRIPT, [str(level)])
        return self._ok(f"Apple Music volume set to {level}.", volume=level)


__all__ = ["AppleMusicControlTool"]
