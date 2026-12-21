"""Tests for qualified cross-store dependencies and readiness evaluation."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from planfile import (
    CROSS_STORE_READINESS_SCHEMA,
    Planfile,
    Ticket,
    evaluate_cross_store_graph,
    evaluate_executable_candidate,
    executable_queue,
    parse_qualified_ticket_ref,
    resolve_qualified_ticket,
)
from planfile.core.decompose import prune_dangling_dependencies


def _git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_AUTHOR_NAME", "Test Bot")
    env.setdefault("GIT_AUTHOR_EMAIL", "bot@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "Test Bot")
    env.setdefault("GIT_COMMITTER_EMAIL", "bot@example.com")
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return proc.stdout.strip()


def _init_git_repo(repo: Path, remote_slug: str) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "remote", "add", "origin", f"https://github.com/{remote_slug}.git")
    (repo / "README.md").write_text(f"# {remote_slug}\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "Initial commit")


def _create_with_fixed_id(repo: Path, target_id: str, **kwargs) -> Ticket:
    pf = Planfile(repo)
    target_status = kwargs.pop("status", "open")
    ticket = Ticket(id=target_id, **kwargs)
    created = pf.store._create_ticket_unlocked(ticket)
    if str(target_status) == "done":
        created = pf.complete_ticket(created.id, note="Done in fixture")
    elif str(target_status) == "blocked":
        created = pf.block_ticket(created.id, reason="Blocked in fixture")
    reloaded = pf.get_ticket(target_id)
    assert reloaded is not None
    return reloaded


def test_parse_qualified_ticket_ref_valid_and_rejects_bare_ids() -> None:
    ref1 = parse_qualified_ticket_ref("Semcod/GitEv:PLF-043")
    assert ref1.kind == "repository"
    assert ref1.repository == "semcod/gitev"
    assert ref1.store_key == "semcod/gitev"
    assert ref1.ticket_id == "PLF-043"
    assert ref1.canonical == "semcod/gitev:PLF-043"

    ref2 = parse_qualified_ticket_ref("heyasa/willman:PLF-31292")
    assert ref2.canonical == "heyasa/willman:PLF-31292"

    ref3 = parse_qualified_ticket_ref("workspace:/tmp/ws/:PLF-26088")
    assert ref3.kind == "workspace"
    assert ref3.workspace_path == "/tmp/ws"
    assert ref3.store_key == "workspace:/tmp/ws"
    assert ref3.ticket_id == "PLF-26088"
    assert ref3.canonical == "workspace:/tmp/ws:PLF-26088"

    for bare in ("PLF-003", "PLF-19986", "GITHUB-89", "", "  ", "a b:PLF-1", "a:b:PLF-1"):
        with pytest.raises(ValueError):
            parse_qualified_ticket_ref(bare)

    for bad_ws in (
        "workspace:relative/path:PLF-1",
        "workspace:/tmp/../escape:PLF-1",
        "workspace:/tmp\\win:PLF-1",
        "../evil/repo:PLF-1",
        "semcod/gitev:bad",
    ):
        with pytest.raises(ValueError):
            parse_qualified_ticket_ref(bad_ws)

    ticket = Ticket(
        id="PLF-10",
        name="Normalized external deps",
        external_blocked_by=[
            "Semcod/GitEv:PLF-043",
            "semcod/gitev:PLF-043",
            "workspace:/tmp/ws/:PLF-26088",
        ],
    )
    assert ticket.external_blocked_by == [
        "semcod/gitev:PLF-043",
        "workspace:/tmp/ws:PLF-26088",
    ]
    with pytest.raises(ValidationError):
        Ticket(id="PLF-11", name="Reject bare", external_blocked_by=["PLF-003"])


def test_bare_id_collision_isolation_across_stores(tmp_path: Path) -> None:
    ws = tmp_path / "github"
    projan = ws / "semcod" / "projan"
    gitev = ws / "semcod" / "gitev"
    other = ws / "semcod" / "other"
    _init_git_repo(projan, "semcod/projan")
    _init_git_repo(gitev, "semcod/gitev")
    _init_git_repo(other, "semcod/other")

    _create_with_fixed_id(projan, "PLF-003", name="Open projan PLF-003")
    _create_with_fixed_id(gitev, "PLF-003", name="Done gitev PLF-003", status="done")
    _create_with_fixed_id(gitev, "GITHUB-89", name="Done gitev GITHUB-89", status="done")
    _create_with_fixed_id(other, "GITHUB-89", name="Open other GITHUB-89")

    pf_gitev = Planfile(gitev)
    blocked_t = pf_gitev.create_ticket(
        name="Needs projan PLF-003",
        external_blocked_by=["semcod/projan:PLF-003"],
    )
    ready_t = pf_gitev.create_ticket(
        name="Needs gitev GITHUB-89",
        external_blocked_by=["semcod/gitev:GITHUB-89"],
    )

    eval_blocked = evaluate_executable_candidate(blocked_t, pf=pf_gitev, workspace_root=ws)
    assert eval_blocked.executable is False
    assert eval_blocked.reason == "external_blocked_by:semcod/projan:PLF-003"
    assert eval_blocked.category == "dependency_unresolved"

    eval_ready = evaluate_executable_candidate(ready_t, pf=pf_gitev, workspace_root=ws)
    assert eval_ready.executable is True
    assert eval_ready.reason == ""


def test_executable_queue_external_blocked_by_fail_closed_and_resumption(tmp_path: Path) -> None:
    ws = tmp_path / "github"
    upstream = ws / "semcod" / "upstream"
    downstream = ws / "semcod" / "downstream"
    _init_git_repo(upstream, "semcod/upstream")
    _init_git_repo(downstream, "semcod/downstream")

    pf_up = Planfile(upstream)
    dep = pf_up.create_ticket(name="Archived prereq", sprint="history-2026-11-21")

    pf_down = Planfile(downstream)
    missing_store_t = pf_down.create_ticket(
        name="Unknown external store",
        external_blocked_by=["ghost/missing:PLF-1"],
    )
    waiting_t = pf_down.create_ticket(
        name="Waits on upstream",
        external_blocked_by=[f"semcod/upstream:{dep.id}"],
    )

    # Without workspace_root or store_map, runnability_skip_reason must fail closed.
    assert (
        pf_down.runnability_skip_reason(waiting_t)
        == f"external_store_unavailable:semcod/upstream:{dep.id}"
    )

    rep_before = executable_queue(pf_down, workspace_root=ws)
    assert rep_before["candidate_ids"] == []
    skipped = {item["id"]: item for item in rep_before["skipped"]}
    assert skipped[missing_store_t.id]["reason"] == "external_store_unavailable:ghost/missing:PLF-1"
    assert skipped[missing_store_t.id]["category"] == "dependency_unresolved"
    assert skipped[waiting_t.id]["reason"] == f"external_blocked_by:semcod/upstream:{dep.id}"
    assert (
        pf_down.runnability_skip_reason(waiting_t, workspace_root=ws)
        == f"external_blocked_by:semcod/upstream:{dep.id}"
    )

    # prune_dangling_dependencies must keep external_blocked_by and never synthesize ghost blocked_by.
    prune_report = prune_dangling_dependencies(pf_down)
    assert prune_report["cleaned"] == []
    reloaded = pf_down.get_ticket(waiting_t.id)
    assert reloaded is not None
    assert reloaded.blocked_by == []
    assert reloaded.external_blocked_by == [f"semcod/upstream:{dep.id}"]

    # Completing the archived prerequisite resumes waiting_t cleanly.
    pf_up.complete_ticket(dep.id, note="Landed in history sprint")
    assert pf_down.runnability_skip_reason(reloaded, workspace_root=ws) == ""
    rep_after = executable_queue(pf_down, workspace_root=ws)
    assert rep_after["candidate_ids"] == [waiting_t.id]
    assert rep_after["candidates"][0]["external_blocked_by"] == [f"semcod/upstream:{dep.id}"]


def test_cross_store_cycle_detection_and_readonly_guarantee(tmp_path: Path) -> None:
    ws = tmp_path / "github"
    a_dir = ws / "org" / "repo-a"
    b_dir = ws / "org" / "repo-b"
    c_dir = ws / "org" / "repo-c"
    for d, slug in ((a_dir, "org/repo-a"), (b_dir, "org/repo-b"), (c_dir, "org/repo-c")):
        _init_git_repo(d, slug)

    t_a = Planfile(a_dir).create_ticket(name="Task A", external_blocked_by=["org/repo-b:PLF-001"])
    t_b = Planfile(b_dir).create_ticket(name="Task B", external_blocked_by=["org/repo-c:PLF-001"])
    t_c = Planfile(c_dir).create_ticket(name="Task C", external_blocked_by=["org/repo-a:PLF-001"])

    before_snapshots = {
        p: p.read_bytes()
        for repo in (a_dir, b_dir, c_dir)
        for p in sorted((repo / ".planfile" / "sprints").glob("*.yaml"))
    }

    report = evaluate_cross_store_graph(
        [
            (f"org/repo-a:{t_a.id}", f"org/repo-b:{t_b.id}"),
            (f"org/repo-b:{t_b.id}", f"org/repo-c:{t_c.id}"),
        ],
        workspace_root=ws,
    )
    assert report["schema"] == CROSS_STORE_READINESS_SCHEMA
    assert report["ok"] is False
    assert report["has_cycles"] is True
    assert report["executors_invoked"] == 0
    assert len(report["cycles"]) >= 1
    for node_id in (f"org/repo-a:{t_a.id}", f"org/repo-b:{t_b.id}", f"org/repo-c:{t_c.id}"):
        assert report["nodes"][node_id]["in_cycle"] is True
        assert report["nodes"][node_id]["ready"] is False

    after_snapshots = {
        p: p.read_bytes()
        for repo in (a_dir, b_dir, c_dir)
        for p in sorted((repo / ".planfile" / "sprints").glob("*.yaml"))
    }
    assert after_snapshots == before_snapshots


def test_voice_mesh_five_repo_fixture_and_git_slug_aliasing(tmp_path: Path) -> None:
    ws = tmp_path / "github"
    proxy = ws / "oqllm" / "proxy"
    subllm = ws / "subactor" / "subllm"
    planfile_repo = ws / "semcod" / "planfile"
    # Alias layout: folder under paxlet-com/, git remote is heyasa/*, plus heyasa symlink -> paxlet-com
    heyasa_dir = ws / "paxlet-com" / "heyasa"
    heyasa_lab = ws / "paxlet-com" / "heyasa-lab"
    willmux = ws / "paxlet-com" / "willmux"

    for repo, slug in (
        (proxy, "oqllm/proxy"),
        (subllm, "subactor/subllm"),
        (planfile_repo, "semcod/planfile"),
        (heyasa_dir, "heyasa/heyasa"),
        (heyasa_lab, "heyasa/heyasa-lab"),
        (willmux, "heyasa/willmux"),
    ):
        _init_git_repo(repo, slug)
    (ws / "heyasa").symlink_to(ws / "paxlet-com")

    _create_with_fixed_id(
        proxy, "PLF-002", name="STT failover", sprint="history-2026-11-21", status="done"
    )
    _create_with_fixed_id(
        willmux, "PLF-25981", name="Native kiosk package", status="open"
    )
    _create_with_fixed_id(
        willmux, "PLF-25982", name="Polish mic qualification", status="open"
    )
    _create_with_fixed_id(
        willmux,
        "PLF-25983",
        name="Retire STT compat adapter",
        sprint="history-2026-11-21",
        status="blocked",
        blocked_by=["PLF-25981"],
    )
    _create_with_fixed_id(
        heyasa_lab, "PLF-004", name="Deploy kiosk on .70", sprint="history-2026-11-21", status="blocked"
    )
    _create_with_fixed_id(
        subllm, "STARTER-048", name="Parakeet vs Whisper", sprint="history-2026-11-21", status="blocked"
    )
    _create_with_fixed_id(
        heyasa_dir, "PLF-29373", name="Voice mesh on CoreS3", sprint="history-2026-11-21", status="blocked"
    )
    _create_with_fixed_id(
        heyasa_dir, "PLF-29381", name="Track first Heyasa execution", status="open"
    )
    _create_with_fixed_id(
        planfile_repo, "PLF-29322", name="Bind voice mesh stores", status="open"
    )

    obs_proxy = resolve_qualified_ticket("oqllm/proxy:PLF-002", workspace_root=ws)
    assert obs_proxy.observable is True
    assert obs_proxy.found is True
    assert obs_proxy.satisfied is True
    assert obs_proxy.sprint == "history-2026-11-21"

    obs_willmux = resolve_qualified_ticket("heyasa/willmux:PLF-25981", workspace_root=ws)
    assert obs_willmux.observable is True
    assert obs_willmux.found is True

    edges = [
        ("heyasa/heyasa:PLF-29373", "heyasa/heyasa-lab:PLF-004"),
        ("heyasa/heyasa:PLF-29373", "oqllm/proxy:PLF-002"),
        ("heyasa/heyasa-lab:PLF-004", "heyasa/willmux:PLF-25981"),
        ("heyasa/willmux:PLF-25983", "heyasa/willmux:PLF-25981"),
        ("heyasa/willmux:PLF-25983", "heyasa/heyasa-lab:PLF-004"),
        ("subactor/subllm:STARTER-048", "heyasa/willmux:PLF-25982"),
        ("heyasa/heyasa:PLF-29381", "semcod/planfile:PLF-29322"),
    ]
    report = evaluate_cross_store_graph(edges, workspace_root=ws)
    assert report["ok"] is True
    assert report["has_cycles"] is False
    assert report["executors_invoked"] == 0
    assert report["summary"]["satisfied_edges"] == 1
    assert report["nodes"]["heyasa/heyasa:PLF-29381"]["ready"] is False
    assert report["nodes"]["semcod/planfile:PLF-29322"]["ready"] is True
    assert report["nodes"]["heyasa/willmux:PLF-25983"]["native_blocked_by"] == ["PLF-25981"]


def test_projan_gitev_24_edge_fixture_with_workspace_ref(tmp_path: Path) -> None:
    ws = tmp_path / "github"
    Planfile(ws).create_ticket(name="G6 parity")
    _create_with_fixed_id(ws, "PLF-26088", name="G6 behavior parity", status="open")

    repos = {
        "semcod/gitev": ws / "semcod" / "gitev",
        "semcod/koru": ws / "semcod" / "koru",
        "semcod/projan": ws / "semcod" / "projan",
        "semcod/code2llm": ws / "semcod" / "code2llm",
        "heyasa/willman": ws / "paxlet-com" / "willman",
        "oqllm/api": ws / "oqllm" / "api",
    }
    for slug, path in repos.items():
        _init_git_repo(path, slug)

    # Deliberately collide PLF-003 across projan (open) and gitev (unrelated open)
    _create_with_fixed_id(repos["semcod/projan"], "PLF-003", name="Projan API", status="open")
    _create_with_fixed_id(repos["semcod/projan"], "PLF-004", name="Projan inc", status="open")
    _create_with_fixed_id(repos["semcod/gitev"], "PLF-003", name="Unrelated GitEv ticket", status="done")
    _create_with_fixed_id(repos["semcod/gitev"], "PLF-009", name="CLI exit status", status="open")
    _create_with_fixed_id(repos["semcod/gitev"], "PLF-043", name="Projan release", status="done")
    _create_with_fixed_id(
        repos["semcod/gitev"],
        "PLF-046",
        name="Adopt upstream API",
        status="blocked",
        blocked_by=["PLF-043"],
    )
    _create_with_fixed_id(repos["semcod/code2llm"], "PLF-22346", name="Worktree filter", status="open")
    _create_with_fixed_id(repos["semcod/code2llm"], "PLF-22347", name="Determinism", status="open")
    _create_with_fixed_id(repos["heyasa/willman"], "PLF-31294", name="Continuous loop", status="open")
    _create_with_fixed_id(repos["heyasa/willman"], "PLF-31295", name="Live pilot", status="open")
    _create_with_fixed_id(repos["semcod/koru"], "PLF-26010", name="Koru admission", status="done")

    edges = [
        {"dependent": "semcod/projan:PLF-004", "prerequisite": "semcod/projan:PLF-003"},
        {"dependent": "semcod/gitev:PLF-046", "prerequisite": "semcod/gitev:PLF-043"},
        {"dependent": "semcod/gitev:PLF-046", "prerequisite": "semcod/projan:PLF-003"},
        {"dependent": "semcod/gitev:PLF-046", "prerequisite": "semcod/code2llm:PLF-22346"},
        {"dependent": "semcod/gitev:PLF-046", "prerequisite": "semcod/code2llm:PLF-22347"},
        {"dependent": "heyasa/willman:PLF-31294", "prerequisite": "semcod/koru:PLF-26010"},
        {"dependent": "heyasa/willman:PLF-31294", "prerequisite": "semcod/gitev:PLF-009"},
        {"dependent": "heyasa/willman:PLF-31295", "prerequisite": "heyasa/willman:PLF-31294"},
        {"dependent": "heyasa/willman:PLF-31295", "prerequisite": f"workspace:{ws}:PLF-26088"},
    ]
    report = evaluate_cross_store_graph(edges, workspace_root=ws)
    assert report["ok"] is True
    assert report["has_cycles"] is False
    assert report["executors_invoked"] == 0
    assert report["summary"]["local_edges"] == 3
    assert report["summary"]["external_edges"] == 6
    assert report["nodes"][f"workspace:{ws}:PLF-26088"]["ready"] is True
    assert report["nodes"]["heyasa/willman:PLF-31294"]["ready"] is False
    assert report["nodes"]["heyasa/willman:PLF-31294"]["external_blocked_by_unsatisfied"] == [
        "semcod/gitev:PLF-009"
    ]
    assert report["nodes"]["semcod/gitev:PLF-046"]["external_blocked_by_unsatisfied"] == [
        "semcod/projan:PLF-003",
        "semcod/code2llm:PLF-22346",
        "semcod/code2llm:PLF-22347",
    ]


def test_api_ticket_create_and_patch_external_blocked_by_roundtrip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    from planfile.api import server

    if hasattr(server.get_planfile, "cache_clear"):
        server.get_planfile.cache_clear()
    client = TestClient(server.app)

    bad_create = client.post(
        "/tickets",
        json={"name": "Bad bare ref", "external_blocked_by": ["PLF-043"]},
    )
    assert bad_create.status_code == 422, bad_create.text

    created = client.post(
        "/tickets",
        json={
            "name": "Cross-repo ticket",
            "external_blocked_by": ["Semcod/GitEv:PLF-043"],
        },
    )
    assert created.status_code in (200, 201), created.text
    body = created.json()
    assert body["external_blocked_by"] == ["semcod/gitev:PLF-043"]
    assert body["blocked_by"] == []

    bad_patch = client.patch(
        f"/tickets/{body['id']}",
        json={
            "actor": "test:agent",
            "reason": "reject unqualified",
            "external_blocked_by": ["GITHUB-89"],
        },
    )
    assert bad_patch.status_code == 422, bad_patch.text

    patched = client.patch(
        f"/tickets/{body['id']}",
        json={
            "actor": "test:agent",
            "reason": "update qualified deps",
            "external_blocked_by": ["heyasa/willman:PLF-31292", "workspace:/tmp/ws/:PLF-26088"],
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["external_blocked_by"] == [
        "heyasa/willman:PLF-31292",
        "workspace:/tmp/ws:PLF-26088",
    ]

    listed = client.get("/tickets?limit=10")
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json() if item["id"] == body["id"])
    assert row["external_blocked_by"] == [
        "heyasa/willman:PLF-31292",
        "workspace:/tmp/ws:PLF-26088",
    ]


def test_cli_cross_store_readiness_json_table_and_errors(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from planfile.cli.commands import _build_app

    ws = tmp_path / "github"
    a_dir = ws / "org" / "repo-a"
    b_dir = ws / "org" / "repo-b"
    _init_git_repo(a_dir, "org/repo-a")
    _init_git_repo(b_dir, "org/repo-b")
    t_a = Planfile(a_dir).create_ticket(name="Open A")
    t_b = Planfile(b_dir).create_ticket(name="Done B")
    Planfile(b_dir).complete_ticket(t_b.id, note="done")

    edges_file = tmp_path / "edges.json"
    edges_file.write_text(
        json.dumps(
            {
                "edges": [
                    {
                        "dependent": f"org/repo-a:{t_a.id}",
                        "prerequisite": f"org/repo-b:{t_b.id}",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    runner = CliRunner()
    root_app = _build_app(ticket_only=False)
    ticket_app = _build_app(ticket_only=True)

    res_json = runner.invoke(
        root_app,
        [
            "cross-store-readiness",
            "--edges-file",
            str(edges_file),
            "--workspace-root",
            str(ws),
            "--format",
            "json",
        ],
    )
    assert res_json.exit_code == 0, res_json.output
    parsed = json.loads(res_json.stdout)
    assert parsed["schema"] == CROSS_STORE_READINESS_SCHEMA
    assert parsed["executors_invoked"] == 0
    assert parsed["has_cycles"] is False
    assert parsed["summary"]["satisfied_edges"] == 1
    assert parsed["ready_nodes"] == [f"org/repo-a:{t_a.id}"]

    res_table = runner.invoke(
        ticket_app,
        [
            "ticket",
            "cross-store-readiness",
            "--edges-file",
            str(edges_file),
            "--workspace-root",
            str(ws),
            "--format",
            "table",
        ],
    )
    assert res_table.exit_code == 0, res_table.output
    assert "Cross-Store Readiness" in res_table.output

    bare_file = tmp_path / "bare.json"
    bare_file.write_text(json.dumps([["PLF-003", "org/repo-b:PLF-001"]]), encoding="utf-8")
    res_bare = runner.invoke(
        root_app,
        ["cross-store-readiness", "--edges-file", str(bare_file), "--workspace-root", str(ws)],
    )
    assert res_bare.exit_code == 2

    cycle_file = tmp_path / "cycle.json"
    cycle_file.write_text(
        json.dumps(
            [
                [f"org/repo-a:{t_a.id}", f"org/repo-b:{t_b.id}"],
                [f"org/repo-b:{t_b.id}", f"org/repo-a:{t_a.id}"],
            ]
        ),
        encoding="utf-8",
    )
    res_cycle = runner.invoke(
        root_app,
        [
            "cross-store-readiness",
            "--edges-file",
            str(cycle_file),
            "--workspace-root",
            str(ws),
            "--format",
            "json",
            "--fail-on-cycle",
        ],
    )
    assert res_cycle.exit_code == 1
    assert json.loads(res_cycle.stdout)["has_cycles"] is True
