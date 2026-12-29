# SPDX-License-Identifier: Apache-2.0
"""Tests for isolated Validation Attestation -> Planfile acceptance mapping."""

from __future__ import annotations

import hashlib

from planfile.acceptance_mapping import (
    ATTESTATION_ACCEPTANCE_MAPPING_SCHEMA,
    VALIDATION_ATTESTATION_SCHEMA,
    evaluate_attestation_acceptance_mapping,
)

CRIT_TEXT = "Synthetic criterion text with explicit source and version."
CRIT_SHA = hashlib.sha256(CRIT_TEXT.encode("utf-8")).hexdigest()
CRIT_ID = f"org/repo/item-01#primary:{CRIT_SHA[:16]}"
EV_SHA = "a" * 64
FIX_SHA = "b" * 64
MERGE_COMMIT = "1" * 40
SCOPE = "scope://github.com/org/repo"
AS_OF = "2026-12-29T16:15:00Z"


def _ticket(**overrides: object) -> dict:
    doc: dict = {
        "id": "PLF-900",
        "scope": SCOPE,
        "acceptance_criteria": [CRIT_TEXT],
        "expected_commit": MERGE_COMMIT,
    }
    doc.update(overrides)
    return doc


def _evidence(**overrides: object) -> dict:
    doc: dict = {
        "criterion_id": CRIT_ID,
        "criterion_version": 1,
        "criterion_sha256": CRIT_SHA,
        "evidence_sha256": EV_SHA,
        "merge_commit": MERGE_COMMIT,
        "observed_at": "2026-12-29T16:00:00Z",
        "fixtures": {"fixture.json": {"expected": FIX_SHA, "observed": FIX_SHA}},
    }
    doc.update(overrides)
    return doc


def _attestation(*, include_decision: bool = True, **overrides: object) -> dict:
    doc: dict = {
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
        "antiReplay": {
            "nonce": "nonce-isolated-pilot-000001",
            "singleUse": True,
        },
    }
    if include_decision:
        doc["criterion_decision"] = {
            "reviewer_actor": "human:verifier",
            "author_actor": "agent:author",
            "decided_at": "2026-12-29T16:10:00Z",
            "outcome": "ACCEPT_CANDIDATE",
            "criterion_id": CRIT_ID,
            "version": 1,
            "criterion_sha256": CRIT_SHA,
            "evidence_sha256": EV_SHA,
            "scope": SCOPE,
            "decision_ref": "decision://verifier/dec-001",
        }
    doc.update(overrides)
    return doc


def _owner_auth(**overrides: object) -> dict:
    doc: dict = {
        "authorized": True,
        "authorized_by": "human:owner",
        "authorized_at": "2026-12-29T16:12:00Z",
        "scope": SCOPE,
        "criterion_id": CRIT_ID,
        "version": 1,
        "store_ref": "planfile://isolated/sandbox",
    }
    doc.update(overrides)
    return doc


def test_ready_for_owner_authorization_and_isolated_pass() -> None:
    ready = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=_attestation(),
        as_of=AS_OF,
    )
    assert ready["schema"] == ATTESTATION_ACCEPTANCE_MAPPING_SCHEMA
    assert ready["valid"] is False
    assert ready["status"] == "READY_FOR_OWNER_AUTHORIZATION"
    assert ready["ready_for_owner_review"] is True
    assert ready["findings"] == ["missing_owner_authorization"]
    assert ready["elapsed_merge_to_decision_seconds"] == 600
    assert ready["writes_live_store"] is False
    assert ready["acceptance_granted"] is False
    assert ready["production_gate"] == "HOLD"

    passed = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=_attestation(),
        as_of=AS_OF,
        owner_authorization=_owner_auth(),
    )
    assert passed["valid"] is True
    assert passed["status"] == "MAPPED_ISOLATED_PASS"
    assert passed["findings"] == []
    assert passed["projected_planfile_receipt"]["isolated_projection_only"] is True
    assert passed["receipt_digest"].startswith("sha256:")
    assert passed["writes_live_store"] is False
    assert passed["grants_execution_authority"] is False
    assert passed["auto_import"] is False
    assert passed["acceptance_granted"] is False
    assert passed["production_gate"] == "HOLD"

    # Wrong owner authorization scope fails closed.
    bad_auth = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=_attestation(),
        as_of=AS_OF,
        owner_authorization=_owner_auth(scope="scope://other/repo"),
    )
    assert bad_auth["valid"] is False
    assert bad_auth["status"] == "HOLD"
    assert "owner_authorization_mismatch" in bad_auth["findings"]


def test_replay_idempotent_noop_and_nonce_conflict() -> None:
    first = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=_attestation(),
        as_of=AS_OF,
        owner_authorization=_owner_auth(),
    )
    nonce = _attestation()["antiReplay"]["nonce"]

    replay = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=_attestation(),
        as_of=AS_OF,
        owner_authorization=_owner_auth(),
        seen_receipt_digests={nonce: first["receipt_digest"]},
    )
    assert replay["valid"] is True
    assert replay["status"] == "REPLAY_IDEMPOTENT_NOOP"
    assert replay["replay_detected"] is True
    assert replay["idempotent_replay"] is True
    assert replay["acceptance_granted"] is False
    assert replay["production_gate"] == "HOLD"

    conflict_digest = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=_attestation(),
        as_of=AS_OF,
        seen_receipt_digests={nonce: "sha256:" + ("f" * 64)},
    )
    assert conflict_digest["valid"] is False
    assert conflict_digest["status"] == "HOLD"
    assert "replay_nonce_conflict" in conflict_digest["findings"]

    conflict_seen = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=_attestation(),
        as_of=AS_OF,
        seen_nonces=[nonce],
    )
    assert conflict_seen["valid"] is False
    assert conflict_seen["status"] == "HOLD"
    assert "replay_nonce_conflict" in conflict_seen["findings"]


def test_stale_commit_and_expired_validity_fail_closed() -> None:
    stale = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(expected_commit="2" * 40),
        evidence_record=_evidence(),
        attestation=_attestation(),
        as_of=AS_OF,
    )
    assert stale["valid"] is False
    assert stale["status"] == "HOLD"
    assert "stale_revision_commit_mismatch" in stale["findings"]

    expired = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=_attestation(),
        as_of="2026-12-29T18:00:00Z",
    )
    assert expired["valid"] is False
    assert expired["status"] == "HOLD"
    assert "stale_or_invalid_validity_window" in expired["findings"]


def test_wrong_scope_and_tampered_fixture_fail_closed() -> None:
    att = _attestation()
    att["criterion_decision"]["scope"] = "scope://other/repo"
    wrong_scope = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=att,
        as_of=AS_OF,
    )
    assert wrong_scope["valid"] is False
    assert wrong_scope["status"] == "HOLD"
    assert "scope_mismatch" in wrong_scope["findings"]

    bad_fix = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(
            fixtures={"fixture.json": {"expected": FIX_SHA, "observed": "c" * 64}}
        ),
        attestation=_attestation(),
        as_of=AS_OF,
    )
    assert bad_fix["valid"] is False
    assert bad_fix["status"] == "HOLD"
    assert "fixture_digest_mismatch" in bad_fix["findings"]


def test_code_review_only_and_self_review_rejected() -> None:
    code_review = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=_attestation(include_decision=False),
        as_of=AS_OF,
        owner_authorization=_owner_auth(),
    )
    assert code_review["valid"] is False
    assert code_review["status"] == "HOLD"
    assert "code_review_not_criterion_acceptance" in code_review["findings"]
    assert code_review["acceptance_granted"] is False

    att_self = _attestation()
    att_self["criterion_decision"]["reviewer_actor"] = "agent:author"
    self_rev = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=att_self,
        as_of=AS_OF,
        owner_authorization=_owner_auth(),
    )
    assert self_rev["valid"] is False
    assert self_rev["status"] == "HOLD"
    assert "self_review_forbidden" in self_rev["findings"]


def test_criterion_text_mismatch_and_invalid_attestation() -> None:
    mismatch = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(acceptance_criteria=["Different criterion text."]),
        evidence_record=_evidence(),
        attestation=_attestation(),
        as_of=AS_OF,
    )
    assert mismatch["valid"] is False
    assert mismatch["status"] == "HOLD"
    assert "criterion_text_not_found_in_ticket" in mismatch["findings"]

    bad_att = _attestation(verification={"signatureValid": False, "issuerTrusted": True, "subjectResolved": True})
    res = evaluate_attestation_acceptance_mapping(
        ticket=_ticket(),
        evidence_record=_evidence(),
        attestation=bad_att,
        as_of=AS_OF,
    )
    assert res["valid"] is False
    assert res["status"] == "HOLD"
    assert "invalid_validation_attestation" in res["findings"]


def test_secret_host_path_and_pan_fail_closed() -> None:
    fake_tok = "gh" + "p_" + ("A1b2" * 6)
    fake_home = "/h" + "ome/alice/"
    fake_pan = "4111" + ("-1111" * 3)

    for bad_scope, expected in (
        (fake_tok, "secret_pattern_detected"),
        (f"{fake_home}repo", "host_path_leak"),
        (fake_pan, "payment_card_pan_forbidden"),
    ):
        res = evaluate_attestation_acceptance_mapping(
            ticket=_ticket(scope=bad_scope),
            evidence_record=_evidence(),
            attestation=_attestation(),
            as_of=AS_OF,
        )
        assert res["valid"] is False
        assert res["status"] == "HOLD"
        assert expected in res["findings"]
