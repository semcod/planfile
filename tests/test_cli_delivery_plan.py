"""The delivery-plan CLI is a thin, fail-closed projection of the native contract."""

from __future__ import annotations

import hashlib
import json

from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.commands import app

PLAN_HASH = "sha256:" + "a" * 64
BASE_SHA = "b" * 40


def _digest(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return f"sha256:{hashlib.sha256(text.encode()).hexdigest()}"


def _candidate(
    key: str,
    order: int,
    *,
    depends_on: list[str] | None = None,
) -> dict:
    core = {
        "schema": "subactor.ticket-candidate/v1",
        "plan_hash": PLAN_HASH,
        "candidate_key": key,
        "order": order,
        "title": f"Deliver {key}",
        "workstream": "runtime",
        "depends_on": sorted(depends_on or []),
        "allowed_paths": [f"src/{key}.py"],
        "placement": {
            "home": "semcod",
            "shape": "runtime_service",
            "runtime_owner": "semcod",
            "adopt": ["wellmanifest/dsl", "wellmanifest/new-project"],
        },
        "delivery": {
            "complexity": "S",
            "estimated_minutes": 20,
            "max_implementation_files": 2,
            "max_affected_components": 1,
            "max_public_interface_changes": 1,
            "max_runtime_dependencies": 0,
        },
        "components": ["delivery-plan"],
        "public_interfaces": ["Planfile.materialize_delivery_plan"],
        "runtime_dependencies": [],
        "acceptance": [
            {
                "id": "AC-01",
                "statement": "The bounded slice has explicit verification.",
                "test_ids": ["python-suite"],
            }
        ],
        "tests": [
            {
                "id": "python-suite",
                "kind": "python-test",
                "target": "tests/test_cli_delivery_plan.py",
            }
        ],
        "execution": "inert",
    }
    candidate_digest = _digest(core)
    return {
        **core,
        "candidate_digest": candidate_digest,
        "idempotency_key": _digest(
            {
                "plan_hash": PLAN_HASH,
                "candidate_key": key,
                "candidate_digest": candidate_digest,
            }
        ),
        "state": "pending",
        "split_reasons": [],
        "terminal_receipt_ref": None,
    }


def _plan(candidates: list[dict]) -> dict:
    return {
        "schema": "subactor.compiled-work-plan/v1",
        "status": "ready",
        "execution": "inert",
        "authority": "none",
        "plan_id": "cli-delivery",
        "plan_ref": "artifact://semcod/planfile/delivery-plan-cli",
        "plan_hash": PLAN_HASH,
        "repository": "semcod/planfile",
        "accepted_base_sha": BASE_SHA,
        "target_branch": "main",
        "placement": {
            "home": "semcod",
            "shape": "runtime_service",
            "runtime_owner": "semcod",
            "adopt": ["wellmanifest/dsl", "wellmanifest/new-project"],
        },
        "candidate_count": len(candidates),
        "pending_count": len(candidates),
        "split_required": [],
        "terminal_candidates": [],
        "candidates": candidates,
    }


def _write(tmp_path, payload: object) -> str:
    path = tmp_path / "payload.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


def test_delivery_group_lists_preflight_materialize_and_show() -> None:
    result = CliRunner().invoke(app, ["delivery", "--help"])

    assert result.exit_code == 0
    for command in ("preflight", "materialize", "show"):
        assert command in result.output


def test_preflight_accepts_native_compiled_plan(tmp_path) -> None:
    payload = _write(tmp_path, _plan([_candidate("runtime-core", 0)]))

    result = CliRunner().invoke(app, ["delivery", "preflight", payload])

    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["ok"] is True
    assert report["kind"] == "native_compiled_work_plan"
    assert report["materialize_allowed"] is True
    assert report["authority"] == "none"
    assert not (tmp_path / ".planfile").exists()


def test_preflight_rejects_cyclic_dependencies(tmp_path) -> None:
    payload = _write(
        tmp_path,
        _plan(
            [
                _candidate("runtime-core", 0, depends_on=["package-facade"]),
                _candidate("package-facade", 1, depends_on=["runtime-core"]),
            ]
        ),
    )

    result = CliRunner().invoke(app, ["delivery", "preflight", payload])

    assert result.exit_code == 1
    report = json.loads(result.output)
    assert report["ok"] is False
    assert report["materialize_allowed"] is False
    assert report["code"] == "delivery_plan_validation_failed"
    assert report["errors"]


def test_preflight_rejects_import_envelope_as_non_native(tmp_path) -> None:
    payload = _write(
        tmp_path,
        {
            "schema": "autodo.planfile-import/v1",
            "campaign_id": "ref-087-ecosystem-handoff",
            "proposals": [],
        },
    )

    result = CliRunner().invoke(app, ["delivery", "preflight", payload])

    assert result.exit_code == 1
    report = json.loads(result.output)
    assert report["ok"] is False
    assert report["code"].startswith("delivery_plan_import_envelope_")


def test_materialize_is_dry_run_by_default(tmp_path) -> None:
    payload = _write(tmp_path, _plan([_candidate("runtime-core", 0)]))

    result = CliRunner().invoke(app, ["delivery", "materialize", payload])

    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["dry_run"] is True
    assert report["applied"] is False
    assert not (tmp_path / ".planfile").exists()


def test_materialize_requires_an_existing_store(tmp_path) -> None:
    payload = _write(tmp_path, _plan([_candidate("runtime-core", 0)]))
    project = tmp_path / "project"
    project.mkdir()

    result = CliRunner().invoke(
        app,
        ["delivery", "materialize", payload, "--apply", "--target", str(project)],
    )

    assert result.exit_code == 1
    report = json.loads(result.output)
    assert report["ok"] is False
    assert report["code"] == "delivery_plan_store_missing"
    assert not (project / ".planfile").exists()


def test_materialize_applies_into_an_existing_store(tmp_path) -> None:
    payload = _write(
        tmp_path,
        _plan(
            [
                _candidate("runtime-core", 0),
                _candidate("package-facade", 1, depends_on=["runtime-core"]),
            ]
        ),
    )
    backend = Planfile(str(tmp_path))

    result = CliRunner().invoke(
        app, ["delivery", "materialize", payload, "--apply", "--target", str(tmp_path)]
    )

    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["applied"] is True
    assert report["state"]["revision"] == 1
    assert sorted(report["state"]["candidates"]) == ["package-facade", "runtime-core"]
    assert len(backend.list_tickets(sprint="all")) == 2


def test_preflight_text_format_keeps_field_names(tmp_path) -> None:
    payload = _write(tmp_path, _plan([_candidate("runtime-core", 0)]))

    result = CliRunner().invoke(
        app, ["delivery", "preflight", payload, "--format", "text"]
    )

    assert result.exit_code == 0, result.output
    assert "ok: True" in result.output
    assert "kind: native_compiled_work_plan" in result.output
    assert "materialize_allowed: True" in result.output


def test_show_reports_missing_plan_state(tmp_path) -> None:
    Planfile(str(tmp_path))

    result = CliRunner().invoke(
        app, ["delivery", "show", "cli-delivery", "--target", str(tmp_path)]
    )

    assert result.exit_code == 1
    report = json.loads(result.output)
    assert report["ok"] is False
    assert report["code"] == "delivery_plan_state_missing"
