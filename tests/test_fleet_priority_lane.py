"""Tests for the priority fleet sync lane."""

from pathlib import Path
from unittest.mock import patch

import pytest
import typer

from planfile.cli.groups.sync import register_sync_commands
from planfile.cli.groups.sync.fleet import (
    PRIORITY_LANE_ACTIVE,
    PRIORITY_LANE_NONE,
    PRIORITY_LANE_URGENT,
    _priority_lane_rank,
    sync_fleet,
)


@pytest.fixture()
def sync_cli():
    app = typer.Typer()
    register_sync_commands(app)
    return app


def _repo(tmp_path, name, tickets=None, archived=False, synced_at=None):
    """Create one fleet repository with an optional local sprint store."""
    repo = tmp_path / "org" / name
    planfile = repo / ".planfile"
    planfile.mkdir(parents=True)
    (planfile / "github.planfile.yaml").write_text(
        f"integrations:\n  github:\n    repo: org/{name}\n", encoding="utf-8"
    )
    if tickets is not None:
        sprints = planfile / "sprints"
        sprints.mkdir()
        sprint_id = "history-2026-01-01" if archived else "current"
        body = "\n".join(
            f"    {tid}:\n      id: {tid}\n      status: {status}\n      priority: {priority}"
            for tid, status, priority in tickets
        )
        (sprints / f"{sprint_id}.yaml").write_text(
            f"sprint:\n  id: {sprint_id}\n  tickets:\n{body}\n", encoding="utf-8"
        )
    if synced_at is not None:
        (planfile / "sync").mkdir()
        (planfile / "sync/github.state.yaml").write_text(
            f"synced_at: '{synced_at}'\n", encoding="utf-8"
        )
    return repo


def test_priority_lane_rank_detects_active_and_priority_work(tmp_path):
    urgent = _repo(tmp_path, "urgent", tickets=[("PLF-1", "open", "high")])
    active = _repo(tmp_path, "active", tickets=[("PLF-2", "in_progress", "normal")])
    idle = _repo(tmp_path, "idle", tickets=[("PLF-3", "done", "high")])
    archived = _repo(
        tmp_path, "archived", tickets=[("PLF-4", "open", "critical")], archived=True
    )

    assert _priority_lane_rank(urgent) == PRIORITY_LANE_URGENT
    assert _priority_lane_rank(active) == PRIORITY_LANE_ACTIVE
    assert _priority_lane_rank(idle) == PRIORITY_LANE_NONE
    assert _priority_lane_rank(archived) == PRIORITY_LANE_NONE
    assert _priority_lane_rank(tmp_path / "org" / "missing") == PRIORITY_LANE_NONE


def test_sync_fleet_syncs_the_priority_lane_before_the_stalest_rotation(tmp_path):
    _repo(tmp_path, "busy", tickets=[("PLF-1", "open", "critical")], synced_at="2026-12-01T00:00:00Z")
    _repo(tmp_path, "idle")

    called = []
    with patch(
        "planfile.cli.groups.sync.fleet.sync_integration",
        side_effect=lambda backend, directory, **kwargs: called.append(Path(directory).name),
    ):
        stats = sync_fleet(tmp_path, max_depth=2, max_projects=1, dry_run=True)

    assert called == ["busy"]
    assert stats["priority_repositories"] == 1


def test_sync_fleet_without_the_priority_lane_keeps_the_oldest_rotation(tmp_path):
    _repo(tmp_path, "busy", tickets=[("PLF-1", "open", "critical")], synced_at="2026-12-01T00:00:00Z")
    _repo(tmp_path, "idle")

    called = []
    with patch(
        "planfile.cli.groups.sync.fleet.sync_integration",
        side_effect=lambda backend, directory, **kwargs: called.append(Path(directory).name),
    ):
        stats = sync_fleet(
            tmp_path, max_depth=2, max_projects=1, dry_run=True, priority_lane=False
        )

    assert called == ["idle"]
    assert stats["priority_repositories"] == 0


def test_sync_fleet_priority_lane_ignores_archived_sprints(tmp_path):
    # The archived repository synced recently, so only a lane entry could move it first.
    _repo(
        tmp_path,
        "archived",
        tickets=[("PLF-1", "open", "critical")],
        archived=True,
        synced_at="2026-12-01T00:00:00Z",
    )
    _repo(tmp_path, "idle")

    called = []
    with patch(
        "planfile.cli.groups.sync.fleet.sync_integration",
        side_effect=lambda backend, directory, **kwargs: called.append(Path(directory).name),
    ):
        stats = sync_fleet(tmp_path, max_depth=2, max_projects=1, dry_run=True)

    assert called == ["idle"]
    assert stats["priority_repositories"] == 0


def test_sync_fleet_cli_accepts_the_priority_lane_switch(sync_cli, tmp_path):
    from typer.testing import CliRunner

    _repo(tmp_path, "busy", tickets=[("PLF-1", "open", "critical")])

    with patch("planfile.cli.groups.sync.fleet.sync_integration"):
        enabled = CliRunner().invoke(sync_cli, ["sync", "fleet", str(tmp_path), "--dry-run"])
        disabled = CliRunner().invoke(
            sync_cli, ["sync", "fleet", str(tmp_path), "--dry-run", "--no-priority-lane"]
        )

    assert enabled.exit_code == 0, enabled.output
    assert disabled.exit_code == 0, disabled.output
    assert "Priority lane: 1 repositories with active work" in enabled.output
    assert "Priority lane: 0 repositories with active work" in disabled.output
