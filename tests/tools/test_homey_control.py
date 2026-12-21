"""Tests for the Homey Pro control tool against an in-memory fake Homey."""

from __future__ import annotations

import json

import httpx
import pytest

from openjarvis.tools import homey_control as hc
from openjarvis.tools.homey_control import HomeyControlTool

ZONES = {
    "home": {"name": "Maison", "parent": None},
    "rdc": {"name": "Rez-de-chaussée", "parent": "home"},
    "up": {"name": "Premier étage", "parent": "home"},
    "salon": {"name": "Salon", "parent": "rdc"},
    "entree": {"name": "Entrée", "parent": "rdc"},
    "bureau_rdc": {"name": "Bureau", "parent": "rdc"},
    "bureau_up": {"name": "Bureau", "parent": "up"},
}


def _light(name, zone, on=True, dim=0.8):
    caps = {"onoff": {"value": on}}
    if dim is not None:
        caps["dim"] = {"value": dim}
    return {"name": name, "class": "light", "zone": zone, "capabilitiesObj": caps}


DEVICES = {
    "l1": _light("Lampe bambou", "salon", on=True, dim=None),
    "l2": _light("Bibliothèque ", "salon", on=True, dim=0.8),
    "l3": _light("Entrée 1", "entree", on=False, dim=0.5),
    "l4": _light("Lampe vinyle", "bureau_rdc", on=False, dim=None),
    "l5": _light("Bureau Claire", "bureau_up", on=False, dim=0.4),
    "plug": {
        "name": "Lampe bambou plug",
        "class": "socket",
        "virtualClass": "light",
        "zone": "salon",
        "capabilitiesObj": {"onoff": {"value": True}},
    },
    "socket": {
        "name": "Prise frigo",
        "class": "socket",
        "zone": "salon",
        "capabilitiesObj": {"onoff": {"value": True}},
    },
    "lock": {
        "name": "entrée ",
        "class": "lock",
        "zone": "entree",
        "capabilitiesObj": {"locked": {"value": False}},
    },
    "cam": {
        "name": "Camera garage",
        "class": "camera",
        "zone": "rdc",
        "capabilitiesObj": {"onoff": {"value": False}},
    },
}

MOODS = {
    "m1": {"name": "Lumières soirée "},
    "m2": {"name": "Au dodo "},
}

FLOWS = {
    "f1": {"name": "Lumieres du soir", "enabled": True},
    "f2": {"name": "Verrouillage nuit", "enabled": True},
}
ADVANCED_FLOWS = {"a1": {"name": "Départ last one", "enabled": True}}


class FakeHomey:
    def __init__(self, status: int = 200):
        self.calls: list[tuple[str, str, object]] = []
        self.status = status

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, body))
        assert request.headers["Authorization"] == "Bearer secret-key"
        if self.status != 200:
            return httpx.Response(self.status)
        routes = {
            "/api/manager/zones/zone/": ZONES,
            "/api/manager/devices/device/": DEVICES,
            "/api/manager/moods/mood/": MOODS,
            "/api/manager/flow/flow/": FLOWS,
            "/api/manager/flow/advancedflow/": ADVANCED_FLOWS,
        }
        if request.method == "GET":
            return httpx.Response(200, json=routes[request.url.path])
        return httpx.Response(200, json={})

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]


@pytest.fixture
def fake():
    return FakeHomey()


@pytest.fixture
def creds(monkeypatch):
    values = {
        "HOMEY_ADDRESS": "192.168.1.34",
        "HOMEY_API_KEY": "secret-key",
        "HOMEY_ALLOWED_FLOWS": "Lumieres du soir, Départ last one",
    }
    monkeypatch.setattr(hc, "get_tool_credential", lambda tool, key: values.get(key))
    return values


def _tool(fake: FakeHomey) -> HomeyControlTool:
    def factory(base_url: str, api_key: str) -> httpx.Client:
        assert base_url == "http://192.168.1.34"
        return httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            transport=httpx.MockTransport(fake.handler),
        )

    return HomeyControlTool(client_factory=factory)


# --- configuration ------------------------------------------------------------


def test_spec():
    spec = HomeyControlTool().spec
    assert spec.name == "homey_control"
    assert "start_flow" in spec.parameters["properties"]["action"]["enum"]


def test_not_configured(monkeypatch, fake):
    monkeypatch.setattr(hc, "get_tool_credential", lambda tool, key: None)
    result = _tool(fake).execute(action="list_lights")
    assert result.success is False
    assert "HOMEY_API_KEY" in result.content
    assert fake.calls == []


def test_unknown_action(creds, fake):
    result = _tool(fake).execute(action="unlock")
    assert result.success is False
    assert fake.calls == []


def test_bad_api_key(creds):
    fake = FakeHomey(status=401)
    result = _tool(fake).execute(action="list_lights")
    assert result.success is False
    assert "API key" in result.content


def test_unreachable(creds):
    def boom(request):
        raise httpx.ConnectError("no route")

    def factory(base_url, api_key):
        return httpx.Client(base_url=base_url, transport=httpx.MockTransport(boom))

    result = HomeyControlTool(client_factory=factory).execute(action="list_lights")
    assert result.success is False
    assert "unreachable" in result.content


# --- lights -------------------------------------------------------------------


def test_list_lights_only_lights(creds, fake):
    result = _tool(fake).execute(action="list_lights")
    assert result.success is True
    names = [d["name"] for d in result.metadata["lights"]]
    assert "Lampe bambou" in names
    assert "entrée" not in [n.lower() for n in names]  # the lock
    assert "Camera garage" not in names


def test_list_lights_in_zone(creds, fake):
    result = _tool(fake).execute(action="list_lights", zone="salon")
    names = {d["name"] for d in result.metadata["lights"]}
    assert names == {"Lampe bambou", "Bibliothèque", "Lampe bambou plug"}
    assert "Bibliothèque (Maison > Rez-de-chaussée > Salon): on 80%" in result.content


def test_turn_off_one_light_accent_insensitive(creds, fake):
    result = _tool(fake).execute(action="off", device="bibliotheque")
    assert result.success is True
    assert fake.writes() == [
        (
            "PUT",
            "/api/manager/devices/device/l2/capability/onoff",
            {"value": False},
        )
    ]


def test_turn_on_whole_room(creds, fake):
    result = _tool(fake).execute(action="on", zone="Salon")
    assert result.success is True
    touched = {path.split("/")[5] for _, path, _ in fake.writes()}
    assert touched == {"l1", "l2", "plug"}  # never the plain socket


def test_parent_zone_includes_sub_rooms(creds, fake):
    _tool(fake).execute(action="off", zone="Premier étage")
    assert [p for _, p, _ in fake.writes()] == [
        "/api/manager/devices/device/l5/capability/onoff"
    ]


def test_ambiguous_room_asks_for_floor(creds, fake):
    result = _tool(fake).execute(action="on", zone="Bureau")
    assert result.success is False
    assert "Premier étage > Bureau" in result.content
    assert fake.writes() == []


def test_room_with_floor_resolves(creds, fake):
    result = _tool(fake).execute(action="on", zone="Premier étage > Bureau")
    assert result.success is True
    assert [p.split("/")[5] for _, p, _ in fake.writes()] == ["l5"]


def test_lock_is_never_a_target(creds, fake):
    # "entrée" names both a room and the lock: only lights in the room move.
    result = _tool(fake).execute(action="on", zone="entrée")
    assert result.success is True
    assert [p.split("/")[5] for _, p, _ in fake.writes()] == ["l3"]
    result = _tool(fake).execute(action="off", device="Camera garage")
    assert result.success is False


def test_unknown_light(creds, fake):
    result = _tool(fake).execute(action="on", device="Lustre")
    assert result.success is False
    assert fake.writes() == []


def test_needs_a_target(creds, fake):
    result = _tool(fake).execute(action="on")
    assert result.success is False
    assert fake.writes() == []


def test_dim_skips_non_dimmable(creds, fake):
    result = _tool(fake).execute(action="dim", zone="Salon", level=30)
    assert result.success is True
    assert fake.writes() == [
        ("PUT", "/api/manager/devices/device/l2/capability/dim", {"value": 0.3})
    ]
    assert "not dimmable" in result.content


def test_dim_is_clamped(creds, fake):
    _tool(fake).execute(action="dim", device="Entrée 1", level=250)
    assert fake.writes()[0][2] == {"value": 1.0}


def test_dim_requires_level(creds, fake):
    result = _tool(fake).execute(action="dim", device="Entrée 1")
    assert result.success is False
    assert fake.writes() == []


def test_status(creds, fake):
    result = _tool(fake).execute(action="status", device="Entrée 1")
    assert result.success is True
    assert "off" in result.content


# --- moods --------------------------------------------------------------------


def test_list_moods(creds, fake):
    result = _tool(fake).execute(action="list_moods")
    assert result.metadata["moods"] == ["Au dodo", "Lumières soirée"]


def test_set_mood_partial_name(creds, fake):
    result = _tool(fake).execute(action="set_mood", name="soirée")
    assert result.success is True
    assert fake.writes() == [("POST", "/api/manager/moods/mood/m1/set", None)]


def test_set_unknown_mood(creds, fake):
    result = _tool(fake).execute(action="set_mood", name="Disco")
    assert result.success is False
    assert fake.writes() == []


# --- flows --------------------------------------------------------------------


def test_list_flows_shows_only_allowed(creds, fake):
    result = _tool(fake).execute(action="list_flows")
    assert result.metadata["flows"] == ["Départ last one", "Lumieres du soir"]


def test_start_allowed_standard_flow(creds, fake):
    result = _tool(fake).execute(action="start_flow", name="lumières du soir")
    assert result.success is True
    assert fake.writes() == [("POST", "/api/manager/flow/flow/f1/trigger", None)]


def test_start_allowed_advanced_flow(creds, fake):
    _tool(fake).execute(action="start_flow", name="Départ last one")
    assert fake.writes() == [
        ("POST", "/api/manager/flow/advancedflow/a1/trigger", None)
    ]


def test_flow_not_in_allow_list_is_refused(creds, fake):
    result = _tool(fake).execute(action="start_flow", name="Verrouillage nuit")
    assert result.success is False
    assert fake.writes() == []


def test_flow_needs_exact_name(creds, fake):
    result = _tool(fake).execute(action="start_flow", name="soir")
    assert result.success is False
    assert fake.writes() == []


def test_no_allow_list_means_no_flow(monkeypatch, fake):
    values = {"HOMEY_ADDRESS": "192.168.1.34", "HOMEY_API_KEY": "secret-key"}
    monkeypatch.setattr(hc, "get_tool_credential", lambda tool, key: values.get(key))
    result = _tool(fake).execute(action="start_flow", name="Lumieres du soir")
    assert result.success is False
    assert "HOMEY_ALLOWED_FLOWS" in result.content
    assert fake.calls == []


def test_plain_socket_is_not_a_light(creds, fake):
    result = _tool(fake).execute(action="off", device="Prise frigo")
    assert result.success is False
    assert fake.writes() == []
