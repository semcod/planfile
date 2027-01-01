"""Tests for automatic synchronization on ticket creation."""

import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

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


@pytest.fixture()
def initialized_repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.store.init()
    return tmp_path


class TestTicketCreateAutoSync:
    def test_auto_sync_triggered_when_github_configured(
        self, ticket_cli, initialized_repo
    ):
        # Create github integration config
        github_config = initialized_repo / ".planfile" / "github.planfile.yaml"
        github_config.write_text("integrations:\n  github:\n    repo: owner/repo\n")

        runner = CliRunner()
        with patch("planfile.cli.groups.ticket.commands._auto_sync") as mock_sync:
            result = runner.invoke(ticket_cli, ["ticket", "create", "Auto sync test"])
            assert result.exit_code == 0
            assert "Created PLF-001: Auto sync test" in result.output
            assert mock_sync.called
            args, kwargs = mock_sync.call_args
            assert args[1] == ["github"]
            assert kwargs["ticket_ids"] == ["PLF-001"]

    def test_no_sync_flag_skips_sync_but_records_integration(
        self, ticket_cli, initialized_repo
    ):
        github_config = initialized_repo / ".planfile" / "github.planfile.yaml"
        github_config.write_text("integrations:\n  github:\n    repo: owner/repo\n")

        runner = CliRunner()
        with patch("planfile.cli.groups.ticket.commands._auto_sync") as mock_sync:
            result = runner.invoke(
                ticket_cli, ["ticket", "create", "No sync test", "--no-sync"]
            )
            assert result.exit_code == 0
            assert "Created PLF-001: No sync test" in result.output
            mock_sync.assert_not_called()

        pf = Planfile(str(initialized_repo))
        ticket = pf.get_ticket("PLF-001")
        assert ticket is not None
        assert ticket.integration == ["github"]

    def test_auto_sync_failure_is_graceful_when_implicit(
        self, ticket_cli, initialized_repo
    ):
        github_config = initialized_repo / ".planfile" / "github.planfile.yaml"
        github_config.write_text("integrations:\n  github:\n    repo: owner/repo\n")

        runner = CliRunner()
        with patch(
            "planfile.cli.groups.ticket.commands._auto_sync",
            side_effect=RuntimeError("Network offline"),
        ):
            result = runner.invoke(ticket_cli, ["ticket", "create", "Offline test"])
            assert result.exit_code == 0
            assert "Created PLF-001: Offline test" in result.output
            assert "Auto-sync failed" in result.output

    def test_explicit_sync_failure_raises(self, ticket_cli, initialized_repo):
        github_config = initialized_repo / ".planfile" / "github.planfile.yaml"
        github_config.write_text("integrations:\n  github:\n    repo: owner/repo\n")

        runner = CliRunner()
        with patch(
            "planfile.cli.groups.ticket.commands._auto_sync",
            side_effect=typer.Exit(1),
        ):
            result = runner.invoke(
                ticket_cli, ["ticket", "create", "Explicit fail", "--sync"]
            )
            assert result.exit_code == 1

    def test_no_sync_when_no_integrations_configured(
        self, ticket_cli, initialized_repo
    ):
        runner = CliRunner()
        with patch("planfile.cli.groups.ticket.commands._auto_sync") as mock_sync:
            result = runner.invoke(ticket_cli, ["ticket", "create", "Local only"])
            assert result.exit_code == 0
            assert "Created PLF-001: Local only" in result.output
            mock_sync.assert_not_called()

    def test_explicit_integration_option_triggers_sync(
        self, ticket_cli, initialized_repo
    ):
        runner = CliRunner()
        with patch("planfile.cli.groups.ticket.commands._auto_sync") as mock_sync:
            result = runner.invoke(
                ticket_cli, ["ticket", "create", "Explicit opt", "-i", "github"]
            )
            assert result.exit_code == 0
            assert "Created PLF-001: Explicit opt" in result.output
            assert mock_sync.called
            args, kwargs = mock_sync.call_args
            assert args[1] == ["github"]
            assert kwargs["ticket_ids"] == ["PLF-001"]


    def test_inline_delivery_is_journaled_before_network_and_verified(
        self, ticket_cli, initialized_repo
    ):
        from planfile.sync.receipts import publish_intent, record_receipt
        from planfile.sync.retry import RetryQueue

        (initialized_repo / ".planfile/github.planfile.yaml").write_text(
            "integrations:\n  github:\n    repo: owner/repo\n"
        )
        def deliver(directory, integrations, dry_run, **kwargs):
            pf = Planfile(directory)
            job = RetryQueue(pf.store.base_dir).entries()[0]
            assert job["state"] == "running" and job["attempts"] == 1
            ticket = pf.get_ticket(kwargs["ticket_ids"][0])
            intent = publish_intent(ticket.id, ticket.model_dump(mode="json"), "github", "owner/repo")
            record_receipt(pf.store.base_dir, intent, operation="create", outcome="succeeded",
                           remote_id="42", remote_url="https://github.com/owner/repo/issues/42")
        with patch("planfile.cli.groups.ticket.commands._auto_sync", side_effect=deliver):
            result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Verified", "--sync"])
        assert result.exit_code == 0, result.output
        assert RetryQueue(initialized_repo / ".planfile").entries()[0]["state"] == "succeeded"

    def test_return_without_publication_proof_retains_retry(
        self, ticket_cli, initialized_repo
    ):
        from planfile.sync.retry import RetryQueue

        (initialized_repo / ".planfile/github.planfile.yaml").write_text(
            "integrations:\n  github:\n    repo: owner/repo\n"
        )
        with patch("planfile.cli.groups.ticket.commands._auto_sync"):
            result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Unverified"])
        assert result.exit_code == 0
        entry = RetryQueue(initialized_repo / ".planfile").entries()[0]
        assert entry["state"] == "failed" and entry["last_error"] == "RuntimeError"
        with patch("planfile.cli.groups.ticket.commands._auto_sync"):
            explicit = CliRunner().invoke(ticket_cli, ["ticket", "create", "Explicit unverified", "--sync"])
        assert explicit.exit_code == 1


@pytest.mark.parametrize(
    ("flags", "reads_remote"),
    [
        ([], True),
        (["--no-sync"], False),
        (["--no-sync", "--inbound-sync"], True),
        (["--no-inbound-sync"], False),
    ],
)
def test_no_sync_does_not_import_issues(ticket_cli, initialized_repo, flags, reads_remote):
    (initialized_repo / ".planfile" / "github.planfile.yaml").write_text(
        "integrations:\n  github:\n    repo: owner/repo\n"
    )
    commands = "planfile.cli.groups.ticket.commands"
    with (
        patch(f"{commands}._auto_sync"),
        patch(f"{commands}._inbound_sync_before_create") as inbound,
    ):
        result = CliRunner().invoke(ticket_cli, ["ticket", "create", "Offline", *flags])
    assert result.exit_code == 0, result.output
    assert "Created PLF-001: Offline" in result.output
    assert inbound.called is reads_remote


_PROJECT = "example/app"
_COMMANDS = "planfile.cli.groups.ticket.commands"


@pytest.fixture()
def enrolled(initialized_repo):
    from planfile.sync.state import SyncState

    store = Planfile(str(initialized_repo)).store
    path = store.base_dir / "sync/workspace.json"
    path.parent.mkdir(exist_ok=True)
    config = {
        "schema": "planfile.workspace-github/v1",
        "account": 42,
        "fallback": "example/private",
        "store": SyncState(store.base_dir, "github", repository=_PROJECT).store_identity,
        "repositories": {
            "example/private": {"id": 1, "private": True},
            _PROJECT: {"id": 2, "private": False},
        },
    }
    path.write_text(json.dumps(config))
    path.chmod(0o600)
    return store, path, config


def _explicit(*flags, repo=_PROJECT):
    from planfile.autonomous_intake import CANONICAL_INTAKE_SCHEMA

    document = {
        "schema": CANONICAL_INTAKE_SCHEMA,
        "scope": {"allowedPaths": ["src/app.py"]},
        "successCriteria": ["Run the offline app tests"],
        "consent": {"status": "valid", "grantId": "fixture-grant"},
    }
    return [
        "ticket", "create", "Update the app", "--dedupe-key", "issue-1",
        "--integration", "github", "--label", f"repo:{repo}",
        "--repository", repo, "--executor", "subactor-coding-agent",
        "--operation", "code_implementation", "--autonomous-intake", json.dumps(document),
        *flags,
    ]


def test_explicit_workspace_creation_reuses_one_ticket_and_one_issue(ticket_cli, enrolled):
    from planfile.sync.workspace import Journal, Workspace, binding, link
    from planfile.sync.workspace_github import view

    store, path, config = enrolled
    before = path.read_bytes()
    runner = CliRunner()

    def create():
        with patch(f"{_COMMANDS}._inbound_sync_before_create") as inbound, \
                patch(f"{_COMMANDS}._auto_sync") as direct:
            result = runner.invoke(ticket_cli, _explicit("--sync"))
        assert result.exit_code == 0, result.output
        assert "PLF-001" in result.output
        assert "workspace" in result.output.lower() and "pending" in result.output.lower()
        assert _PROJECT in result.output
        inbound.assert_not_called()
        direct.assert_not_called()
        return store.get_ticket("PLF-001")

    ticket = create()
    assert ticket.integration == ["github"]
    assert ticket.files == ["src/app.py"]
    assert ticket.outputs.autonomous_admission["admitted"] is True
    assert ticket.outputs.autonomous_admission["grants_dispatch_authority"] is False
    assert not ticket.sync
    assert create().id == ticket.id

    provider = Mock(valid=set(config["repositories"]), incoming=())
    provider.find.return_value = None
    issues = {}

    def publish(repository, payload):
        assert repository == _PROJECT
        issue = view(dict(id="node", number=1, url=link(repository, 1)["url"], state="open", **payload))
        issues[repository, 1] = issue
        return issue

    provider.create.side_effect = publish
    provider.snapshot.side_effect = lambda requests: issues.copy()
    policy = SimpleNamespace(Observation=SimpleNamespace, decide=Mock(side_effect=["create", "observe"]))
    journal = Journal(store.base_dir / "sync/workspace.sqlite3")
    try:
        for _ in range(2):
            assert not Workspace(store, config, provider, journal, policy, apply=True).run()["alerts"]
            assert binding(create()) == (_PROJECT, 1)
        assert journal.read()[ticket.id]["managed"] is True
    finally:
        journal.db.close()
    provider.create.assert_called_once()
    assert path.read_bytes() == before
    assert len(Planfile(str(store.project_dir)).list_tickets(sprint="all")) == 1


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("foreign store", "store"),
        ("public fallback", "fallback_visibility"),
        ("unknown repo", "unenrolled_route"),
        ("conflicting labels", "ambiguous_route"),
        ("malformed", "Invalid workspace"),
        ("symlink", "enrollment_path"),
        ("insecure mode", "enrollment_permissions"),
        ("missing account", "account"),
        ("invalid pin", "pin"),
        ("wrong schema", "schema"),
        ("different standalone", "repository_conflict"),
        ("incomplete standalone", "standalone_config"),
    ],
)
def test_explicit_workspace_refuses_bad_routes_before_writing(ticket_cli, enrolled, case, reason):
    store, path, config = enrolled
    args = _explicit("--sync")
    if case == "foreign store":
        config["store"] = "0" * 16
    elif case == "public fallback":
        config["fallback"] = _PROJECT
    elif case == "unknown repo":
        args = _explicit("--sync", repo="other/private")
    elif case == "conflicting labels":
        args.extend(["--label", "repo:example/private"])
    elif case == "missing account":
        config["account"] = False
    elif case == "invalid pin":
        config["repositories"][_PROJECT]["id"] = True
    elif case == "wrong schema":
        config["schema"] = "unexpected"
    elif case.endswith("standalone"):
        entry = "repo: example/private" if case == "different standalone" else "enabled: true"
        (store.base_dir / "github.planfile.yaml").write_text(f"integrations:\n  github:\n    {entry}\n")
    path.write_text("invalid-secret-value" if case == "malformed" else json.dumps(config))
    if case == "symlink":
        target = path.rename(path.with_suffix(".other"))
        path.symlink_to(target)
    elif case == "insecure mode":
        path.chmod(0o620)

    with patch(f"{_COMMANDS}._inbound_sync_before_create") as inbound, \
            patch(f"{_COMMANDS}._auto_sync") as direct:
        for extra in (["--dry-run"], []):
            result = CliRunner().invoke(ticket_cli, args + extra)
            assert result.exit_code == 2, result.output
            assert reason in result.output
            assert "invalid-secret-value" not in result.output
        inbound.assert_not_called()
        direct.assert_not_called()
    assert store._read_config()["next_id"] == 1
    assert not store.get_ticket("PLF-001")


@pytest.mark.parametrize("flag", ["--no-sync", "--sync-dry-run"])
def test_workspace_opt_out_survives_explicit_retry(ticket_cli, enrolled, flag):
    store, _, _ = enrolled
    with patch(f"{_COMMANDS}._auto_sync") as direct:
        for option in (flag, "--sync"):
            result = CliRunner().invoke(ticket_cli, _explicit(option))
            assert result.exit_code == 0, result.output
            assert "pending" not in result.output
            if option == "--sync":
                assert "local-only" in result.output
            assert store.get_ticket("PLF-001").sync["workspace_local_only"] is True
            preview = CliRunner().invoke(ticket_cli, _explicit("--sync", "--dry-run"))
            assert preview.exit_code == 0, preview.output
            assert "local-only" in preview.output
            assert "deferred" not in preview.output
        direct.assert_not_called()


@pytest.mark.parametrize("refused", [False, True])
def test_workspace_keeps_other_providers_and_reports_failures(ticket_cli, enrolled, refused):
    store, _, _ = enrolled
    (store.base_dir / "github.planfile.yaml").write_text(
        f"integrations:\n  github:\n    repo: {_PROJECT}\n  gitlab:\n    url: https://example.org\n    project_id: 1\n"
    )
    args = _explicit("--sync", "--integration", "gitlab")
    with patch(f"{_COMMANDS}._inbound_sync_before_create") as inbound, \
            patch(f"{_COMMANDS}._auto_sync", side_effect=typer.Exit(1) if refused else None) as direct:
        result = CliRunner().invoke(ticket_cli, args)
    assert result.exit_code == (1 if refused else 0), result.output
    assert "pending" in result.output
    assert store.get_ticket("PLF-001").integration == ["github", "gitlab"]
    assert inbound.call_count == direct.call_count == 1
    assert inbound.call_args.args[1] == direct.call_args.args[1] == ["gitlab"]


def test_workspace_reused_key_does_not_change_repository(ticket_cli, enrolled):
    store, _, _ = enrolled
    runner = CliRunner()
    with patch(f"{_COMMANDS}._auto_sync") as direct:
        result = runner.invoke(ticket_cli, _explicit())
        assert result.exit_code == 0 and "pending" in result.output
        preview = runner.invoke(ticket_cli, _explicit("--dry-run"))
        assert preview.exit_code == 0 and "Would reuse PLF-001" in preview.output
        assert _PROJECT in preview.output and "deferred" in preview.output
        original = store.get_ticket("PLF-001")
        for extra in (["--dry-run"], []):
            other = runner.invoke(ticket_cli, _explicit("--sync", *extra, repo="example/private"))
            assert other.exit_code == 2
            assert "conflicts with PLF-001" in " ".join(other.output.split())
            assert store.get_ticket("PLF-001") == original
        direct.assert_not_called()
    assert store.get_ticket("PLF-001").inputs.autonomous_intake["repository"] == _PROJECT
    assert store._read_config()["next_id"] == 2


def test_explicit_sync_without_enrollment_keeps_the_standalone_error(ticket_cli, initialized_repo):
    with patch(f"{_COMMANDS}._inbound_sync_before_create") as inbound:
        result = CliRunner().invoke(ticket_cli, _explicit("--sync"))
    assert result.exit_code == 1
    assert "github integration not configured or invalid" in result.output
    assert "pending" not in result.output
    inbound.assert_not_called()


def test_explicit_workspace_checks_fallback_and_local_preview(ticket_cli, enrolled):
    store, _, _ = enrolled
    args = ["ticket", "create", "Fallback", "--integration", "github"]
    runner = CliRunner()
    with patch(f"{_COMMANDS}._auto_sync") as direct:
        for option in ("--no-sync", "--sync-dry-run"):
            result = runner.invoke(ticket_cli, [*args, "--dry-run", option])
            assert result.exit_code == 0 and "local-only" in result.output
            assert "deferred" not in result.output
        result = runner.invoke(ticket_cli, args)
        assert result.exit_code == 0 and "pending" in result.output
        assert "example/private" in result.output
        assert not store.get_ticket("PLF-001").sync
        direct.assert_not_called()


def test_explicit_standalone_permission_failure_is_not_deferred(ticket_cli, initialized_repo):
    (initialized_repo / ".planfile/github.planfile.yaml").write_text(
        f"integrations:\n  github:\n    repo: {_PROJECT}\n"
    )
    with patch(f"{_COMMANDS}._inbound_sync_before_create"), patch(
        "planfile.cli.groups.sync.core.sync_integration", side_effect=PermissionError("access denied")
    ):
        result = CliRunner().invoke(ticket_cli, _explicit("--sync"))
    assert result.exit_code == 1
    assert "access denied" in result.output
    assert "pending" not in result.output
