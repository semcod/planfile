"""Marking a ticket done must close the mapped issue, like create opens it."""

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


@pytest.fixture()
def initialized_repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.store.init()
    return pf


class TestTicketDoneAutoSync:
    def test_done_pushes_the_status_change(self, ticket_cli, initialized_repo):
        ticket = initialized_repo.create_ticket("Done sync test")
        runner = CliRunner()
        with patch("planfile.cli.groups.ticket.commands._auto_sync") as mock_sync:
            result = runner.invoke(ticket_cli, ["ticket", "done", ticket.id])
            assert result.exit_code == 0
        mock_sync.assert_called_once()
        assert ticket.id in mock_sync.call_args.kwargs["ticket_ids"]

    def test_done_can_skip_the_push(self, ticket_cli, initialized_repo):
        ticket = initialized_repo.create_ticket("Done without sync")
        runner = CliRunner()
        with patch("planfile.cli.groups.ticket.commands._auto_sync") as mock_sync:
            result = runner.invoke(ticket_cli, ["ticket", "done", ticket.id, "--no-sync"])
            assert result.exit_code == 0
        mock_sync.assert_not_called()
