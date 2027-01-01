"""The merge time of the awaited pull request comes from GitHub and is never estimated."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import requests
from test_relative_due import pf, ticket, urt  # noqa: F401
from typer.testing import CliRunner

from planfile import relative_due_github
from planfile.cli.commands import app
from planfile.relative_due import RelativeDueError, evaluate, set_rule
from planfile.relative_due_github import confirm_merge

URL = "https://github.com/example/project/pull/7"
MERGED = {"html_url": URL, "state": "closed", "merged_at": "2026-01-01T10:00:00Z"}


@pytest.fixture
def github(monkeypatch):
    calls = SimpleNamespace(status=200, payload=dict(MERGED), error=None, requests=[])

    def get(url, **options):
        calls.requests.append((url, options))
        if calls.error:
            raise calls.error
        return SimpleNamespace(status_code=calls.status, json=lambda: calls.payload)

    monkeypatch.setattr(relative_due_github.requests, "get", get)
    monkeypatch.setattr(relative_due_github, "resolve_github_token", lambda: None)
    return calls


@pytest.fixture
def waiting(pf, ticket):  # noqa: F811
    set_rule(pf, ticket.id, after=f"{URL}#merged", offset="PT48H", actor="test")
    return ticket


def test_a_merged_pull_request_gives_the_date(pf, waiting, github):  # noqa: F811
    report = confirm_merge(pf, waiting.id, actor="test")
    assert report["due_at"] == "2026-01-03T10:00:00Z"
    assert report["event"] == {"at": "2026-01-01T10:00:00Z", "reference": URL}
    url, options = github.requests[0]
    assert url == "https://api.github.com/repos/example/project/pulls/7"
    assert options["timeout"] and options["allow_redirects"] is False

    assert confirm_merge(pf, waiting.id, actor="test") == report
    assert len(github.requests) == 1


def test_an_open_pull_request_keeps_the_ticket_waiting(pf, waiting, github):  # noqa: F811
    github.payload.update(state="open", merged_at=None)
    assert confirm_merge(pf, waiting.id, actor="test")["state"] == "waiting"


@pytest.mark.parametrize(
    "change, message",
    [
        ({"payload": {**MERGED, "merged_at": None}}, "closed without a merge"),
        ({"payload": {**MERGED, "html_url": f"{URL}1"}}, "another pull request"),
        ({"payload": ["unexpected"]}, "another pull request"),
        ({"status": 404}, "HTTP 404"),
        ({"status": 301}, "HTTP 301"),
        ({"error": requests.Timeout("slow")}, "Timeout"),
    ],
)
def test_an_unclear_answer_records_nothing(pf, waiting, github, change, message):  # noqa: F811
    vars(github).update(change)
    with pytest.raises(RelativeDueError, match=message):
        confirm_merge(pf, waiting.id, actor="test")
    assert evaluate(pf, waiting.id)["state"] == "waiting"


@pytest.mark.parametrize("after", [URL, f"{URL}/files#merged", "https://example.org/example/project/pull/7#merged"])
def test_only_a_merge_on_github_is_read(pf, ticket, github, after):  # noqa: F811
    with pytest.raises(RelativeDueError, match="no relative due rule"):
        confirm_merge(pf, ticket.id, actor="test")
    set_rule(pf, ticket.id, after=after, offset="PT48H", actor="test")
    with pytest.raises(RelativeDueError, match="does not wait for"):
        confirm_merge(pf, ticket.id, actor="test")
    assert github.requests == []


def test_cli_reads_github_only_when_asked(pf, waiting, github, monkeypatch):  # noqa: F811
    monkeypatch.chdir(pf.store.project_dir)
    confirm = ["ticket", "due", "confirm", waiting.id]
    assert CliRunner().invoke(app, confirm).exit_code == 2
    assert CliRunner().invoke(app, [*confirm, "--from-github", "--at", "2026-01-01T10:00:00Z"]).exit_code == 2
    assert github.requests == []
    result = CliRunner().invoke(app, [*confirm, "--from-github"])
    assert result.exit_code == 0 and "due since 2026-01-03T10:00:00Z" in result.output
