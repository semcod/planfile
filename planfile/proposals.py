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

import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from planfile.contracts import TicketProposalV1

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
            name, dedupe_key=proposal.dedupe_key, **kwargs)
        receipts.append({"proposal_id": proposal.proposal_id,
                         "proposal_hash": proposal.proposal_hash,
                         "dedupe_key": proposal.dedupe_key,
                         "ticket_id": ticket.id, "created": created})
    return {"mode": "applied", **page, "selected": len(selected),
            "review_required": not ready,
            "created": sum(1 for receipt in receipts if receipt["created"]),
            "reused": sum(1 for receipt in receipts if not receipt["created"]),
            "receipts": receipts}
