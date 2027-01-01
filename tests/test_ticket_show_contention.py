"""``planfile ticket show`` is a read: it never rebuilds the index or waits for its lock."""

from __future__ import annotations

import json

import pytest
import yaml
from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.commands import app
from planfile.core.store import Store


@pytest.mark.parametrize("stale", [False, True])
def test_show_reads_current_data_without_index_maintenance(tmp_path, monkeypatch, stale):
    pf = Planfile(str(tmp_path))
    blocker = pf.create_ticket("Blocker")
    ticket = pf.create_ticket("Before", blocked_by=[blocker.id])
    config = tmp_path / ".planfile" / "config.yaml"
    data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    data.setdefault("storage", {})["index"] = "sqlite"
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    pf = Planfile(str(tmp_path))
    assert pf.store.ticket_index_enabled()
    pf.store.ensure_ticket_index(force=True)
    if stale:
        # The index keeps the old rows while another process changes the source.
        monkeypatch.setattr(Store, "ticket_index_enabled", lambda self: False)
        pf.update_ticket(ticket.id, name="After")
        pf.update_ticket(blocker.id, status="done")
        monkeypatch.undo()
        pf.store._ticket_index_invalidation_path.write_text("stale", encoding="ascii")

    def refuse(self, *args, **kwargs):
        raise AssertionError("a read must not wait for the index lock")

    monkeypatch.setattr(Store, "ticket_index_rebuild_lock", refuse)
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["ticket", "show", ticket.id, "--format", "json"])

    assert result.exit_code == 0, result.output
    shown = json.loads(result.output)
    assert shown["name"] == ("After" if stale else "Before")
    assert shown["blocker_states"] == {blocker.id: "done" if stale else "open"}
