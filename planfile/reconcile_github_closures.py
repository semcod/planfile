"""Multi-repository reconciliation of closed GitHub issues against verified merge evidence."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from planfile.contracts import GITHUB_ISSUE_CLOSURE_RECONCILE_SCHEMA
from planfile.core.claim_receipts import authoritative_store_identity
from planfile.core.models import Ticket
from planfile.reconcile import (
    _GIT_SHA_RE,
    TargetRepoObservation,
    VerifiedMergeEvidence,
    _apply_merge_transition,
    _deferred_slug_index,
    _is_git_ancestor,
    _run_git,
    _utc_now,
    find_live_ticket_binding,
    find_verified_merge_evidence,
    iter_sprint_tickets,
    resolve_ticket_target_repo,
)
from planfile.sync.publication_status import (
    extract_github_issue_binding,
    github_publication_status,
)
from planfile.utils.repository import normalize_repository

if TYPE_CHECKING:
    from planfile import Planfile

_POSITIVE_INT_RE = re.compile(r"^[1-9][0-9]{0,19}$")
_DEDUP_MARKER_RE = re.compile(r"<!--\s*planfile:deduplication-key=([^>]+?)\s*-->")
_TERMINAL_TICKET_STATUSES = frozenset({"done", "canceled", "failed"})


def _parse_pos_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if _POSITIVE_INT_RE.fullmatch(text):
            return int(text)
    return None


@dataclass(frozen=True)
class ClosedIssueObservation:
    """Observed closed GitHub issue input for verified-evidence reconciliation."""

    repository: str
    issue_number: int
    state: str = "closed"
    state_reason: str | None = None
    closed_at: str | None = None
    body: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    closing_pr_number: int | None = None
    closing_merge_sha: str | None = None

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> ClosedIssueObservation | None:
        if not isinstance(raw, Mapping):
            return None
        state = str(raw.get("state") or "closed").strip().lower()
        if state != "closed":
            return None
        raw_url = raw.get("url") or raw.get("html_url")
        url_repo: str | None = None
        url_num: int | None = None
        if isinstance(raw_url, str) and raw_url.strip():
            try:
                parts = urlsplit(raw_url.strip())
            except ValueError:
                return None
            if parts.scheme != "https" or (parts.hostname or "").lower() != "github.com":
                return None
            segments = [seg for seg in parts.path.split("/") if seg]
            if len(segments) != 4 or segments[2].lower() != "issues":
                return None
            url_repo = normalize_repository(f"{segments[0]}/{segments[1]}")
            url_num = _parse_pos_int(segments[3])
            if url_repo is None or url_num is None:
                return None

        raw_repo = raw.get("repository") or raw.get("repo") or url_repo
        if not isinstance(raw_repo, str) or not raw_repo.strip():
            return None
        try:
            norm_repo = normalize_repository(raw_repo)
        except ValueError:
            return None
        if not norm_repo or (url_repo is not None and url_repo != norm_repo):
            return None

        issue_num = (
            _parse_pos_int(raw.get("issue_number"))
            or _parse_pos_int(raw.get("number"))
            or _parse_pos_int(raw.get("id"))
            or url_num
        )
        if issue_num is None or (url_num is not None and url_num != issue_num):
            return None

        meta_raw = raw.get("metadata")
        meta: dict[str, Any] = dict(meta_raw) if isinstance(meta_raw, Mapping) else {}
        reason_raw = raw.get("state_reason") or meta.get("state_reason")
        state_reason = str(reason_raw).strip().lower() if isinstance(reason_raw, str) and reason_raw.strip() else None
        closed_at_raw = raw.get("closed_at")
        closed_at = str(closed_at_raw).strip() if isinstance(closed_at_raw, str) and closed_at_raw.strip() else None
        closing_pr = _parse_pos_int(raw.get("closing_pr_number") or raw.get("pull_request"))
        merge_sha_raw = str(raw.get("closing_merge_sha") or raw.get("merge_commit_sha") or "").strip()
        merge_sha = merge_sha_raw if _GIT_SHA_RE.fullmatch(merge_sha_raw) else None
        return cls(
            repository=norm_repo,
            issue_number=issue_num,
            state="closed",
            state_reason=state_reason,
            closed_at=closed_at,
            body=str(raw.get("body") or raw.get("description") or ""),
            metadata=meta,
            closing_pr_number=closing_pr,
            closing_merge_sha=merge_sha,
        )


def _extract_issue_dedup_origin(
    obs: ClosedIssueObservation,
) -> tuple[str | None, str | None, str | None]:
    raw_keys: list[str] = []
    marker_match = _DEDUP_MARKER_RE.search(obs.body or "")
    if marker_match:
        raw_keys.append(marker_match.group(1).strip())
    for key_name in ("planfile_id", "deduplication_key", "dedupe_key"):
        val = obs.metadata.get(key_name)
        if isinstance(val, str) and val.strip():
            raw_keys.append(val.strip())

    for raw_key in raw_keys:
        parts = raw_key.split(":", 2)
        if len(parts) == 3:
            try:
                norm_repo = normalize_repository(parts[0])
            except ValueError:
                continue
            store_id = parts[1].strip() or None
            ticket_id = parts[2].strip() or None
            return norm_repo, store_id, ticket_id
        if len(parts) == 2:
            try:
                norm_repo = normalize_repository(parts[0])
            except ValueError:
                continue
            ticket_id = parts[1].strip() or None
            return norm_repo, None, ticket_id
    return None, None, None


def _commit_references_issue_or_ticket(
    primary_checkout: Path,
    commit_sha: str,
    issue_number: int,
    ticket_id: str,
) -> bool:
    rc, body = _run_git(primary_checkout, "show", "-s", "--format=%B", commit_sha)
    if rc != 0 or not body:
        return False
    issue_re = re.compile(rf"(?:^|[^0-9A-Za-z])#{issue_number}(?![0-9])")
    ticket_re = re.compile(
        rf"(?:^|[^0-9A-Za-z_-]){re.escape(ticket_id)}(?![0-9A-Za-z_-])",
        re.IGNORECASE,
    )
    return bool(issue_re.search(body) or ticket_re.search(body))


def _find_verified_issue_closure_evidence(
    ticket: Ticket,
    bound_repo: str,
    bound_issue: int,
    closed_obs: ClosedIssueObservation,
    obs: TargetRepoObservation,
) -> VerifiedMergeEvidence | None:
    if not obs.observable or not obs.target_ref or obs.primary_checkout is None:
        return None
    direct = find_verified_merge_evidence(ticket, obs)
    if direct is not None:
        return direct

    if closed_obs.closing_pr_number is not None:
        for receipt in reversed(obs.merged_receipts):
            if receipt.pull_request != closed_obs.closing_pr_number:
                continue
            if receipt.ticket_id in obs.unmerged_ticket_nums:
                continue
            if (
                receipt.planfile_ticket_id is not None
                and receipt.planfile_ticket_id.upper() != ticket.id.upper()
            ):
                continue
            if _is_git_ancestor(obs, receipt.terminal_sha, obs.target_ref):
                return VerifiedMergeEvidence(
                    terminal_receipt_ref=receipt.receipt_ref,
                    terminal_sha=receipt.terminal_sha,
                    head_sha=receipt.head_sha or None,
                    target_branch=receipt.target_branch or obs.target_branch,
                    native_ticket_id=(
                        receipt.ticket_id if receipt.ticket_id.startswith("ticket-") else None
                    ),
                )

    sha = closed_obs.closing_merge_sha
    if sha and _is_git_ancestor(obs, sha, obs.target_ref):
        for receipt in reversed(obs.merged_receipts):
            if receipt.terminal_sha.lower() != sha.lower():
                continue
            if receipt.ticket_id in obs.unmerged_ticket_nums:
                continue
            if (
                receipt.planfile_ticket_id is not None
                and receipt.planfile_ticket_id.upper() != ticket.id.upper()
            ):
                continue
            return VerifiedMergeEvidence(
                terminal_receipt_ref=receipt.receipt_ref,
                terminal_sha=receipt.terminal_sha,
                head_sha=receipt.head_sha or None,
                target_branch=receipt.target_branch or obs.target_branch,
                native_ticket_id=(
                    receipt.ticket_id if receipt.ticket_id.startswith("ticket-") else None
                ),
            )
        if _commit_references_issue_or_ticket(
            obs.primary_checkout, sha, bound_issue, ticket.id
        ):
            return VerifiedMergeEvidence(
                terminal_receipt_ref=f"receipt:github-issue-merge:{bound_repo}#{bound_issue}:{sha}",
                terminal_sha=sha,
                head_sha=None,
                target_branch=obs.target_branch,
                native_ticket_id=None,
            )

    return None


def _preserve_decision(
    base: Mapping[str, Any],
    *,
    classification: str,
    reason: str,
    proposed_status: str,
    outcome: str = "preserved",
    repo_path: str | None = None,
) -> dict[str, Any]:
    row = {
        **base,
        "classification": classification,
        "action": "preserve_status",
        "proposed_status": proposed_status,
        "applied": False,
        "outcome": outcome,
        "reason": reason,
    }
    if repo_path is not None:
        row["repo_path"] = repo_path
    return row


def reconcile_github_issue_closures(
    pf_or_path: Planfile | str | Path = ".",
    closed_issues: Iterable[ClosedIssueObservation | Mapping[str, Any]] = (),
    *,
    apply: bool = False,
    sprint: str = "active",
    workspace_root: str | Path | None = None,
    now: datetime | None = None,
    actor: str = "planfile.reconcile.github_closure",
    observations: MutableMapping[Path, TargetRepoObservation] | None = None,
) -> dict[str, Any]:
    """Reconcile central/project tickets bound to closed GitHub issues only after merge proof."""
    from planfile import Planfile as PlanfileCls

    pf = (
        pf_or_path
        if isinstance(pf_or_path, PlanfileCls)
        else PlanfileCls(str(pf_or_path))
    )
    current_time = _utc_now(now)
    now_iso = current_time.isoformat().replace("+00:00", "Z")
    default_repo = pf.store.primary_project_dir
    ws_root = Path(workspace_root) if workspace_root is not None else None
    obs_cache: MutableMapping[Path, TargetRepoObservation] = (
        observations if observations is not None else {}
    )
    slug_index = _deferred_slug_index(ws_root, obs_cache, current_time)
    store_identity = authoritative_store_identity(pf.store)

    issue_index: dict[tuple[str, int], ClosedIssueObservation] = {}
    for raw in closed_issues:
        parsed = raw if isinstance(raw, ClosedIssueObservation) else ClosedIssueObservation.from_mapping(raw)
        if parsed is not None:
            issue_index[(parsed.repository, parsed.issue_number)] = parsed

    counts = {
        "scanned_bound_tickets": 0,
        "verified_to_done": 0,
        "already_terminal": 0,
        "unverified_preserved": 0,
        "store_collisions_preserved": 0,
        "binding_mismatches_preserved": 0,
        "active_retained": 0,
        "unobserved_preserved": 0,
        "applied": 0,
        "cas_conflicts": 0,
    }
    decisions: list[dict[str, Any]] = []

    for ticket in iter_sprint_tickets(pf, sprint=sprint):
        bound_repo, bound_issue = extract_github_issue_binding(ticket)
        if bound_repo is None or bound_issue is None:
            continue
        closed_obs = issue_index.get((bound_repo, bound_issue))
        if closed_obs is None:
            continue

        counts["scanned_bound_tickets"] += 1
        current_status = getattr(ticket.status, "value", ticket.status)
        pub_status = github_publication_status(pf.store, ticket)
        base_entry: dict[str, Any] = {
            "id": ticket.id,
            "sprint": ticket.sprint,
            "store_identity": store_identity,
            "repository": bound_repo,
            "issue_number": bound_issue,
            "revision": pub_status["revision"],
            "sync_direction": pub_status["sync_direction"],
            "publication_status": pub_status["state"],
            "previous_status": current_status,
            "grants_independent_approval": False,
        }

        if current_status in _TERMINAL_TICKET_STATUSES:
            counts["already_terminal"] += 1
            decisions.append(
                {
                    **base_entry,
                    "classification": "already_terminal",
                    "action": "skip_already_terminal",
                    "proposed_status": current_status,
                    "applied": False,
                    "outcome": "idempotent_noop",
                    "reason": f"ticket_already_{current_status}",
                }
            )
            continue

        marker_repo, marker_store, marker_ticket = _extract_issue_dedup_origin(closed_obs)
        if marker_repo is not None and marker_repo != bound_repo:
            counts["binding_mismatches_preserved"] += 1
            decisions.append(
                _preserve_decision(
                    base_entry,
                    classification="binding_mismatch",
                    reason="issue_repository_marker_mismatch",
                    proposed_status=current_status,
                    outcome="rejected_mismatch",
                )
            )
            continue
        if marker_store is not None and marker_store != store_identity:
            counts["store_collisions_preserved"] += 1
            decisions.append(
                _preserve_decision(
                    base_entry,
                    classification="store_collision",
                    reason=f"store_identity_mismatch:{marker_store}!={store_identity}",
                    proposed_status=current_status,
                    outcome="rejected_store_collision",
                )
            )
            continue
        if marker_ticket is not None and marker_ticket.upper() != ticket.id.upper():
            counts["binding_mismatches_preserved"] += 1
            decisions.append(
                _preserve_decision(
                    base_entry,
                    classification="binding_mismatch",
                    reason=f"ticket_id_marker_mismatch:{marker_ticket}!={ticket.id}",
                    proposed_status=current_status,
                    outcome="rejected_mismatch",
                )
            )
            continue

        obs, unobserved_reason = resolve_ticket_target_repo(
            ticket,
            default_repo_dir=default_repo,
            workspace_root=ws_root,
            now=current_time,
            observations=obs_cache,
            slug_index=slug_index,
        )
        if obs is None or unobserved_reason is not None:
            counts["unobserved_preserved"] += 1
            decisions.append(
                _preserve_decision(
                    base_entry,
                    classification="unobserved",
                    reason=unobserved_reason or "target_repository_unobserved",
                    proposed_status=current_status,
                    outcome="preserved_unobserved",
                    repo_path=str(obs.repo_dir) if obs is not None else None,
                )
            )
            continue
        if obs.repository_slug is not None and obs.repository_slug != bound_repo:
            counts["binding_mismatches_preserved"] += 1
            decisions.append(
                _preserve_decision(
                    base_entry,
                    classification="binding_mismatch",
                    reason=f"target_repository_slug_mismatch:{obs.repository_slug}!={bound_repo}",
                    proposed_status=current_status,
                    outcome="rejected_mismatch",
                    repo_path=str(obs.repo_dir),
                )
            )
            continue
        if obs.receipt_registry_corrupt:
            counts["unobserved_preserved"] += 1
            decisions.append(
                _preserve_decision(
                    base_entry,
                    classification="unobserved",
                    reason="terminal_receipt_registry_corrupt",
                    proposed_status=current_status,
                    outcome="preserved_unobserved",
                    repo_path=str(obs.repo_dir),
                )
            )
            continue

        live_status = find_live_ticket_binding(ticket, obs, now=current_time)
        if live_status.ambiguous_error is not None:
            counts["unobserved_preserved"] += 1
            decisions.append(
                _preserve_decision(
                    base_entry,
                    classification="unobserved",
                    reason=live_status.ambiguous_error,
                    proposed_status=current_status,
                    outcome="preserved_unobserved",
                    repo_path=str(obs.repo_dir),
                )
            )
            continue
        if live_status.is_live:
            counts["active_retained"] += 1
            decisions.append(
                {
                    **_preserve_decision(
                        base_entry,
                        classification="active",
                        reason=live_status.reason,
                        proposed_status=current_status,
                        outcome="retained_active",
                        repo_path=str(obs.repo_dir),
                    ),
                    "leaseId": live_status.lease_id,
                    "worktreeId": live_status.worktree_id,
                }
            )
            continue

        evidence = _find_verified_issue_closure_evidence(
            ticket, bound_repo, bound_issue, closed_obs, obs
        )
        if evidence is None:
            counts["unverified_preserved"] += 1
            decisions.append(
                _preserve_decision(
                    base_entry,
                    classification="unverified_issue_closure",
                    reason="issue_closed_without_verified_merge_evidence",
                    proposed_status=current_status,
                    outcome="rejected_unverified",
                    repo_path=str(obs.repo_dir),
                )
            )
            continue

        counts["verified_to_done"] += 1
        applied = False
        outcome = "dry_run"
        if apply:
            applied, outcome = _apply_merge_transition(
                pf,
                ticket,
                evidence,
                now_iso=now_iso,
                actor=actor,
                extra_receipt={
                    "storeIdentity": store_identity,
                    "repository": bound_repo,
                    "issueNumber": bound_issue,
                    "revision": pub_status["revision"],
                    "syncDirection": pub_status["sync_direction"],
                    "grantsIndependentApproval": False,
                },
            )
            if applied:
                counts["applied"] += 1
            elif outcome == "cas_conflict":
                counts["cas_conflicts"] += 1
        decisions.append(
            {
                **base_entry,
                "classification": "verified_issue_closure",
                "action": "close_verified_issue",
                "proposed_status": "done",
                "applied": applied,
                "outcome": outcome,
                "reason": "verified_github_issue_closure_merge_evidence",
                "repo_path": str(obs.repo_dir),
                "terminalReceiptRef": evidence.terminal_receipt_ref,
                "terminalSha": evidence.terminal_sha,
                "nativeTicketId": evidence.native_ticket_id,
            }
        )

    return {
        "schema": GITHUB_ISSUE_CLOSURE_RECONCILE_SCHEMA,
        "generated_at": now_iso,
        "mode": "apply" if apply else "dry_run",
        "project_dir": str(default_repo),
        "store_identity": store_identity,
        "sprint": sprint,
        "counts": counts,
        "decisions": decisions,
    }


__all__ = [
    "GITHUB_ISSUE_CLOSURE_RECONCILE_SCHEMA",
    "ClosedIssueObservation",
    "reconcile_github_issue_closures",
]
