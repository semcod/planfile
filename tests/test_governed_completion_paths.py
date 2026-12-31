"""ticket-504: every HTTP path that closes a governed ticket needs its receipt.

ticket-505: no generic update releases a ticket from its process envelope.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from planfile import Planfile, TicketInputs
from planfile.api import server

WHO = {"actor": "bot:test", "reason": "Close the ticket."}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    pf = Planfile(str(tmp_path))
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    return pf, TestClient(server.app), str(tmp_path)


def governed(pf):
    return pf.create_ticket(
        name="Governed process",
        labels=["process-envelope:v2"],
        inputs=TicketInputs(
            process_manifest={
                "schema": "subactor.process-envelope.v2",
                "reason": "Governed test",
                "requested_by": "bot:test",
                "definitions": {"aql": [{}], "eql": [{}], "oql": [{}], "uri": [{}]},
            }
        ),
    )


def receipt(for_ticket, **over):
    return {
        "schema": "subactor.completion-receipt.v1",
        "ticket_id": for_ticket,
        "outcome": "succeeded",
        "actor": "bot:test",
        "reason": "Expected state was observed.",
        "eql": [{"id": "expected-state", "passed": True}],
        **over,
    }


@pytest.fixture()
def valid_uris(monkeypatch):
    # The URI set is a separate rule of the envelope with its own tests.
    monkeypatch.setattr(server, "_validate_process_envelope", lambda *a, **k: None)


@pytest.mark.parametrize("status", ["done", "closed", "Completed", " resolved "])
def test_patch_refuses_to_close_without_a_receipt(env, valid_uris, status):
    pf, client, _ = env
    ticket = governed(pf)
    response = client.patch(f"/tickets/{ticket.id}", json={"status": status, **WHO})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "completion_receipt_required"
    assert pf.get_ticket(ticket.id).status == "open"


def test_update_if_current_refuses_to_close_without_a_receipt(env, valid_uris):
    pf, client, _ = env
    ticket = governed(pf)
    revision = client.get(f"/tickets/{ticket.id}").json()["updated_at"]
    response = client.post(
        f"/tickets/{ticket.id}/update-if-current",
        json={"status": "done", "expected_updated_at": revision, **WHO},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "completion_receipt_required"
    assert pf.get_ticket(ticket.id).status == "open"


def test_patch_without_the_store_lock_applies_the_same_rule(env, valid_uris, monkeypatch):
    pf, client, _ = env
    ticket = governed(pf)
    monkeypatch.setattr(pf, "update_ticket", pf.update_ticket)  # selects the fallback branch
    response = client.patch(f"/tickets/{ticket.id}", json={"status": "done", **WHO})
    assert response.status_code == 409, response.text
    assert pf.get_ticket(ticket.id).status == "open"


@pytest.mark.parametrize(
    ("over", "code"),
    [({"ticket_id": "PLF-999"}, 422), ({"eql": [{"passed": False}]}, 409), ({"outcome": "failed"}, 422)],
)
def test_patch_refuses_an_invalid_receipt(env, valid_uris, over, code):
    pf, client, _ = env
    ticket = governed(pf)
    body = {"status": "done", "outputs": {"completion_receipt": receipt(ticket.id, **over)}, **WHO}
    assert client.patch(f"/tickets/{ticket.id}", json=body).status_code == code
    assert pf.get_ticket(ticket.id).status == "open"


def test_patch_accepts_a_receipt_sent_with_the_update_or_stored_before(env, valid_uris):
    pf, client, _ = env
    sent, stored = governed(pf), governed(pf)
    outputs = {"completion_receipt": receipt(sent.id)}
    response = client.patch(f"/tickets/{sent.id}", json={"status": "done", "outputs": outputs, **WHO})
    assert response.status_code == 200, response.text
    assert response.json()["outputs"]["completion_receipt"]["ticket_id"] == sent.id

    outputs = {"completion_receipt": receipt(stored.id)}
    assert client.patch(f"/tickets/{stored.id}", json={"outputs": outputs, **WHO}).status_code == 200
    # Sending other outputs must not hide the stored receipt.
    body = {"status": "done", "outputs": {"notes": ["Checked."]}, **WHO}
    assert client.patch(f"/tickets/{stored.id}", json=body).status_code == 200
    # A cleared receipt is no receipt.
    cleared = governed(pf)
    pf.update_ticket(cleared.id, outputs={"completion_receipt": receipt(cleared.id)})
    body = {"status": "done", "outputs": {"completion_receipt": None}, **WHO}
    assert client.patch(f"/tickets/{cleared.id}", json=body).status_code == 409


@pytest.mark.parametrize("command", ["done {id}", "update ticket {id} status=done", "update ticket {id} status=closed"])
def test_dsl_refuses_to_close_without_a_receipt(env, command):
    pf, client, root = env
    ticket, plain = governed(pf), pf.create_ticket(name="Plain")
    response = client.post("/dsl", json={"command": command.format(id=ticket.id), "project_path": root}).json()
    assert response["ok"] is False and "completion_receipt_required" in response["error"]
    assert pf.get_ticket(ticket.id).status == "open"
    response = client.post("/dsl", json={"command": command.format(id=plain.id), "project_path": root}).json()
    assert response["ok"] is True, response


def test_assistant_refuses_to_close_without_a_receipt(env):
    pf, client, root = env
    ticket, plain = governed(pf), pf.create_ticket(name="Plain")
    body = {"action": "done", "project_path": root}
    refused = client.post("/api/assistant/execute", json={**body, "ticket_id": ticket.id})
    assert refused.status_code == 409, refused.text
    assert pf.get_ticket(ticket.id).status == "open"
    assert client.post("/api/assistant/execute", json={**body, "ticket_id": plain.id}).status_code == 200
    assert client.post("/api/assistant/execute", json={**body, "ticket_id": "PLF-999"}).status_code == 404


def test_other_updates_and_plain_tickets_keep_working(env, valid_uris):
    pf, client, _ = env
    ticket, plain = governed(pf), pf.create_ticket(name="Plain")
    for change in ({"priority": "high"}, {"status": "in_progress"}, {"status": "canceled"}):
        assert client.patch(f"/tickets/{ticket.id}", json={**change, **WHO}).status_code == 200
    assert client.patch(f"/tickets/{plain.id}", json={"status": "done"}).status_code == 200


DROP = {"labels": [], "inputs": {"process_manifest": None}}


def is_governed(pf, ticket_id):
    return server._requires_completion_receipt(pf.get_ticket(ticket_id))


@pytest.mark.parametrize(
    "change",
    [
        DROP,
        {**DROP, "status": "canceled"},
        {"labels": ["other"], "inputs": {"process_manifest": {"schema": "other/v1"}}},
    ],
)
@pytest.mark.parametrize("path", ["locked", "fallback", "if-current"])
def test_generic_update_cannot_remove_the_envelope(env, monkeypatch, change, path):
    pf, client, _ = env
    ticket = governed(pf)
    if path == "fallback":
        monkeypatch.setattr(pf, "update_ticket", pf.update_ticket)
    if path == "if-current":
        revision = client.get(f"/tickets/{ticket.id}").json()["updated_at"]
        response = client.post(
            f"/tickets/{ticket.id}/update-if-current",
            json={**change, "expected_updated_at": revision, **WHO},
        )
    else:
        response = client.patch(f"/tickets/{ticket.id}", json={**change, **WHO})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "process_envelope_removal_refused"
    assert is_governed(pf, ticket.id) and pf.get_ticket(ticket.id).status == "open"


def test_dsl_cannot_remove_the_envelope_label(env):
    pf, client, root = env
    ticket = pf.create_ticket(name="Label only", labels=["process-envelope:v2"])
    command = f"update ticket {ticket.id} labels=other"
    response = client.post("/dsl", json={"command": command, "project_path": root}).json()
    assert response["ok"] is False and "process_envelope_removal_refused" in response["error"]
    assert is_governed(pf, ticket.id)


def test_labels_and_manifest_of_a_governed_ticket_stay_editable(env, valid_uris):
    pf, client, _ = env
    ticket = governed(pf)
    manifest = {**ticket.inputs.process_manifest, "reason": "Corrected."}
    for change in (
        {"labels": ["process-envelope:v2", "extra"]},
        {"inputs": {"process_manifest": manifest}},
        {"inputs": {"uri_processes": []}},  # a partial section keeps the stored manifest
        {"status": "canceled"},
    ):
        response = client.patch(f"/tickets/{ticket.id}", json={**change, **WHO})
        assert response.status_code == 200, response.text
    stored = pf.get_ticket(ticket.id)
    assert stored.inputs.process_manifest["reason"] == "Corrected." and "extra" in stored.labels


def test_a_plain_ticket_may_change_labels_and_inputs(env):
    pf, client, _ = env
    plain = pf.create_ticket(name="Plain", labels=["a"])
    assert client.patch(f"/tickets/{plain.id}", json=DROP).status_code == 200
