"""Idempotent intake of analyzer proposals.

A producer (Testwins, code2llm, …) ships a bundle of ``planfile.ticket-proposal.v1``
entries. Admitting the same bundle twice must create one ticket per ``dedupe_key``,
even though ``artifact_digest`` changes on every run: the digest names one
observation, the dedupe key names one defect.

A proposal never grants, schedules or executes work. Intake adds the review label
unless the operator explicitly marks the bundle ready, and the whole bundle is
validated before the first mutation, so a malformed entry cannot leave a partial
result behind.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any, NamedTuple

from planfile.contracts import TicketProposalV1
from planfile.core.models import Ticket

REVIEW_LABEL = "needs-human"
MAX_BUNDLE = 500
MAX_BYTES = 10 * 1024 * 1024


def load_bundle(source: str | Path | Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Read a proposal bundle from a JSON file or an already-parsed sequence."""
    if isinstance(source, (str, Path)):
        path = Path(source)
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("proposal bundle exceeds the size limit")
        payload = json.loads(path.read_text("utf-8"))
    else:
        payload = list(source)
    if not isinstance(payload, list) or not payload:
        raise ValueError("proposal bundle must be a non-empty list")
    if len(payload) > MAX_BUNDLE:
        raise ValueError(f"proposal bundle exceeds {MAX_BUNDLE} entries")
    return [dict(item) for item in payload]


def validate_bundle(bundle: Sequence[Mapping[str, Any]]) -> list[TicketProposalV1]:
    """Validate every entry before any mutation; a bad entry fails the whole bundle."""
    validated = []
    for index, entry in enumerate(bundle):
        try:
            validated.append(TicketProposalV1.model_validate(entry))
        except Exception as error:  # pydantic validation error, re-raised as ValueError
            raise ValueError(f"proposal[{index}] is invalid: {error}") from error
    return validated


def _labels(proposal: TicketProposalV1, ready: bool) -> list[str]:
    labels = list(proposal.labels)
    if not ready and REVIEW_LABEL not in labels:
        labels.append(REVIEW_LABEL)
    return sorted(set(labels))


def admit(
    planfile: Any,
    source: str | Path | Iterable[Mapping[str, Any]],
    *,
    require_labels: Sequence[str] = (),
    ready: bool = False,
    limit: int = 25,
    offset: int = 0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Admit a proposal bundle idempotently; returns per-proposal receipts."""
    if not 1 <= limit <= MAX_BUNDLE:
        raise ValueError(f"limit must be in 1..{MAX_BUNDLE}")
    if type(offset) is not int or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    proposals = validate_bundle(load_bundle(source))
    required = tuple(label for label in require_labels if label)
    eligible = [proposal for proposal in proposals
                if all(label in proposal.labels for label in required)]
    eligible.sort(key=lambda proposal: proposal.proposal_id)
    selected = eligible[offset:offset + limit]
    next_offset = offset + len(selected)
    page = {"eligible_total": len(eligible), "offset": offset,
            "next_offset": next_offset if next_offset < len(eligible) else None}
    if dry_run:
        return {"mode": "dry-run", **page, "selected": len(selected),
                "proposal_ids": [proposal.proposal_id for proposal in selected],
                "receipts": []}
    receipts = []
    for proposal in selected:
        kwargs = proposal.to_ticket_kwargs()
        name = kwargs.pop("name")
        kwargs["labels"] = _labels(proposal, ready)
        ticket, created = planfile.create_ticket_deduplicated(
            name, dedupe_key=proposal.dedupe_key, reject_ambiguous=True, **kwargs)
        receipts.append({"proposal_id": proposal.proposal_id,
                         "proposal_hash": proposal.proposal_hash,
                         "dedupe_key": proposal.dedupe_key,
                         "ticket_id": ticket.id, "created": created})
    return {"mode": "applied", **page, "selected": len(selected),
            "review_required": not ready,
            "created": sum(1 for receipt in receipts if receipt["created"]),
            "reused": sum(1 for receipt in receipts if not receipt["created"]),
            "receipts": receipts}


class ArtifactRebind(NamedTuple):
    """Exact subject supplied to the caller's independent owner authorization."""

    store_identity: str
    repository: str
    ticket_id: str
    expected_updated_at: str
    actor: str
    proposal_id: str
    previous_hash: str
    proposed_hash: str
    previous_digest: str
    proposed_digest: str


def _validated_proposal(value: TicketProposalV1) -> TicketProposalV1:
    # model_copy(update=...) can bypass validation, even on a frozen model.
    if type(value) is not TicketProposalV1:
        raise ValueError("validated_proposal_required")
    return TicketProposalV1.model_validate(value.model_dump(mode="json", by_alias=True))


def _check_ticket_owner(raw: Mapping, repository: str) -> None:
    from planfile.utils.repository import normalize_repository

    # Claim lookup uses the first declared repository. A correction must agree
    # with every declaration even if that first match identifies the owner.
    inputs = raw.get("inputs") or {}
    body = inputs.get("api_body")
    source = body.get("source") if isinstance(body, Mapping) else None
    for entry in (inputs, source, *(raw.get("sync") or {}).values()):
        if isinstance(entry, Mapping) and "repository" in entry:
            owner = entry["repository"]
            if not isinstance(owner, str) or normalize_repository(owner) != repository:
                raise ValueError("proposal_owner_mismatch")


def _bound_ticket(store, request: ArtifactRebind, previous: TicketProposalV1, reason: str):
    from planfile.core.claim_receipts import authoritative_repository, authoritative_store_identity
    from planfile.core.ticket_radar import _human_description

    if (authoritative_store_identity(store) != request.store_identity
            or authoritative_repository(store) != request.repository):
        raise ValueError("proposal_owner_mismatch")

    label = f"dedupe:{previous.dedupe_key}"
    # Include completed tickets and conflicting partial identities. Intake's
    # live-key deduplication deliberately omits historical records.
    raw = None
    for row in store.ticket_records("all"):
        context = (row.get("source") or {}).get("context") or {}
        if (row.get("id") == request.ticket_id or label in (row.get("labels") or [])
                or context.get("proposal_id") == previous.proposal_id
                or context.get("finding_id") == previous.source.finding_id):
            if raw is not None or row.get("id") != request.ticket_id:
                raise ValueError("proposal_binding_not_unique")
            raw = row
    located = store._locate_ticket_source(request.ticket_id)
    if raw is None or located is None or located[1] != raw:
        raise ValueError("proposal_binding_not_unique")

    ticket = store._validate_ticket_data(raw)
    _check_ticket_owner(raw, request.repository)
    if (authoritative_repository(store, raw) != request.repository
            or [item for item in ticket.labels if item.startswith("dedupe:")] != [label]
            or not set(previous.labels).issubset(ticket.labels)
            or ticket.name != previous.name or ticket.priority != previous.priority
            or _human_description(ticket.description) != previous.description
            or tuple(ticket.files) != previous.files
            or tuple(ticket.acceptance_criteria) != previous.acceptance_criteria
            or ticket.source is None or ticket.source.tool != previous.source.tool
            or ticket.source.version != previous.source.tool_version):
        raise ValueError("proposal_ticket_mismatch")
    expected = previous.to_ticket_kwargs()["source"].context
    if ticket.source.context == expected:
        store._guard_expected_updated_at(ticket, request.expected_updated_at)
        return ticket, raw
    expected.update(artifact_digest=request.proposed_digest, proposal_hash=request.proposed_hash)
    if (ticket.source.context == expected
            and any(event.get("reason") == reason and event.get("actor") == request.actor
                    and event.get("changes") == ["source"] for event in ticket.history)):
        return ticket, None
    raise ValueError("proposal_source_mismatch")


def rebind_artifact(
    planfile: Any, ticket_id: str, *, previous: TicketProposalV1, proposed: TicketProposalV1,
    repository: str, expected_store_identity: str, expected_updated_at: str, actor: str,
    authorize: Callable[[ArtifactRebind], bool],
) -> tuple[Ticket, bool]:
    """Bind the same reviewed proposal to a new artifact, returning (ticket, changed).

    The trusted caller supplies the owner verifier for this operation. It must
    authenticate the actor and check a current decision for the entire subject.
    No proposal, actor string or metadata flag authorizes a write. An identical
    recorded replay returns False without spending another owner decision.
    """
    previous, proposed = _validated_proposal(previous), _validated_proposal(proposed)
    before, after = previous.source.artifact_digest, proposed.source.artifact_digest
    if (not before or not after or before.split(":")[-1].lower() == after.split(":")[-1].lower()
            or previous.source.model_copy(update={"artifact_digest": after}) != proposed.source
            or previous.model_copy(update={"source": proposed.source}) != proposed):
        raise ValueError("only_artifact_digest_may_change")
    if (not all(type(v) is str and v.strip() == v and v for v in
                (ticket_id, repository, expected_store_identity, expected_updated_at, actor))
            or planfile.store._updated_at_instant(expected_updated_at) is None):
        raise ValueError("explicit_proposal_binding_required")
    if previous.source.tool == "scope-project-projection" and (
        previous.proposal_id.rpartition("/")[0] != repository
        or previous.proposal_id.rpartition("/")[2] in {"", ".", ".."}
        or previous.source.finding_id != previous.proposal_id
        or previous.dedupe_key != "scope:" + previous.proposal_id
    ):
        raise ValueError("proposal_scope_mismatch")
    request = ArtifactRebind(expected_store_identity, repository, ticket_id, expected_updated_at,
                             actor, previous.proposal_id, previous.proposal_hash,
                             proposed.proposal_hash, before, after)
    fingerprint = hashlib.sha256(json.dumps(request, separators=(",", ":")).encode()).hexdigest()
    reason = f"Rebind proposal artifact {before} to {after} ({fingerprint})"
    store = planfile.store
    with store.mutation_lock():
        ticket, raw = _bound_ticket(store, request, previous, reason)
        if raw is None:
            return ticket, False
        snapshot = deepcopy(raw)

    # External verification never runs under the store writer lock.
    if not callable(authorize) or authorize(request) is not True:
        raise PermissionError("proposal_owner_authorization_required")
    with store.mutation_lock():
        if planfile.store is not store:
            raise ValueError("proposal_store_changed")
        ticket, raw = _bound_ticket(store, request, previous, reason)
        if raw is None:
            return ticket, False
        source = deepcopy(snapshot["source"])
        source["context"].update(artifact_digest=after, proposal_hash=proposed.proposal_hash)
        updated = store._update_ticket_unlocked(
            ticket_id, expected_updated_at=expected_updated_at, expected_snapshot=snapshot,
            reason=reason, actor=actor, source=source, _proposal_rebind=True,
        )
        if updated is None:
            raise ValueError("proposal_ticket_missing")
        return updated, True
