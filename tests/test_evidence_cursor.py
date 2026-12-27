import json

import pytest
from fastapi.testclient import TestClient

from planfile import Planfile
from planfile.api import server
from planfile.core import evidence_cursor


@pytest.fixture(params=["single-yaml", "sharded-yaml"])
def fixture(request, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    pf = Planfile(tmp_path)
    ticket = pf.create_ticket("Reconcile observations")
    if request.param == "sharded-yaml":
        pf.store.migrate_to_sharded_yaml(shard_size=1)
    assert pf.store.primary_project_dir == tmp_path
    assert pf.store.storage_backend() == request.param
    monkeypatch.setattr(server, "get_planfile", lambda: Planfile(tmp_path))
    return pf, ticket.id


def _read(fixture, cursor=None, limit=1):
    params = {"limit": limit}
    if cursor is not None:
        params["cursor"] = cursor
    return TestClient(server.app).get(f"/tickets/{fixture[1]}/evidence/page", params=params)


def _append(fixture, key, *, stamp="2026-12-27T12:00:00Z", collection="checks"):
    pf, tid = fixture
    with pf.store.mutation_lock():
        pf.store._append_ticket_evidence_event(
            tid,
            {
                "schema": "planfile.ticket-evidence-event/v1",
                "ticket_id": tid,
                "timestamp": stamp,
                "idempotency_key": key,
                "collection": collection,
                "actor": "fixture",
                "evidence": {"content": "private fixture payload"},
                "artifacts": ["private fixture artifact"],
            },
        )


def test_resume_reads_delayed_and_tied_events_after_restart(fixture):
    pf, tid = fixture
    _append(fixture, "original")
    initial = _read(fixture)
    assert initial.status_code == 200
    start = initial.json()
    assert not start["has_more"]
    assert [row["idempotency_key"] for row in start["receipts"]] == ["original"]

    _append(fixture, "older", stamp="2026-12-27T11:00:00Z")
    _append(fixture, "skipped", collection="execution_events")
    # Two indistinguishable metadata records still occupy distinct positions.
    _append(fixture, "tie")
    _append(fixture, "tie")
    journal = pf.store._ticket_evidence_path(tid)
    before = journal.read_bytes()
    resumed = _read(fixture, start["cursor"], limit=1).json()
    assert resumed["has_more"]
    final = _read(fixture, resumed["cursor"], limit=2).json()
    assert [x["idempotency_key"] for x in resumed["receipts"]] == ["older"]
    assert [x["idempotency_key"] for x in final["receipts"]] == ["tie", "tie"]
    assert not final["has_more"]
    assert "private fixture" not in json.dumps((resumed, final))
    assert journal.read_bytes() == before
    assert _read(fixture, final["cursor"]).json() == {
        "ticket_id": tid,
        "receipts": [],
        "cursor": final["cursor"],
        "has_more": False,
    }
    assert all(row["timestamp"] == start["receipts"][0]["timestamp"] for row in final["receipts"])


def test_cursor_is_bound_to_store_ticket_and_acknowledged_prefix(fixture, monkeypatch):
    pf, tid = fixture
    _append(fixture, "first")
    start = _read(fixture).json()
    other_ticket = pf.create_ticket("Separate card")
    other = _read((pf, other_ticket.id), start["cursor"])
    assert other.status_code == 409
    assert other.json()["detail"] == "ticket_evidence_cursor_scope_mismatch"
    other_path = pf.store.primary_project_dir / "other"
    other_path.mkdir()
    other_pf = Planfile(other_path)
    assert other_pf.store.primary_project_dir == other_path
    new_item = other_pf.create_ticket("Separate store")
    assert new_item.id == tid
    monkeypatch.setattr(server, "get_planfile", lambda: other_pf)
    assert _read((other_pf, tid), start["cursor"]).status_code == 409
    monkeypatch.setattr(server, "get_planfile", lambda: pf)

    journal = pf.store._ticket_evidence_path(tid)
    raw = journal.read_bytes()
    journal.write_bytes(raw.replace(b"first", b"substituted"))
    changed = _read(fixture, start["cursor"])
    assert changed.status_code == 409
    assert changed.json()["detail"] == "ticket_evidence_cursor_expired"
    journal.write_bytes(b"")
    assert _read(fixture, start["cursor"]).status_code == 409
    assert _read(fixture, "not-valid!").status_code == 422


def test_partial_line_is_not_consumed(fixture):
    pf, tid = fixture
    empty = _read(fixture).json()
    journal = pf.store._ticket_evidence_path(tid)
    journal.parent.mkdir(exist_ok=True)
    with journal.open("wb") as stream:
        stream.write(b'{"collection":"checks","idempotency_key":"later"')
    pending = _read(fixture, empty["cursor"]).json()
    assert pending == empty
    with journal.open("ab") as stream:
        stream.write(b"}\n")
    resumed = _read(fixture, empty["cursor"]).json()
    assert resumed["receipts"] == [{"collection": "checks", "idempotency_key": "later"}]
    assert resumed["cursor"] != empty["cursor"] and not resumed["has_more"]


def test_cursor_tracks_visible_metadata_and_preserves_no_store_headers(fixture):
    pf, tid = fixture
    _append(fixture, "first")
    response = _read(fixture)
    assert response.headers["cache-control"].startswith("no-store")
    initial = response.json()
    journal = pf.store._ticket_evidence_path(tid)
    raw = journal.read_bytes()
    changed = raw.replace(b"private fixture payload", b"changed hidden payload")
    assert raw != changed
    journal.write_bytes(changed)
    assert _read(fixture, initial["cursor"]).json() == {
        "ticket_id": tid,
        "receipts": [],
        "cursor": initial["cursor"],
        "has_more": False,
    }


def test_read_requires_a_native_ticket_and_a_regular_journal(fixture, tmp_path):
    pf, tid = fixture
    assert _read((pf, "PLF-999")).status_code == 404
    outside = tmp_path / "unrelated.jsonl"
    outside.write_bytes(b'{"collection":"checks","reason":"unrelated document"}\n')
    journal = pf.store._ticket_evidence_path(tid)
    journal.parent.mkdir(exist_ok=True)
    journal.symlink_to(outside)
    response = _read(fixture)
    assert response.status_code == 503
    assert response.json()["detail"] == "ticket_evidence_journal_unavailable"
    assert "unrelated" not in response.text


@pytest.mark.parametrize(
    "invalid_line",
    [b"invalid JSON\n", b'{"collection":"checks","reason":"\\ud800"}\n'],
)
def test_complete_invalid_line_is_explicit_conflict(fixture, invalid_line):
    pf, tid = fixture
    _append(fixture, "first")
    cursor = _read(fixture).json()["cursor"]
    journal = pf.store._ticket_evidence_path(tid)
    with journal.open("ab") as stream:
        stream.write(invalid_line)
    response = _read(fixture, cursor)
    assert response.status_code == 409
    assert response.json()["detail"] == "ticket_evidence_record_invalid"


def test_metadata_budget_continues_at_first_unreturned_record(fixture, monkeypatch):
    _append(fixture, "first")
    _append(fixture, "second")
    monkeypatch.setattr(evidence_cursor, "MAX_PAGE_BYTES", 160)
    initial = _read(fixture, limit=2).json()
    assert [r["idempotency_key"] for r in initial["receipts"]] == ["first"]
    assert initial["has_more"]
    remainder = _read(fixture, initial["cursor"], limit=2).json()
    assert [r["idempotency_key"] for r in remainder["receipts"]] == ["second"]
    assert not remainder["has_more"]
