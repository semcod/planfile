"""A durable change must retire the previous CAS token on both YAML backends."""

import json
from datetime import datetime, timedelta

import pytest

from planfile import Planfile
from planfile.core import store
from planfile.core.claim_receipts import ticket_revision
from planfile.core.store import TicketUpdatedAtConflictError


class _ClockType(type):
    def __instancecheck__(cls, obj):
        # Ticket validation returns real datetimes. Keep the SDK type check intact.
        return isinstance(obj, datetime)


class _Clock(datetime, metaclass=_ClockType):
    value = None

    @classmethod
    def now(cls, tz=None):
        return cls.value.astimezone(tz) if tz else cls.value.replace(tzinfo=None)


@pytest.fixture(params=["single-yaml", "sharded-yaml"])
def ticket(request, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    pf = Planfile(str(tmp_path))
    assert pf.store.primary_project_dir == tmp_path
    item = pf.create_ticket("Review the release", priority="normal")
    if request.param == "sharded-yaml":
        pf.store.migrate_to_sharded_yaml(shard_size=1)
    assert pf.store.storage_backend() == request.param
    # Establish a whole-second base later than creation, without sleeping.
    clock = item.updated_at.replace(microsecond=0) + timedelta(seconds=2)
    monkeypatch.setattr(_Clock, "value", clock)
    monkeypatch.setattr(store, "datetime", _Clock)
    before = pf.update_ticket(item.id, priority="high")
    assert before.updated_at == clock
    return pf, before


def _append(pf, item, key):
    return pf.append_ticket_evidence(
        item.id,
        collection="checks",
        idempotency_key=key,
        evidence={"check": key},
        expected_updated_at=ticket_revision(item),
        actor="test",
        reason="Record an observation",
    )


@pytest.mark.parametrize("delta_us", [25, 0, -1000])
def test_append_and_update_retire_the_previous_revision(ticket, tmp_path, delta_us):
    pf, before = ticket
    _Clock.value += timedelta(microseconds=delta_us)
    first, added = _append(pf, before, "one")
    assert added
    reader = Planfile(str(tmp_path))
    current = reader.get_ticket(before.id, repair_index=False)
    assert first.updated_at == current.updated_at > before.updated_at
    journal = pf.store._ticket_evidence_path(before.id)
    original = journal.read_bytes()
    assert datetime.fromisoformat(json.loads(original)["timestamp"]) == current.updated_at

    replay, added = _append(reader, before, "one")
    assert not added and replay.updated_at == current.updated_at
    with pytest.raises(TicketUpdatedAtConflictError):
        _append(reader, before, "two")
    with pytest.raises(TicketUpdatedAtConflictError):
        pf.update_ticket(before.id, priority="low", expected_updated_at=ticket_revision(before))
    assert journal.read_bytes() == original

    changed = pf.update_ticket(
        before.id, priority="low", expected_updated_at=current.updated_at.isoformat()
    )
    assert changed.updated_at > current.updated_at
    assert datetime.fromisoformat(changed.history[-1]["timestamp"]) == changed.updated_at
    with pytest.raises(TicketUpdatedAtConflictError):
        _append(reader, current, "two")
    second, added = _append(reader, changed, "two")
    assert added and second.updated_at > changed.updated_at
    assert len(journal.read_bytes().splitlines()) == 2
    final = Planfile(str(tmp_path)).get_ticket(before.id, repair_index=False)
    assert final.updated_at == second.updated_at
    assert final.priority == "low" and len(final.history) == len(before.history) + 1


def test_unguarded_updates_and_moves_follow_journal_time(ticket, tmp_path):
    pf, before = ticket
    _Clock.value += timedelta(seconds=2)
    first, added = _append(pf, before, "one")
    assert added
    _Clock.value -= timedelta(seconds=5)
    changed = pf.update_ticket(before.id, description="Next review")
    assert changed.updated_at > first.updated_at
    assert pf.store.move_ticket(before.id, "backlog")
    moved = Planfile(str(tmp_path)).get_ticket(before.id, repair_index=False)
    assert moved.sprint == "backlog" and moved.updated_at > changed.updated_at
    assert datetime.fromisoformat(moved.history[-1]["timestamp"]) == moved.updated_at
    with pytest.raises(TicketUpdatedAtConflictError):
        _append(pf, changed, "two")


def test_existing_journal_compares_instants_and_preserves_input(ticket):
    pf, _ = ticket
    original = {"updated_at": "2026-12-27T12:00:00Z"}
    later = "2026-12-27T11:00:00.000025-01:00"
    events = [
        {"collection": "checks", "timestamp": ts, "evidence": {"check": i}}
        for i, ts in enumerate([later, "2026-12-27T13:00:00+02:00"])
    ]
    events.append(
        {
            "collection": "execution_events",
            "timestamp": "2027-01-01T00:00:00Z",
            "evidence": {"event_id": "observation"},
        }
    )
    projected = pf.store._apply_ticket_evidence_events(original, events)
    assert projected["updated_at"] == later
    assert original == {"updated_at": "2026-12-27T12:00:00Z"}
    assert len(projected["outputs"]["result"]["checks"]) == 2
    assert projected["execution_events"] == [{"event_id": "observation"}]


def test_legacy_mapping_key_selects_the_evidence_journal(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    backend = store.Store(tmp_path)
    backend.init()
    tid = "GITHUB-138"
    base = "2026-09-19T12:00:00+00:00"
    row = {"name": "Legacy issue", "status": "open", "updated_at": base}
    backend.save_sprint("current", {"id": "current", "tickets": {tid: row}})
    later = "2026-09-19T12:01:00+00:00"
    event = {"timestamp": later, "collection": "checks", "evidence": {"check": "legacy"}}
    with backend.mutation_lock():
        backend._append_ticket_evidence_event(tid, event)
    with pytest.raises(TicketUpdatedAtConflictError):
        backend.update_ticket(tid, id=tid, expected_updated_at=base, priority="low")
    updated = backend.update_ticket(tid, id=tid, expected_updated_at=later, priority="high")
    assert updated.id == tid and updated.priority == "high"
    assert updated.outputs.result["checks"] == [event["evidence"]]
