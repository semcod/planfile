"""Read-only per-ticket verifier comparing one workspace Store ticket to its GitHub issue.

Never writes to the Planfile Store, journal, or GitHub. Reuses route/binding/projection
helpers from ``planfile.sync.workspace`` and ``planfile.sync.workspace_github``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from yaml import YAMLError

from planfile.core.store import Store
from planfile.project_paths import is_operational_store_enabled
from planfile.sync.publication_status import extract_github_issue_binding as binding
from planfile.sync.state import SyncState
from planfile.sync.workspace import (
    ACTIVE,
    TERMINAL,
    TRANSIENT_ALERTS,
    Journal,
    excluded,
    link,
    projection,
    route,
)
from planfile.sync.workspace_github import GitHub, Mismatch, RateLimited, observation_headers, view

OBSERVATION_SCHEMA = "planfile.workspace-observation/v1"
_TICKET_RE = re.compile(r"^PLF-[0-9]{1,20}$")
_MARKER_RE = re.compile(
    r"<!--\s*planfile:deduplication-key=([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+):([^:\s>]+):(PLF-[0-9]+)\s*-->"
)
_REMOTE_REASON_FOR_STATUS = {"done": "completed", "canceled": "not_planned"}
_TRANSIENT_ERRORS = (subprocess.SubprocessError, TimeoutError, OSError, RuntimeError, ConnectionError)


def marker_for(repository: str, store_identity: str, ticket_id: str) -> str:
    return f"<!-- planfile:deduplication-key={repository}:{store_identity}:{ticket_id} -->"


def parse_markers(body: str) -> list[tuple[str, str, str]]:
    return [(m.group(1), m.group(2), m.group(3)) for m in _MARKER_RE.finditer(body or "")]


def _result(
    *,
    ticket_id: str,
    verdict: str,
    store_identity: str | None = None,
    repository: str | None = None,
    repository_id: int | None = None,
    issue_number: int | None = None,
    issue_node: str | None = None,
    issue_url: str | None = None,
    local_status: str | None = None,
    local_priority: str | None = None,
    expected_remote_state: str | None = None,
    observed_remote_state: str | None = None,
    closure_reason: str | None = None,
    marker_verified: bool = False,
    in_parity: bool = False,
    transient: bool = False,
    error_code: str | None = None,
    drift_kind: str | None = None,
    duplicate_tickets: list[str] | None = None,
    retry_after_seconds: int | None = None,
    retry_at_unix: int | None = None,
) -> dict[str, Any]:
    """Build a bounded, redacted, machine-readable observation report."""
    return {
        "schema": OBSERVATION_SCHEMA,
        "read_only": True,
        "mutates_state": False,
        "grants_authority": False,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "ticket_id": ticket_id,
        "store_identity": store_identity,
        "repository": repository,
        "repository_id": repository_id,
        "issue_number": issue_number,
        "issue_node": issue_node,
        "issue_url": issue_url,
        "local_status": local_status,
        "local_priority": local_priority,
        "expected_remote_state": expected_remote_state,
        "observed_remote_state": observed_remote_state,
        "closure_reason": closure_reason,
        "marker_verified": marker_verified,
        "verdict": verdict,
        "in_parity": in_parity,
        "transient": transient,
        "error_code": error_code,
        "drift_kind": drift_kind,
        "duplicate_tickets": [t for t in (duplicate_tickets or []) if _TICKET_RE.fullmatch(t)][:16],
        "retry_after_seconds": retry_after_seconds,
        "retry_at_unix": retry_at_unix,
        "journal_verified": False,
    }


def _collect_store_rows(store: Store) -> tuple[dict[str, dict[str, Any] | None], dict[tuple[str, int], list[str]]]:
    rows: dict[str, dict[str, Any] | None] = {}
    bindings: dict[tuple[str, int], list[str]] = {}
    for sprint in ("current", "backlog"):
        sprint_data = store.load_sprint(sprint) or {}
        for tid, row in (sprint_data.get("tickets") or {}).items():
            # A repeated ID within the two active sprints is ambiguous even if the rows agree.
            rows[tid] = None if tid in rows else row
            repo, num = binding(row)
            if repo and num:
                bindings.setdefault((repo, num), []).append(tid)
    return rows, bindings


def _locate_ticket_row(store: Store, ticket_id: str, rows: dict[str, dict[str, Any] | None]) -> dict[str, Any] | None:
    if ticket_id in rows:
        return rows[ticket_id]
    located = store._locate_ticket_source(ticket_id)
    if located:
        return located[1]
    return None


def _expected_remote_state(status: str) -> str | None:
    if status in ACTIVE:
        return "open"
    return _REMOTE_REASON_FOR_STATUS.get(status)


def _matches_projection(
    ticket_id: str,
    row: Mapping[str, Any],
    marker: str,
    raw: Mapping[str, Any],
    expected_state: str,
) -> bool:
    expected = projection(ticket_id, row, marker)
    if (raw.get("title") or "") == expected["title"] and (raw.get("body") or "") == expected["body"]:
        return True
    # Closed issues generated while active retain the original active status text in their body.
    if row["status"] in TERMINAL and expected_state in {"completed", "not_planned"}:
        for prior_status in ACTIVE:
            prior = projection(ticket_id, {**row, "status": prior_status}, marker)
            if (raw.get("title") or "") == prior["title"] and (raw.get("body") or "") == prior["body"]:
                return True
    return False


def _projection_echo(
    raw: Mapping[str, Any], base: Mapping[str, Any], journal: Mapping[str, dict] | None,
) -> bool:
    """Describe only the exact current shape. A duplicate still fails identity.

    Compare the full generated envelope, including its line breaks. The
    description importer deliberately removes identities and strips spaces,
    so importing first would also recognize some edited bodies.
    """
    from planfile.core.ticket_radar import _human_description
    from planfile.sync.github import GitHubBackend

    ticket, repo = base["ticket_id"], base["repository"]
    marker = marker_for(repo, base["store_identity"], ticket)
    expected = projection(ticket, {"status": base["local_status"], "priority": base["local_priority"]}, marker)
    body = raw["body"]
    prefix = expected["body"] + "\n\n" + GitHubBackend.DESCRIPTION_START + "\n"
    suffix = "\n" + GitHubBackend.DESCRIPTION_END
    # The canonical radar formatter limits the advisory suffix to 512 characters.
    if (
        raw["title"] != expected["title"]
        or len(body) > len(prefix) + len(expected["body"]) + 512 + len(suffix)
        or not body.startswith(prefix)
        or not body.endswith(suffix)
        or _human_description(body[len(prefix):-len(suffix)]) != expected["body"]
        or view(raw)["state"] != base["expected_remote_state"]
    ):
        return False

    labels = raw.get("labels", [])
    if not isinstance(labels, list):
        return False
    for label in labels:
        name = label.get("name") if isinstance(label, dict) else label
        if not isinstance(name, str):
            return False
        if name.startswith("priority-") and name != "priority-" + base["local_priority"]:
            return False
        if name.startswith("repo:") and name != "repo:" + repo:
            return False

    # A supplied binding can contradict a visual match. Never use it to
    # certify a duplicate or to advance the journal's verification state.
    if journal is None:
        return True
    job = journal.get(ticket)
    node = raw.get("node_id", raw.get("id"))
    number = base["issue_number"]
    if not isinstance(job, Mapping):
        return False
    remote = job.get("remote")
    if remote is not None and (
        not isinstance(remote, Mapping)
        or type(remote.get("number")) is not int
        or (remote.get("node"), remote["number"], remote.get("url")) != (node, number, link(repo, number)["url"])
    ):
        return False
    return (
        type(job.get("n")) is int
        and (job.get("repo"), job["n"], job.get("node")) == (repo, number, node)
        and all(isinstance(other, Mapping) for other in journal.values())
        and not _shared_job(journal, ticket, (repo, number), node)
    )


def _validate_remote_identity(
    raw: Mapping[str, Any],
    *,
    repo: str,
    repo_id: int | None,
    number: int,
    ticket_id: str,
    store_identity: str,
    base: dict[str, Any],
) -> dict[str, Any] | None:
    html_url = str(raw.get("html_url") or raw.get("url") or "")
    if "pull_request" in raw or raw.get("is_pull_request") is True or "/pull/" in html_url:
        return _result(**base, verdict="pull_request_not_issue", error_code="pull_request_in_place_of_issue")

    if type(raw.get("number")) is not int or raw["number"] != number:
        return _result(**base, verdict="issue_mismatch", error_code="unexpected_issue_number")
    node = raw.get("node_id", raw.get("id"))
    if not isinstance(node, str) or not re.fullmatch(r"[a-zA-Z0-9_=-]{1,128}", node):
        return _result(**base, verdict="issue_mismatch", error_code="missing_issue_node")
    state = raw.get("state")
    reason = raw.get("stateReason") or raw.get("state_reason")
    if (
        not isinstance(state, str)
        or state.lower() not in {"open", "closed"}
        or (reason is not None and str(reason).lower() not in {"completed", "not_planned", "duplicate", "reopened"})
        or (state.lower() == "open" and reason is not None and str(reason).lower() != "reopened")
        or not isinstance(raw.get("title"), str)
        or not isinstance(raw.get("body"), (str, type(None)))
    ):
        return _result(**base, verdict="remote_mismatch", error_code="invalid_remote_payload")
    raw_repo_id = raw.get("repository_id")
    if raw_repo_id is not None and (type(raw_repo_id) is not int or raw_repo_id != repo_id):
        return _result(**base, verdict="repository_mismatch", error_code="repository_id_mismatch")

    expected_url = link(repo, number)["url"]
    if html_url != expected_url or (
        "repository_url" in raw and raw["repository_url"] != f"https://api.github.com/repos/{repo}"
    ):
        return _result(**base, verdict="issue_mismatch", error_code="unexpected_issue_url")

    markers = parse_markers(str(raw.get("body") or ""))
    if not markers:
        return _result(**base, verdict="missing_marker", error_code="marker_missing")
    if len(markers) > 1:
        return _result(**base, verdict="duplicate_marker", error_code="multiple_markers")

    m_repo, m_store, m_ticket = markers[0]
    if m_store != store_identity:
        return _result(**base, verdict="foreign_store_marker", error_code="different_store_same_ticket")
    if m_repo != repo:
        return _result(**base, verdict="repository_mismatch", error_code="marker_repository_mismatch")
    if m_ticket != ticket_id:
        return _result(**base, verdict="ticket_mismatch", error_code="marker_ticket_mismatch")
    return None


class _WorkspaceReader:
    """Verify repository pins on demand, after local routing and duplicate checks."""

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.provider: GitHub | None = None

    def read(self, repo: str, number: int) -> dict[str, Any]:
        with observation_headers():
            if self.provider is None:
                self.provider = GitHub(self.config)
            if repo not in self.provider.valid:
                self.provider.verify_observation_repository(repo)
            return self.provider.read(repo, number)


def _read_remote_safe(provider, repo, number, base):
    try:
        raw = provider.read(repo, number)
    except RateLimited as exc:
        return None, _result(
            **base, verdict="read_unavailable", error_code="rate_limited", transient=True,
            retry_after_seconds=exc.retry_after_seconds, retry_at_unix=exc.retry_at_unix,
        )
    except Mismatch as exc:
        allowed = {"account", "viewer", "repository", "readback", "issue_not_found"}
        code = str(exc) if str(exc) in allowed else "provider_mismatch"
        return None, _result(**base, verdict="remote_mismatch", error_code=code)
    except _TRANSIENT_ERRORS as exc:
        code = "timeout" if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) else "transport_error"
        return None, _result(**base, verdict="read_unavailable", error_code=code, transient=True)
    except (ValueError, KeyError, TypeError, AttributeError):
        raw = None
    if not isinstance(raw, Mapping):
        return None, _result(**base, verdict="remote_mismatch", error_code="invalid_remote_payload")
    return dict(raw), None


def _compare_remote_state(
    *,
    ticket_id: str,
    row: Mapping[str, Any],
    marker: str,
    raw: Mapping[str, Any],
    base: dict[str, Any],
) -> dict[str, Any]:
    remote_view = view(raw)
    expected_state = base["expected_remote_state"]
    observed_state = remote_view["state"]
    enriched = {
        **base,
        "issue_node": remote_view["node"],
        "issue_url": remote_view["url"],
        "observed_remote_state": observed_state,
        "marker_verified": True,
    }
    if row["status"] in TERMINAL and observed_state == "open":
        return _result(
            **enriched,
            verdict="closure_lag",
            drift_kind="closure_lag",
            error_code="remote_still_open_after_local_terminal",
        )
    if observed_state != expected_state:
        drift_kind = "reason_mismatch" if (row["status"] in TERMINAL and observed_state != "open") else "state_mismatch"
        return _result(
            **enriched,
            verdict="remote_drift",
            drift_kind=drift_kind,
            error_code=f"expected_{expected_state}_got_{observed_state}",
        )
    labels = raw.get("labels", [])
    if not isinstance(labels, list):
        return _result(**enriched, verdict="remote_mismatch", error_code="invalid_labels")
    for label in labels:
        name = label.get("name") if isinstance(label, dict) else label
        if not isinstance(name, str):
            return _result(**enriched, verdict="remote_mismatch", error_code="invalid_labels")
        if name.startswith("priority-") and name != "priority-" + row["priority"]:
            return _result(**enriched, verdict="remote_drift", error_code="priority_label_mismatch",
                           drift_kind="priority_mismatch")
    if not _matches_projection(ticket_id, row, marker, raw, expected_state):
        return _result(
            **enriched,
            verdict="remote_drift",
            drift_kind="projection_mismatch",
            error_code="projection_body_or_title_drift",
        )
    return _result(
        **enriched,
        verdict="parity_confirmed",
        in_parity=True,
        closure_reason=expected_state if row["status"] in TERMINAL else None,
    )


def _canonical_link(github, repo, number):
    return isinstance(github, Mapping) and all(
        github.get(k) == v for k, v in link(repo, number).items()
    )


def _shared_job(journal, tid, pair, node):
    return any(
        key != tid and (other.get("node") == node or (other.get("repo"), other.get("n")) == pair)
        for key, other in journal.items()
    )


def _journal_result(result, journal, raw):
    """Keep independent marker and identity failures visible even on a busy job."""
    if journal is None or result["verdict"] not in {"parity_confirmed", "closure_lag", "remote_drift"}:
        return result
    tid = result["ticket_id"]
    repo, number, node = result["repository"], result["issue_number"], result["issue_node"]
    job = journal.get(tid)
    failed = {**result, "in_parity": False, "verdict": "journal_mismatch"}
    if job is None:
        return {**failed, "error_code": "missing_journal_entry"}
    if _shared_job(journal, tid, (repo, number), node):
        return {**failed, "verdict": "duplicate_binding", "error_code": "shared_journal_binding"}
    if (job.get("repo"), job.get("n"), job.get("node")) != (repo, number, node) or type(job.get("n")) is not int:
        return {**failed, "error_code": "journal_identity_mismatch"}
    if job.get("managed") is not True:
        return {**failed, "error_code": "unmanaged_journal_entry"}
    error = job.get("error")
    if isinstance(error, str) and error in TRANSIENT_ALERTS:
        due = job.get("due")
        return {
            **failed, "verdict": "read_unavailable", "transient": True, "error_code": error,
            "retry_at_unix": due if type(due) is int and 0 < due < 10**12 else None,
        }
    if error or job.get("pending") or job.get("phase") or job.get("attempts") or job.get("due"):
        return {**failed, "error_code": "unsettled_journal_entry"}
    if not result["in_parity"]:
        return result
    if job.get("local") != [result["local_status"], result["local_priority"]]:
        return {**failed, "error_code": "journal_local_drift"}
    if job.get("remote") != view(raw) or type(job["remote"]["number"]) is not int:
        return {**failed, "error_code": "journal_remote_drift"}
    return {**result, "journal_verified": True}


def observe_ticket(
    store: Store,
    config: Mapping[str, Any],
    provider: Any,
    ticket_id: str,
    *,
    journal: Mapping[str, dict] | None = None,
    index=None,
) -> dict[str, Any]:
    """Read-only verification of one workspace ticket against its bound GitHub issue."""
    if not isinstance(ticket_id, str) or not _TICKET_RE.fullmatch(ticket_id):
        return _result(ticket_id="", verdict="invalid_ticket", error_code="invalid_ticket_id")

    store_identity = SyncState(store.base_dir, "github", repository=config["fallback"]).store_identity
    if config.get("store") != store_identity or config.get("schema") != "planfile.workspace-github/v1":
        return _result(
            ticket_id=ticket_id,
            store_identity=store_identity,
            verdict="store_mismatch",
            error_code="workspace_store_identity_mismatch",
        )

    rows, bindings = index if index is not None else _collect_store_rows(store)
    if ticket_id in rows and rows[ticket_id] is None:
        return _result(ticket_id=ticket_id, verdict="duplicate_binding", error_code="duplicate_local_id")
    row = _locate_ticket_row(store, ticket_id, rows)
    if row is None:
        return _result(
            ticket_id=ticket_id,
            store_identity=store_identity,
            verdict="missing_ticket",
            error_code="ticket_not_found",
        )
    if row.get("id", ticket_id) != ticket_id:
        return _result(
            ticket_id=ticket_id,
            store_identity=store_identity,
            verdict="ticket_mismatch",
            error_code="local_id_mismatch",
        )
    local_status = str(row.get("status") or "")
    local_priority = str(row.get("priority") or "")
    if local_status not in ACTIVE | TERMINAL or local_priority not in {"critical", "high", "normal", "low"}:
        return _result(ticket_id=ticket_id, verdict="invalid_local_status", error_code="invalid_metadata")
    if excluded(row):
        return _result(
            ticket_id=ticket_id,
            store_identity=store_identity,
            local_status=local_status,
            local_priority=local_priority,
            verdict="excluded_local_only",
            error_code="workspace_local_only",
        )

    try:
        repo, number = route(row, config)
    except (Mismatch, TypeError, AttributeError, KeyError) as exc:
        code = str(exc) if isinstance(exc, Mismatch) else "invalid_route"
        return _result(
            ticket_id=ticket_id,
            store_identity=store_identity,
            local_status=local_status,
            local_priority=local_priority,
            verdict="invalid_route",
            error_code=code,
        )

    repo_pin = (config.get("repositories") or {}).get(repo) or {}
    repo_id = repo_pin.get("id")
    if (
        type(repo_id) is not int or repo_id <= 0 or type(repo_pin.get("private")) is not bool
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", repo)
    ):
        return _result(ticket_id=ticket_id, verdict="invalid_route", error_code="invalid_repository_pin")
    base = {
        "ticket_id": ticket_id,
        "store_identity": store_identity,
        "repository": repo,
        "repository_id": repo_id if isinstance(repo_id, int) else None,
        "issue_number": number,
        "local_status": local_status,
        "local_priority": local_priority,
        "expected_remote_state": _expected_remote_state(local_status),
    }
    if not number:
        return _result(**base, verdict="missing_mapping", error_code="issue_binding_absent")

    github = row["sync"]["github"]
    if not _canonical_link(github, repo, number):
        return _result(**base, verdict="invalid_route", error_code="incomplete_github_binding")

    bound_tickets = list(bindings.get((repo, number), []))
    if ticket_id not in bound_tickets:
        bound_tickets.append(ticket_id)
    if len(bound_tickets) > 1:
        return _result(
            **base,
            verdict="duplicate_binding",
            error_code="shared_issue_binding",
            duplicate_tickets=sorted(bound_tickets),
        )

    raw, failure = _read_remote_safe(provider, repo, number, base)
    if failure:
        return failure

    id_failure = _validate_remote_identity(
        raw,
        repo=repo,
        repo_id=base["repository_id"],
        number=number,
        ticket_id=ticket_id,
        store_identity=store_identity,
        base=base,
    )
    if id_failure is not None:
        if id_failure["verdict"] == "duplicate_marker" and _projection_echo(raw, base, journal):
            id_failure["drift_kind"] = "workspace_projection_echo"
        return id_failure

    marker = marker_for(repo, store_identity, ticket_id)
    result = _compare_remote_state(ticket_id=ticket_id, row=row, marker=marker, raw=raw, base=base)
    return _journal_result(result, journal, raw)


def _report(results):
    return {
        "schema": OBSERVATION_SCHEMA,
        "read_only": True,
        "mutates_state": False,
        "grants_authority": False,
        "counts": dict(Counter(item["verdict"] for item in results)),
        "observations": results,
    }


def _unavailable(code, ticket_id="", **extra):
    return _result(
        ticket_id=ticket_id if isinstance(ticket_id, str) and _TICKET_RE.fullmatch(ticket_id) else "",
        verdict="read_unavailable", error_code=code, transient=True, **extra,
    )


def observe_tickets(
    store: Store,
    config: Mapping[str, Any],
    provider: Any,
    ticket_ids: list[str],
    *,
    journal: Mapping[str, dict] | None = None,
) -> dict[str, Any]:
    if not 1 <= len(ticket_ids) <= 64:
        return _report([_result(ticket_id="", verdict="invalid_ticket", error_code="batch_size")])
    index = _collect_store_rows(store)
    results = []
    limited = None
    for tid in ticket_ids:
        if limited:
            result = _unavailable("rate_limited", tid, **limited)
        else:
            result = observe_ticket(store, config, provider, tid, journal=journal, index=index)
            if result["error_code"] == "rate_limited":
                limited = {key: result[key] for key in ("retry_after_seconds", "retry_at_unix")}
        results.append(result)
    return _report(results)


def _observe_workspace(root: Path, tickets: list[str], require_journal: bool):
    folder = root / ".planfile" / "sync"
    config_path = folder / "workspace.json"
    if config_path.resolve() != config_path or is_operational_store_enabled(root):
        # Store initialization in operational mode may create or recover files.
        return _report([_unavailable("unsupported_workspace")])
    config_bytes = config_path.read_bytes()
    config = json.loads(config_bytes)
    store = Store(root, operational=False)
    path = folder / "workspace.sqlite3"
    journal = Journal.observe(path) if require_journal or path.exists() or path.is_symlink() else None
    report = observe_tickets(store, config, _WorkspaceReader(config), tickets, journal=journal)
    if journal is not None and any(item["in_parity"] for item in report["observations"]):
        # Ignore unrelated activity. Never confirm a ticket whose evidence changed during I/O.
        current = Journal.observe(path)
        index = _collect_store_rows(store)
        for i, item in enumerate(report["observations"]):
            if not item["in_parity"]:
                continue
            tid = item["ticket_id"]
            pair = item["repository"], item["issue_number"]
            row = _locate_ticket_row(store, tid, index[0])
            if (
                current.get(tid) != journal.get(tid)
                or not row
                or excluded(row)
                or row.get("id", tid) != tid
                or binding(row) != pair
                or not _canonical_link(row.get("sync", {}).get("github"), *pair)
                or [row["status"], row["priority"]] != journal[tid]["local"]
                or any(k != tid for k in index[1].get(pair, []))
                or _shared_job(current, tid, pair, item["issue_node"])
            ):
                report["observations"][i] = _unavailable("local_evidence_changed", tid)
        report = _report(report["observations"])
    if config_path.read_bytes() != config_bytes:
        return _report([_unavailable("enrollment_changed")])
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Workspace root containing .planfile/sync/workspace.json")
    parser.add_argument("tickets", nargs="+", help="One to 64 PLF-NNN ticket IDs")
    parser.add_argument("--require-journal", action="store_true", help="Require a verified SQLite baseline for every ticket")
    args = parser.parse_args(argv)
    try:
        report = _observe_workspace(args.root.resolve(), args.tickets, args.require_journal)
    except Mismatch as exc:
        known = {"missing_journal", "journal_busy", "journal_unavailable", "duplicate_journal_ticket"}
        report = _report([_unavailable(str(exc) if str(exc) in known else "workspace_mismatch")])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, YAMLError):
        report = _report([_unavailable("invalid_workspace")])
    print(json.dumps(report, ensure_ascii=False, indent=2))
    verdicts = {item["verdict"] for item in report["observations"]}
    if verdicts == {"parity_confirmed"}:
        return 0
    if "read_unavailable" in verdicts:
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
