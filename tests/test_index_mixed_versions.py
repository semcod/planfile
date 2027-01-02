"""Derived index tables stay correct when an older Planfile version writes the index."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from planfile.core.sqlite_index import RoutingSnapshotUnavailableError, SQLiteTicketIndex


def record(ident, name, position, label="a", state="ready"):
    payload = json.dumps({"id": ident, "name": name, "status": "open", "labels": [label],
                          "execution": {"queue": "agents", "state": state}})
    return {"id": ident, "sprint": "current", "status": "open", "priority": "normal", "source": None,
            "queue": "agents", "created_at": None, "updated_at": None, "position": position,
            "ticket_json": payload, "summary_json": payload, "blocked_by": []}


class OlderWriter:
    """The writes of a version that knows only ``tickets`` and the signature."""

    def __init__(self, index):
        self.path = index.path

    def write(self, rows, signature, *, rebuild=False, deletes=()):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            if rebuild:
                connection.execute("DELETE FROM tickets")
            connection.executemany("DELETE FROM tickets WHERE id=?", [(ident,) for ident in deletes])
            connection.executemany(
                """INSERT INTO tickets(id, sprint, status, priority, source, queue, created_at,
                   updated_at, position, ticket_json, summary_json)
                   VALUES(:id, :sprint, :status, :priority, :source, :queue, :created_at,
                   :updated_at, :position, :ticket_json, :summary_json)
                   ON CONFLICT(id) DO UPDATE SET ticket_json=excluded.ticket_json,
                   summary_json=excluded.summary_json""", rows)
            connection.execute("UPDATE meta SET value=? WHERE key='source_signature'",
                               (SQLiteTicketIndex.serialize_signature(signature),))


def names(index, **filters):
    body, total, _ = index.render_operational_payloads(sprint="all", filters=filters, offset=0, limit=10)
    rows = [row["name"] for row in json.loads(body)]
    assert total == len(rows)
    return rows


def ready(index, signature=None):
    return [row["id"] for row in index.queue_page("agents", "ready", signature=signature)]


@pytest.fixture
def index(tmp_path):
    index = SQLiteTicketIndex(tmp_path / "index.sqlite3")
    index.rebuild([record("A", "initial", 0), record("B", "removed", 1)], ("s1",))
    return index


CHANGED = [record("A", "changed", 0, label="b", state="blocked"), record("C", "created", 2)]


@pytest.mark.parametrize("rebuild", [False, True])
def test_every_projection_follows_an_older_writer(index, rebuild):
    OlderWriter(index).write(CHANGED, ("s2",), rebuild=rebuild, deletes=["B"])
    assert names(index) == ["changed", "created"]
    assert names(index, label="b") == ["changed"]
    assert names(index, label="a") == ["created"]
    assert ready(index) == ["C"]


def test_read_only_routes_are_refused_until_the_currency_check_repairs_them(index):
    OlderWriter(index).write(CHANGED, ("s2",), deletes=["B"])
    with pytest.raises(RoutingSnapshotUnavailableError):
        ready(index, ("s2",))
    assert index.is_current(("s2",))
    assert ready(index, ("s2",)) == ["C"]


def test_a_writer_that_holds_the_lock_delays_the_repair_only(index):
    OlderWriter(index).write(CHANGED, ("s2",))
    with closing(sqlite3.connect(index.path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        assert index.is_current(("s2",))
        with pytest.raises(RoutingSnapshotUnavailableError):
            ready(index, ("s2",))
        writer.rollback()
    assert names(index) == ["changed", "removed", "created"]


def test_an_index_without_change_tracking_is_checked_once(index):
    with closing(sqlite3.connect(index.path)) as connection, connection:
        for event in ("insert", "update"):
            connection.execute(f"DROP TRIGGER tickets_pending_{event}")
        connection.execute("DROP TABLE projection_pending")
    OlderWriter(index).write(CHANGED, ("s2",), rebuild=True)
    assert names(index) == ["changed", "created"]
    assert names(index, label="b") == ["changed"]


def test_current_writers_and_readers_leave_nothing_to_repair(index, monkeypatch):
    index.apply(upserts=CHANGED, deletes=["B"], signature=("s2",))

    def refuse(*args, **kwargs):
        raise AssertionError("a current index must be read without a writable connection")

    monkeypatch.setattr(SQLiteTicketIndex, "_connect", refuse)
    assert index.is_current(("s2",))
    assert names(index) == ["changed", "created"]
    assert names(index, label="b") == ["changed"]
    assert ready(index, ("s2",)) == ["C"]


@pytest.fixture
def admitted_store(tmp_path, monkeypatch):
    from planfile import Planfile
    from planfile.autonomous_intake import CANONICAL_INTAKE_SCHEMA

    monkeypatch.setenv("PLANFILE_DISABLE_INDEX_MAINTENANCE", "1")
    pf = Planfile(str(tmp_path))
    pf.store.init()
    intake = {
        "schema": CANONICAL_INTAKE_SCHEMA,
        "repository": "semcod/planfile",
        "route": {"executor": "subactor-coding-agent", "operation": "code_implementation"},
        "goal": "Check the ticket projection",
        "scope": {"allowedPaths": ["planfile/core/store.py"]},
        "successCriteria": ["Read the complete ticket"],
        "consent": {"status": "valid", "grantId": "fixture", "expiresAt": "2999-01-01T00:00:00Z"},
    }
    ticket = pf.create_ticket("Index admission", inputs={"autonomous_intake": intake})
    assert ticket.outputs.autonomous_admission["admitted"]
    assert pf.store.configure_ticket_index(True)["current"]
    return pf.store, ticket


def sources(store):
    return {path: path.read_bytes() for path in store.base_dir.rglob("*.yaml")}


def older_projection(store, ticket, *, rebuild=False):
    index = store._sqlite_ticket_index()
    signature = store._ticket_index_signature()
    row = store._ticket_index_record(ticket, "current")
    payload = json.loads(row["ticket_json"])
    del payload["inputs"]["autonomous_intake"]
    del payload["outputs"]["autonomous_admission"]
    row["ticket_json"] = json.dumps(payload)
    OlderWriter(index).write([row], signature, rebuild=rebuild)
    with closing(sqlite3.connect(index.path)) as db:
        assert db.execute("SELECT value FROM meta WHERE key='source_signature'").fetchone()[0] == (
            index.serialize_signature(signature)
        )
        assert db.execute("SELECT ticket_json FROM tickets WHERE id=?", (ticket.id,)).fetchone()[0] == (
            row["ticket_json"]
        )
    return index


def assert_preserved(actual, source):
    assert actual.inputs.autonomous_intake == source.inputs.autonomous_intake
    assert actual.outputs.autonomous_admission == source.outputs.autonomous_admission


@pytest.mark.parametrize("rebuild", [False, True])
def test_same_stamp_loss_falls_back_without_writing_then_repairs(admitted_store, monkeypatch, rebuild):
    from planfile.core.store import TicketIndexContentionError

    store, ticket = admitted_store
    original = sources(store)
    assert original
    index = older_projection(store, ticket, rebuild=rebuild)

    def no_write(*args, **kwargs):
        raise AssertionError("read-only access must not open the index for maintenance")

    with monkeypatch.context() as frozen:
        frozen.setattr(SQLiteTicketIndex, "_connect", no_write)
        with pytest.raises(TicketIndexContentionError, match="stale"):
            store.indexed_ticket(ticket.id, repair=False)
        assert_preserved(store.get_ticket(ticket.id, repair_index=False), ticket)
        assert not store.ticket_index_status()["current"]
        assert not index.has_fresh_snapshot(3600)

    assert store.ensure_ticket_index()["rebuilt"]
    assert store.ticket_index_status()["current"]
    assert_preserved(store.indexed_ticket(ticket.id, repair=False), ticket)
    assert not store.ensure_ticket_index()["rebuilt"]
    assert sources(store) == original


def test_old_write_between_guard_and_read_uses_the_durable_ticket(admitted_store, monkeypatch):
    store, ticket = admitted_store
    original = sources(store)
    guard = store.require_current_ticket_index

    def replace_after_check():
        status = guard()
        older_projection(store, ticket)
        return status

    monkeypatch.setattr(store, "require_current_ticket_index", replace_after_check)
    assert_preserved(store.get_ticket(ticket.id, repair_index=False), ticket)
    assert sources(store) == original


def test_projecting_an_old_row_does_not_restore_missing_consent(admitted_store, monkeypatch):
    from datetime import datetime

    from planfile import autonomous_intake

    store, ticket = admitted_store
    index = older_projection(store, ticket)
    # A previous version repairs secondary tables from the already truncated row.
    with closing(index._connect()):
        pass

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2999, 1, 2, tzinfo=tz)

    monkeypatch.setattr(autonomous_intake, "datetime", Later)
    for repair in (False, True):
        read = store.get_ticket(ticket.id, repair_index=repair)
        assert_preserved(read, ticket)
        with pytest.raises(autonomous_intake.AutonomousAdmissionError, match="EXPIRED_CONSENT"):
            autonomous_intake.ensure_autonomous_admission(read)


def test_partial_apply_cannot_revalidate_an_unrelated_old_row(admitted_store):
    store, ticket = admitted_store
    index = older_projection(store, ticket)
    index.apply(upserts=[record("other", "unrelated", 1)], signature=store._ticket_index_signature())
    assert not store.ticket_index_status()["current"]
    assert_preserved(store.get_ticket(ticket.id), ticket)
    assert index.get_ticket("other") is None


def test_current_admission_reads_do_not_scan_sources_or_upgrade_the_index(admitted_store, monkeypatch):
    store, ticket = admitted_store

    def unexpected(*args, **kwargs):
        raise AssertionError("current indexed reads must stay bounded")

    monkeypatch.setattr(SQLiteTicketIndex, "_connect", unexpected)
    monkeypatch.setattr(store, "_ticket_index_records", unexpected)
    monkeypatch.setattr(store, "_locate_ticket_source", unexpected)
    assert_preserved(store.get_ticket(ticket.id, repair_index=False), ticket)
    assert_preserved(store.get_ticket(ticket.id), ticket)


@pytest.mark.parametrize("old_schema", [True, False])
def test_legacy_or_incomplete_tracking_needs_one_full_rebuild(admitted_store, old_schema):
    store, ticket = admitted_store
    original = sources(store)
    index = store._sqlite_ticket_index()
    with closing(sqlite3.connect(index.path)) as conn, conn:
        if old_schema:
            # Older versions also use schema 1, but have no full-row tracking.
            for event in ("insert", "update", "delete"):
                conn.execute(f"DROP TRIGGER tickets_payload_{event}")
            assert conn.execute(
                "SELECT value FROM meta WHERE key='schema_version'"
            ).fetchone() == ("1",)
        else:
            conn.execute("DROP TRIGGER tickets_payload_update")
    assert not store.ticket_index_status()["current"]
    assert_preserved(store.get_ticket(ticket.id, repair_index=False), ticket)
    assert store.ensure_ticket_index()["rebuilt"]
    assert not store.ensure_ticket_index()["rebuilt"]
    assert sources(store) == original
    store.update_ticket(ticket.id, name="Current partial edit")
    assert store.ticket_index_status()["current"]
    assert store.indexed_ticket(ticket.id, repair=False).name == "Current partial edit"


def test_uncommitted_invalidation_is_invisible_to_wal_readers(admitted_store):
    store, ticket = admitted_store
    index = store._sqlite_ticket_index()
    with closing(sqlite3.connect(index.path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("DELETE FROM tickets WHERE id=?", (ticket.id,))
        assert_preserved(store.indexed_ticket(ticket.id, repair=False), ticket)
        writer.rollback()
    assert store.ticket_index_status()["current"]
    assert_preserved(store.indexed_ticket(ticket.id, repair=False), ticket)


def test_late_legacy_write_does_not_trigger_operational_repair(admitted_store, monkeypatch):
    from planfile.core.store import TicketIndexContentionError

    store, ticket = admitted_store
    guard = store.require_current_ticket_index

    def replaced(*, signature=None):
        result = guard(signature=signature)
        older_projection(store, ticket)
        return result

    def no_write(*args, **kwargs):
        raise AssertionError("a stale read must not open a repair connection")

    monkeypatch.setattr(store, "require_current_ticket_index", replaced)
    monkeypatch.setattr(SQLiteTicketIndex, "_connect", no_write)
    with pytest.raises(TicketIndexContentionError, match="stale"):
        store.indexed_ticket_operational_response(
            sprint="current", filters={}, offset=0, limit=1, repair=False
        )
