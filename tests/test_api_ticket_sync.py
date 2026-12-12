"""API ticket creation publishes to configured integrations by default (ticket-374)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from planfile import Planfile
from planfile.api import server as api_server
from planfile.integrations.config import IntegrationConfig
from planfile.sync.auto import run_auto_sync, ticket_repository


def _project(tmp_path, monkeypatch, *, repository: str | None = "acme/app"):
    monkeypatch.setenv("PLANFILE_DISABLE_INDEX_MAINTENANCE", "1")
    pf = Planfile(tmp_path)
    pf.store.init()
    if repository is not None:
        (tmp_path / ".planfile" / "integrations.oql.planfile.yaml").write_text(
            f"integrations:\n  github:\n    repo: {repository}\n",
            encoding="utf-8",
        )
    monkeypatch.setattr(api_server, "get_planfile", lambda: pf)
    return pf


def _client(tmp_path, monkeypatch, *, repository: str | None = "acme/app"):
    pf = _project(tmp_path, monkeypatch, repository=repository)
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        api_server,
        "_run_ticket_auto_sync",
        lambda project_dir, ticket_id: calls.append((project_dir, ticket_id)),
    )
    return TestClient(api_server.app), pf, calls


def test_create_schedules_github_sync_by_default(tmp_path, monkeypatch):
    client, pf, calls = _client(tmp_path, monkeypatch)

    response = client.post(
        "/tickets",
        json={"name": "Publish on create", "labels": ["repository:acme/app"]},
    )

    assert response.status_code == 201, response.text
    ticket = response.json()
    assert ticket["integration"] == ["github"]
    assert response.headers["X-Planfile-Auto-Sync"] == "scheduled"
    assert response.headers["X-Planfile-Auto-Sync-Targets"] == "github"
    assert calls == [(str(tmp_path), ticket["id"])]
    assert pf.get_ticket(ticket["id"]).integration == ["github"]


def test_create_without_configured_integration_stays_local(tmp_path, monkeypatch):
    client, _, calls = _client(tmp_path, monkeypatch, repository=None)

    response = client.post("/tickets", json={"name": "Local only"})

    assert response.status_code == 201, response.text
    assert response.headers["X-Planfile-Auto-Sync"] == "local-only"
    assert calls == []


def test_repository_label_enables_github_without_project_config(tmp_path, monkeypatch):
    client, _, calls = _client(tmp_path, monkeypatch, repository=None)

    response = client.post(
        "/tickets",
        json={"name": "Label route", "labels": ["repository:acme/app"]},
    )

    assert response.status_code == 201, response.text
    assert response.json()["integration"] == ["github"]
    assert response.headers["X-Planfile-Auto-Sync"] == "scheduled"
    assert calls and calls[0][1] == response.json()["id"]


def test_auto_sync_false_skips_remote_publication(tmp_path, monkeypatch):
    client, _, calls = _client(tmp_path, monkeypatch)

    response = client.post(
        "/tickets",
        json={"name": "No remote", "auto_sync": False},
    )

    assert response.status_code == 201, response.text
    assert response.headers["X-Planfile-Auto-Sync"] == "disabled"
    assert calls == []


def test_ingested_ticket_is_not_republished(tmp_path, monkeypatch):
    client, _, calls = _client(tmp_path, monkeypatch)

    response = client.post(
        "/tickets",
        json={"name": "From GitHub", "labels": ["github-issue-ingest:v1"]},
    )

    assert response.status_code == 201, response.text
    assert response.headers["X-Planfile-Auto-Sync"] == "already-mapped"
    assert calls == []


def test_explicit_integration_overrides_the_project_default(tmp_path, monkeypatch):
    client, _, calls = _client(tmp_path, monkeypatch)

    response = client.post(
        "/tickets",
        json={"name": "Explicit route", "integration": ["github"]},
    )

    assert response.status_code == 201, response.text
    assert response.headers["X-Planfile-Auto-Sync"] == "scheduled"
    assert calls and calls[0][1] == response.json()["id"]


def test_ticket_repository_prefers_labels_and_mapping():
    assert ticket_repository({"labels": ["github-repository:acme/app"]}) == "acme/app"
    assert ticket_repository({"labels": ["repository:acme/app"]}) == "acme/app"
    assert (
        ticket_repository({"sync": {"github": {"url": "https://github.com/acme/app/issues/7"}}})
        == "acme/app"
    )
    assert ticket_repository({"labels": ["repository:not-a-repo"]}) is None


class FakeBackend:
    config = {"repo": "acme/app"}

    def __init__(self):
        self.created: list[dict] = []

    def create_ticket(self, payload):
        self.created.append(payload)
        return SimpleNamespace(
            id="42",
            url="https://github.com/acme/app/issues/42",
            key="acme/app#42",
        )


def test_run_auto_sync_publishes_and_records_mapping(tmp_path, monkeypatch):
    pf = Planfile(tmp_path)
    pf.store.init()
    (tmp_path / ".planfile" / "integrations.oql.planfile.yaml").write_text(
        "integrations:\n  github:\n    repo: acme/app\n",
        encoding="utf-8",
    )
    ticket = pf.create_ticket(
        "Publish me",
        labels=["repository:acme/app"],
        integration=["github"],
    )
    backend = FakeBackend()
    monkeypatch.setattr(
        IntegrationConfig,
        "get_integration_backend",
        lambda self, name: backend,
    )

    report = run_auto_sync(tmp_path, ticket.id)

    assert report["integrations"][0]["state"] == "succeeded"
    assert backend.created and backend.created[0]["name"] == "Publish me"
    stored = pf.get_ticket(ticket.id)
    assert stored.sync["github"]["id"] == "42"
    receipt = tmp_path / ".planfile" / "sync" / "github.receipts.jsonl"
    assert json.loads(receipt.read_text(encoding="utf-8").splitlines()[0])["outcome"] == "succeeded"


def test_run_auto_sync_retains_ticket_when_provider_fails(tmp_path, monkeypatch):
    pf = Planfile(tmp_path)
    pf.store.init()
    (tmp_path / ".planfile" / "integrations.oql.planfile.yaml").write_text(
        "integrations:\n  github:\n    repo: acme/app\n",
        encoding="utf-8",
    )
    ticket = pf.create_ticket(
        "Provider failure",
        labels=["repository:acme/app"],
        integration=["github"],
    )
    monkeypatch.setattr(
        IntegrationConfig,
        "get_integration_backend",
        lambda self, name: type(
            "BrokenBackend",
            (),
            {
                "config": {"repo": "acme/app"},
                "create_ticket": lambda self, payload: (_ for _ in ()).throw(
                    RuntimeError("provider unavailable")
                ),
            },
        )(),
    )

    report = run_auto_sync(tmp_path, ticket.id)

    assert pf.get_ticket(ticket.id) is not None
    assert report["integrations"][0]["state"] == "failed"
