from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pytest

from planfile import release_availability as checker

ROOT = Path(__file__).parents[1]
VERSION = json.loads((ROOT / "planfile/release-metadata.json").read_text())["source"]["version"]


def _candidate(tmp_path, *, change="", omit_sdk=False):
    """Package actual SDK sources offline. Only test variants modify the archived copy."""
    wheel = tmp_path / f"planfile-{VERSION}-py3-none-any.whl"
    info = f"planfile-{VERSION}.dist-info"
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\nName: planfile\nVersion: {VERSION}\n")
        archive.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        if not omit_sdk:
            for path in (ROOT / "planfile").rglob("*"):
                if path.suffix not in {".py", ".json"} or not path.is_file():
                    continue
                name = path.relative_to(ROOT).as_posix()
                content = path.read_bytes()
                if name == "planfile/__init__.py":
                    content += ("\n" + change + "\n").encode()
                archive.writestr(name, content)
    return wheel, hashlib.sha256(wheel.read_bytes()).hexdigest()


def test_pinned_wheel_exercises_real_store_without_inheriting_live_state(tmp_path, monkeypatch, capsys):
    wheel, pin = _candidate(tmp_path)
    monkeypatch.setenv("PLANFILE_OPERATIONAL_STORE", "1")
    monkeypatch.setenv("PLANFILE_MIRROR_WRITE", "1")
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    monkeypatch.setattr(sys, "argv", [
        "release-check", "--root", str(ROOT), "--source-only",
        "--evidence-wheel", str(wheel), "--expected-wheel-sha256", pin,
    ])
    assert checker.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True
    assert result["distribution_qualification"]["status"] == "unverified"
    assert result["ticket_evidence_cas"] == {
        "schema": "planfile.ticket-evidence-cas/v1", "version": VERSION,
        "ok": True, "status": "verified", "wheel_sha256": pin, "grants_authority": False,
    }


@pytest.mark.parametrize(("change", "expected"), [
    ("Planfile.append_ticket_evidence = lambda self, ticket_id: None", "missing_revision_guard"),
    ("PlanfileStore._guard_expected_updated_at = staticmethod(lambda *a, **k: None)", "stale_write"),
])
def test_forged_import_report_cannot_qualify_legacy_or_unguarded_sdk(tmp_path, change, expected):
    wheel, pin = _candidate(tmp_path, change=change)
    imported = {
        "ok": True, "network_disabled": True, "all_public_dependencies_imported": True,
        "ticket_evidence_cas": {"ok": True, "status": "verified", "wheel_sha256": pin},
    }
    basic = checker.check(ROOT, source_only=True, clean_env_result=imported)
    assert basic["ok"] is True
    assert "ticket_evidence_cas" not in basic
    assert basic["distribution_qualification"]["status"] == "qualified"
    measured = checker.check(
        ROOT, source_only=True, clean_env_result=imported,
        evidence_wheel=wheel, expected_wheel_sha256=pin,
    )
    assert measured["distribution_qualification"] == basic["distribution_qualification"]
    assert measured["ok"] is False
    assert measured["ticket_evidence_cas"]["status"] == expected


def test_pin_and_wheel_required_before_executing_candidate(tmp_path, monkeypatch):
    wheel = tmp_path / "candidate.whl"
    wheel.write_bytes(b"unverified bytes")
    pin = "0" * 64
    monkeypatch.setattr(checker, "_probe_wheel", lambda *_: pytest.fail("unverified probe"))
    for candidate, digest, expected in (
        (None, pin, "pin_required"), (wheel, None, "pin_required"),
        (wheel, "invalid", "pin_required"), (wheel, pin, "digest_mismatch"),
        (tmp_path, pin, "wheel_unavailable"),
    ):
        result = checker.check(
            ROOT, offline=True, evidence_wheel=candidate, expected_wheel_sha256=digest,
        )
        assert result["ok"] is False
        assert result["ticket_evidence_cas"]["status"] == expected


def test_missing_sdk_cannot_fall_back_to_checkout(tmp_path):
    wheel, pin = _candidate(tmp_path, omit_sdk=True)
    observed = checker.qualify_ticket_evidence_cas(wheel, expected_sha256=pin, version=VERSION)
    assert observed["ok"] is False
    assert observed["status"] == "wrong_distribution"
    assert observed["grants_authority"] is False


def test_malformed_pinned_wheel_cannot_be_qualified(tmp_path):
    wheel = tmp_path / "malformed.whl"
    wheel.write_bytes(b"not a wheel")
    pin = hashlib.sha256(wheel.read_bytes()).hexdigest()
    result = checker.check(ROOT, offline=True, evidence_wheel=wheel, expected_wheel_sha256=pin)
    assert result["ok"] is False
    assert result["ticket_evidence_cas"]["status"] == "probe_failed"
