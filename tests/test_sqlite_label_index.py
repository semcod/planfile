from __future__ import annotations

import json
import sqlite3

from fastapi.testclient import TestClient

from planfile import Planfile
from planfile.api import server
from planfile.core.sqlite_index import SQLiteTicketIndex


def _row(
    ticket_id: str,
    *,
    sprint: str = "archive-2026-08",
    status: str = "done",
    priority: str = "normal",
    labels: list[str] | None = None,
    position: int = 0,
) -> dict:
    payload = {
        "id": ticket_id,
        "name": f"Ticket {ticket_id}",
        "sprint": sprint,
        "status": status,
        "priority": priority,
        "labels": labels or [],
        "outputs": {
            "result": {"decision_status": "implemented"},
            "notes": ["verbose note omitted in operational"],
        },
    }
    summary = {
        "id": ticket_id,
        "sprint": sprint,
        "status": status,
        "priority": priority,
        "labels": labels or [],
    }
    return {
        "id": ticket_id,
        "sprint": sprint,
        "status": status,
        "priority": priority,
        "source": None,
        "queue": "default",
        "created_at": "2026-08-01T12:00:00Z",
        "updated_at": "2026-08-01T12:00:00Z",
        "position": position,
        "ticket_json": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        "summary_json": json.dumps(summary, ensure_ascii=False, separators=(",", ":")),
        "blocked_by": [],
    }


def test_sqlite_label_index_filters_all_read_projections(tmp_path):
    index = SQLiteTicketIndex(tmp_path / "tickets.sqlite3")
    rows = [
        _row("PLF-100", sprint="archive-2026-07", status="done", labels=["founder", "autonomy-decision:v1"], position=0),
        _row("PLF-101", sprint="archive-2026-07", status="done", labels=["founder", "other"], position=1),
        _row("PLF-102", sprint="current", status="open", labels=["autonomy-decision:v1", "autonomy-decision:v1"], position=2),
        _row("PLF-103", sprint="current", status="open", labels=["ops"], position=3),
    ]
    index.rebuild(rows, ("sig", 1))

    flt = {"label": "autonomy-decision:v1"}
    summaries, s_total = index.list_summaries(sprint="all", filters=flt, offset=0, limit=10)
    assert s_total == 2
    assert [r["id"] for r in summaries] == ["PLF-100", "PLF-102"]

    payloads, p_total = index.list_payloads(sprint="all", filters=flt, offset=0, limit=10)
    assert p_total == 2
    assert [r["id"] for r in payloads] == ["PLF-100", "PLF-102"]

    rendered_raw, r_total, r_count = index.render_payloads(sprint="all", filters=flt, offset=0, limit=10)
    assert (r_total, r_count) == (2, 2)
    assert [r["id"] for r in json.loads(rendered_raw)] == ["PLF-100", "PLF-102"]

    op_raw, op_total, op_count = index.render_operational_payloads(
        sprint="all", filters=flt, offset=0, limit=10,
    )
    assert (op_total, op_count) == (2, 2)
    op_rows = json.loads(op_raw)
    assert [r["id"] for r in op_rows] == ["PLF-100", "PLF-102"]
    assert "notes" not in op_rows[0]["outputs"]

    m_total, m_count, m_bytes = index.payload_page_metrics(
        sprint="all", filters=flt, offset=0, limit=10,
    )
    assert (m_total, m_count) == (2, 2)
    assert m_bytes == len(rendered_raw)

    # Combined sprint and status filtering narrows further.
    scoped_raw, sc_total, sc_count = index.render_operational_payloads(
        sprint="current",
        filters={"label": "autonomy-decision:v1", "status": "open"},
        offset=0,
        limit=10,
    )
    assert (sc_total, sc_count) == (1, 1)
    assert [r["id"] for r in json.loads(scoped_raw)] == ["PLF-102"]


def test_sqlite_label_index_tracks_apply_upserts_and_deletes(tmp_path):
    index = SQLiteTicketIndex(tmp_path / "tickets.sqlite3")
    index.rebuild(
        [_row("PLF-200", labels=["alpha", "autonomy-decision:v1"], position=0)],
        ("sig", 1),
    )

    # Remove label from PLF-200 and add PLF-201 with autonomy-decision:v1.
    index.apply(
        upserts=[
            _row("PLF-200", labels=["alpha"], position=0),
            _row("PLF-201", labels=["autonomy-decision:v1"], position=1),
        ],
        signature=("sig", 2),
    )
    rows, total = index.list_summaries(
        sprint="all", filters={"label": "autonomy-decision:v1"}, offset=0, limit=10,
    )
    assert total == 1
    assert [r["id"] for r in rows] == ["PLF-201"]

    # Deleting PLF-201 cascades out of ticket_labels.
    index.apply(deletes=["PLF-201"], signature=("sig", 3))
    rows, total = index.list_summaries(
        sprint="all", filters={"label": "autonomy-decision:v1"}, offset=0, limit=10,
    )
    assert total == 0
    assert rows == []
    with index._connection() as con:
        leftover = con.execute(
            "SELECT COUNT(*) FROM ticket_labels WHERE ticket_id='PLF-201'"
        ).fetchone()[0]
    assert leftover == 0


def test_legacy_sqlite_index_upgrades_cleanly_on_labeled_operational_read(tmp_path):
    db_path = tmp_path / "tickets.sqlite3"
    index = SQLiteTicketIndex(db_path)
    index.rebuild(
        [
            _row("PLF-300", sprint="archive-2026-07", labels=["autonomy-decision:v1"], position=0),
            _row("PLF-301", sprint="archive-2026-07", labels=["unrelated"], position=1),
        ],
        ("sig", 1),
    )

    # Simulate an index created before ticket_labels existed.
    con = sqlite3.connect(db_path)
    con.execute("DROP TABLE ticket_labels")
    con.execute("DELETE FROM meta WHERE key='labels_version'")
    con.commit()
    con.close()

    op_raw, total, count = index.render_operational_payloads(
        sprint="all", filters={"label": "autonomy-decision:v1"}, offset=0, limit=10,
    )
    assert (total, count) == (1, 1)
    assert [r["id"] for r in json.loads(op_raw)] == ["PLF-300"]


def test_label_join_query_uses_primary_key_index(tmp_path):
    index = SQLiteTicketIndex(tmp_path / "tickets.sqlite3")
    index.rebuild(
        [
            _row(f"PLF-{i}", labels=(["autonomy-decision:v1"] if i == 5 else ["noise"]), position=i)
            for i in range(100)
        ],
        ("sig", 1),
    )
    from_clause, where, params = index._build_filter_sql(
        "ticket_operational", sprint="all", filters={"label": "autonomy-decision:v1"},
    )
    with index._operational_read_connection(require_labels=True) as con:
        plan = con.execute(
            f"EXPLAIN QUERY PLAN SELECT t.operational_json {from_clause}{where} ORDER BY t.position LIMIT ? OFFSET ?",
            [*params, 1000, 0],
        ).fetchall()
    details = " | ".join(str(row["detail"]) for row in plan)
    assert "sqlite_autoindex_ticket_labels_1 (label=?)" in details
    assert "SCAN t " not in details


def test_api_tickets_label_filter_sqlite_and_durable_and_health(tmp_path, monkeypatch):
    pf = Planfile(str(tmp_path))
    pf.create_ticket(
        name="Founder autonomy decision",
        labels=["founder", "autonomy-decision:v1"],
        status="done",
    )
    pf.create_ticket(
        name="Unrelated active ticket",
        labels=["ops"],
        status="open",
    )
    pf.store.configure_ticket_index(True)
    pf.store.ensure_ticket_index(force=True)

    monkeypatch.setattr(server, "get_planfile", lambda: pf)
    client = TestClient(server.app)

    health = client.get("/health")
    assert health.status_code == 200
    assert "ticket.list.label_filter" in health.json()["capabilities"]

    resp = client.get("/tickets?sprint=all&label=autonomy-decision:v1&view=operational&limit=100")
    assert resp.status_code == 200
    assert resp.headers.get("x-planfile-label-filter") == "autonomy-decision:v1"
    assert resp.headers.get("x-total-count") == "1"
    assert resp.headers.get("x-result-count") == "1"
    body = resp.json()
    assert len(body) == 1
    assert "autonomy-decision:v1" in body[0]["labels"]

    # Verify durable YAML fallback translates label filter equivalently.
    pf.store.configure_ticket_index(False)
    fallback = client.get("/tickets?sprint=all&label=autonomy-decision:v1&view=operational&limit=100&require_fresh=true")
    assert fallback.status_code == 200
    assert fallback.headers.get("x-planfile-label-filter") == "autonomy-decision:v1"
    assert fallback.headers.get("x-total-count") == "1"
    assert fallback.headers.get("x-result-count") == "1"
    fb_body = fallback.json()
    assert len(fb_body) == 1
    assert fb_body[0]["id"] == body[0]["id"]
