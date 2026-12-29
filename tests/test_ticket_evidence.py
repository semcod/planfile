"""Opaque results and atomic evidence remain independent of index maintenance."""
import multiprocessing
import time
from contextlib import contextmanager

import pytest

from planfile import Planfile
from planfile.core.store import StoreLockTimeoutError, TicketUpdatedAtConflictError


def _hold_evidence_lock(path, ready, release):
    import fcntl

    with open(path, "a+") as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        ready.set()
        release.wait(20)


@contextmanager
def _live_evidence_lock(path):
    pytest.importorskip("fcntl")
    path.parent.mkdir(parents=True, exist_ok=True)
    context = multiprocessing.get_context("spawn")
    ready, release = context.Event(), context.Event()
    holder = context.Process(target=_hold_evidence_lock, args=(str(path), ready, release))
    holder.start()
    try:
        assert ready.wait(10)
        yield holder
    finally:
        release.set()
        holder.join(5)
        if holder.is_alive():
            holder.terminate()  # Only the child created by this fixture.
            holder.join(5)


@pytest.mark.parametrize('sharded', [False, True])
@pytest.mark.parametrize('result', ['deployed-and-verified', 23, [1, 2], False, None, {'status': 'ok'}])
def test_result_roundtrip_and_cas_update_without_evidence(tmp_path, sharded, result):
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket('Valid opaque result', outputs={'result': result})
    if sharded:
        pf.store.migrate_to_sharded_yaml()
    for repair in [False, True]:
        found = pf.get_ticket(ticket.id, repair_index=repair)
        assert found is not None
        assert found.outputs.result == result
    located = pf.store._locate_ticket_source(ticket.id)
    source = pf.store._ticket_from_data(located[1])
    assert source is not None and source.outputs.result == result
    found = pf.get_ticket(ticket.id)
    updated = pf.update_ticket(ticket.id, expected_updated_at=found.updated_at.isoformat(), description='Guarded update')
    assert updated is not None and updated.outputs.result == result


def test_scalar_result_evidence_rejection_preserves_ticket(tmp_path):
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket('Scalar result', outputs={'result': 'deployed-and-verified'})
    with pytest.raises(ValueError, match='ticket_output_result_not_object'):
        pf.append_ticket_evidence(ticket.id, idempotency_key='example-receipt', collection='checks',
                                  evidence={'status': 'passed'}, reason='Observed check', actor='test')
    assert pf.get_ticket(ticket.id).outputs.result == 'deployed-and-verified'


@pytest.mark.parametrize("sharded", [False, True])
def test_object_result_accepts_idempotent_evidence(tmp_path, sharded):
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket('Object result', outputs={'result': {'status': 'ok'}})
    if sharded:
        pf.store.migrate_to_sharded_yaml()
    args = {
        'idempotency_key': 'example-receipt', 'collection': 'checks',
        'evidence': {'status': 'passed'}, 'reason': 'Observed check', 'actor': 'test',
    }
    first, added = pf.append_ticket_evidence(ticket.id, **args)
    assert added and first.outputs.result['status'] == 'ok'
    repeated, added = pf.append_ticket_evidence(ticket.id, **args)
    assert not added and len(repeated.outputs.result['checks']) == 1


@pytest.mark.parametrize("sharded", [False, True])
def test_new_evidence_checks_the_revision_inside_the_writer_lock(tmp_path, sharded, monkeypatch):
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket("Review criteria", description="Original")
    if sharded:
        pf.store.migrate_to_sharded_yaml()
    observed = pf.get_ticket(ticket.id).updated_at.isoformat()
    other = Planfile(str(tmp_path))
    lock = pf.store.mutation_lock

    @contextmanager
    def competing_writer_first():
        # Deterministically place an edit between a client-side check and the real lock.
        other.update_ticket(ticket.id, expected_updated_at=observed, description="Revised")
        with lock():
            yield

    monkeypatch.setattr(pf.store, "mutation_lock", competing_writer_first)
    with pytest.raises(TicketUpdatedAtConflictError, match="ticket_updated_at_precondition_failed"):
        pf.append_ticket_evidence(
            ticket.id, expected_updated_at=observed, idempotency_key="original",
            collection="checks", evidence={"verified": "Original"}, actor="test", reason="Review",
        )
    assert not pf.store._ticket_evidence_path(ticket.id).exists()
    current = Planfile(str(tmp_path)).get_ticket(ticket.id)
    assert current.description == "Revised"
    assert current.status == ticket.status


@pytest.mark.parametrize("guarded", [False, True])
def test_evidence_rejects_a_conflicting_embedded_key_before_append(tmp_path, guarded):
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket("One receipt identity")
    args = {
        "idempotency_key": "outer", "collection": "checks",
        "reason": "Review", "actor": "test",
    }
    if guarded:
        args["expected_updated_at"] = ticket.updated_at.isoformat()
    with pytest.raises(ValueError, match="evidence_idempotency_conflict"):
        pf.append_ticket_evidence(ticket.id, evidence={"idempotency_key": "other"}, **args)
    assert not pf.store._ticket_evidence_path(ticket.id).exists()
    receipt = {"idempotency_key": "outer", "verified": True}
    current, added = pf.append_ticket_evidence(ticket.id, evidence=receipt, **args)
    assert added and current.outputs.result["checks"] == [receipt]


@pytest.mark.parametrize("sharded", [False, True])
def test_evidence_revision_guards_new_keys_only_after_restart(tmp_path, sharded):
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket("Recover a lost response")
    if sharded:
        pf.store.migrate_to_sharded_yaml()
    observed = pf.get_ticket(ticket.id).updated_at.isoformat()
    args = {
        "idempotency_key": "first", "collection": "checks",
        "evidence": {"verified": True}, "actor": "test", "reason": "Review",
    }
    first, added = pf.append_ticket_evidence(ticket.id, expected_updated_at=observed, **args)
    assert added and first.updated_at.isoformat() != observed
    path = pf.store._ticket_evidence_path(ticket.id)
    committed = path.read_bytes()

    restarted = Planfile(str(tmp_path))
    replay, added = restarted.append_ticket_evidence(ticket.id, expected_updated_at=observed, **args)
    assert not added and replay.updated_at == first.updated_at
    with pytest.raises(ValueError, match="evidence_idempotency_conflict"):
        restarted.append_ticket_evidence(
            ticket.id, expected_updated_at=observed, **{**args, "evidence": {"verified": False}},
        )
    next_args = {**args, "idempotency_key": "second"}
    with pytest.raises(TicketUpdatedAtConflictError):
        restarted.append_ticket_evidence(ticket.id, expected_updated_at=observed, **next_args)
    assert path.read_bytes() == committed
    current, added = restarted.append_ticket_evidence(
        ticket.id, expected_updated_at=replay.updated_at.isoformat().replace("+00:00", "Z"), **next_args,
    )
    assert added and current.status == ticket.status
    result = Planfile(str(tmp_path)).get_ticket(ticket.id).outputs.result
    assert [item["idempotency_key"] for item in result["checks"]] == ["first", "second"]


@pytest.mark.parametrize("sharded", [False, True])
def test_evidence_append_preserves_replay_with_live_index_rebuilder(tmp_path, sharded):
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket(
        "Preserve atomic evidence",
        inputs={"prompt": "Original task"},
        execution={"state": "ready", "attempt": 1, "max_attempts": 3},
        outputs={"result": {"preserved": "original"}, "notes": ["Existing note"]},
    )
    if sharded:
        pf.store.migrate_to_sharded_yaml()
    pf.store.configure_ticket_index(True)
    pf.store._sqlite_ticket_index().reset()
    pf.store.LOCK_TIMEOUT_SECONDS = 0.15
    before = ticket.model_dump(mode="json")
    args = {
        "idempotency_key": "fixture-index-busy",
        "collection": "checks",
        "evidence": {"status": "observed"},
        "reason": "Observed existing publication",
        "actor": "test",
    }
    lock = pf.store._ticket_index_rebuild_lock_path
    with _live_evidence_lock(lock) as holder:
        inode = lock.stat().st_ino
        first, recorded = pf.append_ticket_evidence(ticket.id, **args)
        assert recorded
        assert first is not None
        first_bytes = pf.store._ticket_evidence_path(ticket.id).read_bytes()
        repeated, recorded = pf.append_ticket_evidence(ticket.id, **args)
        assert not recorded
        assert repeated.updated_at == first.updated_at
        assert pf.store._ticket_evidence_path(ticket.id).read_bytes() == first_bytes
        with pytest.raises(ValueError, match="evidence_idempotency_conflict"):
            pf.append_ticket_evidence(ticket.id, **{**args, "evidence": {"status": "different"}})
        assert pf.store._ticket_evidence_path(ticket.id).read_bytes() == first_bytes
        current = pf.get_ticket(ticket.id, repair_index=False)
        assert current is not None
        for key in ("inputs", "execution", "status"):
            assert current.model_dump(mode="json")[key] == before[key]
        assert current.outputs.result["preserved"] == "original"
        assert current.outputs.result["checks"] == [
            {"status": "observed", "idempotency_key": "fixture-index-busy"}
        ]
        assert "Existing note" in current.outputs.notes
        assert holder.is_alive()
        assert lock.stat().st_ino == inode
    # Restart-style reads must recover the same journal while rebuilding the cache.
    restarted = Planfile(str(tmp_path)).get_ticket(ticket.id)
    assert restarted is not None
    assert restarted.model_dump(mode="json") == current.model_dump(mode="json")


def test_evidence_append_still_requires_the_real_mutation_lock(tmp_path):
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket("Do not bypass writer ownership", outputs={"result": {"before": True}})
    pf.store.LOCK_TIMEOUT_SECONDS = 0.15
    lock = pf.store._lock_path
    with _live_evidence_lock(lock) as holder:
        inode = lock.stat().st_ino
        started = time.monotonic()
        with pytest.raises(StoreLockTimeoutError, match="planfile_store_lock_timeout"):
            pf.append_ticket_evidence(
                ticket.id, idempotency_key="fixture-writer-busy", collection="checks",
                evidence={"status": "unsafe"}, actor="test", reason="Must refuse",
            )
        assert time.monotonic() - started < 3
        assert not pf.store._ticket_evidence_path(ticket.id).exists()
        assert holder.is_alive()
        assert lock.stat().st_ino == inode
    current = pf.get_ticket(ticket.id)
    assert current is not None
    assert current.model_dump(mode="json") == ticket.model_dump(mode="json")


def _build_criterion_acceptance_fixture(ticket_id: str, crit_text: str):
    import hashlib

    from planfile.acceptance_mapping import (
        VALIDATION_ATTESTATION_SCHEMA,
        evaluate_attestation_acceptance_mapping,
    )

    crit_sha = hashlib.sha256(crit_text.encode("utf-8")).hexdigest()
    crit_id = f"org/repo/item-01#primary:{crit_sha[:16]}"
    ev_sha = "a" * 64
    merge_commit = "1" * 40
    scope = "scope://github.com/org/repo"
    nonce = "nonce-criterion-accept-0001"
    ticket_doc = {
        "id": ticket_id,
        "acceptance_criteria": [crit_text],
        "source": {
            "tool": "scope-project-projection",
            "context": {"finding_id": "org/repo/item-01"},
        },
        "expected_commit": merge_commit,
    }
    evidence_doc = {
        "criterion_id": crit_id,
        "criterion_version": 1,
        "criterion_sha256": crit_sha,
        "evidence_sha256": ev_sha,
        "merge_commit": merge_commit,
        "observed_at": "2026-12-29T16:00:00Z",
    }
    attestation = {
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
    }
    owner_auth = {
        "authorized": True,
        "authorized_by": "human:owner",
        "authorized_at": "2026-12-29T16:12:00Z",
        "scope": scope,
        "criterion_id": crit_id,
        "version": 1,
        "store_ref": "planfile://isolated/tmp-test",
    }
    mapped = evaluate_attestation_acceptance_mapping(
        ticket=ticket_doc,
        evidence_record=evidence_doc,
        attestation=attestation,
        as_of="2026-12-29T16:15:00Z",
        owner_authorization=owner_auth,
    )
    assert mapped["status"] == "MAPPED_ISOLATED_PASS"
    record = {
        "criterion_id": crit_id,
        "criterion_version": 1,
        "criterion_sha256": crit_sha,
        "evidence_sha256": ev_sha,
        "merge_commit": merge_commit,
        "attestation_id": attestation["attestationId"],
        "decision_ref": "decision://verifier/dec-001",
        "reviewer_actor": "human:verifier",
        "author_actor": "agent:author",
        "owner_authorized_by": "human:owner",
        "owner_authorized_at": "2026-12-29T16:12:00Z",
        "owner_store_ref": "planfile://isolated/tmp-test",
        "scope": scope,
        "decided_at": "2026-12-29T16:10:00Z",
        "merged_at": "2026-12-29T16:00:00Z",
        "nonce": nonce,
        "receipt_digest": mapped["receipt_digest"],
        "decision_kind": "independent_criterion_acceptance",
    }
    return mapped, record


def test_criterion_acceptance_append_roundtrip_and_archived_ticket(tmp_path):
    from planfile.core.models.ticket import CRITERION_ACCEPTANCE_COLLECTION, TicketStatus

    crit_text = "Independent fixture exists with pinned version and explicit HOLD status."
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket(
        "Active criterion ticket",
        acceptance_criteria=[crit_text],
        source={
            "tool": "scope-project-projection",
            "context": {"finding_id": "org/repo/item-01"},
        },
    )
    mapped, record = _build_criterion_acceptance_fixture(ticket.id, crit_text)
    observed = pf.get_ticket(ticket.id).updated_at.isoformat()

    saved, recorded = pf.append_ticket_evidence(
        ticket.id,
        idempotency_key=record["nonce"],
        collection=CRITERION_ACCEPTANCE_COLLECTION,
        evidence=record,
        actor="human:owner",
        reason="Owner-authorized isolated test acceptance",
        expected_updated_at=observed,
    )
    assert recorded is True
    assert saved is not None
    entries = saved.outputs.result[CRITERION_ACCEPTANCE_COLLECTION]
    assert len(entries) == 1
    assert entries[0]["receipt_digest"] == mapped["receipt_digest"]
    assert entries[0]["decision_kind"] == "independent_criterion_acceptance"

    journal_bytes = pf.store._ticket_evidence_path(ticket.id).read_bytes()
    replay, replay_recorded = pf.append_ticket_evidence(
        ticket.id,
        idempotency_key=record["nonce"],
        collection=CRITERION_ACCEPTANCE_COLLECTION,
        evidence=record,
        actor="human:owner",
        reason="Owner-authorized isolated test acceptance",
        expected_updated_at=observed,
    )
    assert replay_recorded is False
    assert replay is not None
    assert pf.store._ticket_evidence_path(ticket.id).read_bytes() == journal_bytes

    # Archived / terminal done ticket preserves status and original acceptance_criteria.
    done_ticket = pf.create_ticket(
        "Archived done criterion ticket",
        status="done",
        acceptance_criteria=[crit_text],
        source={
            "tool": "scope-project-projection",
            "context": {"finding_id": "org/repo/item-01"},
        },
    )
    _, done_record = _build_criterion_acceptance_fixture(done_ticket.id, crit_text)
    done_observed = pf.get_ticket(done_ticket.id).updated_at.isoformat()
    done_saved, done_recorded = pf.append_ticket_evidence(
        done_ticket.id,
        idempotency_key=done_record["nonce"],
        collection=CRITERION_ACCEPTANCE_COLLECTION,
        evidence=done_record,
        actor="human:owner",
        reason="Owner-authorized test acceptance on terminal ticket",
        expected_updated_at=done_observed,
    )
    assert done_recorded is True
    assert done_saved is not None
    assert done_saved.status == TicketStatus.done
    assert done_saved.acceptance_criteria == [crit_text]


def test_criterion_acceptance_append_fail_closed_matrix(tmp_path):
    from planfile.core.models.ticket import CRITERION_ACCEPTANCE_COLLECTION

    crit_text = "Independent fixture exists with pinned version and explicit HOLD status."
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket(
        "Fail-closed criterion gate",
        acceptance_criteria=[crit_text],
        source={
            "tool": "scope-project-projection",
            "context": {"finding_id": "org/repo/item-01"},
        },
    )
    _, base_record = _build_criterion_acceptance_fixture(ticket.id, crit_text)
    observed = pf.get_ticket(ticket.id).updated_at.isoformat()

    # Missing expected_updated_at
    with pytest.raises(ValueError, match="criterion_acceptance_expected_updated_at_required"):
        pf.append_ticket_evidence(
            ticket.id,
            idempotency_key=base_record["nonce"],
            collection=CRITERION_ACCEPTANCE_COLLECTION,
            evidence=base_record,
            actor="human:owner",
            reason="Missing CAS",
        )

    # Stale expected_updated_at
    with pytest.raises(TicketUpdatedAtConflictError):
        pf.append_ticket_evidence(
            ticket.id,
            idempotency_key=base_record["nonce"],
            collection=CRITERION_ACCEPTANCE_COLLECTION,
            evidence=base_record,
            actor="human:owner",
            reason="Stale CAS",
            expected_updated_at="2020-01-01T00:00:00+00:00",
        )

    cases = [
        ("self_review", {**base_record, "reviewer_actor": "agent:author"}, base_record["nonce"], "criterion_acceptance_self_review_forbidden"),
        ("code_review_kind", {**base_record, "decision_kind": "pr_code_review"}, base_record["nonce"], "decision_kind"),
        ("nonce_mismatch", base_record, "different-nonce", "criterion_acceptance_idempotency_nonce_mismatch"),
        ("unmatched_criterion", {**base_record, "criterion_id": f"org/repo/item-01#primary:{'f' * 16}", "criterion_sha256": "f" * 64}, base_record["nonce"], "criterion_acceptance_text_not_found_in_ticket"),
        ("tampered_digest", {**base_record, "receipt_digest": "sha256:" + ("0" * 64)}, base_record["nonce"], "criterion_acceptance_receipt_digest_mismatch"),
        ("scope_mismatch", {**base_record, "scope": "scope://github.com/other/repo"}, base_record["nonce"], "criterion_acceptance_scope_mismatch"),
        ("decided_before_merge", {**base_record, "merged_at": "2026-12-29T16:30:00Z"}, base_record["nonce"], "criterion_acceptance_decided_before_merge"),
    ]
    for label, ev, idem_key, pattern in cases:
        with pytest.raises(ValueError, match=pattern):
            pf.append_ticket_evidence(
                ticket.id,
                idempotency_key=idem_key,
                collection=CRITERION_ACCEPTANCE_COLLECTION,
                evidence=ev,
                actor="human:owner",
                reason=f"Reject {label}",
                expected_updated_at=observed,
            )

    assert not pf.store._ticket_evidence_path(ticket.id).exists()


def test_api_evidence_append_forwards_expected_updated_at_and_gates_criterion_acceptance(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from planfile.api import server
    from planfile.core.models.ticket import CRITERION_ACCEPTANCE_COLLECTION

    crit_text = "Independent fixture exists with pinned version and explicit HOLD status."
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket(
        "API CAS criterion gate",
        acceptance_criteria=[crit_text],
        source={
            "tool": "scope-project-projection",
            "context": {"finding_id": "org/repo/item-01"},
        },
    )
    _, record = _build_criterion_acceptance_fixture(ticket.id, crit_text)
    observed = pf.get_ticket(ticket.id).updated_at.isoformat()
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    client = TestClient(server.app)

    # Stale expected_updated_at -> HTTP 409
    stale_resp = client.post(
        f"/tickets/{ticket.id}/evidence",
        json={
            "idempotency_key": record["nonce"],
            "collection": CRITERION_ACCEPTANCE_COLLECTION,
            "evidence": record,
            "actor": "human:owner",
            "reason": "Stale API CAS",
            "expected_updated_at": "2020-01-01T00:00:00+00:00",
        },
    )
    assert stale_resp.status_code == 409

    # Missing expected_updated_at for criterion_acceptance -> HTTP 422
    missing_cas_resp = client.post(
        f"/tickets/{ticket.id}/evidence",
        json={
            "idempotency_key": record["nonce"],
            "collection": CRITERION_ACCEPTANCE_COLLECTION,
            "evidence": record,
            "actor": "human:owner",
            "reason": "Missing API CAS",
        },
    )
    assert missing_cas_resp.status_code == 422

    # Valid criterion_acceptance with current expected_updated_at -> HTTP 200 (recorded)
    payload = {
        "idempotency_key": record["nonce"],
        "collection": CRITERION_ACCEPTANCE_COLLECTION,
        "evidence": record,
        "actor": "human:owner",
        "reason": "Authorized API test acceptance",
        "expected_updated_at": observed,
    }
    first = client.post(f"/tickets/{ticket.id}/evidence", json=payload)
    assert first.status_code == 200
    assert first.json()["recorded"] is True
    assert first.json()["deduplicated"] is False

    # Idempotent retry with original expected_updated_at -> HTTP 200 (deduplicated)
    retry = client.post(f"/tickets/{ticket.id}/evidence", json=payload)
    assert retry.status_code == 200
    assert retry.json()["recorded"] is False
    assert retry.json()["deduplicated"] is True
