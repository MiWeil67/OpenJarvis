"""Homey Pro control — lights, moods and allow-listed Flows over the local API.

Talks to a Homey Pro on the LAN through its local Web API
(``http://<homey-ip>/api/manager/...``) with an API key created in the Homey
web app. Nothing goes through the Athom cloud.

Deliberately narrow, so that a small local model can use it and cannot do
harm with it:

* device control is limited to **lights** (``onoff`` and ``dim``), including
  plugs that Homey declares as lights; locks,
  cameras, alarms and everything else are never written;
* moods (light scenes) can be listed and activated;
* Flows can run anything, so only the Flows named in ``HOMEY_ALLOWED_FLOWS``
  can be started — with no allow-list, no Flow starts.

Give the API key only the scopes this tool needs: ``homey.device.readonly``,
``homey.device.control``, ``homey.zone.readonly``, ``homey.mood.readonly``,
``homey.mood.set``, plus ``homey.flow.readonly`` and ``homey.flow.start`` if
Flows are allow-listed.

Credentials (``credentials.toml`` section ``homey_control``, or environment):
``HOMEY_ADDRESS`` (e.g. ``http://192.168.1.34``), ``HOMEY_API_KEY`` and the
optional ``HOMEY_ALLOWED_FLOWS`` (comma-separated Flow names).
"""

from __future__ import annotations

import unicodedata
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from openjarvis.core.credentials import get_tool_credential
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

_TOOL_NAME = "homey_control"
_TIMEOUT_SECONDS = 10.0

_ACTIONS = (
    "list_lights",
    "status",
    "on",
    "off",
    "dim",
    "list_moods",
    "set_mood",
    "list_flows",
    "start_flow",
)


def _norm(text: Any) -> str:
    """Case-, accent- and whitespace-insensitive form for name matching."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(stripped.casefold().split())


def _pick(items: List[Dict[str, Any]], wanted: str, key: str = "name") -> List[dict]:
    """Exact (normalised) matches win; otherwise every item containing it."""
    target = _norm(wanted)
    if not target:
        return []
    exact = [i for i in items if _norm(i.get(key)) == target]
    return exact or [i for i in items if target in _norm(i.get(key))]


class _HomeyError(Exception):
    """A user-facing failure (bad config, HTTP error, unreachable Homey)."""


ClientFactory = Callable[[str, str], httpx.Client]


def _default_client(base_url: str, api_key: str) -> httpx.Client:
    return httpx.Client(
        base_url=base_url,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=_TIMEOUT_SECONDS,
    )


@ToolRegistry.register(_TOOL_NAME)
class HomeyControlTool(BaseTool):
    """Control Homey Pro lights, moods and allow-listed Flows."""

    tool_id = _TOOL_NAME
    is_local = True

    def __init__(self, client_factory: Optional[ClientFactory] = None) -> None:
        self._client_factory = client_factory or _default_client

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=_TOOL_NAME,
            description=(
                "Control the home's lights through Homey: list lights by room, "
                "read a light or a room, switch lights on or off, set "
                "brightness, list and activate moods (light scenes), list and "
                "start allowed Flows. Address one light with 'device' or every "
                "light of a room with 'zone' (e.g. 'Salon'). If a room name "
                "exists on several floors, add the floor (e.g. 'Premier étage "
                "> Bureau')."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(_ACTIONS),
                        "description": "What to do.",
                    },
                    "device": {
                        "type": "string",
                        "description": "Light name, for status/on/off/dim.",
                    },
                    "zone": {
                        "type": "string",
                        "description": (
                            "Room name: targets every light in it (and its "
                            "sub-rooms). Also filters list_lights."
                        ),
                    },
                    "level": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100,
                        "description": "Brightness in percent, for 'dim'.",
                    },
                    "name": {
                        "type": "string",
                        "description": "Mood or Flow name, for set_mood/start_flow.",
                    },
                },
                "required": ["action"],
            },
            category="smart_home",
            cost_estimate=0.0,
            latency_estimate=0.5,
            timeout_seconds=_TIMEOUT_SECONDS * 3,
            required_capabilities=["network:fetch"],
        )

    # -- result helpers ----------------------------------------------------

    def _fail(self, message: str) -> ToolResult:
        return ToolResult(tool_name=self.tool_id, content=message, success=False)

    def _ok(self, message: str, **metadata: Any) -> ToolResult:
        return ToolResult(
            tool_name=self.tool_id, content=message, success=True, metadata=metadata
        )

    # -- configuration and HTTP --------------------------------------------

    @staticmethod
    def _credential(key: str) -> str:
        try:
            value = get_tool_credential(_TOOL_NAME, key)
        except (AttributeError, OSError, TypeError, ValueError):
            value = None
        return value.strip() if isinstance(value, str) else ""

    def _allowed_flows(self) -> List[str]:
        raw = self._credential("HOMEY_ALLOWED_FLOWS")
        return [n.strip() for n in raw.split(",") if n.strip()]

    def _client(self) -> httpx.Client:
        address = self._credential("HOMEY_ADDRESS")
        api_key = self._credential("HOMEY_API_KEY")
        if not address or not api_key:
            raise _HomeyError(
                "Homey is not configured: set HOMEY_ADDRESS and HOMEY_API_KEY "
                "for the homey_control tool."
            )
        if "://" not in address:
            address = f"http://{address}"
        return self._client_factory(address.rstrip("/"), api_key)

    @staticmethod
    def _request(client: httpx.Client, method: str, path: str, body: Any = None) -> Any:
        try:
            response = client.request(method, f"/api/manager{path}", json=body)
        except httpx.HTTPError as exc:
            raise _HomeyError(f"Homey is unreachable: {exc}") from exc
        if response.status_code in (401, 403):
            raise _HomeyError(
                "Homey refused the request: check the API key and its scopes."
            )
        if response.status_code >= 400:
            raise _HomeyError(
                f"Homey answered HTTP {response.status_code} for {method} {path}."
            )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return None

    # -- model of the home -------------------------------------------------

    def _zones(self, client: httpx.Client) -> Dict[str, Dict[str, Any]]:
        zones = self._request(client, "GET", "/zones/zone/") or {}
        out: Dict[str, Dict[str, Any]] = {}
        for zid, zone in zones.items():
            out[zid] = {
                "id": zid,
                "name": zone.get("name", ""),
                "parent": zone.get("parent"),
            }
        for zone in out.values():
            names, seen, cur = [], set(), zone
            while cur and cur["id"] not in seen:
                seen.add(cur["id"])
                names.append(cur["name"])
                cur = out.get(cur.get("parent") or "")
            zone["path"] = " > ".join(reversed(names))
        return out

    def _lights(
        self, client: httpx.Client, zones: Dict[str, Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        devices = self._request(client, "GET", "/devices/device/") or {}
        lights = []
        for did, dev in devices.items():
            caps = dev.get("capabilitiesObj") or {}
            # A smart plug declared as a light (``virtualClass``) counts too.
            is_light = "light" in (dev.get("class"), dev.get("virtualClass"))
            if not is_light or "onoff" not in caps:
                continue
            zone = zones.get(dev.get("zone") or "", {})
            dim = (caps.get("dim") or {}).get("value")
            lights.append(
                {
                    "id": did,
                    "name": str(dev.get("name", "")).strip(),
                    "zone_id": zone.get("id"),
                    "zone": zone.get("path", ""),
                    "on": bool((caps.get("onoff") or {}).get("value")),
                    "dim": None if dim is None else round(float(dim) * 100),
                    "dimmable": "dim" in caps,
                    "available": dev.get("available", True) is not False,
                }
            )
        return sorted(lights, key=lambda d: (d["zone"], d["name"]))

    @staticmethod
    def _zone_and_children(zones: Dict[str, Dict[str, Any]], root: str) -> set:
        found, changed = {root}, True
        while changed:
            changed = False
            for zid, zone in zones.items():
                if zid not in found and zone.get("parent") in found:
                    found.add(zid)
                    changed = True
        return found

    def _resolve_zone(
        self, zones: Dict[str, Dict[str, Any]], wanted: str
    ) -> Dict[str, Any]:
        items = list(zones.values())
        hits = _pick(items, wanted) or _pick(items, wanted, key="path")
        if not hits:
            raise _HomeyError(f"No room matches '{wanted}'.")
        if len(hits) > 1:
            paths = "; ".join(sorted(z["path"] for z in hits))
            raise _HomeyError(
                f"'{wanted}' matches several rooms: {paths}. Name the floor too."
            )
        return hits[0]

    def _targets(
        self,
        lights: List[Dict[str, Any]],
        zones: Dict[str, Dict[str, Any]],
        params: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], str]:
        device = str(params.get("device") or "").strip()
        zone = str(params.get("zone") or "").strip()
        if device:
            pool = lights
            if zone:
                z = self._resolve_zone(zones, zone)
                ids = self._zone_and_children(zones, z["id"])
                pool = [d for d in lights if d["zone_id"] in ids]
            hits = _pick(pool, device)
            if not hits:
                raise _HomeyError(f"No light matches '{device}'.")
            if len(hits) > 1:
                names = "; ".join(f"{d['name']} ({d['zone']})" for d in hits)
                raise _HomeyError(
                    f"'{device}' matches several lights: {names}. Be more precise."
                )
            return hits, hits[0]["name"]
        if zone:
            z = self._resolve_zone(zones, zone)
            ids = self._zone_and_children(zones, z["id"])
            hits = [d for d in lights if d["zone_id"] in ids]
            if not hits:
                raise _HomeyError(f"There is no light in {z['path']}.")
            return hits, z["path"]
        raise _HomeyError("Say which light ('device') or which room ('zone').")

    @staticmethod
    def _describe(light: Dict[str, Any]) -> str:
        if not light["available"]:
            state = "unavailable"
        elif not light["on"]:
            state = "off"
        elif light["dim"] is not None:
            state = f"on {light['dim']}%"
        else:
            state = "on"
        return f"- {light['name']} ({light['zone']}): {state}"

    # -- actions -----------------------------------------------------------

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action", "")).strip().lower()
        if action not in _ACTIONS:
            return self._fail(
                f"Unknown action '{action}'. Use one of: {', '.join(_ACTIONS)}."
            )
        try:
            if action == "start_flow" and not self._allowed_flows():
                raise _HomeyError(
                    "No Flow is allowed: list the Flow names Jarvis may start "
                    "in HOMEY_ALLOWED_FLOWS."
                )
            with self._client() as client:
                return getattr(self, f"_do_{action}")(client, params)
        except _HomeyError as exc:
            return self._fail(str(exc))

    def _do_list_lights(
        self, client: httpx.Client, params: Dict[str, Any]
    ) -> ToolResult:
        zones = self._zones(client)
        lights = self._lights(client, zones)
        title = "Lights"
        if params.get("zone"):
            z = self._resolve_zone(zones, str(params["zone"]))
            ids = self._zone_and_children(zones, z["id"])
            lights = [d for d in lights if d["zone_id"] in ids]
            title = f"Lights in {z['path']}"
        if not lights:
            return self._ok(f"{title}: none.", lights=[])
        body = "\n".join(self._describe(d) for d in lights)
        return self._ok(f"{title}:\n{body}", lights=lights)

    def _do_status(self, client: httpx.Client, params: Dict[str, Any]) -> ToolResult:
        zones = self._zones(client)
        hits, label = self._targets(self._lights(client, zones), zones, params)
        body = "\n".join(self._describe(d) for d in hits)
        return self._ok(f"{label}:\n{body}", lights=hits)

    def _switch(
        self, client: httpx.Client, params: Dict[str, Any], on: bool
    ) -> ToolResult:
        zones = self._zones(client)
        hits, label = self._targets(self._lights(client, zones), zones, params)
        for light in hits:
            self._request(
                client,
                "PUT",
                f"/devices/device/{light['id']}/capability/onoff",
                {"value": on},
            )
        word = "on" if on else "off"
        return self._ok(
            f"Switched {word}: {label} ({len(hits)} light(s)).",
            changed=[d["name"] for d in hits],
        )

    def _do_on(self, client: httpx.Client, params: Dict[str, Any]) -> ToolResult:
        return self._switch(client, params, True)

    def _do_off(self, client: httpx.Client, params: Dict[str, Any]) -> ToolResult:
        return self._switch(client, params, False)

    def _do_dim(self, client: httpx.Client, params: Dict[str, Any]) -> ToolResult:
        try:
            level = max(0, min(int(params.get("level")), 100))
        except (TypeError, ValueError):
            raise _HomeyError("A brightness between 0 and 100 is required.")
        zones = self._zones(client)
        hits, label = self._targets(self._lights(client, zones), zones, params)
        dimmable = [d for d in hits if d["dimmable"]]
        if not dimmable:
            raise _HomeyError(f"{label}: these lights cannot be dimmed.")
        for light in dimmable:
            self._request(
                client,
                "PUT",
                f"/devices/device/{light['id']}/capability/dim",
                {"value": level / 100},
            )
        skipped = len(hits) - len(dimmable)
        note = f" ({skipped} not dimmable, left as is)" if skipped else ""
        return self._ok(
            f"Brightness {level}%: {label}{note}.",
            changed=[d["name"] for d in dimmable],
            level=level,
        )

    def _moods(self, client: httpx.Client) -> List[Dict[str, Any]]:
        moods = self._request(client, "GET", "/moods/mood/") or {}
        return [
            {"id": mid, "name": str(m.get("name", "")).strip()}
            for mid, m in moods.items()
        ]

    def _do_list_moods(
        self, client: httpx.Client, params: Dict[str, Any]
    ) -> ToolResult:
        moods = self._moods(client)
        names = sorted(m["name"] for m in moods)
        if not names:
            return self._ok("No moods found.", moods=[])
        return self._ok("Moods: " + ", ".join(names), moods=names)

    def _do_set_mood(self, client: httpx.Client, params: Dict[str, Any]) -> ToolResult:
        wanted = str(params.get("name") or "").strip()
        if not wanted:
            raise _HomeyError("A mood name is required.")
        hits = _pick(self._moods(client), wanted)
        if not hits:
            raise _HomeyError(f"No mood matches '{wanted}'.")
        if len(hits) > 1:
            raise _HomeyError(
                f"'{wanted}' matches several moods: "
                + ", ".join(m["name"] for m in hits)
            )
        mood = hits[0]
        self._request(client, "POST", f"/moods/mood/{mood['id']}/set")
        return self._ok(f"Mood '{mood['name']}' activated.", mood=mood["name"])

    def _flows(self, client: httpx.Client) -> List[Dict[str, Any]]:
        """Allow-listed Flows only, standard and advanced."""
        allowed = {_norm(n) for n in self._allowed_flows()}
        flows = []
        for kind, path in (
            ("standard", "/flow/flow/"),
            ("advanced", "/flow/advancedflow/"),
        ):
            for fid, flow in (self._request(client, "GET", path) or {}).items():
                name = str(flow.get("name", "")).strip()
                if _norm(name) in allowed:
                    flows.append(
                        {
                            "id": fid,
                            "name": name,
                            "kind": kind,
                            "enabled": flow.get("enabled", True) is not False,
                        }
                    )
        return flows

    def _do_list_flows(
        self, client: httpx.Client, params: Dict[str, Any]
    ) -> ToolResult:
        if not self._allowed_flows():
            return self._ok("No Flow is allowed.", flows=[])
        names = sorted(f["name"] for f in self._flows(client))
        if not names:
            return self._ok("None of the allowed Flows exists on Homey.", flows=[])
        return self._ok("Allowed Flows: " + ", ".join(names), flows=names)

    def _do_start_flow(
        self, client: httpx.Client, params: Dict[str, Any]
    ) -> ToolResult:
        wanted = str(params.get("name") or "").strip()
        if not wanted:
            raise _HomeyError("A Flow name is required.")
        # Only exact (normalised) names: a partial match could start the
        # wrong Flow, and Flows can do anything.
        hits = [f for f in self._flows(client) if _norm(f["name"]) == _norm(wanted)]
        if not hits:
            raise _HomeyError(
                f"'{wanted}' is not an allowed Flow. Use list_flows to see them."
            )
        flow = hits[0]
        if not flow["enabled"]:
            raise _HomeyError(f"Flow '{flow['name']}' is disabled in Homey.")
        segment = "advancedflow" if flow["kind"] == "advanced" else "flow"
        self._request(client, "POST", f"/flow/{segment}/{flow['id']}/trigger")
        return self._ok(f"Flow '{flow['name']}' started.", flow=flow["name"])


__all__ = ["HomeyControlTool"]
