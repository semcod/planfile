"""Evidence for a ticket of one store must not reach the same ID in another store."""

from __future__ import annotations

import pytest

from planfile import Planfile
from planfile.core.store import EvidenceTargetMismatchError

RECEIPT = {
    "idempotency_key": "receipt-1",
    "collection": "checks",
    "evidence": {"status": "ok"},
    "reason": "verified",
    "actor": "test",
}


def _store(path, name):
    path.mkdir()
    pf = Planfile(str(path))
    ticket = pf.create_ticket(name, sync={"github": {"repository": f"example/{path.name}"}})
    return pf, ticket


@pytest.fixture
def stores(tmp_path):
    """Two stores that give the same ID to different tickets."""
    source, other = _store(tmp_path / "source", "Repair the index"), _store(tmp_path / "other", "Notify the founder")
    assert source[1].id == other[1].id
    return source, other


def _target(pf, ticket, **changes):
    return {"store_identity": pf.store_identity, "name": ticket.name, **changes}


def _snapshot(pf):
    """All files except locks, so that events, history and indexes are included."""
    files = (path for path in pf.store.base_dir.rglob("*") if path.is_file() and "lock" not in path.name)
    return {path: path.read_bytes() for path in files}


def test_a_receipt_reaches_only_the_observed_store(stores):
    (source, ticket), (other, _) = stores
    target = _target(source, ticket, repository="example/source")
    before = _snapshot(other)
    for _ in range(2):
        with pytest.raises(EvidenceTargetMismatchError, match="evidence_target_store_mismatch"):
            other.append_ticket_evidence(ticket.id, expected_target=target, **RECEIPT)
    assert _snapshot(other) == before

    assert source.append_ticket_evidence(ticket.id, expected_target=target, **RECEIPT)[1] is True
    assert source.append_ticket_evidence(ticket.id, expected_target=target, **RECEIPT)[1] is False


@pytest.mark.parametrize(
    "changes, code",
    [({"name": "Another ticket"}, "name_mismatch"), ({"repository": "example/other"}, "repository_mismatch")],
)
def test_another_ticket_in_the_same_store_is_refused_even_for_a_replay(stores, changes, code):
    (pf, ticket), _ = stores
    pf.append_ticket_evidence(ticket.id, **RECEIPT)
    before = _snapshot(pf)
    with pytest.raises(EvidenceTargetMismatchError, match=code):
        pf.append_ticket_evidence(ticket.id, expected_target=_target(pf, ticket, **changes), **RECEIPT)
    assert _snapshot(pf) == before


@pytest.mark.parametrize("target", [{}, {"name": "Repair the index"}, {"unknown": "x"}])
def test_an_incomplete_target_is_not_ignored(stores, target):
    (pf, ticket), _ = stores
    with pytest.raises(ValueError, match="evidence_expected_target_invalid"):
        pf.append_ticket_evidence(ticket.id, expected_target=target, **RECEIPT)


def test_api_refuses_another_target_and_keeps_old_requests_working(stores, monkeypatch):
    from starlette.testclient import TestClient

    from planfile.api import server

    (source, ticket), (other, _) = stores
    monkeypatch.setattr(server, "get_planfile", lambda: other)
    assert "ticket.evidence.expected_target.v1" in server.API_CAPABILITIES
    client, url = TestClient(server.app), f"/tickets/{ticket.id}/evidence"

    refused = client.post(url, json={**RECEIPT, "expected_target": _target(source, ticket)})
    assert (refused.status_code, refused.json()["detail"]) == (409, "evidence_target_store_mismatch")
    assert client.post(url, json={**RECEIPT, "expected_target": {"name": ticket.name}}).status_code == 422
    assert other.get_ticket(ticket.id).outputs is None

    assert client.post(url, json=RECEIPT).json()["recorded"] is True
