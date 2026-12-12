"""Regression tests for the local-only ticket notice in GitHub-bound checkouts."""

import subprocess
from unittest.mock import patch

import pytest
import typer
from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.groups.ticket import register_ticket_commands


@pytest.fixture()
def ticket_cli():
    app = typer.Typer()
    register_ticket_commands(app)
    return app


def _git_origin(project_dir, url):
    """Bind the checkout to a GitHub or non-GitHub origin remote."""
    subprocess.run(["git", "init", str(project_dir)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(project_dir), "remote", "add", "origin", url],
        check=True,
        capture_output=True,
    )


def _init_store(project_dir):
    pf = Planfile(str(project_dir))
    pf.store.init()
    return pf


def test_ticket_create_warns_for_local_only_ticket_in_github_bound_checkout(
    ticket_cli, tmp_path, monkeypatch,
):
    _git_origin(tmp_path, "https://github.com/semcod/planfile.git")
    monkeypatch.chdir(tmp_path)
    # ``warn`` keeps the ticket local; the default ``configure`` would enable GitHub
    # (tests/test_ticket_default_integrations.py).
    monkeypatch.setenv("PLANFILE_LOCAL_ONLY_POLICY", "warn")
    pf = _init_store(tmp_path)

    result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Local only probe"])

    assert result.exit_code == 0, result.output
    # The rich console wraps long lines, so compare on collapsed whitespace.
    normalized = " ".join(result.output.split())
    assert "Local-only ticket PLF-001" in normalized
    assert "integrations.github.repo is not configured" in normalized
    assert "planfile config set integrations.github.repo semcod/planfile" in normalized
    assert "--no-sync" in normalized
    assert pf.get_ticket("PLF-001") is not None


def test_ticket_create_no_sync_silences_the_local_only_notice(
    ticket_cli, tmp_path, monkeypatch,
):
    _git_origin(tmp_path, "https://github.com/semcod/planfile.git")
    monkeypatch.chdir(tmp_path)
    _init_store(tmp_path)

    result = CliRunner().invoke(
        ticket_cli, ["ticket", "create", "Local only probe", "--no-sync"]
    )

    assert result.exit_code == 0, result.output
    assert "Local-only ticket" not in result.output


def test_ticket_create_error_policy_refuses_the_local_only_ticket(
    ticket_cli, tmp_path, monkeypatch,
):
    _git_origin(tmp_path, "https://github.com/semcod/planfile.git")
    monkeypatch.chdir(tmp_path)
    pf = _init_store(tmp_path)
    (pf.store.base_dir / "integrations.oql.planfile.yaml").write_text(
        "integrations:\n  github:\n    sync:\n      local_only_policy: error\n",
        encoding="utf-8",
    )

    result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Local only probe"])

    assert result.exit_code == 2, result.output
    assert "Refusing to create a local-only ticket" in result.output
    assert pf.get_ticket("PLF-001") is None


def test_ticket_create_environment_policy_overrides_the_configured_policy(
    ticket_cli, tmp_path, monkeypatch,
):
    _git_origin(tmp_path, "https://github.com/semcod/planfile.git")
    monkeypatch.chdir(tmp_path)
    pf = _init_store(tmp_path)
    (pf.store.base_dir / "integrations.oql.planfile.yaml").write_text(
        "integrations:\n  github:\n    sync:\n      local_only_policy: error\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("PLANFILE_LOCAL_ONLY_POLICY", "off")
    result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Local only probe"])
    assert result.exit_code == 0, result.output
    assert "Local-only ticket" not in result.output

    monkeypatch.setenv("PLANFILE_LOCAL_ONLY_POLICY", "error")
    result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Second probe"])
    assert result.exit_code == 2, result.output
    assert "Refusing to create a local-only ticket" in result.output


def test_ticket_create_does_not_warn_when_the_github_repository_is_configured(
    ticket_cli, tmp_path, monkeypatch,
):
    _git_origin(tmp_path, "https://github.com/semcod/planfile.git")
    monkeypatch.chdir(tmp_path)
    pf = _init_store(tmp_path)
    (pf.store.base_dir / "github.planfile.yaml").write_text(
        "integrations:\n  github:\n    repo: semcod/planfile\n",
        encoding="utf-8",
    )

    with patch("planfile.cli.groups.ticket.commands._inbound_sync_before_create"), \
         patch("planfile.cli.groups.ticket.commands._auto_sync"):
        result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Routed probe"])

    assert result.exit_code == 0, result.output
    assert "Local-only ticket" not in result.output


def test_ticket_create_does_not_warn_for_a_non_github_origin(
    ticket_cli, tmp_path, monkeypatch,
):
    _git_origin(tmp_path, "https://git.example.com/scm/team/repo.git")
    monkeypatch.chdir(tmp_path)
    _init_store(tmp_path)

    result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Local only probe"])

    assert result.exit_code == 0, result.output
    assert "Local-only ticket" not in result.output


def test_ticket_create_dry_run_previews_the_local_only_hint(
    ticket_cli, tmp_path, monkeypatch,
):
    _git_origin(tmp_path, "https://github.com/semcod/planfile.git")
    monkeypatch.chdir(tmp_path)
    _init_store(tmp_path)

    result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Preview probe", "--dry-run"])

    assert result.exit_code == 0, result.output
    normalized = " ".join(result.output.split())
    assert "Local-only route" in normalized
    assert "planfile config set integrations.github.repo semcod/planfile" in normalized
