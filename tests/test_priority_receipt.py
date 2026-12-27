from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from planfile import Planfile
from planfile.api import server
from planfile.core.claim_receipts import ticket_revision


def test_priority_receipt_capability_and_response_contract():
    client = TestClient(server.app)
    health = client.get("/health").json()
    schema = client.get("/openapi.json").json()
    capability = "ticket.update.priority_write_receipt.v1"
    assert health["capabilities"].count(capability) == 1
    assert schema["info"]["x-planfile-capabilities"] == health["capabilities"]

    route = schema["paths"]["/tickets/{ticket_id}/update-if-current"]["post"]
    response = route["responses"]["200"]["content"]["application/json"]["schema"]
    models = {part["$ref"].split("/")[-1] for part in response["anyOf"]}
    assert models == {"TicketConditionalWriteSnapshot", "TicketPriorityWriteResponse"}
    components = schema["components"]["schemas"]
    receipt = components["TicketPriorityWriteReceiptResponse"]
    assert set(receipt["required"]) == {"request_id", "by", "native_revision"}
    assert receipt["properties"]["native_revision"]["format"] == "date-time"
    assert set(components["TicketPriorityWriteResponse"]["required"]) == {
        "ticket_id", "replayed", "receipt"
    }


@pytest.fixture(params=["single-yaml", "sharded-yaml"])
def store(request, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    pf = Planfile(tmp_path)
    ticket = pf.create_ticket("Review the release", priority="normal")
    if request.param == "sharded-yaml":
        pf.store.migrate_to_sharded_yaml(shard_size=1)
    assert pf.store.primary_project_dir == tmp_path
    assert pf.store.storage_backend() == request.param
    monkeypatch.setattr(server, "get_planfile", lambda: Planfile(tmp_path))
    return pf, ticket.id


def _read(store):
    pf, tid = store
    return Planfile(pf.store.primary_project_dir).get_ticket(tid, repair_index=False)


def _request(store, **overrides):
    return {
        "request_id": "triage-1",
        "actor": "agent:triage",
        "reason": "Reorder the queue",
        "expected_updated_at": ticket_revision(_read(store)),
        "priority": "high",
        **overrides,
    }


def _call(store, request):
    return TestClient(server.app).post(
        f"/tickets/{store[1]}/update-if-current", json=request
    )


def test_replay_survives_reopen_and_later_update(store):
    request = _request(store)
    first = _call(store, request)
    assert first.status_code == 200
    assert server.TicketPriorityWriteResponse.model_validate(first.json())
    assert first.json()["replayed"] is False
    committed = _read(store)
    assert first.json()["receipt"]["native_revision"] == ticket_revision(committed)
    pf, tid = store
    later = pf.update_ticket(tid, priority="low")
    assert ticket_revision(later) != ticket_revision(committed)

    replay = _call(store, request)
    assert replay.status_code == 200
    assert replay.json() == {**first.json(), "replayed": True}
    assert _read(store) == later
    stale = _call(store, {**request, "request_id": "another-request"})
    assert stale.status_code == 409
    assert stale.json()["detail"] == "ticket_updated_at_precondition_failed"
    conflict = _call(store, {**request, "priority": "critical"})
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "request_id_reused"
    assert _read(store) == later


def test_concurrent_replays_create_one_history_entry(store, monkeypatch):
    pf, _ = store
    # Production reuses one backend. The test verifies serialization rather than
    # the lock timeout, which has separate tests, so allow slow fixture I/O.
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    monkeypatch.setattr(pf.store, "LOCK_TIMEOUT_SECONDS", 60)
    request = _request(store)
    before = len(_read(store).history)
    barrier = Barrier(2, timeout=30)

    def submit():
        barrier.wait()
        return _call(store, request)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = [pool.submit(submit) for _ in range(2)]
        first, second = [future.result(timeout=90) for future in responses]
    assert first.status_code == second.status_code == 200, [first.json(), second.json()]
    assert first.json()["receipt"] == second.json()["receipt"]
    assert sorted(result.json()["replayed"] for result in (first, second)) == [
        False, True
    ]
    assert len(_read(store).history) == before + 1


def test_request_key_cannot_change_other_fields(store):
    before = _read(store)
    response = _call(store, _request(store, title="Unexpected change"))
    assert response.status_code == 422
    assert _read(store) == before


def test_unkeyed_patch_keeps_the_existing_response(store):
    request = _request(store)
    del request["request_id"]
    response = _call(store, request)
    assert response.status_code == 200
    assert server.TicketConditionalWriteSnapshot.model_validate(response.json())
    assert response.json()["id"] == store[1]
    assert response.json()["priority"] == "high"
    assert "priority_write_receipts" not in response.json()


def test_key_binding_distinguishes_actors_and_round_trips_the_receipt(store):
    initial = _request(store)
    first = _call(store, initial)
    assert first.status_code == 200
    status = _read(store)
    assert status.priority_write_receipts is not None
    (receipt,) = status.priority_write_receipts
    assert set(receipt.model_dump()) == {
        "key_digest", "request_digest", "native_revision"
    }

    stale = _call(store, {**initial, "actor": "agent:another"})
    assert stale.status_code == 409
    assert stale.json()["detail"] == "ticket_updated_at_precondition_failed"
    new = _call(store, _request(store, actor="agent:another", priority="low"))
    assert new.status_code == 200
    assert new.json()["replayed"] is False
    assert _call(store, initial).json() == {**first.json(), "replayed": True}


def test_failure_before_canonical_write_commits_neither_priority_nor_receipt(
    store, monkeypatch
):
    pf, tid = store
    before = _read(store)
    initial = _request(store)

    def fail_before_write(*args, **kwargs):
        raise OSError("synthetic write failure")

    with monkeypatch.context() as patch:
        patch.setattr(pf.store, "_write_yaml_atomic", fail_before_write)
        if pf.store.storage_backend() == "sharded-yaml":
            patch.setattr(
                type(pf.store._sharded_storage()), "upsert_ticket", fail_before_write
            )
        with pytest.raises(OSError, match="synthetic write failure"):
            pf.store.reprioritize_with_receipt(tid, **initial)
    assert _read(store) == before
    assert _call(store, initial).status_code == 200
    assert _read(store).priority == "high"


def test_keyed_update_preserves_process_envelope_checks(store):
    pf, tid = store
    tagged = pf.update_ticket(tid, labels=["process-envelope:v2"])
    request = _request(store)
    keyed = _call(store, request)
    del request["request_id"]
    unkeyed = _call(store, request)
    assert keyed.status_code == unkeyed.status_code == 422
    assert keyed.json()["detail"] == unkeyed.json()["detail"] == "process_envelope_required"
    assert _read(store) == tagged


def test_generic_store_write_cannot_inject_receipts(store):
    pf, tid = store
    before = _read(store)
    with pytest.raises(ValueError, match="priority_write_receipts_are_store_managed"):
        pf.update_ticket(tid, priority="high", _priority_receipt=("0" * 64, "1" * 64))
    assert _read(store) == before
