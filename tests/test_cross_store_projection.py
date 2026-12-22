"""Tests for idempotent cross-store ticket projection and queue diagnostics."""

from __future__ import annotations

import json
import urllib.parse
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

from planfile import (
    Planfile,
    inspect_cross_store_queue,
    sync_cross_store_projections,
)
from planfile.cli.commands import _build_app
from planfile.core.claim_receipts import authoritative_store_identity


def _init_repo(root: Path, slug: str) -> Path:
    repo = root / slug.replace("/", "__")
    repo.mkdir(parents=True, exist_ok=True)
    git_dir = repo / ".git"
    git_dir.mkdir(exist_ok=True)
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git_dir / "config").write_text(
        f'[remote "origin"]\n\turl = https://github.com/{slug}.git\n',
        encoding="utf-8",
    )
    Planfile(str(repo))
    return repo


def _create_fixed(
    repo: Path,
    ticket_id: str,
    *,
    name: str,
    status: str = "open",
    labels: list[str] | None = None,
    blocked_by: list[str] | None = None,
    external_blocked_by: list[str] | None = None,
    acceptance_criteria: list[str] | None = None,
    description: str | None = None,
) -> Any:
    from planfile.core.models import Ticket

    pf = Planfile(str(repo))
    t = pf.store._create_ticket_unlocked(
        Ticket(
            id=ticket_id,
            name=name,
            status=status,
            sprint="current" if status == "open" else "history-2026-11-21",
            labels=list(labels or []),
            blocked_by=list(blocked_by or []),
            external_blocked_by=list(external_blocked_by or []),
            acceptance_criteria=list(acceptance_criteria or [f"Verify {ticket_id}"]),
            description=description or f"Spec for {ticket_id}",
        )
    )
    return t


def _build_voice_mesh_fixture(tmp_path: Path, *, wire_sources: bool = True) -> dict[str, Any]:
    heyasa = _init_repo(tmp_path, "heyasa/heyasa")
    heyasa_lab = _init_repo(tmp_path, "heyasa/heyasa-lab")
    willmux = _init_repo(tmp_path, "heyasa/willmux")
    oqllm_proxy = _init_repo(tmp_path, "oqllm/proxy")
    subllm = _init_repo(tmp_path, "subactor/subllm")
    central = _init_repo(tmp_path, "subactor/central")

    # Foreign repos with colliding PLF-002 and PLF-004 IDs
    foreign_a = _init_repo(tmp_path, "semcod/projan")
    foreign_b = _init_repo(tmp_path, "semcod/unrelated")
    _create_fixed(foreign_a, "PLF-002", name="Foreign PLF-002", status="open")
    _create_fixed(foreign_b, "PLF-004", name="Foreign PLF-004", status="done")

    _create_fixed(
        willmux,
        "PLF-25981",
        name="Release native Willmux kiosk package",
        status="open",
        labels=["voice-mesh-next-20261121", "dedupe:voice-mesh-next-20261121-native-package"],
    )
    _create_fixed(
        willmux,
        "PLF-25982",
        name="Qualify Polish mic audio on .70",
        status="open",
        labels=["voice-mesh-next-20261121"],
    )
    _create_fixed(
        oqllm_proxy,
        "PLF-002",
        name="Qualify STT host failover",
        status="done",
        labels=["voice-mesh-next-20261121"],
    )
    _create_fixed(
        heyasa_lab,
        "PLF-004",
        name="Deploy versioned Willmux kiosk on .70",
        status="blocked",
        labels=["voice-mesh-next-20261121"],
        external_blocked_by=["heyasa/willmux:PLF-25981"] if wire_sources else [],
    )
    _create_fixed(
        subllm,
        "STARTER-048",
        name="Compare Parakeet INT8 and Whisper",
        status="blocked",
        labels=["voice-mesh-next-20261121"],
        external_blocked_by=["heyasa/willmux:PLF-25982"] if wire_sources else [],
    )
    _create_fixed(
        willmux,
        "PLF-25983",
        name="Retire STT compatibility adapter",
        status="blocked",
        labels=["voice-mesh-next-20261121"],
        blocked_by=["PLF-25981"],
        external_blocked_by=["heyasa/heyasa-lab:PLF-004"] if wire_sources else [],
    )
    _create_fixed(
        heyasa,
        "PLF-29373",
        name="Qualify physical CoreS3 voice mesh",
        status="blocked",
        labels=["voice-mesh-next-20261121"],
        external_blocked_by=(
            ["heyasa/heyasa-lab:PLF-004", "oqllm/proxy:PLF-002"] if wire_sources else []
        ),
    )

    store_map = {
        "heyasa/heyasa": heyasa,
        "heyasa/heyasa-lab": heyasa_lab,
        "heyasa/willmux": willmux,
        "oqllm/proxy": oqllm_proxy,
        "subactor/subllm": subllm,
        "semcod/projan": foreign_a,
        "semcod/unrelated": foreign_b,
    }
    specs = {
        "tickets": [
            {"ref": "heyasa/willmux:PLF-25981"},
            {"ref": "heyasa/willmux:PLF-25982"},
            {"ref": "oqllm/proxy:PLF-002"},
            {"ref": "heyasa/heyasa-lab:PLF-004", "external_blocked_by": ["heyasa/willmux:PLF-25981"]},
            {"ref": "subactor/subllm:STARTER-048", "external_blocked_by": ["heyasa/willmux:PLF-25982"]},
            {
                "ref": "heyasa/willmux:PLF-25983",
                "local_blocked_by": ["PLF-25981"],
                "external_blocked_by": ["heyasa/heyasa-lab:PLF-004"],
            },
            {
                "ref": "heyasa/heyasa:PLF-29373",
                "external_blocked_by": ["heyasa/heyasa-lab:PLF-004", "oqllm/proxy:PLF-002"],
            },
        ]
    }
    return {
        "repos": store_map,
        "central": central,
        "specs": specs,
    }


def test_voice_mesh_seven_tickets_binding_and_collision_isolation(tmp_path: Path) -> None:
    fx = _build_voice_mesh_fixture(tmp_path, wire_sources=True)
    report = sync_cross_store_projections(
        fx["specs"],
        target_planfile=fx["central"],
        store_map=fx["repos"],
        group_label="voice-mesh-next-20261121",
        apply=True,
    )
    assert report["ok"] is True
    assert report["executors_invoked"] == 0
    assert report["summary"]["total_tickets"] == 7
    assert report["summary"]["created"] == 7
    assert report["summary"]["duplicates"] == 0

    central_pf = Planfile(str(fx["central"]))
    projected = central_pf.list_tickets(sprint="all")
    assert len(projected) == 7

    by_ref = {item["ref"]: item for item in report["items"]}
    proxy_store_id = authoritative_store_identity(Planfile(str(fx["repos"]["oqllm/proxy"])).store)
    lab_store_id = authoritative_store_identity(Planfile(str(fx["repos"]["heyasa/heyasa-lab"])).store)
    foreign_a_id = authoritative_store_identity(Planfile(str(fx["repos"]["semcod/projan"])).store)
    foreign_b_id = authoritative_store_identity(Planfile(str(fx["repos"]["semcod/unrelated"])).store)

    assert by_ref["oqllm/proxy:PLF-002"]["store_identity"] == proxy_store_id != foreign_a_id
    assert by_ref["heyasa/heyasa-lab:PLF-004"]["store_identity"] == lab_store_id != foreign_b_id
    proxy_target = central_pf.get_ticket(by_ref["oqllm/proxy:PLF-002"]["target_ticket_id"])
    assert proxy_target is not None
    assert proxy_target.name == "Qualify STT host failover"


def test_queue_readback_diagnostics_and_missing_qualification_reporting(tmp_path: Path) -> None:
    fx = _build_voice_mesh_fixture(tmp_path, wire_sources=False)
    before = inspect_cross_store_queue(
        fx["specs"],
        target_planfile=fx["central"],
        store_map=fx["repos"],
    )
    assert before["ok"] is False
    assert before["executors_invoked"] == 0
    before_items = {it["ref"]: it for it in before["items"]}
    assert "not_projected" in before_items["heyasa/willmux:PLF-25981"]["missing_qualification"]
    assert "source_missing_external_blocked_by:heyasa/willmux:PLF-25981" in (
        before_items["heyasa/heyasa-lab:PLF-004"]["missing_dependencies"]
    )

    fx_wired = _build_voice_mesh_fixture(tmp_path / "wired", wire_sources=True)
    sync_cross_store_projections(
        fx_wired["specs"],
        target_planfile=fx_wired["central"],
        store_map=fx_wired["repos"],
        group_label="voice-mesh-next-20261121",
        apply=True,
    )
    after = inspect_cross_store_queue(
        fx_wired["specs"],
        target_planfile=fx_wired["central"],
        store_map=fx_wired["repos"],
    )
    assert after["ok"] is True
    assert after["executors_invoked"] == 0
    assert after["summary"]["mismatch_count"] == 0
    for item in after["items"]:
        assert item["source_matches_target"] is True
        assert item["criteria_matches"] is True
        assert item["status_aligned"] is True
        assert item["duplicate_count"] == 0
        assert item["missing_qualification"] == []
        assert item["missing_dependencies"] == []


def test_voice_mesh_stage_gating_and_release_on_predecessor_completion(tmp_path: Path) -> None:
    fx = _build_voice_mesh_fixture(tmp_path, wire_sources=True)
    first = sync_cross_store_projections(
        fx["specs"],
        target_planfile=fx["central"],
        store_map=fx["repos"],
        group_label="voice-mesh-next-20261121",
        apply=True,
    )
    items1 = {it["ref"]: it for it in first["items"]}
    assert items1["heyasa/willmux:PLF-25981"]["stage_state"] == "ready"
    assert items1["heyasa/willmux:PLF-25982"]["stage_state"] == "ready"
    assert items1["oqllm/proxy:PLF-002"]["stage_state"] == "satisfied"
    for held_ref in (
        "heyasa/heyasa-lab:PLF-004",
        "subactor/subllm:STARTER-048",
        "heyasa/willmux:PLF-25983",
        "heyasa/heyasa:PLF-29373",
    ):
        assert items1[held_ref]["stage_state"] == "held"
        assert items1[held_ref]["target_status"] == "blocked"

    # Complete willmux:PLF-25981 -> simulate reopening heyasa-lab:PLF-004 as open once ready
    Planfile(str(fx["repos"]["heyasa/willmux"])).complete_ticket("PLF-25981", note="ok")
    Planfile(str(fx["repos"]["heyasa/heyasa-lab"])).update_ticket("PLF-004", status="open")
    second = sync_cross_store_projections(
        fx["specs"],
        target_planfile=fx["central"],
        store_map=fx["repos"],
        group_label="voice-mesh-next-20261121",
        apply=True,
    )
    items2 = {it["ref"]: it for it in second["items"]}
    assert items2["heyasa/heyasa-lab:PLF-004"]["stage_state"] == "ready"
    assert items2["heyasa/heyasa-lab:PLF-004"]["target_status"] == "open"
    assert items2["heyasa/willmux:PLF-25983"]["stage_state"] == "held"
    assert items2["heyasa/heyasa:PLF-29373"]["stage_state"] == "held"

    # Complete heyasa-lab:PLF-004 -> releases both PLF-25983 and PLF-29373 once open
    Planfile(str(fx["repos"]["heyasa/heyasa-lab"])).complete_ticket("PLF-004", note="ok")
    Planfile(str(fx["repos"]["heyasa/willmux"])).update_ticket("PLF-25983", status="open")
    Planfile(str(fx["repos"]["heyasa/heyasa"])).update_ticket("PLF-29373", status="open")
    third = sync_cross_store_projections(
        fx["specs"],
        target_planfile=fx["central"],
        store_map=fx["repos"],
        group_label="voice-mesh-next-20261121",
        apply=True,
    )
    items3 = {it["ref"]: it for it in third["items"]}
    assert items3["heyasa/willmux:PLF-25983"]["stage_state"] == "ready"
    assert items3["heyasa/heyasa:PLF-29373"]["stage_state"] == "ready"
    assert items3["subactor/subllm:STARTER-048"]["stage_state"] == "held"


def test_idempotent_reprocessing_preserves_fields_without_duplicates(tmp_path: Path) -> None:
    fx = _build_voice_mesh_fixture(tmp_path, wire_sources=True)
    run1 = sync_cross_store_projections(
        fx["specs"],
        target_planfile=fx["central"],
        store_map=fx["repos"],
        group_label="voice-mesh-next-20261121",
        apply=True,
    )
    assert run1["summary"]["created"] == 7

    run2 = sync_cross_store_projections(
        fx["specs"],
        target_planfile=fx["central"],
        store_map=fx["repos"],
        group_label="voice-mesh-next-20261121",
        apply=True,
    )
    assert run2["summary"]["created"] == 0
    assert run2["summary"]["updated"] == 0
    assert run2["summary"]["unchanged"] == 7
    assert run2["summary"]["duplicates"] == 0
    assert [it["target_ticket_id"] for it in run1["items"]] == [
        it["target_ticket_id"] for it in run2["items"]
    ]
    assert len(Planfile(str(fx["central"])).list_tickets(sprint="all")) == 7


def test_http_api_adapter_strict_schema_without_external_blocked_by(tmp_path: Path) -> None:
    fx = _build_voice_mesh_fixture(tmp_path, wire_sources=True)
    store = Planfile(str(fx["central"]))
    archived_sprints: dict[str, str] = {}

    def fake_http(method: str, url: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        if method == "GET" and path == "/openapi.json":
            return 200, {
                "components": {
                    "schemas": {
                        "TicketCreate": {"properties": {"name": {}, "labels": {}, "dedupe_key": {}}},
                        "TicketUpdate": {"properties": {"status": {}, "blocked_by": {}, "labels": {}}},
                    }
                }
            }
        if method == "GET" and path == "/tickets":
            qs = urllib.parse.parse_qs(parsed.query)
            label = (qs.get("label") or [None])[0]
            sprint_q = (qs.get("sprint") or ["current"])[0]
            view_q = (qs.get("view") or [None])[0]
            rows = []
            for t in store.list_tickets(sprint="all"):
                row = t.model_dump(mode="json")
                if t.id in archived_sprints:
                    row["sprint"] = archived_sprints[t.id]
                rows.append(row)
            # Enforce server.py legacy_unbounded_request rule: sprint=all without explicit view falls back to current
            if sprint_q != "all" or view_q is None:
                rows = [r for r in rows if r.get("sprint") == "current"]
            if label:
                rows = [r for r in rows if label in (r.get("labels") or [])]
            return 200, rows
        if method == "POST" and path == "/tickets":
            assert body is not None
            if "external_blocked_by" in body:
                return 422, {"detail": "extra_forbidden:external_blocked_by"}
            from planfile.core.models import TicketSource

            t, _ = store.create_ticket_deduplicated(
                name=body["name"],
                priority=body.get("priority") or "normal",
                sprint=body.get("sprint") or "current",
                description=body.get("description"),
                acceptance_criteria=body.get("acceptance_criteria") or [],
                labels=body.get("labels") or [],
                dedupe_key=body.get("dedupe_key"),
                source=TicketSource(**body["source"]) if body.get("source") else None,
            )
            return 201, t.model_dump(mode="json")
        if method == "PATCH" and path.startswith("/tickets/"):
            assert body is not None
            if "external_blocked_by" in body:
                return 422, {"detail": "extra_forbidden:external_blocked_by"}
            tid = urllib.parse.unquote(path.split("/tickets/", 1)[1])
            updates = dict(body)
            actor = updates.pop("actor", None)
            reason = updates.pop("reason", None)
            t = store.update_ticket(tid, actor=actor, reason=reason, **updates)
            assert t is not None
            if t.status.value in {"done", "blocked"}:
                archived_sprints[tid] = "history-2026-12-22"
            return 200, t.model_dump(mode="json")
        raise AssertionError(f"Unexpected HTTP call: {method} {url}")

    res1 = sync_cross_store_projections(
        fx["specs"],
        target_api_url="http://mock-central.local:18769",
        store_map=fx["repos"],
        group_label="voice-mesh-next-20261121",
        apply=True,
        http_request=fake_http,
    )
    assert res1["ok"] is True
    assert res1["summary"]["created"] == 7

    res2 = sync_cross_store_projections(
        fx["specs"],
        target_api_url="http://mock-central.local:18769",
        store_map=fx["repos"],
        group_label="voice-mesh-next-20261121",
        apply=True,
        http_request=fake_http,
    )
    assert res2["ok"] is True
    assert res2["summary"]["created"] == 0
    assert res2["summary"]["updated"] == 0
    assert res2["summary"]["unchanged"] == 7
    assert res2["summary"]["duplicates"] == 0

    diag = inspect_cross_store_queue(
        fx["specs"],
        target_api_url="http://mock-central.local:18769",
        store_map=fx["repos"],
        http_request=fake_http,
    )
    assert diag["ok"] is True
    assert diag["summary"]["mismatch_count"] == 0


def test_cli_cross_store_project_dry_run_apply_and_inspect(tmp_path: Path) -> None:
    fx = _build_voice_mesh_fixture(tmp_path, wire_sources=True)
    ws = tmp_path / "ws"
    ws.mkdir()
    for slug, path in fx["repos"].items():
        org_dir = ws / slug.split("/")[0]
        org_dir.mkdir(exist_ok=True)
        path.rename(org_dir / slug.split("/")[1])
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(fx["specs"]), encoding="utf-8")

    runner = CliRunner()
    root_app = _build_app(ticket_only=False)
    ticket_app = _build_app(ticket_only=True)
    dry = runner.invoke(
        root_app,
        [
            "cross-store-project",
            "--spec-file",
            str(spec_file),
            "--workspace-root",
            str(ws),
            "--target-project",
            str(fx["central"]),
            "--group-label",
            "voice-mesh-next-20261121",
            "--format",
            "json",
        ],
    )
    assert dry.exit_code == 0, dry.output
    dry_data = json.loads(dry.stdout)
    assert dry_data["mode"] == "dry-run"
    assert dry_data["executors_invoked"] == 0

    pre_inspect = runner.invoke(
        ticket_app,
        [
            "ticket",
            "cross-store-project",
            "--spec-file",
            str(spec_file),
            "--workspace-root",
            str(ws),
            "--target-project",
            str(fx["central"]),
            "--inspect-only",
            "--fail-on-mismatch",
            "--format",
            "json",
        ],
    )
    assert pre_inspect.exit_code == 1

    applied = runner.invoke(
        root_app,
        [
            "cross-store-project",
            "--spec-file",
            str(spec_file),
            "--workspace-root",
            str(ws),
            "--target-project",
            str(fx["central"]),
            "--group-label",
            "voice-mesh-next-20261121",
            "--apply",
            "--format",
            "json",
        ],
    )
    assert applied.exit_code == 0, applied.output
    applied_data = json.loads(applied.stdout)
    assert applied_data["summary"]["created"] == 7

    post_inspect = runner.invoke(
        ticket_app,
        [
            "ticket",
            "cross-store-project",
            "--spec-file",
            str(spec_file),
            "--workspace-root",
            str(ws),
            "--target-project",
            str(fx["central"]),
            "--inspect-only",
            "--fail-on-mismatch",
            "--format",
            "json",
        ],
    )
    assert post_inspect.exit_code == 0, post_inspect.output
    assert json.loads(post_inspect.stdout)["ok"] is True
