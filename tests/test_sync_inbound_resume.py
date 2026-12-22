"""An inbound sync stopped by its deadline continues where it stopped (issue 649)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from planfile.core.store import PlanfileStore
from planfile.sync import operations
from planfile.sync.deadline import SyncDeadlineExceededError
from planfile.sync.operations import sync_from_external
from planfile.sync.state import SyncState

START = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _issue(number: int, updated_at, title: str | None = None):
    return SimpleNamespace(
        id=str(number), key=f"#{number}", name=title or f"Remote issue {number}", status="open",
        assignee=None, labels=[], description=f"body {number}", metadata={},
        url=f"https://github.com/fixture/repo/issues/{number}", updated_at=updated_at,
    )


class _Backend:
    """GitHub-like provider: newest first, with an inclusive ``since`` filter."""

    config = {"repo": "fixture/repo"}

    def __init__(self, issues):
        self.issues = list(issues)
        self.windows: list[list[str]] = []

    def list_tickets(self, labels=None, since=None):
        found = [
            issue for issue in reversed(self.issues)
            if since is None or datetime.fromisoformat(issue.updated_at) >= since
        ]
        self.windows.append([issue.id for issue in found])
        return found


@pytest.fixture
def store(tmp_path):
    result = PlanfileStore(str(tmp_path))
    result.init()
    return result


@pytest.fixture
def run(store, monkeypatch):
    """Run one sync whose deadline passes after ``budget`` processed tickets."""
    now = {"value": 0.0}
    monkeypatch.setattr("planfile.sync.deadline.time.monotonic", lambda: now["value"])
    original = operations._process_external_ticket
    processed: list[str] = []

    def _run(backend, budget=None, before=None, inside=False):
        processed.clear()
        now["value"] = 0.0

        def step(ext_ticket, *args, **kwargs):
            if before is not None:
                before(ext_ticket)
            if inside and len(processed) == budget:
                raise SyncDeadlineExceededError("local_projection", 1.0, 2.0)
            result = original(ext_ticket, *args, **kwargs)
            processed.append(ext_ticket.id)
            if not inside and len(processed) == budget:
                now["value"] = 2.0
            return result

        monkeypatch.setattr(operations, "_process_external_ticket", step)
        arguments = (backend, store, False, "github")
        if budget is None:
            sync_from_external(*arguments, timeout_seconds=1.0)
        else:
            with pytest.raises(SyncDeadlineExceededError):
                sync_from_external(*arguments, timeout_seconds=1.0)
        return list(processed)

    return _run


def _issues(count: int):
    return [_issue(n, (START + timedelta(hours=n)).isoformat()) for n in range(1, count + 1)]


def _cursor(store) -> str | None:
    state = SyncState(store.base_dir, "github", repository="fixture/repo").get_last_sync()
    return state.get("inbound_cursor_at")


def _titles(store) -> set[str]:
    return {ticket.name for ticket in store.list_tickets(sprint="all")}


@pytest.mark.parametrize("inside", [False, True])
def test_next_run_handles_only_the_remaining_tickets(store, run, inside):
    backend = _Backend(_issues(6))
    assert run(backend, budget=2, inside=inside) == ["1", "2"]
    assert run(backend, budget=2, inside=inside) == ["3", "4"]
    assert run(backend) == ["5", "6"]
    assert backend.windows == [
        ["6", "5", "4", "3", "2", "1"], ["6", "5", "4", "3"], ["6", "5"],
    ]
    assert _titles(store) == {f"Remote issue {n}" for n in range(1, 7)}


def test_update_of_a_finished_ticket_between_runs_is_not_lost(store, run):
    issues = _issues(4)
    backend = _Backend(issues)
    run(backend, budget=2)
    issues[0] = _issue(1, (START + timedelta(hours=9)).isoformat(), "Changed later")
    backend.issues = issues[1:] + issues[:1]
    assert run(backend) == ["3", "4", "1"]
    assert "Changed later" in _titles(store)


def test_tickets_with_the_same_update_time_are_all_repeated(store, run):
    same = (START + timedelta(hours=1)).isoformat()
    backend = _Backend([_issue(n, same) for n in (1, 2, 3)])
    run(backend, budget=2)
    assert sorted(run(backend)) == ["1", "2", "3"]


def test_cursor_does_not_pass_a_ticket_that_needs_reconciliation(store, run):
    backend = _Backend(_issues(5))

    def refuse_second(ticket):
        if ticket.id == "2":
            raise ValueError("inbound_terminal_transition_requires_execution_reconciliation")

    assert run(backend, budget=3, before=refuse_second) == ["1", "3", "4"]
    assert run(backend) == ["2", "3", "4", "5"]


@pytest.mark.parametrize("updated_at", [None, "not a date", "2026-12-01T12:00:00"])
def test_unusable_update_time_keeps_the_whole_window(store, run, updated_at):
    issues = _issues(3)
    issues[1] = _issue(2, updated_at)
    backend = _Backend(issues)
    run(backend, budget=1)
    assert _cursor(store) is None


def test_interrupted_run_without_progress_keeps_the_cursor(store, run):
    backend = _Backend(_issues(3))
    run(backend)
    before = _cursor(store)
    backend.issues.append(_issue(4, before))
    run(backend, budget=0, inside=True)
    assert datetime.fromisoformat(_cursor(store)) <= datetime.fromisoformat(before) + timedelta(
        seconds=operations._INCREMENTAL_SINCE_OVERLAP_SECONDS
    )
    assert run(backend) == ["4"]
