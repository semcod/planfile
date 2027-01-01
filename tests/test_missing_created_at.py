"""Tickets without a stored creation time keep one stable value."""

from datetime import datetime, timezone

import pytest

from planfile.core.store import PlanfileStore
from planfile.core.store_tickets import TicketStoreMixin

FIRST = "2026-09-01T08:00:00+00:00"
LATER = "2026-11-17T19:01:41+00:00"


def read(**fields):
    return TicketStoreMixin()._validate_ticket_data({"id": "T-1", "name": "Imported", **fields})


@pytest.mark.parametrize("fields", [
    {"updated_at": FIRST},
    {"updated_at": LATER, "history": [{"timestamp": LATER}, {"timestamp": FIRST}]},
    {"updated_at": LATER, "source": {"tool": "github", "timestamp": "2026-09-01T08:00:00Z"}},
    {"updated_at": datetime(2026, 9, 1, 8), "history": [{"timestamp": "unknown"}, {}]},
    {"updated_at": FIRST, "created_at": None},
])
def test_missing_creation_time_is_the_oldest_recorded_time(fields):
    assert read(**fields).created_at == datetime(2026, 9, 1, 8, tzinfo=timezone.utc)


def test_stored_creation_time_is_not_replaced():
    assert read(created_at=LATER, updated_at=FIRST).created_at == datetime.fromisoformat(LATER)


def test_new_ticket_without_any_time_uses_the_current_time():
    before = datetime.now(timezone.utc)
    assert before <= read().created_at <= datetime.now(timezone.utc)


def test_reading_does_not_change_the_store(tmp_path):
    store = PlanfileStore(str(tmp_path))
    store.init()
    path = tmp_path / ".planfile" / "sprints" / "current.yaml"
    path.write_text(
        "sprint:\n  id: current\n  tickets:\n    T-1:\n      id: T-1\n      name: Imported\n"
        f"      status: open\n      updated_at: '{FIRST}'\n", encoding="utf-8")
    before = path.read_bytes()
    times = {PlanfileStore(str(tmp_path)).get_ticket("T-1").created_at for _ in range(2)}
    assert times == {datetime(2026, 9, 1, 8, tzinfo=timezone.utc)}
    assert path.read_bytes() == before
