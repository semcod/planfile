"""Close ``open`` tickets whose completion was declared on the target branch.

A ticket README usually mentions Planfile IDs only as context, and one Planfile
ticket can need several pull requests. A mention is therefore never evidence of
completion. The author states it with an explicit line in
``project/ticket-NNN/README.md``::

    - **Completes**: PLF-036, PLF-037

The line counts only once it is present on the observed target branch.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from planfile.reconcile import (
    TargetRepoObservation,
    VerifiedMergeEvidence,
    _apply_merge_transition,
    _is_git_ancestor,
    _run_git,
    iter_sprint_tickets,
    observe_target_repository,
)

if TYPE_CHECKING:
    from planfile import Planfile

_GREP_PATTERN = r"^- \*\*Completes\*\*: "
_DECLARATION_RE = re.compile(
    r"^project/(?P<native>ticket-\d{3,})/README\.md:"
    r"(?P<line>- \*\*Completes\*\*: (?P<ids>[A-Z][A-Z0-9]{1,9}-\d+(?:, ?[A-Z][A-Z0-9]{1,9}-\d+)*))\s*$"
)


def _landed_evidence(
    obs: TargetRepoObservation, primary: Path, target_ref: str, native: str, line: str
) -> VerifiedMergeEvidence | None:
    for receipt in reversed(obs.merged_receipts):
        if receipt.ticket_id == native and _is_git_ancestor(obs, receipt.terminal_sha, target_ref):
            return VerifiedMergeEvidence(
                terminal_receipt_ref=receipt.receipt_ref,
                terminal_sha=receipt.terminal_sha,
                head_sha=receipt.head_sha or None,
                target_branch=receipt.target_branch or obs.target_branch,
                native_ticket_id=native,
            )
    code, raw = _run_git(
        primary, "log", "-n", "1", "--format=%H", f"-S{line}", target_ref, "--", f"project/{native}/README.md"
    )
    landed = raw.strip()
    if code != 0 or not landed:
        return None
    return VerifiedMergeEvidence(
        terminal_receipt_ref=f"receipt:git-landed:{native}:{landed}",
        terminal_sha=landed,
        head_sha=None,
        target_branch=obs.target_branch,
        native_ticket_id=native,
    )


def landed_completions(obs: TargetRepoObservation) -> dict[str, VerifiedMergeEvidence]:
    """Map Planfile IDs to evidence for declarations present on the target branch."""
    if not obs.observable or obs.primary_checkout is None or not obs.target_ref:
        return {}
    code, raw = _run_git(
        obs.primary_checkout, "grep", "-E", _GREP_PATTERN, obs.target_ref, "--", "project/ticket-*/README.md"
    )
    if code != 0:
        return {}
    found: dict[str, VerifiedMergeEvidence] = {}
    for row in raw.splitlines():
        match = _DECLARATION_RE.match(row.removeprefix(f"{obs.target_ref}:"))
        if match is None:
            continue
        evidence = _landed_evidence(
            obs, obs.primary_checkout, obs.target_ref, match["native"], match["line"]
        )
        if evidence is not None:
            found.update(dict.fromkeys(re.split(r", ?", match["ids"]), evidence))
    return found


def reconcile_declared_open(
    pf: Planfile,
    *,
    apply: bool = False,
    sprint: str = "active",
    now: datetime | None = None,
    actor: str = "planfile.reconcile",
) -> list[dict[str, Any]]:
    """Report, or with ``apply`` close, ``open`` tickets of this repository.

    Only the Planfile's own repository is read: an unqualified ID declared in
    another repository could name a different ticket.
    """
    current = now or datetime.now(timezone.utc)
    completions = landed_completions(observe_target_repository(pf.store.primary_project_dir, now=current))
    decisions: list[dict[str, Any]] = []
    for ticket in iter_sprint_tickets(pf, sprint=sprint):
        status = getattr(ticket.status, "value", ticket.status)
        evidence = completions.get(ticket.id)
        if status != "open" or evidence is None:
            continue
        applied, outcome = False, "dry_run"
        if apply:
            applied, outcome = _apply_merge_transition(
                pf, ticket, evidence, now_iso=current.isoformat().replace("+00:00", "Z"), actor=actor
            )
        decisions.append({
            "id": ticket.id,
            "sprint": ticket.sprint,
            "classification": "merged",
            "action": "close_declared",
            "previous_status": "open",
            "proposed_status": "done",
            "applied": applied,
            "outcome": outcome,
            "reason": "landed_completion_declaration",
            "repo_path": str(pf.store.primary_project_dir),
            "terminalReceiptRef": evidence.terminal_receipt_ref,
            "terminalSha": evidence.terminal_sha,
            "nativeTicketId": evidence.native_ticket_id,
        })
    return decisions
