"""Admission rules copied from ``wellmanifest/autonomy``.

Source: ``src/autonomous_ticket_intake_rules.py`` at ``AUTONOMY_CONTRACT_REVISION``
(see ``planfile.autonomous_intake``). Autonomy owns these rules: do not edit them
here. Copy the file again when the pinned revision changes. The only difference is
the timestamp pattern, which Autonomy imports from ``autonomy_constants``.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

RFC3339_OFFSET_RE = re.compile(r"^(?:.*)[Tt](?:.+)(?:[Zz]|[+-][0-9]{2}:[0-9]{2})$")

MISSING_SCHEMA = "MISSING_SCHEMA"
UNKNOWN_FIELD = "UNKNOWN_FIELD"
INVALID_GOAL = "INVALID_GOAL"
INVALID_SCOPE = "INVALID_SCOPE"
INVALID_METADATA = "INVALID_METADATA"
INVALID_MISSING_INPUTS = "INVALID_MISSING_INPUTS"
MISSING_CONSENT = "MISSING_CONSENT"
EXPIRED_CONSENT = "EXPIRED_CONSENT"
REVOKED_CONSENT = "REVOKED_CONSENT"
INVALID_CONSENT = "INVALID_CONSENT"

MISSING_TICKET_ID = "MISSING_TICKET_ID"
MISSING_REPOSITORY = "MISSING_REPOSITORY"
MISSING_ROUTE = "MISSING_ROUTE"
MISSING_ROUTE_EXECUTOR = "MISSING_ROUTE_EXECUTOR"
MISSING_ROUTE_OPERATION = "MISSING_ROUTE_OPERATION"
MISSING_GOAL = "MISSING_GOAL"
MISSING_SCOPE = "MISSING_SCOPE"
MISSING_SUCCESS_CRITERIA = "MISSING_SUCCESS_CRITERIA"
INVALID_ROUTE_TYPE = "INVALID_ROUTE_TYPE"
UNSUPPORTED_EXECUTOR = "UNSUPPORTED_EXECUTOR"
INVALID_ROUTE_OPERATION = "INVALID_ROUTE_OPERATION"
UNSUPPORTED_OPERATION = "UNSUPPORTED_OPERATION"
SYNTHETIC_PAYLOAD_UNBOUND = "SYNTHETIC_PAYLOAD_UNBOUND"
UNBOUNDED_SCOPE = "UNBOUNDED_SCOPE"
ESCAPING_SCOPE = "ESCAPING_SCOPE"
INVALID_SUCCESS_CRITERIA = "INVALID_SUCCESS_CRITERIA"

# Versioned placeholder set (matched whole-value, trimmed, case-folded only).
PLACEHOLDER_CRITERIA = frozenset({
    "tbd",
    "to be decided",
    "to be determined",
    "do ustalenia",
    "pending",
    "n/a",
    "none",
    "owner input is required",
    "owner decision is required",
    "declares no bounded acceptance; owner input is required",
})

# The generated waiting notice names the issue and sometimes repositories or paths,
# or may appear as a standalone "owner input/decision is required" phrase.
WAITING_NOTICE_RE = re.compile(
    r"(?:(?:issue '.*' |issue )?declares no bounded acceptance(?: in [^;]+)?; )?"
    r"owner (?:input|decision) is required(?: before this envelope becomes plannable work)?\.?",
    re.DOTALL,
)

MISSING_INPUT_FIELD_CODES: dict[str, str] = {
    "ticketId": MISSING_TICKET_ID,
    "repository": MISSING_REPOSITORY,
    "route": MISSING_ROUTE,
    "route.executor": MISSING_ROUTE_EXECUTOR,
    "route.operation": MISSING_ROUTE_OPERATION,
    "goal": MISSING_GOAL,
    "scope": MISSING_SCOPE,
    "successCriteria": MISSING_SUCCESS_CRITERIA,
}

ROOT_KEYS = frozenset({
    "schema",
    "ticketId",
    "revision",
    "repository",
    "route",
    "goal",
    "scope",
    "successCriteria",
    "metadata",
    "missingInputs",
    "consent",
})
ROUTE_KEYS = frozenset({"executor", "operation", "kind", "parameters"})
GOAL_KEYS = frozenset({"title", "description", "intent"})
SCOPE_KEYS = frozenset({"allowedPaths", "forbiddenPaths", "components"})
CRITERION_KEYS = frozenset({"id", "description", "command", "verification"})
MISSING_INPUT_KEYS = frozenset({"field", "code", "owner", "reason"})
CONSENT_KEYS = frozenset({"status", "grantId", "expiresAt"})
CONSENT_STATUSES = frozenset({"valid", "missing", "expired", "revoked"})


def is_placeholder_criterion(text: str) -> bool:
    """Return True only when the entire trimmed, case-folded string is a placeholder."""
    value = text.strip().casefold()
    return value in PLACEHOLDER_CRITERIA or WAITING_NOTICE_RE.fullmatch(value) is not None


def check_closed_keys(
    mapping: dict[str, Any],
    allowed_keys: frozenset[str],
    reasons: list[str],
) -> bool:
    """Record UNKNOWN_FIELD when mapping contains any key outside allowed_keys."""
    unknown = [key for key in mapping if key not in allowed_keys]
    if unknown:
        reasons.append(UNKNOWN_FIELD)
        return False
    return True


def _parse_rfc3339(value: str) -> datetime | None:
    if RFC3339_OFFSET_RE.fullmatch(value) is None:
        return None
    normalized = f"{value[:-1]}+00:00" if value.endswith(("Z", "z")) else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def classify_scope_path(entry: Any) -> str | None:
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


def validate_path_list(
    paths: Any,
    reasons: list[str],
    missing_fields: list[str],
    *,
    allow_empty: bool = False,
) -> None:
    if not isinstance(paths, list):
        reasons.append(INVALID_SCOPE)
        missing_fields.append("scope")
        return
    if not paths:
        if not allow_empty:
            reasons.append(MISSING_SCOPE)
            missing_fields.append("scope")
        return
    saw_issue = False
    for entry in paths:
        issue = classify_scope_path(entry)
        if issue is not None:
            reasons.append(issue)
            saw_issue = True
    if saw_issue:
        missing_fields.append("scope")


def validate_criteria(
    raw_criteria: Any,
    reasons: list[str],
    missing_fields: list[str],
) -> None:
    if raw_criteria is None:
        reasons.append(MISSING_SUCCESS_CRITERIA)
        missing_fields.append("successCriteria")
        return
    if not isinstance(raw_criteria, list):
        reasons.append(INVALID_SUCCESS_CRITERIA)
        missing_fields.append("successCriteria")
        return
    if not raw_criteria:
        reasons.append(MISSING_SUCCESS_CRITERIA)
        missing_fields.append("successCriteria")
        return
    saw_issue = False
    for item in raw_criteria:
        if isinstance(item, str):
            if not item.strip():
                reasons.append(INVALID_SUCCESS_CRITERIA)
                saw_issue = True
            elif is_placeholder_criterion(item):
                reasons.append(MISSING_SUCCESS_CRITERIA)
                saw_issue = True
        elif isinstance(item, dict):
            if not check_closed_keys(item, CRITERION_KEYS, reasons):
                saw_issue = True
            cid = item.get("id")
            desc = item.get("description")
            if (
                not isinstance(cid, str)
                or not cid.strip()
                or not isinstance(desc, str)
                or not desc.strip()
            ):
                reasons.append(INVALID_SUCCESS_CRITERIA)
                saw_issue = True
            elif is_placeholder_criterion(desc):
                reasons.append(MISSING_SUCCESS_CRITERIA)
                saw_issue = True
            for opt_key in ("command", "verification"):
                if opt_key in item and not isinstance(item[opt_key], str):
                    reasons.append(INVALID_SUCCESS_CRITERIA)
                    saw_issue = True
        else:
            reasons.append(INVALID_SUCCESS_CRITERIA)
            saw_issue = True
    if saw_issue:
        missing_fields.append("successCriteria")


def validate_route(
    raw_route: Any,
    capabilities: dict[str, frozenset[str]],
    reasons: list[str],
    missing_fields: list[str],
) -> dict[str, Any] | None:
    if raw_route is None:
        reasons.append(MISSING_ROUTE)
        missing_fields.append("route")
        return None
    if isinstance(raw_route, str):
        reasons.append(INVALID_ROUTE_TYPE)
        if "://" in raw_route or "/" in raw_route or ":" in raw_route:
            reasons.append(SYNTHETIC_PAYLOAD_UNBOUND)
        missing_fields.append("route")
        return None
    if not isinstance(raw_route, dict):
        reasons.append(INVALID_ROUTE_TYPE)
        missing_fields.append("route")
        return None

    route_obj = dict(raw_route)
    check_closed_keys(raw_route, ROUTE_KEYS, reasons)
    if "kind" in raw_route and not isinstance(raw_route["kind"], str):
        reasons.append(INVALID_ROUTE_TYPE)
    if "parameters" in raw_route and not isinstance(raw_route["parameters"], dict):
        reasons.append(INVALID_ROUTE_TYPE)

    executor = raw_route.get("executor")
    exec_name: str | None = None
    if executor is None or (isinstance(executor, str) and not executor.strip()):
        reasons.append(MISSING_ROUTE_EXECUTOR)
        missing_fields.append("route.executor")
    elif not isinstance(executor, str) or executor not in capabilities:
        reasons.append(UNSUPPORTED_EXECUTOR)
        missing_fields.append("route.executor")
    else:
        exec_name = executor

    operation = raw_route.get("operation")
    if operation is None:
        reasons.append(MISSING_ROUTE_OPERATION)
        reasons.append(SYNTHETIC_PAYLOAD_UNBOUND)
        missing_fields.append("route.operation")
    elif not isinstance(operation, str) or not operation.strip():
        reasons.append(INVALID_ROUTE_OPERATION)
        missing_fields.append("route.operation")
    elif exec_name is not None and operation not in capabilities[exec_name]:
        reasons.append(UNSUPPORTED_OPERATION)
        missing_fields.append("route.operation")
    return route_obj


def validate_goal_and_scope(
    document: dict[str, Any],
    reasons: list[str],
    missing_fields: list[str],
) -> None:
    raw_goal = document.get("goal")
    if raw_goal is None:
        reasons.append(MISSING_GOAL)
        missing_fields.append("goal")
    elif isinstance(raw_goal, str):
        if not raw_goal.strip():
            reasons.append(MISSING_GOAL)
            missing_fields.append("goal")
    elif isinstance(raw_goal, dict):
        check_closed_keys(raw_goal, GOAL_KEYS, reasons)
        title = raw_goal.get("title")
        if (
            "title" not in raw_goal
            or title is None
            or (isinstance(title, str) and not title.strip())
        ):
            reasons.append(MISSING_GOAL)
            missing_fields.append("goal")
        elif not isinstance(title, str):
            reasons.append(INVALID_GOAL)
            missing_fields.append("goal")
        for opt_key in ("description", "intent"):
            if opt_key in raw_goal and not isinstance(raw_goal[opt_key], str):
                reasons.append(INVALID_GOAL)
                missing_fields.append("goal")
    else:
        reasons.append(INVALID_GOAL)
        missing_fields.append("goal")

    raw_scope = document.get("scope")
    if raw_scope is None:
        reasons.append(MISSING_SCOPE)
        missing_fields.append("scope")
    elif isinstance(raw_scope, list):
        validate_path_list(raw_scope, reasons, missing_fields)
    elif isinstance(raw_scope, dict):
        check_closed_keys(raw_scope, SCOPE_KEYS, reasons)
        if "allowedPaths" not in raw_scope or raw_scope["allowedPaths"] is None:
            reasons.append(MISSING_SCOPE)
            missing_fields.append("scope")
        else:
            validate_path_list(raw_scope["allowedPaths"], reasons, missing_fields)
        if "forbiddenPaths" in raw_scope:
            validate_path_list(
                raw_scope["forbiddenPaths"], reasons, missing_fields, allow_empty=True
            )
        if "components" in raw_scope:
            comps = raw_scope["components"]
            if not isinstance(comps, list) or not all(
                isinstance(c, str) and c.strip() for c in comps
            ):
                reasons.append(INVALID_SCOPE)
                missing_fields.append("scope")
    else:
        reasons.append(INVALID_SCOPE)
        missing_fields.append("scope")


def validate_missing_inputs(
    raw: Any,
    reasons: list[str],
    missing_fields: list[str],
) -> None:
    """Validate producer-declared missingInputs and record valid declarations."""
    if not isinstance(raw, list):
        reasons.append(INVALID_MISSING_INPUTS)
        missing_fields.append("missingInputs")
        return

    saw_invalid = False
    for item in raw:
        if not isinstance(item, dict):
            saw_invalid = True
            continue
        if not check_closed_keys(item, MISSING_INPUT_KEYS, reasons):
            saw_invalid = True
        field = item.get("field")
        code = item.get("code")
        if (
            not isinstance(field, str)
            or not isinstance(code, str)
            or field not in MISSING_INPUT_FIELD_CODES
            or MISSING_INPUT_FIELD_CODES[field] != code
        ):
            saw_invalid = True
            continue
        for opt_key in ("owner", "reason"):
            if opt_key in item:
                opt_val = item[opt_key]
                if not isinstance(opt_val, str) or not opt_val.strip():
                    saw_invalid = True
        reasons.append(code)
        missing_fields.append(field)

    if saw_invalid:
        reasons.append(INVALID_MISSING_INPUTS)
        missing_fields.append("missingInputs")


def validate_consent(
    raw: Any,
    reasons: list[str],
    missing_fields: list[str],
    *,
    at: datetime | None = None,
) -> None:
    """Require a named, current consent; an absent one is missing, never assumed."""
    if raw is None:
        reasons.append(MISSING_CONSENT)
        missing_fields.append("consent")
        return
    if not isinstance(raw, dict):
        reasons.append(INVALID_CONSENT)
        missing_fields.append("consent")
        return

    check_closed_keys(raw, CONSENT_KEYS, reasons)
    status = raw.get("status")
    if not isinstance(status, str) or status not in CONSENT_STATUSES:
        reasons.append(INVALID_CONSENT)
        missing_fields.append("consent")
        return

    if "grantId" in raw:
        grant_id = raw["grantId"]
        if not isinstance(grant_id, str) or not grant_id.strip():
            reasons.append(INVALID_CONSENT)
            missing_fields.append("consent")

    expires_dt: datetime | None = None
    if "expiresAt" in raw:
        expires_raw = raw["expiresAt"]
        if not isinstance(expires_raw, str) or not expires_raw.strip():
            reasons.append(INVALID_CONSENT)
            missing_fields.append("consent")
        else:
            expires_dt = _parse_rfc3339(expires_raw)
            if expires_dt is None:
                reasons.append(INVALID_CONSENT)
                missing_fields.append("consent")

    if status == "valid" and "grantId" not in raw:
        reasons.append(MISSING_CONSENT)
        missing_fields.append("consent")
    if status == "missing":
        reasons.append(MISSING_CONSENT)
        missing_fields.append("consent")
    elif status == "expired":
        reasons.append(EXPIRED_CONSENT)
        missing_fields.append("consent")
    elif status == "revoked":
        reasons.append(REVOKED_CONSENT)
        missing_fields.append("consent")
    elif status == "valid" and expires_dt is not None and at is not None:
        if expires_dt <= at:
            reasons.append(EXPIRED_CONSENT)
            missing_fields.append("consent")
