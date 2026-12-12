from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.commands import _build_app
from planfile.core.fastio import mirror_path
from planfile.core.history_reconcile import (
    HistoryReconcileError,
    audit_history_ownership,
    reconcile_history_ownership,
)
from planfile.core.store import Store


@pytest.fixture(params=["single-yaml", "sharded-yaml"])
def pf(tmp_path: Path, request):
    planfile = Planfile(str(tmp_path))
    if request.param == "sharded-yaml":
        planfile.store.migrate_to_sharded_yaml(shard_size=10)
    return planfile


def _seed_locator(store: Store, locations: dict[str, str]) -> None:
    with store.mutation_lock():
        store._write_yaml_atomic(
            store._history_locations_path,
            {"schema": "planfile.history-locations/v1", "tickets": locations},
            allow_unicode=True,
        )
    if hasattr(store, "_yaml_cache"):
        store._yaml_cache.pop(str(store._history_locations_path), None)


def _write_sprint(store: Store, sprint_id: str, tickets: dict[str, dict]) -> None:
    if store._uses_sharded_storage():
        storage = store._sharded_storage()
        storage.ensure_sprint(sprint_id)
        for tid, rec in tickets.items():
            storage.upsert_ticket(sprint_id, tid, rec)
        return
    path = store._sprint_file(sprint_id)
    store._write_yaml_atomic(
        path,
        {"sprint": {"id": sprint_id, "name": sprint_id, "tickets": tickets}},
        allow_unicode=True,
    )


def _sample_ticket(
    tid: str,
    *,
    sprint: str = "current",
    status: str = "open",
    exec_state: str = "ready",
    restored: bool = False,
) -> dict:
    execution: dict = {"state": exec_state}
    if restored:
        execution["restored_from_history"] = True
        execution["restored_taskfile_fix"] = True
    return {
        "id": tid,
        "name": f"Ticket {tid}",
        "status": status,
        "priority": "normal",
        "sprint": sprint,
        "updated_at": "2026-10-19T10:35:24+00:00",
        "execution": execution,
        "history": [{"at": "2026-10-01T00:00:00+00:00", "action": "archived"}],
    }


def _check_monag_invariant(base_dir: Path) -> list[str]:
    hl_path = base_dir / "index" / "history-locations.yaml"
    hl = (yaml.safe_load(hl_path.read_text(encoding="utf-8")) or {}).get("tickets") or {} if hl_path.exists() else {}
    rows: list[tuple[str, str]] = []
    for sp in sorted((base_dir / "sprints").glob("*.yaml")):
        data = yaml.safe_load(sp.read_text(encoding="utf-8")) or {}
        tickets = (data.get("sprint") or {}).get("tickets") or {}
        for tid in tickets:
            rows.append((str(tid), sp.stem))
    errors = []
    for tid, owner in hl.items():
        if any(r[0] == tid for r in rows) and not any(r == (tid, owner) for r in rows):
            errors.append(f"{hl_path}: {tid}: canonical history owner unavailable")
    return errors


def test_empty_owner_archive_with_active_restored_ticket_reconciles_atomically(pf: Planfile):
    store = pf.store
    _write_sprint(store, "history-2026-10-01", {})
    _write_sprint(store, "history-2026-10-05", {"KEEP-001": _sample_ticket("KEEP-001", sprint="history-2026-10-05", status="done", exec_state="done")})
    _write_sprint(store, "current", {"STARTER-003": _sample_ticket("STARTER-003", sprint="current", status="open", exec_state="ready", restored=True)})
    _seed_locator(store, {"STARTER-003": "history-2026-10-01", "KEEP-001": "history-2026-10-05"})

    before_locator_bytes = store._history_locations_path.read_bytes()
    report = audit_history_ownership(store)
    assert report["read_only"] is True
    assert report["inconsistent_count"] == 1
    assert report["repairable_count"] == 1
    assert report["blocked_count"] == 0
    finding = report["findings"][0]
    assert finding["ticket_id"] == "STARTER-003"
    assert finding["classification"] == "missing_owner_unique_active_restored"
    assert finding["declared_owner"] == "history-2026-10-01"
    assert finding["declared_owner_exists"] is True
    assert finding["owners"][0]["restored_from_history"] is True
    assert finding["proposed_action"] == {
        "op": "remove_stale_locator",
        "from_sprint": "history-2026-10-01",
        "active_sprint": "current",
    }
    assert store._history_locations_path.read_bytes() == before_locator_bytes

    plan = reconcile_history_ownership(store, expect_digest=report["state_digest"], apply=False)
    assert plan["applied"] is False
    assert len(plan["planned_changes"]) == 1
    assert store._history_locations_path.read_bytes() == before_locator_bytes

    result = reconcile_history_ownership(
        store,
        expect_digest=report["state_digest"],
        actor="operator:test",
        reason="reconcile restored STARTER-003 after audit",
        apply=True,
    )
    assert result["applied"] is True
    assert result["before_locator_sha256"] != result["after_locator_sha256"]
    assert store._history_locations() == {"KEEP-001": "history-2026-10-05"}
    assert Store(store.project_dir)._history_locations() == {"KEEP-001": "history-2026-10-05"}
    mirror = json.loads(mirror_path(store._history_locations_path).read_text(encoding="utf-8"))
    assert mirror["data"]["tickets"] == {"KEEP-001": "history-2026-10-05"}

    ticket = store.get_ticket("STARTER-003")
    assert ticket is not None
    assert ticket.status == "open"
    assert len(ticket.history) == 1
    if store._uses_sharded_storage():
        raw_ticket = store._sharded_storage().get_ticket("current", "STARTER-003")
    else:
        raw_sprint = yaml.safe_load(store._sprint_file("current").read_text(encoding="utf-8"))
        raw_ticket = raw_sprint["sprint"]["tickets"]["STARTER-003"]
    assert raw_ticket["execution"]["restored_from_history"] is True
    assert raw_ticket["execution"]["restored_taskfile_fix"] is True

    replay = reconcile_history_ownership(
        store,
        expect_digest=result["state_digest"],
        actor="operator:test",
        reason="replay check",
        ticket_ids=["STARTER-003"],
        apply=True,
    )
    assert replay["applied"] is False
    assert replay["already_consistent"] == ["STARTER-003"]
    assert replay["planned_changes"] == []


def test_missing_owner_archive_file_and_unique_relocated_history_sprint(pf: Planfile):
    store = pf.store
    _write_sprint(store, "current", {"INTR-006": _sample_ticket("INTR-006", sprint="current", restored=True)})
    _write_sprint(store, "history-2026-10-18", {"PLF-3162": _sample_ticket("PLF-3162", sprint="history-2026-10-18", status="blocked", exec_state="blocked")})
    _seed_locator(store, {"INTR-006": "history-2026-09-18", "PLF-3162": "history-2026-10-16"})

    report = audit_history_ownership(store)
    by_id = {f["ticket_id"]: f for f in report["findings"]}
    assert by_id["INTR-006"]["declared_owner_exists"] is False
    assert by_id["INTR-006"]["classification"] == "missing_owner_unique_active_restored"
    assert by_id["PLF-3162"]["classification"] == "missing_owner_unique_history_relocation"
    assert by_id["PLF-3162"]["proposed_action"] == {
        "op": "rebind_locator",
        "from_sprint": "history-2026-10-16",
        "to_sprint": "history-2026-10-18",
    }

    applied = reconcile_history_ownership(
        store,
        expect_digest=report["state_digest"],
        actor="operator:test",
        reason="rebind PLF-3162 and clear INTR-006",
        apply=True,
    )
    assert applied["applied"] is True
    assert store._history_locations() == {"PLF-3162": "history-2026-10-18"}
    assert audit_history_ownership(store)["inconsistent_count"] == 0


def test_refuses_duplicate_owners_terminal_active_and_orphaned_locators(tmp_path: Path):
    pf = Planfile(str(tmp_path))
    store = pf.store
    _write_sprint(store, "current", {
        "DUP-001": _sample_ticket("DUP-001", sprint="current", status="open"),
        "TERM-001": _sample_ticket("TERM-001", sprint="current", status="done", exec_state="done", restored=True),
    })
    _write_sprint(store, "history-2026-10-01", {
        "DUP-001": _sample_ticket("DUP-001", sprint="history-2026-10-01", status="done", exec_state="done"),
    })
    _seed_locator(store, {
        "DUP-001": "history-2026-10-01",
        "TERM-001": "history-2026-10-02",
        "ORPHAN-001": "history-2026-10-03",
    })
    before_bytes = store._history_locations_path.read_bytes()

    report = audit_history_ownership(store)
    by_id = {f["ticket_id"]: f for f in report["findings"]}
    assert by_id["DUP-001"]["blocker"] == "AMBIGUOUS_DUPLICATE_OWNER"
    assert by_id["TERM-001"]["blocker"] == "TERMINAL_RECORD_IN_ACTIVE_SPRINT"
    assert by_id["ORPHAN-001"]["blocker"] == "ORPHANED_LOCATOR_NO_RECORD"
    assert report["repairable_count"] == 0
    assert report["blocked_count"] == 3

    for tid in ("DUP-001", "TERM-001", "ORPHAN-001"):
        with pytest.raises(HistoryReconcileError) as exc_info:
            reconcile_history_ownership(
                store,
                expect_digest=report["state_digest"],
                actor="operator:test",
                reason="must fail closed",
                ticket_ids=[tid],
                apply=True,
            )
        assert exc_info.value.code == "BLOCKED_TICKETS_SELECTED"
    assert store._history_locations_path.read_bytes() == before_bytes


def test_concurrent_cas_change_refuses_repair_without_mutation(tmp_path: Path):
    pf = Planfile(str(tmp_path))
    store = pf.store
    _write_sprint(store, "history-2026-10-01", {})
    _write_sprint(store, "current", {"PLF-003": _sample_ticket("PLF-003", sprint="current", restored=True)})
    _seed_locator(store, {"PLF-003": "history-2026-10-01"})

    stale_digest = audit_history_ownership(store)["state_digest"]
    _write_sprint(store, "current", {"PLF-003": _sample_ticket("PLF-003", sprint="current", status="in_progress", restored=True)})
    before_bytes = store._history_locations_path.read_bytes()

    with pytest.raises(HistoryReconcileError) as exc_info:
        reconcile_history_ownership(
            store,
            expect_digest=stale_digest,
            actor="operator:test",
            reason="stale digest",
            apply=True,
        )
    assert exc_info.value.code == "CAS_DIGEST_MISMATCH"
    assert store._history_locations_path.read_bytes() == before_bytes


def test_interrupted_write_restores_exact_preimage_locator_and_mirror(tmp_path: Path, monkeypatch):
    pf = Planfile(str(tmp_path))
    store = pf.store
    _write_sprint(store, "history-2026-10-01", {})
    _write_sprint(store, "current", {"PLF-003": _sample_ticket("PLF-003", sprint="current", restored=True)})
    _seed_locator(store, {"PLF-003": "history-2026-10-01"})

    before_locator = store._history_locations_path.read_bytes()
    before_mirror = mirror_path(store._history_locations_path).read_bytes()
    digest = audit_history_ownership(store)["state_digest"]

    def failing_write(path, data, *, allow_unicode=False):
        path.write_text("corrupted: true\n", encoding="utf-8")
        raise OSError("simulated disk interruption")

    monkeypatch.setattr(store, "_write_yaml_atomic", failing_write)
    with pytest.raises(OSError, match="simulated disk interruption"):
        reconcile_history_ownership(
            store,
            expect_digest=digest,
            actor="operator:test",
            reason="interrupted write test",
            apply=True,
        )
    assert store._history_locations_path.read_bytes() == before_locator
    assert mirror_path(store._history_locations_path).read_bytes() == before_mirror


def test_cli_history_audit_and_reconcile_and_monag_compatibility(tmp_path: Path):
    pf = Planfile(str(tmp_path))
    store = pf.store
    _write_sprint(store, "history-2026-10-01", {})
    _write_sprint(store, "current", {"PLF-003": _sample_ticket("PLF-003", sprint="current", restored=True)})
    _seed_locator(store, {"PLF-003": "history-2026-10-01"})

    assert _check_monag_invariant(store.base_dir) == [
        f"{store._history_locations_path}: PLF-003: canonical history owner unavailable"
    ]

    runner = CliRunner()
    app = _build_app()
    audit_res = runner.invoke(app, ["storage", "history-audit", "--project", str(tmp_path), "--json"])
    assert audit_res.exit_code == 0, audit_res.output
    audit_doc = json.loads(audit_res.stdout)
    assert audit_doc["repairable_count"] == 1

    apply_res = runner.invoke(
        app,
        [
            "storage", "history-reconcile",
            "--project", str(tmp_path),
            "--expect-digest", audit_doc["state_digest"],
            "--actor", "operator:cli",
            "--reason", "fix PLF-003 locator",
            "--apply", "--json",
        ],
    )
    assert apply_res.exit_code == 0, apply_res.output
    apply_doc = json.loads(apply_res.stdout)
    assert apply_doc["applied"] is True
    assert _check_monag_invariant(store.base_dir) == []

    monag_src = Path("/home/tom/github/semcod/monag/src")
    if monag_src.is_dir():
        sys.path.insert(0, str(monag_src))
        from monag.resume import planfile as monag_read_planfile

        _, _, monag_errors = monag_read_planfile(tmp_path)
        assert not any("canonical history owner unavailable" in str(e) for e in monag_errors)
