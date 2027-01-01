"""Held autonomous tickets cannot enter execution, and intake JSON is strict (ticket-473)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
import typer
import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from planfile import Planfile, TicketExecution, autonomous_intake
from planfile.api import server as api_server
from planfile.autonomous_intake import (
    CANONICAL_INTAKE_SCHEMA,
    INVALID_DOCUMENT_STRUCTURE,
    AutonomousAdmissionError,
    StrictIntakeJsonError,
    admit_intake_document,
    strict_intake_json_loads,
)
from planfile.cli.groups.ticket import register_ticket_commands
from planfile.client import PlanfileClient
from planfile.core import ticket_radar as radar

VALID = {
    "schema": CANONICAL_INTAKE_SCHEMA,
    "repository": "semcod/planfile",
    "route": {"executor": "subactor-coding-agent", "operation": "code_implementation"},
    "goal": "Refuse execution of held tickets",
    "scope": ["planfile/autonomous_intake.py"],
    "successCriteria": ["A held ticket is never claimed"],
    "consent": {"status": "valid", "grantId": "grant-1"},
}
HELD = {key: VALID[key] for key in ("schema", "repository", "route", "goal")}
DUPLICATE = '{"goal": "first", ' + json.dumps(VALID)[1:]
NAN = json.dumps({**VALID, "note": float("nan")})


@pytest.fixture()
def pf(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PLANFILE_DISABLE_INDEX_MAINTENANCE", "1")
    # The queue filter switch must not open the execution gate.
    monkeypatch.setenv("PLANFILE_NO_AUTONOMY_FILTER", "1")
    monkeypatch.setattr(
        radar, "_bundle", Mock(side_effect=FileNotFoundError("optional producer absent"))
    )
    planfile = Planfile(str(tmp_path))
    planfile.store.init()
    monkeypatch.setattr(Planfile, "auto_discover", classmethod(lambda cls, *a, **k: planfile))
    monkeypatch.setattr(api_server, "get_planfile", lambda: planfile)
    return planfile


@pytest.fixture()
def cli():
    app = typer.Typer()
    register_ticket_commands(app)
    return lambda *args: CliRunner().invoke(app, ["ticket", *args])


def _create(pf, intake):
    return pf.create_ticket("Coding ticket", inputs={"autonomous_intake": intake})


def _snapshot(pf, ticket_id):
    return pf.get_ticket(ticket_id).model_dump(mode="json")


ENTRIES = {
    "claim": lambda pf, tid: pf.claim_ticket(tid, assigned_to="worker"),
    "claim_with_lease": lambda pf, tid: pf.claim_ticket_with_receipt(
        tid, assigned_to="worker", lease_seconds=60, run_id="run-1", idempotency_key="key-1"
    ),
    "start": lambda pf, tid: pf.start_ticket(tid, assigned_to="worker"),
    "status": lambda pf, tid: pf.update_ticket(tid, status="in_progress"),
    "running_state": lambda pf, tid: pf.update_ticket(
        tid, execution=TicketExecution(state="running")
    ),
}


@pytest.mark.parametrize("entry", ENTRIES)
def test_sdk_refuses_held_ticket_and_admits_it_after_correction(pf, entry) -> None:
    ticket = _create(pf, HELD)
    before = _snapshot(pf, ticket.id)
    assert before["execution"]["state"] == "waiting_input"

    with pytest.raises(AutonomousAdmissionError, match="^autonomous_intake:needs_input:"):
        ENTRIES[entry](pf, ticket.id)
    assert _snapshot(pf, ticket.id) == before
    assert pf.get_claim_receipt(ticket.id) is None

    corrected = pf.update_ticket(ticket.id, inputs={"autonomous_intake": VALID})
    assert corrected.id == ticket.id
    assert ENTRIES[entry](pf, ticket.id)


MARKERS = {
    "document_only": {},
    "label": {"labels": ["autonomous-coding"]},
    "executor": {
        "executor": {"kind": "agent", "mode": "automatic", "handler": "subactor-coding-agent"}
    },
}


def _drop_document_from_file(pf, ticket_id):
    """Do what 0.1.132 does on any change of ``inputs``: it does not know the document."""
    dropped = 0
    for path in (pf.store.base_dir / "sprints").rglob("*.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        ticket = (data["sprint"].get("tickets") or {}).get(ticket_id)
        if ticket:
            del ticket["inputs"]["autonomous_intake"]
            path.write_text(yaml.safe_dump(data), encoding="utf-8")
            dropped += 1
    assert dropped == 1


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("marker", MARKERS)
@pytest.mark.parametrize("document", [HELD, VALID], ids=["held", "admitted"])
def test_ticket_that_lost_its_document_stays_refused(pf, document, marker, entry) -> None:
    ticket = pf.create_ticket(
        "Coding ticket", inputs={"autonomous_intake": document}, **MARKERS[marker]
    )
    _drop_document_from_file(pf, ticket.id)
    stored = pf.get_ticket(ticket.id)
    assert stored.inputs.autonomous_intake is None
    assert stored.outputs.autonomous_admission is not None

    with pytest.raises(AutonomousAdmissionError, match="^autonomous_intake:"):
        ENTRIES[entry](pf, ticket.id)

    pf.update_ticket(ticket.id, inputs={"autonomous_intake": VALID})
    assert ENTRIES[entry](pf, ticket.id)


WAITING_NOTICE = (
    "Issue 'Fix the gate' declares no bounded acceptance; owner input is required "
    "before this envelope becomes plannable work."
)
NOT_EXECUTABLE = {
    "only_scope_missing": ({"scope": None}, "needs_input", ["MISSING_SCOPE"], True),
    "criterion_tbd": ({"successCriteria": ["TBD"]}, "needs_input", ["MISSING_SUCCESS_CRITERIA"], False),
    "criterion_waiting_notice": (
        {"successCriteria": [WAITING_NOTICE]}, "needs_input", ["MISSING_SUCCESS_CRITERIA"], False,
    ),
    "declared_missing_input": (
        {"missingInputs": [{"field": "successCriteria", "code": "MISSING_SUCCESS_CRITERIA"}]},
        "needs_input", ["MISSING_SUCCESS_CRITERIA"], False,
    ),
    "no_consent": ({"consent": None}, "needs_input", ["MISSING_CONSENT"], True),
    "consent_missing": ({"consent": {"status": "missing"}}, "needs_input", ["MISSING_CONSENT"], True),
    "consent_without_grant": ({"consent": {"status": "valid"}}, "needs_input", ["MISSING_CONSENT"], True),
    "no_scope_and_no_consent": (
        {"scope": None, "consent": None}, "needs_input", ["MISSING_CONSENT", "MISSING_SCOPE"], True,
    ),
    "consent_revoked": ({"consent": {"status": "revoked"}}, "rejected", ["REVOKED_CONSENT"], False),
    "consent_past_its_date": (
        {"consent": {"status": "valid", "grantId": "grant-1", "expiresAt": "2020-01-01T00:00:00Z"}},
        "rejected", ["EXPIRED_CONSENT"], False,
    ),
    "no_schema": ({"schema": None}, "rejected", ["MISSING_SCHEMA"], False),
    "unknown_field": ({"ticket_id": "PLF-001"}, "rejected", ["UNKNOWN_FIELD"], False),
}


@pytest.mark.parametrize("case", NOT_EXECUTABLE)
def test_contract_57_holds_are_refused_by_claim_and_start(pf, case) -> None:
    changes, decision, reasons, draft_plan = NOT_EXECUTABLE[case]
    document = {key: value for key, value in {**VALID, **changes}.items() if value is not None}
    ticket = _create(pf, document)
    record = ticket.outputs.autonomous_admission
    assert (record["decision"], record["reasons"]) == (decision, reasons)
    assert record["draft_plan_allowed"] is draft_plan
    for entry in ENTRIES.values():
        with pytest.raises(AutonomousAdmissionError):
            entry(pf, ticket.id)

    document = {**VALID, "consent": {"status": "valid", "grantId": "grant-1", "expiresAt": "2999-01-01T00:00:00Z"}}
    corrected = pf.update_ticket(ticket.id, inputs={"autonomous_intake": document})
    assert corrected.id == ticket.id
    assert corrected.outputs.autonomous_admission["draft_plan_allowed"] is True
    assert pf.start_ticket(ticket.id, assigned_to="worker")


def test_consent_that_expires_after_admission_stops_the_start(pf, monkeypatch) -> None:
    consent = {"status": "valid", "grantId": "grant-1", "expiresAt": "2999-01-01T00:00:00Z"}
    ticket = _create(pf, {**VALID, "consent": consent})
    assert ticket.outputs.autonomous_admission["admitted"] is True

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2999, 1, 2, tzinfo=tz)

    monkeypatch.setattr(autonomous_intake, "datetime", Later)
    with pytest.raises(AutonomousAdmissionError, match="EXPIRED_CONSENT"):
        pf.start_ticket(ticket.id, assigned_to="worker")


def test_correction_and_start_in_one_update_is_judged_on_the_corrected_document(pf) -> None:
    ticket = _create(pf, HELD)
    started = pf.update_ticket(
        ticket.id, inputs={"autonomous_intake": VALID}, status="in_progress"
    )
    assert started.outputs.autonomous_admission["admitted"] is True

    other = _create(pf, VALID)
    with pytest.raises(AutonomousAdmissionError):
        pf.update_ticket(other.id, inputs={"autonomous_intake": HELD}, status="in_progress")
    assert pf.get_ticket(other.id).outputs.autonomous_admission["admitted"] is True


def test_other_tickets_and_non_execution_updates_are_unaffected(pf) -> None:
    human = pf.create_ticket("Human task", labels=["actor:human"])
    assert pf.claim_ticket(human.id, assigned_to="person", lease_seconds=60)
    assert pf.start_ticket(human.id, assigned_to="person")

    held = _create(pf, HELD)
    assert pf.update_ticket(held.id, priority="high")
    assert pf.update_ticket(held.id, status="canceled")


def test_api_and_client_report_the_refusal(pf) -> None:
    ticket = _create(pf, HELD)
    before = _snapshot(pf, ticket.id)
    client = TestClient(api_server.app)
    url = f"/tickets/{ticket.id}"
    for response in (
        client.post(f"{url}/claim", json={"assigned_to": "worker", "lease_seconds": 60}),
        client.post(f"{url}/start", json={"assigned_to": "worker"}),
        client.patch(url, json={"status": "in_progress"}),
    ):
        assert response.status_code == 409, response.text
        assert response.json()["detail"].startswith("autonomous_intake:needs_input:")
    result = PlanfileClient(backend=pf).claim(ticket.id, assigned_to="worker")
    assert result.code == "invalid_transition"
    assert _snapshot(pf, ticket.id) == before


def _rejected_intake(pf):
    ticket = pf.create_ticket(
        "Correct the intake",
        executor={"kind": "autonomous_coding", "mode": "automatic", "handler": "subactor-coding-agent"},
        inputs={"prompt": "keep this", "autonomous_intake": {**VALID, **VALID["route"]}},
        sync={"github": {"repository": "semcod/planfile", "id": "42"}},
        labels=["triaged"],
    )
    assert "UNKNOWN_FIELD" in ticket.outputs.autonomous_admission["reasons"]
    return ticket


def _replace(cli, ticket_id, document):
    return cli(
        "update", ticket_id, "--autonomous-intake", json.dumps(document),
        "--replace-autonomous-intake",
    )


def test_cli_intake_correction_preserves_the_ticket_on_replay(pf, cli) -> None:
    ticket = _rejected_intake(pf)
    for _ in range(2):
        result = _replace(cli, ticket.id, VALID)
        assert result.exit_code == 0, result.output
        saved = pf.get_ticket(ticket.id)
        assert saved.inputs.autonomous_intake == VALID
        assert saved.inputs.prompt == ticket.inputs.prompt
        assert saved.outputs.notes == ticket.outputs.notes
        assert saved.sync == ticket.sync
        assert saved.executor == ticket.executor
        assert saved.labels == ticket.labels
        admission = saved.outputs.autonomous_admission
        assert admission["admitted"] is True
        assert admission["admission_count"] == 1
        assert admission["revision"] == 2
        assert saved.execution.state == "pending"


@pytest.mark.parametrize("replace", [True, False], ids=["replace", "patch"])
def test_cli_intake_update_rejects_a_concurrent_edit(pf, cli, monkeypatch, replace) -> None:
    ticket = _rejected_intake(pf)
    update = pf.update_ticket
    concurrent = {}

    def race(ticket_id, **kwargs):
        # Commit a second writer's edit between the CLI read and the store lock.
        inputs = ticket.inputs.model_dump(mode="json")
        update(ticket_id, inputs={**inputs, "prompt": "newer instructions"})
        concurrent.update(_snapshot(pf, ticket_id))
        return update(ticket_id, **kwargs)

    monkeypatch.setattr(pf, "update_ticket", race)
    if replace:
        result = _replace(cli, ticket.id, VALID)
    else:
        result = cli("update", ticket.id, "--autonomous-intake", json.dumps({"goal": "new goal"}))
    assert result.exit_code == 1, result.output
    assert "changed" in result.output
    assert _snapshot(pf, ticket.id) == concurrent


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        ({k: v for k, v in VALID.items() if k != "consent"}, "MISSING_CONSENT"),
        ({**VALID, "consent": {"status": "revoked", "grantId": "grant-1"}}, "REVOKED_CONSENT"),
        ({**VALID, "unexpected": True}, "UNKNOWN_FIELD"),
        ({**VALID, "route": {**VALID["route"], "operation": "other"}}, "UNSUPPORTED_OPERATION"),
    ],
)
def test_cli_intake_replacement_still_requires_admission(pf, cli, document, reason) -> None:
    ticket = _rejected_intake(pf)
    result = _replace(cli, ticket.id, document)
    assert result.exit_code == 0, result.output
    saved = pf.get_ticket(ticket.id)
    admission = saved.outputs.autonomous_admission
    assert admission["admitted"] is False
    assert reason in admission["reasons"]
    assert admission["admission_count"] == 0
    assert saved.execution.assigned_to is None


def test_cli_reports_the_refusal(pf, cli) -> None:
    ticket = _create(pf, HELD)
    before = _snapshot(pf, ticket.id)
    for args in (
        ("claim", ticket.id),
        ("start", ticket.id),
        ("update", ticket.id, "--status", "in_progress"),
    ):
        result = cli(*args)
        assert result.exit_code == 1, result.output
        assert "autonomous_intake:needs_input" in result.output
    assert _snapshot(pf, ticket.id) == before


@pytest.mark.parametrize("raw", [DUPLICATE, NAN, '{"a": 1e999}', "[" * 66 + "]" * 66, "{"])
def test_strict_loader_refuses_ambiguous_json(raw) -> None:
    with pytest.raises(StrictIntakeJsonError):
        strict_intake_json_loads(raw)


def test_strict_loader_and_checker_accept_a_valid_document() -> None:
    document = strict_intake_json_loads(json.dumps({**VALID, "ticketId": "PLF-1", "revision": 1}))
    assert admit_intake_document(document).admitted is True


@pytest.mark.parametrize("value", [float("nan"), float("inf"), [{"x": float("-inf")}]])
def test_checker_rejects_non_finite_numbers(value) -> None:
    decision = admit_intake_document({**VALID, "ticketId": "PLF-1", "revision": 1, "note": value})
    assert decision.admitted is False
    assert decision.reasons == (INVALID_DOCUMENT_STRUCTURE,)


@pytest.mark.parametrize("raw", [DUPLICATE, NAN])
def test_cli_create_and_update_refuse_ambiguous_json(pf, cli, raw) -> None:
    count = len(pf.list_tickets())
    assert cli("create", "Ambiguous", "--autonomous-intake", raw).exit_code == 2
    assert len(pf.list_tickets()) == count

    ticket = _create(pf, HELD)
    before = _snapshot(pf, ticket.id)
    assert cli("update", ticket.id, "--autonomous-intake", raw).exit_code == 2
    assert _snapshot(pf, ticket.id) == before


@pytest.mark.parametrize("raw", [DUPLICATE, NAN])
def test_api_refuses_ambiguous_intake_only(pf, raw) -> None:
    client = TestClient(api_server.app)
    headers = {"content-type": "application/json"}
    ticket = _create(pf, HELD)
    before = _snapshot(pf, ticket.id)
    body = '{"name": "Ambiguous", "inputs": {"autonomous_intake": ' + raw + "}}"
    created = client.post("/tickets", content=body, headers=headers)
    patched = client.patch(
        f"/tickets/{ticket.id}",
        content='{"inputs": {"autonomous_intake": ' + raw + "}}",
        headers=headers,
    )
    for response in (created, patched):
        assert response.status_code == 422, response.text
        assert "invalid_autonomous_intake_json" in response.text
    assert _snapshot(pf, ticket.id) == before

    plain = client.post("/tickets", content='{"name": "a", "name": "b"}', headers=headers)
    assert plain.status_code == 201, plain.text
