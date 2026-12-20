"""Regression tests for fleet procache reuse, write coalescing, and request pacing."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import typer
from github import GithubException
from procache import ProviderCooldownError

from planfile.cli.groups.sync import core
from planfile.cli.groups.sync.fleet import _is_transient_fleet_network_error, sync_fleet
from planfile.core.store import PlanfileStore, Ticket
from planfile.sync.base import TicketState
from planfile.sync.github import GitHubBackend


class _TrackingIssue:
    def __init__(self, *, number=42, body="", state="open", labels=None, assignee=None, raw_data=None):
        self.number = number
        self.title = "Issue title"
        self.body = body
        self.state = state
        self.html_url = f"https://github.com/owner/repo/issues/{number}"
        self.labels = [SimpleNamespace(name=lbl) for lbl in (labels or [])]
        self.assignee = SimpleNamespace(login=assignee) if assignee else None
        self.updated_at = None
        self._rawData = raw_data if raw_data is not None else {"number": number, "state": state}
        self.edits: list[dict] = []
        self.label_sets: list[tuple[str, ...]] = []

    @property
    def pull_request(self):
        raise AssertionError("Lazy pull_request hydration must not be triggered when _rawData is present")

    def edit(self, **fields):
        self.edits.append(fields)
        if "body" in fields:
            self.body = fields["body"]
        if "state" in fields:
            self.state = fields["state"]
        if "assignee" in fields:
            self.assignee = SimpleNamespace(login=fields["assignee"])

    def set_labels(self, *labels):
        self.label_sets.append(labels)
        self.labels = [SimpleNamespace(name=lbl) for lbl in labels]


def _make_github_backend(issue: _TrackingIssue) -> tuple[GitHubBackend, list[str], list[str]]:
    b = GitHubBackend.__new__(GitHubBackend)
    b.config = {"repo": "owner/repo"}
    cleared: list[str] = []
    throttled: list[str] = []
    b._provider_read_cache = SimpleNamespace(clear=lambda: cleared.append("provider"))
    b._read_cache = SimpleNamespace(clear=lambda: cleared.append("metadata"))
    b._throttle_mutation = lambda: throttled.append("throttle")
    b._ensure_labels_exist = lambda labels: None
    b.repo = SimpleNamespace(full_name="owner/repo", get_issue=lambda num: issue)
    return b, cleared, throttled


def test_update_ticket_skips_noop_writes_and_preserves_procache():
    body = f"{GitHubBackend.DESCRIPTION_START}\nunchanged body\n{GitHubBackend.DESCRIPTION_END}"
    issue = _TrackingIssue(
        body=body,
        state="open",
        labels=["bug", "priority-high", "planfile", "managed"],
        assignee="alice",
    )
    b, cleared, throttled = _make_github_backend(issue)

    b._update_ticket(
        "42",
        body="unchanged body",
        status="open",
        labels=["bug"],
        priority="high",
        assignee="alice",
    )

    assert issue.edits == []
    assert issue.label_sets == []
    assert throttled == []
    assert cleared == []


def test_update_ticket_coalesces_body_state_and_assignee_into_one_edit():
    issue = _TrackingIssue(
        body="old body",
        state="open",
        labels=["planfile", "managed"],
        assignee="alice",
    )
    b, cleared, throttled = _make_github_backend(issue)

    b._update_ticket(
        "42",
        body="new body",
        status="done",
        labels=[],
        priority=None,
        assignee="bob",
    )

    assert len(issue.edits) == 1
    assert issue.edits[0]["state"] == "closed"
    assert issue.edits[0]["assignee"] == "bob"
    assert "new body" in issue.edits[0]["body"]
    assert issue.label_sets == []
    assert len(throttled) == 1
    assert cleared == ["metadata", "provider"]


def test_get_ticket_avoids_pull_request_hydration_and_retries_transient_502(monkeypatch):
    issue = _TrackingIssue(number=42, body="hello", state="open")
    calls = {"count": 0}
    sleeps: list[float] = []
    monkeypatch.setattr("planfile.sync.github.time.sleep", lambda s: sleeps.append(s))

    def flaky_get_issue(num):
        calls["count"] += 1
        if calls["count"] == 1:
            raise GithubException(502, {"message": "Server Error"}, {})
        return issue

    b, _, _ = _make_github_backend(issue)
    b.repo = SimpleNamespace(full_name="owner/repo", get_issue=flaky_get_issue)

    state = b._get_ticket("42")
    assert state.id == "42"
    assert calls["count"] == 2
    assert sleeps == [0.5]


def test_bidirectional_sync_reuses_inbound_observation_for_unchanged_github_tickets(tmp_path):
    store = PlanfileStore(tmp_path)
    store.init()
    for idx in range(1, 4):
        store.create_ticket(
            Ticket(
                id=f"PLF-{idx:03d}",
                name=f"Ticket {idx}",
                description=f"body {idx}",
                status="open",
                priority="medium",
                labels=["sync"],
                sprint="backlog",
                integration=["github"],
                sync={
                    "github": {
                        "id": str(100 + idx),
                        "url": f"https://github.com/fixture/repo/issues/{100 + idx}",
                        "key": f"fixture/repo#{100 + idx}",
                        "repository": "fixture/repo",
                    }
                },
            )
        )

    class ObservedGitHubBackend:
        config = {"repo": "fixture/repo"}
        preserves_remote_titles = True
        _managed_description_projection = True
        project_remote_status = staticmethod(GitHubBackend.project_remote_status)
        _canonical_labels = staticmethod(GitHubBackend._canonical_labels)

        def __init__(self):
            self.remote = {
                str(100 + idx): TicketState(
                    id=str(100 + idx),
                    key=f"fixture/repo#{100 + idx}",
                    name=f"Ticket {idx}",
                    description=store.get_ticket(f"PLF-{idx:03d}").description,
                    status="open",
                    url=f"https://github.com/fixture/repo/issues/{100 + idx}",
                    labels=["sync", "priority-normal", "planfile", "managed"],
                    metadata={},
                )
                for idx in range(1, 4)
            }
            self.get_calls: list[str] = []
            self.update_calls: list[str] = []

        def list_tickets(self, **kwargs):
            return [deepcopy(item) for item in self.remote.values()]

        def get_ticket(self, remote_id: str):
            self.get_calls.append(str(remote_id))
            return deepcopy(self.remote[str(remote_id)])

        def update_ticket(self, remote_id: str, **changes):
            self.update_calls.append(str(remote_id))
            self.remote[str(remote_id)].description = changes.get("body", "")

    backend = ObservedGitHubBackend()
    tickets, _, source, data = core._load_tickets_for_sync(store, str(tmp_path), "github")
    core._execute_sync_with_progress(backend, tickets, False, store, "github", source, data, "both")

    assert backend.update_calls == []
    assert backend.get_calls == []


def test_sync_fleet_paces_between_repos_and_stops_on_procache_cooldown(tmp_path, monkeypatch):
    for name in ("repo1", "repo2", "repo3"):
        pf = tmp_path / "org" / name / ".planfile"
        pf.mkdir(parents=True)
        (pf / "github.planfile.yaml").write_text(f"integrations:\n  github:\n    repo: org/{name}\n")

    sleeps: list[float] = []
    monkeypatch.setattr("planfile.cli.groups.sync.fleet.time.sleep", lambda s: sleeps.append(s))

    called: list[str] = []

    def fake_sync(integration, directory, **kwargs):
        called.append(directory.split("/")[-1])
        if directory.endswith("repo2"):
            raise typer.Exit(1) from ProviderCooldownError("planfile-github:org/repo2", 42.0)

    with patch("planfile.cli.groups.sync.fleet.sync_integration", side_effect=fake_sync):
        stats = sync_fleet(tmp_path, max_depth=2, dry_run=False, repo_delay_seconds=0.75)

    assert called == ["repo1", "repo2"]
    assert sleeps == [0.75]
    assert stats["synced"] == 1
    assert stats["failed"] == 1
    assert stats["rate_limited"] is True
    assert stats["skipped_due_to_cooldown"] == 1


def test_transient_fleet_network_error_recognizes_gateway_502():
    err = RuntimeError("sync_readback_failed")
    err.__cause__ = GithubException(502, {"message": "Server Error"}, {})
    assert _is_transient_fleet_network_error(err)
