"""Deterministic offline tests for read-only ticket dependency explanation (PLF-44524)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from planfile import Planfile
from planfile.cli.groups.ticket.dependency_observation import explain_ticket_dependencies
from planfile.core.store import Ticket


def _make_ticket(
    ticket_id: str,
    *,
    status: str = "open",
    exec_state: str = "ready",
    blocked_by: list[str] | None = None,
    external_blocked_by: list[str] | None = None,
    admitted: bool = True,
    grants_dispatch: bool = False,
    repo: str = "acme/alpha",
) -> Ticket:
    return Ticket(
        id=ticket_id,
        name=f"Task {ticket_id}",
        status=status,
        priority="high",
        sprint="current",
        labels=[f"repo:{repo}"],
        blocked_by=blocked_by or [],
        external_blocked_by=external_blocked_by or [],
        execution={"queue": "default", "state": exec_state, "attempt": 0, "max_attempts": 1},
        inputs={"autonomous_intake": {"repository": repo}},
        outputs={
            "autonomous_admission": {
                "admitted": admitted,
                "decision": "admitted" if admitted else "rejected",
                "grants_dispatch_authority": grants_dispatch,
            }
        },
    )


class DependencyObservationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root_a = Path(self.tmp.name) / "alpha"
        self.root_b = Path(self.tmp.name) / "beta"
        self.root_a.mkdir()
        self.root_b.mkdir()
        self.pf_a = Planfile(str(self.root_a))
        self.pf_b = Planfile(str(self.root_b))

    def tearDown(self):
        self.tmp.cleanup()

    def test_three_ticket_chain_before_and_after_first_closure_without_dispatch_grant(self):
        self.pf_a.store._create_ticket_unlocked(_make_ticket("PLF-1", status="open"))
        self.pf_a.store._create_ticket_unlocked(_make_ticket("PLF-2", status="open", blocked_by=["PLF-1"]))
        self.pf_a.store._create_ticket_unlocked(_make_ticket("PLF-3", status="open", blocked_by=["PLF-2"]))
        # Simulate a stale snapshot where PLF-2 is still marked ready despite open PLF-1.
        import yaml
        sprint_path = self.pf_a.store.base_dir / "sprints" / "current.yaml"
        data = yaml.safe_load(sprint_path.read_text(encoding="utf-8"))
        data["sprint"]["tickets"]["PLF-2"]["execution"]["state"] = "ready"
        data["sprint"]["tickets"]["PLF-2"]["outputs"]["autonomous_admission"]["admitted"] = True
        data["sprint"]["tickets"]["PLF-2"]["outputs"]["autonomous_admission"]["decision"] = "admitted"
        sprint_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        fast_cache = sprint_path.with_name("current.yaml.fast.json")
        if fast_cache.exists():
            fast_cache.unlink()

        before = explain_ticket_dependencies(self.pf_a, "PLF-2")
        self.assertTrue(before["ready_state"])
        self.assertEqual(before["dependencies"]["counts"]["open"], 1)
        self.assertFalse(before["dependencies"]["clear"])
        self.assertFalse(before["dispatch_authority"]["grants_dispatch_authority"])
        self.assertFalse(before["effective_dispatch_ready"])
        self.assertIn("ready_with_open_prerequisites", before["explanations"])
        self.assertIn("ready_without_dispatch_authority", before["explanations"])

        # Close PLF-1; PLF-2 still names PLF-1 in blocked_by yet now sees it completed.
        self.pf_a.store.update_ticket("PLF-1", status="done")
        after = explain_ticket_dependencies(self.pf_a, "PLF-2")
        self.assertTrue(after["ready_state"])
        self.assertEqual(after["dependencies"]["counts"]["completed"], 1)
        self.assertEqual(after["dependencies"]["counts"]["open"], 0)
        self.assertTrue(after["dependencies"]["clear"])
        self.assertIn("contains_completed_prerequisite_references", after["explanations"])
        # Still lacks dispatch authority!
        self.assertFalse(after["effective_dispatch_ready"])

        # PLF-3 still sees PLF-2 open.
        third = explain_ticket_dependencies(self.pf_a, "PLF-3")
        self.assertEqual(third["dependencies"]["counts"]["open"], 1)
        self.assertFalse(third["dependencies"]["clear"])

    def test_cycle_and_missing_predecessor_fail_closed(self):
        self.pf_a.store._create_ticket_unlocked(_make_ticket("PLF-10", blocked_by=["PLF-11"]))
        self.pf_a.store._create_ticket_unlocked(_make_ticket("PLF-11", blocked_by=["PLF-10"]))
        self.pf_a.store._create_ticket_unlocked(_make_ticket("PLF-12", blocked_by=["PLF-999"]))

        cyc = explain_ticket_dependencies(self.pf_a, "PLF-10")
        self.assertTrue(cyc["dependencies"]["cycle_detected"])
        self.assertIn("PLF-10", cyc["dependencies"]["cycle_path"])
        self.assertFalse(cyc["dependencies"]["clear"])
        self.assertFalse(cyc["effective_dispatch_ready"])
        self.assertIn("dependency_cycle_detected", cyc["explanations"])

        miss = explain_ticket_dependencies(self.pf_a, "PLF-12")
        self.assertEqual(miss["dependencies"]["counts"]["missing"], 1)
        self.assertFalse(miss["dependencies"]["clear"])
        self.assertFalse(miss["effective_dispatch_ready"])
        self.assertIn("missing_prerequisite_reference", miss["explanations"])

    def test_equal_numeric_ids_across_stores_are_never_conflated(self):
        # PLF-1 is DONE in store alpha, OPEN in store beta.
        self.pf_a.store._create_ticket_unlocked(_make_ticket("PLF-1", status="done", repo="acme/alpha"))
        self.pf_b.store._create_ticket_unlocked(_make_ticket("PLF-1", status="open", repo="acme/beta"))
        self.pf_a.store._create_ticket_unlocked(
            _make_ticket(
                "PLF-2",
                status="open",
                blocked_by=["PLF-1"],
                external_blocked_by=["acme/beta:PLF-1"],
                repo="acme/alpha",
            )
        )
        rep = explain_ticket_dependencies(
            self.pf_a,
            "PLF-2",
            store_map={"acme/beta": self.root_b},
        )
        items = {(i["scope"], i["repository"]): i for i in rep["dependencies"]["items"]}
        self.assertEqual(items[("local", "acme/alpha")]["classification"], "completed")
        self.assertEqual(items[("cross_store", "acme/beta")]["classification"], "open")
        self.assertNotEqual(
            items[("local", "acme/alpha")]["store_identity"],
            items[("cross_store", "acme/beta")]["store_identity"],
        )
        self.assertFalse(rep["dependencies"]["clear"])
        self.assertFalse(rep["issues_lease"])
        self.assertFalse(rep["grants_authority"])
        self.assertTrue(json.dumps(rep))

    def test_inaccessible_external_store_and_ambiguous_local_ref_fail_closed(self):
        self.pf_a.store._create_ticket_unlocked(
            _make_ticket(
                "PLF-20",
                blocked_by=["acme/beta:PLF-1"],
                external_blocked_by=["acme/missing:PLF-1"],
                grants_dispatch=True,
            )
        )
        rep = explain_ticket_dependencies(self.pf_a, "PLF-20")
        self.assertEqual(rep["dependencies"]["counts"]["ambiguous"], 1)
        self.assertEqual(rep["dependencies"]["counts"]["inaccessible"], 1)
        self.assertFalse(rep["dependencies"]["complete_lookup"])
        self.assertFalse(rep["effective_dispatch_ready"])


if __name__ == "__main__":
    unittest.main()
