"""Qualified cross-store dependency references and read-only readiness evaluation."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

CROSS_STORE_READINESS_SCHEMA = "planfile.cross-store-readiness/v1"
SATISFIED_CROSS_STORE_STATUSES: frozenset[str] = frozenset({"done", "canceled"})

_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_TICKET_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*-\d+$")
_WORKSPACE_PREFIX = "workspace:"


def _normalize_status(raw: Any) -> str:
    value = raw.value if hasattr(raw, "value") else str(raw or "")
    lowered = value.strip().lower()
    if lowered == "cancelled":
        return "canceled"
    if lowered in {"completed", "closed", "resolved"}:
        return "done"
    return lowered


def _normalize_workspace_path(raw_path: str) -> str:
    if not raw_path or not raw_path.startswith("/") or "\\" in raw_path or "\x00" in raw_path:
        raise ValueError(f"invalid_cross_store_workspace:{raw_path}")
    if ".." in Path(raw_path).parts:
        raise ValueError(f"invalid_cross_store_workspace:{raw_path}")
    if raw_path != "/":
        trimmed = raw_path.rstrip("/")
        return trimmed or "/"
    return "/"


def _validate_ticket_id(ticket_id: str, raw: object) -> str:
    if not ticket_id or not _TICKET_ID_RE.fullmatch(ticket_id):
        raise ValueError(f"invalid_cross_store_ticket_id:{raw}")
    return ticket_id


@dataclass(frozen=True)
class QualifiedTicketRef:
    """Canonical repository- or workspace-qualified reference to a Planfile ticket."""

    kind: Literal["repository", "workspace"]
    store_key: str
    repository: str | None
    workspace_path: str | None
    ticket_id: str
    canonical: str


@dataclass(frozen=True)
class QualifiedTicketObservation:
    """Read-only status observation of one qualified ticket across Planfile stores."""

    ref: QualifiedTicketRef
    store_path: str | None
    store_identity: str | None
    observable: bool
    found: bool
    status: str | None
    sprint: str | None
    satisfied: bool
    has_delivery_evidence: bool
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref.canonical,
            "kind": self.ref.kind,
            "store_key": self.ref.store_key,
            "repository": self.ref.repository,
            "workspace_path": self.ref.workspace_path,
            "ticket_id": self.ref.ticket_id,
            "store_path": self.store_path,
            "store_identity": self.store_identity,
            "observable": self.observable,
            "found": self.found,
            "status": self.status,
            "sprint": self.sprint,
            "satisfied": self.satisfied,
            "has_delivery_evidence": self.has_delivery_evidence,
            "error": self.error,
        }


def parse_qualified_ticket_ref(raw: object) -> QualifiedTicketRef:
    """Parse ``<owner>/<repo>:<TICKET_ID>`` or ``workspace:<ABS_PATH>:<TICKET_ID>``."""

    if not isinstance(raw, str):
        raise ValueError(f"invalid_cross_store_ref:{raw}")
    text = raw.strip()
    if not text or any(ch.isspace() for ch in text):
        raise ValueError(f"invalid_cross_store_ref:{raw}")
    if ":" not in text:
        raise ValueError(f"unqualified_cross_store_ref:{raw}")

    if text.startswith(_WORKSPACE_PREFIX):
        rest = text[len(_WORKSPACE_PREFIX) :]
        if ":" not in rest:
            raise ValueError(f"invalid_cross_store_ref:{raw}")
        raw_path, ticket_id = rest.rsplit(":", 1)
        norm_path = _normalize_workspace_path(raw_path)
        valid_id = _validate_ticket_id(ticket_id, raw)
        store_key = f"{_WORKSPACE_PREFIX}{norm_path}"
        return QualifiedTicketRef(
            kind="workspace",
            store_key=store_key,
            repository=None,
            workspace_path=norm_path,
            ticket_id=valid_id,
            canonical=f"{store_key}:{valid_id}",
        )

    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"invalid_cross_store_ref:{raw}")
    repo_part, ticket_id = parts
    segments = repo_part.split("/")
    if not _REPO_SLUG_RE.fullmatch(repo_part) or any(seg in {".", ".."} for seg in segments):
        raise ValueError(f"invalid_cross_store_repo:{raw}")
    repo_slug = repo_part.lower()
    valid_id = _validate_ticket_id(ticket_id, raw)
    return QualifiedTicketRef(
        kind="repository",
        store_key=repo_slug,
        repository=repo_slug,
        workspace_path=None,
        ticket_id=valid_id,
        canonical=f"{repo_slug}:{valid_id}",
    )


def normalize_external_blocked_by(values: Sequence[object] | None) -> list[str]:
    """Validate and deduplicate qualified cross-store dependencies, preserving order."""

    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ValueError("external_blocked_by must be a list of qualified ticket refs")
    result: list[str] = []
    seen: set[str] = set()
    for item in values:
        ref = parse_qualified_ticket_ref(item)
        if ref.canonical not in seen:
            seen.add(ref.canonical)
            result.append(ref.canonical)
    return result


def _valid_store_dir(path: Path) -> bool:
    if path.is_symlink() or not path.is_dir():
        return False
    pf_dir = path / ".planfile"
    return pf_dir.is_dir() and not pf_dir.is_symlink()


def _lightweight_origin_slug(repo_dir: Path) -> str | None:
    if not (repo_dir / ".git").exists():
        return None
    from planfile.reconcile import _parse_origin_slug

    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CEILING_DIRECTORIES"] = str(repo_dir.resolve().parent)
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
            timeout=5.0,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return _parse_origin_slug(proc.stdout)


def _lookup_store_map(
    store_key: str,
    store_map: Mapping[str, Path | str] | None,
) -> Path | None:
    if not store_map:
        return None
    if store_key in store_map:
        return Path(store_map[store_key])
    lowered = store_key.lower()
    for key, val in store_map.items():
        if str(key).strip().lower() == lowered:
            return Path(val)
    return None


def _ensure_origin_slug_cache(
    ws_resolved: Path,
    origin_slug_cache: MutableMapping[str, Path] | None,
) -> MutableMapping[str, Path]:
    if origin_slug_cache is not None and "__scanned__" in origin_slug_cache:
        return origin_slug_cache
    cache: MutableMapping[str, Path] = origin_slug_cache if origin_slug_cache is not None else {}
    from planfile.reconcile import discover_planfile_repositories

    for repo_dir in discover_planfile_repositories(ws_resolved, max_depth=2):
        slug = _lightweight_origin_slug(repo_dir)
        if slug and slug not in cache:
            cache[slug] = repo_dir.resolve()
    cache["__scanned__"] = ws_resolved
    return cache


def resolve_qualified_store_dir(
    ref: QualifiedTicketRef,
    *,
    workspace_root: str | Path | None = None,
    store_map: Mapping[str, Path | str] | None = None,
    slug_index: Mapping[str, Path] | Callable[[], Mapping[str, Path]] | None = None,
    origin_slug_cache: MutableMapping[str, Path] | None = None,
) -> tuple[Path | None, str | None]:
    """Resolve the owning local directory containing ``.planfile`` without mutating state."""

    mapped = _lookup_store_map(ref.store_key, store_map)
    if mapped is not None:
        resolved_map = mapped.resolve() if mapped.exists() else mapped
        if _valid_store_dir(resolved_map):
            return resolved_map, None
        return None, f"cross_store_unavailable:{ref.canonical}"

    ws_root_path = Path(workspace_root) if workspace_root is not None else None
    ws_resolved = (
        ws_root_path.resolve()
        if ws_root_path is not None and not ws_root_path.is_symlink() and ws_root_path.exists()
        else None
    )

    if ref.kind == "workspace":
        assert ref.workspace_path is not None
        ws_target = Path(ref.workspace_path)
        if not ws_target.exists():
            return None, f"cross_store_unavailable:{ref.canonical}"
        resolved_target = ws_target.resolve()
        if ws_resolved is not None and not (
            resolved_target == ws_resolved or resolved_target.is_relative_to(ws_resolved)
        ):
            return None, f"cross_store_unavailable:{ref.canonical}"
        if _valid_store_dir(resolved_target):
            return resolved_target, None
        return None, f"cross_store_unavailable:{ref.canonical}"

    assert ref.repository is not None
    if ws_resolved is not None:
        owner, repo = ref.repository.split("/", 1)
        for candidate in (ws_resolved / owner / repo, ws_resolved / repo):
            if not candidate.exists():
                continue
            resolved_cand = candidate.resolve()
            if not resolved_cand.is_relative_to(ws_resolved):
                continue
            if not _valid_store_dir(resolved_cand):
                continue
            slug = _lightweight_origin_slug(resolved_cand)
            if slug in {None, ref.repository}:
                return resolved_cand, None

    if isinstance(slug_index, Mapping) and ref.repository in slug_index:
        idx_path = Path(slug_index[ref.repository]).resolve()
        if _valid_store_dir(idx_path):
            return idx_path, None

    if ws_resolved is not None:
        scanned = _ensure_origin_slug_cache(ws_resolved, origin_slug_cache)
        matched = scanned.get(ref.repository)
        if matched is not None and _valid_store_dir(matched):
            return matched, None
    elif callable(slug_index):
        resolved_index = slug_index()
        if ref.repository in resolved_index:
            idx_path = Path(resolved_index[ref.repository]).resolve()
            if _valid_store_dir(idx_path):
                return idx_path, None

    return None, f"cross_store_unavailable:{ref.canonical}"


def _open_cached_store(
    store_dir: Path,
    store_cache: MutableMapping[Path, Any] | None,
) -> Any:
    if store_cache is not None and store_dir in store_cache:
        return store_cache[store_dir]
    from planfile import Planfile

    pf = Planfile(str(store_dir))
    if store_cache is not None:
        store_cache[store_dir] = pf
    return pf


def resolve_qualified_ticket(
    raw_ref: QualifiedTicketRef | str,
    *,
    workspace_root: str | Path | None = None,
    store_map: Mapping[str, Path | str] | None = None,
    slug_index: Mapping[str, Path] | Callable[[], Mapping[str, Path]] | None = None,
    store_cache: MutableMapping[Path, Any] | None = None,
    origin_slug_cache: MutableMapping[str, Path] | None = None,
) -> QualifiedTicketObservation:
    """Resolve and inspect one qualified ticket reference in read-only mode."""

    ref = (
        raw_ref
        if isinstance(raw_ref, QualifiedTicketRef)
        else parse_qualified_ticket_ref(raw_ref)
    )
    store_dir, err = resolve_qualified_store_dir(
        ref,
        workspace_root=workspace_root,
        store_map=store_map,
        slug_index=slug_index,
        origin_slug_cache=origin_slug_cache,
    )
    if store_dir is None:
        return QualifiedTicketObservation(
            ref=ref,
            store_path=None,
            store_identity=None,
            observable=False,
            found=False,
            status=None,
            sprint=None,
            satisfied=False,
            has_delivery_evidence=False,
            error=err or f"cross_store_unavailable:{ref.canonical}",
        )

    from planfile.core.claim_receipts import authoritative_store_identity

    pf = _open_cached_store(store_dir, store_cache)
    store_identity = authoritative_store_identity(pf.store)
    ticket = pf.get_ticket(ref.ticket_id)
    if ticket is None:
        return QualifiedTicketObservation(
            ref=ref,
            store_path=str(store_dir),
            store_identity=store_identity,
            observable=True,
            found=False,
            status=None,
            sprint=None,
            satisfied=False,
            has_delivery_evidence=False,
            error=f"cross_store_ticket_missing:{ref.canonical}",
        )

    norm_status = _normalize_status(ticket.status)
    outputs = ticket.outputs
    has_evidence = bool(
        outputs is not None
        and (outputs.completion_receipt is not None or bool(outputs.notes))
    )
    return QualifiedTicketObservation(
        ref=ref,
        store_path=str(store_dir),
        store_identity=store_identity,
        observable=True,
        found=True,
        status=norm_status,
        sprint=ticket.sprint,
        satisfied=norm_status in SATISFIED_CROSS_STORE_STATUSES,
        has_delivery_evidence=has_evidence,
        error=None,
    )


def _find_cycles(nodes: list[str], adj: Mapping[str, list[str]]) -> tuple[list[list[str]], set[str]]:
    """Deterministic 3-color DFS returning unique normalized cycles and cycle nodes."""

    state: dict[str, int] = {}
    stack: list[str] = []
    seen_cycles: dict[tuple[str, ...], list[str]] = {}
    cycle_nodes: set[str] = set()

    def _visit(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(set(adj.get(node, []))):
            nxt_state = state.get(nxt, 0)
            if nxt_state == 0:
                _visit(nxt)
            elif nxt_state == 1:
                idx = stack.index(nxt)
                cycle = stack[idx:]
                cycle_nodes.update(cycle)
                min_pos = min(range(len(cycle)), key=cycle.__getitem__)
                rotated = cycle[min_pos:] + cycle[:min_pos]
                key = tuple(rotated)
                if key not in seen_cycles:
                    seen_cycles[key] = [*rotated, rotated[0]]
        stack.pop()
        state[node] = 2

    for root in sorted(nodes):
        if state.get(root, 0) == 0:
            _visit(root)

    ordered = [seen_cycles[k] for k in sorted(seen_cycles)]
    return ordered, cycle_nodes


def evaluate_cross_store_graph(
    edges: Sequence[tuple[str, str] | Mapping[str, Any]],
    *,
    workspace_root: str | Path | None = None,
    store_map: Mapping[str, Path | str] | None = None,
) -> dict[str, Any]:
    """Read-only evaluation of a cross-store Planfile dependency graph.

    Never invokes source executors or mutates any Planfile store.
    """

    parsed_edges: list[tuple[QualifiedTicketRef, QualifiedTicketRef]] = []
    seen_pairs: set[tuple[str, str]] = set()
    node_refs: dict[str, QualifiedTicketRef] = {}

    for item in edges:
        if isinstance(item, Mapping):
            raw_dep = item.get("dependent")
            raw_prereq = item.get("prerequisite")
        elif isinstance(item, tuple) and len(item) == 2:
            raw_dep, raw_prereq = item
        else:
            raise ValueError(f"invalid_cross_store_edge:{item}")
        dep_ref = parse_qualified_ticket_ref(raw_dep)
        prereq_ref = parse_qualified_ticket_ref(raw_prereq)
        node_refs[dep_ref.canonical] = dep_ref
        node_refs[prereq_ref.canonical] = prereq_ref
        pair = (dep_ref.canonical, prereq_ref.canonical)
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            parsed_edges.append((dep_ref, prereq_ref))

    store_cache: dict[Path, Any] = {}
    origin_slug_cache: dict[str, Path] = {}
    observations: dict[str, QualifiedTicketObservation] = {}
    local_tickets_by_node: dict[str, Any] = {}

    def _observe_node(ref: QualifiedTicketRef) -> QualifiedTicketObservation:
        if ref.canonical not in observations:
            obs = resolve_qualified_ticket(
                ref,
                workspace_root=workspace_root,
                store_map=store_map,
                store_cache=store_cache,
                origin_slug_cache=origin_slug_cache,
            )
            observations[ref.canonical] = obs
            if obs.found and obs.store_path is not None:
                pf = store_cache.get(Path(obs.store_path))
                if pf is not None:
                    local_tickets_by_node[ref.canonical] = pf.get_ticket(ref.ticket_id)
        return observations[ref.canonical]

    for key in sorted(node_refs):
        _observe_node(node_refs[key])

    # Include any stored external_blocked_by edges without creating ghost local deps.
    for key in sorted(local_tickets_by_node):
        dep_ref = node_refs[key]
        ticket = local_tickets_by_node[key]
        for raw_ext in getattr(ticket, "external_blocked_by", None) or []:
            prereq_ref = parse_qualified_ticket_ref(raw_ext)
            node_refs.setdefault(prereq_ref.canonical, prereq_ref)
            pair = (dep_ref.canonical, prereq_ref.canonical)
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                parsed_edges.append((dep_ref, prereq_ref))
            _observe_node(prereq_ref)

    adj: dict[str, list[str]] = {k: [] for k in node_refs}
    prereqs_by_node: dict[str, list[str]] = {k: [] for k in node_refs}
    for dep_ref, prereq_ref in parsed_edges:
        adj[dep_ref.canonical].append(prereq_ref.canonical)
        prereqs_by_node[dep_ref.canonical].append(prereq_ref.canonical)

    cycles, cycle_nodes = _find_cycles(list(node_refs), adj)

    edge_reports: list[dict[str, Any]] = []
    for dep_ref, prereq_ref in parsed_edges:
        prereq_obs = observations[prereq_ref.canonical]
        edge_type = "local" if dep_ref.store_key == prereq_ref.store_key else "external"
        edge_reports.append(
            {
                "dependent": dep_ref.canonical,
                "prerequisite": prereq_ref.canonical,
                "type": edge_type,
                "prerequisite_observable": prereq_obs.observable,
                "prerequisite_found": prereq_obs.found,
                "prerequisite_status": prereq_obs.status,
                "prerequisite_has_evidence": prereq_obs.has_delivery_evidence,
                "satisfied": bool(prereq_obs.observable and prereq_obs.satisfied),
                "error": prereq_obs.error,
            }
        )

    node_reports: dict[str, dict[str, Any]] = {}
    ready_nodes: list[str] = []
    held_nodes: list[str] = []
    unavailable_stores: set[str] = set()

    for key in sorted(node_refs):
        obs = observations[key]
        if not obs.observable:
            unavailable_stores.add(obs.ref.store_key)

        unsat_ext: list[str] = []
        unavailable_ext: list[str] = []
        for prereq_key in prereqs_by_node.get(key, []):
            p_obs = observations[prereq_key]
            if not p_obs.observable:
                unavailable_ext.append(prereq_key)
            elif not p_obs.satisfied:
                unsat_ext.append(prereq_key)

        local_unsat: list[str] = []
        local_missing: list[str] = []
        native_blocked_by: list[str] = []
        if obs.found and obs.store_path is not None:
            pf = store_cache.get(Path(obs.store_path))
            ticket = local_tickets_by_node.get(key)
            native_blocked_by = list(getattr(ticket, "blocked_by", None) or [])
            for local_id in native_blocked_by:
                local_dep = pf.get_ticket(local_id) if pf is not None else None
                if local_dep is None:
                    local_missing.append(local_id)
                elif _normalize_status(local_dep.status) not in SATISFIED_CROSS_STORE_STATUSES:
                    local_unsat.append(local_id)

        in_cycle = key in cycle_nodes
        is_ready = bool(
            obs.observable
            and obs.found
            and obs.status == "open"
            and not in_cycle
            and not unsat_ext
            and not unavailable_ext
            and not local_unsat
            and not local_missing
        )
        if obs.status == "open":
            if is_ready:
                ready_nodes.append(key)
            else:
                held_nodes.append(key)

        report = obs.to_dict()
        report.update(
            {
                "native_blocked_by": native_blocked_by,
                "local_blocked_by_unsatisfied": local_unsat,
                "local_blocked_by_missing": local_missing,
                "external_blocked_by_unsatisfied": unsat_ext,
                "external_stores_unavailable": unavailable_ext,
                "in_cycle": in_cycle,
                "ready": is_ready,
            }
        )
        node_reports[key] = report

    satisfied_edges = sum(1 for e in edge_reports if e["satisfied"])
    local_edges = sum(1 for e in edge_reports if e["type"] == "local")
    external_edges = sum(1 for e in edge_reports if e["type"] == "external")
    return {
        "schema": CROSS_STORE_READINESS_SCHEMA,
        "ok": not cycles,
        "has_cycles": bool(cycles),
        "cycles": cycles,
        "executors_invoked": 0,
        "summary": {
            "total_nodes": len(node_reports),
            "total_edges": len(edge_reports),
            "local_edges": local_edges,
            "external_edges": external_edges,
            "satisfied_edges": satisfied_edges,
            "unsatisfied_edges": len(edge_reports) - satisfied_edges,
            "ready_open_nodes": len(ready_nodes),
            "held_open_nodes": len(held_nodes),
            "unavailable_stores": sorted(unavailable_stores),
        },
        "ready_nodes": ready_nodes,
        "held_nodes": held_nodes,
        "nodes": node_reports,
        "edges": edge_reports,
    }


__all__ = [
    "CROSS_STORE_READINESS_SCHEMA",
    "SATISFIED_CROSS_STORE_STATUSES",
    "QualifiedTicketObservation",
    "QualifiedTicketRef",
    "evaluate_cross_store_graph",
    "normalize_external_blocked_by",
    "parse_qualified_ticket_ref",
    "resolve_qualified_store_dir",
    "resolve_qualified_ticket",
]
