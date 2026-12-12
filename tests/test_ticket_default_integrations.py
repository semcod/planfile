"""New tickets reach the configured issue tracker by default (ticket-357)."""

import subprocess
from unittest.mock import patch

import pytest
import typer
import yaml
from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.groups.sync.core import _load_tickets_for_sync
from planfile.cli.groups.ticket import register_ticket_commands
from planfile.cli.groups.ticket.commands import _github_origin_repository
from planfile.core.store import PlanfileStore
from planfile.core.ticket_integrations import (
    configure_github_integration,
    default_ticket_integrations,
)
from planfile.integrations.config import IntegrationConfig

POLICY_ENV = "PLANFILE_LOCAL_ONLY_POLICY"


@pytest.fixture()
def ticket_cli():
    app = typer.Typer()
    register_ticket_commands(app)
    return app


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(POLICY_ENV, raising=False)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    Planfile(str(tmp_path)).store.init()
    return tmp_path


def set_origin(path, url):
    subprocess.run(["git", "-C", str(path), "remote", "add", "origin", url], check=True)


def github_repo_config(path):
    config = IntegrationConfig(str(path))
    config.load_configs()
    return config.get_integration_config("github").get("repo")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("git@github.com:kvmouse/esp32key.git", "kvmouse/esp32key"),
        ("https://github.com/semcod/flas.git", "semcod/flas"),
        ("https://github.com/semcod/usbc", "semcod/usbc"),
        ("ssh://git@github.com/tellmesh/tellmesh-com.git", "tellmesh/tellmesh-com"),
        ("git@gitlab.com:o/r.git", None),
        ("https://github.com.evil.example/o/r.git", None),
    ],
)
def test_origin_repository(repo, url, expected):
    set_origin(repo, url)
    assert _github_origin_repository(repo) == expected


def test_no_origin_means_no_repository(repo):
    assert _github_origin_repository(repo) is None


class TestSdkDefault:
    def test_sdk_ticket_targets_configured_github_and_is_picked_up_by_sync(self, repo):
        (repo / ".planfile" / "github.planfile.yaml").write_text(
            "integrations:\n  github:\n    repo: owner/repo\n"
        )
        ticket = Planfile(str(repo)).create_ticket("Scanner finding", labels=["security"])
        assert ticket.integration == ["github"]
        selected, _, _, _ = _load_tickets_for_sync(PlanfileStore(str(repo)), str(repo), "github")
        assert [ident for ident, _ in selected] == [ticket.id]

    def test_sdk_ticket_without_remote_config_stays_local(self, repo):
        ticket = Planfile(str(repo)).create_ticket("Local note")
        assert ticket.integration is None
        assert default_ticket_integrations(repo) == []

    def test_sdk_explicit_integration_is_kept(self, repo):
        (repo / ".planfile" / "github.planfile.yaml").write_text(
            "integrations:\n  github:\n    repo: owner/repo\n"
        )
        ticket = Planfile(str(repo)).create_ticket("Markdown only", integration=["markdown"])
        assert ticket.integration == ["markdown"]

    def test_sdk_never_writes_configuration(self, repo):
        set_origin(repo, "git@github.com:o/r.git")
        Planfile(str(repo)).create_ticket("Tool ticket")
        assert github_repo_config(repo) is None


class TestCliOriginIntegration:
    def test_first_ticket_enables_github_from_origin_and_syncs(self, ticket_cli, repo):
        set_origin(repo, "git@github.com:kvmouse/esp32key.git")
        with patch("planfile.cli.groups.ticket.commands._auto_sync") as auto_sync, patch(
            "planfile.cli.groups.ticket.commands._inbound_sync_before_create"
        ):
            result = CliRunner().invoke(ticket_cli, ["ticket", "create", "First task"])
        assert result.exit_code == 0, result.output
        assert "Configured the GitHub integration from origin: kvmouse/esp32key" in " ".join(result.output.split())
        assert github_repo_config(repo) == "kvmouse/esp32key"
        assert auto_sync.called
        args, kwargs = auto_sync.call_args
        assert "github" in args[1]
        assert kwargs["ticket_ids"] == ["PLF-001"]
        sprint = yaml.safe_load((repo / ".planfile" / "sprints" / "current.yaml").read_text())
        assert "github" in sprint["sprint"]["tickets"]["PLF-001"]["integration"]

    @pytest.mark.parametrize("policy", ["warn", "off"])
    def test_other_policies_keep_the_project_local(self, ticket_cli, repo, monkeypatch, policy):
        set_origin(repo, "git@github.com:o/r.git")
        monkeypatch.setenv(POLICY_ENV, policy)
        with patch("planfile.cli.groups.ticket.commands._auto_sync") as auto_sync:
            result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Local"])
        assert result.exit_code == 0, result.output
        assert github_repo_config(repo) is None
        auto_sync.assert_not_called()

    def test_no_sync_does_not_configure(self, ticket_cli, repo):
        set_origin(repo, "git@github.com:o/r.git")
        with patch("planfile.cli.groups.ticket.commands._auto_sync") as auto_sync:
            result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Quiet", "--no-sync"])
        assert result.exit_code == 0, result.output
        assert github_repo_config(repo) is None
        auto_sync.assert_not_called()

    def test_non_github_origin_is_left_alone(self, ticket_cli, repo):
        set_origin(repo, "git@gitlab.com:o/r.git")
        with patch("planfile.cli.groups.ticket.commands._auto_sync") as auto_sync:
            result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Elsewhere"])
        assert result.exit_code == 0, result.output
        assert github_repo_config(repo) is None
        auto_sync.assert_not_called()

    def test_existing_integration_is_never_replaced(self, repo):
        set_origin(repo, "git@github.com:o/r.git")
        (repo / ".planfile" / "github.planfile.yaml").write_text(
            "integrations:\n  github:\n    repo: other/fork\n"
        )
        assert configure_github_integration(repo, "o/r") is False
        assert github_repo_config(repo) == "other/fork"

    def test_configure_failure_still_warns_and_creates(self, ticket_cli, repo):
        set_origin(repo, "git@github.com:o/r.git")
        with patch(
            "planfile.core.ticket_integrations.configure_github_integration",
            side_effect=RuntimeError("disk full"),
        ), patch("planfile.cli.groups.ticket.commands._auto_sync") as auto_sync:
            result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Still created"])
        out = " ".join(result.output.split())
        assert result.exit_code == 0, result.output
        assert "GitHub integration from origin not configured: disk full" in out
        assert "Local-only ticket PLF-001" in out
        auto_sync.assert_not_called()
