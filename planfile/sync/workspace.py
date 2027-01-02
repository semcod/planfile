"""Reconcile one enrolled multi-repository Store with GitHub.

Run python -m planfile.sync.workspace ROOT [--apply]. Only the workspace
profile loads the optional urireactor policy. The enrollment pins the account,
Store identity, repository IDs, visibility and the private fallback. Only issue
metadata leaves this store. Direct GitHub intake requires the owner and the
planfile-workspace label. Never import an executor or permissions from an issue.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path

from filelock import FileLock

from planfile.core.fastio import _atomic_write_text
from planfile.core.store import Store, Ticket
from planfile.sync.completion import LOCAL_COMPLETION_KEY
from planfile.sync.publication_status import extract_github_issue_binding as binding
from planfile.sync.state import SyncState
from planfile.sync.workspace_github import (
    GitHub,
    Mismatch,
    RateLimited,
    checked,
    observation_headers,
    view,
)

TERMINAL = {"done", "canceled"}
ACTIVE = {"open", "in_progress", "blocked", "review"}
TRANSIENT_ALERTS = frozenset({"retry_busy", "deferred_budget", "local_changed", "rate_limited"})
HELD_ALERTS = frozenset({"hold_transition", "hold_conflict"})
MAX_RETRY_SECONDS = 3600
SKIP_FIELDS = {"terminal_skip", "checked_at"}


def _error_only(job):
    return (
        job.keys() == {"error", "since", "attempts", "due"}
        and isinstance(job["error"], str)
        and bool(job["error"])
        and all(type(job[key]) is int and job[key] >= 0 for key in ("since", "attempts", "due"))
    )


def _fresh_skip(job, key):
    # Reuse a negative search for at most one maximum retry interval.
    observed = job.get("checked_at")
    return (
        key is not None
        and job.get("terminal_skip") == key
        and type(observed) is int
        and 0 <= time.time() - observed < MAX_RETRY_SECONDS
    )


def _busy(row):
    execution = row.get("execution") or {}
    return bool(
        execution.get("lease_expires_at")
        or execution.get("assigned_to")
        or execution.get("state") in {"claimed", "running"}
    )


def _same_issue(snapshot, node, n, url):
    return (
        isinstance(snapshot, dict)
        and type(snapshot.get("number")) is int
        and snapshot["number"] == n
        and snapshot.get("node") == node
        and snapshot.get("url") == url
        and bool(snapshot.get("revision"))
    )


def _released_binding(job, row, repo, n, remote, shared):
    """Only a local ownership wait can end early, for the same observed issue."""
    if job.get("error") != "retry_busy" or _busy(row) or shared:
        return False
    if job.get("managed") is not True or job.get("pending") or job.get("phase"):
        return False
    if type(n) is not int or n <= 0 or job.get("repo") != repo:
        return False
    local = job.get("local")
    node = job.get("node")
    url = link(repo, n)["url"]
    return (
        type(job.get("n")) is int
        and job["n"] == n
        and isinstance(local, list)
        and len(local) == 2
        and isinstance(node, str)
        and bool(node)
        and _same_issue(job.get("remote"), node, n, url)
        and _same_issue(remote, node, n, url)
    )


def classify_alerts(alerts: dict[str, str]) -> dict[str, dict[str, str]]:
    """Group alerts into transient, held, and hard buckets without dropping any key."""
    grouped: dict[str, dict[str, str]] = {"transient": {}, "held": {}, "hard": {}}
    for key, code in alerts.items():
        if code in TRANSIENT_ALERTS:
            grouped["transient"][key] = code
        elif code in HELD_ALERTS:
            grouped["held"][key] = code
        else:
            grouped["hard"][key] = code
    return grouped


def excluded(row):
    sync = row.get("sync") or {}
    return sync.get("workspace_local_only") is True or sync.get(LOCAL_COMPLETION_KEY) is True


def route(row, config):
    repo, n = binding(row)
    if "github" in (row.get("sync") or {}):
        checked(repo and n, "invalid_binding")
    if not repo:
        intake = (row.get("inputs") or {}).get("autonomous_intake") or {}
        choices = {
            v
            for v in (
                ((row.get("source") or {}).get("context") or {}).get("repository"),
                (intake.get("route") or {}).get("repository"),
                intake.get("repository"),
                *((tag[5:]) for tag in row.get("labels", []) if tag.startswith("repo:")),
            )
            if v
        }
        checked(len(choices) <= 1, "ambiguous_route")
        repo = next(iter(choices), config["fallback"])
    checked(repo in config["repositories"], "unenrolled_route")
    return repo, n


def link(repo, n):
    return {
        "repository": repo,
        "id": str(n),
        "key": f"{repo}#{n}",
        "url": f"https://github.com/{repo}/issues/{n}",
    }


def projection(ticket, row, marker):
    # Even private coordination never exports free text from a workspace.
    status, priority = row["status"], row["priority"]
    checked(
        re.fullmatch(r"PLF-[0-9]+", ticket)
        and status in ACTIVE | TERMINAL
        and priority in {"critical", "high", "normal", "low"},
        "invalid_metadata",
    )
    return {
        "title": f"[{ticket}] Workspace task · {priority}",
        "body": f"{marker}\nPlanfile `{ticket}` · `{status}` · `{priority}`\n\nTracking only. Details remain in the originating workspace.",
    }


def _matches_with_managed_description(payload, repo, n, remote, reader):
    """Accept only an exact trailing managed description block on a terminal issue."""
    from planfile.sync.github import GitHubBackend

    raw = reader()
    if view(raw) != remote or raw.get("title") != payload["title"]:
        return False
    body = raw.get("body") or ""
    try:
        bounds = GitHubBackend._description_bounds(body)
    except ValueError:
        return False
    if bounds is None:
        return False
    start, end = bounds
    return end == len(body) and body[:start] == f"{payload['body']}\n\n"


def _terminal_projection_matches(
    ticket, row, marker, repo, n, job, remote, reader=None, *, still_open=False
):
    """Prove that only the state (and optional managed description) changed.

    With ``still_open`` the issue of a finished ticket must still be open, so
    the managed description is its only permitted difference.
    """
    reason = {"done": "completed", "canceled": "not_planned"}.get(row["status"])
    if reason and still_open:
        reason = "open"
    if not reason or not remote or remote["state"] != reason:
        return False
    old = job.get("local")
    node = job.get("node")
    if not (
        job.get("managed") is True
        and job.get("repo") == repo
        and n
        and job.get("n") == n
        and isinstance(node, str)
        and node
        and isinstance(old, list)
        and len(old) == 2
        and old[0] in ACTIVE
        and old[1] == row["priority"]
    ):
        return False
    payload = projection(ticket, {"status": old[0], "priority": old[1]}, marker)
    original = view(
        {"id": node, "number": n, "url": link(repo, n)["url"], "state": "open", **payload}
    )
    if job.get("remote") != original:
        return False
    expected_remote = {**original, "state": reason}
    if remote == expected_remote:
        return True
    if reader is None or {k: v for k, v in remote.items() if k != "revision"} != {
        k: v for k, v in expected_remote.items() if k != "revision"
    }:
        return False
    return _matches_with_managed_description(payload, repo, n, remote, reader)


class Journal:
    @staticmethod
    def observe(path: Path) -> dict[str, dict]:
        """Read one existing journal snapshot without schema setup, recovery or file creation."""
        checked(path.is_file() and not path.is_symlink(), "missing_journal")
        # A live WAL can require shared-memory writes even on a read-only connection.
        if any(Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")):
            raise Mismatch("journal_busy")
        try:
            db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
            try:
                db.execute("PRAGMA query_only=ON")
                jobs = {}
                for ticket, raw in db.execute("SELECT ticket, data FROM jobs"):
                    checked(ticket not in jobs, "duplicate_journal_ticket")
                    try:
                        data = json.loads(raw)
                    except (ValueError, TypeError, RecursionError):
                        data = None
                    # An invalid unrelated job must not invalidate an independent check.
                    jobs[ticket] = data if isinstance(data, dict) else {}
                return jobs
            finally:
                db.close()
        except sqlite3.Error:
            raise Mismatch("journal_unavailable") from None

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS jobs (ticket TEXT PRIMARY KEY, data TEXT NOT NULL)"
        )

    def read(self):
        return {
            key: json.loads(data) for key, data in self.db.execute("SELECT ticket,data FROM jobs")
        }

    def save(self, key, data):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?)", (key, json.dumps(data)))

    def replace_if_current(self, ticket, before, after):
        """Don't replace newer recovery or binding evidence, even on an error path."""
        with self.db:
            if before != after:
                self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT data FROM jobs WHERE ticket=?", (ticket,)).fetchone()
            if not row or json.loads(row[0]) != before:
                return False
            if before != after:
                self.db.execute(
                    "UPDATE jobs SET data=? WHERE ticket=?", (json.dumps(after), ticket)
                )
            return True

    def reconciliation(self, ticket, revision, before, event, after):
        """One locked CAS for the audit record and the job transition."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT data FROM jobs WHERE ticket=?", (ticket,)).fetchone()
            checked(row and json.loads(row[0]) == before, "journal_changed")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS create_recovery "
                "(ticket TEXT, revision TEXT, event TEXT, occurred INTEGER, prior TEXT, "
                "PRIMARY KEY(ticket, revision, event))"
            )
            self.db.execute(
                "INSERT INTO create_recovery VALUES (?,?,?,?,?)",
                (ticket, revision, event, int(time.time()), row[0]),
            )
            self.db.execute("UPDATE jobs SET data=? WHERE ticket=?", (json.dumps(after), ticket))


class Workspace:
    def __init__(self, store, config, provider, journal, policy, *, apply=False):
        self.store = store
        self.config = config
        self.provider = provider
        self.journal = journal
        self.policy = policy
        self.apply = apply
        self.jobs = journal.read()
        self.identity = SyncState(
            store.base_dir, "github", repository=config["fallback"]
        ).store_identity
        checked(
            config["store"] == self.identity and config["schema"] == "planfile.workspace-github/v1",
            "store",
        )
        checked(
            config["repositories"][config["fallback"]]["private"] is True, "fallback_visibility"
        )
        self.counts = Counter()
        self.alerts = {}
        self.budget = config.get("limit", 8)

    def save(self, t, data, *, expected=None):
        if self.apply:
            if expected is None:
                self.journal.save(t, data)
            elif not self.journal.replace_if_current(t, expected, data):
                self.alerts[t] = "journal_changed"
                return
            self.jobs[t] = data

    def rows(self):
        result = {}
        for sprint in ("current", "backlog"):
            for t, row in self.store.load_sprint(sprint).get("tickets", {}).items():
                checked(t not in result, "duplicate_local_id")
                if (
                    t in self.jobs
                    or row["status"] in ACTIVE
                    or (row["status"] in TERMINAL and binding(row)[0])
                ):
                    result[t] = row
        # The store can archive a completion before the next timer tick.
        for t in self.jobs.keys() - result.keys():
            location = self.store._locate_ticket_source(t)
            if location:
                result[t] = location[1]
            else:
                self.alerts[t] = "missing_source"
        return result

    def current(self, t, row):
        location = self.store._locate_ticket_source(t)
        checked(location and location[1] == row and not excluded(row), "local_changed")
        ticket = self.store.get_ticket(t, repair_index=False)
        checked(
            ticket and ticket.status == row["status"] and binding(ticket) == binding(row),
            "local_revision",
        )
        return ticket

    def change(self, t, row, reason, **patch):
        current = self.current(t, row)
        new = self.store.update_ticket(
            t,
            actor="workspace-sync",
            reason=reason,
            expected_updated_at=current.updated_at.isoformat(),
            expected_snapshot=row,
            **patch,
        )
        checked(new is not None, "write_conflict")

    def baseline(self, t, row, repo, remote, managed):
        self.save(
            t,
            {
                "repo": repo,
                "n": remote["number"],
                "node": remote["node"],
                "local": [row["status"], row["priority"]],
                "remote": remote,
                "managed": managed,
            },
        )

    def fail(self, t, job, code):
        now = int(time.time())
        count = job.get("attempts", 0) + 1
        self.alerts[t] = code
        observed = job.keys() == SKIP_FIELDS
        self.save(
            t,
            {
                **({} if observed else job),
                "error": code,
                "since": job.get("since", now),
                "attempts": count,
                "due": now + min(MAX_RETRY_SECONDS, 30 * 2 ** min(count, 7)),
            },
            expected=job if observed or _error_only(job) else None,
        )

    def _pending_create(self, ticket):
        job = self.jobs.get(ticket, {})
        checked(
            re.fullmatch(r"PLF-[0-9]+", ticket)
            and job.get("pending") is True
            and not job.get("remote")
            and not job.get("node"),
            "not_pending",
        )
        rows = self.rows()
        row = rows.get(ticket)
        checked(
            row and row.get("id", ticket) == ticket and not excluded(row), "missing_or_excluded"
        )
        self.current(ticket, row)
        repo, number = route(row, self.config)
        checked(
            job.get("repo") == repo and ticket not in self.config.get("bindings", {}),
            "changed_binding",
        )
        known = job.get("n")
        checked(known is None or (type(known) is int and known > 0), "invalid_number")
        checked(not number or number == known, "changed_binding")
        checked(
            not row.get("external_id") or (number and str(number) == str(row["external_id"])),
            "changed_binding",
        )
        execution = row.get("execution") or {}
        checked(
            not (
                execution.get("assigned_to")
                or execution.get("lease_expires_at")
                or execution.get("state") in {"claimed", "running"}
            ),
            "busy",
        )
        checked(row["status"] in ACTIVE | TERMINAL and self.budget > 0, "invalid_recovery")
        old = job.get("local")
        checked(isinstance(old, list) and len(old) == 2 and old[0] in ACTIVE, "invalid_original")
        marker = f"<!-- planfile:deduplication-key={repo}:{self.identity}:{ticket} -->"
        payload = projection(ticket, {"status": old[0], "priority": old[1]}, marker)
        self.provider.snapshot({repo: set()})
        checked(repo in self.provider.valid, "provider_identity")
        remote = self.provider.find(repo, marker, ticket=ticket)
        if remote:
            n = remote["number"]
            checked(
                type(n) is int
                and n > 0
                and job.get("n") in (None, n)
                and not any(k != ticket and binding(v) == (repo, n) for k, v in rows.items())
                and link(repo, n)["key"] not in self.config.get("bindings", {}).values(),
                "changed_binding",
            )
            self._verify_create(repo, remote, payload)
        else:
            checked(not number and not job.get("n") and not job.get("replacement"), "readback_only")
        return row, job, repo, remote, payload, marker

    def _verify_create(self, repo, remote, payload):
        n = remote["number"]
        checked(
            type(n) is int
            and n > 0
            and remote.get("node")
            and remote["url"] == link(repo, n)["url"]
            and remote["state"] == "open"
            and remote["revision"]
            == view({"id": "check", "number": 0, "url": "", "state": "open", **payload})["revision"]
            and view(self.provider.read(repo, n)) == remote,
            "creation_readback",
        )

    def reconcile_create(self, ticket, *, expect=None, replace_missing=False):
        """Explicit, single-ticket operation. Scheduled runs never enter here."""
        row, job, repo, remote, payload, marker = self._pending_create(ticket)
        pin = self.config["repositories"][repo]
        bound = binding(row)[1]
        evidence = [self.identity, self.config.get("account"), repo, pin, ticket, row, job, remote]
        revision = hashlib.sha256(
            json.dumps(evidence, sort_keys=True, default=str).encode()
        ).hexdigest()
        action = "restore_baseline" if bound else "bind" if remote else "replace_missing"
        report = {
            "ticket": ticket,
            "repository": repo,
            "repository_id": pin["id"],
            "revision": revision,
            "action": action,
            "number": remote["number"] if remote else None,
            "applied": False,
            "alerts": {},
        }
        if not self.apply:
            return report
        checked(expect == revision, "stale_revision")
        checked((remote is None) == replace_missing, "action_changed")
        self.current(ticket, row)
        if remote is None:
            checked(self.provider.find(repo, marker, ticket=ticket) is None, "marker_changed")
            self.current(ticket, row)
            # One explicit replacement at most. A lost reply permits readback only.
            reserved = {**job, "replacement": revision}
            self.journal.reconciliation(ticket, revision, job, "dispatch", reserved)
            self.jobs[ticket] = job = reserved
            remote = self.provider.create(repo, payload)
            self._verify_create(repo, remote, payload)
        n = remote["number"]
        checked(
            self.provider.find(repo, marker, ticket=ticket) == remote,
            "marker_changed",
        )
        checked(
            not any(k != ticket and binding(v) == (repo, n) for k, v in self.rows().items()),
            "shared_issue",
        )
        self.current(ticket, row)
        if not bound:
            reserved = {**job, "n": n}
            self.journal.reconciliation(ticket, revision, job, "bind", reserved)
            self.jobs[ticket] = job = reserved
            self.change(
                ticket,
                row,
                "Reconciled workspace issue " + revision,
                sync={**(row.get("sync") or {}), "github": link(repo, n)},
                backend="github",
                external_id=str(n),
            )
        # This is the issue's original projection. The normal policy observes any
        # subsequent local change (including completion) on the next timer tick.
        after = {
            "repo": repo,
            "n": n,
            "node": remote["node"],
            "local": job["local"],
            "remote": remote,
            "managed": True,
        }
        self.journal.reconciliation(ticket, revision, job, "resolved", after)
        self.jobs[ticket] = after
        return {**report, "number": n, "applied": True}

    def read_priority(self, t, row, marker, remote, repo):
        # Only accept a change to the bounded priority field. A free-text
        # edit relinquishes control of the body instead of copying it.
        for priority in ("low", "normal", "high", "critical"):
            candidate = {**row, "priority": priority}
            payload = projection(t, candidate, marker)
            expected = view(
                {
                    "id": remote["node"],
                    "number": remote["number"],
                    "url": remote["url"],
                    "state": "open",
                    **payload,
                }
            )
            if expected == remote and priority != row["priority"]:
                if self.apply:
                    checked(self.budget > 0, "deferred_budget")
                    self.budget -= 1
                    checked(
                        view(self.provider.read(repo, remote["number"])) == remote,
                        "priority_changed",
                    )
                    self.change(t, row, "Verified workspace priority", priority=priority)
                self.counts["priority_local"] += 1
                return candidate
        return None

    def _skip_key(self, t, row, repo, marker, job):
        """Bind absence to the exact local snapshot and enrolled repository."""
        if row["status"] not in TERMINAL or not (_error_only(job) or job.keys() == SKIP_FIELDS):
            return None
        checked(t not in self.config.get("bindings", {}), "changed_binding")
        checked(route(row, self.config) == (repo, None), "local_changed")
        checked(self.config["store"] == self.identity, "store")
        pin = self.config["repositories"][repo]
        subject = [marker, self.config.get("account"), pin, row]
        return hashlib.sha256(json.dumps(subject, sort_keys=True).encode()).hexdigest()

    def _record_skip(self, t, row, repo, marker, job, key, reuse):
        self.current(t, row)
        checked(repo in self.provider.valid, "provider_identity")
        checked(self._skip_key(t, row, repo, marker, job) == key, "local_changed")
        # Never renew on replay. Keep the job so the next run still considers
        # an archived row, including a new binding or a changed route.
        after = job if reuse else {"terminal_skip": key, "checked_at": int(time.time())}
        self.save(t, after, expected=job)

    def step(self, t, row, repo, n, remote, shared):
        job = self.jobs.get(t, {})
        if job.get("due", 0) > time.time() and not _released_binding(
            job, row, repo, n, remote, shared
        ):
            self.alerts[t] = job["error"]
            return
        if job.get("repo"):
            checked(
                job["repo"] == repo
                and (job.get("n") in (None, n) or (not n and job.get("pending"))),
                "changed_binding",
            )
        if not n and job.get("pending") and job.get("local") != [row["status"], row["priority"]]:
            raise Mismatch("pending_revision_changed")
        if n and not job.get("remote") and not job.get("pending") and "bindings" in self.config:
            checked(self.config["bindings"].get(t) == link(repo, n)["key"], "unverified_binding")
        if not n and not job.get("pending"):
            checked(not row.get("external_id"), "unresolved_external_id")
        checked(repo in self.provider.valid, "provider_identity")
        marker = f"<!-- planfile:deduplication-key={repo}:{self.identity}:{t} -->"
        pending = job.get("pending", False)
        busy = _busy(row)
        skip_key = None
        if self.apply and not (n or pending or shared or busy):
            skip_key = self._skip_key(t, row, repo, marker, job)
        reuse = _fresh_skip(job, skip_key)
        if not n and self.apply and not reuse:
            if self.budget <= 0:
                self.fail(t, job, "deferred_budget")
                return
            # A matching title with an edited marker is not a negative result.
            if skip_key:
                remote = self.provider.find(repo, marker, ticket=t)
            else:
                remote = self.provider.find(repo, marker)
            if remote is not None:
                checked(pending and job.get("n") in (None, remote["number"]), "unclaimed_marker")
        if pending and n:
            checked(job.get("n") == n and remote and remote["state"] == "open", "pending_binding")
            projected = projection(t, row, marker)
            expected = view(
                {
                    "id": remote["node"],
                    "number": n,
                    "url": link(repo, n)["url"],
                    "state": "open",
                    **projected,
                }
            )
            checked(remote == expected, "pending_readback")
            self.baseline(t, row, repo, remote, True)
            self.counts["recovered"] += 1
            return
        previous = job.get("remote")
        if remote:
            checked(remote["url"] == link(repo, n or remote["number"])["url"], "wrong_url")
            checked(not previous or previous["node"] == remote["node"], "node_changed")
        local = [row["status"], row["priority"]]
        managed = job.get("managed", False)
        # Older URIReactor policies keep their original conflict behavior.
        evidence = {}
        if (
            not (shared or pending or busy)
            and hasattr(self.policy.Observation, "terminal_projection_matches")
            and _terminal_projection_matches(
                t,
                row,
                marker,
                repo,
                n,
                job,
                remote,
                reader=lambda: self.provider.read(repo, n),
            )
        ):
            evidence["terminal_projection_matches"] = True
        remote_changed = bool(previous and previous != remote)
        if remote_changed and not (shared or pending or busy):
            # Another synchronization may append its managed description. That is
            # no edit by a person, so the finished ticket can close its issue.
            remote_changed = not _terminal_projection_matches(
                t,
                row,
                marker,
                repo,
                n,
                job,
                remote,
                reader=lambda: self.provider.read(repo, n),
                still_open=True,
            )
        action = self.policy.decide(
            self.policy.Observation(
                status=row["status"],
                remote=remote["state"] if remote else "absent",
                verified=True,
                bound=bool(n),
                shared=shared,
                pending_create=pending,
                previous=bool(previous),
                local_changed=bool(previous and job["local"] != local),
                remote_changed=remote_changed,
                managed=managed or pending,
                busy=busy,
                **evidence,
            )
        )
        self.counts[action] += 1
        if action.startswith(("hold_", "retry_")):
            self.fail(t, job, action)
            return
        if skip_key:
            checked(action == "skip" and remote is None, "unexpected_terminal_action")
            self._record_skip(t, row, repo, marker, job, skip_key, reuse)
            return
        if action == "observe":
            if evidence and self.apply:
                # The policy permits a fresh baseline only. Keep the prior
                # journal entry if another writer moved either side.
                checked(view(self.provider.read(repo, n)) == remote, "terminal_issue_changed")
                self.current(t, row)
            # Never overwrite human edits to a generated issue on a later pass.
            if previous and remote["revision"] != previous["revision"]:
                changed = None
                if managed and not shared and not busy and remote["state"] == "open":
                    changed = self.read_priority(t, row, marker, remote, repo)
                if changed:
                    row = changed
                else:
                    managed = False
                    self.counts["remote_edit"] += 1
            if previous != remote or job.get("local") != local or job.get("error"):
                self.baseline(t, row, repo, remote, managed)
            return
        if not self.apply or action == "skip":
            return
        if self.budget <= 0:
            self.fail(t, job, "deferred_budget")
            return
        self.budget -= 1
        self.current(t, row)
        if action in {"create", "bind"}:
            payload = projection(t, row, marker)
            if action == "create":
                # Journal BEFORE dispatch. A lost response permits readback only.
                self.save(t, {"repo": repo, "pending": True, "local": local})
                remote = self.provider.create(repo, payload)
            checked(
                remote["url"] == link(repo, remote["number"])["url"]
                and remote["state"] == "open"
                and remote["revision"]
                == view({"id": "check", "number": 0, "url": "", "state": "open", **payload})[
                    "revision"
                ],
                "creation_readback",
            )
            n = remote["number"]
            self.save(t, {"repo": repo, "n": n, "pending": True, "local": local})
            self.change(
                t,
                row,
                "Verified workspace issue",
                sync={**(row.get("sync") or {}), "github": link(repo, n)},
                backend="github",
                external_id=str(n),
            )
            managed = True
        elif action in {"complete_local", "cancel_local"}:
            checked(view(self.provider.read(repo, n)) == remote, "closure_changed")
            status = "done" if action == "complete_local" else "canceled"
            self.change(
                t, row, f"GitHub {repo}#{n} status only, no acceptance inferred", status=status
            )
            row = {**row, "status": status}
        elif action == "close_remote":
            reason = "COMPLETED" if row["status"] == "done" else "NOT_PLANNED"
            result = self.provider.patch(repo, remote, {"stateReason": reason})
            checked(
                result["node"] == remote["node"] and result["state"] == reason.lower(),
                "closure_readback",
            )
            remote = result
        elif action == "update_remote":
            payload = projection(t, row, marker)
            result = self.provider.patch(repo, remote, payload)
            checked(
                result
                == view(
                    {
                        "id": remote["node"],
                        "number": n,
                        "url": remote["url"],
                        "state": "open",
                        **payload,
                    }
                ),
                "update_readback",
            )
            remote = result
        else:
            raise Mismatch("unknown_action")
        self.baseline(t, row, repo, remote, managed)

    def intake(self, repo, remote):
        """Map one explicitly labeled owner issue, even after a crash before journaling."""
        n = remote["number"]
        checked(
            repo in self.provider.valid and remote["url"] == link(repo, n)["url"],
            "inbound_identity",
        )
        label = f"dedupe:workspace-github-{self.config['repositories'][repo]['id']}-{n}"
        if any(
            label in (r.get("labels") or [])
            for r in self.store.load_backlog().get("tickets", {}).values()
        ):
            return
        self.counts["incoming"] += 1
        if not self.apply:
            return
        if self.budget <= 0:
            self.alerts[f"{repo}#{n}"] = "deferred_budget"
            return
        self.budget -= 1
        raw = self.provider.read(repo, n)
        checked(
            view(raw) == remote
            and raw["user"]["id"] == self.config["account"]
            and any(x["name"] == "planfile-workspace" for x in raw["labels"]),
            "inbound_changed",
        )
        with self.store.deduplication_lock(label) as live:
            if live:
                return
            t = self.store._next_id_unlocked()
            ticket = Ticket(
                id=t,
                name=f"GitHub {repo}#{n}",
                sprint="backlog",
                description=remote["url"],
                labels=[label, "planning"],
                sync={"github": link(repo, n)},
                integration=["github"],
            )
            self.baseline(t, {"status": "open", "priority": "normal"}, repo, remote, False)
            self.store._create_ticket_unlocked(ticket)

    def waiting(self, tickets):
        """Due tickets that only lacked a write in an earlier run, longest wait first."""
        now = time.time()
        due = [
            t
            for t in tickets
            if self.jobs.get(t, {}).get("error") == "deferred_budget"
            and self.jobs[t].get("due", 0) <= now
        ]
        return sorted(due, key=lambda t: (self.jobs[t].get("since", 0), int(t[4:])))

    def run(self):
        rows = self.rows()
        routes = {}
        requests = {r: set() for r in self.config["repositories"]}
        counts = Counter(binding(row) for row in rows.values())
        for t, row in rows.items():
            if row.get("id", t) != t or not re.fullmatch(r"PLF-[0-9]+", t):
                self.alerts["invalid_ticket"] = "identity"
                continue
            if excluded(row):
                self.counts["opt_out"] += 1
                continue
            try:
                repo, n = route(row, self.config)
                routes[t] = (repo, n)
                if n:
                    requests[repo].add(n)
            except (Mismatch, TypeError, AttributeError):
                self.alerts[t] = "invalid_route"
        remote = self.provider.snapshot(requests)
        for repo in requests.keys() - self.provider.valid:
            self.alerts[repo] = "identity_changed"

        def attempt(t):
            repo, n = routes[t]
            try:
                self.step(
                    t, rows[t], repo, n, remote.get((repo, n)), bool(n and counts[repo, n] > 1)
                )
            except RateLimited:
                raise
            except Exception as exc:
                self.fail(
                    t,
                    self.jobs.get(t, {}),
                    str(exc) if isinstance(exc, Mismatch) else type(exc).__name__,
                )

        # Waiting work goes first, but leaves half of the writes to other work.
        waiting = self.waiting(routes)
        others = [t for t in routes if t not in waiting]
        reserved = self.budget // 2
        while waiting and self.budget > reserved:
            attempt(waiting.pop(0))
        for t in others:
            attempt(t)
        for repo, item in self.provider.incoming:
            if not counts[repo, item["number"]]:
                try:
                    self.intake(repo, item)
                except RateLimited:
                    raise
                except Exception as exc:
                    self.alerts[item["url"]] = type(exc).__name__
        for t in waiting:
            attempt(t)
        return {
            "counts": dict(self.counts),
            "alerts": self.alerts,
            "alert_classes": classify_alerts(self.alerts),
            "tickets": len(rows),
            "issues": len(remote),
            "repositories": len(self.provider.valid),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--reconcile-create", metavar="TICKET")
    parser.add_argument("--expect-revision")
    parser.add_argument("--replace-missing", action="store_true")
    args = parser.parse_args()
    if args.reconcile_create is not None:
        if not re.fullmatch(r"PLF-[0-9]+", args.reconcile_create):
            parser.error("invalid ticket")
        if args.apply != bool(args.expect_revision) or (args.replace_missing and not args.apply):
            parser.error("applying recovery requires --expect-revision from a preview")
    elif args.expect_revision is not None or args.replace_missing:
        parser.error("recovery options require --reconcile-create")
    os.umask(0o077)
    root = args.root.resolve()
    folder = root / ".planfile" / "sync"
    checked(folder.resolve() == folder and folder.is_dir(), "workspace")
    config_path = folder / "workspace.json"
    checked(
        config_path.resolve() == config_path
        and config_path.stat().st_uid == os.getuid()
        and not config_path.stat().st_mode & 0o022,
        "enrollment",
    )
    config = json.loads(config_path.read_text())
    from urireactor import planfile_sync

    with FileLock(str(folder / "workspace.lock"), timeout=1):
        try:
            journal = Journal(folder / "workspace.sqlite3" if args.apply else ":memory:")
            if not args.apply and (folder / "workspace.sqlite3").exists():
                with sqlite3.connect(f"file:{folder}/workspace.sqlite3?mode=ro", uri=True) as db:
                    db.backup(journal.db)
            with observation_headers():
                worker = Workspace(
                    Store(root), config, GitHub(config), journal, planfile_sync, apply=args.apply
                )
                if args.reconcile_create:
                    report = worker.reconcile_create(
                        args.reconcile_create,
                        expect=args.expect_revision,
                        replace_missing=args.replace_missing,
                    )
                else:
                    report = worker.run()
        except RateLimited as exc:
            report = {"alerts": {args.reconcile_create or "workspace": "rate_limited"}}
            if exc.retry_after_seconds is not None:
                report["retry_after_seconds"] = exc.retry_after_seconds
            if exc.retry_at_unix is not None:
                report["retry_at_unix"] = exc.retry_at_unix
        except Mismatch as exc:
            report = {"alerts": {args.reconcile_create or "workspace": str(exc)}}
        except Exception as exc:
            report = {"alerts": {"workspace": type(exc).__name__}}
        report.setdefault("alert_classes", classify_alerts(report["alerts"]))
        report["heartbeat"] = int(time.time())
        if args.apply and not args.reconcile_create:
            _atomic_write_text(folder / "workspace-status.json", json.dumps(report, indent=2))
        print(json.dumps(report))
        # The timer waits for a busy or held ticket; an operator's single recovery must succeed.
        failed = report["alerts"] if args.reconcile_create else report["alert_classes"]["hard"]
        return 2 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
