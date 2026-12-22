"""One-ticket HTTP readback of durable, revision-bound GitHub evidence."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from planfile import Planfile
from planfile.api import server
from planfile.sync.receipts import publish_intent, record_receipt
from planfile.sync.retry import RetryQueue


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("PLANFILE_DISABLE_INDEX_MAINTENANCE", "1")
    pf = Planfile(tmp_path)
    pf.store.init()
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    monkeypatch.setattr(server, "_run_ticket_auto_sync", lambda *_args: None)
    return pf, TestClient(server.app)


def create(client, key="archive-absence"):
    reply = client.post("/tickets", json={
        "name": "Archive source is missing", "dedupe_key": key, "auto_sync": False,
        "labels": ["repository:acme/app"], "integration": ["github"],
    })
    assert reply.status_code in {200, 201}, reply.text
    return reply.json()["id"]


def endpoint(ticket_id):
    return f"/tickets/{ticket_id}/sync/github"


def publish(pf, ticket_id, *, repository="acme/app", remote_id="99",
            url="https://github.com/acme/app/issues/99"):
    ticket = pf.get_ticket(ticket_id).model_dump(mode="json")
    intent = publish_intent(ticket_id, ticket, "github", repository)
    record, _ = record_receipt(
        pf.store.base_dir, intent, operation="create", outcome="succeeded",
        remote_id=remote_id, remote_url=url, remote_key=f"{repository}#{remote_id}",
    )
    return record


def test_repeated_create_and_verified_receipt_readback(project):
    pf, client = project
    ticket_id = create(client)
    assert create(client) == ticket_id
    url = endpoint(ticket_id)

    initial = client.get(url)
    assert initial.json()["state"] == "unconfirmed"
    assert initial.headers["Cache-Control"].startswith("no-store")
    assert not RetryQueue(pf.store.base_dir).path.exists()
    assert "url" not in initial.json()

    receipt = publish(pf, ticket_id)
    status = client.get(url, params={
        "dedupe_key": "archive-absence", "expected_repository": "Acme/App",
        "expected_digest": receipt["payload_digest"],
    })
    assert status.status_code == 200
    assert status.json()["state"] == "published"
    assert status.json()["receipt_id"] == receipt["receipt_id"]
    assert status.json()["url"] == "https://github.com/acme/app/issues/99"
    assert not RetryQueue(pf.store.base_dir).path.exists()


def test_stale_success_and_other_repository_are_not_current_proof(project):
    pf, client = project
    ticket_id = create(client)
    old = publish(pf, ticket_id)
    assert pf.update_ticket(ticket_id, description="Changed incident evidence")
    publish(pf, ticket_id, repository="other/app", url="https://github.com/other/app/issues/99")
    status = client.get(endpoint(ticket_id))
    assert status.json()["state"] == "unconfirmed"
    assert status.json()["payload_digest"] != old["payload_digest"]
    assert "url" not in status.json()
    assert client.get(endpoint(ticket_id), params={"expected_digest": old["payload_digest"]}).status_code == 409
    assert client.get(endpoint(ticket_id), params={"expected_repository": "other/app"}).status_code == 404
    assert client.get(endpoint(ticket_id), params={"dedupe_key": "other"}).status_code == 404


def test_readback_retains_provider_cooldown_without_running_retry(project):
    pf, client = project
    ticket_id = create(client)
    queue = RetryQueue(pf.store.base_dir)
    ticket = pf.get_ticket(ticket_id).model_dump(mode="json")
    queue.enqueue("acme/app", ticket_id, ticket, now=1000)
    assert client.get(endpoint(ticket_id)).json()["state"] == "queued"

    job = queue.claim(repository="acme/app", ticket_id=ticket_id, now=1000)
    running = client.get(endpoint(ticket_id)).json()
    assert running["state"] == "sending"
    assert running["next_attempt_at"] == job["lease_until"]
    assert "worker_token" not in running

    assert queue.finish(job, error="GithubRateLimitError", retry_after=160, now=1001)
    queue.pause("acme/app", delay=300, now=1001)

    persisted = queue.path.read_bytes()
    status = client.get(endpoint(ticket_id)).json()
    assert status["state"] == "retry_pending"
    assert status["error_code"] == "GithubRateLimitError"
    assert status["next_attempt_at"] == 1301
    assert queue.path.read_bytes() == persisted


@pytest.mark.parametrize("url", [
    "https://unrelated.example/acme/app/issues/99",
    "https://github.com/acme/another/issues/99",
    "https://github.com/acme/app/pull/99",
])
def test_success_without_verified_issue_identity_does_not_expose_url(project, url):
    pf, client = project
    ticket_id = create(client)
    publish(pf, ticket_id, url=url)
    status = client.get(endpoint(ticket_id))
    assert status.json()["state"] == "unconfirmed"
    assert "url" not in status.json()


def test_distinguishes_local_imported_and_unconfigured_tickets(project):
    pf, client = project
    for ticket, state in [
        (pf.create_ticket("Local only", integration=[]), "local_only"),
        (pf.create_ticket("Imported", labels=["github-issue-ingest:v1"]), "imported"),
        (pf.create_ticket("Missing target", integration=["github"]), "not_configured"),
    ]:
        assert client.get(endpoint(ticket.id)).json()["state"] == state


def test_publication_status_reports_store_issue_revision_and_direction(project):
    from planfile.core.claim_receipts import authoritative_store_identity

    pf, client = project
    store_id = authoritative_store_identity(pf.store)

    outbound_id = create(client, key="pub-identity-out")
    pf.update_ticket(
        outbound_id,
        sync={"github": {"id": "330", "key": "acme/app#330", "url": "https://github.com/acme/app/issues/330"}},
    )
    out_status = client.get(endpoint(outbound_id)).json()
    assert out_status["store_identity"] == store_id
    assert out_status["repository"] == "acme/app"
    assert out_status["issue_number"] == 330
    assert out_status["revision"] == pf.get_ticket(outbound_id).updated_at.isoformat()
    assert out_status["sync_direction"] == "outbound"

    inbound = pf.create_ticket("Inbound", labels=["github-issue-ingest:v1"])
    in_status = client.get(endpoint(inbound.id)).json()
    assert in_status["store_identity"] == store_id
    assert in_status["sync_direction"] == "inbound"

    local = pf.create_ticket("Local", integration=[])
    assert client.get(endpoint(local.id)).json()["sync_direction"] == "none"

    pr_bound_id = create(client, key="pub-identity-pr")
    pf.update_ticket(
        pr_bound_id,
        sync={"github": {"id": "99", "url": "https://github.com/acme/app/pull/99"}},
    )
    pr_status = client.get(endpoint(pr_bound_id)).json()
    assert pr_status["issue_number"] is None
    assert "url" not in pr_status
