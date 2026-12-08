"""Authoritative store identity, claim receipts, idempotent replay, and read-back outcomes (#491)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from fastapi.testclient import TestClient

from planfile import Planfile
from planfile.api import server
from planfile.core.claim_receipts import (
    CLAIM_RECEIPT_SCHEMA,
    OUTCOME_CLAIMED,
    OUTCOME_PLANNED,
    OUTCOME_TERMINAL_NO_READBACK,
    OUTCOME_VERIFIED_TERMINAL,
)
from planfile.core.models import Ticket, TicketExecution, TicketSource


def _seed_store(root: Path, *, repo: str = "semcod/planfile", ticket_id: str = "PLF-19276") -> Planfile:
    pf = Planfile(str(root))
    (root / ".planfile" / "github.planfile.yaml").write_text(
        f"github:\n  repo: {repo}\n",
        encoding="utf-8",
    )
    ticket = Ticket(
        id=ticket_id,
        name="Governed coding task",
        status="open",
        source=TicketSource(tool="github"),
        execution=TicketExecution(queue="coding-agent", state="pending"),
    )
    pf.store._create_ticket_unlocked(ticket)
    pf.store.configure_ticket_index(True)
    return pf


def test_readers_expose_store_identity_repo_and_revision_without_raw_paths(tmp_path, monkeypatch):
    pf = _seed_store(tmp_path / "store_alpha")
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    client = TestClient(server.app)

    for url in (
        "/tickets",
        "/tickets?view=operational",
        "/tickets?view=summary",
        "/tickets/next?queue=coding-agent",
        "/tickets/PLF-19276",
    ):
        resp = client.get(url)
        assert resp.status_code == 200, url
        assert resp.headers["X-Planfile-Store-Identity"] == pf.store_identity
        assert resp.headers["X-Planfile-Repository"] == "semcod/planfile"
        assert str(tmp_path) not in resp.text
        data = resp.json()
        item = data[0] if isinstance(data, list) else data
        assert item["id"] == "PLF-19276"
        assert item["store_identity"] == pf.store_identity
        assert item["repository"] == "semcod/planfile"
        assert item["revision"] == item["updated_at"]
        assert item["outcome"] == OUTCOME_PLANNED

    disc = client.get("/tickets/discovery", params={"mode": "queue", "queue": "coding-agent", "state": "pending"})
    assert disc.status_code == 200
    assert disc.headers["X-Planfile-Store-Identity"] == pf.store_identity
    disc_json = disc.json()
    assert disc_json["store_identity"] == pf.store_identity
    assert disc_json["repository"] == "semcod/planfile"
    assert str(tmp_path) not in disc.text
    assert disc_json["tickets"][0]["store_identity"] == pf.store_identity
    assert disc_json["tickets"][0]["revision"]


def test_equal_ticket_ids_in_independent_stores_keep_isolated_claims(tmp_path):
    pf_a = _seed_store(tmp_path / "store_a", ticket_id="PLF-19276")
    pf_b = _seed_store(tmp_path / "store_b", ticket_id="PLF-19276")

    assert pf_a.store_identity != pf_b.store_identity

    claimed_a, receipt_a = pf_a.claim_ticket_with_receipt(
        "PLF-19276",
        assigned_to="coding-agent:worker-a",
        lease_seconds=120,
        run_id="run-store-a",
        idempotency_key="claim-key-1",
    )
    assert claimed_a.execution.assigned_to == "coding-agent:worker-a"
    assert receipt_a["schema"] == CLAIM_RECEIPT_SCHEMA
    assert receipt_a["store_identity"] == pf_a.store_identity
    assert receipt_a["repository"] == "semcod/planfile"
    assert receipt_a["outcome"] == OUTCOME_CLAIMED
    assert receipt_a["replay"] is False

    # Independent store_b still sees PLF-19276 un-claimed and can claim with the same key.
    b_unclaimed = pf_b.discover_tickets(mode="queue", queue="coding-agent", state="pending")
    assert b_unclaimed["tickets"][0]["store_identity"] == pf_b.store_identity
    assert b_unclaimed["tickets"][0]["outcome"] == OUTCOME_PLANNED

    claimed_b, receipt_b = pf_b.claim_ticket_with_receipt(
        "PLF-19276",
        assigned_to="coding-agent:worker-b",
        lease_seconds=120,
        run_id="run-store-b",
        idempotency_key="claim-key-1",
    )
    assert claimed_b.execution.assigned_to == "coding-agent:worker-b"
    assert receipt_b["store_identity"] == pf_b.store_identity
    assert receipt_b["store_identity"] != receipt_a["store_identity"]


def test_concurrent_claims_and_lost_response_replay_preserve_single_owner(tmp_path, monkeypatch):
    pf = _seed_store(tmp_path / "concurrent_store")
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    client = TestClient(server.app)

    initial = client.get("/tickets/PLF-19276").json()
    rev = initial["revision"]
    barrier = Barrier(2)

    def attempt(worker_idx: int):
        barrier.wait(timeout=5)
        return client.post(
            "/tickets/PLF-19276/claim",
            json={
                "assigned_to": f"coding-agent:w{worker_idx}",
                "lease_seconds": 300,
                "run_id": f"run-{worker_idx}",
                "idempotency_key": f"idem-{worker_idx}",
                "expected_revision": rev,
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(attempt, (1, 2)))

    statuses = sorted(r.status_code for r in responses)
    assert statuses == [200, 409]
    winner = next(r for r in responses if r.status_code == 200).json()
    winning_receipt = winner["claim_receipt"]
    assert winning_receipt["replay"] is False
    assert str(tmp_path) not in json.dumps(winner)

    # Simulate lost HTTP response: replaying exact (run_id, idempotency_key) returns the stored
    # authoritative receipt without duplicating ticket history or mutating revisions.
    loaded_before = client.get("/tickets/PLF-19276").json()
    history_len = len(loaded_before["history"])
    replay_resp = client.post(
        "/tickets/PLF-19276/claim",
        json={
            "assigned_to": winner["execution"]["assigned_to"],
            "lease_seconds": 300,
            "run_id": winning_receipt["run_id"],
            "idempotency_key": winning_receipt["idempotency_key"],
            "expected_revision": rev,
        },
    )
    assert replay_resp.status_code == 200
    replay_body = replay_resp.json()
    assert replay_body["claim_receipt"]["replay"] is True
    assert replay_body["claim_receipt"]["run_id"] == winning_receipt["run_id"]
    assert replay_body["claim_receipt"]["revision"] == winning_receipt["revision"]
    assert len(client.get("/tickets/PLF-19276").json()["history"]) == history_len

    # Reusing the same idempotency_key for another run_id is rejected cleanly.
    mismatch = client.post(
        "/tickets/PLF-19276/claim",
        json={
            "assigned_to": "coding-agent:impostor",
            "run_id": "run-different",
            "idempotency_key": winning_receipt["idempotency_key"],
        },
    )
    assert mismatch.status_code == 409


def test_outcome_progression_planned_claimed_terminal_no_readback_to_verified(tmp_path, monkeypatch):
    pf = _seed_store(tmp_path / "pilot_store")
    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    client = TestClient(server.app)

    assert client.get("/tickets/PLF-19276").json()["outcome"] == OUTCOME_PLANNED

    claimed = client.post(
        "/tickets/PLF-19276/claim",
        json={
            "assigned_to": "coding-agent:pilot",
            "lease_seconds": 300,
            "run_id": "pilot-run-1",
            "idempotency_key": "pilot-idem-1",
        },
    )
    assert claimed.status_code == 200
    assert claimed.json()["outcome"] == OUTCOME_CLAIMED

    # Complete without a completion receipt -> terminal_without_read_back.
    pf.complete_ticket("PLF-19276", note="Merged without read-back", reason="done", actor="coding-agent:pilot")
    unverified = client.get("/tickets/PLF-19276").json()
    assert unverified["status"] == "done"
    assert unverified["outcome"] == OUTCOME_TERMINAL_NO_READBACK

    # Explicit read-back verification upgrades outcome to verified_terminal.
    verify = client.post("/tickets/PLF-19276/claim/verify", json={"run_id": "pilot-run-1", "verified": True})
    assert verify.status_code == 200
    assert verify.json()["current_outcome"] == OUTCOME_VERIFIED_TERMINAL
    verified_read = client.get("/tickets/PLF-19276").json()
    assert verified_read["outcome"] == OUTCOME_VERIFIED_TERMINAL
