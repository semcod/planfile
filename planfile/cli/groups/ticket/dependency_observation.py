"""Read-only dependency and dispatch-authority explanation for a single Planfile ticket.

Separates three orthogonal facts without mutating stores, issuing grants, or taking leases:
1. Recorded execution state (e.g. ``ready``).
2. Resolved prerequisite state across the originating store and qualified cross-store refs.
3. Recorded autonomous admission / dispatch authority flags.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping, MutableMapping
from pathlib import Path
from typing import Any

from planfile.core.claim_receipts import authoritative_store_identity
from planfile.cross_store_deps import (
    SATISFIED_CROSS_STORE_STATUSES,
    _normalize_status,
    parse_qualified_ticket_ref,
    resolve_qualified_ticket,
)

DEPENDENCY_OBSERVATION_SCHEMA = "planfile.ticket-dependency-observation/v1"


def _ticket_value(ticket: Any, key: str, default: Any = None) -> Any:
    if isinstance(ticket, Mapping):
        return ticket.get(key, default)
    return getattr(ticket, key, default)


def _as_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, Mapping):
        return dict(obj)
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    return {}


def _extract_repository(ticket: Any) -> str | None:
    inputs = _as_dict(_ticket_value(ticket, "inputs"))
    intake = inputs.get("autonomous_intake") or {}
    repo = intake.get("repository") or (intake.get("route") or {}).get("repository")
    if isinstance(repo, str) and repo.strip():
        return repo.strip()
    source = _as_dict(_ticket_value(ticket, "source"))
    ctx_repo = (source.get("context") or {}).get("repository")
    if isinstance(ctx_repo, str) and ctx_repo.strip():
        return ctx_repo.strip()
    for label in _ticket_value(ticket, "labels") or []:
        if isinstance(label, str) and label.startswith("repo:") and label[5:].strip():
            return label[5:].strip()
    return None


def _read_local_ticket(pf: Any, ticket_id: str) -> tuple[Any | None, str | None, bool]:
    """Read one ticket strictly from its owning Planfile instance."""
    try:
        located = pf.store._locate_ticket_source(ticket_id)
        if located is None:
            return None, None, False
        ticket = pf.get_ticket(ticket_id)
        if ticket is None:
            return None, "inaccessible_ticket_record", False
        return ticket, None, False
    except Exception as exc:
        return None, type(exc).__name__, False


def _detect_local_cycle(pf: Any, root_id: str, *, max_nodes: int = 200) -> tuple[bool, list[str], bool]:
    """Return ``(cycle_detected, cycle_path, lookup_incomplete)`` over local blocked_by edges."""
    visited: set[str] = set()
    active: list[str] = []
    active_set: set[str] = set()
    incomplete = False

    def dfs(node_id: str) -> list[str] | None:
        nonlocal incomplete
        if len(visited) >= max_nodes:
            incomplete = True
            return None
        visited.add(node_id)
        active.append(node_id)
        active_set.add(node_id)
        ticket, err, _ = _read_local_ticket(pf, node_id)
        if err is not None:
            incomplete = True
            active.pop()
            active_set.remove(node_id)
            return None
        if ticket is not None:
            for dep in list(_ticket_value(ticket, "blocked_by") or []):
                dep_id = str(dep).strip()
                if dep_id in active_set:
                    idx = active.index(dep_id)
                    return [*active[idx:], dep_id]
                if dep_id and dep_id not in visited:
                    found = dfs(dep_id)
                    if found is not None:
                        return found
        active.pop()
        active_set.remove(node_id)
        return None

    cycle = dfs(root_id)
    return cycle is not None, cycle or [], incomplete


def _classify_local_dep(
    pf: Any,
    store_identity: str,
    repository: str | None,
    dep_id: str,
    *,
    cycle_nodes: set[str],
) -> dict[str, Any]:
    dep_text = str(dep_id).strip()
    base = {
        "ref": dep_text,
        "scope": "local",
        "ticket_id": dep_text,
        "store_identity": store_identity,
        "repository": repository,
    }
    if ":" in dep_text:
        return {**base, "classification": "ambiguous", "status": None, "error": "qualified_ref_in_local_blocked_by"}
    if dep_text in cycle_nodes:
        return {**base, "classification": "cycle", "status": None, "error": "dependency_cycle"}
    ticket, err, _ = _read_local_ticket(pf, dep_text)
    if err is not None:
        return {**base, "classification": "inaccessible", "status": None, "error": err}
    if ticket is None:
        return {**base, "classification": "missing", "status": None, "error": "not_found_in_origin_store"}
    norm_status = _normalize_status(_ticket_value(ticket, "status"))
    cls = "completed" if norm_status in SATISFIED_CROSS_STORE_STATUSES else "open"
    return {
        **base,
        "repository": _extract_repository(ticket) or repository,
        "classification": cls,
        "status": norm_status,
        "error": None,
    }


def _classify_external_dep(
    raw_ref: str,
    *,
    workspace_root: str | Path | None,
    store_map: Mapping[str, Path | str] | None,
    slug_index: Mapping[str, Path] | Callable[[], Mapping[str, Path]] | None,
    store_cache: MutableMapping[Path, Any] | None,
) -> dict[str, Any]:
    try:
        ref = parse_qualified_ticket_ref(raw_ref)
    except ValueError as exc:
        return {
            "ref": str(raw_ref),
            "scope": "cross_store",
            "ticket_id": None,
            "store_identity": None,
            "repository": None,
            "classification": "ambiguous",
            "status": None,
            "error": str(exc),
        }
    try:
        obs = resolve_qualified_ticket(
            ref,
            workspace_root=workspace_root,
            store_map=store_map,
            slug_index=slug_index,
            store_cache=store_cache,
        )
    except Exception as exc:
        return {
            "ref": ref.canonical,
            "scope": "cross_store",
            "ticket_id": ref.ticket_id,
            "store_identity": None,
            "repository": ref.repository,
            "classification": "inaccessible",
            "status": None,
            "error": type(exc).__name__,
        }
    if not obs.observable:
        cls = "inaccessible"
    elif not obs.found:
        cls = "missing"
    elif obs.satisfied:
        cls = "completed"
    else:
        cls = "open"
    return {
        "ref": ref.canonical,
        "scope": "cross_store",
        "ticket_id": ref.ticket_id,
        "store_identity": obs.store_identity,
        "repository": ref.repository,
        "classification": cls,
        "status": obs.status,
        "error": obs.error,
    }


def _dispatch_summary(ticket: Any) -> dict[str, Any]:
    outputs = _as_dict(_ticket_value(ticket, "outputs"))
    admission = outputs.get("autonomous_admission") or {}
    admitted = admission.get("admitted") is True
    grants_dispatch = admission.get("grants_dispatch_authority") is True
    return {
        "admitted": admitted,
        "admission_decision": admission.get("decision"),
        "grants_dispatch_authority": grants_dispatch,
        "has_execution_grant": False,
    }


def _build_explanations(
    ready_state: bool,
    counts: Mapping[str, int],
    cycle_detected: bool,
    complete_lookup: bool,
    dispatch: Mapping[str, Any],
) -> list[str]:
    notes: list[str] = []
    if ready_state and counts["open"] > 0:
        notes.append("ready_with_open_prerequisites")
    if counts["completed"] > 0:
        notes.append("contains_completed_prerequisite_references")
    if counts["missing"] > 0:
        notes.append("missing_prerequisite_reference")
    if counts["inaccessible"] > 0 or not complete_lookup:
        notes.append("incomplete_dependency_lookup")
    if counts["ambiguous"] > 0:
        notes.append("ambiguous_prerequisite_reference")
    if cycle_detected:
        notes.append("dependency_cycle_detected")
    if ready_state and not dispatch["grants_dispatch_authority"]:
        notes.append("ready_without_dispatch_authority")
    return notes


def explain_ticket_dependencies(
    pf: Any,
    ticket_id: str,
    *,
    workspace_root: str | Path | None = None,
    store_map: Mapping[str, Path | str] | None = None,
    slug_index: Mapping[str, Path] | Callable[[], Mapping[str, Path]] | None = None,
) -> dict[str, Any]:
    """Build a bounded read-only dependency and dispatch-authority explanation."""
    store_identity = authoritative_store_identity(pf.store)
    ticket, err, _ = _read_local_ticket(pf, ticket_id)
    if err is not None or ticket is None:
        return {
            "schema": DEPENDENCY_OBSERVATION_SCHEMA,
            "read_only": True,
            "mutates_state": False,
            "grants_authority": False,
            "issues_lease": False,
            "ticket_id": ticket_id,
            "store_identity": store_identity,
            "found": False,
            "error": err or "ticket_not_found",
            "effective_dispatch_ready": False,
        }

    repository = _extract_repository(ticket)
    local_status = _normalize_status(_ticket_value(ticket, "status"))
    execution = _as_dict(_ticket_value(ticket, "execution"))
    execution_state = str(execution.get("state") or "")
    ready_state = execution_state == "ready"
    cycle_detected, cycle_path, cycle_incomplete = _detect_local_cycle(pf, ticket_id)
    cycle_nodes = set(cycle_path)

    items: list[dict[str, Any]] = []
    for dep in list(_ticket_value(ticket, "blocked_by") or []):
        items.append(_classify_local_dep(pf, store_identity, repository, dep, cycle_nodes=cycle_nodes))

    store_cache: dict[Path, Any] = {}
    for ext_ref in list(_ticket_value(ticket, "external_blocked_by") or []):
        items.append(
            _classify_external_dep(
                ext_ref,
                workspace_root=workspace_root,
                store_map=store_map,
                slug_index=slug_index,
                store_cache=store_cache,
            )
        )

    counts = {
        key: sum(1 for item in items if item["classification"] == key)
        for key in ("completed", "open", "missing", "inaccessible", "ambiguous", "cycle")
    }
    complete_lookup = not cycle_incomplete and counts["inaccessible"] == 0
    dependencies_clear = (
        complete_lookup
        and not cycle_detected
        and counts["open"] == 0
        and counts["missing"] == 0
        and counts["ambiguous"] == 0
        and counts["cycle"] == 0
    )
    dispatch = _dispatch_summary(ticket)
    dispatch["effective_dispatch_ready"] = bool(
        ready_state and dependencies_clear and dispatch["admitted"] and dispatch["grants_dispatch_authority"]
    )
    explanations = _build_explanations(ready_state, counts, cycle_detected, complete_lookup, dispatch)

    return {
        "schema": DEPENDENCY_OBSERVATION_SCHEMA,
        "read_only": True,
        "mutates_state": False,
        "grants_authority": False,
        "issues_lease": False,
        "ticket_id": ticket_id,
        "store_identity": store_identity,
        "repository": repository,
        "found": True,
        "local_status": local_status,
        "execution_state": execution_state,
        "ready_state": ready_state,
        "dependencies": {
            "complete_lookup": complete_lookup,
            "clear": dependencies_clear,
            "cycle_detected": cycle_detected,
            "cycle_path": cycle_path,
            "counts": counts,
            "items": items,
        },
        "dispatch_authority": dispatch,
        "effective_dispatch_ready": dispatch["effective_dispatch_ready"],
        "explanations": explanations,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticket_id", help="Ticket ID to explain (e.g. PLF-44524)")
    parser.add_argument("--root", type=Path, default=Path("."), help="Planfile store root directory")
    parser.add_argument("--workspace-root", type=Path, default=None, help="Optional workspace root for cross-store refs")
    args = parser.parse_args(argv)
    from planfile import Planfile

    pf = Planfile(str(args.root.resolve()))
    report = explain_ticket_dependencies(pf, args.ticket_id, workspace_root=args.workspace_root)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("found") else 1


if __name__ == "__main__":
    raise SystemExit(main())
