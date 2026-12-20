"""Git-like task decomposition for planfile.

A big assignment is often several smaller pieces. Just as git lets you split a commit,
refactor history, and keep changes on disjoint files so they never conflict, this module
lets ONE agent break a ticket into subtasks it owns and orchestrates:

  * ``split_ticket`` — decompose a parent into child subtasks (single owner, file-scoped so
    they don't collide), with the parent rolled up as an epic ``blocked_by`` its children.
  * ``group_tickets`` — gather related tickets under a named group (epic label).
  * ``build_tree`` — inspect the decomposition as a nested parent→children tree.
  * ``merge_ticket`` — refactor: fold a subtask back into another ticket (git squash-like).

All functions operate on a live ``Planfile`` instance and reuse its create/update API, so the
mutation lock, history, and sync stay intact. They are pure orchestration over the store.
"""
from __future__ import annotations

import logging
from typing import Any

try:
    from planfile_graph import (
        HAS_RUST_GRAPH,
    )
    from planfile_graph import (
        build_tree as _native_build_tree,
    )
    from planfile_graph import (
        clean_ghost_dependencies as _native_clean_ghost,
    )
    from planfile_graph import (
        execution_layers as _native_execution_layers,
    )
    from planfile_graph import (
        transitive_dependents as _native_transitive_dependents,
    )
    from planfile_graph import (
        tree_progress as _native_tree_progress,
    )
    from planfile_graph import (
        validate_dag as _native_validate_dag,
    )
except ImportError:
    HAS_RUST_GRAPH = False
    _native_build_tree = None
    _native_clean_ghost = None
    _native_execution_layers = None
    _native_transitive_dependents = None
    _native_tree_progress = None
    _native_validate_dag = None

logger = logging.getLogger(__name__)


class DecomposeError(ValueError):
    """Raised when a decomposition request is invalid (missing parent, no subtasks, …)."""


def _normalize_subtask(subtask: Any) -> dict:
    """Accept a plain name string or a ``{name, description?, files?, labels?}`` dict."""
    if isinstance(subtask, str):
        name = subtask.strip()
        if not name:
            raise DecomposeError("empty subtask name")
        return {"name": name}
    if isinstance(subtask, dict) and str(subtask.get("name") or "").strip():
        return dict(subtask)
    raise DecomposeError(f"invalid subtask (need name): {subtask!r}")


def _dedup(seq: list[str]) -> list[str]:
    return list(dict.fromkeys(x for x in seq if x))


def _child_data(parent: Any, parent_id: str, sub: dict, index: int,
                priority: str | None, sprint: str | None, executor: Any,
                agent_labels: list[str], source: str) -> dict:
    """Assemble the create-kwargs for one subtask: inherit parent priority/sprint/labels,
    tag ``parent:<id>`` (+ agent), carry optional file scope + single-owner executor."""
    from planfile.models import TicketSource
    inherited_labels = [label for label in parent.labels or [] if not label.startswith("dedupe:")]
    labels = _dedup([*inherited_labels, f"parent:{parent_id}", *agent_labels, *(sub.get("labels") or [])])
    data: dict[str, Any] = {
        "priority": priority or parent.priority,
        "sprint": sprint or parent.sprint,
        "source": TicketSource(tool=source, context={"parent": parent_id, "index": index}),
        "labels": labels,
        "description": sub.get("description", ""),
        "parent": parent_id,
    }
    if sub.get("files"):
        data["files"] = list(sub["files"])
    if executor is not None:
        data["executor"] = executor
    return data


def split_ticket(
    pf: Any,
    parent_id: str,
    subtasks: list[Any],
    *,
    assignee: str | None = None,
    priority: str | None = None,
    sprint: str | None = None,
    block_parent: bool = True,
    sequential: bool = False,
    source: str = "decompose",
) -> list[Any]:
    """Break ``parent_id`` into child subtasks (git-like commit split).

    Each child inherits the parent's priority, sprint and descriptive labels, is tagged ``parent:<id>`` and,
    when ``assignee`` is given, ``agent:<assignee>`` — so the whole decomposition is
    single-owner and non-conflicting. Optional per-child ``files`` scope keeps subtasks on
    disjoint files. With ``block_parent`` the parent becomes ``blocked_by`` all children, so
    the epic only completes once every subtask is done.

    With ``sequential`` the children are STACKED (git-stacked-branches style): child *i* is
    ``blocked_by`` child *i-1*, so one agent runs them strictly in order — the runnable front
    is always a single subtask, which is how you orchestrate dependent steps without conflict.
    Returns the created child Tickets (in order).
    """
    from planfile.models import TicketExecutor

    parent = pf.get_ticket(parent_id)
    if not parent:
        raise DecomposeError(f"parent ticket {parent_id} not found")
    norm = [_normalize_subtask(s) for s in subtasks]
    if not norm:
        raise DecomposeError("no subtasks given")

    # Deduplication labels identify individual tickets. Validate explicit child
    # keys before creating any rows, so a split cannot reuse its parent or an
    # earlier sibling as the identity of another child.
    used_keys = {label for label in parent.labels or [] if label.startswith("dedupe:")}
    for sub in norm:
        child_keys = {label for label in sub.get("labels") or [] if label.startswith("dedupe:")}
        if used_keys & child_keys:
            raise DecomposeError("split requires distinct parent and child deduplication keys")
        used_keys.update(child_keys)

    executor = TicketExecutor(kind="llm", mode="automatic", handler=assignee) if assignee else None
    agent_labels = [f"agent:{assignee}"] if assignee else []
    created = []
    child_ids = []
    try:
        for index, sub in enumerate(norm, start=1):
            child = pf.create_ticket(name=sub["name"], **_child_data(
                parent, parent_id, sub, index, priority, sprint, executor, agent_labels, source))
            if child.id == parent_id or child.id in child_ids or child.parent != parent_id:
                raise DecomposeError("split did not resolve distinct children of the selected parent")
            created.append(child)
            child_ids.append(child.id)
    finally:
        # Preserve consistent linkage for a valid prefix if a later child fails.
        if child_ids:
            if sequential:
                for prev, cur in zip(child_ids, child_ids[1:], strict=False):
                    pf.update_ticket(cur, blocked_by=[prev])
            current_parent = pf.get_ticket(parent_id)
            updates = {"children": _dedup([*(current_parent.children or []), *child_ids])}
            if block_parent:
                updates["blocked_by"] = _dedup([*(current_parent.blocked_by or []), *child_ids])
            pf.update_ticket(parent_id, **updates)
    return created


def _validate_dep_targets(pf: Any, ticket_id: str, deps: list[str]) -> None:
    """Every dependency must exist and not be the ticket itself (no self / dangling deps)."""
    for dep in deps:
        if dep == ticket_id:
            raise DecomposeError("a ticket cannot depend on itself")
        if not pf.get_ticket(dep):
            raise DecomposeError(f"dependency ticket {dep} not found")


def _validate_dag_python(
    edges: list[tuple[str, str]], all_nodes: list[str] | None = None
) -> tuple[bool, list[str]]:
    nodes = set(all_nodes or [])
    for u, v in edges:
        nodes.add(u)
        nodes.add(v)
    in_degree: dict[str, int] = dict.fromkeys(nodes, 0)
    adj: dict[str, list[str]] = {n: [] for n in nodes}
    for u, v in edges:
        adj[v].append(u)
        in_degree[u] += 1
    queue = [n for n, d in in_degree.items() if d == 0]
    visited = 0
    while queue:
        curr = queue.pop(0)
        visited += 1
        for nxt in adj[curr]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)
    if visited == len(nodes):
        return True, []
    cycle_nodes = sorted([n for n, d in in_degree.items() if d > 0])
    return False, cycle_nodes


def validate_ticket_dag(pf: Any, sprint: str = "current") -> tuple[bool, list[str]]:
    """Check if all tickets in the sprint form a valid DAG (no cycles)."""
    tickets = list(pf.list_tickets(sprint=sprint)) if hasattr(pf, "list_tickets") else []
    ticket_ids = [t.id for t in tickets]
    id_set = set(ticket_ids)
    edges = [(t.id, dep) for t in tickets for dep in (t.blocked_by or []) if dep in id_set]
    if HAS_RUST_GRAPH and _native_validate_dag is not None:
        try:
            return _native_validate_dag(edges, all_nodes=ticket_ids, prerequisite_first=True)
        except Exception as exc:
            logger.debug("Native DAG validation failed in validate_ticket_dag, falling back to python: %s", exc)
    return _validate_dag_python(edges, all_nodes=ticket_ids)


def _check_dag_edges(edges: list[tuple[str, str]], all_nodes: list[str]) -> tuple[bool, list[str]]:
    if HAS_RUST_GRAPH and _native_validate_dag is not None:
        try:
            return _native_validate_dag(edges, all_nodes=all_nodes, prerequisite_first=True)
        except Exception as exc:
            logger.debug("Native DAG validation failed in add_dependency, falling back to python: %s", exc)
    return _validate_dag_python(edges, all_nodes=all_nodes)


def add_dependency(pf: Any, ticket_id: str, *, after: list[str] | None = None,
                   before: list[str] | None = None) -> dict:
    """Declare ordering between EXISTING tickets (git-like sequencing primitive).

    ``after`` = this ticket is ``blocked_by`` those (runs after them); ``before`` = those
    become ``blocked_by`` this one (they run after it). Idempotent, validates existence and acyclicity."""
    t = pf.get_ticket(ticket_id)
    if not t:
        raise DecomposeError(f"ticket {ticket_id} not found")
    after = [a for a in (after or []) if a]
    before = [b for b in (before or []) if b]
    _validate_dep_targets(pf, ticket_id, [*after, *before])

    # Validate against dependency cycles using native validate_dag or Python fallback
    existing_tickets = list(pf.list_tickets()) if hasattr(pf, "list_tickets") else []
    all_nodes = [ticket.id for ticket in existing_tickets]
    edges = [
        *[(other.id, dep) for other in existing_tickets for dep in (other.blocked_by or [])],
        *[(ticket_id, a) for a in after],
        *[(b, ticket_id) for b in before],
    ]
    is_dag, cycle_nodes = _check_dag_edges(edges, all_nodes)
    if not is_dag:
        raise DecomposeError(f"dependency cycle detected: {cycle_nodes}")

    if after:
        pf.update_ticket(ticket_id, blocked_by=_dedup([*(t.blocked_by or []), *after]))
    for b in before:
        bt = pf.get_ticket(b)
        pf.update_ticket(b, blocked_by=_dedup([*(bt.blocked_by or []), ticket_id]))
    return {"ticket": ticket_id, "after": after, "before": before}


def prune_dangling_dependencies(pf: Any, sprint: str = "current") -> dict:
    """Remove ``blocked_by`` entries that point at tickets which no longer exist.

    A deleted/canceled blocker leaves a DANGLING reference, and the queue treats an unknown
    blocker as unsatisfied — so the ticket is falsely blocked FOREVER. Pruning those ghosts is
    the single highest-value step toward actually closing a backlog. Returns what was cleaned."""
    tickets = list(pf.list_tickets(sprint=sprint))
    existing = {t.id for t in tickets}

    if HAS_RUST_GRAPH and _native_clean_ghost is not None:
        try:
            raw_tickets = [{"id": t.id, "blocked_by": list(t.blocked_by or [])} for t in tickets]
            report = _native_clean_ghost(raw_tickets, existing)
            cleaned = []
            for item in report.get("cleaned", []):
                tid = item["ticket"]
                kept = item["remaining"]
                pf.update_ticket(tid, blocked_by=kept)
                cleaned.append(item)
            return {
                "sprint": sprint,
                "scanned": len(tickets),
                "cleaned": cleaned,
                "unblocked": [c["ticket"] for c in cleaned if c.get("unblocked")],
            }
        except Exception as exc:
            logger.debug("Native ghost cleaning failed in prune_dangling_dependencies, falling back to python: %s", exc)

    cleaned = []
    for t in tickets:
        deps = t.blocked_by or []
        ghosts = [d for d in deps if d not in existing and not pf.get_ticket(d)]
        if ghosts:
            kept = [d for d in deps if d not in ghosts]
            pf.update_ticket(t.id, blocked_by=kept)
            cleaned.append({"ticket": t.id, "removed": ghosts, "remaining": kept,
                            "unblocked": not kept})
    return {"sprint": sprint, "scanned": len(tickets), "cleaned": cleaned,
            "unblocked": [c["ticket"] for c in cleaned if c["unblocked"]]}


def group_tickets(pf: Any, group_name: str, ticket_ids: list[str]) -> list[str]:
    """Gather related tickets under a named group (epic). Sets ``group`` + ``group:<name>``
    label on each existing ticket. Returns the IDs actually updated."""
    name = str(group_name or "").strip()
    if not name:
        raise DecomposeError("group name required")
    updated = []
    for tid in ticket_ids:
        t = pf.get_ticket(tid)
        if not t:
            continue
        labels = _dedup([*(t.labels or []), f"group:{name}"])
        pf.update_ticket(tid, group=name, labels=labels)
        updated.append(tid)
    return updated


def _extract_dict_item_fields(item: Any) -> tuple[str, str, list[str]]:
    if isinstance(item, dict):
        name = item.get("name", "")
        st = item.get("status", "")
        children_raw = item.get("children") or []
    else:
        name = getattr(item, "name", "")
        st = getattr(item, "status", "")
        children_raw = getattr(item, "children", None) or []
    st_str = st.value if hasattr(st, "value") else str(st)
    return name, st_str, list(children_raw)


def _build_tree_from_dict(pf: dict, root_id: str) -> dict:
    if HAS_RUST_GRAPH and _native_build_tree is not None:
        return _native_build_tree(pf, root_id)
    if root_id not in pf:
        raise DecomposeError(f"ticket {root_id} not found")
    seen: set[str] = set()

    def _node_from_dict(cid: str) -> dict | None:
        if cid in seen or cid not in pf:
            return None
        seen.add(cid)
        name, st_str, children_raw = _extract_dict_item_fields(pf[cid])
        children = [cn for child_id in children_raw if (cn := _node_from_dict(child_id)) is not None]
        return {"id": cid, "name": name, "status": st_str, "children": children}

    res = _node_from_dict(root_id)
    if res is None:
        raise DecomposeError(f"ticket {root_id} not found")
    return res


def build_tree(pf: Any, root_id: str) -> dict:
    """Nested ``{id, name, status, children:[...]}`` decomposition tree (cycle-safe)."""
    if isinstance(pf, dict):
        return _build_tree_from_dict(pf, root_id)
    root = pf.get_ticket(root_id) if hasattr(pf, "get_ticket") else None
    if not root:
        raise DecomposeError(f"ticket {root_id} not found")
    return _tree_node(pf, root, set())


def _status_str(t: Any) -> str:
    status = getattr(t, "status", "")
    return status.value if hasattr(status, "value") else str(status)


def _tree_node(pf: Any, t: Any, seen: set) -> dict:
    seen.add(t.id)
    children = []
    for cid in (t.children or []):
        if cid in seen:
            continue
        child = pf.get_ticket(cid)
        if child:
            children.append(_tree_node(pf, child, seen))
    return {"id": t.id, "name": t.name, "status": _status_str(t), "children": children}


def tree_progress(pf: Any, root_id: str) -> dict:
    """Roll-up completion of a decomposition: how many leaf/child subtasks are done."""
    if isinstance(pf, dict) and HAS_RUST_GRAPH and _native_tree_progress is not None:
        return _native_tree_progress(pf, root_id)
    tree = build_tree(pf, root_id)
    total = done = 0

    def _walk(node: dict) -> None:
        nonlocal total, done
        for c in node["children"]:
            total += 1
            if c["status"] in ("done", "canceled"):
                done += 1
            _walk(c)

    _walk(tree)
    return {"root": root_id, "subtasks": total, "done": done,
            "complete": total > 0 and done == total, "tree": tree}


def _absorb_outputs(target: Any, child: Any) -> tuple[Any, list[str], int]:
    """Fold child's notes + files onto the target. Returns (outputs, files, note_count)."""
    from planfile.models import TicketOutputs
    notes = list((target.outputs.notes if target.outputs else []) or [])
    notes.extend((child.outputs.notes if child.outputs else []) or [])
    notes.append(f"merged from {child.id}: {child.name}")
    out = target.outputs.model_dump() if target.outputs else {}
    out["notes"] = notes
    files = _dedup([*(target.files or []), *(child.files or [])])
    return TicketOutputs(**out), files, len(notes)


def _detach_from_parent(pf: Any, child: Any) -> None:
    """Drop a folded child from its parent's children/blocked_by so the epic isn't held by it."""
    if not child.parent:
        return
    parent = pf.get_ticket(child.parent)
    if parent:
        pf.update_ticket(
            child.parent,
            children=[c for c in (parent.children or []) if c != child.id],
            blocked_by=[b for b in (parent.blocked_by or []) if b != child.id],
        )


def merge_ticket(pf: Any, child_id: str, into_id: str) -> dict:
    """Refactor: fold ``child_id`` back into ``into_id`` (git squash-like).

    Moves the child's notes + files onto the target, cancels the child, and detaches it from
    its parent's ``children``/``blocked_by`` so the epic is no longer held by a folded task."""
    child = pf.get_ticket(child_id)
    target = pf.get_ticket(into_id)
    if not child:
        raise DecomposeError(f"child ticket {child_id} not found")
    if not target:
        raise DecomposeError(f"target ticket {into_id} not found")
    if child_id == into_id:
        raise DecomposeError("cannot merge a ticket into itself")

    outputs, files, note_count = _absorb_outputs(target, child)
    pf.update_ticket(into_id, outputs=outputs, files=files)
    pf.update_ticket(child_id, status="canceled")
    _detach_from_parent(pf, child)
    return {"merged": child_id, "into": into_id, "files": len(files), "notes": note_count}


def _kahn_execution_waves(ticket_ids: list[str], edges: list[tuple[str, str]]) -> list[list[str]]:
    in_degree = dict.fromkeys(ticket_ids, 0)
    adj: dict[str, list[str]] = {tid: [] for tid in ticket_ids}
    for tid, dep in edges:
        adj[dep].append(tid)
        in_degree[tid] += 1

    waves: list[list[str]] = []
    current_wave = [tid for tid, deg in in_degree.items() if deg == 0]
    while current_wave:
        waves.append(current_wave)
        next_wave: list[str] = []
        for u in current_wave:
            for v in adj[u]:
                in_degree[v] -= 1
                if in_degree[v] == 0:
                    next_wave.append(v)
        current_wave = next_wave
    return waves


def execution_waves(
    pf: Any,
    sprint: str = "current",
    status: str | None = "open",
) -> list[list[str]]:
    """Partition sprint tickets into parallel execution waves (topological layers).

    All tickets in wave 0 can run immediately in parallel.
    Tickets in wave k depend only on tickets in waves < k.
    """
    filters: dict[str, Any] = {"sprint": sprint}
    if status is not None:
        filters["status"] = status
    tickets = list(pf.list_tickets(**filters)) if hasattr(pf, "list_tickets") else []
    ticket_ids = [t.id for t in tickets]
    id_set = set(ticket_ids)
    edges = [(t.id, dep) for t in tickets for dep in (t.blocked_by or []) if dep in id_set]

    if HAS_RUST_GRAPH and _native_execution_layers is not None:
        try:
            return _native_execution_layers(edges, all_nodes=ticket_ids, prerequisite_first=True)
        except Exception as exc:
            logger.debug("Native execution layers failed in execution_waves, falling back to python: %s", exc)
    return _kahn_execution_waves(ticket_ids, edges)



def calculate_critical_priority(tickets: list[Any]) -> dict[str, int]:
    """Calculate downstream dependents count for each ticket to boost critical path priority."""
    id_set = {t.id for t in tickets}
    edges: list[tuple[str, str]] = [
        (t.id, dep) for t in tickets for dep in (t.blocked_by or []) if dep in id_set
    ]
    if HAS_RUST_GRAPH and _native_transitive_dependents is not None:
        weights: dict[str, int] = {}
        for t in tickets:
            try:
                deps = _native_transitive_dependents(edges, t.id, prerequisite_first=True)
                weights[t.id] = len(deps)
            except Exception as exc:
                logger.debug("Failed calculating native transitive dependents for ticket %s: %s", t.id, exc)
                weights[t.id] = 0
        return weights

    adj: dict[str, list[str]] = {t.id: [] for t in tickets}
    for tid, dep in edges:
        adj[dep].append(tid)
    weights = {}
    for t in tickets:
        visited: set[str] = set()
        stack = list(adj[t.id])
        while stack:
            curr = stack.pop()
            if curr not in visited:
                visited.add(curr)
                stack.extend(adj.get(curr, []))
        weights[t.id] = len(visited)
    return weights
