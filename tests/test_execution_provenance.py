import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from planfile import Planfile
from planfile.api import server
from planfile.core.models.ticket import TicketRunEvent
from planfile.urtlog_bridge import publish_execution_observation, record_execution_observation


def observation(event_id, kind, **fields):
    return {
        "event_id": event_id,
        "run_id": "run-1",
        "session_id": "session-1",
        "actor": "agent:cline",
        "occurred_at": "2026-12-12T09:00:00Z",
        "kind": kind,
        **fields,
    }


@pytest.mark.parametrize("sharded", [False, True])
def test_events_survive_completion_and_reload_without_changing_cas(tmp_path, monkeypatch, sharded):
    monkeypatch.delenv("PLANFILE_URIBUS_URL", raising=False)
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket("Review the release", hardness="M", outputs={"result": "draft"})
    ticket = pf.start_ticket(ticket.id, assigned_to="agent:cline")
    if sharded:
        pf.store.migrate_to_sharded_yaml()
    started = TicketRunEvent.model_validate(observation(
        "start-1", "started", hardness="M",
        runtime={"harness": "cline", "provider": "openai", "model": "gpt-6", "reasoning_effort": "high"},
    ))
    receipt = record_execution_observation(pf, ticket.id, started)
    assert receipt["recorded"]
    assert receipt["uribus"]["status"] == "pending"
    assert not record_execution_observation(pf, ticket.id, started)["recorded"]
    with pytest.raises(ValueError, match="evidence_idempotency_conflict"):
        record_execution_observation(pf, ticket.id, started.model_copy(update={"hardness": "L"}))

    related = TicketRunEvent.model_validate(observation(
        "link-1", "ticket_linked", caused_by=started.event_id,
        related_ticket={"repository": "subactor/onedev-agent", "ticket_id": "1346",
                        "system": "github", "relation": "spawned_dependency"},
    ))
    record_execution_observation(pf, ticket.id, related)
    done = pf.complete_ticket(ticket.id, result="shipped", expected_updated_at=ticket.updated_at.isoformat())
    assert done is not None
    replayed = Planfile(str(tmp_path)).get_ticket(ticket.id)
    assert replayed.outputs.result == "shipped"
    assert replayed.hardness == "M"
    assert replayed.execution_events == [started, related]
    assert replayed.blocked_by == []


def test_http_records_hardness_and_rejects_malformed_observations(tmp_path, monkeypatch):
    pf = Planfile(str(tmp_path))
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    client = TestClient(server.app)
    created = client.post("/tickets", json={"name": "Audit change", "hardness": "S"})
    assert created.status_code == 201
    body = created.json()
    assert body["hardness"] == "S"
    assert body.get("execution_events") is None
    path = f"/tickets/{body['id']}/execution-events"
    assert client.post(path, json=observation("x", "started")).status_code == 422
    assert client.post(path, json=observation("x", "log", raw_log="forbidden")).status_code == 422
    finished = observation("finish-1", "finished", outcome="blocked")
    assert client.post(path, json=finished).json()["recorded"]
    assert not client.post(path, json=finished).json()["recorded"]
    assert client.post(path, json={**finished, "outcome": "failed"}).status_code == 409
    assert client.get(f"/tickets/{body['id']}").json()["execution_events"][0]["outcome"] == "blocked"
    follow_up = client.post("/tickets", json={
        "name": "Correct the trust profile",
        "source": {"tool": "codex", "run_origin": {
            "repository": "semcod/planfile", "ticket_id": body["id"], "relation": "escalation",
            "run_id": "run-1", "session_id": "session-1", "caused_by": "finish-1",
        }},
    })
    assert follow_up.status_code == 201
    assert follow_up.json()["source"]["run_origin"]["ticket_id"] == body["id"]


def test_uribus_projection_uses_stable_id_and_returned_plan_log_ids(monkeypatch):
    calls = []

    class Connection:
        def __init__(self, host, port, **kwargs):
            assert (host, port) == ("127.0.0.1", 18799)

        def request(self, method, path, body, *, headers):
            calls.append((method, path, json.loads(body)))

        def getresponse(self):
            return SimpleNamespace(
                status=200, read=lambda _: b'{"ok": true, "plan_event_id": "p1", "log_event_id": "l1"}',
            )

        def close(self):
            pass

    monkeypatch.setattr("planfile.urtlog_bridge.HTTPConnection", Connection)
    monkeypatch.setenv("PLANFILE_URIBUS_URL", "http://127.0.0.1:18799")
    event = TicketRunEvent.model_validate(observation(
        "plan-1", "plan", artifact={"urn": "urn:planfile:plan:plan-1", "sha256": "a" * 64}
    ))
    expected = {"status": "delivered", "plan_event_id": "p1", "log_event_id": "l1"}
    assert publish_execution_observation("semcod/planfile", "PLF-1", event) == expected
    assert publish_execution_observation("semcod/planfile", "PLF-1", event) == expected
    assert calls[0] == calls[1]
    method, path, request = calls[0]
    assert (method, path, request["uri"]) == ("POST", "/v1/uribus/call", "proc://uribus/sensor/publish")
    assert request["arguments"]["evaluate_triggers"] is False
    assert request["arguments"]["readings"]["ticket_urn"] == "urn:planfile:ticket:semcod:planfile:PLF-1"


def test_execution_state_aliases_are_canonical():
    from planfile.core.models.ticket import TicketExecution

    cases = {
        "in_progress": "running",
        "in-progress": "running",
        "active": "running",
        "working": "running",
        "assigned": "claimed",
        "queued": "ready",
        "completed": "done",
        "succeeded": "done",
        "cancelled": "canceled",
        "error": "failed",
        "waiting-for-input": "waiting_input",
        "waiting_for_dependency": "waiting_dependency",
        "mystery_state": "mystery_state",
        "": "pending",
        "running": "running",
    }
    for raw, expected in cases.items():
        assert TicketExecution(state=raw).state == expected
