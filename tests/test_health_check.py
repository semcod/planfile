from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from planfile.analysis.file_analyzer import FileAnalyzer
from planfile.analysis.parsers.yaml_parser import analyze_yaml
from planfile.cli.commands import app


def test_github_workflow_yaml_on_key_and_expressions_are_supported(tmp_path):
    workflow = tmp_path / ".github" / "workflows" / "ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        """name: CI
on:
  push:
    branches: [main]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - run: echo \"${{ github.sha }}\"
""",
        encoding="utf-8",
    )

    issues, _metrics, _tasks = analyze_yaml(workflow)

    assert not any("Failed to parse" in issue.name for issue in issues)
    assert not any("bool" in issue.description for issue in issues)


def test_invalid_github_workflow_reports_one_precise_diagnostic(tmp_path):
    workflow = tmp_path / ".github" / "workflows" / "broken.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("name: CI\non: [push\n", encoding="utf-8")

    issues, _metrics, _tasks = analyze_yaml(workflow)

    diagnostics = [issue for issue in issues if "Unsupported GitHub Actions YAML" in issue.name]
    assert len(diagnostics) == 1
    assert "Unsupported GitHub Actions YAML construct" in diagnostics[0].description
    assert not any("Failed to parse" in issue.name for issue in issues)


def test_analyzer_reports_budget_truncation(tmp_path):
    (tmp_path / "a.yml").write_text("name: a\n", encoding="utf-8")
    (tmp_path / "b.yml").write_text("name: b\n", encoding="utf-8")

    result = FileAnalyzer().analyze_directory(tmp_path, ["*.yml"], max_files=1)

    assert result["budget"] == {
        "max_files": 1,
        "max_bytes": None,
        "files": 1,
        "bytes": len("name: a\n"),
        "truncated": True,
    }


def test_health_json_is_read_only_and_reports_project(tmp_path):
    (tmp_path / "module.py").write_text("print('ok')\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["health", "check", str(tmp_path), "--format", "json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok"
    assert payload["project_path"] == str(tmp_path.resolve())
    assert payload["analysis"]["files"] == 1
    assert payload["analysis"]["bytes"] == len("print('ok')\n")
    assert payload["limits"]["max_files"] == 5000
    assert payload["analysis"]["truncated"] is False
    assert payload["diagnostics"] == []
    assert payload["summary"]["total_issues"] == 0
    assert not (tmp_path / ".planfile_analysis").exists()


def test_health_timeout_is_structured_and_nonzero(tmp_path, monkeypatch):
    def slow_analysis(*_args, **_kwargs):
        time.sleep(0.2)
        return {"summary": {}, "budget": {}, "issues": []}

    monkeypatch.setattr(FileAnalyzer, "analyze_directory", slow_analysis)
    result = CliRunner().invoke(
        app,
        ["health", "check", str(tmp_path), "--timeout", "0.1", "--format", "json"],
    )

    assert result.exit_code == 1, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "timeout"
    assert payload["diagnostics"][0]["code"] == "HEALTH_TIMEOUT"
    assert str(tmp_path.resolve()) in payload["diagnostics"][0]["message"]


@pytest.mark.parametrize("parent", ["", ".worktrees", ".subactor", "analyses"])
def test_file_analyzer_excludes_operational_directories(tmp_path, parent):
    project = tmp_path / parent / "project" if parent else tmp_path
    project.mkdir(parents=True, exist_ok=True)
    # Setup operational directories with yaml files
    operational_dirs = [".subactor", ".worktrees", ".planfile", ".governance", ".intent", "analyses"]
    for op_dir in operational_dirs:
        nested = project / op_dir / "nested"
        nested.mkdir(parents=True)
        (nested / "item.yaml").write_text("TODO: operational issue\n", encoding="utf-8")

    # Setup valid source directory
    src = project / "src"
    src.mkdir(parents=True)
    (src / "app.yaml").write_text("TODO: source issue\n", encoding="utf-8")

    analyzer = FileAnalyzer()
    result = analyzer.analyze_directory(project)

    analyzed = [Path(f).relative_to(project.resolve()) for f in result["analyzed_files"]]
    assert set(analyzed) == {Path("src/app.yaml")}
    for op_dir in operational_dirs:
        assert not any(op_dir in f.parts for f in analyzed)


def test_file_analyzer_skips_large_file_with_diagnostic(tmp_path):
    large_file = tmp_path / "large.yaml"
    large_file.write_text("data: " + ("x" * 200) + "\n", encoding="utf-8")

    small_file = tmp_path / "small.yaml"
    small_file.write_text("TODO: small task\n", encoding="utf-8")

    analyzer = FileAnalyzer()
    result = analyzer.analyze_directory(tmp_path, max_single_file_bytes=100)

    # Large file should be skipped from analyzed_files
    assert str(large_file.resolve()) not in result["analyzed_files"]
    assert str(small_file.resolve()) in result["analyzed_files"]

    # Large file should produce an ExtractedIssue diagnostic
    diagnostic_issues = [
        issue for issue in result["issues"]
        if "File exceeds analysis size limit" in issue.name
    ]
    assert len(diagnostic_issues) == 1
    assert "large.yaml" in diagnostic_issues[0].description
    assert diagnostic_issues[0].priority == "medium"
    assert "oversized" in diagnostic_issues[0].tags


def test_health_check_local_project_stays_within_its_budget():
    # The file and byte budget shows whether generated data is read. The time limit
    # only stops a hang; a busy host needs longer than the default eight seconds.
    command = ["health", "check", ".", "--format", "json", "--timeout", "120"]
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok"
    assert payload["analysis"]["truncated"] is False


def test_file_analyzer_excludes_all_hidden_directories_except_github(tmp_path):
    # Hidden tool and ad-hoc dirs
    hidden_dirs = [".intent-batch", ".benchmarks", ".my-tool", ".random_cache"]
    for hd in hidden_dirs:
        d = tmp_path / hd
        d.mkdir(parents=True)
        (d / "item.yaml").write_text("TODO: hidden tool issue\n", encoding="utf-8")

    # .github workflow
    gh = tmp_path / ".github" / "workflows"
    gh.mkdir(parents=True)
    (gh / "ci.yml").write_text("name: CI\non: push\n", encoding="utf-8")

    analyzer = FileAnalyzer()
    result = analyzer.analyze_directory(tmp_path)
    analyzed = [Path(f).relative_to(tmp_path.resolve()) for f in result["analyzed_files"]]

    assert set(analyzed) == {Path(".github/workflows/ci.yml")}
    for hd in hidden_dirs:
        assert not any(hd in f.parts for f in analyzed)


def test_file_analyzer_prioritizes_single_file_bounding_over_repo_byte_budget(tmp_path):
    oversized = tmp_path / "oversized.yaml"
    oversized.write_text("data: " + ("y" * 500) + "\n", encoding="utf-8")

    normal = tmp_path / "normal.yaml"
    normal.write_text("TODO: normal issue\n", encoding="utf-8")

    analyzer = FileAnalyzer()
    # max_bytes is 200, which is smaller than oversized file (500), but larger than normal file (~20)
    result = analyzer.analyze_directory(
        tmp_path,
        max_bytes=200,
        max_single_file_bytes=100,
    )

    # Repository budget must NOT be truncated because the oversized file was skipped
    assert result["budget"]["truncated"] is False
    assert str(oversized.resolve()) not in result["analyzed_files"]
    assert str(normal.resolve()) in result["analyzed_files"]


def test_yaml_parser_deadline_cannot_be_reported_as_healthy(tmp_path, monkeypatch):
    import yaml

    from planfile.cli.groups.health.commands import HealthAnalysisTimeout

    (tmp_path / "sample.yaml").write_text("message: ordinary\n", encoding="utf-8")

    def timed_out(*args, **kwargs):
        raise HealthAnalysisTimeout

    monkeypatch.setattr(yaml, "load", timed_out)
    result = CliRunner().invoke(app, ["health", "check", str(tmp_path), "--format", "json"])
    payload = json.loads(result.stdout)
    assert result.exit_code == 1
    assert payload["status"] == "timeout"
    assert payload["diagnostics"][0]["code"] == "HEALTH_TIMEOUT"


def test_text_parser_deadline_cannot_be_reported_as_healthy(tmp_path, monkeypatch):
    import builtins

    from planfile.analysis import file_analyzer
    from planfile.cli.groups.health.commands import HealthAnalysisTimeout

    source = tmp_path / "sample.py"
    source.write_text("print('ordinary')\n", encoding="utf-8")
    original_open = builtins.open

    def timed_out(file, *args, **kwargs):
        if Path(file) == source:
            raise HealthAnalysisTimeout
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(file_analyzer, "HAS_RUST_ANALYZER", False)
    monkeypatch.setattr(builtins, "open", timed_out)
    result = CliRunner().invoke(app, ["health", "check", str(tmp_path), "--format", "json"])
    payload = json.loads(result.stdout)
    assert result.exit_code == 1
    assert payload["status"] == "timeout"
    assert payload["diagnostics"][0]["code"] == "HEALTH_TIMEOUT"
