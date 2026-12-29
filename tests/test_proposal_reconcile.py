# SPDX-License-Identifier: Apache-2.0
"""Tests for read-only three-way TicketProposalV1 reconciliation and return packages."""

from __future__ import annotations

import copy
import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from planfile.contracts import TicketProposalV1
from planfile.proposal_reconcile import (
    APPROVED_SOURCE_SCHEMA_V1,
    REPORT_SCHEMA_V1,
    RETURN_PACKAGE_SCHEMA_V1,
    SNAPSHOT_SCHEMA_DRAFT,
    SNAPSHOT_SCHEMA_V1,
    build_change_materials,
    build_snapshot_from_proposals,
    compare_snapshots,
    create_return_package,
    incremental_index,
)


def _row(
    item_id: str,
    digest_char: str,
    state: str = "OPEN",
    raw_char: str | None = None,
) -> dict[str, Any]:
    return {
        "proposal_id": f"demo/{item_id}",
        "dedupe_key": f"scope:demo/{item_id}",
        "proposal_hash": digest_char * 64,
        "raw_sha256": (raw_char or digest_char) * 64,
        "state": state,
        "evidence_hashes": ["e" * 64],
        "gap_codes": ["GAP-FIXTURE"],
    }


def _snap(
    *rows: dict[str, Any],
    complete: bool = True,
    scope: str = "scope://github.com/demo/project",
    schema: str = SNAPSHOT_SCHEMA_V1,
) -> dict[str, Any]:
    return {
        "schema": schema,
        "scope": scope,
        "revision": "a" * 40,
        "complete": complete,
        "tickets": list(rows),
    }


def _outcome(base: dict[str, Any], local: dict[str, Any], incoming: dict[str, Any]) -> str:
    return str(compare_snapshots(base, local, incoming)["decisions"][0]["outcome"])


def _proposal_dict(
    *,
    proposal_id: str = "atlas:demo:1",
    dedupe_key: str = "atlas:demo:1",
    priority: str = "high",
    labels: list[str] | None = None,
    files: list[str] | None = None,
    criteria: list[str] | None = None,
    reverse_keys: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": "planfile.ticket-proposal.v1",
        "proposal_id": proposal_id,
        "dedupe_key": dedupe_key,
        "name": "Reconcile synthetic proposal",
        "priority": priority,
        "source": {
            "tool": "atlas",
            "tool_version": "6.47",
            "finding_id": "finding-1",
        },
        "labels": labels if labels is not None else ["alpha", "beta"],
        "files": files if files is not None else ["planfile/a.py", "planfile/b.py"],
        "acceptance_criteria": criteria if criteria is not None else ["Tests pass"],
    }
    if reverse_keys:
        return {k: payload[k] for k in reversed(list(payload))}
    return payload


def _diff_fixture() -> tuple[tuple[dict[str, Any], dict[str, Any], dict[str, Any]], dict[str, Any]]:
    texts = {"base": "limit=1\n", "local": "limit=2\n", "incoming": "limit=3\n"}
    snaps = []
    for key, ch in (("base", "a"), ("local", "b"), ("incoming", "c")):
        r = _row("x", ch)
        r["raw_sha256"] = hashlib.sha256(texts[key].encode("utf-8")).hexdigest()
        snaps.append(_snap(r))
    approved = {
        "schema": APPROVED_SOURCE_SCHEMA_V1,
        "scope": snaps[0]["scope"],
        "synthetic_fixture_only": True,
        "records": [{"dedupe_key": "scope:demo/x", "versions": texts}],
    }
    return (snaps[0], snaps[1], snaps[2]), approved


def test_three_way_outcomes_matrix() -> None:
    assert _outcome(_snap(_row("1", "a")), _snap(_row("1", "a")), _snap(_row("1", "a", raw_char="b"))) == "NO_CHANGE"
    assert _outcome(_snap(), _snap(), _snap(_row("1", "a"))) == "REVIEW_NEW"
    assert _outcome(_snap(_row("1", "a")), _snap(_row("1", "a")), _snap(_row("1", "b"))) == "REVIEW_UPDATE"
    assert _outcome(_snap(_row("1", "a")), _snap(_row("1", "b")), _snap(_row("1", "a"))) == "KEEP_LOCAL"
    assert _outcome(_snap(_row("1", "a")), _snap(_row("1", "b")), _snap(_row("1", "c"))) == "HOLD"
    assert _outcome(_snap(_row("1", "a")), _snap(_row("1", "a", "DONE")), _snap(_row("1", "b"))) == "HOLD"
    assert _outcome(_snap(_row("1", "a")), _snap(_row("1", "a", "IN_PROGRESS")), _snap(_row("1", "b"))) == "HOLD"
    assert _outcome(_snap(_row("1", "a")), _snap(_row("1", "a", "REVIEW")), _snap(_row("1", "b"))) == "HOLD"
    assert _outcome(_snap(_row("1", "a")), _snap(), _snap(_row("1", "b"))) == "HOLD"
    assert _outcome(_snap(), _snap(complete=False), _snap(_row("1", "b"))) == "HOLD"
    assert _outcome(_snap(_row("1", "a")), _snap(_row("1", "a")), _snap()) == "KEEP_LOCAL"


def test_identity_conflict_returns_hold() -> None:
    other = _row("2", "a")
    other["dedupe_key"] = "scope:demo/1"
    assert _outcome(_snap(_row("1", "a")), _snap(_row("1", "a")), _snap(other)) == "HOLD"


def test_cross_scope_duplicate_secret_and_schema_mismatch_rejected() -> None:
    with pytest.raises(ValueError, match="cross-scope"):
        compare_snapshots(_snap(), _snap(scope="scope://github.com/other/project"), _snap())

    with pytest.raises(ValueError, match="duplicate identity"):
        compare_snapshots(_snap(), _snap(_row("1", "a"), _row("1", "b")), _snap())

    bad = _row("1", "a")
    bad["password"] = "placeholder"
    with pytest.raises(ValueError, match="ticket metadata"):
        compare_snapshots(_snap(), _snap(bad), _snap())

    with pytest.raises(ValueError, match="schema_mismatch"):
        compare_snapshots(_snap(schema=SNAPSHOT_SCHEMA_V1), _snap(schema=SNAPSHOT_SCHEMA_DRAFT), _snap(schema=SNAPSHOT_SCHEMA_V1))


def test_determinism_immutability_and_no_authority() -> None:
    base, local, incoming = _snap(_row("1", "a")), _snap(_row("1", "b")), _snap(_row("1", "c"))
    before = copy.deepcopy((base, local, incoming))
    res = compare_snapshots(base, local, incoming)
    assert res == compare_snapshots(base, local, incoming)
    assert (base, local, incoming) == before
    assert res["schema"] == REPORT_SCHEMA_V1
    assert res["authority"] is False
    assert res["auto_import"] is False
    assert res["production_gate"] == "HOLD"
    assert res["decisions"][0]["authority"] is False
    assert res["decisions"][0]["auto_import"] is False
    assert res["decisions"][0]["local_gaps"] == ["GAP-FIXTURE"]


def test_incremental_index_classifications() -> None:
    assert incremental_index(_snap(_row("1", "a")), _snap(_row("1", "a", raw_char="b")))[0]["status"] == "FORMAT_ONLY"
    assert incremental_index(_snap(_row("1", "a")), _snap(complete=False))[0]["status"] == "UNKNOWN"
    assert incremental_index(_snap(_row("1", "a")), _snap(_row("1", "b", raw_char="a")))[0]["status"] == "DIGEST_CONFLICT"


def test_return_package_hashes_no_overwrite_and_atomic_failure(tmp_path: Path) -> None:
    archive_path = tmp_path / "report.zip"
    base, local, incoming = _snap(_row("1", "a")), _snap(_row("1", "b")), _snap(_row("1", "c"))
    manifest = create_return_package(base, local, incoming, archive_path)
    assert manifest["schema"] == RETURN_PACKAGE_SCHEMA_V1
    assert manifest["authority"] is False
    assert manifest["auto_import"] is False
    assert manifest["production_gate"] == "HOLD"
    assert manifest["native_store_readback"] == "NOT_RUN"

    with zipfile.ZipFile(archive_path) as zf:
        assert zf.testzip() is None
        assert json.loads(zf.read("manifest.json")) == manifest
        assert {
            k: hashlib.sha256(zf.read(k)).hexdigest() for k in manifest["files"]
        } == manifest["files"]

    saved = archive_path.read_bytes()
    with pytest.raises(FileExistsError):
        create_return_package(base, local, incoming, archive_path)
    assert archive_path.read_bytes() == saved

    bad_path = tmp_path / "invalid.zip"
    with pytest.raises(ValueError, match="cross-scope"):
        create_return_package(_snap(), _snap(scope="scope://github.com/x/y"), _snap(), bad_path)
    assert not bad_path.exists()


def test_change_materials_source_diffs_and_guards() -> None:
    (base, local, incoming), approved = _diff_fixture()
    files = build_change_materials(base, local, incoming, approved)
    assert len([k for k in files if k.endswith(".source.diff")]) == 3
    diff_bytes = next(v for k, v in files.items() if k.endswith("base-to-local.source.diff"))
    assert b"-limit=1" in diff_bytes
    assert b"+limit=2" in diff_bytes
    assert b"limit=2\n" in files[next(k for k in files if k.endswith("/local.txt"))]

    meta_only = build_change_materials(base, local, incoming)
    assert not any(k.endswith(".txt") for k in meta_only)
    assert any(k.endswith(".metadata.diff") for k in meta_only)

    bad_approved = copy.deepcopy(approved)
    bad_approved["records"][0]["versions"]["local"] = "wrong"
    with pytest.raises(ValueError, match="digest mismatch"):
        build_change_materials(base, local, incoming, bad_approved)

    non_fixture = copy.deepcopy(approved)
    non_fixture["synthetic_fixture_only"] = False
    with pytest.raises(ValueError, match="synthetic source fixtures"):
        build_change_materials(base, local, incoming, non_fixture)


def test_native_ticket_proposal_v1_format_only_vs_semantic_change() -> None:
    scope = "scope://github.com/semcod/planfile"
    rev = "b" * 40
    first_raw = _proposal_dict(labels=["alpha", "beta"], files=["planfile/a.py", "planfile/b.py"])
    permuted_raw = _proposal_dict(
        labels=["beta", "alpha"],
        files=["planfile/b.py", "planfile/a.py"],
        reverse_keys=True,
    )
    changed_raw = _proposal_dict(priority="critical", criteria=["Tests pass", "Docs updated"])

    snap_base = build_snapshot_from_proposals([first_raw], scope=scope, revision=rev)
    snap_permuted = build_snapshot_from_proposals([permuted_raw], scope=scope, revision=rev)
    snap_changed = build_snapshot_from_proposals(
        [TicketProposalV1.model_validate(changed_raw)],
        scope=scope,
        revision=rev,
    )

    assert snap_base["tickets"][0]["raw_sha256"] != snap_permuted["tickets"][0]["raw_sha256"]
    assert snap_base["tickets"][0]["proposal_hash"] == snap_permuted["tickets"][0]["proposal_hash"]
    assert incremental_index(snap_base, snap_permuted)[0]["status"] == "FORMAT_ONLY"
    assert _outcome(snap_base, snap_base, snap_permuted) == "NO_CHANGE"
    assert _outcome(snap_base, snap_base, snap_changed) == "REVIEW_UPDATE"


def test_native_ticket_proposal_v1_rejects_smuggled_authority_fields() -> None:
    bad = _proposal_dict()
    bad["executor"] = "agent:unauthorized"
    with pytest.raises(ValidationError):
        build_snapshot_from_proposals([bad], scope="scope://github.com/semcod/planfile", revision="c" * 40)
