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


def test_outbound_reuse_loads_receipts_once_and_skips_noop_disk_writes(tmp_path, monkeypatch):
    from planfile.sync import outbound as outbound_mod
    from planfile.sync import receipts as receipts_mod
    from planfile.sync.state import SyncState

    store = PlanfileStore(tmp_path)
    store.init()
    for idx in range(1, 5):
        store.create_ticket(
            Ticket(
                id=f"PLF-{idx:03d}",
                name=f"Ticket {idx}",
                description=f"body {idx}",
                status="open",
                priority="normal",
                labels=["sync"],
                sprint="backlog",
                integration=["github"],
                sync={
                    "github": {
                        "id": str(200 + idx),
                        "url": f"https://github.com/fixture/repo/issues/{200 + idx}",
                        "key": f"fixture/repo#{200 + idx}",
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
                str(200 + idx): TicketState(
                    id=str(200 + idx),
                    key=f"fixture/repo#{200 + idx}",
                    name=f"Ticket {idx}",
                    description=store.get_ticket(f"PLF-{idx:03d}").description,
                    status="open",
                    url=f"https://github.com/fixture/repo/issues/{200 + idx}",
                    labels=["sync", "priority-normal", "planfile", "managed"],
                    metadata={},
                )
                for idx in range(1, 5)
            }

        def list_tickets(self, **kwargs):
            return [deepcopy(item) for item in self.remote.values()]

        def get_ticket(self, remote_id: str):
            raise AssertionError("get_ticket must not be called for observed unchanged tickets")

        def update_ticket(self, remote_id: str, **changes):
            raise AssertionError("update_ticket must not be called for observed unchanged tickets")

    backend = ObservedGitHubBackend()
    SyncState.from_backend(store.base_dir, "github", backend).save_sync(
        {f"PLF-{idx:03d}": str(200 + idx) for idx in range(1, 5)}
    )
    tickets, _, source, data = core._load_tickets_for_sync(store, str(tmp_path), "github")

    # First pass seeds the durable receipts.
    core._execute_sync_with_progress(backend, tickets, False, store, "github", source, data, "both")

    # Second pass: all 4 tickets have matching receipts, mappings, and sync refs.
    # It must read receipts once and perform zero redundant save_sync / save_sprint / record_receipt writes.
    receipt_index_calls = 0
    record_calls = 0
    save_sync_calls = 0
    save_results_calls = 0

    orig_index = outbound_mod.successful_receipts_index
    orig_record = outbound_mod.record_receipt
    orig_save_results = outbound_mod._save_sync_results
    orig_save_sync = SyncState.save_sync

    def spy_index(*args, **kwargs):
        nonlocal receipt_index_calls
        receipt_index_calls += 1
        return orig_index(*args, **kwargs)

    def spy_record(*args, **kwargs):
        nonlocal record_calls
        record_calls += 1
        return orig_record(*args, **kwargs)

    def spy_save_results(*args, **kwargs):
        nonlocal save_results_calls
        save_results_calls += 1
        return orig_save_results(*args, **kwargs)

    def spy_save_sync(self, ticket_map, **kwargs):
        nonlocal save_sync_calls
        if ticket_map:
            save_sync_calls += 1
        return orig_save_sync(self, ticket_map, **kwargs)

    monkeypatch.setattr(outbound_mod, "successful_receipts_index", spy_index)
    monkeypatch.setattr(outbound_mod, "record_receipt", spy_record)
    monkeypatch.setattr(outbound_mod, "_save_sync_results", spy_save_results)
    monkeypatch.setattr(SyncState, "save_sync", spy_save_sync)

    tickets2, _, source2, data2 = core._load_tickets_for_sync(store, str(tmp_path), "github")
    core._execute_sync_with_progress(backend, tickets2, False, store, "github", source2, data2, "both")

    assert receipt_index_calls == 1
    assert record_calls == 0
    assert save_sync_calls == 0
    assert save_results_calls == 0


def test_list_tickets_populates_marker_index_for_zero_extra_get_issues_calls(tmp_path):
    marker = "<!-- planfile:deduplication-key=owner/repo:PLF-99 -->"
    issue = _TrackingIssue(number=99, body=f"{marker}\nhello", state="open")
    get_issues_calls = 0

    def fake_get_issues(**kwargs):
        nonlocal get_issues_calls
        get_issues_calls += 1
        return [issue]

    b, _, _ = _make_github_backend(issue)
    b._read_cache = None
    b.config = {"repo": "owner/repo", "cache_enabled": False, "cache_dir": str(tmp_path)}
    b.repo = SimpleNamespace(full_name="owner/repo", get_issues=fake_get_issues)

    listed = b._list_tickets()
    assert len(listed) == 1
    assert get_issues_calls == 1

    # Marker lookups for both existing and absent markers must reuse the index with 0 extra API calls.
    found = b._find_issue_by_markers([marker])
    missing = b._find_issue_by_markers(["<!-- planfile:deduplication-key=owner/repo:PLF-100 -->"])
    assert found is issue
    assert missing is None
    assert get_issues_calls == 1


def test_freeze_observed_updated_at_hoists_history_and_sprint_lookups():
    from planfile.sync.operations import _freeze_observed_updated_at

    history_calls = 0
    sprint_calls = 0

    class CountingStore:
        def _history_locations(self):
            nonlocal history_calls
            history_calls += 1
            return {"PLF-2": "history-2026-10-01"}

        def _all_sprint_ids(self):
            nonlocal sprint_calls
            sprint_calls += 1
            return ["current", "backlog", "history-2026-10-01"]

    sections = {
        "current": {"tickets": {"PLF-1": {"id": "PLF-1", "updated_at": "2026-12-01T00:00:00Z"}}},
        "backlog": {
            "tickets": {
                "PLF-2": {"id": "PLF-2", "updated_at": "2026-11-01T00:00:00Z"},
                "PLF-3": {"id": "PLF-3", "updated_at": "2026-11-02T00:00:00Z"},
            }
        },
        "history-2026-10-01": {
            "tickets": {"PLF-2": {"id": "PLF-2", "updated_at": "2026-12-10T00:00:00Z"}}
        },
    }

    observed = _freeze_observed_updated_at(sections, CountingStore())
    assert observed == {
        "PLF-1": "2026-12-01T00:00:00Z",
        "PLF-2": "2026-12-10T00:00:00Z",
        "PLF-3": "2026-11-02T00:00:00Z",
    }
    assert history_calls == 1
    assert sprint_calls == 1


def test_sync_fleet_rotates_recently_failed_repo_behind_unsynced_peers(tmp_path, monkeypatch):
    monkeypatch.setenv("PLANFILE_FLEET_BACKOFF_PATH", str(tmp_path / "fleet-backoff.sqlite3"))
    for name in ("a-broken", "b-healthy"):
        pf = tmp_path / "org" / name / ".planfile"
        pf.mkdir(parents=True)
        (pf / "github.planfile.yaml").write_text(f"integrations:\n  github:\n    repo: org/{name}\n")

    seen: list[str] = []

    def fake_sync(integration, directory, **kwargs):
        name = directory.split("/")[-1]
        seen.append(name)
        if name == "a-broken":
            raise typer.Exit(1)

    with patch("planfile.cli.groups.sync.fleet.sync_integration", side_effect=fake_sync):
        # First batch (max_projects=1) picks a-broken and records failure backoff.
        first = sync_fleet(tmp_path, max_depth=2, max_projects=1, dry_run=False, repo_delay_seconds=0.0)
        # Second batch (max_projects=1) rotates a-broken behind unsynced b-healthy.
        second = sync_fleet(tmp_path, max_depth=2, max_projects=1, dry_run=False, repo_delay_seconds=0.0)

    assert first["failed"] == 1
    assert second["synced"] == 1
    assert seen == ["a-broken", "b-healthy"]


def test_load_tickets_for_sync_prefers_history_locator_over_older_duplicate_sprint(tmp_path):
    from planfile.cli.groups.sync import core

    store = PlanfileStore(tmp_path)
    store.init()
    older = {
        "id": "PLF-143",
        "name": "Stale duplicate",
        "status": "done",
        "priority": "normal",
        "sprint": "history-2026-09-28",
        "integration": ["github"],
    }
    newer = {
        "id": "PLF-143",
        "name": "Canonical duplicate",
        "status": "done",
        "priority": "normal",
        "sprint": "history-2026-10-18",
        "integration": ["github"],
    }
    store.save_sprint("history-2026-09-28", {"tickets": {"PLF-143": older}})
    store.save_sprint("history-2026-10-18", {"tickets": {"PLF-143": newer}})
    store._record_history_locations_unlocked({"PLF-143": "history-2026-10-18"})

    tickets, _, _, _ = core._load_tickets_for_sync(store, str(tmp_path), "github")
    by_id = dict(tickets)
    assert by_id["PLF-143"]["name"] == "Canonical duplicate"
    assert by_id["PLF-143"]["sprint"] == "history-2026-10-18"

    snapshot_store = core._OutboundSnapshotStore(store, tickets)
    assert snapshot_store.snapshots["PLF-143"][0] == "history-2026-10-18"


def test_outbound_snapshot_store_batch_locates_sprints_once_for_init_and_check_all(tmp_path):
    from planfile.cli.groups.sync import core

    store = PlanfileStore(tmp_path)
    store.init()
    for idx in range(1, 6):
        store.save_sprint(
            f"history-2026-10-0{idx}",
            {
                "tickets": {
                    f"PLF-{idx:03d}": {
                        "id": f"PLF-{idx:03d}",
                        "name": f"Ticket {idx}",
                        "status": "done",
                        "priority": "normal",
                        "sprint": f"history-2026-10-0{idx}",
                        "integration": ["github"],
                    }
                }
            },
        )
    tickets, _, _, _ = core._load_tickets_for_sync(store, str(tmp_path), "github")

    history_calls = 0
    sprint_id_calls = 0
    orig_history = store._history_locations
    orig_sprints = store._all_sprint_ids

    class CountingStore:
        def __getattr__(self, name):
            return getattr(store, name)

        def _history_locations(self):
            nonlocal history_calls
            history_calls += 1
            return orig_history()

        def _all_sprint_ids(self):
            nonlocal sprint_id_calls
            sprint_id_calls += 1
            return orig_sprints()

        def _locate_ticket_source(self, key):
            raise AssertionError("_locate_ticket_source must not be called per ticket")

    counting = CountingStore()
    snap = core._OutboundSnapshotStore(counting, tickets)
    snap.check_all()

    assert len(snap.snapshots) == 5
    assert history_calls == 2
    assert sprint_id_calls == 2


def test_local_planning_store_skips_noop_inbound_description_writes(tmp_path):
    from planfile.cli.groups.sync import core
    from planfile.sync.operations import _apply_inbound_update

    store = PlanfileStore(tmp_path)
    store.init()
    created = store.create_ticket(
        Ticket(
            id="GITHUB-136",
            name="Test ticket",
            description="Local planning text\nline 2",
            status="done",
            priority="normal",
            labels=["sync"],
            sprint="backlog",
            integration=["github"],
            metadata={"state_reason": "completed"},
            sync={"github": {"id": "136", "url": "https://github.com/org/repo/issues/136", "key": "org/repo#136"}},
        )
    )
    local_dict = store.load_sprint("backlog")["tickets"]["GITHUB-136"]
    update_calls: list[dict] = []
    orig_update = store.update_ticket

    def spy_update(ticket_id, **kwargs):
        update_calls.append({"ticket_id": ticket_id, **kwargs})
        return orig_update(ticket_id, **kwargs)

    store.update_ticket = spy_update
    wrapped = core._LocalPlanningStore(store)
    update_fields = {
        "id": "GITHUB-136",
        "name": local_dict["name"],
        "description": "Local planning text\r\nline 2\r\n<!-- remote footer -->",
        "status": local_dict["status"],
        "assignee": local_dict.get("assignee"),
        "labels": list(local_dict["labels"]),
        "integration": list(local_dict["integration"]),
        "metadata": dict(local_dict.get("metadata") or {}),
        "sync": deepcopy(local_dict["sync"]),
    }
    changed = _apply_inbound_update(
        "backlog",
        {"id": "136"},
        "github",
        {"GITHUB-136": created.updated_at},
        "GITHUB-136",
        wrapped,
        local_dict,
        update_fields,
    )
    assert changed is False
    assert update_calls == []

    # Real label change still writes while preserving local description.
    update_fields_with_label = dict(update_fields, labels=["sync", "triaged"])
    changed2 = _apply_inbound_update(
        "backlog",
        {"id": "136"},
        "github",
        {"GITHUB-136": created.updated_at},
        "GITHUB-136",
        wrapped,
        local_dict,
        update_fields_with_label,
    )
    assert changed2 is True
    assert len(update_calls) == 1
    assert store.get_ticket("GITHUB-136").description == local_dict["description"]
    assert store.get_ticket("GITHUB-136").labels == ["sync", "triaged"]


def test_apply_inbound_update_refreshes_snapshot_from_persisted_yaml_for_consecutive_updates(tmp_path):
    from planfile.cli.groups.sync import core
    from planfile.sync.operations import _apply_inbound_update

    store = PlanfileStore(tmp_path)
    store.init()
    created = store.create_ticket(
        Ticket(
            id="PLF-29388",
            name="Repeated inbound update target",
            description="Local body",
            status="open",
            priority="normal",
            labels=["sync"],
            sprint="backlog",
            integration=["github"],
            sync={"github": {"id": "512", "url": "https://github.com/org/repo/issues/512", "key": "org/repo#512"}},
        )
    )
    local_dict = store.load_sprint("backlog")["tickets"]["PLF-29388"]
    wrapped = core._LocalPlanningStore(store)
    observed = {"PLF-29388": created.updated_at}

    first_fields = {
        "id": "PLF-29388",
        "name": local_dict["name"],
        "description": "Remote body 1",
        "status": "open",
        "assignee": None,
        "labels": ["sync", "step-1"],
        "integration": ["github"],
        "metadata": {},
        "sync": deepcopy(local_dict["sync"]),
    }
    assert _apply_inbound_update(
        "backlog", {"id": "512"}, "github", observed, "PLF-29388", wrapped, local_dict, first_fields
    ) is True

    # A second inbound update in the same pass must see the exact persisted YAML
    # snapshot instead of Pydantic model_dump defaults that trigger stale_ticket_snapshot.
    second_fields = dict(first_fields, labels=["sync", "step-1", "step-2"])
    assert _apply_inbound_update(
        "backlog", {"id": "509"}, "github", observed, "PLF-29388", wrapped, local_dict, second_fields
    ) is True
    assert store.get_ticket("PLF-29388").labels == ["sync", "step-1", "step-2"]








