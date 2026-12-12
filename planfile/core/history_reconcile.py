"""Read-only history ownership audit and CAS-fenced locator reconciliation."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

import yaml

from planfile.core.fastio import mirror_path
from planfile.core.operational_dsl import serialize as serialize_sodl

REPORT_SCHEMA = "planfile.history-reconciliation-report/v1"
RESULT_SCHEMA = "planfile.history-reconciliation-result/v1"
STATE_SCHEMA = "planfile.history-reconciliation-state/v1"
HISTORICAL_PREFIXES = ("history-", "archive-")
TERMINAL_STATUSES = frozenset({"done", "completed", "cancelled", "canceled", "closed", "archived"})
TERMINAL_EXEC_STATES = frozenset({"done", "completed", "cancelled", "canceled"})
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


class HistoryReconcileError(ValueError):
    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.details = details or {}


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _canonical_sha256(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    return _sha256_bytes(encoded)


def _is_historical(sprint_id: str) -> bool:
    return sprint_id.startswith(HISTORICAL_PREFIXES)


def _read_locator_raw(path: Path) -> tuple[bytes | None, str | None, dict[str, Any] | None, dict[str, str]]:
    if not path.exists():
        return None, None, None, {}
    raw = path.read_bytes()
    digest = _sha256_bytes(raw)
    parsed = yaml.safe_load(raw.decode("utf-8"))
    if parsed is None:
        return raw, digest, {}, {}
    if not isinstance(parsed, dict):
        raise HistoryReconcileError("INVALID_LOCATOR", "history-locations.yaml must be a mapping")
    raw_tickets = parsed.get("tickets", {})
    if raw_tickets is None:
        raw_tickets = {}
    if not isinstance(raw_tickets, dict):
        raise HistoryReconcileError("INVALID_LOCATOR", "history-locations.yaml tickets must be a mapping")
    locations = {str(tid): str(sprint) for tid, sprint in raw_tickets.items()}
    return raw, digest, parsed, locations


def _load_sprint_tickets_raw(store: Any) -> tuple[set[str], dict[str, list[dict[str, Any]]], list[list[Any]]]:
    sprint_names: set[str] = set()
    records_by_ticket: dict[str, list[dict[str, Any]]] = {}
    state_sprints: list[list[Any]] = []

    if store._uses_sharded_storage():
        storage = store._sharded_storage()
        sprint_ids = sorted(storage.sprint_ids())
        raw_sprints = []
        for sid in sprint_ids:
            loaded = storage.load_sprint(sid) or {}
            root = loaded.get("sprint", loaded) if isinstance(loaded, dict) else {}
            tickets = (root.get("tickets") or {}) if isinstance(root, dict) else {}
            raw_sprints.append((sid, tickets))
    else:
        raw_sprints = []
        for sprint_file in sorted(store._sprints_dir.glob("*.yaml")):
            sid = sprint_file.stem
            data = yaml.safe_load(sprint_file.read_bytes().decode("utf-8")) or {}
            if not isinstance(data, dict):
                raise HistoryReconcileError("INVALID_SPRINT", f"sprint file is not a mapping: {sprint_file.name}")
            root = data.get("sprint", data)
            tickets = root.get("tickets", {}) if isinstance(root, dict) else {}
            if tickets is None:
                tickets = {}
            if not isinstance(tickets, dict):
                raise HistoryReconcileError("INVALID_SPRINT", f"sprint tickets is not a mapping: {sprint_file.name}")
            raw_sprints.append((sid, tickets))

    for sid, tickets in raw_sprints:
        sprint_names.add(sid)
        sprint_hashes: list[list[str]] = []
        for tid in sorted(tickets):
            rec = tickets[tid]
            tid_str = str(tid)
            if not isinstance(rec, dict):
                raise HistoryReconcileError("INVALID_TICKET_RECORD", f"{sid}:{tid_str} is not a mapping")
            rec_hash = _canonical_sha256(rec)
            sprint_hashes.append([tid_str, rec_hash])
            execution = rec.get("execution") if isinstance(rec.get("execution"), dict) else {}
            records_by_ticket.setdefault(tid_str, []).append({
                "sprint": sid,
                "historical": _is_historical(sid),
                "status": str(rec.get("status") or "open").lower(),
                "execution_state": str(execution.get("state") or "").lower() or None,
                "restored_from_history": bool(execution.get("restored_from_history")),
                "restored_taskfile_fix": bool(execution.get("restored_taskfile_fix")),
                "updated_at": str(rec.get("updated_at") or "") or None,
                "record_sha256": rec_hash,
            })
        state_sprints.append([sid, sprint_hashes])

    return sprint_names, records_by_ticket, state_sprints


def _classify_ticket(
    ticket_id: str,
    declared_owner: str | None,
    owners: list[dict[str, Any]],
    sprint_names: set[str],
) -> dict[str, Any] | None:
    if len(owners) > 1:
        return {
            "ticket_id": ticket_id,
            "declared_owner": declared_owner,
            "declared_owner_exists": declared_owner in sprint_names if declared_owner else False,
            "owners": owners,
            "classification": "duplicate_owner",
            "repairable": False,
            "blocker": "AMBIGUOUS_DUPLICATE_OWNER",
            "proposed_action": None,
        }
    if declared_owner is None:
        return None
    declared_exists = declared_owner in sprint_names
    if any(o["sprint"] == declared_owner for o in owners):
        return None
    if not owners:
        return {
            "ticket_id": ticket_id,
            "declared_owner": declared_owner,
            "declared_owner_exists": declared_exists,
            "owners": [],
            "classification": "orphaned_locator_no_record",
            "repairable": False,
            "blocker": "ORPHANED_LOCATOR_NO_RECORD",
            "proposed_action": None,
        }
    actual = owners[0]
    if actual["historical"]:
        return {
            "ticket_id": ticket_id,
            "declared_owner": declared_owner,
            "declared_owner_exists": declared_exists,
            "owners": owners,
            "classification": "missing_owner_unique_history_relocation",
            "repairable": True,
            "blocker": None,
            "proposed_action": {
                "op": "rebind_locator",
                "from_sprint": declared_owner,
                "to_sprint": actual["sprint"],
            },
        }
    if actual["status"] in TERMINAL_STATUSES or actual["execution_state"] in TERMINAL_EXEC_STATES:
        return {
            "ticket_id": ticket_id,
            "declared_owner": declared_owner,
            "declared_owner_exists": declared_exists,
            "owners": owners,
            "classification": "terminal_record_in_active_sprint",
            "repairable": False,
            "blocker": "TERMINAL_RECORD_IN_ACTIVE_SPRINT",
            "proposed_action": None,
        }
    return {
        "ticket_id": ticket_id,
        "declared_owner": declared_owner,
        "declared_owner_exists": declared_exists,
        "owners": owners,
        "classification": "missing_owner_unique_active_restored",
        "repairable": True,
        "blocker": None,
        "proposed_action": {
            "op": "remove_stale_locator",
            "from_sprint": declared_owner,
            "active_sprint": actual["sprint"],
        },
    }


def audit_history_ownership(store: Any) -> dict[str, Any]:
    """Produce a read-only reconciliation report binding hashes, owners and exact findings."""
    locator_path = store._history_locations_path
    _, locator_sha256, _, locations = _read_locator_raw(locator_path)
    sprint_names, records_by_ticket, state_sprints = _load_sprint_tickets_raw(store)
    state_digest = _canonical_sha256({
        "schema": STATE_SCHEMA,
        "locator_sha256": locator_sha256,
        "sprints": state_sprints,
    })

    candidate_ids = set(locations) | {
        tid for tid, owners in records_by_ticket.items()
        if len(owners) > 1 and any(o["historical"] for o in owners)
    }
    findings: list[dict[str, Any]] = []
    for tid in sorted(candidate_ids):
        finding = _classify_ticket(tid, locations.get(tid), records_by_ticket.get(tid, []), sprint_names)
        if finding is not None:
            findings.append(finding)

    repairable = sum(1 for f in findings if f["repairable"])
    return {
        "schema": REPORT_SCHEMA,
        "read_only": True,
        "base_dir": str(store.base_dir),
        "locator_path": str(locator_path),
        "locator_sha256": locator_sha256,
        "state_digest": state_digest,
        "total_locator_entries": len(locations),
        "inconsistent_count": len(findings),
        "repairable_count": repairable,
        "blocked_count": len(findings) - repairable,
        "findings": findings,
    }


def _restore_bytes_atomic(path: Path, raw: bytes | None) -> None:
    if raw is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _select_findings(
    findings: list[dict[str, Any]],
    ticket_ids: list[str] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    by_id = {f["ticket_id"]: f for f in findings}
    if ticket_ids is None:
        repairable = [f for f in findings if f["repairable"]]
        blocked = [f for f in findings if not f["repairable"]]
        return repairable, blocked, []
    requested = list(dict.fromkeys(str(t) for t in ticket_ids))
    repairable, blocked, already_consistent = [], [], []
    for tid in requested:
        finding = by_id.get(tid)
        if finding is None:
            already_consistent.append(tid)
        elif finding["repairable"]:
            repairable.append(finding)
        else:
            blocked.append(finding)
    return repairable, blocked, already_consistent


def reconcile_history_ownership(
    store: Any,
    *,
    expect_digest: str | None = None,
    actor: str = "",
    reason: str = "",
    ticket_ids: list[str] | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    """Plan or apply bounded, CAS-fenced history locator reconciliation under mutation_lock."""
    if apply:
        if not isinstance(expect_digest, str) or not HEX64_RE.fullmatch(expect_digest):
            raise HistoryReconcileError("EXPECT_DIGEST_REQUIRED", "apply requires a 64-hex expect_digest from audit")
        if not isinstance(actor, str) or not actor.strip():
            raise HistoryReconcileError("ACTOR_REQUIRED", "apply requires a non-empty actor")
        if not isinstance(reason, str) or not reason.strip():
            raise HistoryReconcileError("REASON_REQUIRED", "apply requires a non-empty reason")
    elif expect_digest is not None and (not isinstance(expect_digest, str) or not HEX64_RE.fullmatch(expect_digest)):
        raise HistoryReconcileError("INVALID_EXPECT_DIGEST", "expect_digest must be a 64-hex SHA-256 digest")

    with store.mutation_lock():
        before_report = audit_history_ownership(store)
        if expect_digest is not None and before_report["state_digest"] != expect_digest:
            raise HistoryReconcileError(
                "CAS_DIGEST_MISMATCH",
                "store state changed since audit; re-run audit before applying",
                details={
                    "expected_digest": expect_digest,
                    "observed_digest": before_report["state_digest"],
                },
            )
        selected_repairable, blocked, already_consistent = _select_findings(before_report["findings"], ticket_ids)
        if ticket_ids is not None and blocked and apply:
            codes = sorted({str(b["blocker"]) for b in blocked})
            raise HistoryReconcileError(
                "BLOCKED_TICKETS_SELECTED",
                f"refusing repair for blocked ticket(s): {', '.join(codes)}",
                details={"blocked": blocked},
            )

        planned = [
            {
                "ticket_id": f["ticket_id"],
                "classification": f["classification"],
                "action": f["proposed_action"],
                "record_sha256": f["owners"][0]["record_sha256"],
            }
            for f in selected_repairable
        ]
        if not apply or not planned:
            return {
                "schema": RESULT_SCHEMA,
                "applied": False,
                "state_digest": before_report["state_digest"],
                "before_locator_sha256": before_report["locator_sha256"],
                "after_locator_sha256": before_report["locator_sha256"],
                "reconciled": [],
                "planned_changes": planned,
                "already_consistent": already_consistent,
                "blocked": blocked,
            }

        locator_path = store._history_locations_path
        locator_mirror = mirror_path(locator_path)
        before_raw, before_sha, before_doc, before_locations = _read_locator_raw(locator_path)
        before_mirror_raw = locator_mirror.read_bytes() if locator_mirror.exists() else None

        after_locations = dict(before_locations)
        for item in planned:
            tid = item["ticket_id"]
            op = item["action"]["op"]
            if op == "rebind_locator":
                after_locations[tid] = item["action"]["to_sprint"]
            elif op == "remove_stale_locator":
                after_locations.pop(tid, None)

        after_doc = dict(before_doc or {"schema": "planfile.history-locations/v1"})
        after_doc["tickets"] = dict(sorted(after_locations.items()))
        try:
            store._write_yaml_atomic(locator_path, after_doc, allow_unicode=True)
        except Exception:
            _restore_bytes_atomic(locator_path, before_raw)
            _restore_bytes_atomic(locator_mirror, before_mirror_raw)
            if hasattr(store, "_yaml_cache"):
                store._yaml_cache.pop(str(locator_path), None)
            raise
        if hasattr(store, "_yaml_cache"):
            store._yaml_cache.pop(str(locator_path), None)

        after_report = audit_history_ownership(store)
        event_line = serialize_sodl({
            "kind": "history_reconcile",
            "source": "planfile.history_reconcile",
            "ticket_id": planned[0]["ticket_id"] if len(planned) == 1 else "batch",
            "actor": actor.strip(),
            "oql": "storage.history_reconcile",
            "uri": "planfile://storage/history-reconcile/v1",
            "mode": "apply",
            "status": "applied",
            "data": {
                "reason": reason.strip(),
                "expect_digest": expect_digest,
                "before_locator_sha256": before_sha,
                "after_locator_sha256": after_report["locator_sha256"],
                "after_state_digest": after_report["state_digest"],
                "changes": planned,
            },
        })
        store._append_operational_line(event_line)

        return {
            "schema": RESULT_SCHEMA,
            "applied": True,
            "actor": actor.strip(),
            "reason": reason.strip(),
            "before_state_digest": before_report["state_digest"],
            "state_digest": after_report["state_digest"],
            "before_locator_sha256": before_sha,
            "after_locator_sha256": after_report["locator_sha256"],
            "reconciled": planned,
            "planned_changes": planned,
            "already_consistent": already_consistent,
            "blocked": after_report["findings"],
        }
