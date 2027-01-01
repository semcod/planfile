"""Deterministic offline tests for read-only workspace GitHub observation (PLF-44520)."""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

from planfile.core.store import Store, Ticket
from planfile.sync.state import SyncState
from planfile.sync.workspace import link, projection
from planfile.sync.workspace_github import Mismatch
from planfile.sync.workspace_observation import marker_for, observe_ticket, observe_tickets

REPO = "acme/widget"
REPO_ID = 4242


class FakeProvider:
    def __init__(self, issues: dict[tuple[str, int], object] | None = None):
        self.issues = issues or {}
        self.calls: list[tuple[str, str, int]] = []

    def read(self, repo: str, number: int) -> dict:
        self.calls.append(("read", repo, number))
        item = self.issues.get((repo, number))
        if isinstance(item, Exception):
            raise item
        if item is None:
            raise Mismatch("issue_not_found")
        return item

    def create(self, *args, **kwargs):
        raise AssertionError("observe_ticket must never call create")

    def patch(self, *args, **kwargs):
        raise AssertionError("observe_ticket must never call patch")


def _make_issue(
    ticket_id: str,
    store_id: str,
    *,
    repo: str = REPO,
    repo_id: int = REPO_ID,
    number: int = 7,
    local_status: str = "open",
    priority: str = "high",
    remote_state: str = "open",
    state_reason: str | None = None,
    body_override: str | None = None,
    title_override: str | None = None,
    extra: dict | None = None,
) -> dict:
    marker = marker_for(repo, store_id, ticket_id)
    proj = projection(ticket_id, {"status": local_status, "priority": priority}, marker)
    item = {
        "id": f"I_{number}",
        "node_id": f"NODE_{number}",
        "number": number,
        "repository_id": repo_id,
        "state": remote_state,
        "stateReason": state_reason,
        "title": title_override if title_override is not None else proj["title"],
        "body": body_override if body_override is not None else proj["body"],
        "html_url": f"https://github.com/{repo}/issues/{number}",
    }
    if extra:
        item.update(extra)
    return item


class WorkspaceObservationTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.store_id = SyncState(self.store.base_dir, "github", repository=REPO).store_identity
        self.config = {
            "schema": "planfile.workspace-github/v1",
            "store": self.store_id,
            "fallback": REPO,
            "account": 100,
            "repositories": {REPO: {"id": REPO_ID, "private": True}},
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _add(self, ticket_id: str, *, status: str = "open", priority: str = "high", number: int | None = 7, sprint: str = "current", extra_sync: dict | None = None) -> None:
        sync_meta = {"github": link(REPO, number)} if number is not None else {}
        if extra_sync:
            sync_meta.update(extra_sync)
        ticket = Ticket(
            id=ticket_id,
            name=f"Private detail {ticket_id}",
            status=status,
            priority=priority,
            sprint=sprint,
            description="SECRET LOCAL TEXT MUST NOT LEAK",
            labels=[f"repo:{REPO}"],
            sync=sync_meta,
            integration=["github"] if number is not None else [],
        )
        self.store._create_ticket_unlocked(ticket)

    def test_open_ticket_parity_confirmed_and_redacted(self):
        self._add("PLF-1", status="open", priority="high", number=7)
        issue = _make_issue("PLF-1", self.store_id, number=7, local_status="open", priority="high", remote_state="open")
        provider = FakeProvider({(REPO, 7): issue})
        res = observe_ticket(self.store, self.config, provider, "PLF-1")
        self.assertEqual(res["verdict"], "parity_confirmed")
        self.assertTrue(res["in_parity"])
        self.assertTrue(res["marker_verified"])
        self.assertTrue(res["read_only"])
        self.assertFalse(res["mutates_state"])
        self.assertFalse(res["grants_authority"])
        self.assertNotIn("SECRET LOCAL TEXT", json.dumps(res))
        self.assertEqual(provider.calls, [("read", REPO, 7)])

    def test_done_and_canceled_closure_reasons_confirm_parity(self):
        self._add("PLF-2", status="done", priority="normal", number=8)
        self._add("PLF-3", status="canceled", priority="low", number=9)
        done_issue = _make_issue(
            "PLF-2", self.store_id, number=8, local_status="open", priority="normal",
            remote_state="closed", state_reason="completed",
        )
        canceled_issue = _make_issue(
            "PLF-3", self.store_id, number=9, local_status="open", priority="low",
            remote_state="closed", state_reason="not_planned",
        )
        provider = FakeProvider({(REPO, 8): done_issue, (REPO, 9): canceled_issue})
        report = observe_tickets(self.store, self.config, provider, ["PLF-2", "PLF-3"])
        by_id = {item["ticket_id"]: item for item in report["observations"]}
        self.assertEqual(by_id["PLF-2"]["verdict"], "parity_confirmed")
        self.assertEqual(by_id["PLF-2"]["closure_reason"], "completed")
        self.assertEqual(by_id["PLF-3"]["verdict"], "parity_confirmed")
        self.assertEqual(by_id["PLF-3"]["closure_reason"], "not_planned")

    def test_closure_lag_and_wrong_closure_reason_distinguished(self):
        self._add("PLF-4", status="done", priority="high", number=10)
        self._add("PLF-5", status="done", priority="high", number=11)
        lag_issue = _make_issue("PLF-4", self.store_id, number=10, local_status="open", priority="high", remote_state="open")
        wrong_reason = _make_issue(
            "PLF-5", self.store_id, number=11, local_status="open", priority="high",
            remote_state="closed", state_reason="not_planned",
        )
        provider = FakeProvider({(REPO, 10): lag_issue, (REPO, 11): wrong_reason})
        r_lag = observe_ticket(self.store, self.config, provider, "PLF-4")
        r_reason = observe_ticket(self.store, self.config, provider, "PLF-5")
        self.assertEqual(r_lag["verdict"], "closure_lag")
        self.assertFalse(r_lag["in_parity"])
        self.assertEqual(r_reason["verdict"], "remote_drift")
        self.assertEqual(r_reason["drift_kind"], "reason_mismatch")

    def test_flags_foreign_store_same_ticket_id_and_pull_request(self):
        self._add("PLF-6", status="open", priority="high", number=12)
        self._add("PLF-7", status="open", priority="high", number=13)
        foreign_issue = _make_issue("PLF-6", "deadbeef99999999", number=12, local_status="open", priority="high")
        pr_issue = _make_issue("PLF-7", self.store_id, number=13, extra={"pull_request": {"url": "x"}})
        provider = FakeProvider({(REPO, 12): foreign_issue, (REPO, 13): pr_issue})
        self.assertEqual(observe_ticket(self.store, self.config, provider, "PLF-6")["verdict"], "foreign_store_marker")
        self.assertEqual(observe_ticket(self.store, self.config, provider, "PLF-7")["verdict"], "pull_request_not_issue")

    def test_flags_store_config_mismatch_wrong_issue_and_duplicate_binding(self):
        self._add("PLF-8", status="open", priority="high", number=14)
        self._add("PLF-9", status="open", priority="high", number=14)
        bad_cfg = {**self.config, "store": "other-store"}
        self.assertEqual(observe_ticket(self.store, bad_cfg, FakeProvider(), "PLF-8")["verdict"], "store_mismatch")
        dup = observe_ticket(self.store, self.config, FakeProvider(), "PLF-8")
        self.assertEqual(dup["verdict"], "duplicate_binding")
        self.assertEqual(dup["duplicate_tickets"], ["PLF-8", "PLF-9"])

        self._add("PLF-10", status="open", priority="high", number=15)
        wrong_repo_issue = _make_issue("PLF-10", self.store_id, repo=REPO, repo_id=9999, number=15)
        wrong_ticket_issue = _make_issue("PLF-999", self.store_id, number=16)
        self._add("PLF-11", status="open", priority="high", number=16)
        provider = FakeProvider({(REPO, 15): wrong_repo_issue, (REPO, 16): wrong_ticket_issue})
        self.assertEqual(observe_ticket(self.store, self.config, provider, "PLF-10")["verdict"], "repository_mismatch")
        self.assertEqual(observe_ticket(self.store, self.config, provider, "PLF-11")["verdict"], "ticket_mismatch")

    def test_missing_mapping_and_transient_unavailable_service(self):
        self._add("PLF-12", status="open", priority="high", number=None)
        self._add("PLF-13", status="open", priority="high", number=20)
        res_missing = observe_ticket(self.store, self.config, FakeProvider(), "PLF-12")
        self.assertEqual(res_missing["verdict"], "missing_mapping")

        err = subprocess.TimeoutExpired(cmd=["gh", "api", "synthetic-arg-must-not-leak"], timeout=40)
        provider = FakeProvider({(REPO, 20): err})
        res_down = observe_ticket(self.store, self.config, provider, "PLF-13")
        self.assertEqual(res_down["verdict"], "read_unavailable")
        self.assertTrue(res_down["transient"])
        self.assertNotIn("synthetic-arg-must-not-leak", json.dumps(res_down))


if __name__ == "__main__":
    unittest.main()
