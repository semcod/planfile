"""Tests for ``planfile ticket intake-report``."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from planfile import Planfile, TicketExecution
from planfile.autonomous_intake import admit_intake_document
from planfile.cli.commands import _build_app
from planfile.core.intake_report import draft_document, intake_report, write_drafts


def ticket(number: int = 1, **fields) -> dict:
    """A ready ticket as the central queue returns it: no intake document."""
    base = {
        "id": f"PLF-{number}", "name": "Fix the parser", "status": "open", "description": "",
        "labels": ["repository:acme/demo", "github-repository:acme/demo"], "files": [], "acceptance_criteria": [],
        "executor": {"kind": "llm", "mode": "automatic", "handler": "coding-agent"},
        "execution": {"queue": "coding-agent", "state": "ready"},
        "inputs": {"prompt": "", "api_body": {"schema": "subactor.coding-agent-task/v1", "repository": "acme/demo"}},
    }
    return {**base, **fields}


def test_a_complete_ticket_lacks_only_the_consent():
    row = intake_report([ticket(files=["src/a.py"], acceptance_criteria=["The parser keeps spaces"])])["tickets"][0]
    assert row["group"] == "criteria_and_paths"
    assert {"route.operation", "consent"} <= set(row["missing_fields"])
    assert row["missing_in_draft"] == ["consent"]
    assert row["draft"] == {
        "schema": "wellmanifest.autonomy/autonomous-ticket-intake/v1", "repository": "acme/demo",
        "route": {"executor": "subactor-coding-agent", "operation": "code_implementation"},
        "goal": "Fix the parser", "scope": ["src/a.py"], "successCriteria": ["The parser keeps spaces"],
        "consent": {"status": "missing"},
    }
    agreed = {**row["draft"], "ticketId": "PLF-1", "consent": {"status": "valid", "grantId": "owner-1"}}
    assert admit_intake_document(agreed).admitted


def test_a_partial_description_gives_hints_but_no_scope():
    text = (
        "See https://example.com/docs/page.html and src/a.py.\n\n## Acceptance criteria\n\n- Spaces are kept\n"
        "- Tests pass\n\n## Notes\n\n- not a criterion\n"
    )
    row = intake_report([ticket(description=text)])["tickets"][0]
    assert row["draft"]["successCriteria"] == ["Spaces are kept", "Tests pass"]
    assert (row["draft"]["scope"], row["mentioned_paths"]) == ([], ["src/a.py"])
    assert row["group"] == "criteria_and_paths"
    assert row["missing_in_draft"] == ["consent", "scope"]


def test_the_cut_start_of_an_issue_is_no_criterion():
    issue = "The parser loses\nspaces. " * 30
    cut = " ".join(issue.split())[:400].strip()
    whole = "x" * 500
    assert draft_document(ticket(description=issue, acceptance_criteria=[cut]))["successCriteria"] == []
    assert draft_document(ticket(description=whole, acceptance_criteria=[whole]))["successCriteria"] == [whole]


def test_an_empty_description_stays_empty():
    row = intake_report([ticket()])["tickets"][0]
    assert row["group"] == "neither"
    assert row["missing_in_draft"] == ["consent", "scope", "successCriteria"]


def test_groups_and_filters():
    report = intake_report([
        ticket(1, acceptance_criteria=["Done when green"]), ticket(2, description="Change src/b.py"), ticket(3),
        ticket(4, status="done"), ticket(5, execution={"queue": "other", "state": "ready"}),
        ticket(6, execution={"queue": "coding-agent", "state": "claimed"}),
        ticket(7, executor={"kind": "human", "mode": "manual", "handler": "human"}),
    ], queue="coding-agent")
    assert (report["ready"], report["refused"]) == (4, 3)
    assert report["groups"] == {"criteria_and_paths": 0, "criteria_only": 1, "paths_only": 1, "neither": 1}


def test_contradictions_and_unbounded_paths_stay_missing():
    draft = draft_document(ticket(labels=["repo:other/demo"], files=["src/a.py", "../secret"]))
    assert "repository" not in draft
    assert draft["scope"] == []
    unknown = draft_document(ticket(inputs={}, executor={"handler": "my-coding-agent", "mode": "automatic"}))
    assert "route" not in unknown


def test_a_stated_consent_is_never_copied():
    stated = {"goal": "Stated goal", "consent": {"status": "valid", "grantId": "old", "expiresAt": "2020-01-01T00:00:00Z"}}
    draft = draft_document(ticket(inputs={"autonomous_intake": stated}))
    assert (draft["goal"], draft["consent"]) == ("Stated goal", {"status": "missing"})


def test_drafts_are_private_and_never_overwritten(tmp_path):
    report = intake_report([ticket()])
    (path,) = write_drafts(report, tmp_path / "drafts")
    assert (path.name, path.stat().st_mode & 0o777) == ("PLF-1.json", 0o600)
    path.write_text("edited by the owner")
    with pytest.raises(ValueError, match="already exist"):
        write_drafts(report, tmp_path / "drafts")
    assert path.read_text() == "edited by the owner"
    with pytest.raises(ValueError, match="outside"):
        write_drafts(report, tmp_path / ".planfile" / "drafts")
    with pytest.raises(ValueError, match="file name"):
        write_drafts(intake_report([{**ticket(), "id": "../PLF-1"}]), tmp_path / "other")
    assert not (tmp_path / "other").exists()


def _store(root: Path) -> dict[str, str]:
    """Every file of the store except the parsed copies (*.fast.json) that any read may refresh."""
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (root / ".planfile").rglob("*") if path.is_file() and not path.name.endswith(".fast.json")
    }


def test_the_command_reads_a_store_and_a_file_without_changes(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    Planfile(str(project)).create_ticket(name="Manual work", execution=TicketExecution(queue="default", state="ready"))
    export = tmp_path / "tickets.json"
    export.write_text(json.dumps({"tickets": [ticket()]}))
    before, app, run = _store(project), _build_app(), CliRunner()
    result = run.invoke(app, ["ticket", "intake-report", "--project", str(project), "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["refused"] == 0
    result = run.invoke(app, ["ticket", "intake-report", "--from-json", str(export), "--drafts", str(tmp_path / "out")])
    assert result.exit_code == 0, result.output
    assert "refused by the gate: 1" in result.stdout
    assert json.loads((tmp_path / "out/PLF-1.json").read_text())["consent"] == {"status": "missing"}
    assert _store(project) == before
    export.write_text('{"tickets": "none"}')
    assert run.invoke(app, ["ticket", "intake-report", "--from-json", str(export)]).exit_code == 1


@pytest.mark.parametrize("payload", [[], {"items": []}, {"tickets": []}, {"tickets": [], "items": [ticket()]}])
def test_empty_exports_keep_the_selected_collection_empty(tmp_path, payload):
    export = tmp_path / "empty.json"
    export.write_text(json.dumps(payload), encoding="utf-8")
    result = CliRunner().invoke(_build_app(), ["ticket", "intake-report", "--from-json", str(export), "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == intake_report([])


@pytest.mark.parametrize("invalid", [None, False, {}, ""])
def test_invalid_tickets_do_not_fall_back_to_items_or_write_drafts(tmp_path, invalid):
    export = tmp_path / "invalid.json"
    export.write_text(json.dumps({"tickets": invalid, "items": [ticket()]}), encoding="utf-8")
    drafts = tmp_path / "drafts"
    result = CliRunner().invoke(
        _build_app(), ["ticket", "intake-report", "--from-json", str(export), "--drafts", str(drafts)]
    )
    assert result.exit_code == 1
    assert "Expected a JSON list" in result.output
    assert not drafts.exists()


def test_devos_format_json_reads_the_same_report_and_respects_the_queue(tmp_path):
    export = tmp_path / "tickets.json"
    rows = [ticket(), ticket(2, execution={"state": "ready", "queue": "other"})]
    export.write_text(json.dumps(rows), encoding="utf-8")
    app, run = _build_app(), CliRunner()
    cmd = ["ticket", "intake-report"]
    args = ["--queue", "coding-agent", "--from-json", str(export)]
    native = run.invoke(app, [*cmd, "--json", *args])
    devos = run.invoke(app, [*cmd, "--format", "json", *args])
    assert native.exit_code == devos.exit_code == 0, devos.output
    assert devos.stdout == native.stdout
    report = json.loads(devos.stdout)
    assert report["ready"] == report["refused"] == 1
    assert report["grants_consent"] is False
    assert report["tickets"][0]["ticket_id"] == "PLF-1"
    bad = run.invoke(app, [*cmd, "--format", "xml", "--drafts", str(tmp_path / "out"), *args])
    assert bad.exit_code == 2
    assert not (tmp_path / "out").exists()


def test_text_format_preserves_the_default_and_rejects_conflicting_options(tmp_path):
    export = tmp_path / "empty.json"
    export.write_text("[]", encoding="utf-8")
    app, run = _build_app(), CliRunner()
    cmd = ["ticket", "intake-report", "--from-json", str(export)]
    default = run.invoke(app, cmd)
    text = run.invoke(app, [*cmd, "--format", "text"])
    assert default.exit_code == text.exit_code == 0
    assert text.stdout == default.stdout
    assert run.invoke(app, [*cmd, "--format", "text", "--json"]).exit_code == 2
