# SPDX-License-Identifier: Apache-2.0
"""Tests for isolated Validation Attestation -> Planfile acceptance mapping."""

from __future__ import annotations

import hashlib
import json

from planfile.acceptance_mapping import (
    ATTESTATION_ACCEPTANCE_MAPPING_SCHEMA,
    URG_CRITERION_EVIDENCE_SCHEMA,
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


def _native_ticket(**overrides: object) -> dict:
    doc: dict = {
        "id": "PLF-905",
        "acceptance_criteria": [CRIT_TEXT],
        "labels": ["merged-match-verify-only", "dedupe:scope:org/repo/item-01"],
        "source": {
            "tool": "scope-project-projection",
            "context": {
                "finding_id": "org/repo/item-01",
                "proposal_id": "org/repo/item-01",
            },
        },
    }
    doc.update(overrides)
    return doc


def _urg_evidence(
    *,
    entries: list[dict] | None = None,
    **overrides: object,
) -> dict:
    default_entry = {
        "criterion_id": CRIT_ID,
        "criterion_version": 1,
        "criterion_sha256": CRIT_SHA,
        "observed_at": "2026-12-29T16:00:00Z",
        "authority": False,
        "acceptance_granted": False,
        "production_gate": "HOLD",
    }
    doc: dict = {
        "schema": URG_CRITERION_EVIDENCE_SCHEMA,
        "task_ref": "org/repo/item-01",
        "repository": "org/repo",
        "merge_commit": MERGE_COMMIT,
        "fixture_files": {
            "tests/fixtures/sample.json": FIX_SHA,
        },
        "evidence_records": entries if entries is not None else [default_entry],
    }
    doc.update(overrides)
    return doc


def _canonical_hex(value: dict) -> str:
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def test_native_planfile_ticket_and_urg_evidence_record_supported() -> None:
    ticket = _native_ticket()
    ev = _urg_evidence()
    ev_digest = _canonical_hex(ev)

    code_review_only = evaluate_attestation_acceptance_mapping(
        ticket=ticket,
        evidence_record=ev,
        attestation=_attestation(include_decision=False),
        as_of=AS_OF,
    )
    assert code_review_only["valid"] is False
    assert code_review_only["status"] == "HOLD"
    assert code_review_only["findings"] == ["code_review_not_criterion_acceptance"]
    assert code_review_only["writes_live_store"] is False
    assert code_review_only["acceptance_granted"] is False
    assert code_review_only["production_gate"] == "HOLD"

    att_ready = _attestation()
    att_ready["criterion_decision"]["evidence_sha256"] = ev_digest
    ready = evaluate_attestation_acceptance_mapping(
        ticket=ticket,
        evidence_record=ev,
        attestation=att_ready,
        as_of=AS_OF,
    )
    assert ready["valid"] is False
    assert ready["status"] == "READY_FOR_OWNER_AUTHORIZATION"
    assert ready["findings"] == ["missing_owner_authorization"]

    passed = evaluate_attestation_acceptance_mapping(
        ticket=ticket,
        evidence_record=ev,
        attestation=att_ready,
        as_of=AS_OF,
        owner_authorization=_owner_auth(),
    )
    assert passed["valid"] is True
    assert passed["status"] == "MAPPED_ISOLATED_PASS"
    assert passed["findings"] == []
    assert passed["writes_live_store"] is False
    assert passed["acceptance_granted"] is False
    assert passed["production_gate"] == "HOLD"


def test_native_normalization_fail_closed_cases() -> None:
    # Conflicting derived scopes in native ticket -> invalid_ticket
    conflicting = _native_ticket(
        sync={"github": {"repository": "other-org/other-repo"}}
    )
    res_conflict = evaluate_attestation_acceptance_mapping(
        ticket=conflicting,
        evidence_record=_urg_evidence(),
        attestation=_attestation(include_decision=False),
        as_of=AS_OF,
    )
    assert res_conflict["valid"] is False
    assert "invalid_ticket" in res_conflict["findings"]

    # Native ticket missing all scope hints -> invalid_ticket
    no_scope = {"id": "PLF-906", "acceptance_criteria": [CRIT_TEXT]}
    res_no_scope = evaluate_attestation_acceptance_mapping(
        ticket=no_scope,
        evidence_record=_urg_evidence(),
        attestation=_attestation(include_decision=False),
        as_of=AS_OF,
    )
    assert res_no_scope["valid"] is False
    assert "invalid_ticket" in res_no_scope["findings"]

    # Explicitly invalid top-level scope is never masked by metadata hints
    bad_explicit_scope = _native_ticket(scope="   ")
    res_bad_explicit = evaluate_attestation_acceptance_mapping(
        ticket=bad_explicit_scope,
        evidence_record=_urg_evidence(),
        attestation=_attestation(include_decision=False),
        as_of=AS_OF,
    )
    assert res_bad_explicit["valid"] is False
    assert "invalid_ticket" in res_bad_explicit["findings"]

    # Mismatched repository in URG evidence record -> scope_mismatch
    res_wrong_repo = evaluate_attestation_acceptance_mapping(
        ticket=_native_ticket(),
        evidence_record=_urg_evidence(repository="other-org/other-repo"),
        attestation=_attestation(include_decision=False),
        as_of=AS_OF,
    )
    assert res_wrong_repo["valid"] is False
    assert "scope_mismatch" in res_wrong_repo["findings"]

    # Malformed fixture_files digest -> fixture_digest_mismatch
    res_bad_fixture = evaluate_attestation_acceptance_mapping(
        ticket=_native_ticket(),
        evidence_record=_urg_evidence(
            fixture_files={"tests/fixtures/sample.json": "not-a-sha256"}
        ),
        attestation=_attestation(include_decision=False),
        as_of=AS_OF,
    )
    assert res_bad_fixture["valid"] is False
    assert "fixture_digest_mismatch" in res_bad_fixture["findings"]

    # Multi-entry evidence_records selects exact criterion_decision.criterion_id match
    other_text = "Second criterion text for multi-entry selection."
    other_sha = hashlib.sha256(other_text.encode("utf-8")).hexdigest()
    other_id = f"org/repo/item-02#primary:{other_sha[:16]}"
    multi_ev = _urg_evidence(
        entries=[
            {
                "criterion_id": CRIT_ID,
                "criterion_version": 1,
                "criterion_sha256": CRIT_SHA,
                "observed_at": "2026-12-29T16:00:00Z",
            },
            {
                "criterion_id": other_id,
                "criterion_version": 1,
                "criterion_sha256": other_sha,
                "observed_at": "2026-12-29T16:00:00Z",
            },
        ]
    )
    att_multi = _attestation()
    att_multi["criterion_decision"]["evidence_sha256"] = _canonical_hex(multi_ev)
    res_multi_match = evaluate_attestation_acceptance_mapping(
        ticket=_native_ticket(),
        evidence_record=multi_ev,
        attestation=att_multi,
        as_of=AS_OF,
        owner_authorization=_owner_auth(),
    )
    assert res_multi_match["valid"] is True
    assert res_multi_match["status"] == "MAPPED_ISOLATED_PASS"

    # Multi-entry without decision -> invalid_evidence_record
    res_multi_ambiguous = evaluate_attestation_acceptance_mapping(
        ticket=_native_ticket(),
        evidence_record=multi_ev,
        attestation=_attestation(include_decision=False),
        as_of=AS_OF,
    )
    assert res_multi_ambiguous["valid"] is False
    assert "invalid_evidence_record" in res_multi_ambiguous["findings"]

    # Multi-entry with non-matching decision criterion_id -> invalid_evidence_record
    att_no_match = _attestation()
    att_no_match["criterion_decision"]["criterion_id"] = (
        f"org/repo/missing#primary:{'0' * 16}"
    )
    res_multi_missing = evaluate_attestation_acceptance_mapping(
        ticket=_native_ticket(),
        evidence_record=multi_ev,
        attestation=att_no_match,
        as_of=AS_OF,
    )
    assert res_multi_missing["valid"] is False
    assert "invalid_evidence_record" in res_multi_missing["findings"]
