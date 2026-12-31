"""Regression tests for reading github.state.yaml ticket_map in fleet-audit (PLF-26212)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from planfile.cli.groups.sync import fleet_audit
from planfile.cli.groups.sync.fleet_audit import audit_fleet_stores
from planfile.project_paths import OPERATIONAL_RECEIPT_FILENAME
from planfile.sync.state import SyncState


def _write_yaml(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def _make_git_store(
    path: Path,
    tickets: dict,
    *,
    repo: str | None = "org/alpha",
    state: dict | None = None,
) -> Path:
    (path / ".git").mkdir(parents=True, exist_ok=True)
    if repo:
        _write_yaml(path / ".planfile/github.planfile.yaml", {"integrations": {"github": {"repo": repo}}})
    _write_yaml(path / ".planfile/sprints/current.yaml", {"sprint": {"tickets": tickets}})
    if state is not None:
        _write_yaml(path / ".planfile/sync/github.state.yaml", state)
    return path / ".planfile"


def _ticket(status: str = "open", integration: list[str] | None = None, **extra: object) -> dict:
    return {"name": "fixture", "status": status, "integration": integration, **extra}


def test_state_map_entry_without_ticket_sync_field(tmp_path: Path) -> None:
    _make_git_store(
        tmp_path / "repo",
        {"PLF-001": _ticket(integration=["github"])},
        repo="org/alpha",
        state={
            "schema": "planfile.sync-state/v2",
            "backend": "github",
            "repository": "org/alpha",
            "repository_id": 123456,
            "ticket_map": {"PLF-001": "42"},
        },
    )
    report = audit_fleet_stores(tmp_path)
    obs = report["store_observations"][0]
    row = obs["tickets"][0]
    assert row["local_issue_reference"] == "42"
    assert row["ticket_issue_reference"] is None
    assert row["state_issue_reference"] == "42"
    assert row["reference_source"] == "github_state_map"
    assert row["local_link_kind"] == "state_map_only"
    assert row["reference_status"] == "UNVERIFIED_REMOTE"
    assert row["repository_id"] == "123456"
    assert row["repository_id_status"] == "valid"
    assert row["duplicate_creation_proposed"] is False
    assert row["disposition"] == "HOLD"
    assert row["execution_allowed"] is False
    assert obs["counts"].get("existing_reference_from_state_map_only") == 1
    assert obs["counts"].get("candidate_requires_authorized_readback", 0) == 0


def test_matching_ticket_and_state_map_sources(tmp_path: Path) -> None:
    _make_git_store(
        tmp_path / "repo",
        {
            "PLF-001": _ticket(
                integration=["github"],
                sync={"github": {"id": "42", "repository": "org/alpha"}},
            )
        },
        repo="org/alpha",
        state={
            "schema": "planfile.sync-state/v2",
            "backend": "github",
            "repository": "org/alpha",
            "repository_id": "123456",
            "ticket_map": {"PLF-001": "42"},
        },
    )
    obs = audit_fleet_stores(tmp_path)["store_observations"][0]
    row = obs["tickets"][0]
    assert row["reference_status"] == "UNVERIFIED_REMOTE"
    assert row["reference_source"] == "ticket_and_state_map"
    assert row["local_link_kind"] == "matched_local_sources"
    assert row["local_issue_reference"] == "42"
    assert row["ticket_issue_reference"] == "42"
    assert row["state_issue_reference"] == "42"
    assert obs["counts"]["existing_reference_matched_sources"] == 1
    assert obs["counts"].get("candidate_requires_authorized_readback", 0) == 0


def test_conflicting_ticket_and_state_map_sources(tmp_path: Path) -> None:
    _make_git_store(
        tmp_path / "repo",
        {
            "PLF-001": _ticket(
                integration=["github"],
                sync={"github": {"id": "12", "repository": "org/alpha"}},
            )
        },
        repo="org/alpha",
        state={
            "schema": "planfile.sync-state/v2",
            "backend": "github",
            "repository": "org/alpha",
            "repository_id": 123456,
            "ticket_map": {"PLF-001": "42"},
        },
    )
    obs = audit_fleet_stores(tmp_path)["store_observations"][0]
    row = obs["tickets"][0]
    assert row["reference_status"] == "CONFLICT"
    assert row["reference_source"] == "ticket_and_state_map"
    assert row["local_link_kind"] == "issue_id_conflict"
    assert row["local_issue_reference"] is None
    assert row["ticket_issue_reference"] == "12"
    assert row["state_issue_reference"] == "42"
    assert row["disposition"] == "HOLD"
    assert row["duplicate_creation_proposed"] is False
    assert obs["counts"]["existing_reference_conflict"] == 1
    assert obs["counts"].get("candidate_requires_authorized_readback", 0) == 0


def test_different_repository_in_state_map_marks_conflict(tmp_path: Path) -> None:
    _make_git_store(
        tmp_path / "repo",
        {"PLF-001": _ticket(integration=["github"])},
        repo="org/alpha",
        state={
            "schema": "planfile.sync-state/v2",
            "backend": "github",
            "repository": "org/beta",
            "repository_id": 999,
            "ticket_map": {"PLF-001": "77"},
        },
    )
    obs = audit_fleet_stores(tmp_path)["store_observations"][0]
    row = obs["tickets"][0]
    assert row["reference_status"] == "CONFLICT"
    assert row["local_link_kind"] == "state_repository_conflict"
    assert row["repository_status"] == "state_repository_conflict"
    assert row["disposition"] == "HOLD"
    assert obs["counts"]["state_config_repository_conflict"] == 1
    assert obs["counts"]["state_repository_conflict"] == 1


def test_invalid_numeric_repository_id_held_as_conflict(tmp_path: Path) -> None:
    for idx, bad_id in enumerate((True, "abc", 0, "")):
        sub = tmp_path / f"r{idx}"
        _make_git_store(
            sub,
            {"PLF-001": _ticket(integration=["github"])},
            repo="org/alpha",
            state={
                "schema": "planfile.sync-state/v2",
                "backend": "github",
                "repository": "org/alpha",
                "repository_id": bad_id,
                "ticket_map": {"PLF-001": "55"},
            },
        )
    report = audit_fleet_stores(tmp_path)
    assert report["counts"]["state_repository_id_invalid"] == 4
    for obs in report["store_observations"]:
        row = obs["tickets"][0]
        assert row["repository_id"] is None
        assert row["repository_id_status"] == "invalid"
        assert row["reference_status"] == "CONFLICT"
        assert row["disposition"] == "HOLD"


def test_operational_copy_shares_the_native_sync_identity_without_writes(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    tickets = {
        "PLF-001": _ticket(integration=["github"]),
        "PLF-002": _ticket(integration=["github"], sync={"github": {"workspace_local_only": True}}),
    }
    canonical = _make_git_store(root / "alpha", tickets)
    copy = _make_git_store(tmp_path / "external", tickets)
    receipt = {
        "canonical_planfile_dir": str(canonical),
        "operational_base_dir": str(copy),
        "enabled": True,
        "status": "ready",
    }
    (copy / OPERATIONAL_RECEIPT_FILENAME).write_text(json.dumps(receipt), encoding="utf-8")
    expected = SyncState(copy, "github", "org/alpha").store_identity
    assert expected == SyncState(canonical, "github", "org/alpha").store_identity

    def snapshot() -> dict[Path, bytes | None]:
        return {p: p.read_bytes() if p.is_file() else None for p in tmp_path.rglob("*")}

    before = snapshot()
    report = audit_fleet_stores(root, extra_stores=[copy])
    assert report == audit_fleet_stores(root, extra_stores=[copy])
    assert snapshot() == before
    assert report["remote_reads"] == report["remote_writes"] == 0
    assert report["execution_allowed"] is False
    assert str(tmp_path) not in json.dumps(report)
    observations = report["store_observations"]
    assert {obs["scope"] for obs in observations} == {"git_repository", "explicit_operational"}
    for obs in observations:
        assert obs["store_identity"] == expected
        rows = obs["tickets"]
        assert len(rows) == 2
        assert {row["store_identity"] for row in rows} == {expected}
        assert sum(row["workspace_local_only"] for row in rows) == 1
        assert all(
            not row["execution_allowed"] and not row["duplicate_creation_proposed"] for row in rows
        )


@pytest.mark.parametrize("kind", ["unrelated", "invalid", "symlink", "oversized", "empty"])
def test_audit_ignores_unusable_identity_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    store = _make_git_store(tmp_path / "alpha", {"PLF-001": _ticket()})
    expected = SyncState(store, "github", "org/alpha").store_identity
    receipt = store / OPERATIONAL_RECEIPT_FILENAME
    payload = json.dumps({"canonical_planfile_dir": str(tmp_path / "other" / ".planfile")})
    if kind == "unrelated":
        (store / "operational-receipt.json").write_text(payload, encoding="utf-8")
    elif kind == "invalid":
        receipt.write_bytes(b"{")
    elif kind == "symlink":
        target = tmp_path / "other.json"
        target.write_text(payload, encoding="utf-8")
        receipt.symlink_to(target)
    elif kind == "oversized":
        monkeypatch.setattr(fleet_audit, "MAX_FILE_BYTES", 512)
        receipt.write_text(payload + " " * 513, encoding="utf-8")
    else:
        receipt.write_text(json.dumps({"canonical_planfile_dir": " "}), encoding="utf-8")

    (obs,) = audit_fleet_stores(tmp_path)["store_observations"]
    assert obs["store_identity"] == expected
    assert obs["tickets"][0]["store_identity"] == expected
    assert not (store / "sync").exists()


def test_same_ticket_id_in_two_stores_keeps_distinct_store_identity(tmp_path: Path) -> None:
    _make_git_store(
        tmp_path / "alpha",
        {"PLF-001": _ticket(integration=["github"])},
        repo="org/alpha",
        state={
            "schema": "planfile.sync-state/v2",
            "backend": "github",
            "repository": "org/alpha",
            "repository_id": 101,
            "ticket_map": {"PLF-001": "10"},
        },
    )
    _make_git_store(
        tmp_path / "beta",
        {"PLF-001": _ticket(integration=["github"])},
        repo="org/beta",
        state={
            "schema": "planfile.sync-state/v2",
            "backend": "github",
            "repository": "org/beta",
            "repository_id": 202,
            "ticket_map": {"PLF-001": "20"},
        },
    )
    report = audit_fleet_stores(tmp_path)
    by_repo = {o["configured_repository"]: o for o in report["store_observations"]}
    assert set(by_repo) == {"org/alpha", "org/beta"}
    alpha = by_repo["org/alpha"]
    beta = by_repo["org/beta"]
    assert alpha["store_identity"] != beta["store_identity"]
    assert alpha["local_locator_sha256"] != beta["local_locator_sha256"]
    assert alpha["tickets"][0]["local_issue_reference"] == "10"
    assert alpha["tickets"][0]["repository_id"] == "101"
    assert beta["tickets"][0]["local_issue_reference"] == "20"
    assert beta["tickets"][0]["repository_id"] == "202"


def test_workspace_local_only_and_reference_states_read_only(tmp_path: Path) -> None:
    _make_git_store(
        tmp_path / "repo",
        {
            "PLF-001": _ticket(integration=["github"]),
            "PLF-002": _ticket(integration=["github"]),
            "PLF-003": _ticket(integration=["github"], sync={"github": {"id": "3"}}),
            "PLF-004": _ticket(integration=["github"], sync={"github": {"id": "4"}}),
            "PLF-005": _ticket(integration=["github"], sync={"github": {"workspace_local_only": True}}),
        },
        repo="org/alpha",
        state={
            "schema": "planfile.sync-state/v2",
            "backend": "github",
            "repository": "org/alpha",
            "repository_id": 555,
            "ticket_map": {"PLF-002": "2", "PLF-003": "3", "PLF-004": "44"},
        },
    )
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    report = audit_fleet_stores(tmp_path)
    after = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    assert before == after
    assert report["remote_reads"] == 0 and report["remote_writes"] == 0
    assert report["production_gate"] == "HOLD" and report["duplicate_proposals"] == 0
    assert "INDEPENDENTLY_VERIFIED" in report["reference_verification_levels"]

    rows = {t["ticket_id"]: t for t in report["store_observations"][0]["tickets"]}
    assert rows["PLF-001"]["reference_status"] == "NONE"
    assert rows["PLF-002"]["reference_status"] == "UNVERIFIED_REMOTE"
    assert rows["PLF-003"]["reference_status"] == "UNVERIFIED_REMOTE"
    assert rows["PLF-004"]["reference_status"] == "CONFLICT"
    assert rows["PLF-005"]["workspace_local_only"] is True
    assert rows["PLF-005"]["reference_status"] == "NONE"
    assert all(r["reference_status"] != "INDEPENDENTLY_VERIFIED" for r in rows.values())
    assert all(r["disposition"] == "HOLD" and not r["duplicate_creation_proposed"] for r in rows.values())
    # Only PLF-001 lacks both reference and workspace_local_only.
    assert report["counts"]["candidate_requires_authorized_readback"] == 1
    assert report["counts"]["workspace_local_only"] == 1
    assert report["counts"]["missing_local_reference"] == 2


def test_symlink_state_file_and_v1_state_handled_safely(tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    _write_yaml(outside, {"ticket_map": {"PLF-001": "99"}})
    sym_store = _make_git_store(tmp_path / "sym", {"PLF-001": _ticket(integration=["github"])}, repo="org/sym")
    (sym_store / "sync").mkdir(parents=True, exist_ok=True)
    (sym_store / "sync/github.state.yaml").symlink_to(outside)

    _make_git_store(
        tmp_path / "v1",
        {"PLF-001": _ticket(integration=["github"])},
        repo="org/v1",
        state={"ticket_map": {"PLF-001": "7"}},
    )

    report = audit_fleet_stores(tmp_path)
    by_repo = {o["configured_repository"]: o for o in report["store_observations"]}
    sym = by_repo["org/sym"]
    assert sym["github_state"]["status"] == "unreadable"
    assert sym["counts"]["github_state_unreadable"] == 1
    assert sym["tickets"][0]["reference_status"] == "NONE"

    v1 = by_repo["org/v1"]
    assert v1["github_state"]["status"] == "ok"
    assert v1["github_state"]["repository_id_status"] == "missing"
    assert v1["tickets"][0]["local_issue_reference"] == "7"
    assert v1["tickets"][0]["reference_status"] == "UNVERIFIED_REMOTE"
    assert v1["tickets"][0]["disposition"] == "HOLD"
