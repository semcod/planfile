# SPDX-License-Identifier: Apache-2.0
"""Tests for planfile/acceptance_readback.py (Atlas r6.63 C2 read-only projection)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from planfile.acceptance_readback import (
    CRITERION_ACCEPTANCE_READBACK_SCHEMA,
    CRITERION_ACCEPTANCE_RECORD_COLLECTION,
    project_criterion_acceptances,
    read_criterion_acceptances_from_journal,
)


def _valid_record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ticket_id": "PLF-005",
        "collection": CRITERION_ACCEPTANCE_RECORD_COLLECTION,
        "criterion_id": "uritime/urireactor/ur-01#primary:aaaaaaaaaaaaaaaa",
        "criterion_version": 1,
        "criterion_sha256": "a" * 64,
        "evidence_sha256": "b" * 64,
        "merge_commit": "1" * 40,
        "attestation_id": "att-001",
        "decision_ref": "decision://verifier/ur-01-001",
        "reviewer_actor": "human:independent-verifier",
        "author_actor": "agent:coding-writer",
        "scope": "scope://github.com/uritime/urireactor",
        "merged_at": "2026-12-29T16:00:00Z",
        "decided_at": "2026-12-29T16:05:30Z",
        "nonce": "nonce-001",
        "receipt_digest": "sha256:" + ("c" * 64),
    }
    base.update(overrides)
    return base


def _assert_hold_invariants(res: dict[str, Any]) -> None:
    assert res["schema"] == CRITERION_ACCEPTANCE_READBACK_SCHEMA
    assert res["authority"] == "advisory_only"
    assert res["writes_live_store"] is False
    assert res["grants_execution_authority"] is False
    assert res["ledger_presence_equals_accepted"] is False
    assert res["auto_import"] is False
    assert res["acceptance_granted"] is False
    assert res["production_gate"] == "HOLD"
    assert res["report_digest"].startswith("sha256:")


def test_empty_nonexistent_journal(tmp_path: Path) -> None:
    journal = tmp_path / "missing.jsonl"
    res = read_criterion_acceptances_from_journal(
        journal,
        store_identity="store-demo",
        ticket_id="PLF-005",
        created_at="2026-12-29T15:00:00Z",
    )
    assert res["valid"] is True
    assert res["status"] == "PROJECTED"
    assert res["counts"]["qualified_acceptances"] == 0
    assert res["counts"]["evidence_receipts_observed"] == 0
    assert res["journal_evidence_receipts"] == 0
    _assert_hold_invariants(res)


def test_journal_with_only_evidence_receipts_never_grants_acceptance(tmp_path: Path) -> None:
    journal = tmp_path / "evidence.jsonl"
    entries = [
        {
            "ticket_id": "PLF-005",
            "collection": "ticket_evidence",
            "timestamp": "2026-12-29T16:01:00Z",
            "actor": "agent:writer",
            "idempotency_key": "k-1",
            "reason": "ci-pass",
        },
        {
            "ticket_id": "PLF-005",
            "collection": "ticket_evidence",
            "timestamp": "2026-12-29T16:02:00Z",
            "actor": "agent:writer",
            "idempotency_key": "k-2",
            "reason": "pr-merged",
        },
    ]
    journal.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")

    res = read_criterion_acceptances_from_journal(
        journal,
        store_identity="store-demo",
        ticket_id="PLF-005",
        created_at="2026-12-29T15:00:00Z",
    )
    assert res["valid"] is True
    assert res["counts"]["evidence_receipts_observed"] == 2
    assert res["journal_evidence_receipts"] == 2
    assert res["counts"]["qualified_acceptances"] == 0
    assert res["acceptances"] == []
    _assert_hold_invariants(res)


def test_valid_record_measures_exact_elapsed_seconds(tmp_path: Path) -> None:
    journal = tmp_path / "accept.jsonl"
    rec = _valid_record()
    journal.write_text(json.dumps(rec) + "\n", encoding="utf-8")

    res = read_criterion_acceptances_from_journal(
        journal,
        store_identity="store-demo",
        ticket_id="PLF-005",
        created_at="2026-12-29T15:00:00Z",
    )
    assert res["valid"] is True
    assert res["status"] == "PROJECTED"
    assert res["counts"]["qualified_acceptances"] == 1
    assert res["counts"]["measured_elapsed_count"] == 1
    assert res["counts"]["unknown_elapsed_count"] == 0
    item = res["acceptances"][0]
    assert item["merge_to_accepted_seconds"] == 330.0
    assert item["elapsed_status"] == "MEASURED"
    assert item["acceptance_granted"] is False
    _assert_hold_invariants(res)


def test_missing_merged_at_is_unknown_never_zero() -> None:
    rec = _valid_record()
    del rec["merged_at"]
    res = project_criterion_acceptances([rec])
    assert res["valid"] is True
    assert res["counts"]["qualified_acceptances"] == 1
    assert res["counts"]["measured_elapsed_count"] == 0
    assert res["counts"]["unknown_elapsed_count"] == 1
    item = res["acceptances"][0]
    assert item["merge_to_accepted_seconds"] is None
    assert item["elapsed_status"] == "UNKNOWN_MISSING_TIMESTAMP"
    _assert_hold_invariants(res)


def test_decided_before_merge_is_rejected() -> None:
    rec = _valid_record(
        merged_at="2026-12-29T16:10:00Z",
        decided_at="2026-12-29T16:05:00Z",
    )
    res = project_criterion_acceptances([rec])
    assert res["valid"] is False
    assert res["status"] == "HOLD"
    assert "decided_before_merge" in res["findings"]
    assert res["counts"]["qualified_acceptances"] == 0
    assert res["counts"]["rejected_acceptances"] == 1
    _assert_hold_invariants(res)


def test_pr_code_review_and_self_review_are_rejected() -> None:
    pr_review = _valid_record(nonce="n-pr", decision_kind="pr_code_review")
    self_rev = _valid_record(
        nonce="n-self",
        reviewer_actor="agent:same",
        author_actor="agent:same",
    )
    res = project_criterion_acceptances([pr_review, self_rev])
    assert res["valid"] is False
    assert "pr_code_review_not_criterion_acceptance" in res["findings"]
    assert "self_review_forbidden" in res["findings"]
    assert res["counts"]["qualified_acceptances"] == 0
    assert res["counts"]["rejected_acceptances"] == 2
    _assert_hold_invariants(res)


def test_nonce_idempotency_and_conflict() -> None:
    r1 = _valid_record(nonce="n-dup", receipt_digest="sha256:" + ("d" * 64))
    r2_same = _valid_record(nonce="n-dup", receipt_digest="sha256:" + ("d" * 64))
    ok = project_criterion_acceptances([r1, r2_same])
    assert ok["valid"] is True
    assert ok["counts"]["qualified_acceptances"] == 1
    assert ok["counts"]["idempotent_duplicates_skipped"] == 1

    r2_conflict = _valid_record(nonce="n-dup", receipt_digest="sha256:" + ("e" * 64))
    bad = project_criterion_acceptances([r1, r2_conflict])
    assert bad["valid"] is False
    assert "nonce_replay_conflict" in bad["findings"]
    assert bad["counts"]["rejected_acceptances"] == 1
    _assert_hold_invariants(bad)


def test_secret_host_path_and_luhn_pan_fail_closed_while_non_luhn_passes() -> None:
    # Non-Luhn numeric ID passes.
    clean = project_criterion_acceptances([_valid_record(attestation_id="att-12345678901234")])
    assert clean["valid"] is True

    # Secret fails closed.
    sec = project_criterion_acceptances([_valid_record(decision_ref="sk-" + ("a" * 24))])
    assert sec["valid"] is False
    assert "secret_pattern_detected" in sec["findings"]

    # Host path fails closed.
    hp = project_criterion_acceptances([_valid_record(decision_ref="/ho" + "me/alice/doc")])
    assert hp["valid"] is False
    assert "host_path_leak" in hp["findings"]

    # Luhn-valid test PAN fails closed.
    pan = "4111" + "1111" + "1111" + "1111"
    pan_res = project_criterion_acceptances([_valid_record(decision_ref=f"ref-{pan}")])
    assert pan_res["valid"] is False
    assert "payment_card_pan_forbidden" in pan_res["findings"]


def test_symlink_journal_fails_closed(tmp_path: Path) -> None:
    target = tmp_path / "real.jsonl"
    target.write_text(json.dumps(_valid_record()) + "\n", encoding="utf-8")
    link = tmp_path / "link.jsonl"
    link.symlink_to(target)

    res = read_criterion_acceptances_from_journal(
        link,
        store_identity="store-demo",
        ticket_id="PLF-005",
        created_at="2026-12-29T15:00:00Z",
    )
    assert res["valid"] is False
    assert res["status"] == "HOLD"
    assert "evidence_cursor_error" in res["findings"]
    assert res["counts"]["qualified_acceptances"] == 0
    _assert_hold_invariants(res)


def test_end_to_end_mapping_store_append_and_journal_readback(tmp_path: Path) -> None:
    import hashlib

    from planfile import Planfile
    from planfile.acceptance_mapping import (
        VALIDATION_ATTESTATION_SCHEMA,
        evaluate_attestation_acceptance_mapping,
    )
    from planfile.core.claim_receipts import authoritative_store_identity
    from planfile.core.models.ticket import CRITERION_ACCEPTANCE_COLLECTION

    crit_text = "Independent fixture exists with pinned version and explicit HOLD status."
    crit_sha = hashlib.sha256(crit_text.encode("utf-8")).hexdigest()
    crit_id = f"org/repo/item-01#primary:{crit_sha[:16]}"
    ev_sha = "a" * 64
    merge_commit = "1" * 40
    scope = "scope://github.com/org/repo"
    nonce = "nonce-e2e-readback-0001"

    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket(
        "End-to-end criterion acceptance readback",
        acceptance_criteria=[crit_text],
        source={
            "tool": "scope-project-projection",
            "context": {"finding_id": "org/repo/item-01"},
        },
    )
    mapped = evaluate_attestation_acceptance_mapping(
        ticket={
            "id": ticket.id,
            "scope": scope,
            "acceptance_criteria": [crit_text],
            "expected_commit": merge_commit,
        },
        evidence_record={
            "criterion_id": crit_id,
            "criterion_version": 1,
            "criterion_sha256": crit_sha,
            "evidence_sha256": ev_sha,
            "merge_commit": merge_commit,
            "observed_at": "2026-12-29T16:00:00Z",
        },
        attestation={
            "schema": VALIDATION_ATTESTATION_SCHEMA,
            "attestationId": "validation://attestation/org/repo/att-001",
            "decision": {"outcome": "approved"},
            "verification": {
                "signatureValid": True,
                "issuerTrusted": True,
                "subjectResolved": True,
            },
            "validity": {
                "issuedAt": "2026-12-29T16:05:00Z",
                "expiresAt": "2026-12-29T17:05:00Z",
            },
            "antiReplay": {"nonce": nonce, "singleUse": True},
            "criterion_decision": {
                "reviewer_actor": "human:verifier",
                "author_actor": "agent:author",
                "decided_at": "2026-12-29T16:10:00Z",
                "outcome": "ACCEPT_CANDIDATE",
                "criterion_id": crit_id,
                "version": 1,
                "criterion_sha256": crit_sha,
                "evidence_sha256": ev_sha,
                "scope": scope,
                "decision_ref": "decision://verifier/dec-001",
            },
        },
        as_of="2026-12-29T16:15:00Z",
        owner_authorization={
            "authorized": True,
            "authorized_by": "human:owner",
            "authorized_at": "2026-12-29T16:12:00Z",
            "scope": scope,
            "criterion_id": crit_id,
            "version": 1,
            "store_ref": "planfile://isolated/e2e-test",
        },
    )
    assert mapped["status"] == "MAPPED_ISOLATED_PASS"

    record = {
        "criterion_id": crit_id,
        "criterion_version": 1,
        "criterion_sha256": crit_sha,
        "evidence_sha256": ev_sha,
        "merge_commit": merge_commit,
        "attestation_id": "validation://attestation/org/repo/att-001",
        "decision_ref": "decision://verifier/dec-001",
        "reviewer_actor": "human:verifier",
        "author_actor": "agent:author",
        "owner_authorized_by": "human:owner",
        "owner_authorized_at": "2026-12-29T16:12:00Z",
        "owner_store_ref": "planfile://isolated/e2e-test",
        "scope": scope,
        "decided_at": "2026-12-29T16:10:00Z",
        "merged_at": "2026-12-29T16:00:00Z",
        "nonce": nonce,
        "receipt_digest": mapped["receipt_digest"],
        "decision_kind": "independent_criterion_acceptance",
    }
    observed = pf.get_ticket(ticket.id).updated_at.isoformat()
    _, recorded = pf.append_ticket_evidence(
        ticket.id,
        idempotency_key=nonce,
        collection=CRITERION_ACCEPTANCE_COLLECTION,
        evidence=record,
        actor="human:owner",
        reason="Owner-authorized isolated e2e acceptance",
        expected_updated_at=observed,
    )
    assert recorded is True

    journal_path = pf.store._ticket_evidence_path(ticket.id)
    located = pf.store._locate_ticket_source(ticket.id)
    assert located is not None
    created_at = pf.store._updated_at_instant(located[1].get("created_at")).isoformat()
    rb = read_criterion_acceptances_from_journal(
        journal_path,
        store_identity=authoritative_store_identity(pf.store),
        ticket_id=ticket.id,
        created_at=created_at,
    )
    assert rb["valid"] is True
    assert rb["status"] == "PROJECTED"
    assert rb["counts"]["qualified_acceptances"] == 1
    assert rb["counts"]["rejected_acceptances"] == 0
    assert rb["counts"]["measured_elapsed_count"] == 1
    assert rb["acceptances"][0]["criterion_id"] == crit_id
    assert rb["acceptances"][0]["receipt_digest"] == mapped["receipt_digest"]
    assert rb["acceptances"][0]["merge_to_accepted_seconds"] == 600.0
    _assert_hold_invariants(rb)


def test_envelope_nonce_mismatch_and_outer_host_path_fail_closed(tmp_path: Path) -> None:
    inner = _valid_record()
    envelope_mismatch = {
        "schema": "planfile.ticket-evidence-event/v1",
        "ticket_id": "PLF-005",
        "collection": CRITERION_ACCEPTANCE_RECORD_COLLECTION,
        "idempotency_key": "different-outer-nonce",
        "reason": "Test envelope mismatch",
        "evidence": inner,
    }
    res_mismatch = project_criterion_acceptances([envelope_mismatch])
    assert res_mismatch["valid"] is False
    assert res_mismatch["status"] == "HOLD"
    assert "envelope_nonce_mismatch" in res_mismatch["findings"]
    assert res_mismatch["counts"]["qualified_acceptances"] == 0
    _assert_hold_invariants(res_mismatch)

    bad_host_path = "/h" + "ome/alice/file"
    envelope_leak = {
        "schema": "planfile.ticket-evidence-event/v1",
        "ticket_id": "PLF-005",
        "collection": CRITERION_ACCEPTANCE_RECORD_COLLECTION,
        "idempotency_key": inner["nonce"],
        "reason": f"Leak {bad_host_path}",
        "evidence": inner,
    }
    res_leak = project_criterion_acceptances([envelope_leak])
    assert res_leak["valid"] is False
    assert res_leak["status"] == "HOLD"
    assert "host_path_leak" in res_leak["findings"]
    assert res_leak["counts"]["qualified_acceptances"] == 0
    _assert_hold_invariants(res_leak)

    envelope_non_mapping = {
        "schema": "planfile.ticket-evidence-event/v1",
        "ticket_id": "PLF-005",
        "collection": CRITERION_ACCEPTANCE_RECORD_COLLECTION,
        "idempotency_key": inner["nonce"],
        "reason": "Corrupted evidence payload",
        "evidence": "corrupted-payload",
    }
    res_non_mapping = project_criterion_acceptances([envelope_non_mapping])
    assert res_non_mapping["valid"] is False
    assert res_non_mapping["status"] == "HOLD"
    assert "missing_or_invalid_acceptance_fields" in res_non_mapping["findings"]
    assert res_non_mapping["counts"]["qualified_acceptances"] == 0
    _assert_hold_invariants(res_non_mapping)
