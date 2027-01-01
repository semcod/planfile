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
