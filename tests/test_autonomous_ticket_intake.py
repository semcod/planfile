"""Isolated tests for autonomous coding ticket intake validation (#477 / ticket-471)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
import typer
from fastapi.testclient import TestClient
from rich.text import Text
from typer.testing import CliRunner

from planfile import (
    Planfile,
    TicketExecutor,
    TicketInputs,
    TicketSource,
    TicketUriProcess,
    autonomous_intake_rules,
    evaluate_executable_candidate,
    executable_queue,
)
from planfile.api import server as api_server
from planfile.autonomous_intake import (
    AUTONOMY_CONTRACT_REVISION,
    CANONICAL_INTAKE_SCHEMA,
    DECISION_ADMITTED,
    DECISION_NEEDS_INPUT,
    DECISION_REJECTED,
    ESCAPING_SCOPE,
    INVALID_ROUTE_TYPE,
    MISSING_REPOSITORY,
    MISSING_SCOPE,
    MISSING_SUCCESS_CRITERIA,
    SYNTHETIC_PAYLOAD_UNBOUND,
    UNBOUNDED_SCOPE,
    UNSUPPORTED_EXECUTOR,
    UNSUPPORTED_OPERATION,
    admit_intake_document,
    build_intake_document,
    is_autonomous_coding_ticket,
    validate_via_canonical_autonomy_cli,
)
from planfile.cli.groups.ticket import register_ticket_commands
from planfile.core import ticket_radar as radar
from planfile.core.models.ticket import HealthRefactorContract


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


def _init_repo(repo: Path, slug: str = "semcod/planfile") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "remote", "add", "origin", f"https://github.com/{slug}.git")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")


CONSENT = {"status": "valid", "grantId": "grant-1"}


def _valid_intake(**overrides) -> dict:
    payload = {
        "schema": CANONICAL_INTAKE_SCHEMA,
        "repository": "semcod/planfile",
        "route": {
            "executor": "subactor-coding-agent",
            "operation": "code_implementation",
        },
        "goal": "Validate autonomous coding tickets before dispatch",
        "scope": ["planfile/autonomous_intake.py"],
        "successCriteria": ["Valid tickets are admitted once without authority synthesis"],
        "consent": CONSENT,
    }
    payload.update(overrides)
    return payload


@pytest.fixture()
def store_env(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("CURRENT_GOAL", raising=False)
    monkeypatch.delenv("PLANFILE_NO_AUTONOMY_FILTER", raising=False)
    monkeypatch.setenv("PLANFILE_DISABLE_INDEX_MAINTENANCE", "1")
    monkeypatch.setattr(
        radar, "_bundle", Mock(side_effect=FileNotFoundError("optional producer absent"))
    )
    repo = tmp_path / "repo"
    _init_repo(repo)
    pf = Planfile(str(repo))
    pf.store.init()
    return repo, pf


def test_valid_autonomous_ticket_admitted_without_dispatch_authority(store_env) -> None:
    repo, pf = store_env
    ticket = pf.create_ticket(
        "Implement intake guard",
        executor=TicketExecutor(
            kind="autonomous_coding", mode="automatic", handler="subactor-coding-agent"
        ),
        inputs=TicketInputs(autonomous_intake=_valid_intake()),
    )
    record = ticket.outputs.autonomous_admission
    assert record["admitted"] is True
    assert record["decision"] == DECISION_ADMITTED
    assert record["reasons"] == []
    assert record["admission_count"] == 1
    assert record["notice_count"] == 0
    assert record["grants_dispatch_authority"] is False
    assert ticket.outputs.notes == []

    evaluation = evaluate_executable_candidate(ticket, pf=pf, repo_path=repo)
    assert evaluation.executable is True
    queue = executable_queue(pf)
    assert ticket.id in queue["candidate_ids"]


def test_incomplete_ticket_needs_input_and_blocks_queue(store_env) -> None:
    _, pf = store_env
    ticket = pf.create_ticket(
        "Incomplete coding ticket",
        executor=TicketExecutor(
            kind="autonomous_coding", mode="automatic", handler="subactor-coding-agent"
        ),
        inputs=TicketInputs(
            autonomous_intake={
                "schema": CANONICAL_INTAKE_SCHEMA,
                "route": {
                    "executor": "subactor-coding-agent",
                    "operation": "code_implementation",
                },
                "goal": "Missing repository, scope and criteria",
            }
        ),
    )
    record = ticket.outputs.autonomous_admission
    assert record["admitted"] is False
    assert record["decision"] == DECISION_NEEDS_INPUT
    assert {MISSING_REPOSITORY, MISSING_SCOPE, MISSING_SUCCESS_CRITERIA} <= set(record["reasons"])
    assert {"repository", "scope", "successCriteria"} <= set(record["missing_fields"])
    assert record["field_owners"]["repository"] == "wellmanifest/new-project"
    assert record["field_owners"]["route"] == "wellmanifest/autonomy"
    assert record["admission_count"] == 0
    assert record["notice_count"] == 1
    assert record["grants_dispatch_authority"] is False
    assert len(ticket.outputs.notes) == 1
    assert ticket.execution.state == "waiting_input"

    evaluation = evaluate_executable_candidate(ticket, pf=pf)
    assert evaluation.executable is False
    assert evaluation.category == "exec_state" or evaluation.category == "autonomous_intake_blocked"
    assert ticket.id not in executable_queue(pf)["candidate_ids"]
    assert pf.next_tickets(count=5) == []


@pytest.mark.parametrize(
    ("intake", "expected_codes"),
    [
        (_valid_intake(route="proc://coding/run"), {INVALID_ROUTE_TYPE, SYNTHETIC_PAYLOAD_UNBOUND}),
        (
            _valid_intake(route={"executor": "unknown-agent", "operation": "code_implementation"}),
            {UNSUPPORTED_EXECUTOR},
        ),
        (
            _valid_intake(route={"executor": "subactor-coding-agent", "operation": "deploy_prod"}),
            {UNSUPPORTED_OPERATION},
        ),
        (_valid_intake(scope=["../etc/passwd"]), {ESCAPING_SCOPE}),
        (_valid_intake(scope=["**"]), {UNBOUNDED_SCOPE}),
    ],
)
def test_rejected_tickets_fail_closed(store_env, intake: dict, expected_codes: set[str]) -> None:
    _, pf = store_env
    ticket = pf.create_ticket(
        "Invalid coding ticket",
        inputs=TicketInputs(autonomous_intake=intake),
    )
    record = ticket.outputs.autonomous_admission
    assert record["admitted"] is False
    assert record["decision"] == DECISION_REJECTED
    assert expected_codes <= set(record["reasons"])
    assert record["grants_dispatch_authority"] is False
    assert record["notice_count"] == 1
    assert len(ticket.outputs.notes) == 1
    assert ticket.execution.state == "blocked"
    assert evaluate_executable_candidate(ticket, pf=pf).executable is False


def test_unchanged_invalid_retry_emits_no_repeat_notices_and_correction_keeps_id(store_env) -> None:
    _, pf = store_env
    incomplete = {
        "schema": CANONICAL_INTAKE_SCHEMA,
        "repository": "semcod/planfile",
        "route": {
            "executor": "subactor-coding-agent",
            "operation": "code_implementation",
        },
        "goal": "Fix admission boundary",
    }
    first, created_first = pf.create_ticket_deduplicated(
        "Fix admission boundary",
        dedupe_key="intake:fix-boundary",
        dedupe_note="Initial submission",
        inputs=TicketInputs(autonomous_intake=incomplete),
    )
    assert created_first is True
    assert first.outputs.autonomous_admission["notice_count"] == 1
    assert len(first.outputs.notes) == 1

    replay, created_replay = pf.create_ticket_deduplicated(
        "Fix admission boundary",
        dedupe_key="intake:fix-boundary",
        dedupe_note="Repeated unchanged submission",
        inputs=TicketInputs(autonomous_intake=incomplete),
    )
    assert created_replay is False
    assert replay.id == first.id
    assert replay.outputs.autonomous_admission["notice_count"] == 1
    assert len(replay.outputs.notes) == 1

    updated_same = pf.update_ticket(
        first.id,
        inputs={"autonomous_intake": dict(incomplete)},
    )
    assert updated_same.id == first.id
    assert updated_same.outputs.autonomous_admission["revision"] == 1
    assert updated_same.outputs.autonomous_admission["notice_count"] == 1
    assert len(updated_same.outputs.notes) == 1
    assert updated_same.execution.state == "waiting_input"

    corrected_payload = dict(
        incomplete,
        scope=["planfile/autonomous_intake.py"],
        successCriteria=["Admission passes once"],
        consent=CONSENT,
    )
    corrected = pf.update_ticket(
        first.id,
        inputs={"autonomous_intake": corrected_payload},
    )
    assert corrected.id == first.id
    record = corrected.outputs.autonomous_admission
    assert record["admitted"] is True
    assert record["decision"] == DECISION_ADMITTED
    assert record["admission_count"] == 1
    assert record["revision"] == 2
    assert corrected.execution.state == "pending"
    assert corrected.id in executable_queue(pf)["candidate_ids"]

    # Re-applying the same valid correction stays idempotent (still 1 admission).
    replayed_valid = pf.update_ticket(
        first.id,
        inputs={"autonomous_intake": corrected_payload},
    )
    assert replayed_valid.id == first.id
    assert replayed_valid.outputs.autonomous_admission["admission_count"] == 1
    assert replayed_valid.outputs.autonomous_admission["admitted_revision"] == 2


def test_concurrent_retries_remain_idempotent(store_env) -> None:
    _, pf = store_env
    valid_payload = _valid_intake()

    def submit(_idx: int):
        return pf.create_ticket_deduplicated(
            "Concurrent intake",
            dedupe_key="intake:concurrent-1",
            inputs=TicketInputs(autonomous_intake=valid_payload),
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(submit, range(6)))
    ids = {ticket.id for ticket, _ in results}
    assert len(ids) == 1
    ticket_id = next(iter(ids))
    assert sum(1 for _, created in results if created) == 1

    def retry_update(_idx: int):
        return pf.update_ticket(
            ticket_id,
            inputs={"autonomous_intake": dict(valid_payload)},
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        updated = list(pool.map(retry_update, range(6)))
    assert all(t.id == ticket_id for t in updated)
    final = pf.get_ticket(ticket_id)
    assert final.outputs.autonomous_admission["admission_count"] == 1
    assert final.outputs.autonomous_admission["notice_count"] == 0


@pytest.fixture()
def intake_cli(store_env, monkeypatch):
    from planfile.cli.groups.ticket import commands

    repo, pf = store_env
    monkeypatch.chdir(repo)
    app = typer.Typer()
    register_ticket_commands(app)
    sync = Mock()
    monkeypatch.setattr(commands, "_auto_sync", sync)
    monkeypatch.setattr(commands, "_inbound_sync_before_create", Mock(side_effect=AssertionError))

    def create(*flags, document=None):
        args = ["ticket", "create", "Bounded CLI work", "--integration", "github", "--sync"]
        if document is not None:
            args += ["--autonomous-intake", json.dumps(document)]
        return CliRunner().invoke(app, [*args, *flags])

    return pf, create, sync


@pytest.mark.parametrize("as_list", [False, True])
@pytest.mark.parametrize("supply_flags", [False, True])
def test_intake_create_preserves_exact_paths_once(intake_cli, supply_flags, as_list):
    pf, create, sync = intake_cli
    paths = ["A.py", "a.py", "with,comma.py", "pkg/[x].py"]
    declared = [*paths, paths[0]]
    scope = declared if as_list else {"allowedPaths": declared, "forbiddenPaths": ["docs/**"]}
    document = _valid_intake(scope=scope)
    flags = [x for path in reversed(declared) for x in ("--files", path)] if supply_flags else []

    preview = create(*flags, "--dry-run", document=document)
    assert preview.exit_code == 0, preview.output
    assert "integrations=github" in preview.output
    sync.assert_not_called()
    actual = create(*flags, document=document)
    assert actual.exit_code == 0, actual.output
    ticket = pf.get_ticket("PLF-001")
    assert ticket.files == paths
    assert json.dumps(ticket.files) in preview.output
    assert ticket.inputs.autonomous_intake["scope"] == scope
    assert ticket.outputs.autonomous_admission["admitted"] is True
    assert ticket.outputs.autonomous_admission["grants_dispatch_authority"] is False
    assert ticket.integration == ["github"]
    sync.assert_called_once()
    assert sync.call_args.args[1] == ["github"]


@pytest.mark.parametrize("preview", [False, True])
@pytest.mark.parametrize(
    ("paths", "files"),
    [
        (["a.py", "b.py"], ["a.py,b.py"]),
        (["a.py"], ["A.py"]),
        (["a.py"], ["a.py", "b.py"]),
        (["a.py", "b.py"], ["b.py"]),
        (["a.py"], [""]),
        (["a.py"], ["a.py", "../other"]),
        (["a.py"], ["a.py", "a.py,b.py"]),
        ([], []),
        (None, ["a.py"]),
        ("a.py", []),
        ([" "], []),
        ([["nested.py"]], []),
        (["../other"], []),
        (["**"], []),
    ],
)
def test_intake_invalid_paths_stop_before_discovery_or_sync(
    intake_cli, monkeypatch, paths, files, preview
):
    _, create, sync = intake_cli
    discover = Mock(side_effect=AssertionError("store discovery must follow path checks"))
    monkeypatch.setattr(Planfile, "auto_discover", discover)
    flags = [x for path in files for x in ("--files", path)]
    if preview:
        flags.append("--dry-run")
    result = create(
        *flags, "--dedupe-key", "existing", document=_valid_intake(scope={"allowedPaths": paths})
    )
    discover.assert_not_called()
    sync.assert_not_called()
    assert result.exit_code == 2, result.output
    # Rich can color the option and wrap the message at the terminal border.
    message = " ".join(Text.from_ansi(result.output).plain.replace("│", " ").split())
    assert "one --files argument per path" in message
    assert "scope.allowedPaths" in message


def test_intake_rejects_mismatch_without_mutating_existing_ticket(intake_cli):
    pf, create, sync = intake_cli
    document = _valid_intake(scope={"allowedPaths": ["a.py", "b.py"]})
    key = ["--dedupe-key", "existing"]
    initial = create(*key, "--files", "a.py", "--files", "b.py", document=document)
    assert initial.exit_code == 0, initial.output
    original = pf.get_ticket("PLF-001").model_dump()
    sync.reset_mock()
    denied = create(*key, "--files", "a.py,b.py", document=document)
    assert denied.exit_code == 2
    assert pf.get_ticket("PLF-001").model_dump() == original
    sync.assert_not_called()


def test_intake_does_not_infer_consent_or_change_human_files(intake_cli):
    pf, create, _ = intake_cli
    document = _valid_intake(scope={"allowedPaths": ["a,b"]})
    del document["consent"]
    incomplete = create(document=document)
    assert incomplete.exit_code == 0, incomplete.output
    ticket = pf.get_ticket("PLF-001")
    assert ticket.files == ["a,b"]
    assert ticket.outputs.autonomous_admission["admitted"] is False
    assert "MISSING_CONSENT" in ticket.outputs.autonomous_admission["reasons"]

    human = create("--files", "A,B", "--files", "a.py")
    assert human.exit_code == 0, human.output
    assert pf.get_ticket("PLF-002").files == ["A,B", "a.py"]


def test_cli_create_incomplete_and_correct_same_id(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CURRENT_GOAL", raising=False)
    monkeypatch.delenv("PLANFILE_NO_AUTONOMY_FILTER", raising=False)
    monkeypatch.setattr(
        radar, "_bundle", Mock(side_effect=FileNotFoundError("optional producer absent"))
    )
    _init_repo(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.store.init()
    root = typer.Typer()
    register_ticket_commands(root)
    runner = CliRunner()

    create_res = runner.invoke(
        root,
        [
            "ticket", "create", "CLI autonomous task",
            "--repository", "semcod/planfile",
            "--executor", "subactor-coding-agent",
            "--operation", "code_implementation",
            "-d", "Implement CLI intake check",
            "--no-sync",
        ],
    )
    assert create_res.exit_code == 0, create_res.output
    assert "needs_input" in create_res.output
    assert "grants_dispatch_authority=false" in create_res.output
    ticket = pf.get_ticket("PLF-001")
    assert ticket.outputs.autonomous_admission["admitted"] is False
    assert ticket.outputs.autonomous_admission["notice_count"] == 1

    update_res = runner.invoke(
        root,
        [
            "ticket", "update", "PLF-001",
            "--autonomous-intake",
            json.dumps({
                "scope": ["planfile/autonomous_intake.py"],
                "successCriteria": ["CLI correction admits ticket once"],
                "consent": CONSENT,
            }),
            "--no-sync",
        ],
    )
    assert update_res.exit_code == 0, update_res.output
    assert "admitted" in update_res.output
    corrected = pf.get_ticket("PLF-001")
    assert corrected.id == "PLF-001"
    assert corrected.outputs.autonomous_admission["admitted"] is True
    assert corrected.outputs.autonomous_admission["admission_count"] == 1


def test_api_create_repeat_invalid_and_partial_correction(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("CURRENT_GOAL", raising=False)
    monkeypatch.delenv("PLANFILE_NO_AUTONOMY_FILTER", raising=False)
    monkeypatch.setenv("PLANFILE_DISABLE_INDEX_MAINTENANCE", "1")
    _init_repo(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.store.init()
    monkeypatch.setattr(api_server, "get_planfile", lambda: pf)
    monkeypatch.setattr(api_server, "_run_ticket_auto_sync", lambda *_args: None)
    client = TestClient(api_server.app)

    incomplete = {
        "schema": CANONICAL_INTAKE_SCHEMA,
        "repository": "semcod/planfile",
        "route": {
            "executor": "subactor-coding-agent",
            "operation": "code_implementation",
        },
        "goal": "API autonomous ticket",
    }
    resp = client.post(
        "/tickets",
        json={
            "name": "API coding ticket",
            "auto_sync": False,
            "inputs": {"autonomous_intake": incomplete},
        },
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()
    tid = created["id"]
    assert created["outputs"]["autonomous_admission"]["admitted"] is False
    assert created["outputs"]["autonomous_admission"]["decision"] == DECISION_NEEDS_INPUT
    assert created["outputs"]["autonomous_admission"]["grants_dispatch_authority"] is False
    assert created["outputs"]["autonomous_admission"]["notice_count"] == 1

    repeat = client.patch(
        f"/tickets/{tid}",
        json={"inputs": {"autonomous_intake": incomplete}},
    )
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["outputs"]["autonomous_admission"]["notice_count"] == 1
    assert len(repeat.json()["outputs"]["notes"]) == 1

    corrected = client.patch(
        f"/tickets/{tid}",
        json={
            "inputs": {
                "autonomous_intake": {
                    "scope": ["planfile/api/server.py"],
                    "successCriteria": ["API patch merges and admits once"],
                    "consent": CONSENT,
                }
            }
        },
    )
    assert corrected.status_code == 200, corrected.text
    c_body = corrected.json()
    assert c_body["id"] == tid
    assert c_body["outputs"]["autonomous_admission"]["admitted"] is True
    assert c_body["outputs"]["autonomous_admission"]["admission_count"] == 1

    repeat_valid = client.patch(
        f"/tickets/{tid}",
        json={
            "inputs": {
                "autonomous_intake": {
                    "scope": ["planfile/api/server.py"],
                    "successCriteria": ["API patch merges and admits once"],
                    "consent": CONSENT,
                }
            }
        },
    )
    assert repeat_valid.status_code == 200, repeat_valid.text
    assert repeat_valid.json()["outputs"]["autonomous_admission"]["admission_count"] == 1


def test_legacy_human_and_non_coding_tickets_remain_unaffected(store_env) -> None:
    _, pf = store_env
    plain = pf.create_ticket("Fix typo in README")
    human = pf.create_ticket(
        "Human review",
        executor=TicketExecutor(kind="human", mode="interactive"),
    )
    shell_op = pf.create_ticket(
        "Run shell check",
        executor=TicketExecutor(kind="shell", mode="automatic"),
    )
    mcp_op = pf.create_ticket(
        "Call MCP endpoint",
        executor=TicketExecutor(kind="mcp", mode="automatic"),
        inputs=TicketInputs(
            uri_processes=[
                TicketUriProcess(id="p1", name="Read", uri="proc://demo/read")
            ]
        ),
    )
    health_op = pf.create_ticket(
        "Refactor helper",
        origin="health",
        files=["planfile/examples.py"],
        inputs=TicketInputs(
            health_refactor=HealthRefactorContract(
                origin="health",
                target_file="planfile/examples.py",
                allowed_tests=["tests/test_executable_queue.py"],
            )
        ),
        source=TicketSource(tool="wellman"),
    )
    for t in (plain, human, shell_op, mcp_op, health_op):
        assert is_autonomous_coding_ticket(t) is False
        assert t.outputs is None or t.outputs.autonomous_admission is None

    # Plain and non-coding tickets still enter the executable queue unchanged.
    queue_ids = set(executable_queue(pf)["candidate_ids"])
    assert plain.id in queue_ids
    assert shell_op.id in queue_ids
    assert mcp_op.id in queue_ids
    assert health_op.id in queue_ids


CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "autonomy_intake_cases.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", CASES["cases"], ids=lambda case: case["name"])
def test_decision_matches_the_pinned_autonomy_contract(case) -> None:
    """The expected values were produced by Autonomy at the pinned revision."""
    assert CASES["contractRevision"] == AUTONOMY_CONTRACT_REVISION
    at = datetime.fromisoformat(CASES["at"])
    assert admit_intake_document(case["document"], at=at).to_dict() == case["expected"]


def _pinned_autonomy(tmp_path: Path) -> Path | None:
    """Unpack the pinned revision, so a moved sibling checkout changes nothing."""
    for parent in Path(__file__).resolve().parents:
        source = parent / "wellmanifest" / "autonomy"
        if not (source / ".git").exists():
            continue
        archive = subprocess.run(
            ["git", "-C", str(source), "archive", AUTONOMY_CONTRACT_REVISION, "src", "schemas", "profiles"],
            capture_output=True, check=False,
        )
        if archive.returncode:
            return None
        root = tmp_path / "autonomy"
        root.mkdir()
        subprocess.run(["tar", "-x", "-C", str(root)], input=archive.stdout, check=True)
        return root
    return None


def _rules_digest(path: Path) -> str:
    """Digest of the rules below the imports, the part that must stay identical."""
    body = path.read_text(encoding="utf-8").partition("\nMISSING_SCHEMA = ")[2]
    assert body
    return hashlib.sha256(body.encode()).hexdigest()


def test_rules_and_cli_match_the_pinned_autonomy_source(tmp_path: Path) -> None:
    # The recorded digest checks the copy everywhere, also without an Autonomy checkout.
    assert _rules_digest(Path(autonomous_intake_rules.__file__)) == CASES["rulesSha256"]
    root = _pinned_autonomy(tmp_path)
    if root is not None:
        assert _rules_digest(root / "src" / "autonomous_ticket_intake_rules.py") == CASES["rulesSha256"]
        # The CLI compares consent dates with the current time, so do the same here.
        for case in CASES["cases"][::6]:
            document = case["document"]
            assert (
                validate_via_canonical_autonomy_cli(document, autonomy_root=root)
                == admit_intake_document(document, at=datetime.now(timezone.utc)).to_dict()
            ), case["name"]


def test_build_intake_document_never_synthesizes_an_operation() -> None:
    built = build_intake_document({
        "id": "PLF-104",
        "name": "No op",
        "executor": {"kind": "autonomous_coding", "mode": "automatic", "handler": "subactor-coding-agent"},
    })
    assert "operation" not in built["route"]


def test_cli_update_replace_autonomous_intake_clears_stale_unknown_fields(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CURRENT_GOAL", raising=False)
    monkeypatch.delenv("PLANFILE_NO_AUTONOMY_FILTER", raising=False)
    monkeypatch.setattr(
        radar, "_bundle", Mock(side_effect=FileNotFoundError("optional producer absent"))
    )
    _init_repo(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.store.init()
    root = typer.Typer()
    register_ticket_commands(root)
    runner = CliRunner()

    stale_doc = _valid_intake(executor="subactor-coding-agent", operation="code_implementation", legacy_typo=True)
    created = runner.invoke(
        root,
        ["ticket", "create", "Stale intake", "--autonomous-intake", json.dumps(stale_doc), "--no-sync"],
    )
    assert created.exit_code == 0, created.output
    ticket = pf.get_ticket("PLF-001")
    assert ticket.outputs.autonomous_admission["admitted"] is False
    assert "UNKNOWN_FIELD" in ticket.outputs.autonomous_admission["reasons"]

    clean_doc = _valid_intake()
    missing_flag = runner.invoke(
        root, ["ticket", "update", "PLF-001", "--replace-autonomous-intake", "--no-sync"]
    )
    assert missing_flag.exit_code == 2

    merged = runner.invoke(
        root,
        ["ticket", "update", "PLF-001", "--autonomous-intake", json.dumps(clean_doc), "--no-sync"],
    )
    assert merged.exit_code == 0, merged.output
    assert "UNKNOWN_FIELD" in pf.get_ticket("PLF-001").outputs.autonomous_admission["reasons"]

    replaced = runner.invoke(
        root,
        [
            "ticket", "update", "PLF-001",
            "--autonomous-intake", json.dumps(clean_doc),
            "--replace-autonomous-intake",
            "--no-sync",
        ],
    )
    assert replaced.exit_code == 0, replaced.output
    final = pf.get_ticket("PLF-001")
    assert final.outputs.autonomous_admission["admitted"] is True
    assert final.outputs.autonomous_admission["admission_count"] == 1
    assert "executor" not in final.inputs.autonomous_intake
    assert "operation" not in final.inputs.autonomous_intake
    assert "legacy_typo" not in final.inputs.autonomous_intake
