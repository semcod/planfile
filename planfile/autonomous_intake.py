"""Canonical autonomous coding ticket admission adapter for Planfile.

Mirrors ``wellmanifest/autonomy`` ticket intake contract at revision
``25f729512fe3b0998735a69f5346681700b0b972`` without adding runtime dependencies
or synthesizing missing operator input or dispatch authority.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AUTONOMY_CONTRACT_REVISION = "25f729512fe3b0998735a69f5346681700b0b972"
CANONICAL_INTAKE_SCHEMA = "wellmanifest.autonomy/autonomous-ticket-intake/v1"
COMPAT_INTAKE_SCHEMA = "wellmanifest.autonomy/ticket-intake/v1"
INTAKE_SCHEMAS = frozenset({CANONICAL_INTAKE_SCHEMA, COMPAT_INTAKE_SCHEMA})
ADMISSION_RECORD_SCHEMA = "wellmanifest.autonomy/ticket-admission-record/v1"

MAX_INTAKE_JSON_DEPTH = 64

TICKET_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{1,127}$")
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

DEFAULT_SUPPORTED_OPERATIONS = frozenset({
    "code_implementation",
    "ticket_execution",
    "autonomous_coding",
})
DEFAULT_SUPPORTED_EXECUTORS = frozenset({
    "subactor-coding-agent",
    "semcod-planfile",
    "heyasa-coding-executor",
    "wellman-coding-agent",
})
DEFAULT_SUPPORTED_CAPABILITIES: dict[str, frozenset[str]] = dict.fromkeys(
    DEFAULT_SUPPORTED_EXECUTORS, DEFAULT_SUPPORTED_OPERATIONS
)

_AUTONOMOUS_EXECUTOR_KINDS = frozenset({"autonomous_coding", "coding", "coding_agent"})
_AUTONOMOUS_LABELS = frozenset({
    "route:autonomous-coding",
    "autonomous-coding",
    "intake:autonomous-coding",
})
_TERMINAL_STATUSES = frozenset({"done", "canceled", "cancelled", "failed"})

DECISION_ADMITTED = "admitted"
DECISION_NEEDS_INPUT = "needs_input"
DECISION_REJECTED = "rejected"

MISSING_TICKET_ID = "MISSING_TICKET_ID"
INVALID_TICKET_ID = "INVALID_TICKET_ID"
INVALID_REVISION = "INVALID_REVISION"
MISSING_REPOSITORY = "MISSING_REPOSITORY"
INVALID_REPOSITORY = "INVALID_REPOSITORY"
MISSING_ROUTE = "MISSING_ROUTE"
INVALID_ROUTE_TYPE = "INVALID_ROUTE_TYPE"
MISSING_ROUTE_EXECUTOR = "MISSING_ROUTE_EXECUTOR"
UNSUPPORTED_EXECUTOR = "UNSUPPORTED_EXECUTOR"
MISSING_ROUTE_OPERATION = "MISSING_ROUTE_OPERATION"
INVALID_ROUTE_OPERATION = "INVALID_ROUTE_OPERATION"
UNSUPPORTED_OPERATION = "UNSUPPORTED_OPERATION"
SYNTHETIC_PAYLOAD_UNBOUND = "SYNTHETIC_PAYLOAD_UNBOUND"
MISSING_GOAL = "MISSING_GOAL"
MISSING_SCOPE = "MISSING_SCOPE"
UNBOUNDED_SCOPE = "UNBOUNDED_SCOPE"
ESCAPING_SCOPE = "ESCAPING_SCOPE"
MISSING_SUCCESS_CRITERIA = "MISSING_SUCCESS_CRITERIA"
INVALID_SUCCESS_CRITERIA = "INVALID_SUCCESS_CRITERIA"
INVALID_DOCUMENT_STRUCTURE = "INVALID_DOCUMENT_STRUCTURE"
UNKNOWN_SCHEMA = "UNKNOWN_SCHEMA"

_REJECTION_REASONS = frozenset({
    INVALID_DOCUMENT_STRUCTURE,
    UNKNOWN_SCHEMA,
    INVALID_TICKET_ID,
    INVALID_REVISION,
    INVALID_REPOSITORY,
    INVALID_ROUTE_TYPE,
    UNSUPPORTED_EXECUTOR,
    INVALID_ROUTE_OPERATION,
    UNSUPPORTED_OPERATION,
    SYNTHETIC_PAYLOAD_UNBOUND,
    UNBOUNDED_SCOPE,
    ESCAPING_SCOPE,
    INVALID_SUCCESS_CRITERIA,
})

FIELD_OWNERSHIP: dict[str, str] = {
    "ticketId": "wellmanifest/ticket-lifecycle",
    "revision": "wellmanifest/ticket-lifecycle",
    "repository": "wellmanifest/new-project",
    "route": "wellmanifest/autonomy",
    "route.executor": "wellmanifest/autonomy",
    "route.operation": "wellmanifest/autonomy",
    "goal": "wellmanifest/goal",
    "scope": "wellmanifest/new-project",
    "successCriteria": "wellmanifest/new-project",
}


@dataclass(frozen=True)
class AutonomousIntakeDecision:
    """Side-effect-free admission evaluation matching wellmanifest/autonomy."""

    admitted: bool
    ticket_id: str | None
    revision: int
    decision: str
    reasons: tuple[str, ...]
    missing_fields: tuple[str, ...]
    field_owners: dict[str, str]
    route: dict[str, Any] | None
    fingerprint: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "admitted": self.admitted,
            "ticketId": self.ticket_id,
            "revision": self.revision,
            "decision": self.decision,
            "reasons": list(self.reasons),
            "missingFields": list(self.missing_fields),
            "fieldOwners": dict(self.field_owners),
            "route": self.route,
            "fingerprint": self.fingerprint,
        }


class StrictIntakeJsonError(ValueError):
    """Raised when intake JSON is ambiguous or not standard JSON."""


class AutonomousAdmissionError(ValueError):
    """Raised when a ticket that is not admitted would enter execution."""


def _reject_json_constant(token: str) -> Any:
    raise StrictIntakeJsonError(f"non-standard JSON constant {token!r} is forbidden")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise StrictIntakeJsonError(f"duplicate JSON object key {key!r}")
        result[key] = value
    return result


def _document_defect(document: Any) -> str | None:
    """Name the first value that standard JSON of bounded depth cannot carry."""
    stack: list[tuple[Any, int]] = [(document, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > MAX_INTAKE_JSON_DEPTH:
            return f"JSON nesting depth exceeds {MAX_INTAKE_JSON_DEPTH}"
        if isinstance(current, float) and not math.isfinite(current):
            return "non-finite JSON number is forbidden"
        if isinstance(current, Mapping):
            stack.extend((value, depth + 1) for value in current.values())
        elif isinstance(current, (list, tuple)):
            stack.extend((value, depth + 1) for value in current)
    return None


def strict_intake_json_loads(raw: str | bytes) -> Any:
    """Parse intake JSON with the strictness of the canonical Autonomy loader."""
    try:
        parsed = json.loads(
            raw,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except StrictIntakeJsonError:
        raise
    except (ValueError, RecursionError) as exc:
        raise StrictIntakeJsonError(str(exc)) from exc
    defect = _document_defect(parsed)
    if defect is not None:
        raise StrictIntakeJsonError(defect)
    return parsed


def _compute_fingerprint(data: Any) -> str:
    try:
        normalized = json.dumps(data, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        normalized = repr(data)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _content_fingerprint(document: Any) -> str:
    if isinstance(document, Mapping):
        stripped = {k: v for k, v in document.items() if k != "revision"}
        return _compute_fingerprint(stripped)
    return _compute_fingerprint(document)


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _resolve_capabilities(
    supported_executors: frozenset[str] | set[str] | None,
    supported_capabilities: Mapping[str, Iterable[str]] | None,
) -> dict[str, frozenset[str]]:
    if supported_capabilities is not None:
        return {k: frozenset(v) for k, v in supported_capabilities.items()}
    if supported_executors is not None:
        return dict.fromkeys(supported_executors, DEFAULT_SUPPORTED_OPERATIONS)
    return dict(DEFAULT_SUPPORTED_CAPABILITIES)


def _classify_scope_path(entry: Any) -> str | None:
    if not isinstance(entry, str):
        return UNBOUNDED_SCOPE
    raw = entry.strip()
    if not raw:
        return UNBOUNDED_SCOPE
    if "\x00" in raw or raw.startswith(("/", "\\", "~")):
        return ESCAPING_SCOPE
    if len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha():
        return ESCAPING_SCOPE
    if any(seg == ".." for seg in re.split(r"[/\\]+", raw) if seg != ""):
        return ESCAPING_SCOPE
    norm = raw.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.rstrip("/")
    if norm in {"", ".", "*", "**", "**/*"} or norm.startswith("**/"):
        return UNBOUNDED_SCOPE
    return None


def _validate_path_list(
    paths: Any,
    reasons: list[str],
    missing_fields: list[str],
    *,
    allow_empty: bool = False,
) -> None:
    if not isinstance(paths, list):
        reasons.append(UNBOUNDED_SCOPE)
        missing_fields.append("scope")
        return
    if not paths:
        if not allow_empty:
            reasons.append(MISSING_SCOPE)
            missing_fields.append("scope")
        return
    saw_issue = False
    for entry in paths:
        issue = _classify_scope_path(entry)
        if issue is not None:
            reasons.append(issue)
            saw_issue = True
    if saw_issue:
        missing_fields.append("scope")


def _is_valid_criterion(item: Any) -> bool:
    if isinstance(item, str):
        return bool(item.strip())
    if isinstance(item, dict):
        cid = item.get("id")
        desc = item.get("description")
        return (
            isinstance(cid, str) and bool(cid.strip())
            and isinstance(desc, str) and bool(desc.strip())
        )
    return False


def _add_unique(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def is_autonomous_coding_ticket(ticket_or_mapping: Any) -> bool:
    """Return True only when a ticket explicitly targets autonomous coding."""
    inputs = _field(ticket_or_mapping, "inputs")
    if inputs is not None and _field(inputs, "autonomous_intake") is not None:
        return True
    executor = _field(ticket_or_mapping, "executor")
    if executor is not None:
        kind = str(_field(executor, "kind", "") or "").strip().lower()
        if kind in _AUTONOMOUS_EXECUTOR_KINDS:
            return True
        mode = str(_field(executor, "mode", "") or "").strip().lower()
        handler = str(_field(executor, "handler", "") or "").strip().lower()
        if mode == "automatic" and handler and (
            handler in DEFAULT_SUPPORTED_EXECUTORS
            or "coding-agent" in handler
            or "coding-executor" in handler
        ):
            return True
    labels = _field(ticket_or_mapping, "labels") or []
    return any(str(lbl or "").strip().lower() in _AUTONOMOUS_LABELS for lbl in labels)


def _explicit_repository(ticket_or_mapping: Any) -> str | None:
    source = _field(ticket_or_mapping, "source")
    context = _field(source, "context") if source is not None else None
    if isinstance(context, Mapping):
        repo = context.get("repository")
        if isinstance(repo, str) and repo.strip():
            return repo.strip()
    for raw_label in _field(ticket_or_mapping, "labels") or []:
        label = str(raw_label or "").strip()
        if label.lower().startswith("repo:") and label[5:].strip():
            return label[5:].strip()
    return None


def build_intake_document(
    ticket_or_mapping: Any,
    *,
    revision_override: int | None = None,
) -> Any:
    """Build the canonical intake document from explicit ticket fields only."""
    inputs = _field(ticket_or_mapping, "inputs")
    raw_intake = _field(inputs, "autonomous_intake") if inputs is not None else None
    if raw_intake is not None and not isinstance(raw_intake, Mapping):
        return raw_intake

    doc: dict[str, Any] = dict(raw_intake) if isinstance(raw_intake, Mapping) else {}
    doc.setdefault("schema", CANONICAL_INTAKE_SCHEMA)
    if "ticketId" not in doc and "ticket_id" not in doc and "ticket" not in doc:
        tid = _field(ticket_or_mapping, "id")
        if tid is not None:
            doc["ticketId"] = tid
    if "revision" not in doc:
        doc["revision"] = revision_override if revision_override is not None else 1

    if "repository" not in doc:
        repo = _explicit_repository(ticket_or_mapping)
        if repo is not None:
            doc["repository"] = repo
    if "route" not in doc:
        executor = _field(ticket_or_mapping, "executor")
        handler = str(_field(executor, "handler", "") or "").strip() if executor is not None else ""
        if handler:
            # Never synthesize route.operation; unbound routes fail closed.
            doc["route"] = {"executor": handler}
    if "goal" not in doc:
        desc = str(_field(ticket_or_mapping, "description", "") or "").strip()
        name = str(_field(ticket_or_mapping, "name", "") or "").strip()
        goal = desc or name
        if goal:
            doc["goal"] = goal
    if "scope" not in doc and "allowedPaths" not in doc:
        files = _field(ticket_or_mapping, "files")
        if isinstance(files, list) and files:
            doc["scope"] = list(files)
    if "successCriteria" not in doc and "acceptanceCriteria" not in doc:
        criteria = _field(ticket_or_mapping, "acceptance_criteria")
        if isinstance(criteria, list) and criteria:
            doc["successCriteria"] = list(criteria)
    return doc


def admit_intake_document(
    document: Any,
    *,
    supported_executors: frozenset[str] | set[str] | None = None,
    supported_capabilities: Mapping[str, Iterable[str]] | None = None,
) -> AutonomousIntakeDecision:
    """Evaluate an autonomous coding ticket intake document without side effects."""
    fingerprint = _compute_fingerprint(document)
    capabilities = _resolve_capabilities(supported_executors, supported_capabilities)

    if not isinstance(document, dict) or _document_defect(document) is not None:
        return AutonomousIntakeDecision(
            admitted=False,
            ticket_id=None,
            revision=1,
            decision=DECISION_REJECTED,
            reasons=(INVALID_DOCUMENT_STRUCTURE,),
            missing_fields=("document",),
            field_owners={"document": "wellmanifest/autonomy"},
            route=None,
            fingerprint=fingerprint,
        )

    reasons: list[str] = []
    missing_fields: list[str] = []

    schema = document.get("schema")
    if schema is not None and schema not in INTAKE_SCHEMAS:
        reasons.append(UNKNOWN_SCHEMA)

    raw_tid = document.get("ticketId") or document.get("ticket_id") or document.get("ticket")
    ticket_id: str | None = None
    if raw_tid is None or (isinstance(raw_tid, str) and not raw_tid.strip()):
        reasons.append(MISSING_TICKET_ID)
        missing_fields.append("ticketId")
    elif not isinstance(raw_tid, str) or not TICKET_ID_RE.fullmatch(raw_tid.strip()):
        reasons.append(INVALID_TICKET_ID)
    else:
        ticket_id = raw_tid.strip()

    if "revision" not in document:
        revision = 1
    else:
        raw_revision = document.get("revision")
        if type(raw_revision) is int and raw_revision >= 1:
            revision = raw_revision
        else:
            revision = 1
            reasons.append(INVALID_REVISION)

    raw_repo = document.get("repository")
    if raw_repo is None or (isinstance(raw_repo, str) and not raw_repo.strip()):
        reasons.append(MISSING_REPOSITORY)
        missing_fields.append("repository")
    elif not isinstance(raw_repo, str) or not REPOSITORY_RE.fullmatch(raw_repo.strip()):
        reasons.append(INVALID_REPOSITORY)
        missing_fields.append("repository")

    raw_route = document.get("route")
    route_obj: dict[str, Any] | None = None
    if raw_route is None:
        reasons.append(MISSING_ROUTE)
        missing_fields.append("route")
    elif isinstance(raw_route, str):
        reasons.append(INVALID_ROUTE_TYPE)
        if "://" in raw_route or "/" in raw_route or ":" in raw_route:
            reasons.append(SYNTHETIC_PAYLOAD_UNBOUND)
        missing_fields.append("route")
    elif not isinstance(raw_route, dict):
        reasons.append(INVALID_ROUTE_TYPE)
        missing_fields.append("route")
    else:
        route_obj = dict(raw_route)
        if "parameters" in raw_route and not isinstance(raw_route["parameters"], dict):
            reasons.append(INVALID_ROUTE_TYPE)
        executor = raw_route.get("executor")
        exec_name: str | None = None
        if executor is None or (isinstance(executor, str) and not executor.strip()):
            reasons.append(MISSING_ROUTE_EXECUTOR)
            missing_fields.append("route.executor")
        elif not isinstance(executor, str) or executor.strip() not in capabilities:
            reasons.append(UNSUPPORTED_EXECUTOR)
            missing_fields.append("route.executor")
        else:
            exec_name = executor.strip()

        operation = raw_route.get("operation")
        if operation is None:
            reasons.append(MISSING_ROUTE_OPERATION)
            reasons.append(SYNTHETIC_PAYLOAD_UNBOUND)
            missing_fields.append("route.operation")
        elif not isinstance(operation, str) or not operation.strip():
            reasons.append(INVALID_ROUTE_OPERATION)
            missing_fields.append("route.operation")
        elif exec_name is not None and operation.strip() not in capabilities[exec_name]:
            reasons.append(UNSUPPORTED_OPERATION)
            missing_fields.append("route.operation")

    raw_goal = document.get("goal")
    if isinstance(raw_goal, str):
        if not raw_goal.strip():
            reasons.append(MISSING_GOAL)
            missing_fields.append("goal")
    elif isinstance(raw_goal, dict):
        title = raw_goal.get("title") or raw_goal.get("intent") or raw_goal.get("description")
        if not isinstance(title, str) or not title.strip():
            reasons.append(MISSING_GOAL)
            missing_fields.append("goal")
    else:
        reasons.append(MISSING_GOAL)
        missing_fields.append("goal")

    raw_scope = document.get("scope") if "scope" in document else document.get("allowedPaths")
    if raw_scope is None:
        reasons.append(MISSING_SCOPE)
        missing_fields.append("scope")
    elif isinstance(raw_scope, list):
        _validate_path_list(raw_scope, reasons, missing_fields)
    elif isinstance(raw_scope, dict):
        allowed = (
            raw_scope.get("allowedPaths")
            if "allowedPaths" in raw_scope
            else raw_scope.get("paths")
        )
        _validate_path_list(allowed, reasons, missing_fields)
        if "forbiddenPaths" in raw_scope:
            _validate_path_list(
                raw_scope["forbiddenPaths"], reasons, missing_fields, allow_empty=True
            )
    else:
        reasons.append(MISSING_SCOPE)
        missing_fields.append("scope")

    raw_criteria = (
        document.get("successCriteria")
        if "successCriteria" in document
        else document.get("acceptanceCriteria")
    )
    if not isinstance(raw_criteria, list) or not raw_criteria:
        reasons.append(MISSING_SUCCESS_CRITERIA)
        missing_fields.append("successCriteria")
    elif not all(_is_valid_criterion(item) for item in raw_criteria):
        reasons.append(INVALID_SUCCESS_CRITERIA)
        missing_fields.append("successCriteria")

    sorted_reasons = tuple(sorted(set(reasons)))
    unique_missing: list[str] = []
    for field_name in missing_fields:
        _add_unique(unique_missing, field_name)
    sorted_missing = tuple(sorted(unique_missing))

    if not sorted_reasons:
        admitted, decision = True, DECISION_ADMITTED
    elif any(reason in _REJECTION_REASONS for reason in sorted_reasons):
        admitted, decision = False, DECISION_REJECTED
    else:
        admitted, decision = False, DECISION_NEEDS_INPUT

    return AutonomousIntakeDecision(
        admitted=admitted,
        ticket_id=ticket_id,
        revision=revision,
        decision=decision,
        reasons=sorted_reasons,
        missing_fields=sorted_missing,
        field_owners=dict(FIELD_OWNERSHIP),
        route=route_obj,
        fingerprint=fingerprint,
    )


def format_responsibility_notice(decision: AutonomousIntakeDecision) -> str:
    """Format a concise structured notice for a non-admitted autonomous ticket."""
    owners = sorted({
        decision.field_owners.get(field_name, "wellmanifest/autonomy")
        for field_name in decision.missing_fields
    }) or ["wellmanifest/autonomy"]
    reasons_text = ",".join(decision.reasons) if decision.reasons else "none"
    missing_text = ",".join(decision.missing_fields) if decision.missing_fields else "none"
    return (
        f"[autonomous-intake:{decision.decision}] "
        f"ticket={decision.ticket_id or 'unknown'} rev={decision.revision} "
        f"reasons={reasons_text} missing={missing_text} "
        f"owners={','.join(owners)} fp={decision.fingerprint[:12]}"
    )


def _admission_record(
    decision: AutonomousIntakeDecision,
    *,
    content_fp: str,
    admission_count: int,
    admitted_revision: int | None,
    admitted_fingerprint: str | None,
    admitted_content_fingerprint: str | None,
    notice_count: int,
    notice_revision: int | None,
    notice_fingerprint: str | None,
) -> dict[str, Any]:
    return {
        "schema": ADMISSION_RECORD_SCHEMA,
        "contract_revision": AUTONOMY_CONTRACT_REVISION,
        "admitted": decision.admitted,
        "decision": decision.decision,
        "revision": decision.revision,
        "reasons": list(decision.reasons),
        "missing_fields": list(decision.missing_fields),
        "field_owners": dict(decision.field_owners),
        "fingerprint": decision.fingerprint,
        "content_fingerprint": content_fp,
        "admission_count": admission_count,
        "admitted_revision": admitted_revision,
        "admitted_fingerprint": admitted_fingerprint,
        "admitted_content_fingerprint": admitted_content_fingerprint,
        "notice_count": notice_count,
        "notice_revision": notice_revision,
        "notice_fingerprint": notice_fingerprint,
        "grants_dispatch_authority": False,
    }


def _normalized_status(value: Any) -> str:
    raw = value.value if hasattr(value, "value") else str(value or "")
    return raw.strip().lower()


def _hold_state(decision: AutonomousIntakeDecision) -> str:
    return "waiting_input" if decision.decision == DECISION_NEEDS_INPUT else "blocked"


def apply_autonomous_intake_on_create(ticket: Any) -> Any:
    """Validate an autonomous coding ticket at creation without synthesizing authority."""
    if not is_autonomous_coding_ticket(ticket):
        return ticket
    from planfile.core.models.ticket import TicketExecution, TicketOutputs

    doc = build_intake_document(ticket)
    content_fp = _content_fingerprint(doc)
    decision = admit_intake_document(doc)

    outputs_data = ticket.outputs.model_dump(mode="python") if ticket.outputs is not None else {}
    notes = list(outputs_data.get("notes") or [])
    exec_data = ticket.execution.model_dump(mode="python") if ticket.execution is not None else {}

    if decision.admitted:
        record = _admission_record(
            decision,
            content_fp=content_fp,
            admission_count=1,
            admitted_revision=decision.revision,
            admitted_fingerprint=decision.fingerprint,
            admitted_content_fingerprint=content_fp,
            notice_count=0,
            notice_revision=None,
            notice_fingerprint=None,
        )
    else:
        record = _admission_record(
            decision,
            content_fp=content_fp,
            admission_count=0,
            admitted_revision=None,
            admitted_fingerprint=None,
            admitted_content_fingerprint=None,
            notice_count=1,
            notice_revision=decision.revision,
            notice_fingerprint=decision.fingerprint,
        )
        notes.append(format_responsibility_notice(decision))
        if _normalized_status(ticket.status) not in _TERMINAL_STATUSES:
            exec_data["state"] = _hold_state(decision)

    outputs_data["notes"] = notes
    outputs_data["autonomous_admission"] = record
    ticket.outputs = TicketOutputs(**outputs_data)
    if exec_data:
        ticket.execution = TicketExecution(**exec_data)
    return ticket


def _explicit_revision(doc: Any) -> int | None:
    if isinstance(doc, Mapping) and "revision" in doc:
        val = doc.get("revision")
        if type(val) is int and val >= 1:
            return val
    return None


def reconcile_autonomous_intake_update(
    previous_data: dict[str, Any],
    candidate_data: dict[str, Any],
    serialized_updates: dict[str, Any],
) -> bool:
    """Re-evaluate autonomous intake on ticket update with idempotent revisions.

    Returns True when ``candidate_data`` / ``serialized_updates`` were mutated.
    """
    if not is_autonomous_coding_ticket(previous_data) and not is_autonomous_coding_ticket(
        candidate_data
    ):
        return False

    prev_outputs = previous_data.get("outputs") if isinstance(previous_data.get("outputs"), Mapping) else {}
    prev_record = prev_outputs.get("autonomous_admission") if isinstance(prev_outputs.get("autonomous_admission"), Mapping) else None
    prev_rev = int(prev_record["revision"]) if prev_record and type(prev_record.get("revision")) is int else 0
    prev_content_fp = prev_record.get("content_fingerprint") if prev_record else None
    prev_reasons = tuple(prev_record.get("reasons") or ()) if prev_record else None
    prev_admitted = prev_record.get("admitted") if prev_record else None

    inputs = candidate_data.get("inputs") if isinstance(candidate_data.get("inputs"), Mapping) else {}
    raw_intake = inputs.get("autonomous_intake")
    explicit_rev = _explicit_revision(raw_intake)

    probe_doc = build_intake_document(candidate_data, revision_override=max(prev_rev, 1))
    content_fp = _content_fingerprint(probe_doc)
    probe_decision = admit_intake_document(probe_doc)

    unchanged_invalid = (
        prev_record is not None
        and prev_admitted is False
        and not probe_decision.admitted
        and prev_content_fp == content_fp
        and prev_reasons == probe_decision.reasons
    )
    unchanged_valid = (
        prev_record is not None
        and prev_admitted is True
        and probe_decision.admitted
        and prev_record.get("admitted_content_fingerprint") == content_fp
    )

    is_terminal = _normalized_status(candidate_data.get("status")) in _TERMINAL_STATUSES
    mutated = False

    if unchanged_invalid or unchanged_valid:
        if not probe_decision.admitted and not is_terminal:
            desired_state = _hold_state(probe_decision)
            exec_data = dict(candidate_data.get("execution") or {})
            if exec_data.get("state") != desired_state:
                exec_data["state"] = desired_state
                candidate_data["execution"] = exec_data
                serialized_updates["execution"] = exec_data
                mutated = True
        return mutated

    next_rev = explicit_rev if (explicit_rev is not None and explicit_rev > prev_rev) else prev_rev + 1
    if isinstance(raw_intake, Mapping) and "revision" in raw_intake:
        eval_doc = build_intake_document(candidate_data, revision_override=next_rev)
    else:
        eval_doc = dict(probe_doc) if isinstance(probe_doc, Mapping) else probe_doc
        if isinstance(eval_doc, dict):
            eval_doc["revision"] = next_rev
    decision = admit_intake_document(eval_doc)

    outputs_data = dict(candidate_data.get("outputs") or {})
    notes = list(outputs_data.get("notes") or [])
    prev_admissions = int(prev_record.get("admission_count", 0)) if prev_record else 0
    prev_notices = int(prev_record.get("notice_count", 0)) if prev_record else 0

    if decision.admitted:
        if prev_admitted is True:
            admission_count = max(prev_admissions, 1)
            admitted_rev = int(prev_record.get("admitted_revision") or decision.revision)
            admitted_fp = prev_record.get("admitted_fingerprint") or decision.fingerprint
            admitted_content_fp = prev_record.get("admitted_content_fingerprint") or content_fp
        else:
            admission_count = prev_admissions + 1
            admitted_rev = decision.revision
            admitted_fp = decision.fingerprint
            admitted_content_fp = content_fp
        record = _admission_record(
            decision,
            content_fp=content_fp,
            admission_count=admission_count,
            admitted_revision=admitted_rev,
            admitted_fingerprint=admitted_fp,
            admitted_content_fingerprint=admitted_content_fp,
            notice_count=prev_notices,
            notice_revision=prev_record.get("notice_revision") if prev_record else None,
            notice_fingerprint=prev_record.get("notice_fingerprint") if prev_record else None,
        )
        if not is_terminal:
            exec_data = dict(candidate_data.get("execution") or {})
            if exec_data.get("state") in {"waiting_input", "blocked"}:
                exec_data["state"] = "pending"
                candidate_data["execution"] = exec_data
                serialized_updates["execution"] = exec_data
    else:
        record = _admission_record(
            decision,
            content_fp=content_fp,
            admission_count=prev_admissions,
            admitted_revision=prev_record.get("admitted_revision") if prev_record else None,
            admitted_fingerprint=prev_record.get("admitted_fingerprint") if prev_record else None,
            admitted_content_fingerprint=(
                prev_record.get("admitted_content_fingerprint") if prev_record else None
            ),
            notice_count=prev_notices + 1,
            notice_revision=decision.revision,
            notice_fingerprint=decision.fingerprint,
        )
        notes.append(format_responsibility_notice(decision))
        if not is_terminal:
            exec_data = dict(candidate_data.get("execution") or {})
            exec_data["state"] = _hold_state(decision)
            candidate_data["execution"] = exec_data
            serialized_updates["execution"] = exec_data

    outputs_data["notes"] = notes
    outputs_data["autonomous_admission"] = record
    candidate_data["outputs"] = outputs_data
    serialized_updates["outputs"] = outputs_data
    return True


def is_same_unadmitted_intake(existing_ticket: Any, incoming_kwargs: Mapping[str, Any]) -> bool:
    """Return True when an incoming dedupe replay matches an existing un-admitted ticket."""
    outputs = _field(existing_ticket, "outputs")
    record = _field(outputs, "autonomous_admission") if outputs is not None else None
    if not isinstance(record, Mapping) or record.get("admitted") is not False:
        return False
    probe = dict(incoming_kwargs)
    probe.setdefault("id", _field(existing_ticket, "id"))
    if not is_autonomous_coding_ticket(probe):
        return False
    return _content_fingerprint(build_intake_document(probe)) == record.get("content_fingerprint")


def autonomous_intake_skip_reason(ticket_or_mapping: Any) -> tuple[str, str]:
    """Fail-closed dispatch gate for tickets targeting autonomous coding."""
    if not is_autonomous_coding_ticket(ticket_or_mapping):
        return "", ""
    decision = admit_intake_document(build_intake_document(ticket_or_mapping))
    if decision.admitted:
        return "", ""
    reasons = ",".join(decision.reasons) or "unknown"
    return (
        f"autonomous_intake:{decision.decision}:{reasons}",
        "autonomous_intake_blocked",
    )


def ensure_autonomous_admission(ticket_or_mapping: Any) -> None:
    """Refuse execution of an autonomous coding ticket that is not admitted."""
    reason, _ = autonomous_intake_skip_reason(ticket_or_mapping)
    if reason:
        raise AutonomousAdmissionError(reason)


def requests_execution(previous: Mapping[str, Any], updates: Mapping[str, Any]) -> bool:
    """Return True when an update moves a ticket into execution or leases it anew."""
    if (
        _normalized_status(updates.get("status")) == "in_progress"
        and _normalized_status(previous.get("status")) != "in_progress"
    ):
        return True
    execution = updates.get("execution")
    if not isinstance(execution, Mapping):
        return False
    before = previous.get("execution")
    before = before if isinstance(before, Mapping) else {}
    if (
        _normalized_status(execution.get("state")) == "running"
        and _normalized_status(before.get("state")) != "running"
    ):
        return True
    lease = execution.get("lease_expires_at")
    return bool(lease) and lease != before.get("lease_expires_at")


def validate_via_canonical_autonomy_cli(
    document: Any,
    *,
    autonomy_root: Path | None = None,
) -> dict[str, Any] | None:
    """Run ``wellmanifest/autonomy``'s canonical ``intake --format json`` when available."""
    configured = os.environ.get("PLANFILE_AUTONOMY_CHECK_ROOT", "").strip()
    candidates: list[Path] = []
    if autonomy_root is not None:
        candidates.append(Path(autonomy_root))
    elif configured:
        candidates.append(Path(configured))
    else:
        here = Path(__file__).resolve()
        for parent in here.parents:
            candidate = parent / "wellmanifest" / "autonomy"
            if (candidate / "src" / "autonomy_check.py").is_file():
                candidates.append(candidate)
                break
    checker = next(
        (root / "src" / "autonomy_check.py" for root in candidates if (root / "src" / "autonomy_check.py").is_file()),
        None,
    )
    if checker is None:
        return None
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", encoding="utf-8", delete=False) as fh:
        tmp_path = Path(fh.name)
        json.dump(document, fh, sort_keys=True)
    try:
        completed = subprocess.run(
            [sys.executable, str(checker), "intake", str(tmp_path), "--format", "json"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if not completed.stdout.strip():
            return None
        return json.loads(completed.stdout.splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    finally:
        tmp_path.unlink(missing_ok=True)


__all__ = [
    "ADMISSION_RECORD_SCHEMA",
    "AUTONOMY_CONTRACT_REVISION",
    "CANONICAL_INTAKE_SCHEMA",
    "COMPAT_INTAKE_SCHEMA",
    "DECISION_ADMITTED",
    "DECISION_NEEDS_INPUT",
    "DECISION_REJECTED",
    "DEFAULT_SUPPORTED_CAPABILITIES",
    "DEFAULT_SUPPORTED_EXECUTORS",
    "DEFAULT_SUPPORTED_OPERATIONS",
    "FIELD_OWNERSHIP",
    "INTAKE_SCHEMAS",
    "AutonomousAdmissionError",
    "AutonomousIntakeDecision",
    "StrictIntakeJsonError",
    "admit_intake_document",
    "apply_autonomous_intake_on_create",
    "autonomous_intake_skip_reason",
    "build_intake_document",
    "ensure_autonomous_admission",
    "format_responsibility_notice",
    "is_autonomous_coding_ticket",
    "is_same_unadmitted_intake",
    "reconcile_autonomous_intake_update",
    "requests_execution",
    "strict_intake_json_loads",
    "validate_via_canonical_autonomy_cli",
]
