# SPDX-License-Identifier: Apache-2.0
"""API tests for store_identity in /health and cross-store transition preflight."""

from __future__ import annotations

import asyncio
import hashlib

from fastapi.testclient import TestClient

from planfile import Planfile, server_common
from planfile.api import server
from planfile.core.claim_receipts import authoritative_store_identity
from planfile.store_identity_contract import verify_store_transition_receipt

FOREIGN_STORE = "63569b31ab5b1155"
SHA_SOURCE = hashlib.sha256(b"oai-001-local-source").hexdigest()
SHA_OTHER = hashlib.sha256(b"unrelated-central-ticket").hexdigest()


def test_health_exposes_store_identity_header_capabilities_and_schemas(
    tmp_path, monkeypatch
) -> None:
    pf = Planfile(str(tmp_path))
    expected_store_id = authoritative_store_identity(pf.store)
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    client = TestClient(server.app)

    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["store_identity"] == expected_store_id
    assert len(expected_store_id) == 16
    assert resp.headers["X-Planfile-Store-Identity"] == expected_store_id
    assert "store_identity.health.v1" in body["capabilities"]
    assert "store_identity.transition_preflight.v1" in body["capabilities"]
    assert body["schema_versions"]["store_ticket_identity"] == "planfile.store-ticket-identity/v1"
    assert body["schema_versions"]["store_transition_receipt"] == "planfile.store-transition-receipt/v1"

    openapi_schemas = client.get("/openapi.json").json()["info"]["x-planfile-schema-versions"]
    assert openapi_schemas["store_ticket_identity"] == "planfile.store-ticket-identity/v1"
    assert openapi_schemas["store_transition_receipt"] == "planfile.store-transition-receipt/v1"


def test_transition_preflight_detects_live_namespace_collision_without_mutation(
    tmp_path, monkeypatch
) -> None:
    pf = Planfile(str(tmp_path))
    existing = pf.create_ticket("Unrelated central ticket", labels=["repo:subactor/platform"])
    before = pf.get_ticket(existing.id).model_dump(mode="json", exclude_none=True)
    live_store_id = authoritative_store_identity(pf.store)
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    client = TestClient(server.app)

    resp = client.post(
        "/store-identity/transition-preflight",
        json={
            "stable_external_key": "onitok-ai:OAI-001",
            "source": {
                "store_identity": FOREIGN_STORE,
                "ticket_id": existing.id,
                "status": "open",
                "payload_sha256": SHA_SOURCE,
                "repository": "onitok-com/local-box",
                "stable_external_key": "onitok-ai:OAI-001",
            },
        },
    )
    assert resp.status_code == 200
    assert resp.headers["X-Planfile-Store-Identity"] == live_store_id
    data = resp.json()
    assert data["ok"] is True
    assert data["live_store_identity"] == live_store_id
    receipt = data["receipt"]
    assert receipt["collision_status"] == "STORE_ID_NAMESPACE_COLLISION"
    assert receipt["action"] == "ALLOCATE_FRESH_TARGET_ID_PRESERVE_COLLIDING"
    assert receipt["invariants"]["requires_fresh_target_id"] is True
    assert receipt["authority"] is False
    assert verify_store_transition_receipt(receipt) == (True, [])

    after = pf.get_ticket(existing.id).model_dump(mode="json", exclude_none=True)
    assert after == before


def test_transition_preflight_no_collision_existing_key_and_same_store(
    tmp_path, monkeypatch
) -> None:
    pf = Planfile(str(tmp_path))
    live_store_id = authoritative_store_identity(pf.store)
    matched = pf.create_ticket(
        "Existing mapped OAI-002",
        labels=["repo:onitok-com/local-box", "dedupe:onitok-ai:OAI-002"],
    )
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    client = TestClient(server.app)

    r_none = client.post(
        "/store-identity/transition-preflight",
        json={
            "stable_external_key": "onitok-ai:OAI-099",
            "source": {
                "store_identity": FOREIGN_STORE,
                "ticket_id": "PLF-99999",
                "status": "open",
                "payload_sha256": SHA_SOURCE,
                "repository": "onitok-com/local-box",
                "stable_external_key": "onitok-ai:OAI-099",
            },
        },
    )
    assert r_none.status_code == 200
    assert r_none.json()["receipt"]["collision_status"] == "NO_COLLISION"
    assert verify_store_transition_receipt(r_none.json()["receipt"]) == (True, [])

    r_match = client.post(
        "/store-identity/transition-preflight",
        json={
            "stable_external_key": "onitok-ai:OAI-002",
            "source": {
                "store_identity": FOREIGN_STORE,
                "ticket_id": "PLF-88888",
                "status": "open",
                "payload_sha256": SHA_SOURCE,
                "repository": "onitok-com/local-box",
                "stable_external_key": "onitok-ai:OAI-002",
            },
        },
    )
    assert r_match.status_code == 200
    match_receipt = r_match.json()["receipt"]
    assert match_receipt["collision_status"] == "EXISTING_STABLE_KEY_MATCH"
    assert match_receipt["allocated_ticket_id"] == matched.id
    assert verify_store_transition_receipt(match_receipt) == (True, [])

    r_same = client.post(
        "/store-identity/transition-preflight",
        json={
            "stable_external_key": "onitok-ai:OAI-003",
            "source": {
                "store_identity": live_store_id,
                "ticket_id": matched.id,
                "status": "open",
                "payload_sha256": SHA_SOURCE,
                "repository": "onitok-com/local-box",
            },
        },
    )
    assert r_same.status_code == 200
    assert r_same.json()["receipt"]["collision_status"] == "SAME_STORE_REJECTED"
    assert verify_store_transition_receipt(r_same.json()["receipt"]) == (True, [])


def test_transition_preflight_stateless_and_fail_closed_422(tmp_path, monkeypatch) -> None:
    pf = Planfile(str(tmp_path))
    live_store_id = authoritative_store_identity(pf.store)
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    client = TestClient(server.app)

    other_store = "4b39af45e7359316"
    r_stateless = client.post(
        "/store-identity/transition-preflight",
        json={
            "inspect_live_target": False,
            "stable_external_key": "onitok-ai:OAI-001",
            "target_store_identity": other_store,
            "source": {
                "store_identity": FOREIGN_STORE,
                "ticket_id": "PLF-44842",
                "status": "open",
                "payload_sha256": SHA_SOURCE,
                "repository": "onitok-com/local-box",
                "stable_external_key": "onitok-ai:OAI-001",
            },
            "target_same_id_record": {
                "store_identity": other_store,
                "ticket_id": "PLF-44842",
                "status": "canceled",
                "payload_sha256": SHA_OTHER,
                "repository": "subactor/platform",
            },
            "github_binding": {
                "repository": "onitok-com/local-box",
                "issue_number": 4,
                "issue_url": "https://github.com/onitok-com/local-box/issues/4",
                "marker_store_identity": FOREIGN_STORE,
                "marker_ticket_id": "PLF-44842",
            },
        },
    )
    assert r_stateless.status_code == 200
    assert r_stateless.json()["receipt"]["collision_status"] == "STORE_ID_NAMESPACE_COLLISION"
    assert verify_store_transition_receipt(r_stateless.json()["receipt"]) == (True, [])

    r_mismatch = client.post(
        "/store-identity/transition-preflight",
        json={
            "inspect_live_target": True,
            "target_store_identity": other_store if other_store != live_store_id else FOREIGN_STORE,
            "stable_external_key": "onitok-ai:OAI-001",
            "source": {
                "store_identity": FOREIGN_STORE,
                "ticket_id": "PLF-44842",
                "status": "open",
                "payload_sha256": SHA_SOURCE,
            },
        },
    )
    assert r_mismatch.status_code == 422
    assert r_mismatch.json()["error"] == "target_store_identity_mismatch"

    r_bad_hex = client.post(
        "/store-identity/transition-preflight",
        json={
            "stable_external_key": "onitok-ai:OAI-001",
            "source": {
                "store_identity": "not-hex",
                "ticket_id": "PLF-44842",
                "status": "open",
                "payload_sha256": SHA_SOURCE,
            },
        },
    )
    assert r_bad_hex.status_code == 422

    r_missing_src = client.post(
        "/store-identity/transition-preflight",
        json={"stable_external_key": "onitok-ai:OAI-001"},
    )
    assert r_missing_src.status_code == 422

    r_non_dict = client.post(
        "/store-identity/transition-preflight",
        json=["not", "an", "object"],
    )
    assert r_non_dict.status_code == 422


def test_health_store_identity_does_not_populate_global_planfile_cache(
    tmp_path, monkeypatch
) -> None:
    pf = Planfile(str(tmp_path))
    expected_store_id = authoritative_store_identity(pf.store)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(server_common, "_planfile", None)

    resp = TestClient(server.app).get("/health")
    direct = asyncio.run(server.health())

    assert resp.status_code == 200
    assert resp.json()["store_identity"] == expected_store_id
    assert resp.headers["X-Planfile-Store-Identity"] == expected_store_id
    assert direct["store_identity"] == expected_store_id
    assert server_common._planfile is None
