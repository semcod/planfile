"""Tests for ``planfile storage index-prepare`` and ``index-install``."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.commands import _build_app
from planfile.core import index_repair, prepared_index
from planfile.core.prepared_index import PreparedIndexError, install_index, prepare_index


@pytest.fixture
def project(tmp_path):
    """A store with an active index and tickets in two sprints."""
    root = tmp_path / "project"
    root.mkdir()
    pf = Planfile(str(root))
    for number in range(3):
        pf.create_ticket(name=f"Current {number}")
        pf.create_ticket(name=f"Later {number}", sprint="backlog")
    pf.store.configure_ticket_index(True)
    return pf


def _rows(path: Path) -> dict[str, list]:
    """The index content by column. ``position`` only orders the rows, and a catch-up appends."""
    with closing(sqlite3.connect(path)) as connection:
        connection.row_factory = sqlite3.Row
        content = {
            table: sorted(
                json.dumps({key: row[key] for key in row.keys() if key != "position"}, sort_keys=True)
                for row in connection.execute(f"SELECT * FROM {table}"))
            for table in ("tickets", "dependencies", "ticket_labels", "ticket_operational")
        }
        signature = connection.execute("SELECT value FROM meta WHERE key='source_signature'").fetchone()[0]
        return {**content, "signature": [signature]}


def _store(root: Path) -> dict[str, str]:
    """Every file of the store except the parsed copies (*.fast.json) that any read may refresh."""
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (root / ".planfile").rglob("*") if path.is_file() and not path.name.endswith(".fast.json")
    }


def _edit(path: Path, statement: str) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(statement)


def test_prepare_changes_nothing_in_the_store(project, tmp_path):
    root = tmp_path / "project"
    before = _store(root)
    report = prepare_index(project.store, tmp_path / "new.sqlite3")
    assert (report["tickets"], report["changed_during_build"]) == (6, False)
    assert _store(root) == before
    assert not list(tmp_path.glob("new.sqlite3-*"))
    with pytest.raises(PreparedIndexError, match="already exists"):
        prepare_index(project.store, tmp_path / "new.sqlite3")
    with pytest.raises(PreparedIndexError, match="outside"):
        prepare_index(project.store, root / ".planfile" / "new.sqlite3")


def test_install_catches_up_without_a_full_rebuild(project, tmp_path, monkeypatch):
    prepared = tmp_path / "new.sqlite3"
    prepare_index(project.store, prepared)
    first = project.list_tickets()[0]
    project.update_ticket(first.id, priority="high", labels=["changed"])
    project.create_ticket(name="Created later", blocked_by=[first.id])
    active = project.store._ticket_index_path
    old = _rows(active)

    def refuse(*_args, **_kwargs):
        raise AssertionError("full rebuild")

    monkeypatch.setattr(type(project.store), "_rebuild_ticket_index_unlocked", refuse)
    report = install_index(project.store, prepared)
    assert report["full_rebuild_expected"] is False
    assert report["reconciled"] >= 2
    assert project.store.ensure_ticket_index()["rebuilt"] is False
    assert _rows(Path(report["previous"])) == old
    installed = _rows(active)
    monkeypatch.undo()
    project.store.ensure_ticket_index(force=True)
    assert installed == _rows(active)
    assert len(installed["tickets"]) == 7
    assert not [path for path in active.parent.iterdir() if "installing" in path.name]


def test_install_says_when_a_full_rebuild_follows(project, tmp_path, monkeypatch):
    prepared = tmp_path / "new.sqlite3"
    prepare_index(project.store, prepared)
    for number in range(4):
        project.create_ticket(name=f"Many {number}")
    monkeypatch.setattr(index_repair, "MAX_REPAIR_TICKETS", 2)
    result = CliRunner().invoke(
        _build_app(), ["storage", "index-install", str(prepared), "--project", str(tmp_path / "project")])
    assert result.exit_code == 0, result.output
    assert "A full rebuild will follow" in result.output
    assert "Previous index: " in result.output
    monkeypatch.undo()
    assert project.store.ensure_ticket_index()["tickets"] == 10


@pytest.mark.parametrize(("statement", "message"), [
    ("UPDATE meta SET value='2' WHERE key='schema_version'", "schema version"),
    ("UPDATE meta SET value=json_set(value, '$[4]', 'old') WHERE key='source_signature'", "projection revision"),
    ("INSERT INTO projection_pending(id) VALUES('PLF-1')", "incomplete"),
])
def test_install_refuses_an_unsuitable_file(project, tmp_path, statement, message):
    prepared = tmp_path / "new.sqlite3"
    prepare_index(project.store, prepared)
    _edit(prepared, statement)
    before = _rows(project.store._ticket_index_path)
    with pytest.raises(PreparedIndexError, match=message):
        install_index(project.store, prepared)
    assert _rows(project.store._ticket_index_path) == before


def test_install_refuses_a_damaged_file(project, tmp_path):
    prepared = tmp_path / "new.sqlite3"
    prepare_index(project.store, prepared)
    data = bytearray(prepared.read_bytes())
    with closing(sqlite3.connect(prepared)) as connection:
        size = connection.execute("PRAGMA page_size").fetchone()[0]
        page = connection.execute("SELECT rootpage FROM sqlite_master WHERE name='tickets_source'").fetchone()[0]
    data[(page - 1) * size:page * size] = b"\xff" * size
    prepared.write_bytes(data)
    with pytest.raises(PreparedIndexError, match="damaged|not readable"):
        install_index(project.store, prepared)
    prepared.write_bytes(b"no database")
    with pytest.raises(PreparedIndexError, match="not readable"):
        install_index(project.store, prepared)
    with pytest.raises(PreparedIndexError, match="no prepared index"):
        install_index(project.store, tmp_path / "absent")


def test_install_refuses_while_the_index_is_in_use(project, tmp_path):
    prepared, active = tmp_path / "new.sqlite3", project.store._ticket_index_path
    prepare_index(project.store, prepared)
    inode = active.stat().st_ino
    with closing(sqlite3.connect(active)) as reader:
        reader.execute("SELECT COUNT(*) FROM tickets").fetchone()
        with pytest.raises(PreparedIndexError, match="Another process"):
            install_index(project.store, prepared)
    assert active.stat().st_ino == inode
    assert install_index(project.store, prepared)["full_rebuild_expected"] is False
    assert active.stat().st_ino != inode


def test_a_failed_replacement_keeps_the_active_index(project, tmp_path, monkeypatch):
    prepared, active = tmp_path / "new.sqlite3", project.store._ticket_index_path
    prepare_index(project.store, prepared)
    before = _rows(active)

    def fail(*_args):
        raise OSError("disk")

    monkeypatch.setattr(prepared_index.os, "replace", fail)
    with pytest.raises(OSError, match="disk"):
        install_index(project.store, prepared)
    monkeypatch.undo()
    assert _rows(active) == before
    assert project.store.ticket_index_status()["current"]


def test_a_damaged_active_index_is_kept_and_replaced(project, tmp_path):
    prepared, active = tmp_path / "new.sqlite3", project.store._ticket_index_path
    prepare_index(project.store, prepared)
    active.write_bytes(b"damaged")
    report = install_index(project.store, prepared)
    assert Path(report["previous"]).read_bytes() == b"damaged"
    assert project.store.ticket_index_status()["current"]


def test_the_commands_report_json_and_refusals(project, tmp_path):
    app, run, prepared = _build_app(), CliRunner(), tmp_path / "new.sqlite3"
    where = ["--project", str(tmp_path / "project"), "--json"]
    result = run.invoke(app, ["storage", "index-prepare", "--output", str(prepared), *where])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["tickets"] == 6
    result = run.invoke(app, ["storage", "index-install", str(prepared), *where])
    assert result.exit_code == 0, result.output
    assert os.path.exists(json.loads(result.stdout)["previous"])
    assert run.invoke(app, ["storage", "index-install", str(tmp_path / "absent"), *where]).exit_code == 1
    project.store.configure_ticket_index(False)
    with pytest.raises(PreparedIndexError, match="does not use"):
        install_index(project.store, prepared)
