"""Report ready tickets that the admission gate refuses and draft their intake documents.

The report reads tickets and changes none. A draft repeats only what a ticket states. What is
missing or contradictory stays missing, and a draft never carries a consent: only the owner gives it.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from planfile.autonomous_intake import (
    CANONICAL_INTAKE_SCHEMA,
    DEFAULT_SUPPORTED_EXECUTORS,
    REPOSITORY_RE,
    admit_intake_document,
    autonomous_intake_skip_reason,
    build_intake_document,
)
from planfile.autonomous_intake_rules import classify_scope_path, is_placeholder_criterion

INTAKE_REPORT_SCHEMA = "planfile.intake-report/v1"
GROUPS = ("criteria_and_paths", "criteria_only", "paths_only", "neither")

# The Coding Agent names itself ``coding-agent`` in the envelope below and ``subactor-coding-agent``
# in an intake document. This envelope has exactly one operation.
_CODING_TASK_SCHEMA = "subactor.coding-agent-task/v1"
_CODING_TASK_ROUTE = {"executor": "subactor-coding-agent", "operation": "code_implementation"}

_REPOSITORY_LABELS = ("repo:", "repository:", "github-repository:")
_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_PATH = re.compile(r"(?<![\w./-])(?:[\w.-]+/)+[\w.-]*\.[A-Za-z]\w{0,7}\b")
_HEADING = re.compile(r"^\s*(?:#{1,6}\s*)?(?:\*\*)?([^:*\n]{3,60}?)(?:\*\*)?\s*:?\s*(?:\*\*)?\s*$")
_CRITERIA_TITLE = re.compile(r"\b(acceptance|success criteria|definition of done|kryteria)\b", re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.+?)\s*$")
_CHECKBOX = re.compile(r"^\s*[-*]\s+\[[ xX]\]\s+(.+?)\s*$")
_FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_MAX_CANDIDATES = 50
# The GitHub intake stores the start of an issue as the criterion and cuts it at 400 characters.
_EXCERPT_LENGTH = 399


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _plain(ticket: Any) -> dict[str, Any]:
    """Return a ticket as the JSON data that the API and the store use."""
    return dict(ticket) if isinstance(ticket, Mapping) else ticket.model_dump(mode="json")


def source_text(ticket: Mapping[str, Any]) -> str:
    """Return the description together with the issue text that the executor would read."""
    prompt = _mapping(ticket.get("inputs")).get("prompt")
    return "\n".join(text for text in (ticket.get("description"), prompt) if isinstance(text, str))


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _text_criteria(text: str) -> list[str]:
    """Return checkboxes, and list items directly below a heading about acceptance."""
    found, in_section = [], False
    for line in text.splitlines():
        box, bullet = _CHECKBOX.match(line), _BULLET.match(line)
        if box:
            found.append(box[1])
        elif bullet and in_section:
            found.append(bullet[1])
        elif line.strip() and not line.startswith((" ", "\t")):
            heading = _HEADING.match(line)
            in_section = bool(heading and _CRITERIA_TITLE.search(heading[1]))
    return _unique(found)


def _is_cut_excerpt(criterion: str, text: str) -> bool:
    """Return True for the cut start of a longer text, which states no complete criterion."""
    if len(criterion) < _EXCERPT_LENGTH:
        return False
    _, found, rest = " ".join(text.split()).partition(" ".join(criterion.split()))
    return bool(found and rest.strip())


def _criteria(ticket: Mapping[str, Any], text: str) -> list[str]:
    stated = [item.strip() for item in ticket.get("acceptance_criteria") or [] if isinstance(item, str)]
    stated = [item for item in stated if item and not is_placeholder_criterion(item) and not _is_cut_excerpt(item, text)]
    return _unique(stated) or [item for item in _text_criteria(text) if not is_placeholder_criterion(item)]


def _scope(ticket: Mapping[str, Any]) -> list[str]:
    """Return the declared files. One unbounded entry makes the whole scope unclear."""
    files = [item for item in ticket.get("files") or [] if isinstance(item, str)]
    return [] if any(classify_scope_path(item) for item in files) else _unique(files)


def _mentioned_paths(text: str) -> list[str]:
    return _unique(_PATH.findall(_URL.sub(" ", text)))[:_MAX_CANDIDATES]


def _repository(ticket: Mapping[str, Any]) -> str | None:
    """Return the repository when every place that names one agrees."""
    inputs = _mapping(ticket.get("inputs"))
    named = {
        _mapping(_mapping(ticket.get("source")).get("context")).get("repository"),
        _mapping(inputs.get("api_body")).get("repository"),
    }
    for label in ticket.get("labels") or []:
        for prefix in _REPOSITORY_LABELS:
            if isinstance(label, str) and label.lower().startswith(prefix):
                named.add(label[len(prefix):].strip())
    named = {name for name in named if isinstance(name, str) and REPOSITORY_RE.fullmatch(name)}
    return named.pop() if len(named) == 1 else None


def _route(ticket: Mapping[str, Any]) -> dict[str, str]:
    if _mapping(_mapping(ticket.get("inputs")).get("api_body")).get("schema") == _CODING_TASK_SCHEMA:
        return dict(_CODING_TASK_ROUTE)
    handler = _mapping(ticket.get("executor")).get("handler")
    return {"executor": handler} if handler in DEFAULT_SUPPORTED_EXECUTORS else {}


def draft_document(ticket: Any) -> dict[str, Any]:
    """Build a draft from what the ticket states. Its consent is always missing."""
    data = _plain(ticket)
    stated = _mapping(data.get("inputs")).get("autonomous_intake")
    document: dict[str, Any] = dict(stated) if isinstance(stated, Mapping) else {}
    document.setdefault("schema", CANONICAL_INTAKE_SCHEMA)
    repository = _repository(data)
    if repository:
        document.setdefault("repository", repository)
    route = _route(data)
    if route:
        document.setdefault("route", route)
    name = data.get("name")
    if isinstance(name, str) and name.strip():
        document.setdefault("goal", name.strip())
    # Empty lists say "missing". Without them the gate would fall back to other ticket fields.
    if not document.get("scope"):
        document["scope"] = _scope(data)
    if not document.get("successCriteria"):
        document["successCriteria"] = _criteria(data, source_text(data))
    document["consent"] = {"status": "missing"}
    return document


def _row(ticket: dict[str, Any], reason: str) -> dict[str, Any]:
    text, draft = source_text(ticket), draft_document(ticket)
    mentioned = _mentioned_paths(text)
    has_criteria, has_paths = bool(draft["successCriteria"]), bool(draft["scope"] or mentioned)
    group = GROUPS[(0 if has_paths else 1) if has_criteria else (2 if has_paths else 3)]
    gate = admit_intake_document(build_intake_document(ticket))
    checked = admit_intake_document({**draft, "ticketId": ticket.get("id")})
    return {
        "ticket_id": ticket.get("id"),
        "name": ticket.get("name"),
        "repository": draft.get("repository"),
        "queue": _mapping(ticket.get("execution")).get("queue"),
        "group": group,
        "refusal": reason,
        "missing_fields": list(gate.missing_fields),
        "missing_in_draft": list(checked.missing_fields),
        # Paths that the text only mentions are a hint for the owner, not a scope.
        "mentioned_paths": [path for path in mentioned if path not in draft["scope"]]
        if isinstance(draft["scope"], list) else [],
        "draft": draft,
    }


def intake_report(tickets: Iterable[Any], *, queue: str | None = None) -> dict[str, Any]:
    """List open ready tickets that the gate refuses, with the reason and a draft for each."""
    ready, rows = 0, []
    for ticket in map(_plain, tickets):
        execution = _mapping(ticket.get("execution"))
        if ticket.get("status") != "open" or execution.get("state") != "ready":
            continue
        if queue is not None and execution.get("queue") != queue:
            continue
        ready += 1
        reason, _ = autonomous_intake_skip_reason(ticket)
        if reason:
            rows.append(_row(ticket, reason))
    rows.sort(key=lambda row: (GROUPS.index(row["group"]), str(row["ticket_id"])))
    return {
        "schema": INTAKE_REPORT_SCHEMA,
        "grants_consent": False,
        "ready": ready,
        "refused": len(rows),
        "groups": {group: sum(row["group"] == group for row in rows) for group in GROUPS},
        "tickets": rows,
    }


def write_drafts(report: Mapping[str, Any], directory: Path) -> list[Path]:
    """Write one private draft for each ticket outside any store. Existing files are kept."""
    target = directory.expanduser().resolve()
    if ".planfile" in target.parts:
        raise ValueError("Write drafts outside the .planfile store")
    drafts = {}
    for row in report["tickets"]:
        if not isinstance(row["ticket_id"], str) or not _FILE_NAME.fullmatch(row["ticket_id"]):
            raise ValueError(f"Ticket ID is not usable as a file name: {row['ticket_id']!r}")
        drafts[target / f"{row['ticket_id']}.json"] = row["draft"]
    existing = sorted(path.name for path in drafts if path.exists())
    if existing:
        raise ValueError(f"Drafts already exist and are kept: {', '.join(existing[:5])}")
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    for path, draft in drafts.items():
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(draft, ensure_ascii=False, indent=2) + "\n")
    return list(drafts)
