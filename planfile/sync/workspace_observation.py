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

from planfile.core.store import Store
from planfile.sync.publication_status import extract_github_issue_binding as binding
from planfile.sync.state import SyncState
from planfile.sync.workspace import ACTIVE, TERMINAL, excluded, link, projection, route
from planfile.sync.workspace_github import GitHub, Mismatch, view

OBSERVATION_SCHEMA = "planfile.workspace-observation/v1"
_TICKET_RE = re.compile(r"^PLF-[0-9]+$")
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
        "duplicate_tickets": list(duplicate_tickets or []),
    }


def _collect_store_rows(store: Store) -> tuple[dict[str, dict[str, Any]], dict[tuple[str, int], list[str]]]:
    rows: dict[str, dict[str, Any]] = {}
    bindings: dict[tuple[str, int], list[str]] = {}
    for sprint in ("current", "backlog"):
        sprint_data = store.load_sprint(sprint) or {}
        for tid, row in (sprint_data.get("tickets") or {}).items():
            if tid not in rows:
                rows[tid] = row
                repo, num = binding(row)
                if repo and num:
                    bindings.setdefault((repo, num), []).append(tid)
    return rows, bindings


def _locate_ticket_row(store: Store, ticket_id: str, rows: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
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

    raw_repo_id = raw.get("repository_id")
    if raw_repo_id is not None and repo_id is not None and raw_repo_id != repo_id:
        return _result(**base, verdict="repository_mismatch", error_code="repository_id_mismatch")

    expected_url = link(repo, number)["url"]
    if html_url and html_url != expected_url:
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
        if self.provider is None:
            self.provider = GitHub(self.config)
        if repo not in self.provider.valid:
            # The provider validates account, ID, visibility and access during
            # snapshot. Leave the exact issue read to its guarded REST endpoint.
            self.provider.snapshot({repo: []})
            if repo not in self.provider.valid:
                raise RuntimeError("repository not verified")
        return self.provider.read(repo, number)


def _read_remote_safe(
    provider: Any,
    repo: str,
    number: int,
) -> tuple[dict[str, Any] | None, str | None, bool]:
    try:
        raw = provider.read(repo, number)
    except Mismatch as exc:
        code = str(exc) or "provider_mismatch"
        return None, code, False
    except _TRANSIENT_ERRORS as exc:
        return None, type(exc).__name__, True
    if not isinstance(raw, Mapping):
        return None, "invalid_remote_payload", False
    return dict(raw), None, False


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


def observe_ticket(
    store: Store,
    config: Mapping[str, Any],
    provider: Any,
    ticket_id: str,
) -> dict[str, Any]:
    """Read-only verification of one workspace ticket against its bound GitHub issue."""
    if not isinstance(ticket_id, str) or not _TICKET_RE.fullmatch(ticket_id):
        return _result(ticket_id=str(ticket_id), verdict="invalid_ticket", error_code="invalid_ticket_id")

    store_identity = SyncState(store.base_dir, "github", repository=config["fallback"]).store_identity
    if config.get("store") != store_identity or config.get("schema") != "planfile.workspace-github/v1":
        return _result(
            ticket_id=ticket_id,
            store_identity=store_identity,
            verdict="store_mismatch",
            error_code="workspace_store_identity_mismatch",
        )

    rows, bindings = _collect_store_rows(store)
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

    raw, read_err, is_transient = _read_remote_safe(provider, repo, number)
    if read_err is not None or raw is None:
        return _result(
            **base,
            verdict="read_unavailable" if is_transient else "remote_mismatch",
            transient=is_transient,
            error_code=read_err,
        )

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
        return id_failure

    marker = marker_for(repo, store_identity, ticket_id)
    if base["expected_remote_state"] is None:
        return _result(**base, verdict="invalid_local_status", error_code="unsupported_local_status")

    return _compare_remote_state(ticket_id=ticket_id, row=row, marker=marker, raw=raw, base=base)


def observe_tickets(
    store: Store,
    config: Mapping[str, Any],
    provider: Any,
    ticket_ids: list[str],
) -> dict[str, Any]:
    results = [observe_ticket(store, config, provider, tid) for tid in ticket_ids]
    counts = Counter(item["verdict"] for item in results)
    return {
        "schema": OBSERVATION_SCHEMA,
        "read_only": True,
        "mutates_state": False,
        "grants_authority": False,
        "counts": dict(counts),
        "observations": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Workspace root containing .planfile/sync/workspace.json")
    parser.add_argument("tickets", nargs="+", help="One or more PLF-NNN ticket IDs")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    config_path = root / ".planfile" / "sync" / "workspace.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    store = Store(root)
    provider = _WorkspaceReader(config)
    report = observe_tickets(store, config, provider, args.tickets)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    verdicts = {item["verdict"] for item in report["observations"]}
    if verdicts == {"parity_confirmed"}:
        return 0
    if "read_unavailable" in verdicts:
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
