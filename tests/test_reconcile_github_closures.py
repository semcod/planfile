"""Multi-repository reconciliation of closed GitHub issues with CAS and collision guards."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.commands import _build_app
from planfile.core.claim_receipts import authoritative_store_identity
from planfile.core.models import TicketExecution, TicketOutputs
from planfile.reconcile_github_closures import (
    GITHUB_ISSUE_CLOSURE_RECONCILE_SCHEMA,
    reconcile_github_issue_closures,
)


def _git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_AUTHOR_NAME", "Test Bot")
    env.setdefault("GIT_AUTHOR_EMAIL", "bot@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "Test Bot")
    env.setdefault("GIT_COMMITTER_EMAIL", "bot@example.com")
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


def _init_git_repo(repo: Path, remote_slug: str) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "remote", "add", "origin", f"https://github.com/{remote_slug}.git")
    (repo / "README.md").write_text(f"# {remote_slug}\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "Initial commit")
    return _git(repo, "rev-parse", "HEAD")


def _record_merge_receipt(repo: Path, *, ticket_id: str, sha: str, pr_number: int) -> None:
    receipts_dir = repo / ".git" / "new-project"
    receipts_dir.mkdir(parents=True, exist_ok=True)
    (receipts_dir / "terminal-receipts.json").write_text(
        json.dumps(
            {
                "schema": "new-project.terminal-receipt-registry/v1",
                "receipts": [
                    {
                        "ticket": ticket_id,
                        "outcome": "merged",
                        "headSha": sha,
                        "terminalSha": sha,
                        "targetBranch": "main",
                        "pullRequest": pr_number,
                        "receiptRef": f"receipt:github-pr:{pr_number}",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def _commit_on_main(repo: Path, filename: str, message: str) -> str:
    (repo / filename).write_text("landed\n", encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def test_central_ticket_closed_with_verified_evidence_preserves_notes_and_repeats_idempotently(
    tmp_path: Path, monkeypatch
) -> None:
    from planfile.sync.github import GitHubBackend

    monkeypatch.setattr(GitHubBackend, "__init__", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))

    ws = tmp_path / "github"
    central_repo = ws / "central" / "store"
    subllm_repo = ws / "subactor" / "subllm"
    _init_git_repo(central_repo, "central/store")
    _init_git_repo(subllm_repo, "subactor/subllm")
    sha = _commit_on_main(subllm_repo, "catalog.py", "Expose Flash 1214 (ticket-316)\n\nCloses #330")
    _record_merge_receipt(subllm_repo, ticket_id="ticket-316", sha=sha, pr_number=331)

    pf = Planfile(central_repo)
    pf.store.init()
    ticket = pf.create_ticket(
        name="Expose DeepSeek 1214",
        integration=["github"],
        labels=["repository:subactor/subllm"],
    )
    pf.update_ticket(
        ticket.id,
        outputs=TicketOutputs(notes=["Operator verified 282 tests"]),
        sync={
            "github": {
                "id": "330",
                "key": "subactor/subllm#330",
                "repository": "subactor/subllm",
                "url": "https://github.com/subactor/subllm/issues/330",
            }
        },
    )
    store_id = authoritative_store_identity(pf.store)
    closed_issues = [
        {
            "repository": "subactor/subllm",
            "issue_number": 330,
            "state": "closed",
            "state_reason": "completed",
            "closing_pr_number": 331,
            "closing_merge_sha": sha,
            "body": f"<!-- planfile:deduplication-key=subactor/subllm:{store_id}:{ticket.id} -->\nbody",
        }
    ]

    dry = reconcile_github_issue_closures(pf, closed_issues, apply=False, workspace_root=ws)
    assert dry["schema"] == GITHUB_ISSUE_CLOSURE_RECONCILE_SCHEMA
    assert dry["counts"]["verified_to_done"] == 1
    assert dry["counts"]["applied"] == 0
    decision = dry["decisions"][0]
    assert decision["store_identity"] == store_id
    assert decision["repository"] == "subactor/subllm"
    assert decision["issue_number"] == 330
    assert decision["sync_direction"] == "outbound"
    assert decision["grants_independent_approval"] is False
    assert pf.get_ticket(ticket.id).status.value == "open"

    applied = reconcile_github_issue_closures(pf, closed_issues, apply=True, workspace_root=ws)
    assert applied["counts"]["verified_to_done"] == 1
    assert applied["counts"]["applied"] == 1
    done_ticket = pf.get_ticket(ticket.id)
    assert done_ticket.status.value == "done"
    assert "Operator verified 282 tests" in done_ticket.outputs.notes
    assert done_ticket.outputs.completion_receipt["terminalSha"] == sha
    assert done_ticket.outputs.completion_receipt["issueNumber"] == 330
    assert done_ticket.outputs.completion_receipt["grantsIndependentApproval"] is False

    repeat = reconcile_github_issue_closures(pf, closed_issues, apply=True, workspace_root=ws)
    assert repeat["counts"]["verified_to_done"] == 0
    assert repeat["counts"]["applied"] == 0
    repeat_all = reconcile_github_issue_closures(pf, closed_issues, apply=True, sprint="all", workspace_root=ws)
    assert repeat_all["counts"]["already_terminal"] == 1
    assert repeat_all["counts"]["applied"] == 0
    assert repeat_all["decisions"][0]["outcome"] == "idempotent_noop"
    notes = pf.get_ticket(ticket.id).outputs.notes
    assert notes.count("Operator verified 282 tests") == 1


def test_unverified_issue_closure_never_closes_or_grants_approval(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    repo = ws / "subactor" / "subllm"
    _init_git_repo(repo, "subactor/subllm")
    unrelated_sha = _commit_on_main(repo, "unrelated.py", "Unrelated work")

    pf = Planfile(tmp_path / "central")
    pf.store.init()
    ticket = pf.create_ticket(name="Closed without merge proof", integration=["github"])
    pf.update_ticket(
        ticket.id,
        sync={
            "github": {
                "id": "330",
                "key": "subactor/subllm#330",
                "repository": "subactor/subllm",
                "url": "https://github.com/subactor/subllm/issues/330",
            }
        },
    )
    store_id = authoritative_store_identity(pf.store)
    report = reconcile_github_issue_closures(
        pf,
        [
            {
                "repository": "subactor/subllm",
                "issue_number": 330,
                "state": "closed",
                "state_reason": "completed",
                "closing_merge_sha": unrelated_sha,
                "body": f"<!-- planfile:deduplication-key=subactor/subllm:{store_id}:{ticket.id} -->",
            }
        ],
        apply=True,
        workspace_root=ws,
    )
    assert report["counts"]["unverified_preserved"] == 1
    assert report["counts"]["applied"] == 0
    assert report["decisions"][0]["outcome"] == "rejected_unverified"
    assert report["decisions"][0]["grants_independent_approval"] is False
    assert pf.get_ticket(ticket.id).status.value == "open"


def test_colliding_ticket_ids_across_stores_do_not_cross_close_or_create_issues(
    tmp_path: Path, monkeypatch
) -> None:
    from planfile.sync.github import GitHubBackend

    monkeypatch.setattr(GitHubBackend, "__init__", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))

    ws = tmp_path / "ws"
    central_dir = tmp_path / "store-a" / "central"
    local_dir = tmp_path / "store-b" / "local"
    target_repo = ws / "subactor" / "subllm"
    _init_git_repo(target_repo, "subactor/subllm")
    sha = _commit_on_main(target_repo, "fix.py", "Merge PR #331 fixing #330")

    pf_central = Planfile(central_dir)
    pf_local = Planfile(local_dir)
    pf_central.store.init()
    pf_local.store.init()
    for pf_item in (pf_central, pf_local):
        t = pf_item.create_ticket(name="Shared ID PLF-001", integration=["github"])
        assert t.id == "PLF-001"
        pf_item.update_ticket(
            t.id,
            sync={
                "github": {
                    "id": "330",
                    "key": "subactor/subllm#330",
                    "repository": "subactor/subllm",
                    "url": "https://github.com/subactor/subllm/issues/330",
                }
            },
        )

    central_store_id = authoritative_store_identity(pf_central.store)
    local_store_id = authoritative_store_identity(pf_local.store)
    assert central_store_id != local_store_id

    closed_issues = [
        {
            "repository": "subactor/subllm",
            "issue_number": 330,
            "state": "closed",
            "closing_merge_sha": sha,
            "body": f"<!-- planfile:deduplication-key=subactor/subllm:{central_store_id}:PLF-001 -->",
        }
    ]
    local_report = reconcile_github_issue_closures(pf_local, closed_issues, apply=True, workspace_root=ws)
    assert local_report["counts"]["store_collisions_preserved"] == 1
    assert local_report["counts"]["applied"] == 0
    assert local_report["decisions"][0]["classification"] == "store_collision"
    assert pf_local.get_ticket("PLF-001").status.value == "open"

    central_report = reconcile_github_issue_closures(pf_central, closed_issues, apply=True, workspace_root=ws)
    assert central_report["counts"]["verified_to_done"] == 1
    assert central_report["counts"]["applied"] == 1
    assert pf_central.get_ticket("PLF-001").status.value == "done"


def test_cas_conflict_and_active_lease_preserve_concurrent_state(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "ws"
    repo = ws / "subactor" / "subllm"
    _init_git_repo(repo, "subactor/subllm")
    sha = _commit_on_main(repo, "work.py", "Resolve #330")

    pf = Planfile(tmp_path / "central")
    pf.store.init()
    ticket = pf.create_ticket(name="CAS guarded", integration=["github"])
    pf.update_ticket(
        ticket.id,
        sync={"github": {"id": "330", "key": "subactor/subllm#330", "repository": "subactor/subllm"}},
    )
    closed_issues = [{"repository": "subactor/subllm", "issue_number": 330, "state": "closed", "closing_merge_sha": sha}]

    orig_complete = pf.complete_ticket

    def racing_complete(*args, **kwargs):
        pf.update_ticket(ticket.id, outputs=TicketOutputs(notes=["Concurrent writer note"]))
        return orig_complete(*args, **kwargs)

    monkeypatch.setattr(pf, "complete_ticket", racing_complete)
    cas_report = reconcile_github_issue_closures(pf, closed_issues, apply=True, workspace_root=ws)
    assert cas_report["counts"]["cas_conflicts"] == 1
    assert cas_report["decisions"][0]["outcome"] == "cas_conflict"
    assert pf.get_ticket(ticket.id).status.value == "open"
    assert "Concurrent writer note" in pf.get_ticket(ticket.id).outputs.notes

    monkeypatch.setattr(pf, "complete_ticket", orig_complete)
    future = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    pf.update_ticket(
        ticket.id,
        status="in_progress",
        execution=TicketExecution(state="running", assigned_to="agent:codex", lease_expires_at=future),
    )
    active_report = reconcile_github_issue_closures(pf, closed_issues, apply=True, workspace_root=ws)
    assert active_report["counts"]["active_retained"] == 1
    assert pf.get_ticket(ticket.id).status.value == "in_progress"


def test_cli_reconcile_closed_issues_file_and_fleet_rejection(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    repo = ws / "subactor" / "subllm"
    _init_git_repo(repo, "subactor/subllm")
    sha = _commit_on_main(repo, "cli.py", "Close #330 via CLI")
    pf = Planfile(tmp_path / "central")
    pf.store.init()
    ticket = pf.create_ticket(name="CLI closure", integration=["github"])
    pf.update_ticket(
        ticket.id,
        sync={"github": {"id": "330", "key": "subactor/subllm#330", "repository": "subactor/subllm"}},
    )
    issues_file = tmp_path / "closed.json"
    issues_file.write_text(
        json.dumps([{"repository": "subactor/subllm", "issue_number": 330, "state": "closed", "closing_merge_sha": sha}]),
        encoding="utf-8",
    )

    runner = CliRunner()
    app = _build_app(ticket_only=True)
    dry = runner.invoke(
        app,
        ["ticket", "reconcile", "--project", str(tmp_path / "central"), "--workspace-root", str(ws), "--closed-issues-file", str(issues_file), "--format", "json"],
    )
    assert dry.exit_code == 0, dry.output
    assert json.loads(dry.stdout)["counts"]["github_closures_verified_done"] == 1
    assert pf.get_ticket(ticket.id).status.value == "open"

    applied = runner.invoke(
        app,
        ["ticket", "reconcile", "--project", str(tmp_path / "central"), "--workspace-root", str(ws), "--closed-issues-file", str(issues_file), "--apply", "--format", "json"],
    )
    assert applied.exit_code == 0, applied.output
    assert json.loads(applied.stdout)["counts"]["applied"] == 1
    assert pf.get_ticket(ticket.id).status.value == "done"

    bad = runner.invoke(app, ["ticket", "reconcile", "--fleet", "--closed-issues-file", str(issues_file)])
    assert bad.exit_code == 2
