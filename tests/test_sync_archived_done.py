"""Exercise outbound GitHub sync after the completed ticket leaves current."""

from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from planfile import Planfile
from planfile.cli.groups.sync import core
from planfile.sync.github import GitHubBackend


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


def sync(project, *, dry_run=False):
    core.sync_integration(
        "github",
        str(project.store.project_dir),
        direction="to",
        dry_run=dry_run,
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


def test_preview_does_not_change_the_mapped_issue(project, github):
    repo, issue = github
    finish_and_archive(project, mapped=True)
    sync(project, dry_run=True)
    assert issue.state == "open"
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
