"""Apple Reminders — create, list and complete reminders in the macOS app.

Reminders made here go to the user's Reminders account (iCloud for most
people), so they ring on the iPhone, iPad and Watch too, even when the Mac
is asleep.

Why Swift and not AppleScript: Reminders' AppleScript walks every reminder
ever made, completed ones included. On a real account with ~2,600 reminders a
single "open reminders" query took over 20 seconds; EventKit (the framework
the Reminders app itself uses) answers in about 0.1 s. The small Swift helper
below is compiled once with ``swiftc`` (Xcode Command Line Tools) into the
OpenJarvis home and reused; its file name carries a hash of its source, so an
update recompiles it automatically. The first call therefore takes ~30 s.

Dates are parsed in Python and handed to the helper as plain numbers (year,
month, day, hour, minute) in the Mac's local time. Every value travels as a
process argument, never as code. macOS only; elsewhere the tool fails cleanly.

Deliberately no delete: the worst a confused model can do is add a reminder
or tick one off, both of which the user sees and can undo in the app.

Lists named in ``APPLE_REMINDERS_IGNORED_LISTS`` (``credentials.toml`` section
``apple_reminders``, or environment; comma-separated) do not exist for this
tool: a shared shopping list, for example.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, time, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from openjarvis.core.credentials import get_tool_credential
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

_TOOL_NAME = "apple_reminders"
_RUN_TIMEOUT_SECONDS = 20
_COMPILE_TIMEOUT_SECONDS = 240
_DEFAULT_HOUR = 9  # a date without a time rings at 09:00
_MAX_LISTED = 50
_MAX_SUGGESTED = 10
_MIN_FUZZY_LETTERS = 4
_MIN_SIMILARITY = 0.7
_MIN_LEAD = 0.15

_ACTIONS = ("create", "list", "complete")

# The helper prints exactly one JSON object on stdout.
#   list     <list|"">
#   create   <title> <list|""> <notes|""> <hasDate 0|1> <y> <m> <d> <h> <min>
#   complete <title> <list|"">
_HELPER_SOURCE = r"""
import EventKit
import Foundation

let store = EKEventStore()

func emit(_ object: [String: Any]) -> Never {
    let data = try! JSONSerialization.data(withJSONObject: object, options: [])
    FileHandle.standardOutput.write(data)
    exit(0)
}

func fail(_ code: String, _ extra: [String: Any] = [:]) -> Never {
    var out: [String: Any] = ["ok": false, "error": code]
    for (k, v) in extra { out[k] = v }
    emit(out)
}

func requestAccess() {
    let done = DispatchSemaphore(value: 0)
    var granted = false
    if #available(macOS 14.0, *) {
        store.requestFullAccessToReminders { ok, _ in granted = ok; done.signal() }
    } else {
        store.requestAccess(to: .reminder) { ok, _ in granted = ok; done.signal() }
    }
    done.wait()
    if !granted { fail("no_access") }
}

func calendars(named name: String) -> [EKCalendar]? {
    let all = store.calendars(for: .reminder)
    if name.isEmpty { return nil }
    let hits = all.filter { $0.title.compare(name, options: [.caseInsensitive, .diacriticInsensitive]) == .orderedSame }
    if hits.isEmpty { fail("no_list") }
    return hits
}

func openReminders(in cals: [EKCalendar]?) -> [EKReminder] {
    let done = DispatchSemaphore(value: 0)
    var found: [EKReminder] = []
    let predicate = store.predicateForIncompleteReminders(
        withDueDateStarting: nil, ending: nil, calendars: cals)
    store.fetchReminders(matching: predicate) { items in
        found = items ?? []
        done.signal()
    }
    done.wait()
    return found
}

func localText(_ comps: DateComponents?) -> Any {
    guard let comps = comps, let y = comps.year, let m = comps.month, let d = comps.day else {
        return NSNull()
    }
    if let h = comps.hour {
        return String(format: "%04d-%02d-%02dT%02d:%02d", y, m, d, h, comps.minute ?? 0)
    }
    return String(format: "%04d-%02d-%02d", y, m, d)
}

let args = Array(CommandLine.arguments.dropFirst())
guard let command = args.first else { fail("usage") }
requestAccess()

switch command {
case "list":
    let name = args.count > 1 ? args[1] : ""
    let items = openReminders(in: calendars(named: name)).map { r -> [String: Any] in
        ["title": r.title ?? "", "list": r.calendar.title, "due": localText(r.dueDateComponents)]
    }
    emit(["ok": true, "reminders": items])

case "create":
    guard args.count >= 10, let y = Int(args[5]), let m = Int(args[6]), let d = Int(args[7]),
          let h = Int(args[8]), let mi = Int(args[9]) else { fail("usage") }
    let target: EKCalendar
    if let named = calendars(named: args[2]) {
        target = named[0]
    } else if let def = store.defaultCalendarForNewReminders() {
        target = def
    } else {
        fail("no_list")
    }
    let reminder = EKReminder(eventStore: store)
    reminder.title = args[1]
    reminder.calendar = target
    if !args[3].isEmpty { reminder.notes = args[3] }
    if args[4] == "1" {
        var comps = DateComponents(year: y, month: m, day: d, hour: h, minute: mi)
        comps.calendar = Calendar.current
        comps.timeZone = TimeZone.current
        reminder.dueDateComponents = comps
        if let when = Calendar.current.date(from: comps) {
            reminder.addAlarm(EKAlarm(absoluteDate: when))
        }
    }
    do { try store.save(reminder, commit: true) } catch {
        fail("save_failed", ["detail": error.localizedDescription])
    }
    emit(["ok": true, "list": target.title, "due": localText(reminder.dueDateComponents)])

case "complete":
    guard args.count >= 3 else { fail("usage") }
    let title = args[1]
    let hits = openReminders(in: calendars(named: args[2])).filter {
        ($0.title ?? "").compare(title, options: [.caseInsensitive, .diacriticInsensitive]) == .orderedSame
    }
    if hits.isEmpty { fail("not_found") }
    if hits.count > 1 {
        fail("ambiguous", ["lists": hits.map { $0.calendar.title }])
    }
    hits[0].isCompleted = true
    do { try store.save(hits[0], commit: true) } catch {
        fail("save_failed", ["detail": error.localizedDescription])
    }
    emit(["ok": true, "list": hits[0].calendar.title])

default:
    fail("usage")
}
"""  # noqa: E501 -- Swift source, kept byte-identical to the compiled helper


def _plain(text: str) -> str:
    """Letters and digits only, without accents: 'Pôle emploi' -> 'poleemploi'."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if c.isalnum())


def _closest_title(spoken: str, titles: List[str]) -> Optional[str]:
    """Return the title that was clearly meant, or None when unsure.

    A dictated title arrives misspelt ("géré Paul emploi"), so spelling is
    compared without spaces or accents. Two similar titles count as unsure.
    """
    wanted = _plain(spoken)
    if len(wanted) < _MIN_FUZZY_LETTERS:
        return None
    scored = sorted(
        (
            (SequenceMatcher(None, wanted, _plain(title)).ratio(), title)
            for title in set(titles)
        ),
        reverse=True,
    )
    if not scored or scored[0][0] < _MIN_SIMILARITY:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < _MIN_LEAD:
        return None
    return scored[0][1]


def _ignored_lists() -> Set[str]:
    raw = get_tool_credential(_TOOL_NAME, "APPLE_REMINDERS_IGNORED_LISTS") or ""
    return {plain for name in raw.split(",") if (plain := _plain(name))}


class _RemindersError(Exception):
    """A user-facing failure."""


def _now() -> datetime:
    """Local wall-clock time (patched in tests)."""
    return datetime.now()


def _fmt(when: datetime) -> str:
    return when.strftime("%Y-%m-%d %H:%M (%A)")


def _parse_due(raw: Any) -> datetime:
    """Parse an ISO local date or date-time; a bare date means 09:00."""
    text = str(raw).strip().replace(" ", "T", 1)
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        raise _RemindersError(
            f"'{raw}' is not a date. Use the form 2026-12-22T10:30 (local time)."
        ) from None
    if "T" not in text:
        when = datetime.combine(when.date(), time(_DEFAULT_HOUR, 0))
    # Reminders works in the Mac's local time; drop any offset the model added.
    return when.replace(tzinfo=None, second=0, microsecond=0)


def _helper_dir() -> Path:
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / "bin"


def _helper_path() -> Path:
    digest = hashlib.sha256(_HELPER_SOURCE.encode("utf-8")).hexdigest()[:12]
    return _helper_dir() / f"apple-reminders-{digest}"


def _ensure_helper() -> Path:
    """Return the compiled helper, compiling it on first use."""
    binary = _helper_path()
    if binary.exists():
        return binary
    swiftc = shutil.which("swiftc")
    if not swiftc:
        raise _RemindersError(
            "The Swift compiler is missing: install Apple's command line tools "
            "with 'xcode-select --install'."
        )
    binary.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "main.swift"
        source.write_text(_HELPER_SOURCE, encoding="utf-8")
        built = Path(tmp) / "helper"
        proc = subprocess.run(
            [swiftc, "-O", str(source), "-o", str(built)],
            capture_output=True,
            text=True,
            timeout=_COMPILE_TIMEOUT_SECONDS,
            check=False,
        )
        if proc.returncode != 0 or not built.exists():
            detail = (proc.stderr or "").strip().splitlines()[-1:] or ["unknown"]
            raise _RemindersError(f"Could not build the Reminders helper: {detail[0]}")
        os.replace(built, binary)  # atomic: a half-written binary is never used
    return binary


def _call_helper(args: List[str]) -> Dict[str, Any]:
    binary = _ensure_helper()
    proc = subprocess.run(
        [str(binary), *args],
        capture_output=True,
        text=True,
        timeout=_RUN_TIMEOUT_SECONDS,
        check=False,
    )
    try:
        reply = json.loads(proc.stdout or "")
    except ValueError:
        raise _RemindersError(
            "The Reminders helper gave no answer: "
            + ((proc.stderr or "").strip()[:200] or f"exit code {proc.returncode}")
        ) from None
    if not isinstance(reply, dict):
        raise _RemindersError("The Reminders helper gave an unexpected answer.")
    return reply


def _due_from_text(text: Any) -> Optional[datetime]:
    if not text:
        return None
    try:
        return _parse_due(text)
    except _RemindersError:
        return None


@ToolRegistry.register(_TOOL_NAME)
class AppleRemindersTool(BaseTool):
    """Create, list and complete reminders in Apple Reminders."""

    tool_id = _TOOL_NAME

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=_TOOL_NAME,
            description=(
                "Apple Reminders on this Mac (synced to the user's iPhone and "
                "Watch). 'create' adds a reminder that rings at a given time: "
                "give 'due' as local ISO time (e.g. 2026-12-22T10:30) or "
                "'in_minutes' for 'in 20 minutes'. 'list' shows open reminders; "
                "'complete' ticks one off by its title. Every answer "
                "includes the current local time: use it to turn 'tomorrow' "
                f"into a date. Current local time: {_fmt(_now())}."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(_ACTIONS),
                        "description": "What to do.",
                    },
                    "title": {
                        "type": "string",
                        "description": "Reminder text, for create/complete.",
                    },
                    "due": {
                        "type": "string",
                        "description": (
                            "When it rings, local time, ISO 8601 "
                            "(2026-12-22T10:30). A date alone rings at 09:00."
                        ),
                    },
                    "in_minutes": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Alternative to 'due': ring in N minutes.",
                    },
                    "list": {
                        "type": "string",
                        "description": (
                            "Reminders list (e.g. 'Courses'). Default: the "
                            "default list for create, every list otherwise."
                        ),
                    },
                    "notes": {
                        "type": "string",
                        "description": "Optional details, for create.",
                    },
                },
                "required": ["action"],
            },
            category="productivity",
            cost_estimate=0.0,
            latency_estimate=0.5,
            # The very first call compiles the helper.
            timeout_seconds=float(_COMPILE_TIMEOUT_SECONDS + _RUN_TIMEOUT_SECONDS),
            metadata={"platform": "darwin"},
        )

    # -- result helpers ----------------------------------------------------

    def _fail(self, message: str) -> ToolResult:
        return ToolResult(
            tool_name=self.tool_id,
            content=f"{message} (now: {_fmt(_now())})",
            success=False,
        )

    def _ok(self, message: str, **metadata: Any) -> ToolResult:
        return ToolResult(
            tool_name=self.tool_id,
            content=f"{message} (now: {_fmt(_now())})",
            success=True,
            metadata=metadata,
        )

    # -- actions -----------------------------------------------------------

    def execute(self, **params: Any) -> ToolResult:
        if sys.platform != "darwin":
            return self._fail("Apple Reminders is only available on macOS.")
        action = str(params.get("action", "")).strip().lower()
        if action not in _ACTIONS:
            return self._fail(
                f"Unknown action '{action}'. Use one of: {', '.join(_ACTIONS)}."
            )
        list_name = str(params.get("list") or "").strip()
        try:
            if _plain(list_name) in _ignored_lists():
                self._common_error({"error": "no_list"}, list_name)
            if action == "create":
                return self._create(params, list_name)
            if action == "list":
                return self._list(list_name)
            return self._complete(params, list_name)
        except _RemindersError as exc:
            return self._fail(str(exc))
        except subprocess.TimeoutExpired:
            return self._fail("Reminders did not answer in time.")
        except OSError as exc:
            return self._fail(f"Reminders failed: {exc}")

    @staticmethod
    def _common_error(reply: Dict[str, Any], list_name: str) -> None:
        code = reply.get("error")
        if code == "no_access":
            raise _RemindersError(
                "No access to Reminders: allow it in System Settings > Privacy "
                "& Security > Reminders."
            )
        if code == "no_list":
            raise _RemindersError(f"There is no Reminders list named '{list_name}'.")
        if code == "save_failed":
            raise _RemindersError(
                f"Reminders could not save: {reply.get('detail', 'unknown error')}"
            )
        if code:
            raise _RemindersError(f"Reminders helper error: {code}")

    def _when(self, params: Dict[str, Any]) -> Optional[datetime]:
        if params.get("in_minutes") not in (None, "") and params.get("due") not in (
            None,
            "",
        ):
            # Small models sometimes send both; guessing would ring at the
            # wrong time.
            raise _RemindersError("Give either 'due' or 'in_minutes', not both.")
        if params.get("in_minutes") not in (None, ""):
            try:
                minutes = int(params["in_minutes"])
            except (TypeError, ValueError):
                raise _RemindersError("'in_minutes' must be a whole number.") from None
            if minutes < 1:
                raise _RemindersError("'in_minutes' must be at least 1.")
            return (_now() + timedelta(minutes=minutes)).replace(
                second=0, microsecond=0
            )
        if params.get("due") not in (None, ""):
            return _parse_due(params["due"])
        return None

    def _create(self, params: Dict[str, Any], list_name: str) -> ToolResult:
        title = str(params.get("title") or "").strip()
        if not title:
            return self._fail("A reminder needs a title.")
        when = self._when(params)
        if when is not None and when <= _now():
            return self._fail(f"{_fmt(when)} is already past: pick a later time.")
        notes = str(params.get("notes") or "").strip()
        args = ["create", title, list_name, notes, "1" if when else "0"]
        if when:
            args += [str(when.year), str(when.month), str(when.day)]
            args += [str(when.hour), str(when.minute)]
        else:
            args += ["0", "0", "0", "0", "0"]
        reply = _call_helper(args)
        if not reply.get("ok"):
            self._common_error(reply, list_name)
        used_list = reply.get("list") or list_name or "default"
        if when:
            text = f"Reminder '{title}' set for {_fmt(when)} in list '{used_list}'."
        else:
            text = f"Reminder '{title}' added to list '{used_list}' (no alarm)."
        return self._ok(
            text,
            title=title,
            list=used_list,
            due=when.isoformat(timespec="minutes") if when else None,
        )

    def _open(self, list_name: str) -> List[Dict[str, Any]]:
        """Open reminders, without those of the ignored lists."""
        reply = _call_helper(["list", list_name])
        if not reply.get("ok"):
            self._common_error(reply, list_name)
        ignored = _ignored_lists()
        return [
            r
            for r in reply.get("reminders") or []
            if _plain(str(r.get("list", ""))) not in ignored
        ]

    def _list(self, list_name: str) -> ToolResult:
        items = [
            {
                "title": str(r.get("title", "")).strip(),
                "list": str(r.get("list", "")),
                "due": _due_from_text(r.get("due")),
            }
            for r in self._open(list_name)
            if str(r.get("title", "")).strip()
        ]
        # Dated ones first, soonest first; undated after, in app order.
        items.sort(key=lambda i: (i["due"] is None, i["due"] or datetime.max))
        shown = items[:_MAX_LISTED]
        if not shown:
            return self._ok("No open reminders.", reminders=[])
        lines = [
            f"- {i['title']} [{i['list']}]"
            + (f" — {_fmt(i['due'])}" if i["due"] else "")
            for i in shown
        ]
        if len(items) > len(shown):
            lines.append(f"... and {len(items) - len(shown)} more.")
        return self._ok(
            "Open reminders:\n" + "\n".join(lines),
            reminders=[
                {
                    **i,
                    "due": i["due"].isoformat(timespec="minutes") if i["due"] else None,
                }
                for i in shown
            ],
        )

    def _several(self, title: str, lists: List[str]) -> ToolResult:
        return self._fail(
            f"Several open reminders are titled '{title}' ({', '.join(lists)}): "
            "name the list too."
        )

    def _complete(self, params: Dict[str, Any], list_name: str) -> ToolResult:
        title = str(params.get("title") or "").strip()
        if not title:
            return self._fail("Give the title of the reminder to tick off.")
        if not list_name and _ignored_lists():
            # Name the list, so that the same title in an ignored one is safe.
            lists = {
                str(r.get("list", ""))
                for r in self._open("")
                if _plain(str(r.get("title", ""))) == _plain(title)
            }
            if len(lists) > 1:
                return self._several(title, sorted(lists))
            if lists:
                list_name = lists.pop()
                reply = _call_helper(["complete", title, list_name])
            else:
                reply = {"error": "not_found"}
        else:
            reply = _call_helper(["complete", title, list_name])
        if reply.get("error") == "not_found":
            listed = self._open(list_name)
            titles = [text for r in listed if (text := str(r.get("title", "")).strip())]
            match = _closest_title(title, titles)
            if match is None:
                known = "; ".join(titles[:_MAX_SUGGESTED]) or "none"
                return self._fail(
                    f"No open reminder is titled '{title}'. Open reminders: {known}."
                )
            title = match
            homes = {
                str(r.get("list", ""))
                for r in listed
                if str(r.get("title", "")).strip() == title
            }
            if len(homes) == 1:
                list_name = homes.pop() or list_name
            reply = _call_helper(["complete", title, list_name])
        if reply.get("error") == "ambiguous":
            return self._several(title, reply.get("lists") or [])
        if not reply.get("ok"):
            self._common_error(reply, list_name)
        return self._ok(
            f"Reminder '{title}' ticked off in list '{reply.get('list', '')}'.",
            title=title,
        )


__all__ = ["AppleRemindersTool"]
