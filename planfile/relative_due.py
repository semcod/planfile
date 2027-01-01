"""Optional ticket due time relative to a confirmed event.

A rule such as "48 hours after this pull request is merged" has no date until the
event is confirmed with its time and a reference to the evidence. ``uritime-urt``
validates the rule and computes the date; Planfile never estimates one.

Rules and confirmations are appended to the ticket evidence journal. They do not
change the ticket status, priority, queue or dispatch authority.
"""

from __future__ import annotations

import hashlib
import importlib
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from planfile import Planfile
    from planfile.core.models import Ticket

RELATIVE_DUE_SCHEMA = "planfile.relative-due/v1"
RULE_COLLECTION = "relative_due_rules"
EVENT_COLLECTION = "relative_due_events"


class RelativeDueError(ValueError):
    """A relative due request that cannot be fulfilled; nothing was recorded."""


def _urt() -> Any:
    try:
        return importlib.import_module("uritime_urt")
    except ImportError as exc:
        raise RelativeDueError(
            "uritime-urt is not installed; install the wheel from https://github.com/uritime/urt"
        ) from exc


def _time() -> Any:
    return importlib.import_module("uritime_urt.timeutil")


def _ticket(pf: Planfile, ticket_id: str) -> Ticket:
    ticket: Ticket | None = pf.get_ticket(ticket_id)
    if ticket is None:
        raise RelativeDueError(f"ticket not found: {ticket_id}")
    return ticket


def _records(ticket: Ticket, collection: str) -> list[dict[str, Any]]:
    result = ticket.outputs.result if ticket.outputs else None
    values = result.get(collection) if isinstance(result, dict) else None
    return [item for item in values if isinstance(item, dict)] if isinstance(values, list) else []


def _rule(ticket: Ticket) -> dict[str, Any] | None:
    return max(_records(ticket, RULE_COLLECTION), key=lambda item: item["revision"], default=None)


def set_rule(pf: Planfile, ticket_id: str, *, after: str, offset: str, actor: str) -> dict[str, Any]:
    """Record "``offset`` after the event ``after``"; a later rule replaces an earlier one."""
    urt = _urt()
    try:
        document = urt.normalize({"urt": "1", "kind": "relative", "anchor": after, "offset": offset})
    except urt.URTError as exc:
        raise RelativeDueError(str(exc)) from exc
    current = _rule(_ticket(pf, ticket_id))
    if current is None or current["document"] != document:
        revision = current["revision"] + 1 if current else 1
        _append(
            pf,
            ticket_id,
            key=f"relative-due-rule:{revision}",
            collection=RULE_COLLECTION,
            evidence={"revision": revision, "document": document},
            conflict="another rule was recorded at the same time; read the ticket and try again",
            actor=actor,
        )
    return evaluate(pf, ticket_id)


def confirm_event(
    pf: Planfile, ticket_id: str, *, at: str, reference: str, actor: str, now: datetime | None = None
) -> dict[str, Any]:
    """Record when the awaited event happened. The time of an event cannot change later."""
    urt = _urt()
    rule = _rule(_ticket(pf, ticket_id))
    if rule is None:
        raise RelativeDueError("the ticket has no relative due rule")
    if not reference.strip():
        raise RelativeDueError("a confirmed event needs a reference to its evidence")
    try:
        instant = _time().parse_instant(at)
    except urt.URTError as exc:
        raise RelativeDueError(str(exc)) from exc
    if instant > (now or datetime.now(timezone.utc)):
        raise RelativeDueError("an event in the future is not confirmed")
    anchor = rule["document"]["anchor"]
    _append(
        pf,
        ticket_id,
        key=f"relative-due-event:{hashlib.sha256(anchor.encode()).hexdigest()}",
        collection=EVENT_COLLECTION,
        evidence={"anchor": anchor, "at": _time().format_instant(instant), "reference": reference.strip()},
        conflict="this event is already confirmed with another time or reference",
        actor=actor,
    )
    return evaluate(pf, ticket_id, now=now)


def _append(
    pf: Planfile, ticket_id: str, *, key: str, collection: str, evidence: dict[str, Any], conflict: str, actor: str
) -> None:
    try:
        pf.append_ticket_evidence(
            ticket_id, idempotency_key=key, collection=collection, evidence=evidence, reason=collection, actor=actor
        )
    except ValueError as exc:
        raise RelativeDueError(conflict if str(exc) == "evidence_idempotency_conflict" else str(exc)) from exc


def evaluate(pf: Planfile, ticket_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Read the due time. ``state`` is ``none``, ``waiting``, ``scheduled`` or ``due``."""
    ticket = _ticket(pf, ticket_id)
    rule = _rule(ticket)
    report: dict[str, Any] = {"schema": RELATIVE_DUE_SCHEMA, "ticket_id": ticket_id, "state": "none", "due_at": None}
    if rule is None:
        return report
    document = rule["document"]
    report.update(state="waiting", after=document["anchor"], offset=document["offset"], event=None)
    event = next((item for item in _records(ticket, EVENT_COLLECTION) if item["anchor"] == document["anchor"]), None)
    if event is None:
        return report
    urt = _urt()
    try:
        occurrences = urt.expand(
            document,
            after=datetime.min.replace(tzinfo=timezone.utc),
            before=datetime.max.replace(tzinfo=timezone.utc),
            anchors={document["anchor"]: event["at"]},
        )
    except urt.URTError as exc:
        raise RelativeDueError(str(exc)) from exc
    due_at = occurrences[0].due
    report.update(
        state="due" if due_at <= (now or datetime.now(timezone.utc)) else "scheduled",
        due_at=_time().format_instant(due_at),
        event={"at": event["at"], "reference": event["reference"]},
    )
    return report
