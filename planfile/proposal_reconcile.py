# SPDX-License-Identifier: Apache-2.0
"""Read-only three-way reconciliation of native TicketProposalV1 snapshots.

Builds and compares bounded metadata snapshots using Planfile's native
``TicketProposalV1.proposal_hash`` and ``dedupe_key``. Performs no ticket
mutations, repository crawling, network I/O, or automatic imports, and never
grants execution or approval authority.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from planfile.contracts import TicketProposalV1

SNAPSHOT_SCHEMA_V1 = "planfile.reconciliation-snapshot/v1"
SNAPSHOT_SCHEMA_DRAFT = "planfile.reconciliation-snapshot/draft"
SUPPORTED_SNAPSHOT_SCHEMAS = frozenset({SNAPSHOT_SCHEMA_V1, SNAPSHOT_SCHEMA_DRAFT})
REPORT_SCHEMA_V1 = "planfile.reconciliation-report/v1"
APPROVED_SOURCE_SCHEMA_V1 = "planfile.approved-fixture-source/v1"
APPROVED_SOURCE_SCHEMA_DRAFT = "planfile.approved-fixture-source/draft"
SUPPORTED_APPROVED_SOURCE_SCHEMAS = frozenset({
    APPROVED_SOURCE_SCHEMA_V1,
    APPROVED_SOURCE_SCHEMA_DRAFT,
})
RETURN_PACKAGE_SCHEMA_V1 = "planfile.return-package/v1"

VALID_STATES = frozenset({"OPEN", "IN_PROGRESS", "REVIEW", "DONE", "BLOCKED", "UNKNOWN"})
ACTIVE_OR_DONE_STATES = frozenset({"DONE", "IN_PROGRESS", "REVIEW"})
SNAPSHOT_FIELDS = frozenset({"schema", "scope", "revision", "complete", "tickets"})
TICKET_ROW_FIELDS = frozenset({
    "proposal_id",
    "dedupe_key",
    "proposal_hash",
    "raw_sha256",
    "state",
    "evidence_hashes",
    "gap_codes",
})
VERSION_NAMES: tuple[str, ...] = ("base", "local", "incoming")
DIFF_PAIRS: tuple[tuple[str, str], ...] = (
    ("base", "local"),
    ("base", "incoming"),
    ("local", "incoming"),
)
MAX_FIXTURE_SOURCE_BYTES = 100_000
UNKNOWN_REVISION = "UNKNOWN"
IMPACT_RADAR_MARKER = "\n\n**Ticket impact radar (advisory)**"

_LOCAL_STATE_MAP: dict[str, str] = {
    "open": "OPEN",
    "todo": "OPEN",
    "ready": "OPEN",
    "pending": "OPEN",
    "in_progress": "IN_PROGRESS",
    "in-progress": "IN_PROGRESS",
    "active": "IN_PROGRESS",
    "running": "IN_PROGRESS",
    "review": "REVIEW",
    "in_review": "REVIEW",
    "done": "DONE",
    "completed": "DONE",
    "closed": "DONE",
    "canceled": "DONE",
    "cancelled": "DONE",
    "blocked": "BLOCKED",
    "waiting_input": "BLOCKED",
    "failed": "BLOCKED",
}

_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_REV_RE = re.compile(r"^[0-9a-f]{40}$")
_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,180}$")


def canonical_digest(value: Any) -> str:
    """Return the lowercase SHA-256 hex digest of canonical JSON."""
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")


def _validate_row(raw_row: Any) -> dict[str, Any]:
    if not isinstance(raw_row, Mapping) or set(raw_row) != TICKET_ROW_FIELDS:
        raise ValueError("ticket metadata")
    row = dict(raw_row)
    for field in ("proposal_id", "dedupe_key"):
        val = row[field]
        if not isinstance(val, str) or not _ID_RE.fullmatch(val):
            raise ValueError("ticket metadata")
    for field in ("proposal_hash", "raw_sha256"):
        val = row[field]
        if not isinstance(val, str) or not _DIGEST_RE.fullmatch(val):
            raise ValueError("ticket digest/state")
    if row["state"] not in VALID_STATES:
        raise ValueError("ticket digest/state")
    for field, pattern in (("evidence_hashes", _DIGEST_RE), ("gap_codes", _ID_RE)):
        items = row[field]
        if not isinstance(items, list) or not all(
            isinstance(item, str) and pattern.fullmatch(item) for item in items
        ):
            raise ValueError("invalid evidence or gap")
        row[field] = list(items)
    return row


def validate_snapshot(snapshot: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Validate a bounded reconciliation snapshot and index rows by dedupe_key."""
    if not isinstance(snapshot, Mapping) or set(snapshot) != SNAPSHOT_FIELDS:
        raise ValueError("snapshot schema")
    if snapshot["schema"] not in SUPPORTED_SNAPSHOT_SCHEMAS:
        raise ValueError("snapshot schema")
    scope = snapshot["scope"]
    revision = snapshot["revision"]
    complete = snapshot["complete"]
    if type(complete) is not bool:
        raise ValueError("snapshot metadata")
    revision_ok = (
        isinstance(revision, str) and _REV_RE.fullmatch(revision) is not None
    ) or (
        not complete and (revision is None or revision == UNKNOWN_REVISION)
    )
    if (
        not isinstance(scope, str)
        or not _ID_RE.fullmatch(scope)
        or not scope.startswith("scope://")
        or not revision_ok
    ):
        raise ValueError("snapshot metadata")
    tickets = snapshot["tickets"]
    if not isinstance(tickets, list):
        raise ValueError("tickets list")

    by_key: dict[str, dict[str, Any]] = {}
    seen_ids: set[str] = set()
    for raw_row in tickets:
        row = _validate_row(raw_row)
        dedupe_key = str(row["dedupe_key"])
        proposal_id = str(row["proposal_id"])
        if dedupe_key in by_key or proposal_id in seen_ids:
            raise ValueError("duplicate identity")
        by_key[dedupe_key] = row
        seen_ids.add(proposal_id)
    return by_key


def _require_same_scope_and_schema(*snapshots: Mapping[str, Any]) -> None:
    if len({s["scope"] for s in snapshots}) != 1:
        raise ValueError("cross-scope")
    if len({s["schema"] for s in snapshots}) != 1:
        raise ValueError("schema_mismatch")


def _raw_bytes_for_proposal(
    entry: TicketProposalV1 | Mapping[str, Any],
    proposal: TicketProposalV1,
    raw_payloads: Mapping[str, bytes | str] | None,
) -> bytes:
    if raw_payloads is not None and proposal.dedupe_key in raw_payloads:
        supplied = raw_payloads[proposal.dedupe_key]
        if isinstance(supplied, bytes):
            return supplied
        if isinstance(supplied, str):
            return supplied.encode("utf-8")
        raise ValueError("raw payload must be bytes or str")
    if isinstance(entry, Mapping):
        return json.dumps(
            dict(entry),
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    return proposal.canonical_json().encode("utf-8")


def build_snapshot_from_proposals(
    proposals: Sequence[TicketProposalV1 | Mapping[str, Any]],
    *,
    scope: str,
    revision: str | None,
    complete: bool = True,
    states: Mapping[str, str] | None = None,
    evidence_hashes: Mapping[str, Sequence[str]] | None = None,
    gap_codes: Mapping[str, Sequence[str]] | None = None,
    raw_payloads: Mapping[str, bytes | str] | None = None,
    schema: str = SNAPSHOT_SCHEMA_V1,
) -> dict[str, Any]:
    """Construct a validated snapshot using native TicketProposalV1 hashing."""
    tickets: list[dict[str, Any]] = []
    for entry in proposals:
        if isinstance(entry, TicketProposalV1):
            proposal = TicketProposalV1.model_validate(entry.model_dump(mode="json", by_alias=True))
        elif isinstance(entry, Mapping):
            proposal = TicketProposalV1.model_validate(dict(entry))
        else:
            raise ValueError("expected TicketProposalV1 or mapping")

        key = proposal.dedupe_key
        raw_bytes = _raw_bytes_for_proposal(entry, proposal, raw_payloads)
        row = {
            "proposal_id": proposal.proposal_id,
            "dedupe_key": key,
            "proposal_hash": proposal.proposal_hash,
            "raw_sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "state": states[key] if states is not None and key in states else "OPEN",
            "evidence_hashes": (
                list(evidence_hashes[key])
                if evidence_hashes is not None and key in evidence_hashes
                else []
            ),
            "gap_codes": (
                list(gap_codes[key]) if gap_codes is not None and key in gap_codes else []
            ),
        }
        tickets.append(row)

    snapshot: dict[str, Any] = {
        "schema": schema,
        "scope": scope,
        "revision": revision,
        "complete": complete,
        "tickets": tickets,
    }
    validate_snapshot(snapshot)
    return snapshot


def _decide_ticket(
    snapshots: tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]],
    rows: tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None],
) -> tuple[str, str]:
    base_row, local_row, incoming_row = rows
    present = [r for r in rows if r is not None]
    old = base_row["proposal_hash"] if base_row is not None else None
    current = local_row["proposal_hash"] if local_row is not None else None
    proposed = incoming_row["proposal_hash"] if incoming_row is not None else None

    if any(not snap["complete"] and row is None for snap, row in zip(snapshots, rows, strict=True)):
        return "HOLD", "SNAPSHOT_INCOMPLETE"
    if len({r["proposal_id"] for r in present}) > 1:
        return "HOLD", "IDENTITY_CONFLICT"
    if incoming_row is None:
        return "KEEP_LOCAL", "NO_INCOMING_NOT_A_DELETE"
    if local_row is not None and current == proposed:
        return "NO_CHANGE", "SAME_NATIVE_DIGEST"
    if local_row is not None and local_row["state"] in ACTIVE_OR_DONE_STATES:
        return "HOLD", "ACTIVE_OR_DONE_READBACK_REQUIRED"
    if base_row is None and local_row is None:
        return "REVIEW_NEW", "NEW_PROPOSAL_NOT_AUTHORIZED"
    if base_row is None or local_row is None:
        return "HOLD", "BASE_OR_LOCAL_MISSING"
    if old == current and old != proposed:
        return "REVIEW_UPDATE", "INCOMING_ONLY_CHANGED"
    if old == proposed and current != old:
        return "KEEP_LOCAL", "LOCAL_ADAPTATION_PRESERVED"
    return "HOLD", "BOTH_CHANGED_REVIEW_REQUIRED"


def compare_snapshots(
    base: Mapping[str, Any],
    local: Mapping[str, Any],
    incoming: Mapping[str, Any],
) -> dict[str, Any]:
    """Perform read-only three-way comparison of validated proposal snapshots."""
    base_map = validate_snapshot(base)
    local_map = validate_snapshot(local)
    incoming_map = validate_snapshot(incoming)
    _require_same_scope_and_schema(base, local, incoming)

    snapshots = (base, local, incoming)
    all_keys = sorted(set(base_map) | set(local_map) | set(incoming_map))
    decisions: list[dict[str, Any]] = []
    for key in all_keys:
        base_row = base_map.get(key)
        local_row = local_map.get(key)
        incoming_row = incoming_map.get(key)
        rows = (base_row, local_row, incoming_row)
        present = [r for r in rows if r is not None]
        outcome, reason = _decide_ticket(snapshots, rows)
        decision: dict[str, Any] = {
            "dedupe_key": key,
            "proposal_id": present[0]["proposal_id"],
            "base": base_row["proposal_hash"] if base_row is not None else None,
            "local": local_row["proposal_hash"] if local_row is not None else None,
            "incoming": incoming_row["proposal_hash"] if incoming_row is not None else None,
            "raw_sha256": {
                "base": base_row["raw_sha256"] if base_row is not None else None,
                "local": local_row["raw_sha256"] if local_row is not None else None,
                "incoming": incoming_row["raw_sha256"] if incoming_row is not None else None,
            },
            "outcome": outcome,
            "reason": reason,
            "local_state": local_row["state"] if local_row is not None else "UNKNOWN",
            "local_evidence_hashes": (
                sorted(set(local_row["evidence_hashes"])) if local_row is not None else []
            ),
            "local_gaps": sorted(set(local_row["gap_codes"])) if local_row is not None else [],
            "authority": False,
            "auto_import": False,
        }
        decision["decision_hash"] = canonical_digest(decision)
        decisions.append(decision)

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA_V1,
        "scope": base["scope"],
        "snapshots": {
            name: {
                "revision": snap["revision"],
                "snapshot_sha256": canonical_digest(snap),
                "complete": snap["complete"],
            }
            for name, snap in zip(VERSION_NAMES, snapshots, strict=True)
        },
        "decisions": decisions,
        "authority": False,
        "auto_import": False,
        "production_gate": "HOLD",
    }
    report["report_hash"] = canonical_digest(report)
    return report


def incremental_index(
    previous: Mapping[str, Any],
    current: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Classify per-ticket delta between two validated snapshots."""
    old = validate_snapshot(previous)
    new = validate_snapshot(current)
    _require_same_scope_and_schema(previous, current)

    result: list[dict[str, Any]] = []
    for key in sorted(set(old) | set(new)):
        a = old.get(key)
        b = new.get(key)
        if b is None:
            status = "REVIEW_MISSING" if current["complete"] else "UNKNOWN"
        elif a is None:
            status = "NEW" if previous["complete"] else "UNKNOWN"
        elif a["proposal_id"] != b["proposal_id"]:
            status = "IDENTITY_CONFLICT"
        elif a["raw_sha256"] == b["raw_sha256"] and a["proposal_hash"] == b["proposal_hash"]:
            status = "UNCHANGED"
        elif a["raw_sha256"] == b["raw_sha256"]:
            status = "DIGEST_CONFLICT"
        elif a["proposal_hash"] == b["proposal_hash"]:
            status = "FORMAT_ONLY"
        else:
            status = "CHANGED"
        result.append({
            "dedupe_key": key,
            "status": status,
            "old_raw_sha256": a["raw_sha256"] if a is not None else None,
            "new_raw_sha256": b["raw_sha256"] if b is not None else None,
        })
    return result


def _parse_approved_sources(
    approved: Mapping[str, Any] | None,
    scope: str,
) -> dict[str, dict[str, str]]:
    if approved is None:
        return {}
    expected_keys = {"schema", "scope", "synthetic_fixture_only", "records"}
    if (
        not isinstance(approved, Mapping)
        or set(approved) != expected_keys
        or approved["schema"] not in SUPPORTED_APPROVED_SOURCE_SCHEMAS
        or approved["scope"] != scope
        or approved["synthetic_fixture_only"] is not True
        or not isinstance(approved["records"], list)
    ):
        raise ValueError("only reviewed synthetic source fixtures accepted")

    out: dict[str, dict[str, str]] = {}
    for rec in approved["records"]:
        if (
            not isinstance(rec, Mapping)
            or set(rec) != {"dedupe_key", "versions"}
            or not isinstance(rec["dedupe_key"], str)
            or rec["dedupe_key"] in out
            or not isinstance(rec["versions"], Mapping)
            or not set(rec["versions"]) <= set(VERSION_NAMES)
        ):
            raise ValueError("duplicate or invalid content")
        out[rec["dedupe_key"]] = dict(rec["versions"])
    return out


def _render_metadata(row: dict[str, Any] | None) -> list[str]:
    return (
        json.dumps(row, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).splitlines(keepends=True)


def build_change_materials(
    base: Mapping[str, Any],
    local: Mapping[str, Any],
    incoming: Mapping[str, Any],
    approved: Mapping[str, Any] | None = None,
) -> dict[str, bytes]:
    """Emit metadata diffs and optional verified synthetic fixture source diffs."""
    maps = (validate_snapshot(base), validate_snapshot(local), validate_snapshot(incoming))
    _require_same_scope_and_schema(base, local, incoming)
    approved_map = _parse_approved_sources(approved, str(base["scope"]))

    files: dict[str, bytes] = {}
    index: list[dict[str, Any]] = []
    all_keys = sorted(set(maps[0]) | set(maps[1]) | set(maps[2]))
    for key in all_keys:
        versions = {name: m.get(key) for name, m in zip(VERSION_NAMES, maps, strict=True)}
        raw_hashes = [v["raw_sha256"] if v is not None else None for v in versions.values()]
        if len(set(raw_hashes)) == 1:
            continue

        folder = f"changes/{hashlib.sha256(key.encode('utf-8')).hexdigest()[:20]}/"
        files[folder + "metadata.json"] = _json_bytes(versions)
        source_text: dict[str, str] = {}
        for ver_name, text in approved_map.pop(key, {}).items():
            ver_row = versions[ver_name]
            encoded = text.encode("utf-8") if isinstance(text, str) else b""
            if (
                not isinstance(text, str)
                or len(encoded) > MAX_FIXTURE_SOURCE_BYTES
                or ver_row is None
                or hashlib.sha256(encoded).hexdigest() != ver_row["raw_sha256"]
            ):
                raise ValueError("source fixture content digest mismatch")
            source_text[ver_name] = text
            files[folder + f"{ver_name}.txt"] = encoded

        for left, right in DIFF_PAIRS:
            if left in source_text and right in source_text:
                delta = difflib.unified_diff(
                    source_text[left].splitlines(keepends=True),
                    source_text[right].splitlines(keepends=True),
                    fromfile=left,
                    tofile=right,
                )
                suffix = ".source.diff"
            else:
                delta = difflib.unified_diff(
                    _render_metadata(versions[left]),
                    _render_metadata(versions[right]),
                    fromfile=f"{left} metadata",
                    tofile=f"{right} metadata",
                )
                suffix = ".metadata.diff"
            files[folder + f"{left}-to-{right}{suffix}"] = "".join(delta).encode("utf-8")

        index.append({
            "dedupe_key": key,
            "folder": folder,
            "available_source_versions": sorted(source_text),
            "status": (
                "SYNTHETIC_SOURCE_INCLUDED" if source_text else "SOURCE_CONTENT_NOT_SUPPLIED"
            ),
        })

    if approved_map:
        raise ValueError("source supplied for unchanged or unknown ticket")
    files["changes/index.json"] = _json_bytes(index)
    return files


def create_return_package(
    base: Mapping[str, Any],
    local: Mapping[str, Any],
    incoming: Mapping[str, Any],
    output: str | Path,
    approved: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a new read-only return ZIP without overwriting existing files."""
    report = compare_snapshots(base, local, incoming)
    delta = incremental_index(base, incoming)
    files: dict[str, bytes] = {
        "base.json": _json_bytes(base),
        "local.json": _json_bytes(local),
        "incoming.json": _json_bytes(incoming),
        "report.json": _json_bytes(report),
        "incremental.json": _json_bytes(delta),
    }
    files.update(build_change_materials(base, local, incoming, approved))
    files["decisions.jsonl"] = b"".join(
        (json.dumps(item, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
        for item in report["decisions"]
    )
    manifest: dict[str, Any] = {
        "schema": RETURN_PACKAGE_SCHEMA_V1,
        "scope": report["scope"],
        "report_hash": report["report_hash"],
        "authority": False,
        "auto_import": False,
        "production_gate": "HOLD",
        "native_store_readback": "NOT_RUN",
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    files["manifest.json"] = _json_bytes(manifest)

    target = Path(output)
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            archive.writestr(name, files[name])
    return manifest


def _extract_local_proposal_dict(
    ticket: Mapping[str, Any],
    dedupe_key: str,
    fallback_proposal_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    labels = ticket.get("labels") or []
    src = ticket.get("source") if isinstance(ticket.get("source"), Mapping) else {}
    ctx = src.get("context") if isinstance(src.get("context"), Mapping) else {}
    labels_clean = [
        item for item in labels if isinstance(item, str) and not item.startswith("dedupe:")
    ]
    source_obj: dict[str, Any] = {
        "tool": src.get("tool") or "scope-project-projection",
        "tool_version": src.get("version") or "0.2",
        "finding_id": ctx.get("finding_id") or fallback_proposal_id,
    }
    if ctx.get("artifact_digest") is not None:
        source_obj["artifact_digest"] = ctx.get("artifact_digest")
    prop: dict[str, Any] = {
        "schema": "planfile.ticket-proposal.v1",
        "proposal_id": ctx.get("proposal_id") or fallback_proposal_id,
        "dedupe_key": dedupe_key,
        "name": ticket.get("name") or "",
        "description": ticket.get("description") or "",
        "priority": ticket.get("priority") or "medium",
        "source": source_obj,
        "labels": labels_clean,
        "files": list(ticket.get("files") or []),
        "acceptance_criteria": list(ticket.get("acceptance_criteria") or []),
        "evidence_refs": list(ctx.get("evidence_refs") or []),
    }
    return prop, dict(ctx)


def _collect_ticket_evidence_hashes(
    repo_path: Path,
    ticket_id: str,
    ticket: Mapping[str, Any],
) -> list[str]:
    outputs = ticket.get("outputs") if isinstance(ticket.get("outputs"), Mapping) else {}
    hashes: set[str] = set()
    for note in outputs.get("notes") or []:
        hashes.add(hashlib.sha256(str(note).encode("utf-8")).hexdigest())
    for artifact in outputs.get("artifacts") or []:
        hashes.add(canonical_digest(artifact))
    ev_file = repo_path / ".planfile" / "evidence" / f"{ticket_id}.jsonl"
    if ev_file.exists() and ev_file.is_file() and not ev_file.is_symlink():
        hashes.add(hashlib.sha256(ev_file.read_bytes()).hexdigest())
    return sorted(hashes)


def _iter_sprint_tickets(sprint_data: Any) -> list[Mapping[str, Any]]:
    if not isinstance(sprint_data, Mapping):
        return []
    raw_tickets = sprint_data.get("tickets") or {}
    items = raw_tickets.values() if isinstance(raw_tickets, Mapping) else raw_tickets
    return [item for item in items if isinstance(item, Mapping) and item.get("id")]


def read_local_proposal_bindings(
    repo_dir: str | Path,
    incoming_proposals: Sequence[TicketProposalV1 | Mapping[str, Any]],
    *,
    scope: str,
    revision: str | None = None,
    schema: str = SNAPSHOT_SCHEMA_V1,
) -> dict[str, Any]:
    """Read cross-sprint Planfile bindings into validated snapshots without mutations.

    Reads ``current``, ``backlog``, and archived sprints via ``PlanfileStore``
    read-only methods only (never rebuilds indexes or writes files).
    """
    from planfile.core.store import PlanfileStore

    incoming_validated: list[TicketProposalV1] = []
    incoming_by_key: dict[str, tuple[TicketProposalV1, bytes]] = {}
    for entry in incoming_proposals:
        if isinstance(entry, TicketProposalV1):
            proposal = TicketProposalV1.model_validate(
                entry.model_dump(mode="json", by_alias=True)
            )
            raw_bytes = proposal.canonical_json().encode("utf-8")
        elif isinstance(entry, Mapping):
            proposal = TicketProposalV1.model_validate(dict(entry))
            raw_bytes = json.dumps(
                dict(entry),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        else:
            raise ValueError("expected TicketProposalV1 or mapping")
        if proposal.dedupe_key in incoming_by_key:
            raise ValueError("duplicate identity")
        incoming_validated.append(proposal)
        incoming_by_key[proposal.dedupe_key] = (proposal, raw_bytes)

    repo_path = Path(repo_dir)
    rev_is_hex = isinstance(revision, str) and _REV_RE.fullmatch(revision) is not None
    effective_rev: str | None = revision if rev_is_hex else (
        revision if revision is None or revision == UNKNOWN_REVISION else UNKNOWN_REVISION
    )
    if not rev_is_hex and revision not in (None, UNKNOWN_REVISION):
        raise ValueError("snapshot metadata")
    incoming_complete = rev_is_hex
    incoming_raw_map = {key: raw for key, (_, raw) in incoming_by_key.items()}
    incoming_snap = build_snapshot_from_proposals(
        incoming_validated,
        scope=scope,
        revision=effective_rev if incoming_complete else (effective_rev or UNKNOWN_REVISION),
        complete=incoming_complete,
        raw_payloads=incoming_raw_map,
        schema=schema,
    )

    if not repo_path.exists() or not (repo_path / ".planfile").exists():
        availability = "UNKNOWN" if not repo_path.exists() else "PRESENT_NO_PLANFILE"
        empty_rev = effective_rev or UNKNOWN_REVISION
        empty_base: dict[str, Any] = {
            "schema": schema,
            "scope": scope,
            "revision": empty_rev,
            "complete": False,
            "tickets": [],
        }
        empty_local: dict[str, Any] = {
            "schema": schema,
            "scope": scope,
            "revision": empty_rev,
            "complete": False,
            "tickets": [],
        }
        validate_snapshot(empty_base)
        validate_snapshot(empty_local)
        return {
            "scope": scope,
            "repo_dir": str(repo_path),
            "availability": availability,
            "complete": False,
            "revision": empty_rev,
            "base": empty_base,
            "local": empty_local,
            "incoming": incoming_snap,
            "bindings": {},
            "authority": False,
            "auto_import": False,
        }

    store = PlanfileStore(repo_path)
    tickets_by_id: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for summary in store.list_sprint_summaries():
        sprint_id = str(summary["id"])
        for ticket in _iter_sprint_tickets(store.load_sprint(sprint_id)):
            tid = str(ticket["id"])
            if tid not in tickets_by_id:
                tickets_by_id[tid] = (sprint_id, ticket)
    for ticket in _iter_sprint_tickets(store.load_backlog()):
        tid = str(ticket["id"])
        if tid not in tickets_by_id:
            tickets_by_id[tid] = ("backlog", ticket)

    hits_by_key: dict[str, list[tuple[str, Mapping[str, Any]]]] = {}
    for sprint_id, ticket in tickets_by_id.values():
        labels = ticket.get("labels") or []
        src = ticket.get("source") if isinstance(ticket.get("source"), Mapping) else {}
        ctx = src.get("context") if isinstance(src.get("context"), Mapping) else {}
        dks = {
            item[len("dedupe:"):]
            for item in labels
            if isinstance(item, str) and item.startswith("dedupe:")
        }
        pid = ctx.get("proposal_id") or ctx.get("finding_id")
        if isinstance(pid, str) and pid:
            dks.add(f"scope:{pid}")
        for dk in dks:
            if dk in incoming_by_key:
                hits_by_key.setdefault(dk, []).append((sprint_id, ticket))

    base_rows: list[dict[str, Any]] = []
    local_rows: list[dict[str, Any]] = []
    bindings: dict[str, dict[str, Any]] = {}
    snapshot_complete = rev_is_hex

    for dk in sorted(incoming_by_key):
        tp_in, _ = incoming_by_key[dk]
        hits = hits_by_key.get(dk, [])
        if not hits:
            continue
        if len(hits) > 1:
            snapshot_complete = False
            bindings[dk] = {
                "identity_conflict": True,
                "matched_ticket_ids": sorted(str(h[1].get("id")) for h in hits),
                "matched_sprints": sorted(h[0] for h in hits),
                "local_base_delta_kind": "IDENTITY_CONFLICT",
            }
            continue

        sprint_id, ticket = hits[0]
        tid = str(ticket["id"])
        raw_status = str(ticket.get("status") or "unknown").lower()
        local_state = _LOCAL_STATE_MAP.get(raw_status, "UNKNOWN")
        local_prop_dict, ctx = _extract_local_proposal_dict(ticket, dk, tp_in.proposal_id)
        tp_local = TicketProposalV1.model_validate(local_prop_dict)
        local_raw_sha = hashlib.sha256(tp_local.canonical_json().encode("utf-8")).hexdigest()
        ev_hashes = _collect_ticket_evidence_hashes(repo_path, tid, ticket)

        base_hash = ctx.get("proposal_hash") if isinstance(ctx.get("proposal_hash"), str) else None
        base_row: dict[str, Any] | None = None
        delta_kind = "BASE_HASH_MISSING"
        local_gaps: list[str] = []
        if base_hash is not None and _DIGEST_RE.fullmatch(base_hash):
            if tp_local.proposal_hash == base_hash:
                delta_kind = "EXACT_MATCH"
                base_row = {
                    "proposal_id": tp_local.proposal_id,
                    "dedupe_key": dk,
                    "proposal_hash": tp_local.proposal_hash,
                    "raw_sha256": local_raw_sha,
                    "state": "OPEN",
                    "evidence_hashes": [],
                    "gap_codes": [],
                }
            elif IMPACT_RADAR_MARKER in str(local_prop_dict["description"]):
                stripped = dict(local_prop_dict)
                stripped["description"] = str(local_prop_dict["description"]).split(
                    IMPACT_RADAR_MARKER, 1
                )[0]
                tp_stripped = TicketProposalV1.model_validate(stripped)
                if tp_stripped.proposal_hash == base_hash:
                    delta_kind = "IMPACT_RADAR_ONLY"
                    base_row = {
                        "proposal_id": tp_stripped.proposal_id,
                        "dedupe_key": dk,
                        "proposal_hash": tp_stripped.proposal_hash,
                        "raw_sha256": hashlib.sha256(
                            tp_stripped.canonical_json().encode("utf-8")
                        ).hexdigest(),
                        "state": "OPEN",
                        "evidence_hashes": [],
                        "gap_codes": [],
                    }
                else:
                    delta_kind = "LOCAL_ADAPTATION"
                    local_gaps.append("GAP-BASE-TEXT-UNAVAILABLE")
            else:
                delta_kind = "LOCAL_ADAPTATION"
                local_gaps.append("GAP-BASE-TEXT-UNAVAILABLE")

            if base_row is None:
                base_row = {
                    "proposal_id": tp_in.proposal_id,
                    "dedupe_key": dk,
                    "proposal_hash": base_hash,
                    "raw_sha256": canonical_digest({
                        "metadata_only_base_text_unavailable": True,
                        "proposal_hash": base_hash,
                    }),
                    "state": "OPEN",
                    "evidence_hashes": [],
                    "gap_codes": ["GAP-BASE-TEXT-UNAVAILABLE"],
                }

        if base_row is not None:
            base_rows.append(base_row)
        local_rows.append({
            "proposal_id": tp_local.proposal_id,
            "dedupe_key": dk,
            "proposal_hash": tp_local.proposal_hash,
            "raw_sha256": local_raw_sha,
            "state": local_state,
            "evidence_hashes": ev_hashes,
            "gap_codes": local_gaps,
        })
        bindings[dk] = {
            "identity_conflict": False,
            "native_ticket_id": tid,
            "local_sprint": sprint_id,
            "local_status_raw": raw_status,
            "local_base_delta_kind": delta_kind,
            "evidence_count": len(ev_hashes),
        }

    snap_rev = effective_rev if snapshot_complete else (effective_rev or UNKNOWN_REVISION)
    base_snap: dict[str, Any] = {
        "schema": schema,
        "scope": scope,
        "revision": snap_rev,
        "complete": snapshot_complete,
        "tickets": base_rows,
    }
    local_snap: dict[str, Any] = {
        "schema": schema,
        "scope": scope,
        "revision": snap_rev,
        "complete": snapshot_complete,
        "tickets": local_rows,
    }
    validate_snapshot(base_snap)
    validate_snapshot(local_snap)
    return {
        "scope": scope,
        "repo_dir": str(repo_path),
        "availability": "PRESENT",
        "complete": snapshot_complete,
        "revision": snap_rev,
        "base": base_snap,
        "local": local_snap,
        "incoming": incoming_snap,
        "bindings": bindings,
        "authority": False,
        "auto_import": False,
    }
