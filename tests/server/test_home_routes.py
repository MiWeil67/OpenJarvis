"""Tests for the read-only sections behind the Jarvis screen."""

from __future__ import annotations

import pytest

fastapi = pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.core.types import ToolResult  # noqa: E402
from openjarvis.server.home_routes import router  # noqa: E402
from openjarvis.tools.apple_music_control import AppleMusicControlTool  # noqa: E402
from openjarvis.tools.apple_reminders import AppleRemindersTool  # noqa: E402
from openjarvis.tools.homey_control import HomeyControlTool  # noqa: E402
from openjarvis.tools.mail_inbox import MailInboxTool  # noqa: E402


@pytest.fixture
def client():
    app = fastapi.FastAPI()
    app.include_router(router)
    return TestClient(app)


def _answer(monkeypatch, tool_cls, success=True, content="ok", **metadata):
    calls = []

    def execute(self, **params):
        calls.append(params)
        return ToolResult(
            tool_name=self.tool_id, content=content, success=success, metadata=metadata
        )

    monkeypatch.setattr(tool_cls, "execute", execute)
    return calls


def _light(name, zone, on, available=True):
    return {"name": name, "zone": zone, "on": on, "available": available}


def test_lights_are_grouped_by_room(client, monkeypatch):
    calls = _answer(
        monkeypatch,
        HomeyControlTool,
        lights=[
            _light("Plafond", "Maison > Rez > Salon", True),
            _light("Lampe", "Maison > Rez > Salon", False),
            _light("A", "Maison > Rez > Bureau", False),
            _light("B", "Maison > Étage > Bureau", False),
            _light("Morte", "Maison > Cave", True, available=False),
        ],
    )
    body = client.get("/v1/home/lights").json()
    assert body["available"] is True
    assert [(r["name"], r["on"], r["total"]) for r in body["rooms"]] == [
        ("Salon", 1, 2),
        ("Rez > Bureau", 0, 1),
        ("Étage > Bureau", 0, 1),
    ]
    assert calls == [{"action": "list_lights"}]


def test_mail_returns_a_count_and_nothing_else(client, monkeypatch):
    _answer(
        monkeypatch,
        MailInboxTool,
        content="From: someone | Subject: private",
        total=7,
        messages=[{"subject": "private"}],
    )
    assert client.get("/v1/home/mail").json() == {"available": True, "unread": 7}


def test_cache_and_fresh(client, monkeypatch):
    music = _answer(
        monkeypatch, AppleMusicControlTool, state="playing", track="So What"
    )
    mail = _answer(monkeypatch, MailInboxTool, total=1)
    for _ in range(3):
        client.get("/v1/home/music")
        client.get("/v1/home/mail?fresh=true")
    assert len(music) == 1
    assert len(mail) == 1  # one login, even when asked for fresh data
    client.get("/v1/home/music?fresh=true")
    assert len(music) == 2


def test_failure_is_reported_not_raised(client, monkeypatch):
    _answer(monkeypatch, HomeyControlTool, success=False, content="not configured")
    response = client.get("/v1/home/lights")
    assert response.status_code == 200
    assert response.json() == {"available": False, "reason": "not configured"}


def test_reminders_never_trigger_first_time_setup(client, monkeypatch, tmp_path):
    from openjarvis.tools import apple_reminders

    helper = tmp_path / "helper"
    monkeypatch.setattr(apple_reminders, "_helper_path", lambda: helper)
    calls = _answer(
        monkeypatch,
        AppleRemindersTool,
        reminders=[{"title": f"T{i}", "list": "L", "due": None} for i in range(9)],
    )
    assert client.get("/v1/home/reminders").json()["available"] is False
    assert calls == []

    helper.touch()
    body = client.get("/v1/home/reminders?fresh=true").json()
    assert [i["title"] for i in body["items"]] == ["T0", "T1", "T2", "T3", "T4"]


def test_unknown_section(client):
    assert client.get("/v1/home/locks").status_code == 404


def test_registered_with_the_server():
    from openjarvis.server.api_routes import include_all_routes

    app = fastapi.FastAPI()
    include_all_routes(app)
    # 404 "Unknown section" comes from our handler, not from a missing route.
    detail = TestClient(app).get("/v1/home/nope").json()["detail"]
    assert detail == "Unknown section"
