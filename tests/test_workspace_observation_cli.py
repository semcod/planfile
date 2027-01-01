"""CLI regression for PLF-44550: use the real provider, replacing only its HTTP transport."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from planfile.core.store import Store, Ticket
from planfile.sync.state import SyncState
from planfile.sync.workspace import link, projection
from planfile.sync.workspace_observation import main, marker_for

REPO = "example/tools"


class ObservationCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        store = Store(self.root)
        store_id = SyncState(store.base_dir, "github", repository=REPO).store_identity
        config = store.base_dir / "sync/workspace.json"
        config.parent.mkdir(exist_ok=True, parents=True)
        config.write_text(
            json.dumps(
                {
                    "schema": "planfile.workspace-github/v1",
                    "store": store_id,
                    "fallback": REPO,
                    "account": 5,
                    "repositories": {REPO: {"id": 42, "private": False}},
                }
            ),
            encoding="utf-8",
        )
        self.issues = {}
        for tag, number, state in (("PLF-1", 7, "open"), ("PLF-2", 8, "done")):
            store._create_ticket_unlocked(
                Ticket(
                    id=tag,
                    name="private fixture",
                    sprint="current",
                    status=state,
                    priority="high",
                    sync={"github": link(REPO, number)},
                    integration=["github"],
                )
            )
            fields = projection(
                tag, {"status": "open", "priority": "high"}, marker_for(REPO, store_id, tag)
            )
            self.issues[f"repositories/42/issues/{number}"] = {
                **fields,
                "number": number,
                "node_id": f"I_{number}",
                "html_url": link(REPO, number)["url"],
                "state": "open" if number == 7 else "closed",
                "state_reason": None if number == 7 else "completed",
            }
        self.pin = {
            "databaseId": 42,
            "isPrivate": False,
            "nameWithOwner": REPO,
            "hasIssuesEnabled": True,
            "viewerPermission": "WRITE",
            "issues": {"pageInfo": {"hasNextPage": False}, "nodes": []},
        }
        self.reads = []
        self.snapshots = 0

    def transport(self, path, payload=None):
        if path == "graphql":
            self.snapshots += 1
            self.assertTrue(payload["query"].startswith("query{viewer"))
            self.assertNotIn("mutation", payload["query"])
            return {"data": {"viewer": {"databaseId": 5}, "r0": self.pin}}
        self.assertIsNone(payload)
        if path == "user":
            return {"id": 5}
        if path == "repositories/42":
            return {
                "id": 42,
                "private": False,
                "full_name": REPO,
                "has_issues": True,
                "permissions": {"push": True},
            }
        self.reads.append(path)
        return self.issues[path]

    def observe(self, *tags):
        def contents():
            return {f: f.read_bytes() for f in self.root.rglob("*.yaml")}

        before = contents()
        output = io.StringIO()
        with (
            patch("planfile.sync.workspace_github.api", side_effect=self.transport),
            redirect_stdout(output),
        ):
            code = main([str(self.root), *tags])
        self.assertEqual(contents(), before)
        self.assertNotIn("private fixture", output.getvalue())
        report = json.loads(output.getvalue())
        self.assertFalse(report["grants_authority"])
        self.assertFalse(report["mutates_state"])
        return code, report

    def test_exact_repository_precedes_issue_reads_in_real_cli(self):
        code, result = self.observe("PLF-1", "PLF-2")
        self.assertEqual((code, result["counts"]), (0, {"parity_confirmed": 2}))
        self.assertEqual(self.reads, list(self.issues))
        self.assertEqual(self.snapshots, 1)

    def test_mismatch_and_insufficient_permission_stop_before_issue_read(self):
        for field, value in (
            ("databaseId", 99),
            ("nameWithOwner", "example/other"),
            ("viewerPermission", "READ"),
            ("isPrivate", True),
        ):
            with self.subTest(field=field), patch.dict(self.pin, {field: value}):
                code, report = self.observe("PLF-1")
                self.assertNotEqual(code, 0)
                self.assertFalse(report["observations"][0]["in_parity"])
                self.assertFalse(self.reads)

    def test_unavailable_preflight_is_redacted_and_does_not_read_an_issue(self):
        with patch(
            "planfile.sync.workspace_github.graphql", side_effect=RuntimeError("private fixture")
        ):
            code, report = self.observe("PLF-1")
        self.assertEqual((code, report["counts"]), (2, {"read_unavailable": 1}))
        self.assertFalse(self.reads)

    def test_no_remote_request_for_unknown_local_ticket(self):
        with patch("planfile.sync.workspace_github.GitHub.__init__", side_effect=AssertionError):
            code, report = self.observe("PLF-404")
        self.assertEqual((code, report["counts"]), (1, {"missing_ticket": 1}))
