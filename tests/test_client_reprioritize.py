"""Tests for PlanfileClient.reprioritize (CAS) and PlanfileClient.discover (cursor)."""

from __future__ import annotations

import pytest

from planfile import Planfile
from planfile.client import PlanfileClient


def test_reprioritize_updates_priority_only_with_cas_readback(tmp_path) -> None:
    backend = Planfile(str(tmp_path))
    ticket = backend.create_ticket(
        name="Bounded reprioritization",
        priority="normal",
        files=["src/service.py"],
    )
    client = PlanfileClient(backend=backend)
    started = client.start(ticket.id, assigned_to="worker-a", actor="koru")
    assert started.code == "ok"
    before = started.ticket
    assert before is not None

    result = client.reprioritize(
        ticket.id,
        "p0",
        expected_updated_at=before["updated_at"],
        reason="urgent scope finding",
        actor="taskinity",
    )

    assert result.code == "ok"
    assert result.operation == "reprioritize"
    assert not result.retryable
    after = result.ticket
    assert after is not None
    assert after["priority"] == "critical"
    assert after["status"] == before["status"]
    assert after["files"] == ["src/service.py"]
    assert after["execution"]["assigned_to"] == "worker-a"
    assert after["execution"]["state"] == "running"

    persisted = backend.get_ticket(ticket.id)
    assert persisted is not None
    assert persisted.priority == "critical"
    assert persisted.files == ["src/service.py"]
    assert persisted.execution is not None
    assert persisted.execution.assigned_to == "worker-a"


def test_reprioritize_rejects_stale_revision_without_mutating(tmp_path) -> None:
    backend = Planfile(str(tmp_path))
    ticket = backend.create_ticket(name="CAS conflict check", priority="normal")
    client = PlanfileClient(backend=backend)
    initial_updated_at = ticket.model_dump(mode="json")["updated_at"]

    first = client.reprioritize(
        ticket.id,
        "high",
        expected_updated_at=initial_updated_at,
        actor="taskinity",
    )
    assert first.code == "ok"

    stale = client.reprioritize(
        ticket.id,
        "low",
        expected_updated_at="1999-01-01T00:00:00Z",
        actor="taskinity",
    )

    assert stale.code == "version_conflict"
    assert stale.operation == "reprioritize"
    assert not stale.retryable
    assert stale.error == "ticket_updated_at_precondition_failed"
    persisted = backend.get_ticket(ticket.id)
    assert persisted is not None
    assert persisted.priority == "high"


def test_reprioritize_rejects_blank_cas_invalid_priority_and_missing_ticket(
    tmp_path,
) -> None:
    backend = Planfile(str(tmp_path))
    ticket = backend.create_ticket(name="Validation check", priority="normal")
    client = PlanfileClient(backend=backend)

    blank = client.reprioritize(ticket.id, "high", expected_updated_at="   ")
    assert blank.code == "invalid_transition"
    assert blank.error == "expected_updated_at_required"

    bad_prio = client.reprioritize(
        ticket.id,
        "urgent-invalid",
        expected_updated_at=ticket.model_dump(mode="json")["updated_at"],
    )
    assert bad_prio.code == "invalid_transition"
    assert bad_prio.error and "inbound_priority_invalid" in bad_prio.error

    missing = client.reprioritize(
        "PLF-404",
        "high",
        expected_updated_at="2026-01-01T00:00:00Z",
    )
    assert missing.code == "ticket_not_found"


def test_discover_paginates_without_duplicates_and_rejects_bad_cursor(tmp_path) -> None:
    backend = Planfile(str(tmp_path))
    created_ids = [
        backend.create_ticket(
            name=f"Queued item {idx}",
            priority="normal",
            execution={"queue": "coding-agent", "state": "ready"},
        ).id
        for idx in range(5)
    ]
    backend.store.configure_ticket_index(True)
    client = PlanfileClient(backend=backend)

    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        page = client.discover(
            mode="queue",
            queue="coding-agent",
            state="ready",
            limit=2,
            cursor=cursor,
        )
        ids = [entry["id"] for entry in page["tickets"]]
        assert len(ids) <= 2
        seen.extend(ids)
        pages += 1
        cursor = page.get("next_cursor")
        if cursor is None:
            break
        assert pages <= 5

    assert len(seen) == len(set(seen))
    assert set(created_ids) == set(seen)
    assert pages == 3

    with pytest.raises(ValueError):
        client.discover(
            mode="queue",
            queue="coding-agent",
            state="ready",
            limit=2,
            cursor="invalid-cursor",
        )
