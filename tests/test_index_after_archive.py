"""The ticket index stays current when a mutation archives tickets (#403)."""

from __future__ import annotations

import sqlite3

import pytest

from planfile import Planfile


@pytest.fixture(params=["yaml", "sharded-yaml"])
def planfile(request, tmp_path):
    pf = Planfile(str(tmp_path))
    pf.store.init()
    config = pf.store._read_config()
    config.setdefault("storage", {}).update(index="sqlite", backend=request.param)
    pf.store._write_config(config)
    pf = Planfile(str(tmp_path))
    for number in range(4):
        pf.create_ticket(name=f"Ticket {number}", labels=[f"l{number}"])
    pf.store.ensure_ticket_index()
    return pf


def _is_current(pf) -> bool:
    return pf.store._sqlite_ticket_index().is_current(pf.store._ticket_index_signature())


def _rows(pf) -> dict:
    connection = sqlite3.connect(pf.store._sqlite_ticket_index().path)
    try:
        return {
            row[0]: row[1:]
            for row in connection.execute(
                "SELECT id, sprint, status, queue, updated_at, ticket_json, summary_json FROM tickets"
            )
        }
    finally:
        connection.close()


def _assert_same_as_rebuild(pf) -> None:
    assert _is_current(pf)
    applied = _rows(pf)
    pf.store.ensure_ticket_index(force=True)
    assert applied == _rows(pf)


@pytest.mark.parametrize("operation", ["complete", "fail", "cancel"])
def test_index_is_current_after_a_ticket_is_finished(planfile, operation):
    if operation == "complete":
        planfile.complete_ticket("PLF-002", note="done", actor="t", reason="r")
    elif operation == "fail":
        planfile.fail_ticket("PLF-002", error="e", actor="t", reason="r")
    else:
        planfile.update_ticket("PLF-002", status="canceled", actor="t", reason="r")
    assert planfile.store.get_ticket("PLF-002", repair_index=False).status.value != "open"
    _assert_same_as_rebuild(planfile)


def test_index_is_current_after_a_create_that_archives_other_tickets(planfile, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(type(planfile.store), "_archive_completed_unlocked", lambda *a, **k: {"archived": 0})
        planfile.complete_ticket("PLF-003", note="done", actor="t", reason="r")
    assert _rows(planfile)["PLF-003"][0] == "current"
    original = type(planfile.store)._archive_completed_unlocked
    monkeypatch.setattr(
        type(planfile.store), "_archive_completed_unlocked", lambda self, **k: original(self, force=True)
    )
    config = planfile.store._read_config()
    config.setdefault("archive", {})["retain_terminal_tickets"] = 0
    planfile.store._write_config(config)
    planfile.create_ticket(name="Another")
    assert _rows(planfile)["PLF-003"][0].startswith("history-")
    _assert_same_as_rebuild(planfile)


def test_index_is_current_after_periodic_archiving(planfile, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(type(planfile.store), "_archive_completed_unlocked", lambda *a, **k: {"archived": 0})
        planfile.complete_ticket("PLF-004", note="done", actor="t", reason="r")
    config = planfile.store._read_config()
    config.setdefault("archive", {})["retain_terminal_tickets"] = 0
    planfile.store._write_config(config)
    report = planfile.store.archive_completed(force=True)
    assert report["archived"] == 1
    assert "_moved" not in report
    _assert_same_as_rebuild(planfile)


def test_idle_archiving_does_not_scan_the_index_sources(planfile, monkeypatch):
    monkeypatch.setattr(
        type(planfile.store), "_ticket_index_signature", lambda self: pytest.fail("scan under the store lock")
    )
    assert planfile.store.archive_completed()["archived"] == 0
