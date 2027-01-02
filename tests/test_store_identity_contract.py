# SPDX-License-Identifier: Apache-2.0
"""Tests for the canonical store_identity + ticket_id contract and transition receipts."""

from __future__ import annotations

import copy
import hashlib

import pytest

from planfile.store_identity_contract import (
    STORE_TICKET_IDENTITY_SCHEMA,
    STORE_TRANSITION_RECEIPT_SCHEMA,
    GitHubBindingSnapshot,
    StoreTicketSnapshot,
    evaluate_store_transition,
    parse_store_ticket_identity,
    verify_store_transition_receipt,
)

LOCAL_STORE = "63569b31ab5b1155"
CENTRAL_STORE = "4b39af45e7359316"
SHA_A = hashlib.sha256(b"oai-001-local").hexdigest()
SHA_B = hashlib.sha256(b"subactor-platform-922-central").hexdigest()
SHA_C = hashlib.sha256(b"existing-central-match").hexdigest()
SHA_D = hashlib.sha256(b"duplicate-central-match").hexdigest()


def _source_oai_001() -> StoreTicketSnapshot:
    return StoreTicketSnapshot(
        store_identity=LOCAL_STORE,
        ticket_id="PLF-44842",
        status="open",
        payload_sha256=SHA_A,
        repository="onitok-com/local-box",
        stable_external_key="onitok-ai:OAI-001",
    )


def _central_colliding_44842() -> StoreTicketSnapshot:
    return StoreTicketSnapshot(
        store_identity=CENTRAL_STORE,
        ticket_id="PLF-44842",
        status="canceled",
        payload_sha256=SHA_B,
        repository="subactor/platform",
    )


def test_parse_store_ticket_identity_accepts_scoped_and_rejects_bare() -> None:
    ident = parse_store_ticket_identity(f"store:{LOCAL_STORE}:PLF-44842")
    assert ident.store_identity == LOCAL_STORE
    assert ident.ticket_id == "PLF-44842"
    assert ident.canonical == f"store:{LOCAL_STORE}:PLF-44842"
    assert ident.to_dict()["schema"] == STORE_TICKET_IDENTITY_SCHEMA

    with pytest.raises(ValueError, match="unscoped_bare_ticket_id_forbidden"):
        parse_store_ticket_identity("PLF-44842")
    with pytest.raises(ValueError, match="invalid_store_identity"):
        parse_store_ticket_identity("store:not-hex:PLF-44842")
    with pytest.raises(ValueError, match="invalid_store_ticket_identity"):
        parse_store_ticket_identity(f"{LOCAL_STORE}:PLF-44842")
    with pytest.raises(ValueError, match="invalid_ticket_id"):
        parse_store_ticket_identity(f"store:{LOCAL_STORE}:badid")


def test_store_id_namespace_collision_preflight_and_applied_guards() -> None:
    binding = GitHubBindingSnapshot(
        repository="onitok-com/local-box",
        issue_number=4,
        issue_url="https://github.com/onitok-com/local-box/issues/4",
        marker_store_identity=LOCAL_STORE,
        marker_ticket_id="PLF-44842",
    )
    preflight = evaluate_store_transition(
        stable_external_key="onitok-ai:OAI-001",
        source=_source_oai_001(),
        target_store_identity=CENTRAL_STORE,
        target_same_id_record=_central_colliding_44842(),
        github_binding=binding,
        mode="dry_run_preflight",
        authority=False,
        created_at="2027-01-02T12:48:00+00:00",
    )
    assert preflight["schema"] == STORE_TRANSITION_RECEIPT_SCHEMA
    assert preflight["authority"] is False
    assert preflight["allocated_ticket_id"] is None
    assert preflight["collision_status"] == "STORE_ID_NAMESPACE_COLLISION"
    assert preflight["action"] == "ALLOCATE_FRESH_TARGET_ID_PRESERVE_COLLIDING"
    assert preflight["invariants"]["requires_fresh_target_id"] is True
    assert preflight["github_binding"]["marker_matches_source"] is True
    assert preflight["github_binding"]["rebind_required"] is True
    ok, errors = verify_store_transition_receipt(preflight)
    assert ok is True, errors

    with pytest.raises(ValueError, match="colliding_target_id_overwrite_forbidden"):
        evaluate_store_transition(
            stable_external_key="onitok-ai:OAI-001",
            source=_source_oai_001(),
            target_store_identity=CENTRAL_STORE,
            target_same_id_record=_central_colliding_44842(),
            mode="applied",
            authority=True,
            allocated_target_ticket_id="PLF-44842",
        )

    with pytest.raises(ValueError, match="applied_mode_requires_authority_true"):
        evaluate_store_transition(
            stable_external_key="onitok-ai:OAI-001",
            source=_source_oai_001(),
            target_store_identity=CENTRAL_STORE,
            target_same_id_record=_central_colliding_44842(),
            mode="applied",
            authority=False,
            allocated_target_ticket_id="PLF-50001",
        )

    applied = evaluate_store_transition(
        stable_external_key="onitok-ai:OAI-001",
        source=_source_oai_001(),
        target_store_identity=CENTRAL_STORE,
        target_same_id_record=_central_colliding_44842(),
        github_binding=binding,
        mode="applied",
        authority=True,
        allocated_target_ticket_id="PLF-50001",
        created_at="2027-01-02T12:49:00+00:00",
    )
    assert applied["allocated_ticket_id"] == "PLF-50001"
    assert applied["target_identity"]["canonical"] == f"store:{CENTRAL_STORE}:PLF-50001"
    ok, errors = verify_store_transition_receipt(applied)
    assert ok is True, errors


def test_existing_ambiguous_same_store_and_clean_cases() -> None:
    existing = StoreTicketSnapshot(
        store_identity=CENTRAL_STORE,
        ticket_id="PLF-50010",
        status="open",
        payload_sha256=SHA_C,
        repository="onitok-com/local-box",
        stable_external_key="onitok-ai:OAI-001",
    )
    duplicate = StoreTicketSnapshot(
        store_identity=CENTRAL_STORE,
        ticket_id="PLF-50011",
        status="open",
        payload_sha256=SHA_D,
        repository="onitok-com/local-box",
        stable_external_key="onitok-ai:OAI-001",
    )

    reuse = evaluate_store_transition(
        stable_external_key="onitok-ai:OAI-001",
        source=_source_oai_001(),
        target_store_identity=CENTRAL_STORE,
        target_stable_key_matches=(existing,),
        mode="dry_run_preflight",
    )
    assert reuse["collision_status"] == "EXISTING_STABLE_KEY_MATCH"
    assert reuse["action"] == "REUSE_EXISTING_TARGET_TICKET"
    assert reuse["allocated_ticket_id"] == "PLF-50010"
    assert reuse["invariants"]["requires_fresh_target_id"] is False
    assert verify_store_transition_receipt(reuse) == (True, [])

    ambig = evaluate_store_transition(
        stable_external_key="onitok-ai:OAI-001",
        source=_source_oai_001(),
        target_store_identity=CENTRAL_STORE,
        target_stable_key_matches=(existing, duplicate),
        mode="dry_run_preflight",
    )
    assert ambig["collision_status"] == "AMBIGUOUS_TARGET_STABLE_KEY"
    assert ambig["action"] == "HOLD_MANUAL_DEDUP_REQUIRED"
    assert verify_store_transition_receipt(ambig) == (True, [])
    with pytest.raises(ValueError, match="ambiguous_target_stable_key"):
        evaluate_store_transition(
            stable_external_key="onitok-ai:OAI-001",
            source=_source_oai_001(),
            target_store_identity=CENTRAL_STORE,
            target_stable_key_matches=(existing, duplicate),
            mode="applied",
            authority=True,
            allocated_target_ticket_id="PLF-50010",
        )

    same_store = evaluate_store_transition(
        stable_external_key="onitok-ai:OAI-001",
        source=_source_oai_001(),
        target_store_identity=LOCAL_STORE,
        mode="dry_run_preflight",
    )
    assert same_store["collision_status"] == "SAME_STORE_REJECTED"
    assert same_store["action"] == "REJECT_SAME_STORE"
    assert verify_store_transition_receipt(same_store) == (True, [])
    with pytest.raises(ValueError, match="same_store_transition_rejected"):
        evaluate_store_transition(
            stable_external_key="onitok-ai:OAI-001",
            source=_source_oai_001(),
            target_store_identity=LOCAL_STORE,
            mode="applied",
            authority=True,
            allocated_target_ticket_id="PLF-50012",
        )

    clean = evaluate_store_transition(
        stable_external_key="onitok-ai:OAI-001",
        source=_source_oai_001(),
        target_store_identity=CENTRAL_STORE,
        target_same_id_record=None,
        mode="dry_run_preflight",
    )
    assert clean["collision_status"] == "NO_COLLISION"
    assert clean["action"] == "ALLOCATE_FRESH_TARGET_ID"
    assert clean["invariants"]["requires_fresh_target_id"] is True
    assert verify_store_transition_receipt(clean) == (True, [])


def test_verify_detects_tampering() -> None:
    receipt = evaluate_store_transition(
        stable_external_key="onitok-ai:OAI-001",
        source=_source_oai_001(),
        target_store_identity=CENTRAL_STORE,
        target_same_id_record=_central_colliding_44842(),
        mode="dry_run_preflight",
        created_at="2027-01-02T12:48:00+00:00",
    )
    tampered = copy.deepcopy(receipt)
    tampered["action"] = "OVERWRITE_COLLIDING"
    ok, errors = verify_store_transition_receipt(tampered)
    assert ok is False
    assert "receipt_sha256_mismatch" in errors
