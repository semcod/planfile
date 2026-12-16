"""The preview branch must not dispatch the existing free-form DSL or its fallback."""

import json
import sys
from unittest.mock import Mock

import pytest
import yaml
from typer.testing import CliRunner

import planfile.dsl
from planfile.cli.commands import app
from planfile.cli.groups.dsl.preview import registry


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.setattr(planfile.dsl, "DSLExecutor", Mock(side_effect=AssertionError))
    return CliRunner()


def test_no_package_stays_in_preview(runner, monkeypatch):
    monkeypatch.setitem(sys.modules, "apifit.ask", None)
    result = runner.invoke(app, ["ask", "--preview", "show open tickets"])
    assert result.exit_code == 2
    assert "optional ApiFit" in result.output


def test_native_ask_unchanged(monkeypatch):
    monkeypatch.setitem(sys.modules, "apifit.ask", None)
    executor = Mock()
    executor.return_value.run.return_value.to_dict.return_value = {"ok": True}
    monkeypatch.setattr(planfile.dsl, "DSLExecutor", executor)
    result = CliRunner().invoke(app, ["ask", "help", "--no-fallback", "--format", "json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"ok": True}
    executor.return_value.run.assert_called_once_with("help", allow_llm_fallback=False)


def test_all_registered_queries(runner, tmp_path):
    pytest.importorskip("apifit.ask")
    project = tmp_path / "folder with spaces"
    assert len(registry()["endpoints"]) == 7
    for row in registry()["endpoints"]:
        for intent in row["nlIntents"]:
            prompt = intent["phrases"][0].format(id="PLF-007")
            result = runner.invoke(app, [
                "ask", prompt + "?", "--preview", "-p", str(project), "-f", "json"
            ])
            assert result.exit_code == 0, result.output
            data = json.loads(result.stdout)
            assert data["operation"] == row["id"]
            assert data["executed"] is False
            assert data["cwd"] == str(project)
            expected = row["cli"]["commandTemplate"].format(id="PLF-007").split()
            assert data["argv"] == expected
            help_result = runner.invoke(app, [*expected[1:], "--help"])
            assert help_result.exit_code == 0
    assert not project.exists()


def test_renderers(runner):
    pytest.importorskip("apifit.ask")
    text = runner.invoke(app, ["ask", "--preview", "pokaz otwarte zadania"])
    assert "planfile ticket list --status open" in text.stdout
    result = runner.invoke(app, ["ask", "--preview", "show ticket PLF-009", "-f", "yaml"])
    assert yaml.safe_load(result.stdout)["argv"] == ["planfile", "ticket", "show", "PLF-009"]


@pytest.mark.parametrize("query", [
    "delete ticket PLF-007", "show ticket --help", "show ticket PLF-007 extra",
    "show ticket ../file", "show ticket abc; echo", "zamknij PLF-007", "show ticket @file",
])
def test_bad_request_never_falls_through(runner, query):
    pytest.importorskip("apifit.ask")
    result = runner.invoke(app, ["ask", query, "--preview"])
    assert result.exit_code == 2
    assert "planfile ticket" not in result.output


def test_mismatched_target(runner, monkeypatch):
    api = Mock()
    api.ask.return_value = {
        "schema": "apifit/ask/v1", "operation": "planfile.ticket.show",
        "executed": False, "argv": ["planfile", "ticket", "show", "PLF-008"],
    }
    monkeypatch.setitem(sys.modules, "apifit.ask", api)
    result = runner.invoke(app, ["ask", "--preview", "show ticket PLF-007"])
    assert result.exit_code == 2
    assert "PLF-008" not in result.output
