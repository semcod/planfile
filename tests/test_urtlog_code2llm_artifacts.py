from __future__ import annotations

import subprocess
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace

import pytest

from planfile import Planfile
from planfile.importers import urtlog_artifacts
from planfile.mcp.server import handle_tool_call


@pytest.fixture
def artifacts(monkeypatch):
    digest = "ni:///sha-256;report"
    urn = "urn:semcod:code2llm:index"
    ref = {"urn": urn, "digest": digest, "role": "analysis-index", "size_bytes": 230}
    row = {
        "event_id": "code2llm-event", "repository": "semcod/code2llm",
        "kind": "log", "status": "succeeded", "source": "code2llm",
        "uri": {"raw": "proc://semcod/code2llm/generate-toon"},
        "metadata": {"scope": "code2llm/analysis", "revision": "head-1"},
        "inputs": [], "outputs": [ref],
    }
    other = {**row, "event_id": "planfile-event", "repository": "semcod/planfile"}
    rows = {event["event_id"]: event for event in (row, other)}
    records = {key: SimpleNamespace(repository=data["repository"], run_id="run", data=data)
               for key, data in rows.items()}
    store = SimpleNamespace(
        query=lambda ctx, *, repository, source, limit: [
            row for row in rows.values()
            if row["repository"] == repository and (not source or row["source"] == source)
        ][:limit],
        get_record=records.get,
        policy=SimpleNamespace(project_record=lambda record, ctx: deepcopy(record.data)),
    )
    raw = b"HEALTH[1]:\n  GOD metrics.py = 1301L (max CC=24)\n"
    vault_meta = {"digest": digest, "media_type": "text/plain"}
    vault = SimpleNamespace(get=lambda urn, ctx, run_id: (raw, vault_meta))

    @contextmanager
    def access():
        yield store, vault, object()

    monkeypatch.setattr(urtlog_artifacts, "artifact_access", access)
    return SimpleNamespace(
        row=row, vault=vault, vault_meta=vault_meta,
        args={"repository": row["repository"], "event_id": row["event_id"], "urn": urn, "digest": digest},
        raw=raw,
    )


def test_repository_filter_and_exact_artifact_read(artifacts):
    listing = handle_tool_call("planfile_urtlog_artifacts", {"repository": "semcod/planfile", "source": "code2llm"})
    assert [row["event_id"] for row in listing["events"]] == ["planfile-event"]
    result = handle_tool_call("planfile_urtlog_artifact_read", artifacts.args)
    assert result["content"].encode() == artifacts.raw and result["encoding"] == "utf-8"
    with pytest.raises(PermissionError):
        handle_tool_call("planfile_urtlog_artifact_read", {**artifacts.args, "repository": "semcod/planfile"})
    with pytest.raises(PermissionError):
        handle_tool_call("planfile_urtlog_artifact_read", {**artifacts.args, "digest": "wrong"})
    artifacts.vault_meta["digest"] = "rewritten"
    with pytest.raises(ValueError, match="digest differs"):
        handle_tool_call("planfile_urtlog_artifact_read", artifacts.args)


def test_artifact_access_rechecks_projected_and_vault_policies(artifacts):
    artifacts.row["outputs"][0]["redacted"] = True
    assert handle_tool_call("planfile_urtlog_artifacts", {"repository": "semcod/code2llm"})["events"][0]["artifacts"] == []
    with pytest.raises(PermissionError):
        handle_tool_call("planfile_urtlog_artifact_read", artifacts.args)
    artifacts.row["outputs"][0].pop("redacted")

    def deny(*args, **kwargs):
        raise PermissionError("vault ACL denied")

    artifacts.vault.get = deny
    with pytest.raises(PermissionError, match="vault ACL"):
        handle_tool_call("planfile_urtlog_artifact_read", artifacts.args)


def test_preview_then_idempotently_create_bound_ticket(artifacts, tmp_path, monkeypatch):
    monkeypatch.setenv("PLANFILE_MCP_PROJECT_ROOT", str(tmp_path))
    project = tmp_path / "code2llm"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    subprocess.run(["git", "-C", str(project), "remote", "add", "origin", "git@github.com:semcod/code2llm.git"], check=True)
    store = Planfile(str(project))
    preview = handle_tool_call("planfile_code2llm_reuse", artifacts.args)
    assert preview["applied"] is False
    assert not store.list_tickets(sprint="backlog")
    candidate, = preview["candidates"]
    assert candidate["files"] == ["code2llm/analysis/metrics.py"]
    assert candidate["source"]["context"]["urtlog_event_id"] == artifacts.args["event_id"]
    request = {**artifacts.args, "apply": True, "project_path": str(project),
               "finding_key": candidate["dedupe_key"]}
    monkeypatch.delenv("PLANFILE_MCP_ALLOW_MUTATION", raising=False)
    with pytest.raises(PermissionError, match="disabled"):
        handle_tool_call("planfile_code2llm_reuse", request)
    monkeypatch.setenv("PLANFILE_MCP_ALLOW_MUTATION", "1")
    with pytest.raises(PermissionError, match="destination"):
        handle_tool_call("planfile_code2llm_reuse", {**request, "repository": "semcod/planfile"})
    first, = handle_tool_call("planfile_code2llm_reuse", request)["tickets"]
    second, = handle_tool_call("planfile_code2llm_reuse", request)["tickets"]
    assert first["created"] and not second["created"] and first["id"] == second["id"]
    ticket = store.get_ticket(first["id"])
    assert ticket.source.context["artifact_urn"] == artifacts.args["urn"]
    assert ticket.source.context["repository"] == "semcod/code2llm"
    assert ticket.status == "open"
