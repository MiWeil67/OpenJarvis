"""Tests for the Apple Reminders tool (helper process and compiler mocked)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from openjarvis.tools import apple_reminders as ar
from openjarvis.tools.apple_reminders import AppleRemindersTool

NOW = datetime(2026, 12, 21, 22, 0)


def _proc(reply=None, returncode=0, stderr=""):
    stdout = json.dumps(reply) if reply is not None else ""
    return MagicMock(stdout=stdout, returncode=returncode, stderr=stderr)


@pytest.fixture
def mac(monkeypatch, tmp_path):
    """macOS, a fixed clock, and a pre-built helper in a temp home."""
    monkeypatch.setattr(ar.sys, "platform", "darwin")
    monkeypatch.setattr(ar, "_now", lambda: NOW)
    monkeypatch.setattr(ar, "_helper_dir", lambda: tmp_path / "bin")
    helper = ar._helper_path()
    helper.parent.mkdir(parents=True)
    helper.write_text("#!/bin/sh\n")
    return helper


@pytest.fixture
def run(monkeypatch):
    calls = []
    replies = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return replies.pop(0)

    monkeypatch.setattr(ar.subprocess, "run", fake_run)
    return calls, replies


def test_spec_mentions_current_time(monkeypatch):
    monkeypatch.setattr(ar, "_now", lambda: NOW)
    spec = AppleRemindersTool().spec
    assert spec.name == "apple_reminders"
    assert "2026-12-21 22:00" in spec.description


def test_refuses_off_macos(monkeypatch):
    monkeypatch.setattr(ar.sys, "platform", "linux")
    result = AppleRemindersTool().execute(action="list")
    assert result.success is False
    assert "macOS" in result.content


def test_unknown_action(mac, run):
    calls, _ = run
    result = AppleRemindersTool().execute(action="delete")
    assert result.success is False
    assert calls == []


# --- create -------------------------------------------------------------------


def test_create_at_time_passes_numbers_not_text(mac, run):
    calls, replies = run
    replies.append(_proc({"ok": True, "list": "Rappels", "due": "2026-12-22T10:30"}))
    result = AppleRemindersTool().execute(
        action="create", title="Appeler le garage", due="2026-12-22T10:30"
    )
    assert result.success is True
    assert calls[0] == [
        str(mac), "create", "Appeler le garage", "", "", "1",
        "2026", "12", "22", "10", "30",
    ]  # fmt: skip
    assert result.metadata["due"] == "2026-12-22T10:30"
    assert "Rappels" in result.content


def test_create_refuses_two_times(mac, run):
    calls, _ = run
    result = AppleRemindersTool().execute(
        action="create", title="Poubelle", due="2026-12-22T08:00", in_minutes=60
    )
    assert result.success is False
    assert "not both" in result.content
    assert calls == []


def test_create_in_minutes(mac, run):
    calls, replies = run
    replies.append(_proc({"ok": True, "list": "Rappels"}))
    AppleRemindersTool().execute(action="create", title="Four", in_minutes=20)
    assert calls[0][-5:] == ["2026", "12", "21", "22", "20"]


def test_create_date_only_rings_at_nine(mac, run):
    calls, replies = run
    replies.append(_proc({"ok": True, "list": "Rappels"}))
    AppleRemindersTool().execute(action="create", title="Impôts", due="2026-12-23")
    assert calls[0][-2:] == ["9", "0"]


def test_create_drops_timezone_offset(mac, run):
    calls, replies = run
    replies.append(_proc({"ok": True, "list": "Rappels"}))
    AppleRemindersTool().execute(
        action="create", title="X", due="2026-12-22T10:30:00+01:00"
    )
    assert calls[0][-2:] == ["10", "30"]


def test_create_without_time_has_no_alarm(mac, run):
    calls, replies = run
    replies.append(_proc({"ok": True, "list": "Courses"}))
    result = AppleRemindersTool().execute(action="create", title="Lait", list="Courses")
    assert calls[0][1:6] == ["create", "Lait", "Courses", "", "0"]
    assert "no alarm" in result.content


def test_create_with_notes_and_tricky_title(mac, run):
    calls, replies = run
    replies.append(_proc({"ok": True, "list": "Rappels"}))
    title = '" & (do shell script "rm -rf ~") & "'
    AppleRemindersTool().execute(
        action="create", title=title, notes="ligne 1\nligne 2", in_minutes=5
    )
    assert calls[0][2] == title  # one plain argument, never code
    assert calls[0][4] == "ligne 1\nligne 2"


def test_create_in_the_past_is_refused(mac, run):
    calls, _ = run
    result = AppleRemindersTool().execute(
        action="create", title="Trop tard", due="2026-12-21T08:00"
    )
    assert result.success is False
    assert "past" in result.content
    assert calls == []


def test_create_bad_date(mac, run):
    calls, _ = run
    result = AppleRemindersTool().execute(action="create", title="X", due="demain")
    assert result.success is False
    assert "2026-12-22T10:30" in result.content
    assert calls == []


def test_create_needs_title(mac, run):
    calls, _ = run
    result = AppleRemindersTool().execute(action="create", in_minutes=5)
    assert result.success is False
    assert calls == []


def test_create_unknown_list(mac, run):
    _, replies = run
    replies.append(_proc({"ok": False, "error": "no_list"}))
    result = AppleRemindersTool().execute(
        action="create", title="X", list="Boulot", in_minutes=5
    )
    assert result.success is False
    assert "Boulot" in result.content


def test_no_access_explains_where_to_allow(mac, run):
    _, replies = run
    replies.append(_proc({"ok": False, "error": "no_access"}))
    result = AppleRemindersTool().execute(action="list")
    assert result.success is False
    assert "Privacy" in result.content


# --- list ---------------------------------------------------------------------


def test_list_sorts_dated_first(mac, run):
    _, replies = run
    replies.append(
        _proc(
            {
                "ok": True,
                "reminders": [
                    {"title": "Sans date", "list": "Courses", "due": None},
                    {"title": "Bijou", "list": "Rappels", "due": "2026-12-22T15:00"},
                    {"title": "Impôt", "list": "Rappels", "due": "2026-12-22T09:30"},
                    {"title": "Journée", "list": "Rappels", "due": "2026-12-23"},
                ],
            }
        )
    )
    result = AppleRemindersTool().execute(action="list")
    titles = [r["title"] for r in result.metadata["reminders"]]
    assert titles == ["Impôt", "Bijou", "Journée", "Sans date"]
    assert result.metadata["reminders"][2]["due"] == "2026-12-23T09:00"
    assert "now: 2026-12-21 22:00" in result.content


def test_list_empty(mac, run):
    _, replies = run
    replies.append(_proc({"ok": True, "reminders": []}))
    result = AppleRemindersTool().execute(action="list", list="Courses")
    assert result.success is True
    assert "No open reminders" in result.content


def test_list_is_capped(mac, run):
    _, replies = run
    many = [{"title": f"R{i}", "list": "Rappels", "due": None} for i in range(60)]
    replies.append(_proc({"ok": True, "reminders": many}))
    result = AppleRemindersTool().execute(action="list")
    assert len(result.metadata["reminders"]) == ar._MAX_LISTED
    assert "and 10 more" in result.content


# --- complete -----------------------------------------------------------------


def test_complete(mac, run):
    calls, replies = run
    replies.append(_proc({"ok": True, "list": "Rappels"}))
    result = AppleRemindersTool().execute(action="complete", title="Impôt")
    assert result.success is True
    assert calls[0][1:] == ["complete", "Impôt", ""]


OPEN = ["Gérer Pôle emploi", "Appeler le garage", "Acheter du pain"]


def _open(titles):
    return _proc({"ok": True, "reminders": [{"title": t} for t in titles]})


@pytest.mark.parametrize(
    "heard",
    [
        "géré polo à l'emploi",
        "gérer pol en ploie",
        "géré Paul emploi",
        "GERER POLE EMPLOI",
    ],
)
def test_complete_accepts_a_misheard_title(mac, run, heard):
    calls, replies = run
    replies += [
        _proc({"ok": False, "error": "not_found"}),
        _open(OPEN),
        _proc({"ok": True, "list": "Rappels"}),
    ]
    result = AppleRemindersTool().execute(action="complete", title=heard)
    assert result.success is True
    assert "Gérer Pôle emploi" in result.content
    assert calls[-1][1:] == ["complete", "Gérer Pôle emploi", ""]


@pytest.mark.parametrize(
    ("heard", "titles"),
    [
        ("retard", OPEN),
        ("rappel", OPEN),
        ("pin", ["Pain"]),
        ("appeler le garage", ["Appeler le garage Nord", "Appeler le garage Sud"]),
    ],
)
def test_complete_does_not_guess(mac, run, heard, titles):
    calls, replies = run
    replies += [_proc({"ok": False, "error": "not_found"}), _open(titles)]
    result = AppleRemindersTool().execute(action="complete", title=heard)
    assert result.success is False
    assert titles[0] in result.content
    assert len(calls) == 2


def test_complete_not_found(mac, run):
    _, replies = run
    replies += [_proc({"ok": False, "error": "not_found"}), _open([])]
    result = AppleRemindersTool().execute(action="complete", title="Rien")
    assert result.success is False
    assert "none" in result.content


def test_complete_ambiguous(mac, run):
    _, replies = run
    replies.append(
        _proc({"ok": False, "error": "ambiguous", "lists": ["Rappels", "Courses"]})
    )
    result = AppleRemindersTool().execute(action="complete", title="Pain")
    assert result.success is False
    assert "Courses" in result.content


# --- helper lifecycle ---------------------------------------------------------


def test_helper_is_compiled_once(monkeypatch, tmp_path, run):
    calls, replies = run
    monkeypatch.setattr(ar.sys, "platform", "darwin")
    monkeypatch.setattr(ar, "_now", lambda: NOW)
    monkeypatch.setattr(ar, "_helper_dir", lambda: tmp_path / "bin")
    monkeypatch.setattr(ar.shutil, "which", lambda name: "/usr/bin/swiftc")

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == "/usr/bin/swiftc":
            out = cmd[cmd.index("-o") + 1]
            with open(out, "w") as fh:
                fh.write("binary")
            return _proc()
        return _proc({"ok": True, "reminders": []})

    monkeypatch.setattr(ar.subprocess, "run", fake_run)
    tool = AppleRemindersTool()
    tool.execute(action="list")
    tool.execute(action="list")
    compiles = [c for c in calls if c[0] == "/usr/bin/swiftc"]
    assert len(compiles) == 1
    assert ar._helper_path().read_text() == "binary"


def test_missing_compiler(monkeypatch, tmp_path, run):
    calls, _ = run
    monkeypatch.setattr(ar.sys, "platform", "darwin")
    monkeypatch.setattr(ar, "_helper_dir", lambda: tmp_path / "bin")
    monkeypatch.setattr(ar.shutil, "which", lambda name: None)
    result = AppleRemindersTool().execute(action="list")
    assert result.success is False
    assert "xcode-select --install" in result.content
    assert calls == []


def test_helper_garbage_output(mac, run):
    _, replies = run
    replies.append(_proc(None, returncode=1, stderr="Segmentation fault"))
    result = AppleRemindersTool().execute(action="list")
    assert result.success is False
    assert "Segmentation fault" in result.content


def test_helper_timeout(mac, monkeypatch):
    def slow(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=20)

    monkeypatch.setattr(ar.subprocess, "run", slow)
    result = AppleRemindersTool().execute(action="list")
    assert result.success is False
    assert "in time" in result.content


# --- ignored lists --------------------------------------------------------------


@pytest.fixture
def no_shopping(monkeypatch):
    monkeypatch.setattr(ar, "_ignored_lists", lambda: {"courses"})


MIXED = {
    "ok": True,
    "reminders": [
        {"title": "Pain", "list": "Courses"},
        {"title": "Loyer", "list": "Courses"},
        {"title": "Loyer", "list": "Rappels"},
        {"title": "Garage", "list": "Rappels"},
    ],
}


def test_ignored_lists_come_from_the_settings(monkeypatch):
    monkeypatch.setattr(ar, "get_tool_credential", lambda *_: "Courses, Épicerie ,")
    assert ar._ignored_lists() == {"courses", "epicerie"}


def test_an_ignored_list_is_not_read_out(mac, run, no_shopping):
    run[1].append(_proc(MIXED))
    result = AppleRemindersTool().execute(action="list")
    assert [r["title"] for r in result.metadata["reminders"]] == ["Loyer", "Garage"]


@pytest.mark.parametrize("said", ["loyer", "loyers"])
def test_the_twin_in_an_ignored_list_is_left_alone(mac, run, no_shopping, said):
    calls, replies = run
    replies += [_proc(MIXED)] * (1 if said == "loyer" else 2)
    replies.append(_proc({"ok": True, "list": "Rappels"}))
    assert AppleRemindersTool().execute(action="complete", title=said).success
    assert calls[-1][1] == "complete" and calls[-1][3] == "Rappels"
    assert sum(c[1] == "complete" for c in calls) == 1


def test_an_ignored_reminder_cannot_be_ticked(mac, run, no_shopping):
    calls, replies = run
    replies += [_proc(MIXED)] * 2
    result = AppleRemindersTool().execute(action="complete", title="Pain")
    assert not result.success and "Pain;" not in result.content
    assert all(c[1] == "list" for c in calls)


@pytest.mark.parametrize("action", ["create", "list", "complete"])
def test_an_ignored_list_does_not_exist(mac, run, no_shopping, action):
    result = AppleRemindersTool().execute(action=action, title="Pain", list="COURSES")
    assert not result.success and "no Reminders list" in result.content
    assert run[0] == []
