"""Exercise outbound GitHub sync after the completed ticket leaves current."""

from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from planfile import Planfile
from planfile.cli.groups.sync import core
from planfile.sync.github import GitHubBackend
from planfile.sync.outbound import sync_to_external
from planfile.sync.state import SyncState


@pytest.fixture(params=["yaml", "sharded"])
def project(tmp_path, request):
    pf = Planfile(str(tmp_path))
    if request.param == "sharded":
        pf.store.migrate_to_sharded_yaml()
    return pf


@pytest.fixture
def github(monkeypatch):
    # Keep GitHub's status projection, issue update and readback in the test.
    issue = SimpleNamespace(
        number=42,
        html_url="https://github.com/fixture/repo/issues/42",
        title="Review invoice",
        body="",
        state="open",
        labels=[],
    )
    issue.edit = Mock(side_effect=vars(issue).update)
    issue.set_labels = Mock()
    backend = GitHubBackend.__new__(GitHubBackend)
    backend.config = {"repo": "fixture/repo"}
    backend.repo = SimpleNamespace(
        full_name="fixture/repo",
        get_issue=Mock(return_value=issue),
        create_issue=Mock(side_effect=AssertionError("unexpected issue creation")),
    )
    backend.preflight = Mock()
    backend._prepare_labels = Mock(return_value=[])
    backend._throttle_mutation = Mock()
    monkeypatch.setattr(core, "_initialize_backend", lambda *args: backend)
    return backend.repo, issue


def finish_and_archive(project, *, mapped):
    link = {"github": {"repository": "fixture/repo", "id": "42"}} if mapped else {}
    ticket = project.create_ticket(
        "Review invoice",
        sprint="current",
        integration=["github"],
        sync=link,
    )
    assert ticket.sprint == "current"
    assert project.complete_ticket(ticket.id).status.value == "done"
    history = "history-2026-12-30"
    assert project.store.move_ticket(ticket.id, history)
    assert not project.store.list_tickets(sprint="current")
    (archived,) = project.store.list_tickets(sprint=history)
    assert archived.id == ticket.id and archived.status.value == "done"
    return ticket.id


def sync(project, *, dry_run=False, ticket_ids=None):
    core.sync_integration(
        "github",
        str(project.store.project_dir),
        direction="to",
        dry_run=dry_run,
        ticket_ids=ticket_ids,
        repo="fixture/repo",
    )


def test_completed_history_ticket_closes_only_its_mapped_issue(project, github):
    repo, issue = github
    finish_and_archive(project, mapped=True)
    sync(project)
    assert issue.state == "closed"
    issue.edit.assert_called_once()
    assert issue.edit.call_args.kwargs["state"] == "closed"
    assert repo.get_issue.call_args_list and all(
        request == call(42) for request in repo.get_issue.call_args_list
    )
    repo.create_issue.assert_not_called()


@pytest.mark.parametrize("selected", [False, True])
def test_preview_names_the_close_without_contacting_github(project, github, capsys, selected):
    repo, issue = github
    ticket_id = finish_and_archive(project, mapped=True)
    sync(project, dry_run=True, ticket_ids=[ticket_id] if selected else None)
    output = capsys.readouterr().out
    assert f"Would close GitHub issue #42 for {ticket_id}" in output
    assert "Skipped unmapped" not in output
    assert issue.state == "open"
    repo.get_issue.assert_not_called()
    issue.edit.assert_not_called()
    issue.set_labels.assert_not_called()
    repo.create_issue.assert_not_called()


@pytest.mark.parametrize("dry_run", [True, False])
def test_unmapped_history_ticket_does_not_create_an_issue(project, github, dry_run):
    repo, issue = github
    finish_and_archive(project, mapped=False)
    sync(project, dry_run=dry_run)
    repo.get_issue.assert_not_called()
    repo.create_issue.assert_not_called()
    issue.edit.assert_not_called()
    issue.set_labels.assert_not_called()


def test_history_preview_reuses_the_local_map_for_the_batch(tmp_path, capsys, monkeypatch):
    store = Planfile(str(tmp_path)).store
    state = SyncState(store.base_dir, "github", "fixture/repo")
    link = {f"PLF-{i:03d}": str(i + 1000) for i in range(1, 65)}
    state.save_sync(link)
    before = state.state_file.read_bytes()
    reads = []
    read = SyncState._read_unlocked

    def counted(self):
        reads.append(self.state_file)
        return read(self)

    monkeypatch.setattr(SyncState, "_read_unlocked", counted)
    backend = Mock(config={"repo": "fixture/repo"})
    batch = [(key, {"status": "done"}) for key in link]
    result = sync_to_external(
        backend,
        batch,
        True,
        store,
        "github",
        skip_inactive_unmapped=True,
        ticket_sprints=dict.fromkeys(link, "history-2026-12-30"),
    )
    output = capsys.readouterr().out
    assert result.planned == tuple(link) and not result.skipped
    for key, issue in link.items():
        assert f"Would close GitHub issue #{issue} for {key}" in output
    assert len(reads) <= 2  # Bind once, then take one snapshot regardless of batch size.
    assert state.state_file.read_bytes() == before
    assert not backend.method_calls


def test_preview_only_names_unambiguous_archived_github_closes(tmp_path, capsys):
    store = Planfile(str(tmp_path)).store
    SyncState(store.base_dir, "github", "fixture/repo").save_sync({"PLF-006": "63"})
    backend = Mock(config={"repo": "fixture/repo"})
    archive = {"sprint": "archive-old", "status": "done"}
    linked = {**archive, "sync": {"github": {"id": "42"}}}
    result = sync_to_external(
        backend,
        [
            ("PLF-001", dict(archive, backend="github", external_id="41")),
            ("PLF-002", dict(linked, status="open")),
            ("PLF-003", dict(archive, backend="jira", external_id="45")),
            ("PLF-004", dict(archive, sync={"github": {"repository": "other/repo", "id": "44"}})),
            ("PLF-005", dict(archive, sync={"github": {"id": "bad-id"}})),
            ("PLF-006", linked),
            ("PLF-007", dict(linked, sprint="current")),
        ],
        True,
        store,
        "github",
        skip_inactive_unmapped=True,
    )
    output = capsys.readouterr().out
    assert output.count("Would close") == 1
    assert "Would close GitHub issue #41 for PLF-001" in output
    assert "Skipped unmapped inactive ticket: PLF-003" in output
    assert "bad-id" not in output
    assert result.planned == ("PLF-001", "PLF-002", "PLF-007")
    assert result.skipped == ("PLF-003", "PLF-004", "PLF-005", "PLF-006")
    assert not backend.method_calls


@pytest.mark.parametrize(
    ("link", "legacy", "should_close"),
    [
        ({"key": "fixture/repo#43"}, {}, False),
        ({"url": "https://github.com/fixture/repo/issues/43"}, {}, False),
        ({"url": "https://github.com/fixture/repo/pull/42"}, {}, False),
        ({}, {"backend": "github", "external_id": "43"}, False),
        ({"key": "fixture/repo#42", "url": "https://github.com/fixture/repo/issues/42"}, {}, True),
        ({}, {"backend": "gitlab", "external_id": "43"}, True),
    ],
)
def test_preview_checks_the_issue_identity(tmp_path, capsys, link, legacy, should_close):
    store = Planfile(str(tmp_path)).store
    backend = Mock(config={"repo": "fixture/repo"})
    ticket = {
        "sprint": "history-old",
        "status": "canceled",
        "sync": {"github": {"id": 42, **link}},
        **legacy,
    }
    result = sync_to_external(backend, [("PLF-001", ticket)], True, store, "github")
    output = capsys.readouterr().out
    assert ("Would close GitHub issue #42 for PLF-001" in output) is should_close
    assert bool(result.planned) is should_close
    assert bool(result.skipped) is not should_close
    assert not backend.method_calls


def test_preview_preserves_the_unlinked_report_exception(tmp_path, capsys):
    store = Planfile(str(tmp_path)).store
    backend = Mock(config={"repo": "fixture/repo"})
    report = {"name": "Repair VALLM validation findings", "sprint": "history-old", "status": "done"}
    linked = dict(report, sync={"github": {"id": "42"}})
    result = sync_to_external(
        backend,
        [("PLF-001", linked), ("PLF-002", report)],
        True,
        store,
        "github",
        skip_inactive_unmapped=True,
    )
    output = capsys.readouterr().out
    assert "Would close GitHub issue #42 for PLF-001" in output
    assert "Would create/update: PLF-002" in output
    assert result.planned == ("PLF-001", "PLF-002") and not result.skipped
    assert not backend.method_calls


@pytest.mark.parametrize(
    ("link", "expected"),
    [
        ({"id": None}, True),
        ({"id": "invalid", "url": "https://github.com/fixture/repo/issues/42"}, False),
        ("bad-binding", False),
    ],
)
def test_preview_checks_the_saved_id_against_the_local_link(tmp_path, capsys, link, expected):
    store = Planfile(str(tmp_path)).store
    SyncState(store.base_dir, "github", "fixture/repo").save_sync({"PLF-001": "42"})
    backend = Mock(config={"repo": "fixture/repo"})
    ticket = {"sprint": "history-old", "status": "done", "sync": {"github": link}}
    result = sync_to_external(backend, [("PLF-001", ticket)], True, store, "github")
    assert ("Would close GitHub issue #42" in capsys.readouterr().out) is expected
    assert bool(result.planned) is expected
    assert bool(result.skipped) is not expected
    assert not backend.method_calls


def test_preview_cannot_infer_a_close_from_invalid_sync_state(tmp_path, monkeypatch, capsys):
    store = Planfile(str(tmp_path)).store
    monkeypatch.setattr(SyncState, "get_last_sync", lambda self: {"ticket_map": "invalid"})
    backend = Mock(config={"repo": "fixture/repo"})
    ticket = {"sprint": "history-old", "status": "done", "sync": {"github": {"id": "42"}}}
    result = sync_to_external(backend, [("PLF-001", ticket)], True, store, "github")
    assert "Would close" not in capsys.readouterr().out
    assert result.skipped == ("PLF-001",) and not result.planned
    assert not backend.method_calls
