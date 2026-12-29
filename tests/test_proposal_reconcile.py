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
from typer.testing import CliRunner

from planfile.cli.commands import _build_app
from planfile.contracts import TicketProposalV1
from planfile.core.store import PlanfileStore
from planfile.proposal_reconcile import (
    APPROVED_SOURCE_SCHEMA_V1,
    IMPACT_RADAR_MARKER,
    REPORT_SCHEMA_V1,
    RETURN_PACKAGE_SCHEMA_V1,
    SNAPSHOT_SCHEMA_DRAFT,
    SNAPSHOT_SCHEMA_V1,
    UNKNOWN_REVISION,
    build_change_materials,
    build_snapshot_from_proposals,
    compare_snapshots,
    create_return_package,
    incremental_index,
    read_local_proposal_bindings,
    validate_snapshot,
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


def test_incomplete_snapshot_accepts_unknown_or_none_revision() -> None:
    scope = "scope://github.com/demo/missing"
    for rev in (None, UNKNOWN_REVISION):
        snap_incomplete = {
            "schema": SNAPSHOT_SCHEMA_V1,
            "scope": scope,
            "revision": rev,
            "complete": False,
            "tickets": [],
        }
        assert validate_snapshot(snap_incomplete) == {}
        report = compare_snapshots(
            snap_incomplete,
            snap_incomplete,
            build_snapshot_from_proposals(
                [_proposal_dict()],
                scope=scope,
                revision="d" * 40,
                complete=True,
            ),
        )
        assert report["decisions"][0]["outcome"] == "HOLD"
        assert report["decisions"][0]["reason"] == "SNAPSHOT_INCOMPLETE"
        assert incremental_index(
            snap_incomplete,
            build_snapshot_from_proposals([_proposal_dict()], scope=scope, revision="d" * 40),
        )[0]["status"] == "UNKNOWN"

        with pytest.raises(ValueError, match="snapshot metadata"):
            validate_snapshot({
                "schema": SNAPSHOT_SCHEMA_V1,
                "scope": scope,
                "revision": rev,
                "complete": True,
                "tickets": [],
            })

    with pytest.raises(ValueError, match="snapshot metadata"):
        validate_snapshot({
            "schema": SNAPSHOT_SCHEMA_V1,
            "scope": scope,
            "revision": "not-a-sha",
            "complete": False,
            "tickets": [],
        })


def _seed_planfile_ticket(
    store: PlanfileStore,
    sprint_id: str,
    ticket_id: str,
    proposal_dict: dict[str, Any],
    *,
    status: str,
    description_override: str | None = None,
    extra_label: str | None = None,
) -> str:
    tp = TicketProposalV1.model_validate(proposal_dict)
    labels = list(proposal_dict.get("labels") or [])
    if extra_label:
        labels.append(extra_label)
    labels.append(f"dedupe:{tp.dedupe_key}")
    ticket = {
        "id": ticket_id,
        "name": proposal_dict["name"],
        "status": status,
        "priority": proposal_dict["priority"],
        "sprint": sprint_id,
        "description": (
            description_override
            if description_override is not None
            else proposal_dict.get("description", "")
        ),
        "labels": labels,
        "files": list(proposal_dict.get("files") or []),
        "acceptance_criteria": list(proposal_dict.get("acceptance_criteria") or []),
        "source": {
            "tool": proposal_dict["source"]["tool"],
            "version": proposal_dict["source"]["tool_version"],
            "context": {
                "proposal_id": tp.proposal_id,
                "finding_id": proposal_dict["source"]["finding_id"],
                "proposal_hash": tp.proposal_hash,
                "evidence_refs": list(proposal_dict.get("evidence_refs") or []),
            },
        },
        "outputs": {"notes": ["checked"], "artifacts": []},
    }
    if sprint_id == "backlog":
        bl = store.load_backlog() or {"tickets": {}}
        bl.setdefault("tickets", {})[ticket_id] = ticket
        store.save_backlog(bl)
    else:
        sp = store.load_sprint(sprint_id) or {"id": sprint_id, "name": sprint_id, "status": "active", "tickets": {}}
        sp.setdefault("tickets", {})[ticket_id] = ticket
        store.save_sprint(sprint_id, sp)
    return tp.proposal_hash


def _snapshot_tree_digests(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_read_local_proposal_bindings_cross_sprint_and_unknown_repo(tmp_path: Path) -> None:
    scope = "scope://github.com/semcod/demo"
    rev = "e" * 40
    repo_dir = tmp_path / "demo"
    repo_dir.mkdir()
    store = PlanfileStore(repo_dir)
    store.init()

    p_exact = _proposal_dict(proposal_id="semcod/demo/t-1", dedupe_key="scope:semcod/demo/t-1")
    p_exact["description"] = "Exact baseline description."
    p_radar = _proposal_dict(proposal_id="semcod/demo/t-2", dedupe_key="scope:semcod/demo/t-2")
    p_radar["description"] = "Radar baseline description."
    p_adapt = _proposal_dict(proposal_id="semcod/demo/t-3", dedupe_key="scope:semcod/demo/t-3")
    p_adapt["description"] = "Adapt baseline description."

    _seed_planfile_ticket(store, "current", "PLF-001", p_exact, status="open")
    _seed_planfile_ticket(
        store,
        "history-2026-12-24",
        "PLF-002",
        p_radar,
        status="done",
        description_override=p_radar["description"] + IMPACT_RADAR_MARKER + "\n\n- Score: `40/100`",
    )
    _seed_planfile_ticket(
        store,
        "backlog",
        "PLF-003",
        p_adapt,
        status="open",
        description_override="Locally rewritten scope.",
    )

    before_tree = _snapshot_tree_digests(repo_dir / ".planfile")

    incoming_exact = copy.deepcopy(p_exact)
    incoming_exact["priority"] = "critical"
    incoming_radar = copy.deepcopy(p_radar)
    incoming_radar["priority"] = "critical"
    incoming_adapt = copy.deepcopy(p_adapt)
    incoming_adapt["priority"] = "critical"

    res = read_local_proposal_bindings(
        repo_dir,
        [incoming_exact, incoming_radar, incoming_adapt],
        scope=scope,
        revision=rev,
    )
    after_tree = _snapshot_tree_digests(repo_dir / ".planfile")
    assert after_tree == before_tree
    assert res["availability"] == "PRESENT"
    assert res["complete"] is True
    assert res["bindings"]["scope:semcod/demo/t-1"]["local_base_delta_kind"] == "EXACT_MATCH"
    assert res["bindings"]["scope:semcod/demo/t-2"]["local_base_delta_kind"] == "IMPACT_RADAR_ONLY"
    assert res["bindings"]["scope:semcod/demo/t-2"]["local_sprint"] == "history-2026-12-24"
    assert res["bindings"]["scope:semcod/demo/t-3"]["local_base_delta_kind"] == "LOCAL_ADAPTATION"
    assert res["bindings"]["scope:semcod/demo/t-3"]["local_sprint"] == "backlog"

    report = compare_snapshots(res["base"], res["local"], res["incoming"])
    by_id = {d["proposal_id"]: d for d in report["decisions"]}
    assert by_id["semcod/demo/t-1"]["outcome"] == "REVIEW_UPDATE"
    assert by_id["semcod/demo/t-2"]["outcome"] == "HOLD"
    assert by_id["semcod/demo/t-2"]["reason"] == "ACTIVE_OR_DONE_READBACK_REQUIRED"
    assert by_id["semcod/demo/t-3"]["outcome"] == "HOLD"
    assert by_id["semcod/demo/t-3"]["reason"] == "BOTH_CHANGED_REVIEW_REQUIRED"

    missing = read_local_proposal_bindings(
        tmp_path / "does-not-exist",
        [incoming_exact],
        scope=scope,
        revision=None,
    )
    assert missing["availability"] == "UNKNOWN"
    assert missing["complete"] is False
    assert missing["revision"] == UNKNOWN_REVISION
    miss_report = compare_snapshots(missing["base"], missing["local"], missing["incoming"])
    assert miss_report["decisions"][0]["outcome"] == "HOLD"
    assert miss_report["decisions"][0]["reason"] == "SNAPSHOT_INCOMPLETE"


def test_cli_proposal_reconcile_snapshot_project_and_errors(tmp_path: Path) -> None:
    runner = CliRunner()
    app = _build_app()

    base_path = tmp_path / "base.json"
    local_path = tmp_path / "local.json"
    inc_path = tmp_path / "incoming.json"
    base_path.write_text(json.dumps(_snap(_row("1", "a"))), encoding="utf-8")
    local_path.write_text(json.dumps(_snap(_row("1", "a"))), encoding="utf-8")
    inc_path.write_text(json.dumps(_snap(_row("1", "b"))), encoding="utf-8")

    res_json = runner.invoke(
        app,
        [
            "proposal-reconcile",
            "--base",
            str(base_path),
            "--local",
            str(local_path),
            "--incoming",
            str(inc_path),
        ],
    )
    assert res_json.exit_code == 0, res_json.output
    parsed = json.loads(res_json.output)
    assert parsed["schema"] == REPORT_SCHEMA_V1
    assert parsed["decisions"][0]["outcome"] == "REVIEW_UPDATE"
    assert parsed["authority"] is False

    res_jsonl = runner.invoke(
        app,
        [
            "proposal-reconcile",
            "--base",
            str(base_path),
            "--local",
            str(local_path),
            "--incoming",
            str(inc_path),
            "--jsonl",
        ],
    )
    assert res_jsonl.exit_code == 0, res_jsonl.output
    lines = [json.loads(line) for line in res_jsonl.output.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0]["outcome"] == "REVIEW_UPDATE"

    zip_path = tmp_path / "return.zip"
    res_zip = runner.invoke(
        app,
        [
            "proposal-reconcile",
            "--base",
            str(base_path),
            "--local",
            str(local_path),
            "--incoming",
            str(inc_path),
            "--return-package",
            str(zip_path),
        ],
    )
    assert res_zip.exit_code == 0, res_zip.output
    assert zip_path.exists()
    res_zip_dup = runner.invoke(
        app,
        [
            "proposal-reconcile",
            "--base",
            str(base_path),
            "--local",
            str(local_path),
            "--incoming",
            str(inc_path),
            "--return-package",
            str(zip_path),
        ],
    )
    assert res_zip_dup.exit_code == 1

    # Project read-only mode against missing repo -> UNKNOWN / HOLD
    proposals_path = tmp_path / "proposals.json"
    proposals_path.write_text(json.dumps([_proposal_dict()]), encoding="utf-8")
    res_proj = runner.invoke(
        app,
        [
            "proposal-reconcile",
            "--project",
            str(tmp_path / "missing-repo"),
            "--scope",
            "scope://github.com/semcod/missing",
            "--incoming",
            str(proposals_path),
        ],
    )
    assert res_proj.exit_code == 0, res_proj.output
    proj_report = json.loads(res_proj.output)
    assert proj_report["decisions"][0]["outcome"] == "HOLD"
    assert proj_report["decisions"][0]["reason"] == "SNAPSHOT_INCOMPLETE"

    # Mutually exclusive flags rejected
    res_bad = runner.invoke(
        app,
        [
            "proposal-reconcile",
            "--project",
            str(tmp_path),
            "--scope",
            "scope://github.com/semcod/demo",
            "--base",
            str(base_path),
            "--incoming",
            str(proposals_path),
        ],
    )
    assert res_bad.exit_code == 1
