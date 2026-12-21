"""Typed Willman/Koru health-refactoring contract preservation tests (PLF-29432)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from planfile import (
    HEALTH_REFACTOR_CONTRACT_SCHEMA,
    HealthRefactorContract,
    Planfile,
    Ticket,
    TicketInputs,
    validate_health_refactor_readiness,
)

HEALTH_REPAIR_INPUTS = {
    "provider": "opencode",
    "patch_mode": True,
    "expect_files_changed": True,
    "verify_profile": "python-pytest",
    "max_verify_retries": 2,
    "allowed_tests": ["tests/test_gitev_slice.py", "tests/test_gitev_slice.py", "tests/test_shared.py"],
    "health_refactor": {
        "schema": HEALTH_REFACTOR_CONTRACT_SCHEMA,
        "origin": "health",
        "target_file": "pkg/module.py",
        "symbol": "compute_plan",
        "snapshot_sha256": "a" * 64,
        "allowed_tests": ["tests/test_gitev_slice.py", "tests/test_shared.py"],
        "source_ticket_id": "HEALTH-42",
        "source_repository": "semcod/gitev",
    },
}


@pytest.mark.parametrize("sharded", [False, True])
def test_health_refactor_contract_survives_store_update_and_cli(tmp_path: Path, sharded: bool) -> None:
    plan = Planfile(str(tmp_path))
    title = "Refactor pkg/module.py to resolve high cyclomatic complexity (CC=18)"
    ticket = plan.create_ticket(
        title,
        title=title,
        origin="health",
        files=["pkg/module.py"],
        labels=["koru", "llm-ready", "auto-health"],
        executor={"kind": "llm", "mode": "automatic"},
        inputs=HEALTH_REPAIR_INPUTS,
    )
    if sharded:
        plan.store.migrate_to_sharded_yaml()

    plan.update_ticket(ticket.id, priority="high")
    reloaded = Planfile(str(tmp_path)).get_ticket(ticket.id)
    assert reloaded is not None
    assert reloaded.origin == "health"
    assert reloaded.title == title
    assert reloaded.inputs is not None
    assert reloaded.inputs.provider == "opencode"
    assert reloaded.inputs.expect_files_changed is True
    assert reloaded.inputs.verify_profile == "python-pytest"
    assert reloaded.inputs.max_verify_retries == 2
    assert reloaded.inputs.allowed_tests == ["tests/test_gitev_slice.py", "tests/test_shared.py"]
    assert reloaded.inputs.health_refactor is not None
    assert reloaded.inputs.health_refactor.origin == "health"
    assert reloaded.inputs.health_refactor.target_file == "pkg/module.py"
    assert reloaded.inputs.health_refactor.symbol == "compute_plan"
    assert reloaded.inputs.health_refactor.snapshot_sha256 == "a" * 64
    assert reloaded.inputs.health_refactor.allowed_tests == ["tests/test_gitev_slice.py", "tests/test_shared.py"]
    assert reloaded.inputs.health_refactor.source_ticket_id == "HEALTH-42"
    assert reloaded.inputs.health_refactor.source_repository == "semcod/gitev"
    assert validate_health_refactor_readiness(reloaded) == []

    cli = subprocess.run(
        [sys.executable, "-m", "planfile.cli", "ticket", "show", ticket.id, "--format", "json"],
        cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert cli.returncode == 0, cli.stderr
    cli_payload = json.loads(cli.stdout)
    assert cli_payload["origin"] == "health"
    assert cli_payload["title"] == title
    assert cli_payload["inputs"]["provider"] == "opencode"
    assert cli_payload["inputs"]["expect_files_changed"] is True
    assert cli_payload["inputs"]["verify_profile"] == "python-pytest"
    assert cli_payload["inputs"]["allowed_tests"] == ["tests/test_gitev_slice.py", "tests/test_shared.py"]
    assert cli_payload["inputs"]["health_refactor"]["target_file"] == "pkg/module.py"


def test_api_roundtrip_and_strict_unknown_field_rejection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from planfile import server_common
    from planfile.api import server

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(server_common, "_planfile", Planfile(str(tmp_path)))
    title = "Refactor pkg/module.py to resolve god-module hotspot"
    with TestClient(server.app) as client:
        bad = client.post(
            "/tickets",
            json={
                "name": title,
                "origin": "health",
                "inputs": {
                    **HEALTH_REPAIR_INPUTS,
                    "health_refactor": {
                        **HEALTH_REPAIR_INPUTS["health_refactor"],
                        "unexpected_knob": True,
                    },
                },
            },
        )
        assert bad.status_code == 422

        created = client.post(
            "/tickets",
            json={
                "name": title,
                "title": title,
                "origin": "health",
                "files": ["pkg/module.py"],
                "inputs": HEALTH_REPAIR_INPUTS,
            },
        )
        assert created.status_code in (200, 201), created.text
        ticket_id = created.json()["id"]

        patched = client.patch(
            f"/tickets/{ticket_id}",
            json={"actor": "test:agent", "reason": "Add prompt note", "inputs": {"prompt": "Keep behavior intact"}},
        )
        assert patched.status_code == 200, patched.text

        fetched = client.get(f"/tickets/{ticket_id}")
        assert fetched.status_code == 200
        body = fetched.json()
        assert body["origin"] == "health"
        assert body["title"] == title
        assert body["inputs"]["provider"] == "opencode"
        assert body["inputs"]["expect_files_changed"] is True
        assert body["inputs"]["verify_profile"] == "python-pytest"
        assert body["inputs"]["allowed_tests"] == ["tests/test_gitev_slice.py", "tests/test_shared.py"]
        assert body["inputs"]["health_refactor"]["snapshot_sha256"] == "a" * 64


def test_legacy_records_do_not_gain_health_defaults() -> None:
    ticket = Ticket(id="PLF-001", name="Legacy ticket")
    assert ticket.origin is None
    assert ticket.title is None
    inputs = TicketInputs(prompt="Explain error")
    dumped = inputs.model_dump()
    for key in ("max_verify_retries", "allowed_tests", "health_refactor"):
        assert key not in dumped
    assert validate_health_refactor_readiness(ticket) == []


@pytest.mark.parametrize("bad_path", ["", "/etc/passwd", "../escape.py", "a\\b.py"])
def test_health_refactor_contract_rejects_unsafe_paths(bad_path: str) -> None:
    with pytest.raises(ValidationError):
        HealthRefactorContract(origin="health", target_file=bad_path)
    with pytest.raises(ValidationError):
        TicketInputs(allowed_tests=[bad_path] if bad_path else [""])


def test_health_refactor_rejects_extra_fields_bad_digest_and_mismatches() -> None:
    with pytest.raises(ValidationError):
        HealthRefactorContract(origin="health", target_file="a.py", extra_field="nope")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        HealthRefactorContract(origin="health", target_file="a.py", snapshot_sha256="not-a-sha")
    with pytest.raises(ValidationError):
        Ticket(
            id="PLF-10",
            name="Mismatch",
            origin="requested",
            inputs=TicketInputs(health_refactor=HealthRefactorContract(origin="health", target_file="a.py")),
        )
    with pytest.raises(ValidationError):
        Ticket(
            id="PLF-11",
            name="Target mismatch",
            origin="health",
            files=["other.py"],
            inputs=TicketInputs(health_refactor=HealthRefactorContract(origin="health", target_file="a.py")),
        )
    with pytest.raises(ValidationError):
        Ticket(
            id="PLF-12",
            name="Test mismatch",
            origin="health",
            files=["a.py"],
            inputs=TicketInputs(
                allowed_tests=["tests/test_a.py"],
                health_refactor=HealthRefactorContract(
                    origin="health",
                    target_file="a.py",
                    allowed_tests=["tests/test_b.py"],
                ),
            ),
        )


def test_readiness_requires_origin_scope_and_explicit_tests_without_guessing() -> None:
    incomplete = Ticket(
        id="PLF-13",
        name="Incomplete auto health",
        labels=["auto-health"],
        inputs=TicketInputs(expect_files_changed=True, patch_mode=True),
    )
    assert validate_health_refactor_readiness(incomplete) == [
        "missing_origin",
        "missing_target_scope",
        "missing_explicit_tests",
    ]
    assert incomplete.executor is None

    complete = Ticket(
        id="PLF-14",
        name="Complete health contract",
        origin="health",
        files=["a.py"],
        inputs=TicketInputs(
            allowed_tests=["tests/test_a.py"],
            health_refactor=HealthRefactorContract(
                origin="health",
                target_file="a.py",
                allowed_tests=["tests/test_a.py"],
            ),
        ),
    )
    assert validate_health_refactor_readiness(complete) == []
