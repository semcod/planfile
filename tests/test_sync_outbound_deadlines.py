"""Tests for monotonic outbound deadlines, wrapper unwrapping, and snapshot guard scaling."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

from planfile.cli.groups.sync import core as sync_core
from planfile.cli.groups.sync import fleet as fleet_mod
from planfile.cli.groups.sync import register_sync_commands
from planfile.core.store import PlanfileStore, Ticket
from planfile.sync import deadline as deadline_module
from planfile.sync.base import TicketState
from planfile.sync.deadline import SyncDeadline, SyncDeadlineExceededError, bind_backend_deadline
from planfile.sync.outbound import sync_to_external
from planfile.sync.receipts import latest_ticket_receipts


def _remote_issue(issue_id: str, title: str, description: str, status: str = "open") -> TicketState:
    return TicketState(
        id=issue_id,
        name=title,
        description=description,
        status=status,
        url=f"https://github.com/fixture/repo/issues/{issue_id}",
        metadata={},
    )


def _extract_deadline_json(output: str) -> dict:
    for line in output.splitlines():
        candidate = line.strip()
        if candidate.startswith("{") and "sync_deadline_exceeded" in candidate:
            return json.loads(candidate)
    raise AssertionError(f"Expected single-line JSON diagnostic in output, got:\n{output}")


def _seed_store(tmp_path, count: int = 3, *, sharded: bool = False) -> PlanfileStore:
    store = PlanfileStore(tmp_path)
    store.init()
    for idx in range(1, count + 1):
        store.create_ticket(
            Ticket(
                id=f"PLF-{idx:03d}",
                name=f"Mapped issue {idx}",
                description=f"local baseline {idx}",
                status="open",
                sprint="backlog",
                integration=["github"],
                sync={
                    "github": {
                        "id": str(100 + idx),
                        "url": f"https://github.com/fixture/repo/issues/{100 + idx}",
                        "repository": "fixture/repo",
                    }
                },
            )
        )
    if sharded:
        store.migrate_to_sharded_yaml()
    return store


@pytest.fixture
def advance_clock(monkeypatch):
    """Only SyncDeadline sees simulated time. Store and CLI keep their real clocks."""
    now = 0.0

    def advance(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(deadline_module, "time", SimpleNamespace(monotonic=lambda: now))
    return advance


def test_sync_to_external_stops_at_outbound_deadline_without_false_failure_receipts(
    tmp_path, advance_clock,
):
    store = _seed_store(tmp_path, count=3)

    class SlowUpdateBackend:
        config = {"repo": "fixture/repo"}

        def __init__(self):
            self.remote = {
                str(100 + idx): _remote_issue(str(100 + idx), f"Mapped issue {idx}", f"old {idx}")
                for idx in (1, 2, 3)
            }
            self.updated_ids: list[str] = []

        def get_ticket(self, remote_id: str):
            return deepcopy(self.remote[str(remote_id)])

        def update_ticket(self, remote_id: str, **changes):
            self.updated_ids.append(str(remote_id))
            self.remote[str(remote_id)].description = changes["body"]
            advance_clock(0.32 if str(remote_id) == "101" else 0.40)

    backend = SlowUpdateBackend()
    tickets, _, source, data = sync_core._load_tickets_for_sync(
        store, str(store.project_dir), "github"
    )

    with pytest.raises(SyncDeadlineExceededError) as exc_info:
        sync_to_external(
            backend,
            tickets,
            False,
            store,
            "github",
            source,
            data,
            timeout_seconds=0.56,
        )

    err = exc_info.value
    assert err.stage == "outbound_publish"
    assert err.completed_tickets == ("PLF-001",)
    assert err.pending_tickets == ("PLF-002", "PLF-003")
    assert backend.updated_ids == ["101", "102"]
    assert "GitHub outbound sync exceeded deadline" in str(err)

    receipts = latest_ticket_receipts(store.base_dir, "github", "fixture/repo")
    assert list(receipts.keys()) == ["PLF-001"]
    assert receipts["PLF-001"]["outcome"] == "succeeded"


def test_bind_backend_deadline_unwraps_inbound_observation_and_requester(monkeypatch):
    class FakeRequester:
        def __init__(self):
            self._Requester__timeout = 30.0

    req = FakeRequester()

    class InnerBackend:
        config = {"repo": "fixture/repo"}
        preserves_remote_titles = True
        _managed_description_projection = True

        def __init__(self):
            self.repo = SimpleNamespace(_requester=req)

        def get_ticket(self, remote_id: str):
            raise TimeoutError("simulated slow readback")

        def update_ticket(self, remote_id: str, **changes):
            return None

    inner = InnerBackend()
    observer = sync_core._InboundObservation(inner)

    now = [10.0]
    deadline = SyncDeadline(0.5, clock=lambda: now[0])
    with bind_backend_deadline(observer, deadline):
        assert req._Requester__timeout == pytest.approx(0.5)
        now[0] = 10.6
        with pytest.raises(SyncDeadlineExceededError):
            observer.get_ticket("101")

    assert req._Requester__timeout == pytest.approx(30.0)


def test_cli_bidirectional_sync_shares_monotonic_deadline_and_emits_json(
    tmp_path, monkeypatch, advance_clock,
):
    store = _seed_store(tmp_path, count=2)

    class SlowOutboundBackend:
        config = {"repo": "fixture/repo"}
        preserves_remote_titles = True
        _managed_description_projection = True

        def __init__(self):
            self.remote = {
                "101": _remote_issue("101", "Mapped issue 1", "remote baseline 1"),
                "102": _remote_issue("102", "Mapped issue 2", "remote baseline 2"),
            }
            self.updates: list[str] = []

        def list_tickets(self, **kwargs):
            # Neither phase alone exhausts 0.64s. Together they take 0.72s.
            advance_clock(0.20)
            return [deepcopy(self.remote["101"]), deepcopy(self.remote["102"])]

        def get_ticket(self, remote_id: str):
            return deepcopy(self.remote[str(remote_id)])

        def update_ticket(self, remote_id: str, **changes):
            self.updates.append(str(remote_id))
            self.remote[str(remote_id)].description = changes["body"]
            advance_clock(0.32 if str(remote_id) == "101" else 0.20)

    backend = SlowOutboundBackend()
    monkeypatch.setattr(sync_core, "_initialize_backend", lambda *args, **kwargs: backend)

    cli = typer.Typer()
    register_sync_commands(cli)
    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "sync",
            "github",
            str(store.project_dir),
            "--direction",
            "both",
            "--repo",
            "fixture/repo",
            "--timeout",
            "0.64",
        ],
    )

    assert result.exit_code == 1, result.output
    payload = _extract_deadline_json(result.output)
    assert payload["error"] == "sync_deadline_exceeded"
    assert payload["stage"] == "outbound_publish"
    assert payload["completed_tickets"] == ["PLF-001"]
    assert payload["pending_tickets"] == ["PLF-002"]
    assert backend.updates == ["101", "102"]


def test_sync_fleet_marks_timed_out_repo_and_continues(tmp_path, monkeypatch):
    repo_slow = tmp_path / "org" / "slow-repo"
    repo_fast = tmp_path / "org" / "fast-repo"
    repo_slow.mkdir(parents=True)
    repo_fast.mkdir(parents=True)

    monkeypatch.setattr(
        fleet_mod,
        "discover_fleet_repositories",
        lambda _root, max_depth=2: [
            (repo_slow, "org/slow-repo"),
            (repo_fast, "org/fast-repo"),
        ],
    )

    calls: list[tuple[str, dict]] = []

    def _fake_sync(_integ: str, path: str, **kwargs):
        calls.append((Path(path).name, kwargs))
        if Path(path) == repo_slow:
            raise typer.Exit(1)

    monkeypatch.setattr(fleet_mod, "sync_integration", _fake_sync)

    stats = fleet_mod.sync_fleet(tmp_path, direction="both", timeout_seconds=12.0)
    assert stats["scanned"] == 2
    assert stats["failed"] == 1
    assert stats["synced"] == 1
    assert {name for name, _ in calls} == {"slow-repo", "fast-repo"}
    assert calls[0][1]["timeout_seconds"] == pytest.approx(12.0)


def test_outbound_snapshot_guard_batches_yaml_reads_and_detects_concurrent_changes(tmp_path):
    store = _seed_store(tmp_path, count=4, sharded=False)
    tickets, _, _, _ = sync_core._load_tickets_for_sync(
        store, str(store.project_dir), "github"
    )
    guard = sync_core._OutboundSnapshotStore(store, tickets)

    locate_calls = 0
    original_locate = store._locate_ticket_source

    def counted_locate(ticket_id: str):
        nonlocal locate_calls
        locate_calls += 1
        return original_locate(ticket_id)

    store._locate_ticket_source = counted_locate
    guard.check_all()
    assert locate_calls == 0

    store.update_ticket("PLF-002", description="concurrent external edit")
    with pytest.raises(ValueError, match="sync_outbound_snapshot_changed"):
        guard.check_all()

    guard = sync_core._OutboundSnapshotStore(store, sync_core._load_tickets_for_sync(
        store, str(store.project_dir), "github"
    )[0])
    store.move_ticket("PLF-003", "current")
    with pytest.raises(ValueError, match="sync_outbound_snapshot_changed"):
        guard.check_all()
