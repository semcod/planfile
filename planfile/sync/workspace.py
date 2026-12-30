"""Reconcile one enrolled multi-repository Store with GitHub.

Run python -m planfile.sync.workspace ROOT [--apply]. Only the workspace
profile loads the optional urireactor policy. The enrollment pins the account,
Store identity, repository IDs, visibility and the private fallback. Only issue
metadata leaves this store. Direct GitHub intake requires the owner and the
planfile-workspace label. Never import an executor or permissions from an issue.
"""

from __future__ import annotations

import argparse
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
from planfile.sync.workspace_github import GitHub, Mismatch, checked, view

TERMINAL = {"done", "canceled"}
ACTIVE = {"open", "in_progress", "blocked", "review"}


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


class Journal:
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

    def save(self, t, data):
        if self.apply:
            self.journal.save(t, data)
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
        self.save(
            t,
            {
                **job,
                "error": code,
                "since": job.get("since", now),
                "attempts": count,
                "due": now + min(3600, 30 * 2 ** min(count, 7)),
            },
        )
        self.alerts[t] = code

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

    def step(self, t, row, repo, n, remote, shared):
        job = self.jobs.get(t, {})
        if job.get("due", 0) > time.time():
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
        if not n and self.apply and self.budget <= 0:
            self.fail(t, job, "deferred_budget")
            return
        if not n and self.apply and self.budget > 0:
            remote = self.provider.find(repo, marker)
            if remote:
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
        execution = row.get("execution") or {}
        busy = bool(
            execution.get("lease_expires_at")
            or execution.get("assigned_to")
            or execution.get("state") in {"claimed", "running"}
        )
        managed = job.get("managed", False)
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
                remote_changed=bool(previous and previous != remote),
                managed=managed or pending,
                busy=busy,
            )
        )
        self.counts[action] += 1
        if action.startswith(("hold_", "retry_")):
            self.fail(t, job, action)
            return
        if action == "observe":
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
        for t, (repo, n) in routes.items():
            try:
                self.step(
                    t, rows[t], repo, n, remote.get((repo, n)), bool(n and counts[repo, n] > 1)
                )
            except Exception as exc:
                self.fail(
                    t,
                    self.jobs.get(t, {}),
                    str(exc) if isinstance(exc, Mismatch) else type(exc).__name__,
                )
        for repo, item in self.provider.incoming:
            if not counts[repo, item["number"]]:
                try:
                    self.intake(repo, item)
                except Exception as exc:
                    self.alerts[item["url"]] = type(exc).__name__
        return {
            "counts": dict(self.counts),
            "alerts": self.alerts,
            "tickets": len(rows),
            "issues": len(remote),
            "repositories": len(self.provider.valid),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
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
            worker = Workspace(
                Store(root), config, GitHub(config), journal, planfile_sync, apply=args.apply
            )
            report = worker.run()
        except Exception as exc:
            report = {"alerts": {"workspace": type(exc).__name__}}
        report["heartbeat"] = int(time.time())
        if args.apply:
            _atomic_write_text(folder / "workspace-status.json", json.dumps(report, indent=2))
        print(json.dumps(report))
        return 2 if report["alerts"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
