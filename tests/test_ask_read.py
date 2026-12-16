import json
import subprocess
import sys
from unittest.mock import Mock

import pytest
import yaml
from typer.testing import CliRunner

import planfile.dsl
from planfile.cli.commands import app


def run(root, *args):
    return CliRunner().invoke(app, ["ask", *args, "-p", str(root)])


def queue(root):
    base = root / ".planfile"
    (base / "sprints").mkdir(parents=True)
    (base / "config.yaml").write_text("project: Demo\n")
    (base / "sprints/current.yaml").write_text(
        "sprint:\n  tickets:\n    PLF-007: {name: Alfa, status: open}\n"
        "    PLF-009: {name: Beta, status: done}\n"
    )
    return base


def snapshot(root):
    return {f.relative_to(root): f.read_bytes() for f in root.rglob("*") if f.is_file()}


def test_read_native_and_optional_install(tmp_path, monkeypatch):
    base = queue(tmp_path)
    before = snapshot(base)
    monkeypatch.setattr(planfile.dsl, "DSLExecutor", Mock(side_effect=AssertionError))
    for absent in (False, True):
        if absent:
            monkeypatch.setitem(sys.modules, "apifit.ask", None)
        result = run(tmp_path, "pokaż otwarte zadania", "--json")
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data["executed"] and data["count"] == 1
        assert data["tickets"] == [{"id": "PLF-007", "name": "Alfa", "status": "open"}]
        assert "Beta" in run(tmp_path, "show ticket PLF-009").stdout
        assert (
            yaml.safe_load(run(tmp_path, "show completed tickets", "-f", "yaml").stdout)["count"]
            == 1
        )
        assert run(tmp_path, "show ticket XYZ").exit_code == 2
    assert snapshot(base) == before


def test_worktree_and_nested_foreign_repo(tmp_path):
    def git(directory, *args):
        subprocess.run(["git", "-C", str(directory), *args], check=True, capture_output=True)

    git(tmp_path, "init", "-q")
    git(
        tmp_path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=t@example.org",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--allow-empty",
        "-m",
        "base",
    )
    queue(tmp_path)
    wt = tmp_path / "linked"
    git(tmp_path, "worktree", "add", "--detach", str(wt))
    (wt / ".planfile").mkdir()
    (wt / ".planfile/config.yaml").write_text("project: Demo\n")
    assert "Alfa" in run(wt, "show open tickets").stdout
    assert not (wt / ".planfile/sprints").exists()
    foreign = wt / "other"
    foreign.mkdir()
    git(foreign, "init", "-q")
    result = run(foreign, "show open tickets")
    assert result.exit_code == 2
    assert "Brak kolejki" in result.output
    assert not (foreign / ".planfile").exists()


def test_explain_and_confirm_do_not_fall_through(tmp_path, monkeypatch):
    executor = Mock()
    monkeypatch.setattr(planfile.dsl, "DSLExecutor", executor)
    result = run(tmp_path, "show open tickets", "--json", "--explain")
    assert result.exit_code == 0, result.output
    assert not json.loads(result.stdout)["executed"]
    assert "explanation" in json.loads(result.stdout)
    assert not (tmp_path / ".planfile").exists()
    for args in (
        ["done ticket PLF-007"],
        ["sync", "--confirm"],
        ["delete ticket PLF-007", "--preview", "--confirm"],
        ["show ticket ../file"],
        ["show ticket --help"],
        ["show open tickets", "--confirm"],
    ):
        assert run(tmp_path, *args).exit_code == 2
    executor.assert_not_called()
    queue(tmp_path)
    executor.return_value.execute.return_value.to_dict.return_value = {"ok": True}
    assert run(tmp_path, "done ticket PLF-007", "--confirm", "--json").exit_code == 0
    assert executor.return_value.execute.call_args.args[0].target == "PLF-007"
    executor.return_value.run.assert_not_called()


def test_local_status_never_controls_argv(tmp_path, monkeypatch):
    decision = pytest.importorskip("apifit.decision")
    queue(tmp_path)

    def answer(payload):
        options = payload["questions"]["operation"]["criteria"]
        assert payload["model"] == "d1:2b"
        assert "Alfa" not in str(payload)
        return {
            "model": "d1:2b",
            "answers": {
                "operation": {
                    "type": "choice",
                    "choice": "open",
                    "confidence": 1,
                    "probabilities": {key: int(key == "open") for key in options},
                }
            },
        }

    request = Mock(side_effect=answer)
    monkeypatch.setattr(decision, "_request", request)
    assert "Alfa" in run(tmp_path, "co jest do zrobienia?").stdout
    assert run(tmp_path, "co jest do zrobienia?", "--no-fallback").exit_code == 2
    assert run(tmp_path, "co jest do zrobienia?", "--preview").exit_code == 2
    request.assert_called_once()
    request.side_effect = None
    request.return_value = {"choice": "delete"}
    assert run(tmp_path, "co jest do zrobienia?").exit_code == 2


def test_sharded_read_and_broken_input(tmp_path):
    base = queue(tmp_path)
    (base / "config.yaml").write_text("storage: {backend: sharded-yaml}\n")
    folder = base / "sprints/current.shards"
    folder.mkdir()
    (folder / "metadata.yaml").write_text("id: current\n")
    shard = folder / "tickets-1.yaml"
    shard.write_text("tickets: {PLF-010: {name: Gamma, status: open}}\n")
    before = snapshot(base)
    assert "Gamma" in run(tmp_path, "show open tickets").stdout
    assert snapshot(base) == before
    shard.write_text("tickets: broken\n")
    assert run(tmp_path, "show open tickets").exit_code == 2
