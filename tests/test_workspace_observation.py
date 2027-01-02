"""Deterministic offline tests for read-only workspace GitHub observation (PLF-44520)."""

from __future__ import annotations

import io
import json
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from planfile.core.store import Store, Ticket
from planfile.sync.github import GitHubBackend
from planfile.sync.state import SyncState
from planfile.sync.workspace import Journal, link, projection
from planfile.sync.workspace_github import Mismatch, RateLimited, view
from planfile.sync.workspace_observation import main, marker_for, observe_ticket, observe_tickets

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
        self.assertEqual(res_down["error_code"], "timeout")
        self.assertNotIn("synthetic-arg-must-not-leak", json.dumps(res_down))

    def test_incomplete_or_wrong_identity_cannot_pass_by_body_alone(self):
        self._add("PLF-21")
        original = _make_issue("PLF-21", self.store_id)
        for delta in (
            {"number": 8},
            {"number": True},
            {"html_url": ""},
            {"node_id": "", "id": 7},
            {"node_id": "private text must never appear"},
            {"state": "completed"},
            {"state": "open", "state_reason": "completed"},
            {"repository_url": "https://api.github.com/repos/other/repo"},
            {"title": None},
        ):
            with self.subTest(delta=delta):
                provider = FakeProvider({(REPO, 7): {**original, **delta}})
                result = observe_ticket(self.store, self.config, provider, "PLF-21")
                self.assertFalse(result["in_parity"])
                self.assertNotIn("private text", json.dumps(result))

    def test_malformed_provider_data_and_errors_are_bounded(self):
        self._add("PLF-22")
        secret = "PRIVATE_PAYLOAD" * 1000
        for bad in (Mismatch(secret), {"body": secret}, {"number": 7, "state": []}):
            with self.subTest(kind=type(bad).__name__):
                provider = FakeProvider({(REPO, 7): bad})
                result = observe_ticket(self.store, self.config, provider, "PLF-22")
                self.assertFalse(result["in_parity"])
                self.assertNotIn("PRIVATE_PAYLOAD", json.dumps(result))
        result = observe_ticket(self.store, self.config, FakeProvider(), secret)
        self.assertNotIn("PRIVATE_PAYLOAD", json.dumps(result))
        self.assertLess(len(json.dumps(result)), 1600)

    def test_journal_checks_exact_remote_and_local_baseline(self):
        self._add("PLF-23")
        issue = _make_issue("PLF-23", self.store_id)
        provider = FakeProvider({(REPO, 7): issue})
        job = {"repo":REPO, "n":7, "node":"NODE_7", "managed":True,
                   "local":["open", "high"], "remote":view(issue)}

        def observe(jobs):
            return observe_tickets(self.store, self.config, provider, ["PLF-23"], journal=jobs)["observations"][0]

        good = observe({"PLF-23": job})
        self.assertTrue(good["journal_verified"])
        self.assertTrue(good["in_parity"])
        for changes in (
            {"node": "NODE_8"}, {"n": 8}, {"repo": "other/repo"}, {"managed": False},
            {"local": ["open", "normal"]}, {"remote": {**view(issue), "revision": "old"}},
            {"pending": True}, {"error": "private content"}, {"phase": "dispatched"},
        ):
            with self.subTest(changes=changes):
                res = observe({"PLF-23": {**job, **changes}})
                self.assertFalse(res["in_parity"])
                self.assertFalse(res["journal_verified"])
                self.assertNotIn("private content", json.dumps(res))
        self.assertEqual(observe({})["error_code"], "missing_journal_entry")
        for extra in ({**job, "node": "OTHER"}, {**job, "n": 9}):
            conflict = observe({"PLF-23": job, "PLF-24": extra})
            self.assertEqual(conflict["verdict"], "duplicate_binding")
        # A separate job's alert cannot poison an exact check.
        other = {"error": "retry_busy", "repo": REPO, "n": 9}
        self.assertTrue(observe({"PLF-23": job, "PLF-24": other})["in_parity"])

    def test_busy_projection_is_transient_and_preserves_retry_time(self):
        self._add("PLF-25", status="in_progress")
        old = _make_issue("PLF-25", self.store_id)
        provider = FakeProvider({(REPO, 7): old})
        job = {"repo":REPO, "n":7, "node":"NODE_7", "managed":True, "local":["open", "high"],
                   "remote":view(old), "error":"retry_busy", "due":2000000033}
        report = observe_tickets(self.store, self.config, provider, ["PLF-25"], journal={"PLF-25": job})
        result = report["observations"][0]
        self.assertFalse(result["in_parity"])
        self.assertTrue(result["transient"])
        self.assertEqual(result["error_code"], "retry_busy")
        self.assertEqual(result["retry_at_unix"], job["due"])
        self.assertEqual(result["drift_kind"], "projection_mismatch")

    def test_terminal_projection_must_also_match_the_pinned_revision(self):
        self._add("PLF-26", status="done")
        old = _make_issue("PLF-26", self.store_id, remote_state="closed", state_reason="completed")
        job = {"repo":REPO, "n":7, "node":"NODE_7", "managed":True,
                   "local":["done", "high"], "remote":view(old)}
        for status in ("open", "review"):
            issue = _make_issue("PLF-26", self.store_id, local_status=status,
                                remote_state="closed", state_reason="completed")
            report = observe_tickets(self.store, self.config, FakeProvider({(REPO, 7): issue}),
                                     ["PLF-26"], journal={"PLF-26": job})
            self.assertEqual(report["observations"][0]["in_parity"], status == "open")

    def test_limit_stops_account_requests_and_fixes_output_size(self):
        self._add("PLF-27")
        self._add("PLF-28", number=8)
        provider = FakeProvider({(REPO, 7): RateLimited(19, 2000000060)})
        report = observe_tickets(self.store, self.config, provider, ["PLF-27", "PLF-28"])
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(report["counts"], {"read_unavailable": 2})
        for item in report["observations"]:
            self.assertEqual(item["error_code"], "rate_limited")
            self.assertEqual(item["retry_after_seconds"], 19)
            self.assertEqual(item["retry_at_unix"], 2000000060)
        large = observe_tickets(self.store, self.config, provider, ["PLF-27"] * 65)
        self.assertEqual(large["counts"], {"invalid_ticket": 1})
        self.assertEqual(len(provider.calls), 1)

    def test_duplicate_marker_precedes_unmanaged_receipt_and_detects_priority_echo(self):
        self._add("PLF-29")
        issue = _make_issue("PLF-29", self.store_id)
        issue["labels"] = [{"name": "priority-normal"}]
        provider = FakeProvider({(REPO, 7): issue})
        result = observe_ticket(self.store, self.config, provider, "PLF-29")
        self.assertEqual(result["drift_kind"], "priority_mismatch")
        issue["body"] += "\n" + issue["body"]
        jobs = {"PLF-29": {"managed": False}}
        result = observe_ticket(self.store, self.config, provider, "PLF-29", journal=jobs)
        self.assertEqual(result["verdict"], "duplicate_marker")
        self.assertNotIn(issue["title"], json.dumps(result))

    def _echo_issue(self, *, status="open", with_radar=False):
        issue = _make_issue("PLF-32", self.store_id, local_status=status)
        echo = issue["body"]
        if with_radar:
            echo += (
                "\n\n**Ticket impact radar (advisory)**\n\n"
                "- Complexity: `M`\n- Score: `40/100`\n- Estimated effort: `31 min`\n"
                "- Split recommended: `yes`\n\n"
                "This estimate does not grant execution, review or merge authority."
            )
        issue["body"] = GitHubBackend._merge_description(issue["body"], echo)
        return issue

    def _check_duplicate(self, issue, kind=None, journal=None):
        provider = FakeProvider({(REPO, 7): issue})
        result = observe_ticket(self.store, self.config, provider, "PLF-32", journal=journal)
        self.assertEqual(provider.calls, [("read", REPO, 7)])
        self.assertEqual(result["verdict"], "duplicate_marker")
        self.assertEqual(result["error_code"], "multiple_markers")
        self.assertTrue(result["read_only"])
        for flag in ("mutates_state", "in_parity", "marker_verified", "journal_verified", "grants_authority"):
            self.assertFalse(result[flag])
        text = json.dumps(result)
        for word in ("SECRET", "PRIVATE", "radar", "Workspace task", "deduplication-key", "Tracking only"):
            self.assertNotIn(word, text)
        self.assertLess(len(text), 1600)
        self.assertEqual(result["drift_kind"], kind)

    def test_exact_description_echo_is_only_a_diagnostic(self):
        self._add("PLF-32")
        for advisory in (False, True):
            with self.subTest(advisory=advisory):
                issue = self._echo_issue(with_radar=advisory)
                issue["labels"] = ["planfile-workspace", {"name": "priority-high"}]
                old = json.dumps(issue)
                self._check_duplicate(issue, "workspace_projection_echo")
                job = {"repo": REPO, "n": 7, "node": "NODE_7", "managed": True,
                       "local": ["open", "high"], "remote": view(issue)}
                self._check_duplicate(issue, "workspace_projection_echo", {"PLF-32": job})
                self.assertEqual(json.dumps(issue), old)

    def test_prior_open_echo_is_not_current_on_a_closed_ticket(self):
        self._add("PLF-32", status="done")
        old = self._echo_issue(with_radar=True)
        old.update(state="closed", stateReason="completed")
        self._check_duplicate(old)
        current = self._echo_issue(status="done", with_radar=True)
        current.update(state="closed", stateReason="completed")
        self._check_duplicate(current, "workspace_projection_echo")
        self._check_duplicate({**current, "stateReason": "not_planned"})

    def test_echo_refuses_extra_or_edited_text_and_ambiguous_sections(self):
        self._add("PLF-32")
        issue = self._echo_issue(with_radar=True)
        body, start, end = issue["body"], GitHubBackend.DESCRIPTION_START, GitHubBackend.DESCRIPTION_END
        marker = marker_for(REPO, self.store_id, "PLF-32")
        opposite = marker_for("other/repo", "b" * 16, "PLF-42")
        prefix, content = body.split(start)
        _, advisory = content.split("**Ticket impact radar", 1)
        advisory = "\n\n**Ticket impact radar" + advisory.removesuffix("\n" + end)
        for change in (
            "PRIVATE" + body, body + "PRIVATE", body + "\n", body.replace(start, start + start),
            body.replace(end, end + end), body.replace(end, ""), body.replace(start, ""),
            prefix + end + content.removesuffix(end) + start,
            prefix + start + content + start + "PRIVATE" + end,
            body.replace("\n", "\r\n"), body.replace("31 min", "031 min"),
            body.replace(end, "PRIVATE" * 1000 + end),
            body.replace(start, start + "\nPRIVATE"), body.replace(end, "PRIVATE" + end),
            body.replace("40/100", "101/100"), body.replace("31 min", "241 min"),
            body.replace("Complexity", "PRIVATE"), body.replace("authority.", "authority!"),
            body.replace("\n" + end, advisory + "\n" + end), body.replace("only.", "only!"),
            body.replace(marker, opposite), body.replace(marker, marker + "\n" + marker, 1),
            prefix + start + content.replace(REPO, "other/repo"),
            prefix + start + content.replace(self.store_id, "another-store"),
            prefix + start + content.replace("PLF-32", "PLF-33"),
            prefix + start + content.replace("open", "review"),
            prefix + start + content.replace("high", "low"),
            prefix + start + content.replace("Tracking only", "PRIVATE"),
            body.replace("planfile:deduplication", " planfile:deduplication", 1),
        ):
            with self.subTest(case=change[:24], size=len(change)):
                self._check_duplicate({**issue, "body": change})

    def test_echo_does_not_mask_old_projections_or_identity_and_label_conflicts(self):
        self._add("PLF-32")
        issue = self._echo_issue()
        self._check_duplicate(self._echo_issue(status="review"))
        for changes in ({"title": "PRIVATE"}, {"state": "closed", "stateReason": "completed"},
                        {"labels": ["priority-normal"]}, {"labels": ["priority-high", "priority-low"]},
                        {"labels": [{"name": "repo:other/repo"}]}, {"labels": [None]}, {"labels": {}}):
            with self.subTest(changes=changes):
                self._check_duplicate({**issue, **changes})
        job = {"repo": REPO, "n": 7, "node": "NODE_7", "managed": True}
        for change in ({"node": "OTHER"}, {"repo": "other/repo"}, {"n": 8}, {"n": True}):
            self._check_duplicate(issue, journal={"PLF-32": {**job, **change}})
        self._check_duplicate(issue, journal={"PLF-32": job, "PLF-33": {**job, "n": 10}})
        self._check_duplicate(issue, journal={"PLF-32": job, "PLF-33": {**job, "node": "OTHER"}})
        self._check_duplicate(issue, journal={})
        self._check_duplicate(issue, journal={"PLF-32": job, "PLF-33": None})
        self._check_duplicate(issue, journal={"PLF-32": {**job, "remote": {**view(issue), "node": "OTHER"}}})
        for changes, code in (
            ({"html_url": "https://github.com/acme/widget/issues/9"}, "unexpected_issue_url"),
            ({"node_id": "bad node"}, "missing_issue_node"),
            ({"repository_id": REPO_ID + 1}, "repository_id_mismatch"),
            ({"number": 99}, "unexpected_issue_number"),
            ({"pull_request": {}}, "pull_request_in_place_of_issue"),
        ):
            provider = FakeProvider({(REPO, 7): {**issue, **changes}})
            result = observe_ticket(self.store, self.config, provider, "PLF-32")
            self.assertEqual(result["error_code"], code)
            self.assertIsNone(result["drift_kind"])
        self._add("PLF-33")
        provider = FakeProvider({(REPO, 7): issue})
        result = observe_ticket(self.store, self.config, provider, "PLF-32")
        self.assertEqual(result["verdict"], "duplicate_binding")
        self.assertEqual(provider.calls, [])

    def test_real_cli_does_not_list_issues_or_overwrite_a_changed_journal(self):
        self._add("PLF-30")
        issue = _make_issue("PLF-30", self.store_id)
        folder = self.store.base_dir / "sync"
        folder.mkdir(exist_ok=True, parents=True)
        (folder / "workspace.json").write_text(json.dumps(self.config))
        db = Journal(folder / "workspace.sqlite3")
        self.addCleanup(db.db.close)
        job = {"repo": REPO, "n": 7, "node": "NODE_7", "managed": True,
               "local": ["open", "high"], "remote": view(issue)}
        db.save("PLF-30", job)
        endpoint = f"repositories/{REPO_ID}"
        pin = {"databaseId": REPO_ID, "nameWithOwner": REPO, "isPrivate": True,
               "isArchived": False, "viewerPermission": "WRITE", "hasIssuesEnabled": True}
        calls = []

        def read(path, payload=None):
            calls.append(path)
            if path == "graphql":
                self.assertNotIn("issues(", payload["query"])
                self.assertNotIn("mutation", payload["query"])
                return {"data": {"viewer": {"databaseId": 100}, "r0": pin}}
            self.assertIsNone(payload)
            if path == "user":
                return {"id": 100}
            if path == endpoint:
                return {"id": REPO_ID, "full_name": REPO, "private": True, "has_issues": True,
                        "permissions": {"push": True}}
            self.assertEqual(path, endpoint + "/issues/7")
            if change:
                db.save("PLF-30", {**job, "managed": False})
            return issue

        def invoke():
            output = io.StringIO()
            with patch("planfile.sync.workspace_github.api", side_effect=read), redirect_stdout(output):
                code = main([str(self.root), "PLF-30", "--require-journal"])
            self.assertNotIn("Private detail", output.getvalue())
            return code, json.loads(output.getvalue())["observations"][0]

        change = False
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        code, result = invoke()
        self.assertEqual(code, 0)
        self.assertTrue(result["journal_verified"])
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, before)
        self.assertEqual(calls.count(endpoint + "/issues/7"), 1)
        change = True
        code, result = invoke()
        self.assertEqual((code, result["error_code"]), (2, "local_evidence_changed"))
        self.assertFalse(db.read()["PLF-30"]["managed"])

    def test_strict_cli_fails_closed_before_transport_when_journal_is_missing(self):
        self._add("PLF-31")
        folder = self.store.base_dir / "sync"
        folder.mkdir(exist_ok=True, parents=True)
        config = folder / "workspace.json"
        config.write_text(json.dumps(self.config))
        for value, expected in ((json.dumps(self.config), "missing_journal"), ("SECRET", "invalid_workspace")):
            config.write_text(value)
            output = io.StringIO()
            with patch("planfile.sync.workspace_github.api", side_effect=AssertionError), redirect_stdout(output):
                self.assertEqual(main(["--require-journal", str(self.root), "PLF-31"]), 2)
            self.assertNotIn("SECRET", output.getvalue())
            self.assertEqual(json.loads(output.getvalue())["observations"][0]["error_code"], expected)
            self.assertFalse((folder / "workspace.sqlite3").exists())

    def test_incomplete_mapping_and_duplicate_local_id_stop_before_network(self):
        self._add("PLF-32")
        provider = FakeProvider()
        row = self.store.load_sprint("current")["tickets"]["PLF-32"]
        for field in ("key", "url", "id", "repository"):
            with self.subTest(field=field):
                partial = {k:v for k,v in link(REPO, 7).items() if k != field}
                current = {"tickets":{"PLF-32":{**row, "sync":{"github":partial}}}}
                with patch.object(self.store,"load_sprint",side_effect=[current,{}]):
                    result = observe_ticket(self.store, self.config, provider, "PLF-32")
                self.assertEqual(result["verdict"], "invalid_route")
        with patch.object(self.store, "load_sprint", return_value={"tickets":{"PLF-32":row}}):
            duplicate = observe_ticket(self.store, self.config, provider, "PLF-32")
        self.assertEqual(duplicate["error_code"], "duplicate_local_id")
        self.assertFalse(provider.calls)


if __name__ == "__main__":
    unittest.main()
