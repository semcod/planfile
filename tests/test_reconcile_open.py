"""Closing ``open`` tickets from an explicit completion line on the target branch."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.commands import _build_app
from planfile.reconcile_open import reconcile_declared_open


def _git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    identity = {"GIT_AUTHOR_NAME": "Bot", "GIT_AUTHOR_EMAIL": "bot@example.com",
                "GIT_COMMITTER_NAME": "Bot", "GIT_COMMITTER_EMAIL": "bot@example.com"}
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env={**env, **identity}
    ).stdout.strip()


def _land(repo: Path, line: str, native: str = "ticket-010") -> str:
    readme = repo / "project" / native / "README.md"
    readme.parent.mkdir(parents=True, exist_ok=True)
    readme.write_text(f"# {native}\n\n{line}\n", encoding="utf-8")
    _git(repo, "add", "project")
    _git(repo, "commit", "-m", f"Land {native}")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(root, "add", "README.md")
    _git(root, "commit", "-m", "Initial")
    return root


def test_landed_declaration_closes_an_open_ticket_with_evidence(repo: Path) -> None:
    pf = Planfile(repo)
    first, second, other = (pf.create_ticket(name=name) for name in ("First", "Second", "Other"))
    sha = _land(repo, f"- **Completes**: {first.id}, {second.id}")

    planned = reconcile_declared_open(pf)
    assert {row["id"] for row in planned} == {first.id, second.id}
    assert all(row["outcome"] == "dry_run" and row["terminalSha"] == sha for row in planned)
    assert pf.get_ticket(first.id).status.value == "open"

    assert all(row["applied"] for row in reconcile_declared_open(pf, apply=True))
    closed = pf.get_ticket(first.id)
    assert closed.status.value == "done"
    assert closed.outputs.completion_receipt["terminalSha"] == sha
    assert closed.outputs.completion_receipt["nativeTicketId"] == "ticket-010"
    assert pf.get_ticket(other.id).status.value == "open"
    assert reconcile_declared_open(pf, apply=True) == []


@pytest.mark.parametrize("line", [
    "First part of {id}.", "Refs {id}", "- **Planfile**: {id}", "- **Completes**: {id} (partly)",
    "Example: `- **Completes**: {id}`",
])
def test_a_mention_never_closes_an_open_ticket(repo: Path, line: str) -> None:
    pf = Planfile(repo)
    ticket = pf.create_ticket(name="Needs two pull requests")
    _land(repo, line.format(id=ticket.id))
    assert reconcile_declared_open(pf, apply=True) == []
    assert pf.get_ticket(ticket.id).status.value == "open"


def test_unmerged_or_uncommitted_declaration_is_ignored(repo: Path) -> None:
    pf = Planfile(repo)
    ticket = pf.create_ticket(name="Pull request only opened")
    _git(repo, "checkout", "-b", "ticket/010-work")
    _land(repo, f"- **Completes**: {ticket.id}")
    _git(repo, "checkout", "main")
    draft = repo / "project" / "ticket-011" / "README.md"
    draft.parent.mkdir(parents=True)
    draft.write_text(f"- **Completes**: {ticket.id}\n", encoding="utf-8")
    assert reconcile_declared_open(pf, apply=True) == []


def test_cli_keeps_open_tickets_unless_requested(repo: Path) -> None:
    ticket = Planfile(repo).create_ticket(name="Declared")
    _land(repo, f"- **Completes**: {ticket.id}")
    command = ["ticket", "reconcile", "--project", str(repo), "--apply", "--format", "json"]
    default = CliRunner().invoke(_build_app(), command)
    assert default.exit_code == 0 and json.loads(default.stdout)["decisions"] == []

    requested = CliRunner().invoke(_build_app(), [*command, "--include-open"])
    report = json.loads(requested.stdout)
    assert report["counts"]["open_declared_done"] == report["counts"]["applied"] == 1
    assert Planfile(repo).get_ticket(ticket.id).status.value == "done"

    assert CliRunner().invoke(_build_app(), [*command, "--include-open", "--fleet"]).exit_code == 2
