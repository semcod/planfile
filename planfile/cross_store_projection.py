"""Idempotent cross-store Planfile ticket projection and queue readback diagnostics."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from planfile.cross_store_deps import (
    QualifiedTicketRef,
    evaluate_cross_store_graph,
    normalize_external_blocked_by,
    parse_qualified_ticket_ref,
    resolve_qualified_store_dir,
)

CROSS_STORE_PROJECTION_SCHEMA = "planfile.cross-store-projection/v1"
CROSS_STORE_QUEUE_DIAGNOSTICS_SCHEMA = "planfile.cross-store-queue-diagnostics/v1"
CROSS_STORE_BINDING_SCHEMA = "planfile.cross-store-binding/v1"
PROJECTION_SOURCE_TOOL = "planfile-cross-store-projection"

_SATISFIED_STATUSES = frozenset({"done", "canceled"})


def build_projection_dedupe_key(ref: QualifiedTicketRef, store_identity: str) -> str:
    """Return a collision-free deduplication key bound to repository and store identity."""
    ident = str(store_identity or "").strip()
    if not ident:
        raise ValueError(f"missing_store_identity:{ref.canonical}")
    return f"cross-store:{ref.store_key}:{ident}:{ref.ticket_id}"


def _norm_status(raw: Any) -> str:
    value = raw.value if hasattr(raw, "value") else str(raw or "open")
    lowered = value.strip().lower()
    if lowered == "cancelled":
        return "canceled"
    if lowered in {"completed", "closed", "resolved"}:
        return "done"
    return lowered or "open"


def normalize_projection_specs(
    raw_specs: Any,
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """Validate projection ticket specs and dependency edges with qualified references."""
    if isinstance(raw_specs, Mapping):
        raw_tickets = raw_specs.get("tickets") or []
        raw_edges = raw_specs.get("edges") or []
    elif isinstance(raw_specs, Sequence) and not isinstance(raw_specs, (str, bytes)):
        raw_tickets = list(raw_specs)
        raw_edges = []
    else:
        raise ValueError("projection_specs must be a mapping with 'tickets' or a sequence")

    if not isinstance(raw_tickets, Sequence) or isinstance(raw_tickets, (str, bytes)):
        raise ValueError("projection_specs.tickets must be a sequence")
    if not isinstance(raw_edges, Sequence) or isinstance(raw_edges, (str, bytes)):
        raise ValueError("projection_specs.edges must be a sequence")

    specs_by_ref: dict[str, dict[str, Any]] = {}
    ordered_refs: list[str] = []
    edges: list[tuple[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()

    def _add_edge(dep: str, prereq: str) -> None:
        pair = (dep, prereq)
        if pair not in seen_edges:
            seen_edges.add(pair)
            edges.append(pair)

    for item in raw_tickets:
        if isinstance(item, str):
            ref = parse_qualified_ticket_ref(item)
            ext_bb: list[str] = []
            local_bb: list[str] = []
        elif isinstance(item, Mapping):
            ref_raw = item.get("ref") or item.get("ticket")
            ref = parse_qualified_ticket_ref(ref_raw)
            ext_bb = normalize_external_blocked_by(item.get("external_blocked_by"))
            raw_local = item.get("local_blocked_by") or []
            if not isinstance(raw_local, Sequence) or isinstance(raw_local, (str, bytes)):
                raise ValueError(f"invalid_local_blocked_by:{ref.canonical}")
            local_bb = [str(x).strip() for x in raw_local if str(x).strip()]
        else:
            raise ValueError(f"invalid_projection_ticket_spec:{item}")

        entry = specs_by_ref.get(ref.canonical)
        if entry is None:
            entry = {
                "ref": ref,
                "canonical": ref.canonical,
                "declared_external_blocked_by": list(ext_bb),
                "declared_local_blocked_by": list(local_bb),
            }
            specs_by_ref[ref.canonical] = entry
            ordered_refs.append(ref.canonical)
        else:
            for dep in ext_bb:
                if dep not in entry["declared_external_blocked_by"]:
                    entry["declared_external_blocked_by"].append(dep)
            for dep in local_bb:
                if dep not in entry["declared_local_blocked_by"]:
                    entry["declared_local_blocked_by"].append(dep)

        for dep in ext_bb:
            _add_edge(ref.canonical, dep)
        for local_id in local_bb:
            _add_edge(ref.canonical, f"{ref.store_key}:{local_id}")

    for edge in raw_edges:
        if isinstance(edge, (list, tuple)) and len(edge) == 2:
            raw_dep, raw_prereq = edge
        elif isinstance(edge, Mapping):
            raw_dep = edge.get("dependent")
            raw_prereq = edge.get("prerequisite")
        else:
            raise ValueError(f"invalid_projection_edge:{edge}")
        dep_ref = parse_qualified_ticket_ref(raw_dep)
        prereq_ref = parse_qualified_ticket_ref(raw_prereq)
        _add_edge(dep_ref.canonical, prereq_ref.canonical)
        entry = specs_by_ref.get(dep_ref.canonical)
        if entry is not None:
            if prereq_ref.store_key == dep_ref.store_key:
                if prereq_ref.ticket_id not in entry["declared_local_blocked_by"]:
                    entry["declared_local_blocked_by"].append(prereq_ref.ticket_id)
            else:
                if prereq_ref.canonical not in entry["declared_external_blocked_by"]:
                    entry["declared_external_blocked_by"].append(prereq_ref.canonical)

    if not ordered_refs:
        raise ValueError("projection_specs must specify at least one ticket")

    return [specs_by_ref[k] for k in ordered_refs], edges


def _ticket_to_dict(ticket: Any) -> dict[str, Any]:
    if isinstance(ticket, Mapping):
        data = dict(ticket)
    elif hasattr(ticket, "model_dump"):
        data = ticket.model_dump(mode="json")
    else:
        data = dict(ticket.__dict__)
    data["status"] = _norm_status(data.get("status"))
    data["priority"] = str(
        data.get("priority").value
        if hasattr(data.get("priority"), "value")
        else (data.get("priority") or "normal")
    ).lower()
    data["labels"] = [str(x) for x in (data.get("labels") or [])]
    data["blocked_by"] = [str(x) for x in (data.get("blocked_by") or [])]
    data["external_blocked_by"] = [str(x) for x in (data.get("external_blocked_by") or [])]
    data["acceptance_criteria"] = [str(x) for x in (data.get("acceptance_criteria") or [])]
    return data


class _LocalTargetAdapter:
    """Target Planfile adapter writing/reading a local repository Planfile store."""

    supports_external_blocked_by = True

    def __init__(self, target_dir: str | Path) -> None:
        from planfile import Planfile

        self.pf = Planfile(str(target_dir))

    def find_by_dedupe_label(self, dedupe_label: str) -> list[dict[str, Any]]:
        tickets = self.pf.list_tickets(sprint="all")
        matches = [
            _ticket_to_dict(t)
            for t in tickets
            if dedupe_label in [str(x) for x in (getattr(t, "labels", None) or [])]
        ]
        matches.sort(key=lambda row: (str(row.get("created_at") or ""), str(row.get("id") or "")))
        return matches

    def create_ticket(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        from planfile.core.models import TicketSource

        src = payload.get("source")
        src_obj = TicketSource(**src) if isinstance(src, Mapping) else None
        ticket, created = self.pf.create_ticket_deduplicated(
            name=payload["name"],
            priority=payload.get("priority") or "normal",
            sprint=payload.get("sprint") or "current",
            description=payload.get("description"),
            acceptance_criteria=payload.get("acceptance_criteria") or [],
            labels=payload.get("labels") or [],
            external_blocked_by=payload.get("external_blocked_by") or [],
            dedupe_key=payload["dedupe_key"],
            source=src_obj,
        )
        return _ticket_to_dict(ticket), bool(created)

    def update_ticket(
        self,
        ticket_id: str,
        updates: dict[str, Any],
        *,
        actor: str,
        reason: str,
    ) -> dict[str, Any]:
        updated = self.pf.update_ticket(ticket_id, reason=reason, actor=actor, **updates)
        assert updated is not None, f"failed_to_update_target_ticket:{ticket_id}"
        return _ticket_to_dict(updated)


HttpRequestFn = Callable[[str, str, dict[str, Any] | None], tuple[int, Any]]


def _default_http_request(method: str, url: str, payload: dict[str, Any] | None = None) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    max_attempts = 3 if method.upper() == "GET" else 1
    for attempt in range(max_attempts):
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8")
                return int(resp.status), (json.loads(raw) if raw.strip() else None)
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(raw)
            except ValueError:
                body = {"detail": raw}
            if int(exc.code) == 503 and attempt + 1 < max_attempts:
                time.sleep(1.0)
                continue
            return int(exc.code), body
        except (TimeoutError, URLError) as exc:
            if attempt + 1 < max_attempts:
                time.sleep(1.0)
                continue
            reason = getattr(exc, "reason", str(exc))
            raise RuntimeError(f"http_transport_error:{url}:{reason}") from exc
    raise RuntimeError(f"http_transport_error:{url}:exhausted")


class _HttpTargetAdapter:
    """Target Planfile adapter talking to a live Planfile HTTP API server."""

    def __init__(self, api_url: str, *, http_request: HttpRequestFn | None = None) -> None:
        self.api_url = api_url.rstrip("/")
        self._http = http_request or _default_http_request
        self._supports_ext_bb: bool | None = None

    @property
    def supports_external_blocked_by(self) -> bool:
        if self._supports_ext_bb is None:
            status, doc = self._http("GET", f"{self.api_url}/openapi.json", None)
            if status == 200 and isinstance(doc, Mapping):
                schemas = (doc.get("components") or {}).get("schemas") or {}
                create_props = (schemas.get("TicketCreate") or {}).get("properties") or {}
                update_props = (schemas.get("TicketUpdate") or {}).get("properties") or {}
                self._supports_ext_bb = (
                    "external_blocked_by" in create_props
                    and "external_blocked_by" in update_props
                )
            else:
                self._supports_ext_bb = False
        return self._supports_ext_bb

    def find_by_dedupe_label(self, dedupe_label: str) -> list[dict[str, Any]]:
        url = (
            f"{self.api_url}/tickets?sprint=all&view=full"
            f"&label={quote(dedupe_label, safe='')}&limit=50"
        )
        status, doc = self._http("GET", url, None)
        if status != 200 or not isinstance(doc, list):
            raise RuntimeError(f"http_list_tickets_failed:{status}:{doc}")
        matches = [
            _ticket_to_dict(row)
            for row in doc
            if isinstance(row, Mapping)
            and dedupe_label in [str(x) for x in (row.get("labels") or [])]
        ]
        matches.sort(key=lambda row: (str(row.get("created_at") or ""), str(row.get("id") or "")))
        return matches

    def create_ticket(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        existing_before = self.find_by_dedupe_label(f"dedupe:{payload['dedupe_key']}")
        body = {
            "name": payload["name"],
            "priority": payload.get("priority") or "normal",
            "sprint": payload.get("sprint") or "current",
            "description": payload.get("description"),
            "acceptance_criteria": payload.get("acceptance_criteria") or [],
            "labels": payload.get("labels") or [],
            "dedupe_key": payload["dedupe_key"],
            "source": payload.get("source"),
        }
        if self.supports_external_blocked_by:
            body["external_blocked_by"] = payload.get("external_blocked_by") or []
        status, doc = self._http("POST", f"{self.api_url}/tickets", body)
        if status not in (200, 201) or not isinstance(doc, Mapping):
            raise RuntimeError(f"http_create_ticket_failed:{status}:{doc}")
        return _ticket_to_dict(doc), not bool(existing_before)

    def update_ticket(
        self,
        ticket_id: str,
        updates: dict[str, Any],
        *,
        actor: str,
        reason: str,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"actor": actor, "reason": reason}
        for key in (
            "status",
            "blocked_by",
            "acceptance_criteria",
            "description",
            "labels",
            "name",
            "priority",
        ):
            if key in updates:
                body[key] = updates[key]
        if self.supports_external_blocked_by and "external_blocked_by" in updates:
            body["external_blocked_by"] = updates["external_blocked_by"]
        status, doc = self._http("PATCH", f"{self.api_url}/tickets/{quote(ticket_id, safe='')}", body)
        if status != 200 or not isinstance(doc, Mapping):
            raise RuntimeError(f"http_update_ticket_failed:{ticket_id}:{status}:{doc}")
        return _ticket_to_dict(doc)


def _open_adapter(
    *,
    target_planfile: str | Path | None = None,
    target_api_url: str | None = None,
    http_request: HttpRequestFn | None = None,
) -> _LocalTargetAdapter | _HttpTargetAdapter:
    if bool(target_planfile) == bool(target_api_url):
        raise ValueError("specify exactly one of target_planfile or target_api_url")
    if target_api_url is not None:
        return _HttpTargetAdapter(target_api_url, http_request=http_request)
    assert target_planfile is not None
    return _LocalTargetAdapter(target_planfile)


def _resolve_source_records(
    ticket_specs: list[dict[str, Any]],
    edges: list[tuple[str, str]],
    *,
    workspace_root: str | Path | None,
    store_map: Mapping[str, Path | str] | None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    from planfile import Planfile
    from planfile.core.claim_receipts import authoritative_store_identity

    graph = (
        evaluate_cross_store_graph(edges, workspace_root=workspace_root, store_map=store_map)
        if edges
        else {
            "schema": "planfile.cross-store-readiness/v1",
            "ok": True,
            "has_cycles": False,
            "cycles": [],
            "executors_invoked": 0,
            "summary": {
                "total_nodes": 0,
                "total_edges": 0,
                "local_edges": 0,
                "external_edges": 0,
                "satisfied_edges": 0,
                "unsatisfied_edges": 0,
                "ready_open_nodes": 0,
                "held_open_nodes": 0,
                "unavailable_stores": [],
            },
            "ready_nodes": [],
            "held_nodes": [],
            "nodes": {},
            "edges": [],
        }
    )

    store_cache: dict[Path, Planfile] = {}
    origin_slug_cache: dict[str, Path] = {}
    records: dict[str, dict[str, Any]] = {}

    for spec in ticket_specs:
        ref: QualifiedTicketRef = spec["ref"]
        store_dir, err = resolve_qualified_store_dir(
            ref,
            workspace_root=workspace_root,
            store_map=store_map,
            origin_slug_cache=origin_slug_cache,
        )
        if store_dir is None:
            records[ref.canonical] = {
                "spec": spec,
                "ref": ref,
                "observable": False,
                "found": False,
                "store_identity": None,
                "source_ticket": None,
                "node": graph["nodes"].get(ref.canonical),
                "error": err or f"cross_store_unavailable:{ref.canonical}",
            }
            continue

        pf = store_cache.get(store_dir)
        if pf is None:
            pf = Planfile(str(store_dir))
            store_cache[store_dir] = pf
        store_identity = authoritative_store_identity(pf.store)
        source_ticket = pf.get_ticket(ref.ticket_id)
        if source_ticket is None:
            records[ref.canonical] = {
                "spec": spec,
                "ref": ref,
                "observable": True,
                "found": False,
                "store_identity": store_identity,
                "source_ticket": None,
                "node": graph["nodes"].get(ref.canonical),
                "error": f"cross_store_ticket_missing:{ref.canonical}",
            }
            continue

        src_dict = _ticket_to_dict(source_ticket)
        node = graph["nodes"].get(ref.canonical)
        if node is None:
            local_unsat: list[str] = []
            local_missing: list[str] = []
            for local_id in src_dict["blocked_by"]:
                dep_t = pf.get_ticket(local_id)
                if dep_t is None:
                    local_missing.append(local_id)
                elif _norm_status(dep_t.status) not in _SATISFIED_STATUSES:
                    local_unsat.append(local_id)
            ext_unsat: list[str] = []
            ext_unavail: list[str] = []
            for ext_raw in src_dict["external_blocked_by"]:
                ext_ref = parse_qualified_ticket_ref(ext_raw)
                sub_graph = evaluate_cross_store_graph(
                    [(ref.canonical, ext_ref.canonical)],
                    workspace_root=workspace_root,
                    store_map=store_map,
                )
                sub_node = sub_graph["nodes"].get(ref.canonical) or {}
                ext_unsat.extend(sub_node.get("external_blocked_by_unsatisfied") or [])
                ext_unavail.extend(sub_node.get("external_stores_unavailable") or [])
            is_ready = bool(
                src_dict["status"] == "open"
                and not local_unsat
                and not local_missing
                and not ext_unsat
                and not ext_unavail
            )
            node = {
                "ref": ref.canonical,
                "status": src_dict["status"],
                "local_blocked_by_unsatisfied": local_unsat,
                "local_blocked_by_missing": local_missing,
                "external_blocked_by_unsatisfied": ext_unsat,
                "external_stores_unavailable": ext_unavail,
                "ready": is_ready,
            }

        records[ref.canonical] = {
            "spec": spec,
            "ref": ref,
            "observable": True,
            "found": True,
            "store_identity": store_identity,
            "source_ticket": src_dict,
            "node": node,
            "error": None,
        }

    return graph, records


def _compute_effective_stage(src_dict: dict[str, Any], node: Mapping[str, Any]) -> tuple[str, str]:
    src_status = src_dict["status"]
    if src_status == "done":
        return "done", "satisfied"
    if src_status == "canceled":
        return "canceled", "satisfied"
    has_blocker = bool(
        src_status == "blocked"
        or node.get("local_blocked_by_unsatisfied")
        or node.get("local_blocked_by_missing")
        or node.get("external_blocked_by_unsatisfied")
        or node.get("external_stores_unavailable")
    )
    if has_blocker or not node.get("ready", False):
        return "blocked", "held"
    return "open", "ready"


def _desired_labels(
    ref: QualifiedTicketRef,
    store_identity: str,
    src_labels: list[str],
    dedupe_label: str,
    group_label: str | None,
) -> list[str]:
    ordered: list[str] = []
    for lbl in src_labels:
        if lbl.startswith("dedupe:") or lbl.startswith("cross-store-"):
            continue
        if lbl not in ordered:
            ordered.append(lbl)
    extras = [
        *( [group_label] if group_label else [] ),
        f"cross-store-ref:{ref.canonical}",
        f"cross-store-repo:{ref.store_key}",
        f"cross-store-store:{store_identity}",
        f"cross-store-source-id:{ref.ticket_id}",
        dedupe_label,
    ]
    for lbl in extras:
        if lbl and lbl not in ordered:
            ordered.append(lbl)
    return ordered


def _declared_dependencies(spec: Mapping[str, Any], src_dict: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    ref: QualifiedTicketRef = spec["ref"]
    ext_deps = sorted(
        set(spec["declared_external_blocked_by"])
        | set(src_dict.get("external_blocked_by") or [])
    )
    local_deps = sorted(
        set(spec["declared_local_blocked_by"])
        | set(src_dict.get("blocked_by") or [])
    )
    all_qualified = sorted(set(ext_deps) | {f"{ref.store_key}:{lid}" for lid in local_deps})
    return ext_deps, local_deps, all_qualified


def sync_cross_store_projections(
    specs: Any,
    *,
    target_planfile: str | Path | None = None,
    target_api_url: str | None = None,
    workspace_root: str | Path | None = None,
    store_map: Mapping[str, Path | str] | None = None,
    group_label: str | None = None,
    actor: str = "planfile.cross_store_projection",
    apply: bool = False,
    http_request: HttpRequestFn | None = None,
) -> dict[str, Any]:
    """Idempotently project qualified source tickets into a central queue store."""
    from planfile import __version__

    ticket_specs, edges = normalize_projection_specs(specs)
    adapter = _open_adapter(
        target_planfile=target_planfile,
        target_api_url=target_api_url,
        http_request=http_request,
    )
    graph, records = _resolve_source_records(
        ticket_specs,
        edges,
        workspace_root=workspace_root,
        store_map=store_map,
    )

    if graph.get("has_cycles"):
        raise ValueError(f"cross_store_dependency_cycle:{graph['cycles']}")
    missing_or_unavail = [
        rec["error"]
        for rec in records.values()
        if not rec["observable"] or not rec["found"]
    ]
    if apply and missing_or_unavail:
        raise ValueError("; ".join(str(x) for x in missing_or_unavail))

    plans: list[dict[str, Any]] = []
    target_id_by_ref: dict[str, str] = {}
    existing_by_ref: dict[str, dict[str, Any] | None] = {}
    created_count = 0
    reused_count = 0
    updated_count = 0
    unchanged_count = 0
    duplicate_count = 0

    for spec in ticket_specs:
        ref: QualifiedTicketRef = spec["ref"]
        rec = records[ref.canonical]
        if not rec["observable"] or not rec["found"]:
            plans.append({"ref": ref.canonical, "error": rec["error"], "action": "unavailable"})
            continue

        store_identity = rec["store_identity"]
        src_dict = rec["source_ticket"]
        node = rec["node"]
        dedupe_key = build_projection_dedupe_key(ref, store_identity)
        dedupe_label = f"dedupe:{dedupe_key}"
        ext_deps, local_deps, all_deps = _declared_dependencies(spec, src_dict)
        eff_status, stage_state = _compute_effective_stage(src_dict, node)
        desired_labels = _desired_labels(
            ref, store_identity, src_dict["labels"], dedupe_label, group_label
        )
        source_payload = {
            "tool": PROJECTION_SOURCE_TOOL,
            "version": __version__,
            "context": {
                "schema": CROSS_STORE_BINDING_SCHEMA,
                "repository": ref.repository,
                "store_key": ref.store_key,
                "store_identity": store_identity,
                "source_ticket_id": ref.ticket_id,
                "source_ref": ref.canonical,
                "source_status": src_dict["status"],
                "source_blocked_by": local_deps,
                "source_external_blocked_by": ext_deps,
                "declared_dependencies": all_deps,
                "source_labels": list(src_dict["labels"]),
            },
        }
        matches = adapter.find_by_dedupe_label(dedupe_label)
        if len(matches) > 1:
            duplicate_count += len(matches) - 1
        existing = matches[0] if matches else None

        if apply:
            if existing is None:
                target_ticket, was_created = adapter.create_ticket(
                    {
                        "name": src_dict["name"],
                        "priority": src_dict["priority"],
                        "sprint": "current",
                        "description": src_dict.get("description"),
                        "acceptance_criteria": src_dict["acceptance_criteria"],
                        "labels": desired_labels,
                        "external_blocked_by": ext_deps,
                        "dedupe_key": dedupe_key,
                        "source": source_payload,
                    }
                )
                created_count += 1 if was_created else 0
                reused_count += 0 if was_created else 1
                action = "created" if was_created else "reused"
            else:
                target_ticket = existing
                reused_count += 1
                action = "reused"
            target_id_by_ref[ref.canonical] = str(target_ticket["id"])
            existing_by_ref[ref.canonical] = target_ticket
        else:
            if existing is not None:
                target_id_by_ref[ref.canonical] = str(existing["id"])
            existing_by_ref[ref.canonical] = existing
            action = "would_create" if existing is None else "existing"

        plans.append(
            {
                "ref": ref.canonical,
                "store_key": ref.store_key,
                "store_identity": store_identity,
                "source_ticket_id": ref.ticket_id,
                "dedupe_key": dedupe_key,
                "source_status": src_dict["status"],
                "effective_status": eff_status,
                "stage_state": stage_state,
                "name": src_dict["name"],
                "priority": src_dict["priority"],
                "description": src_dict.get("description"),
                "acceptance_criteria": src_dict["acceptance_criteria"],
                "desired_labels": desired_labels,
                "declared_dependencies": all_deps,
                "external_blocked_by": ext_deps,
                "initial_action": action,
            }
        )

    items: list[dict[str, Any]] = []
    for plan in plans:
        if plan.get("error"):
            items.append(plan)
            continue

        ref_str = plan["ref"]
        current = existing_by_ref.get(ref_str)
        target_id = target_id_by_ref.get(ref_str)
        mapped_bb = sorted(
            {
                target_id_by_ref[dep]
                for dep in plan["declared_dependencies"]
                if dep in target_id_by_ref and target_id_by_ref[dep] != target_id
            }
        )
        updates: dict[str, Any] = {}
        if current is None:
            updates["status"] = plan["effective_status"]
            updates["blocked_by"] = mapped_bb
        else:
            if current["status"] != plan["effective_status"]:
                updates["status"] = plan["effective_status"]
            if sorted(current["blocked_by"]) != mapped_bb:
                updates["blocked_by"] = mapped_bb
            if current.get("name") != plan["name"]:
                updates["name"] = plan["name"]
            if current["priority"] != plan["priority"]:
                updates["priority"] = plan["priority"]
            if current.get("description") != plan["description"]:
                updates["description"] = plan["description"]
            if current["acceptance_criteria"] != plan["acceptance_criteria"]:
                updates["acceptance_criteria"] = plan["acceptance_criteria"]
            if current["labels"] != plan["desired_labels"]:
                updates["labels"] = plan["desired_labels"]
            if adapter.supports_external_blocked_by and sorted(
                current.get("external_blocked_by") or []
            ) != sorted(plan["external_blocked_by"]):
                updates["external_blocked_by"] = plan["external_blocked_by"]

        if apply:
            assert target_id is not None
            if updates:
                updated_ticket = adapter.update_ticket(
                    target_id,
                    updates,
                    actor=actor,
                    reason=f"cross_store_projection_sync:{plan['effective_status']}",
                )
                updated_count += 1
                action = (
                    "created"
                    if plan["initial_action"] == "created"
                    else "updated"
                )
            else:
                updated_ticket = current
                unchanged_count += 1
                action = (
                    "created"
                    if plan["initial_action"] == "created"
                    else "unchanged"
                )
            assert updated_ticket is not None
            items.append(
                {
                    "ref": ref_str,
                    "store_key": plan["store_key"],
                    "store_identity": plan["store_identity"],
                    "source_ticket_id": plan["source_ticket_id"],
                    "target_ticket_id": str(updated_ticket["id"]),
                    "dedupe_key": plan["dedupe_key"],
                    "source_status": plan["source_status"],
                    "target_status": updated_ticket["status"],
                    "stage_state": plan["stage_state"],
                    "mapped_blocked_by": updated_ticket["blocked_by"],
                    "action": action,
                    "updated_fields": sorted(updates.keys()),
                }
            )
        else:
            dry_action = (
                "would_create"
                if current is None
                else ("would_update" if updates else "unchanged")
            )
            items.append(
                {
                    "ref": ref_str,
                    "store_key": plan["store_key"],
                    "store_identity": plan["store_identity"],
                    "source_ticket_id": plan["source_ticket_id"],
                    "target_ticket_id": target_id,
                    "dedupe_key": plan["dedupe_key"],
                    "source_status": plan["source_status"],
                    "effective_status": plan["effective_status"],
                    "stage_state": plan["stage_state"],
                    "mapped_blocked_by": mapped_bb,
                    "action": dry_action,
                    "planned_updates": sorted(updates.keys()),
                }
            )

    ready_count = sum(1 for it in items if it.get("stage_state") == "ready")
    held_count = sum(1 for it in items if it.get("stage_state") == "held")
    satisfied_count = sum(1 for it in items if it.get("stage_state") == "satisfied")

    return {
        "schema": CROSS_STORE_PROJECTION_SCHEMA,
        "mode": "apply" if apply else "dry-run",
        "ok": not missing_or_unavail and duplicate_count == 0,
        "executors_invoked": 0,
        "summary": {
            "total_tickets": len(items),
            "created": created_count,
            "reused": reused_count,
            "updated": updated_count,
            "unchanged": unchanged_count,
            "duplicates": duplicate_count,
            "ready_count": ready_count,
            "held_count": held_count,
            "satisfied_count": satisfied_count,
        },
        "readiness_summary": graph["summary"],
        "items": items,
    }


def _extract_binding_context(target: Mapping[str, Any]) -> dict[str, Any]:
    src = target.get("source")
    ctx = src.get("context") if isinstance(src, Mapping) else None
    if isinstance(ctx, Mapping):
        return dict(ctx)
    labels = [str(x) for x in (target.get("labels") or [])]
    extracted: dict[str, Any] = {}
    for lbl in labels:
        if lbl.startswith("cross-store-ref:"):
            extracted["source_ref"] = lbl.split(":", 1)[1]
        elif lbl.startswith("cross-store-repo:"):
            extracted["repository"] = lbl.split(":", 1)[1]
        elif lbl.startswith("cross-store-store:"):
            extracted["store_identity"] = lbl.split(":", 1)[1]
        elif lbl.startswith("cross-store-source-id:"):
            extracted["source_ticket_id"] = lbl.split(":", 1)[1]
    return extracted


def inspect_cross_store_queue(
    specs: Any,
    *,
    target_planfile: str | Path | None = None,
    target_api_url: str | None = None,
    workspace_root: str | Path | None = None,
    store_map: Mapping[str, Path | str] | None = None,
    http_request: HttpRequestFn | None = None,
) -> dict[str, Any]:
    """Inspect projected queue state against source stores and report missing bindings/deps."""
    ticket_specs, edges = normalize_projection_specs(specs)
    adapter = _open_adapter(
        target_planfile=target_planfile,
        target_api_url=target_api_url,
        http_request=http_request,
    )
    graph, records = _resolve_source_records(
        ticket_specs,
        edges,
        workspace_root=workspace_root,
        store_map=store_map,
    )

    matches_by_ref: dict[str, list[dict[str, Any]]] = {}
    target_id_by_ref: dict[str, str] = {}

    for spec in ticket_specs:
        ref: QualifiedTicketRef = spec["ref"]
        rec = records[ref.canonical]
        if not rec["observable"] or not rec["found"]:
            matches_by_ref[ref.canonical] = []
            continue
        dedupe_label = f"dedupe:{build_projection_dedupe_key(ref, rec['store_identity'])}"
        matches = adapter.find_by_dedupe_label(dedupe_label)
        matches_by_ref[ref.canonical] = matches
        if matches:
            target_id_by_ref[ref.canonical] = str(matches[0]["id"])

    items: list[dict[str, Any]] = []
    ready_count = 0
    held_count = 0
    satisfied_count = 0
    mismatch_count = 0

    for spec in ticket_specs:
        ref = spec["ref"]
        rec = records[ref.canonical]
        missing_qual: list[str] = []
        missing_deps: list[str] = []

        if not rec["observable"] or not rec["found"]:
            missing_qual.append(str(rec["error"] or f"source_unavailable:{ref.canonical}"))
            mismatch_count += 1
            items.append(
                {
                    "ref": ref.canonical,
                    "source_matches_target": False,
                    "criteria_matches": False,
                    "status_aligned": False,
                    "duplicate_count": 0,
                    "stage_state": "held",
                    "missing_qualification": missing_qual,
                    "missing_dependencies": missing_deps,
                }
            )
            continue

        store_identity = rec["store_identity"]
        src_dict = rec["source_ticket"]
        node = rec["node"]
        eff_status, stage_state = _compute_effective_stage(src_dict, node)
        if stage_state == "ready":
            ready_count += 1
        elif stage_state == "satisfied":
            satisfied_count += 1
        else:
            held_count += 1

        ext_deps, local_deps, all_deps = _declared_dependencies(spec, src_dict)
        for dep in ext_deps:
            if dep not in src_dict["external_blocked_by"]:
                missing_deps.append(f"source_missing_external_blocked_by:{dep}")
        for local_id in local_deps:
            if local_id not in src_dict["blocked_by"]:
                missing_deps.append(f"source_missing_blocked_by:{local_id}")

        matches = matches_by_ref.get(ref.canonical, [])
        dup_count = max(0, len(matches) - 1)
        if dup_count:
            missing_qual.append(f"duplicate_projection:{len(matches)}")

        target = matches[0] if matches else None
        if target is None:
            missing_qual.append("not_projected")
            criteria_ok = False
            status_ok = False
            source_ok = False
        else:
            ctx = _extract_binding_context(target)
            labels = set(target["labels"])
            if ctx.get("store_identity") != store_identity or f"cross-store-store:{store_identity}" not in labels:
                missing_qual.append("store_identity_mismatch")
            if ref.repository and (ctx.get("repository") != ref.repository or f"cross-store-repo:{ref.store_key}" not in labels):
                missing_qual.append("repository_mismatch")
            if ctx.get("source_ticket_id") != ref.ticket_id or f"cross-store-source-id:{ref.ticket_id}" not in labels:
                missing_qual.append("source_ticket_id_mismatch")

            criteria_ok = (
                target.get("name") == src_dict["name"]
                and target["acceptance_criteria"] == src_dict["acceptance_criteria"]
            )
            if not criteria_ok:
                missing_qual.append("criteria_or_name_mismatch")
            status_ok = target["status"] == eff_status
            if not status_ok:
                missing_qual.append(f"status_mismatch:{target['status']}!={eff_status}")

            target_id = str(target["id"])
            expected_mapped_bb = sorted(
                {
                    target_id_by_ref[dep]
                    for dep in all_deps
                    if dep in target_id_by_ref and target_id_by_ref[dep] != target_id
                }
            )
            target_bb = set(target["blocked_by"])
            for dep_tid in expected_mapped_bb:
                if dep_tid not in target_bb:
                    missing_deps.append(f"target_missing_blocked_by:{dep_tid}")

            source_ok = not missing_qual and criteria_ok and status_ok

        if missing_qual or missing_deps or not source_ok:
            mismatch_count += 1

        items.append(
            {
                "ref": ref.canonical,
                "store_key": ref.store_key,
                "store_identity": store_identity,
                "source_ticket_id": ref.ticket_id,
                "target_ticket_id": str(target["id"]) if target is not None else None,
                "source_status": src_dict["status"],
                "expected_target_status": eff_status,
                "target_status": target["status"] if target is not None else None,
                "stage_state": stage_state,
                "source_matches_target": source_ok,
                "criteria_matches": criteria_ok,
                "status_aligned": status_ok,
                "duplicate_count": dup_count,
                "missing_qualification": missing_qual,
                "missing_dependencies": missing_deps,
            }
        )

    return {
        "schema": CROSS_STORE_QUEUE_DIAGNOSTICS_SCHEMA,
        "ok": mismatch_count == 0 and not graph.get("has_cycles"),
        "executors_invoked": 0,
        "summary": {
            "total_tickets": len(items),
            "ready_count": ready_count,
            "held_count": held_count,
            "satisfied_count": satisfied_count,
            "mismatch_count": mismatch_count,
        },
        "readiness_summary": graph["summary"],
        "items": items,
    }


__all__ = [
    "CROSS_STORE_BINDING_SCHEMA",
    "CROSS_STORE_PROJECTION_SCHEMA",
    "CROSS_STORE_QUEUE_DIAGNOSTICS_SCHEMA",
    "PROJECTION_SOURCE_TOOL",
    "build_projection_dedupe_key",
    "inspect_cross_store_queue",
    "normalize_projection_specs",
    "sync_cross_store_projections",
]
