# SPDX-License-Identifier: Apache-2.0
"""Repo-scoped Exchange-Bridge draft proposal review and readback tests.

Exercises existing ``TicketProposalV1`` and ``planfile.proposal_reconcile``
contracts across the eight Scope Ecosystem Atlas r6.50 Exchange-Bridge draft
proposal IDs without modifying ``planfile/`` runtime code or mutating stores.
"""

from __future__ import annotations

import copy
import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any

from planfile.contracts import TicketProposalV1
from planfile.core.store import PlanfileStore
from planfile.proposal_reconcile import (
    RETURN_PACKAGE_SCHEMA_V1,
    SNAPSHOT_SCHEMA_V1,
    UNKNOWN_REVISION,
    build_snapshot_from_proposals,
    compare_snapshots,
    create_return_package,
    read_local_proposal_bindings,
)

_ARTIFACT_DIGEST = "757b15261d2ebf9b9bb77a81e1cd557f38c97af3d16993bf7e5180090f1b71bb"
_EXCHANGE_BRIDGE_PROPOSAL_SPECS: tuple[tuple[str, str, str], ...] = (
    (
        "wellmanifest/conversation-protocol/atlas-exchange-exchange-profile",
        "Profil Artifact Exchange",
        "high",
    ),
    (
        "tellmesh/uritransport/atlas-exchange-exchange-adapter-audit",
        "Audyt reuzycia transportu",
        "high",
    ),
    (
        "tellmesh/uriexchange/atlas-exchange-proposed-core",
        "Proponowany rdzen URIExchange",
        "high",
    ),
    (
        "anonflow-com/anonflow-handoff/atlas-exchange-exchange-receipt",
        "Kontrolowany handoff artefaktu",
        "high",
    ),
    (
        "tellmesh/tellmesh/atlas-exchange-exchange-twin",
        "Testowy most lokalny i chmura",
        "normal",
    ),
    (
        "cotutorial/docs/atlas-exchange-exchange-scenario",
        "Scenariusz CoTutorial",
        "normal",
    ),
    (
        "wellmanifest/conversation-atlas/atlas-exchange-exchange-projector-parity",
        "Uzgodnienie dwoch projektorow",
        "normal",
    ),
    (
        "semcod/planfile/atlas-exchange-exchange-proposal-review",
        "Repo-scoped propozycje i readback",
        "normal",
    ),
)


def _build_exchange_bridge_proposals() -> list[dict[str, Any]]:
    proposals: list[dict[str, Any]] = []
    for proposal_id, name, priority in _EXCHANGE_BRIDGE_PROPOSAL_SPECS:
        prio_label = "p0" if priority == "high" else "p1"
        proposals.append({
            "schema": "planfile.ticket-proposal.v1",
            "proposal_id": proposal_id,
            "dedupe_key": f"scope:{proposal_id}",
            "name": name,
            "description": (
                f"Draft synthetic proposal for {proposal_id}; "
                "no automatic import or execution authority."
            ),
            "priority": priority,
            "source": {
                "tool": "atlas-exchange-draft",
                "tool_version": "0.1",
                "finding_id": proposal_id,
                "artifact_digest": _ARTIFACT_DIGEST,
            },
            "labels": ["draft-proposal", "exchange-bridge", prio_label],
            "acceptance_criteria": [
                "Synthetic verification passes; local adaptation preserved; no auto-import.",
            ],
            "evidence_refs": [
                "adoption/Exchange-Bridge/PLAN.md",
                "adoption/Exchange-Bridge/CONFLICTS.md",
            ],
        })
    return proposals


def _repo_prefix(proposal_id: str) -> str:
    owner, repo, _ = proposal_id.split("/", 2)
    return f"{owner}/{repo}"


def _snapshot_tree_digests(root: Path) -> dict[str, str]:
    # Exclude lazy *.fast.json read caches created by PlanfileStore on first read.
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.name.endswith(".fast.json")
    }


def _seed_local_ticket(
    store: PlanfileStore,
    sprint_id: str,
    ticket_id: str,
    proposal_dict: dict[str, Any],
    *,
    status: str = "open",
    description_override: str | None = None,
) -> TicketProposalV1:
    tp = TicketProposalV1.model_validate(proposal_dict)
    labels = list(proposal_dict.get("labels") or [])
    labels.append(f"dedupe:{tp.dedupe_key}")
    ticket: dict[str, Any] = {
        "id": ticket_id,
        "name": proposal_dict["name"],
        "status": status,
        "priority": proposal_dict["priority"],
        "sprint": sprint_id,
        "description": (
            description_override
            if description_override is not None
            else proposal_dict["description"]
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
        "outputs": {"notes": ["reviewed"], "artifacts": []},
    }
    sprint = store.load_sprint(sprint_id) or {
        "id": sprint_id,
        "name": sprint_id,
        "status": "active",
        "tickets": {},
    }
    sprint.setdefault("tickets", {})[ticket_id] = ticket
    store.save_sprint(sprint_id, sprint)
    return tp


def test_all_eight_exchange_bridge_proposals_validate_with_stable_canonical_digests() -> None:
    proposals = _build_exchange_bridge_proposals()
    assert len(proposals) == 8

    validated = [TicketProposalV1.model_validate(item) for item in proposals]
    proposal_ids = [tp.proposal_id for tp in validated]
    dedupe_keys = [tp.dedupe_key for tp in validated]
    assert len(proposal_ids) == len(set(proposal_ids))
    assert len(dedupe_keys) == len(set(dedupe_keys))

    by_repo: dict[str, list[str]] = {}
    for raw, tp in zip(proposals, validated, strict=True):
        reversed_raw = {k: raw[k] for k in reversed(list(raw))}
        reversed_raw["labels"] = list(reversed(raw["labels"]))
        tp_reordered = TicketProposalV1.model_validate(reversed_raw)
        assert tp_reordered.proposal_hash == tp.proposal_hash
        assert len(tp.proposal_hash) == 64
        by_repo.setdefault(_repo_prefix(tp.proposal_id), []).append(tp.proposal_id)

    assert len(by_repo) == 8
    assert "semcod/planfile" in by_repo
    assert "tellmesh/uriexchange" in by_repo


def test_repo_scoped_partitioning_never_mixes_strategy_or_foreign_repos(tmp_path: Path) -> None:
    all_proposals = _build_exchange_bridge_proposals()
    planfile_only = [p for p in all_proposals if _repo_prefix(p["proposal_id"]) == "semcod/planfile"]
    assert len(planfile_only) == 1

    repo_dir = tmp_path / "planfile-repo"
    repo_dir.mkdir()
    store = PlanfileStore(repo_dir)
    store.init()
    before = _snapshot_tree_digests(repo_dir / ".planfile")

    res = read_local_proposal_bindings(
        repo_dir,
        planfile_only,
        scope="scope://github.com/semcod/planfile",
        revision="a" * 40,
    )
    after = _snapshot_tree_digests(repo_dir / ".planfile")
    assert after == before
    assert res["authority"] is False
    assert res["auto_import"] is False
    assert res["availability"] == "PRESENT"
    assert res["complete"] is True
    assert [row["proposal_id"] for row in res["incoming"]["tickets"]] == [
        "semcod/planfile/atlas-exchange-exchange-proposal-review"
    ]
    assert res["bindings"] == {}


def test_local_adaptation_preserved_for_owner_review_without_auto_import(tmp_path: Path) -> None:
    base_proposal = next(
        p for p in _build_exchange_bridge_proposals() if _repo_prefix(p["proposal_id"]) == "semcod/planfile"
    )
    scope = "scope://github.com/semcod/planfile"
    rev = "b" * 40

    # Local-only adaptation preserves local state cleanly (KEEP_LOCAL).
    local_adapted = copy.deepcopy(base_proposal)
    local_adapted["description"] = "Locally adapted acceptance scope for owner review."
    snap_base = build_snapshot_from_proposals([base_proposal], scope=scope, revision=rev)
    snap_local = build_snapshot_from_proposals([local_adapted], scope=scope, revision=rev)
    keep_report = compare_snapshots(snap_base, snap_local, snap_base)
    assert keep_report["decisions"][0]["outcome"] == "KEEP_LOCAL"
    assert keep_report["decisions"][0]["reason"] == "LOCAL_ADAPTATION_PRESERVED"

    # When local adapted AND incoming changed, read_local_proposal_bindings holds for owner review.
    repo_dir = tmp_path / "planfile-adapted"
    repo_dir.mkdir()
    store = PlanfileStore(repo_dir)
    store.init()
    _seed_local_ticket(
        store,
        "current",
        "PLF-901",
        base_proposal,
        status="open",
        description_override=local_adapted["description"],
    )
    before = _snapshot_tree_digests(repo_dir / ".planfile")

    incoming_changed = copy.deepcopy(base_proposal)
    incoming_changed["priority"] = "high"

    res = read_local_proposal_bindings(
        repo_dir,
        [incoming_changed],
        scope=scope,
        revision=rev,
    )
    after = _snapshot_tree_digests(repo_dir / ".planfile")
    assert after == before
    dk = base_proposal["dedupe_key"]
    assert res["bindings"][dk]["local_base_delta_kind"] == "LOCAL_ADAPTATION"

    report = compare_snapshots(res["base"], res["local"], res["incoming"])
    assert report["decisions"][0]["outcome"] == "HOLD"
    assert report["decisions"][0]["reason"] == "BOTH_CHANGED_REVIEW_REQUIRED"


def test_uncreated_repo_preserves_unknown_revision_honestly(tmp_path: Path) -> None:
    uriexchange_proposal = next(
        p for p in _build_exchange_bridge_proposals() if _repo_prefix(p["proposal_id"]) == "tellmesh/uriexchange"
    )
    scope = "scope://github.com/tellmesh/uriexchange"
    missing_dir = tmp_path / "uriexchange-not-created"

    res = read_local_proposal_bindings(
        missing_dir,
        [uriexchange_proposal],
        scope=scope,
        revision=None,
    )
    assert res["availability"] == "UNKNOWN"
    assert res["complete"] is False
    assert res["revision"] == UNKNOWN_REVISION
    assert res["local"]["schema"] == SNAPSHOT_SCHEMA_V1
    assert res["local"]["complete"] is False

    report = compare_snapshots(res["base"], res["local"], res["incoming"])
    assert report["decisions"][0]["outcome"] == "HOLD"
    assert report["decisions"][0]["reason"] == "SNAPSHOT_INCOMPLETE"


def test_return_package_is_non_authoritative_and_leaves_store_unchanged(tmp_path: Path) -> None:
    planfile_proposal = next(
        p for p in _build_exchange_bridge_proposals() if _repo_prefix(p["proposal_id"]) == "semcod/planfile"
    )
    scope = "scope://github.com/semcod/planfile"
    rev = "c" * 40

    repo_dir = tmp_path / "planfile-pkg"
    repo_dir.mkdir()
    store = PlanfileStore(repo_dir)
    store.init()
    _seed_local_ticket(store, "current", "PLF-902", planfile_proposal, status="open")
    before = _snapshot_tree_digests(repo_dir / ".planfile")

    incoming_updated = copy.deepcopy(planfile_proposal)
    incoming_updated["acceptance_criteria"] = ["Owner reviewed; local adaptation preserved."]
    res = read_local_proposal_bindings(
        repo_dir,
        [incoming_updated],
        scope=scope,
        revision=rev,
    )

    out_zip = tmp_path / "exchange-bridge-return.zip"
    manifest = create_return_package(res["base"], res["local"], res["incoming"], out_zip)
    after = _snapshot_tree_digests(repo_dir / ".planfile")

    assert after == before
    assert out_zip.is_file()
    assert manifest["schema"] == RETURN_PACKAGE_SCHEMA_V1
    assert manifest["scope"] == scope
    assert manifest["authority"] is False
    assert manifest["auto_import"] is False
    assert manifest["production_gate"] == "HOLD"
    assert len(manifest["report_hash"]) == 64

    with zipfile.ZipFile(out_zip, "r") as archive:
        stored_manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        assert stored_manifest == manifest
