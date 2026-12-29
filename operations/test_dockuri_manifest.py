# SPDX-License-Identifier: Apache-2.0
"""Tests for operations/dockuri.json read-only catalog manifest (Python 3.10+)."""

from __future__ import annotations

import importlib
import json
import re
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MANIFEST_PATH = ROOT / "operations" / "dockuri.json"
SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgho_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)


def _load_strict(path: Path) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def _load_module_from_path(rel_path: str) -> Any:
    module_name = rel_path.removesuffix(".py").replace("/", ".")
    return importlib.import_module(module_name)


class PlanfileDockuriManifestTests(unittest.TestCase):
    def test_manifest_is_closed_read_only_and_secret_free(self) -> None:
        raw = MANIFEST_PATH.read_text(encoding="utf-8")
        for pat in SECRET_PATTERNS:
            self.assertIsNone(pat.search(raw))

        manifest = _load_strict(MANIFEST_PATH)
        self.assertEqual(manifest["schema"], "wellmanifest.dockuri/manifest/v1")
        self.assertEqual(manifest["app"], "semcod-planfile")
        self.assertEqual(manifest["authority"], "catalog_only_no_execution_grant")
        self.assertIs(manifest["grants_execution_authority"], False)

        ops = manifest["operations"]
        self.assertEqual(len(ops), 7)
        ids = [op["id"] for op in ops]
        uris = [op["uri"] for op in ops]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(uris), len(set(uris)))

        for op in ops:
            self.assertTrue(op["uri"].startswith("proc://semcod-planfile/"))
            self.assertTrue(op["uri"].endswith("/v1"))
            self.assertTrue(op["effects"])
            self.assertTrue(set(op["effects"]).issubset({"pure", "read"}))
            self.assertEqual(op["inputSchema"]["type"], "object")
            self.assertEqual(op["outputSchema"]["type"], "object")

        by_id = {op["id"]: op for op in ops}
        self.assertIs(
            by_id["build_change_materials"]["outputSchema"]["properties"]["synthetic_fixture_only"]["const"],
            True,
        )

        mapping = by_id["evaluate_attestation_acceptance_mapping"]
        self.assertEqual(
            mapping["uri"],
            "proc://semcod-planfile/evaluate-attestation-acceptance-mapping/v1",
        )
        self.assertEqual(
            mapping["runtimeRef"],
            "planfile/acceptance_mapping.py:evaluate_attestation_acceptance_mapping",
        )
        self.assertEqual(mapping["effects"], ["pure"])
        self.assertIn("validation-attestation", mapping["tags"])
        self.assertIn("acceptance-mapping", mapping["tags"])
        self.assertIn("atlas-r661", mapping["tags"])
        out_props = mapping["outputSchema"]["properties"]
        self.assertEqual(
            out_props["schema"],
            {"const": "semcod.planfile/attestation-acceptance-mapping/v1"},
        )
        self.assertEqual(out_props["authority"], {"const": "advisory_only"})
        self.assertEqual(out_props["writes_live_store"], {"const": False})
        self.assertEqual(out_props["grants_execution_authority"], {"const": False})
        self.assertEqual(out_props["auto_import"], {"const": False})
        self.assertEqual(out_props["acceptance_granted"], {"const": False})
        self.assertEqual(out_props["production_gate"], {"const": "HOLD"})

        readback = by_id["project_criterion_acceptances"]
        self.assertEqual(
            readback["uri"],
            "proc://semcod-planfile/project-criterion-acceptances/v1",
        )
        self.assertEqual(
            readback["runtimeRef"],
            "planfile/acceptance_readback.py:project_criterion_acceptances",
        )
        self.assertEqual(readback["effects"], ["pure"])
        self.assertIn("acceptance-readback", readback["tags"])
        self.assertIn("atlas-r663", readback["tags"])
        self.assertIn("atlas-r664", readback["tags"])
        r_in = readback["inputSchema"]
        self.assertIs(r_in["additionalProperties"], False)
        self.assertEqual(r_in["required"], ["records"])
        r_props = readback["outputSchema"]["properties"]
        self.assertEqual(
            r_props["schema"],
            {"const": "semcod.planfile/criterion-acceptance-readback/v1"},
        )
        self.assertEqual(r_props["authority"], {"const": "advisory_only"})
        self.assertEqual(r_props["writes_live_store"], {"const": False})
        self.assertEqual(r_props["grants_execution_authority"], {"const": False})
        self.assertEqual(r_props["ledger_presence_equals_accepted"], {"const": False})
        self.assertEqual(r_props["auto_import"], {"const": False})
        self.assertEqual(r_props["acceptance_granted"], {"const": False})
        self.assertEqual(r_props["production_gate"], {"const": "HOLD"})

    def test_runtime_refs_resolve_to_callables(self) -> None:
        manifest = _load_strict(MANIFEST_PATH)
        for op in manifest["operations"]:
            rel_path, symbol = op["runtimeRef"].split(":", 1)
            self.assertIn(
                rel_path,
                {
                    "planfile/proposal_reconcile.py",
                    "planfile/acceptance_mapping.py",
                    "planfile/acceptance_readback.py",
                },
            )
            module = _load_module_from_path(rel_path)
            target = getattr(module, symbol, None)
            self.assertTrue(callable(target), f"{op['runtimeRef']} is not callable")

    def test_evaluate_attestation_acceptance_mapping_manifest_smoke(self) -> None:
        import hashlib

        manifest = _load_strict(MANIFEST_PATH)
        entry = next(
            op
            for op in manifest["operations"]
            if op["id"] == "evaluate_attestation_acceptance_mapping"
        )
        rel_path, symbol = entry["runtimeRef"].split(":", 1)
        fn = getattr(_load_module_from_path(rel_path), symbol)

        crit_text = "Manifest smoke criterion text."
        crit_sha = hashlib.sha256(crit_text.encode("utf-8")).hexdigest()
        crit_id = f"org/repo/item-01#primary:{crit_sha[:16]}"
        ev_sha = "a" * 64
        res = fn(
            ticket={
                "id": "PLF-901",
                "scope": "scope://github.com/org/repo",
                "acceptance_criteria": [crit_text],
                "expected_commit": "1" * 40,
            },
            evidence_record={
                "criterion_id": crit_id,
                "criterion_version": 1,
                "criterion_sha256": crit_sha,
                "evidence_sha256": ev_sha,
                "merge_commit": "1" * 40,
                "observed_at": "2026-12-29T16:00:00Z",
            },
            attestation={
                "schema": "wellmanifest.validation/attestation/v1",
                "attestationId": "validation://attestation/org/repo/smoke",
                "decision": {"outcome": "approved"},
                "verification": {
                    "signatureValid": True,
                    "issuerTrusted": True,
                    "subjectResolved": True,
                },
                "validity": {
                    "issuedAt": "2026-12-29T16:05:00Z",
                    "expiresAt": "2026-12-29T17:05:00Z",
                },
                "antiReplay": {"nonce": "smoke-nonce-000001", "singleUse": True},
                "criterion_decision": {
                    "reviewer_actor": "human:verifier",
                    "author_actor": "agent:author",
                    "decided_at": "2026-12-29T16:10:00Z",
                    "outcome": "ACCEPT_CANDIDATE",
                    "criterion_id": crit_id,
                    "version": 1,
                    "criterion_sha256": crit_sha,
                    "evidence_sha256": ev_sha,
                    "scope": "scope://github.com/org/repo",
                    "decision_ref": "decision://verifier/smoke-001",
                },
            },
            as_of="2026-12-29T16:15:00Z",
        )
        self.assertEqual(set(res.keys()), set(entry["outputSchema"]["required"]))
        self.assertFalse(res["valid"])
        self.assertEqual(res["status"], "READY_FOR_OWNER_AUTHORIZATION")
        self.assertTrue(res["ready_for_owner_review"])
        self.assertIs(res["writes_live_store"], False)
        self.assertIs(res["acceptance_granted"], False)
        self.assertEqual(res["production_gate"], "HOLD")

    def test_project_criterion_acceptances_manifest_smoke(self) -> None:
        manifest = _load_strict(MANIFEST_PATH)
        entry = next(
            op
            for op in manifest["operations"]
            if op["id"] == "project_criterion_acceptances"
        )
        rel_path, symbol = entry["runtimeRef"].split(":", 1)
        fn = getattr(_load_module_from_path(rel_path), symbol)

        base_rec = {
            "collection": "criterion_acceptance",
            "criterion_id": "org/repo/ur-01#primary:aaaaaaaaaaaaaaaa",
            "criterion_version": 1,
            "criterion_sha256": "a" * 64,
            "evidence_sha256": "b" * 64,
            "merge_commit": "1" * 40,
            "attestation_id": "att-smoke-01",
            "decision_ref": "decision://verifier/smoke-01",
            "reviewer_actor": "human:verifier",
            "author_actor": "agent:author",
            "scope": "scope://github.com/org/repo",
            "decided_at": "2026-12-29T16:05:00Z",
            "nonce": "smoke-rb-01",
            "receipt_digest": "sha256:" + ("c" * 64),
        }

        measured = fn([{**base_rec, "merged_at": "2026-12-29T16:00:00Z"}])
        self.assertEqual(set(measured.keys()), set(entry["outputSchema"]["required"]))
        self.assertTrue(measured["valid"])
        self.assertEqual(measured["status"], "PROJECTED")
        self.assertEqual(measured["acceptances"][0]["merge_to_accepted_seconds"], 300.0)
        self.assertEqual(measured["acceptances"][0]["elapsed_status"], "MEASURED")
        self.assertIs(measured["writes_live_store"], False)
        self.assertIs(measured["ledger_presence_equals_accepted"], False)
        self.assertIs(measured["acceptance_granted"], False)
        self.assertEqual(measured["production_gate"], "HOLD")

        unknown = fn([dict(base_rec, nonce="smoke-rb-02")])
        self.assertTrue(unknown["valid"])
        self.assertIsNone(unknown["acceptances"][0]["merge_to_accepted_seconds"])
        self.assertEqual(
            unknown["acceptances"][0]["elapsed_status"],
            "UNKNOWN_MISSING_TIMESTAMP",
        )

        rejected = fn([{**base_rec, "nonce": "smoke-rb-03", "decision_kind": "pr_code_review"}])
        self.assertFalse(rejected["valid"])
        self.assertEqual(rejected["status"], "HOLD")
        self.assertIn("pr_code_review_not_criterion_acceptance", rejected["findings"])
        self.assertIs(rejected["writes_live_store"], False)
        self.assertIs(rejected["ledger_presence_equals_accepted"], False)
        self.assertIs(rejected["acceptance_granted"], False)
        self.assertEqual(rejected["production_gate"], "HOLD")


if __name__ == "__main__":
    unittest.main()
