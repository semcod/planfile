"""`planfile ticket list --source TOOL` returns the tickets of that tool."""

import json

import pytest
from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.commands import app


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    planfile = Planfile(str(tmp_path))
    planfile.create_ticket(name="from wup", source={"tool": "wup"})
    planfile.create_ticket(name="from a human", source={"tool": "human"})
    return planfile


def test_store_filters_by_source_tool(store):
    assert [t.name for t in store.list_tickets(source="wup")] == ["from wup"]
    assert store.list_tickets(source="unknown") == []


def test_cli_filters_by_source_tool(store):
    result = CliRunner().invoke(app, ["ticket", "list", "--source", "wup", "--format", "json"])

    assert result.exit_code == 0, result.output
    assert [t["name"] for t in json.loads(result.output)] == ["from wup"]
