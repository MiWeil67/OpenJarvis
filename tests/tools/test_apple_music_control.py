"""Tests for the Apple Music playback control tool (osascript is mocked)."""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

import pytest

from openjarvis.tools import apple_music_control as amc
from openjarvis.tools.apple_music_control import AppleMusicControlTool


def _proc(stdout: str = "", returncode: int = 0, stderr: str = "") -> MagicMock:
    return MagicMock(stdout=stdout, returncode=returncode, stderr=stderr)


@pytest.fixture
def on_mac(monkeypatch):
    monkeypatch.setattr(amc.sys, "platform", "darwin")


def test_spec():
    spec = AppleMusicControlTool().spec
    assert spec.name == "apple_music_control"
    assert spec.parameters["required"] == ["action"]
    assert "playlist" in spec.parameters["properties"]["action"]["enum"]


def test_refuses_off_macos(monkeypatch):
    monkeypatch.setattr(amc.sys, "platform", "linux")
    with patch.object(amc.subprocess, "run") as run:
        result = AppleMusicControlTool().execute(action="play")
    assert result.success is False
    assert "macOS" in result.content
    run.assert_not_called()


def test_unknown_action(on_mac):
    with patch.object(amc.subprocess, "run") as run:
        result = AppleMusicControlTool().execute(action="explode")
    assert result.success is False
    run.assert_not_called()


@pytest.mark.parametrize(
    "action,verb",
    [
        ("play", "play"),
        ("pause", "pause"),
        ("toggle", "playpause"),
        ("next", "next track"),
        ("previous", "previous track"),
    ],
)
def test_simple_actions(on_mac, action, verb):
    with patch.object(amc.subprocess, "run", return_value=_proc()) as run:
        result = AppleMusicControlTool().execute(action=action)
    assert result.success is True
    cmd = run.call_args.args[0]
    assert cmd[:2] == ["osascript", "-e"]
    assert cmd[2].endswith(verb)


def test_status_playing(on_mac):
    out = "playing\tTeardrop\tMassive Attack\t40"
    with patch.object(amc.subprocess, "run", return_value=_proc(out)):
        result = AppleMusicControlTool().execute(action="status")
    assert result.success is True
    assert "Teardrop" in result.content
    assert result.metadata["artist"] == "Massive Attack"
    assert result.metadata["volume"] == "40"


def test_status_not_running(on_mac):
    with patch.object(amc.subprocess, "run", return_value=_proc("not_running")):
        result = AppleMusicControlTool().execute(action="status")
    assert result.success is True
    assert result.metadata["state"] == "not_running"


def test_playlist_name_passed_as_argv_not_source(on_mac):
    evil = '" & (do shell script "rm -rf ~") & "'
    with patch.object(amc.subprocess, "run", return_value=_proc("ok\tChill")) as run:
        result = AppleMusicControlTool().execute(action="playlist", playlist=evil)
    assert result.success is True
    cmd = run.call_args.args[0]
    assert cmd[-1] == evil  # delivered as an argument...
    assert evil not in cmd[2]  # ...never spliced into the script


def test_playlist_not_found(on_mac):
    with patch.object(amc.subprocess, "run", return_value=_proc("not_found")):
        result = AppleMusicControlTool().execute(action="playlist", playlist="Nope")
    assert result.success is False


def test_playlist_requires_name(on_mac):
    with patch.object(amc.subprocess, "run") as run:
        result = AppleMusicControlTool().execute(action="playlist")
    assert result.success is False
    run.assert_not_called()


def test_volume_is_clamped(on_mac):
    with patch.object(amc.subprocess, "run", return_value=_proc("ok")) as run:
        result = AppleMusicControlTool().execute(action="volume", volume=250)
    assert result.success is True
    assert run.call_args.args[0][-1] == "100"


def test_volume_requires_number(on_mac):
    with patch.object(amc.subprocess, "run") as run:
        result = AppleMusicControlTool().execute(action="volume", volume="fort")
    assert result.success is False
    run.assert_not_called()


def test_osascript_error_reported(on_mac):
    err = _proc(returncode=1, stderr="Not authorized to send Apple events")
    with patch.object(amc.subprocess, "run", return_value=err):
        result = AppleMusicControlTool().execute(action="play")
    assert result.success is False
    assert "Not authorized" in result.content


def test_timeout_reported(on_mac):
    with patch.object(
        amc.subprocess,
        "run",
        side_effect=subprocess.TimeoutExpired(cmd="osascript", timeout=15),
    ):
        result = AppleMusicControlTool().execute(action="next")
    assert result.success is False
    assert "in time" in result.content


# --- AirPlay outputs -------------------------------------------------------

_OUTPUTS = (
    "MacBook Air\tcomputer\ttrue\tfalse\n"
    "Cuisine\tHomePod\ttrue\ttrue\n"
    "Salon\tHomePod\ttrue\tfalse"
)


def test_list_outputs(on_mac):
    with patch.object(amc.subprocess, "run", return_value=_proc(_OUTPUTS)):
        result = AppleMusicControlTool().execute(action="outputs")
    assert result.success is True
    names = [o["name"] for o in result.metadata["outputs"]]
    assert names == ["MacBook Air", "Cuisine", "Salon"]
    assert result.metadata["outputs"][1]["selected"] is True
    assert "Cuisine (HomePod) [playing here]" in result.content


def test_set_output_several_rooms(on_mac):
    with patch.object(
        amc.subprocess, "run", return_value=_proc("ok\tSalon\tCuisine")
    ) as run:
        result = AppleMusicControlTool().execute(
            action="set_output", output=["salon", "cuisine"]
        )
    assert result.success is True
    assert result.metadata["outputs"] == ["Salon", "Cuisine"]
    cmd = run.call_args.args[0]
    assert cmd[-2:] == ["salon", "cuisine"]  # names travel as argv


def test_set_output_accepts_plain_string(on_mac):
    with patch.object(amc.subprocess, "run", return_value=_proc("ok\tSalon")) as run:
        result = AppleMusicControlTool().execute(action="set_output", output="Salon")
    assert result.success is True
    assert run.call_args.args[0][-1] == "Salon"


def test_set_output_unknown(on_mac):
    with patch.object(amc.subprocess, "run", return_value=_proc("not_found\tChambre")):
        result = AppleMusicControlTool().execute(
            action="set_output", output=["Chambre"]
        )
    assert result.success is False
    assert "Chambre" in result.content


def test_set_output_requires_name(on_mac):
    with patch.object(amc.subprocess, "run") as run:
        result = AppleMusicControlTool().execute(action="set_output")
    assert result.success is False
    run.assert_not_called()


def test_playlist_with_output_switches_first(on_mac):
    replies = [_proc("ok\tSalon"), _proc("ok\tchillax")]
    with patch.object(amc.subprocess, "run", side_effect=replies) as run:
        result = AppleMusicControlTool().execute(
            action="playlist", playlist="chillax", output=["Salon"]
        )
    assert result.success is True
    first, second = (c.args[0] for c in run.call_args_list)
    assert first[-1] == "Salon"
    assert second[-1] == "chillax"


def test_playlist_not_started_when_output_unknown(on_mac):
    with patch.object(
        amc.subprocess, "run", return_value=_proc("not_found\tChambre")
    ) as run:
        result = AppleMusicControlTool().execute(
            action="playlist", playlist="chillax", output=["Chambre"]
        )
    assert result.success is False
    assert run.call_count == 1  # never reached the play step
