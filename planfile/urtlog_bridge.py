"""Optional, fail-open uritime-urtlog bridge for Planfile ticket lifecycle and DAGs.

Activated strictly when ``URTLOG_STATE_DIR`` is set and ``urtlog`` is importable.
Zero mandatory runtime dependencies.

Projects Planfile CLI ticket mutations (``create``, ``depend``, ``update``,
``block``, ``done``, ``start``, ``claim``, ``ready``, ``resume``, ``fail``,
``input``, ``complete``) into ``UrtLogStore`` (PLAN/LOG records with DAG
``causation_id`` / ``depends_on`` edges) and indexes each ticket URN
(``urn:planfile:ticket:<owner>:<repo>:<id>`` for repository-bound producers) in ``UnifiedRegistry`` so Heyasa / Liquid D1
decision models can observe completed, blocked, and queued work.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sqlite3
from collections.abc import Sequence
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from ipaddress import ip_address
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from planfile.project_paths import RepositoryRoutingError, project_repository
from planfile.utils.repository import normalize_repository

if TYPE_CHECKING:
    from planfile import Planfile
    from planfile.core.models import Ticket
    from planfile.core.models.ticket import TicketRunEvent

DEFAULT_MAX_DECISION_SLICE_BYTES = 600
MIN_DECISION_SLICE_BYTES = 128
MAX_DECISION_SLICE_BYTES = 1024
MAX_URIBUS_RESPONSE_BYTES = 1_048_576


def record_execution_observation(pf: Planfile, ticket_id: str, event: TicketRunEvent) -> dict[str, Any] | None:
    """Record a run observation and return its separate UriBus delivery receipt."""
    from planfile.core.claim_receipts import authoritative_repository
    from planfile.core.models.ticket import RUN_EVENT_COLLECTION

    ticket, recorded = pf.append_ticket_evidence(
        ticket_id,
        idempotency_key=event.event_id,
        collection=RUN_EVENT_COLLECTION,
        evidence=event.model_dump(mode="json", exclude_none=True),
        actor=event.actor,
        reason=f"agent_run_{event.kind}",
    )
    if ticket is None:
        return None

    repository = authoritative_repository(pf.store, ticket)
    if repository:
        bus = publish_execution_observation(repository, ticket.id, event)
    else:
        bus = {"status": "pending", "reason": "repository_unresolved"}
    return {"event_id": event.event_id, "recorded": recorded, "uribus": bus}


def publish_execution_observation(repository: str, ticket_id: str, event: TicketRunEvent) -> dict[str, Any]:
    """Project a committed audit record through the configured UriBus transport."""
    url = os.environ.get("PLANFILE_URIBUS_URL", "").strip()
    if not url:
        return {"status": "pending", "reason": "uribus_not_configured"}
    try:
        endpoint = urlsplit(url)
        hostname = endpoint.hostname
        is_loopback = hostname == "localhost" or ip_address(hostname or "").is_loopback
        if (
            not is_loopback or endpoint.scheme not in {"http", "https"} or endpoint.username is not None
            or endpoint.query or endpoint.fragment or endpoint.path not in {"", "/"}
        ):
            raise ValueError("invalid loopback UriBus URL")
        connection_type = HTTPSConnection if endpoint.scheme == "https" else HTTPConnection
        connection = connection_type(hostname, endpoint.port, timeout=3)
    except ValueError:
        return {"status": "pending", "reason": "uribus_invalid_endpoint"}

    ticket_urn = _ticket_urn(ticket_id, repository)
    identity = hashlib.sha256(f"{ticket_urn}\n{event.event_id}".encode()).hexdigest()
    event_urn = f"urn:planfile:execution-event:{identity}"
    inputs = [ticket_urn]
    if event.caused_by:
        parent = hashlib.sha256(f"{ticket_urn}\n{event.caused_by}".encode()).hexdigest()
        inputs.append(f"urn:planfile:execution-event:{parent}")
    if event.artifact:
        inputs.append(event.artifact.urn)
    body = {
        "uri": "proc://uribus/sensor/publish",
        "idempotency_key": f"planfile-execution-{identity}",
        "arguments": {
            "uri": "proc://planfile/ticket/observe-execution",
            "summary": f"Planfile execution: {event.kind}",
            "readings": {
                "schema": "planfile.execution-observation/v1",
                "ticket_urn": ticket_urn,
                **event.model_dump(mode="json", exclude_none=True),
            },
            "inputs": inputs,
            "outputs": [event_urn],
            "evaluate_triggers": False,
        },
    }
    try:
        connection.request(
            "POST", "/v1/uribus/call", json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Urtlog-Principal": "planfile",
                "X-Urtlog-Roles": "assistant",
                "X-Urtlog-Clearance": "internal",
            },
        )
        response = connection.getresponse()
        if response.status != 200:
            return {"status": "pending", "reason": "uribus_delivery_failed"}
        payload = response.read(MAX_URIBUS_RESPONSE_BYTES + 1)
        if len(payload) > MAX_URIBUS_RESPONSE_BYTES:
            return {"status": "pending", "reason": "uribus_receipt_incomplete"}
        reply = json.loads(payload)
    except (HTTPException, OSError, ValueError):
        return {"status": "pending", "reason": "uribus_delivery_failed"}
    finally:
        connection.close()
    if not isinstance(reply, dict) or not reply.get("ok") or not reply.get("plan_event_id") or not reply.get("log_event_id"):
        return {"status": "pending", "reason": "uribus_receipt_incomplete"}
    return {
        "status": "delivered",
        "plan_event_id": reply["plan_event_id"],
        "log_event_id": reply["log_event_id"],
    }


def resolve_state_dir(explicit: Path | str | None = None) -> Path | None:
    """Return configured urtlog state directory, or None when opt-in is inactive."""
    raw = str(explicit).strip() if explicit is not None else os.environ.get("URTLOG_STATE_DIR", "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().resolve()


def _load_urtlog() -> Any | None:
    try:
        return importlib.import_module("urtlog")
    except (ImportError, OSError, AttributeError, RuntimeError):
        return None


def bridge_health_summary(state_dir: Path | str | None = None) -> dict[str, Any]:
    """Return privacy-safe, read-only urtlog bridge readiness metadata for /health."""
    state_dir_configured = resolve_state_dir(state_dir) is not None
    urtlog_importable = _load_urtlog() is not None
    return {
        "advisory_only": True,
        "enabled": state_dir_configured and urtlog_importable,
        "execution_allowed": False,
        "max_decision_slice_bytes": DEFAULT_MAX_DECISION_SLICE_BYTES,
        "state_dir_configured": state_dir_configured,
        "urtlog_importable": urtlog_importable,
    }


def _now_us() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1_000_000)


def _slug(value: str, fallback: str = "unknown") -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in str(value).strip()).strip("-")
    return cleaned or fallback


def _repository_identity(repository: str | None, project_dir: Path | None) -> str | None:
    if project_dir is None:
        return normalize_repository(repository)
    bound = project_repository(project_dir)
    if not bound or (repository and bound != normalize_repository(repository)):
        raise RepositoryRoutingError("unresolved ticket repository")
    return bound


def _resource_key(value: str, repository: str | None) -> str:
    """Keep legacy unqualified SDK addresses readable, partition new store-bound records."""
    if repository:
        return f"{repository.replace('/', ':')}:{_slug(value)}"
    return _slug(value)


def _ticket_urn(ticket_id: str, repository: str | None) -> str:
    return f"urn:planfile:ticket:{_resource_key(ticket_id, repository)}"


def _registry_prefix(urtlog_mod, repository: str | None) -> str | None:
    if not repository:
        return None
    path = urtlog_mod.DataRef(urn=_ticket_urn("ticket", repository)).res_path
    return path.rsplit("/", 1)[0] + "/"


def _extract_attr(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _norm_enum(value: Any, default: str = "unknown") -> str:
    if value is None:
        return default
    if hasattr(value, "value"):
        return str(value.value)
    return str(value)


def maybe_emit_ticket_created(
    ticket: Any,
    *,
    created: bool = True,
    repository: str | None = None,
    project_dir: Path | None = None,
    state_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Emit a Planfile ticket create/reuse intent into UrtLogStore and register its URN."""
    try:
        target_dir = resolve_state_dir(state_dir)
        if target_dir is None:
            return {"emitted": False, "reason": "disabled"}
        urtlog_mod = _load_urtlog()
        if urtlog_mod is None:
            return {"emitted": False, "reason": "urtlog_not_installed"}

        repository = _repository_identity(repository, project_dir)

        tid = str(_extract_attr(ticket, "id", "unknown"))
        title = str(_extract_attr(ticket, "name", "") or "")
        sprint = str(_extract_attr(ticket, "sprint", "current") or "current")
        priority = _norm_enum(_extract_attr(ticket, "priority", "normal"), "normal")
        status_val = _norm_enum(_extract_attr(ticket, "status", "open"), "open")
        labels = list(_extract_attr(ticket, "labels", []) or [])
        blocked_by = list(_extract_attr(ticket, "blocked_by", []) or [])
        at_us = _now_us()
        event_id = f"plf-create-{_resource_key(tid, repository)}-{at_us}"
        op_uri = f"planfile://ticket/{'create' if created else 'reuse'}/{_slug(tid)}"
        urn = _ticket_urn(tid, repository)

        with urtlog_mod.UrtClient(target_dir, source="planfile", repository=repository or "semcod/planfile") as client:
            client.registry.register_urn(
                urn,
                owner=repository or "semcod/planfile",
                system="planfile",
                description=f"[{status_val}|{priority}|sprint:{sprint}] {title[:180]}",
                sensitivity="internal",
                revision=status_val,
                metadata={
                    "repository": repository,
                    "ticket_id": tid,
                    "title": title[:240],
                    "status": status_val,
                    "priority": priority,
                    "sprint": sprint,
                    "labels": labels[:12],
                    "blocked_by": blocked_by[:20],
                },
            )
            record = urtlog_mod.UrtEventRecord(
                event_id=event_id,
                kind="intent",
                source="planfile",
                urt=urtlog_mod.UrtTime(at_us=at_us),
                uri=urtlog_mod.OperationUri.parse(op_uri),
                inputs=(
                    urtlog_mod.DataRef(
                        urn=f"urn:planfile:sprint:{_resource_key(sprint, repository)}",
                        role="sprint",
                        sensitivity="internal",
                    ),
                ),
                outputs=(
                    urtlog_mod.DataRef(
                        urn=urn,
                        role="ticket",
                        sensitivity="internal",
                    ),
                ),
                status="planned",
                repository=repository or "semcod/planfile",
                actor="planfile",
                sensitivity="internal",
                owner_principal="planfile",
                run_id=f"planfile-{_resource_key(tid, repository)}",
                log_type="lifecycle",
                summary=f"{'Created' if created else 'Reused'} {tid} ({priority}, {sprint}): {title[:140]}",
                metadata={
                    "repository": repository,
                    "ticket_id": tid,
                    "created": bool(created),
                    "title": title[:240],
                    "priority": priority,
                    "sprint": sprint,
                    "status": status_val,
                    "labels": labels[:12],
                    "depends_on": blocked_by[:20],
                },
                custody=urtlog_mod.Custody(
                    commissioned_by="planfile",
                    executed_by="planfile",
                    recipients=("group:ops", "heyasa"),
                ),
            )
            client.store.append(record)
        return {"emitted": True, "event_id": event_id, "uri": op_uri, "urn": urn}
    except RepositoryRoutingError:
        return {"emitted": False, "reason": "repository_unresolved"}
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError):
        return {"emitted": False, "reason": "emit_failed"}


def maybe_emit_ticket_dependency(
    ticket_id: str,
    *,
    after: Sequence[str] = (),
    before: Sequence[str] = (),
    repository: str | None = None,
    project_dir: Path | None = None,
    state_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Emit a Planfile DAG dependency edge (`--after`/`--before`) into UrtLogStore."""
    try:
        target_dir = resolve_state_dir(state_dir)
        if target_dir is None:
            return {"emitted": False, "reason": "disabled"}
        urtlog_mod = _load_urtlog()
        if urtlog_mod is None:
            return {"emitted": False, "reason": "urtlog_not_installed"}

        repository = _repository_identity(repository, project_dir)

        after_list = [str(x) for x in after if x]
        before_list = [str(x) for x in before if x]
        at_us = _now_us()
        event_id = f"plf-depend-{_resource_key(ticket_id, repository)}-{at_us}"
        op_uri = f"planfile://ticket/depend/{_slug(ticket_id)}"
        urn = _ticket_urn(ticket_id, repository)

        inputs = tuple(
            urtlog_mod.DataRef(urn=_ticket_urn(dep, repository), role="dependency", sensitivity="internal")
            for dep in after_list
        ) or (urtlog_mod.DataRef(urn=urn, role="ticket", sensitivity="internal"),)
        outputs = (
            urtlog_mod.DataRef(urn=urn, role="dependent_ticket", sensitivity="internal"),
            *(
                urtlog_mod.DataRef(urn=_ticket_urn(nxt, repository), role="downstream_ticket", sensitivity="internal")
                for nxt in before_list
            ),
        )

        parts = []
        if after_list:
            parts.append(f"after {', '.join(after_list)}")
        if before_list:
            parts.append(f"before {', '.join(before_list)}")
        summary = f"Sequenced {ticket_id}: {'; '.join(parts) or 'dependency updated'}"

        with urtlog_mod.UrtClient(target_dir, source="planfile", repository=repository or "semcod/planfile") as client:
            client.registry.register_urn(
                urn,
                owner=repository or "semcod/planfile",
                system="planfile",
                description=f"[waiting_dependency] {summary[:180]}",
                sensitivity="internal",
                revision="sequenced",
                metadata={
                    "repository": repository,
                    "ticket_id": ticket_id,
                    "status": "waiting_dependency" if after_list else "open",
                    "depends_on": after_list,
                    "blocks": before_list,
                },
            )
            record = urtlog_mod.UrtEventRecord(
                event_id=event_id,
                kind="intent",
                source="planfile",
                urt=urtlog_mod.UrtTime(at_us=at_us),
                uri=urtlog_mod.OperationUri.parse(op_uri),
                inputs=inputs,
                outputs=outputs,
                status="planned",
                repository=repository or "semcod/planfile",
                actor="planfile",
                sensitivity="internal",
                owner_principal="planfile",
                run_id=f"planfile-{_resource_key(ticket_id, repository)}",
                causation_id=f"planfile-{_resource_key(after_list[0], repository)}" if after_list else None,
                log_type="lifecycle",
                summary=summary[:240],
                metadata={
                    "repository": repository,
                    "ticket_id": ticket_id,
                    "depends_on": after_list,
                    "blocks": before_list,
                },
                custody=urtlog_mod.Custody(
                    commissioned_by="planfile",
                    executed_by="planfile",
                    recipients=("group:ops", "heyasa"),
                ),
            )
            client.store.append(record)
        return {"emitted": True, "event_id": event_id, "uri": op_uri, "depends_on": after_list}
    except RepositoryRoutingError:
        return {"emitted": False, "reason": "repository_unresolved"}
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError):
        return {"emitted": False, "reason": "emit_failed"}


def maybe_emit_ticket_event(
    action: str,
    ticket: Any,
    *,
    reason: str | None = None,
    note: str | None = None,
    repository: str | None = None,
    project_dir: Path | None = None,
    state_dir: Path | str | None = None,
    committed_at: datetime | None = None,
    update_registry: bool = True,
) -> dict[str, Any]:
    """Emit a Planfile ticket transition (`update`, `block`, `done`, `fail`, `start`, `ready`, etc.)."""
    try:
        target_dir = resolve_state_dir(state_dir)
        if target_dir is None:
            return {"emitted": False, "reason": "disabled"}
        urtlog_mod = _load_urtlog()
        if urtlog_mod is None:
            return {"emitted": False, "reason": "urtlog_not_installed"}

        repository = _repository_identity(repository, project_dir)

        tid = str(_extract_attr(ticket, "id", str(ticket)))
        title = str(_extract_attr(ticket, "name", "") or "")
        status_val = _norm_enum(_extract_attr(ticket, "status", action), action)
        priority = _norm_enum(_extract_attr(ticket, "priority", "normal"), "normal")
        sprint = str(_extract_attr(ticket, "sprint", "current") or "current")
        blocked_by = list(_extract_attr(ticket, "blocked_by", []) or [])
        clean_action = _slug(action, "update").lower()

        if clean_action in {"block", "input"}:
            urt_status = "unknown"
            log_type = "audit"
        elif clean_action == "fail":
            urt_status = "failed"
            log_type = "error"
        elif clean_action in {"done", "complete"}:
            urt_status = "succeeded"
            log_type = "summary"
        else:
            urt_status = "succeeded"
            log_type = "lifecycle"

        detail = reason or note or title
        summary = f"Ticket {tid} {clean_action} ({status_val})" + (f": {str(detail)[:160]}" if detail else "")
        at_us = int(committed_at.timestamp() * 1_000_000) if committed_at is not None else _now_us()
        event_id = f"plf-{clean_action}-{_resource_key(tid, repository)}-{at_us}"
        op_uri = f"planfile://ticket/{clean_action}/{_slug(tid)}"
        urn = _ticket_urn(tid, repository)

        with urtlog_mod.UrtClient(target_dir, source="planfile", repository=repository or "semcod/planfile") as client:
            if update_registry:
                client.registry.register_urn(
                    urn,
                    owner=repository or "semcod/planfile",
                    system="planfile",
                    description=f"[{status_val}|{priority}] {title[:120]}" + (f" | {str(reason or note)[:100]}" if (reason or note) else ""),
                    sensitivity="internal",
                    revision=status_val,
                    metadata={
                        "repository": repository,
                        "ticket_id": tid,
                        "title": title[:240],
                        "status": status_val,
                        "action": clean_action,
                        "priority": priority,
                        "sprint": sprint,
                        "blocked_by": blocked_by[:20],
                        "reason": reason[:300] if reason else None,
                        "note": note[:300] if note else None,
                    },
                )
            record = urtlog_mod.UrtEventRecord(
                event_id=event_id,
                kind="log",
                source="planfile",
                urt=urtlog_mod.UrtTime(at_us=at_us),
                uri=urtlog_mod.OperationUri.parse(op_uri),
                inputs=(
                    urtlog_mod.DataRef(urn=urn, role="ticket", sensitivity="internal"),
                ),
                outputs=(
                    urtlog_mod.DataRef(
                        urn=f"{urn}:state:{_slug(status_val)}",
                        role="ticket_state",
                        sensitivity="internal",
                    ),
                ),
                status=urt_status,
                repository=repository or "semcod/planfile",
                actor="planfile",
                sensitivity="internal",
                owner_principal="planfile",
                run_id=f"planfile-{_resource_key(tid, repository)}",
                stage="completed",
                log_type=log_type,
                summary=summary[:240],
                metadata={
                    "repository": repository,
                    "ticket_id": tid,
                    "action": clean_action,
                    "status": status_val,
                    "priority": priority,
                    "sprint": sprint,
                    "blocked_by": blocked_by[:20],
                    "reason": reason[:400] if reason else None,
                    "note": note[:400] if note else None,
                },
                custody=urtlog_mod.Custody(
                    commissioned_by="planfile",
                    executed_by="planfile",
                    recipients=("group:ops", "heyasa"),
                ),
            )
            client.store.append(record)
        return {"emitted": True, "event_id": event_id, "uri": op_uri, "status": urt_status}
    except RepositoryRoutingError:
        return {"emitted": False, "reason": "repository_unresolved"}
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError, sqlite3.Error):
        return {"emitted": False, "reason": "emit_failed"}


def maybe_emit_api_ticket_outcome(action: str, ticket: Ticket, project_dir: Path) -> None:
    """Record the committed revision of a ticket from the HTTP execution API."""
    try:
        state_dir = resolve_state_dir()
        if state_dir is None:
            return
        body = ticket.inputs.api_body if ticket.inputs else None
        source = body.get("source") if isinstance(body, dict) else None
        references = (source, ticket.sync.get("github"))
        repositories = set()
        for reference in references:
            if isinstance(reference, dict):
                identity = normalize_repository(reference.get("repository") or reference.get("repo"))
                if identity:
                    repositories.add(identity)
        if len(repositories) > 1:
            return
        repository = next(iter(repositories), None) or project_repository(project_dir)
        if repository is None:
            return
        # Persist the committed outcome as a log. A slow writer must not
        # overwrite a newer ticket snapshot in the mutable registry.
        maybe_emit_ticket_event(
            action,
            {"id": ticket.id, "status": ticket.status, "priority": ticket.priority, "sprint": ticket.sprint},
            repository=repository,
            state_dir=state_dir,
            committed_at=ticket.updated_at,
            update_registry=False,
        )
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError, sqlite3.Error):
        return


def load_planfile_queue_brief(
    *,
    limit: int = 50,
    repository: str | None = None,
    state_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Read compact Planfile ticket/DAG state from UnifiedRegistry + UrtLogStore for Heyasa/D1."""
    try:
        target_dir = resolve_state_dir(state_dir)
        if target_dir is None:
            return {"enabled": False, "reason": "disabled", "tickets": [], "blocked": [], "done": [], "queued": []}
        urtlog_mod = _load_urtlog()
        if urtlog_mod is None:
            return {"enabled": False, "reason": "urtlog_not_installed", "tickets": [], "blocked": [], "done": [], "queued": []}

        repository = normalize_repository(repository)
        prefix = _registry_prefix(urtlog_mod, repository)
        ctx = urtlog_mod.AccessContext(
            "heyasa",
            roles=frozenset({"assistant"}),
            groups=frozenset({"ops"}),
            max_sensitivity="internal",
        )
        with urtlog_mod.UrtClient(target_dir, source="planfile", repository="semcod/planfile") as client:
            urn_rows = client.registry.search(ctx, kind="urn", system="planfile", prefix=prefix, limit=max(1, min(int(limit), 200)))
            events = client.store.query(ctx, source="planfile", op_prefix="op/planfile/ticket/", repository=repository, res_prefix=prefix, limit=max(1, min(int(limit) * 2, 200)))

        tickets: list[dict[str, Any]] = []
        blocked: list[str] = []
        done: list[str] = []
        queued: list[str] = []
        for row in urn_rows:
            meta = row.get("metadata") or {}
            if repository and meta.get("repository") != repository:
                continue
            tid = str(meta.get("ticket_id") or row.get("address", ""))
            st = str(meta.get("status") or row.get("revision") or "unknown").lower()
            entry = {
                "ticket_id": tid,
                "urn": row.get("address"),
                "repository": meta.get("repository"),
                "status": st,
                "description": row.get("description", ""),
                "depends_on": meta.get("depends_on") or meta.get("blocked_by") or [],
                "reason": meta.get("reason"),
                "note": meta.get("note"),
            }
            tickets.append(entry)
            key = entry["urn"] if entry["repository"] and not repository else tid
            if st == "blocked":
                blocked.append(key)
            elif st in {"done", "completed"}:
                done.append(key)
            else:
                queued.append(key)

        return {
            "enabled": True,
            "ticket_count": len(tickets),
            "event_count": len(events),
            "done": done,
            "blocked": blocked,
            "queued": queued,
            "tickets": tickets,
        }
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError):
        return {"enabled": False, "reason": "query_failed", "tickets": [], "blocked": [], "done": [], "queued": []}


def fetch_decision_slice(
    *,
    ticket_id: str | None = None,
    repository: str | None = None,
    urn: str | None = None,
    text: str | None = None,
    max_bytes: int = DEFAULT_MAX_DECISION_SLICE_BYTES,
    state_dir: Path | str | None = None,
) -> dict[str, Any] | None:
    """Return a strictly bounded (<= max_bytes, default 600 B) Planfile URN slice for small D1 models."""
    try:
        target_dir = resolve_state_dir(state_dir)
        if target_dir is None:
            return None
        urtlog_mod = _load_urtlog()
        if urtlog_mod is None:
            return None

        budget = (
            DEFAULT_MAX_DECISION_SLICE_BYTES
            if isinstance(max_bytes, bool) or not isinstance(max_bytes, int)
            else max(MIN_DECISION_SLICE_BYTES, min(max_bytes, MAX_DECISION_SLICE_BYTES))
        )
        repository = normalize_repository(repository)
        target_urn = _ticket_urn(ticket_id, repository) if ticket_id else (urn.strip() if urn else None)
        group = _registry_prefix(urtlog_mod, repository)
        if target_urn:
            target_path = urtlog_mod.DataRef(urn=target_urn).res_path
            if group and not target_path.startswith(group):
                return None
            group = target_path
        ctx = urtlog_mod.AccessContext(
            "heyasa", roles=frozenset({"assistant"}), groups=frozenset({"ops"}), max_sensitivity="internal"
        )
        with urtlog_mod.UrtClient(target_dir, source="planfile", repository="semcod/planfile") as client:
            rows = client.registry.search(
                ctx, kind="urn", system="planfile", prefix=group, text=target_urn or text or None, only_available=False, limit=32
            )
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError):
        return None

    if repository:
        rows = [row for row in rows if (row.get("metadata") or {}).get("repository") == repository]
    if target_urn:
        rows = [row for row in rows if str(row.get("address") or "") == target_urn]

    items: list[dict[str, Any]] = []
    truncated = False
    payload: dict[str, Any] = {
        "advisory_only": True,
        "execution_allowed": False,
        "items": items,
        "max_bytes": budget,
        "mode": "single-urn" if target_urn else "prefix",
        "truncated": False,
    }
    for row in rows:
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        entry: dict[str, Any] = {
            "addr": str(row.get("address") or ""),
            "desc": str(row.get("description") or "")[:96],
        }
        status = str(meta.get("status") or row.get("revision") or "").strip()
        if status:
            entry["status"] = status[:24]
        deps = meta.get("depends_on") or meta.get("blocked_by")
        if isinstance(deps, list) and deps:
            entry["deps"] = [str(d)[:24] for d in deps[:4]]
        items.append(entry)
        if len(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")) > budget:
            items.pop()
            truncated = True
            break
    payload["truncated"] = truncated
    if (
        truncated
        and items
        and len(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")) > budget
    ):
        items.pop()
    return payload
