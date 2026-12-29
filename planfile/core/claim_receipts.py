"""Authoritative Planfile store identity and durable idempotent claim evidence."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from filelock import FileLock

from planfile.autonomous_intake import ensure_autonomous_admission
from planfile.core.fastio import _atomic_write_text
from planfile.core.models import Ticket, TicketExecution
from planfile.sync.state import _canonical_identity_path, _discover_repository
from planfile.utils.repository import normalize_repository

CLAIM_RECEIPT_SCHEMA = "planfile.claim-receipt/v1"
CLAIM_LEDGER_SCHEMA = "planfile.claim-ledger/v1"

OUTCOME_PLANNED = "planned"
OUTCOME_CLAIMED = "claimed"
OUTCOME_TERMINAL_NO_READBACK = "terminal_without_read_back"
OUTCOME_VERIFIED_TERMINAL = "verified_terminal"

_TERMINAL_STATUSES = frozenset({"done", "failed", "canceled"})


class ClaimConflictError(ValueError):
    """Raised when a claim conflicts with an active lease, idempotency binding, revision, or terminal state."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _store_root(store) -> Path:
    for attr in ("planfile_dir", "base_dir"):
        val = getattr(store, attr, None)
        if val is not None:
            return Path(val)
    project_dir = getattr(store, "project_dir", None)
    if project_dir is not None:
        return Path(project_dir) / ".planfile"
    return Path(".")


def _format_ts(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        return value.isoformat()
    text = str(value).strip()
    if text.endswith("+00:00"):
        return text[:-6] + "Z"
    return text or None


def authoritative_store_identity(store) -> str:
    """Return the stable 16-hex store identity without exposing raw storage paths."""
    canonical = _canonical_identity_path(_store_root(store))
    return hashlib.sha256(str(canonical).encode("utf-8")).hexdigest()[:16]


def _extract_ticket_repository(ticket: Any) -> str | None:
    candidates: list[Any] = []
    if isinstance(ticket, Mapping):
        inputs = ticket.get("inputs")
        sync_meta = ticket.get("sync")
    else:
        inputs = getattr(ticket, "inputs", None)
        sync_meta = getattr(ticket, "sync", None)
    if isinstance(inputs, Mapping):
        api_body = inputs.get("api_body")
        if isinstance(api_body, Mapping):
            source = api_body.get("source")
            if isinstance(source, Mapping):
                candidates.append(source.get("repository"))
        candidates.append(inputs.get("repository"))
    elif inputs is not None:
        api_body = getattr(inputs, "api_body", None)
        if isinstance(api_body, Mapping):
            source = api_body.get("source")
            if isinstance(source, Mapping):
                candidates.append(source.get("repository"))
    if isinstance(sync_meta, Mapping):
        for entry in sync_meta.values():
            if isinstance(entry, Mapping):
                candidates.append(entry.get("repository"))
    for raw in candidates:
        if isinstance(raw, str) and raw.strip():
            try:
                return normalize_repository(raw)
            except ValueError:
                continue
    return None


def authoritative_repository(store, ticket: Any = None) -> str | None:
    """Resolve the canonical owner/repo binding from the ticket or local store config."""
    ticket_repo = _extract_ticket_repository(ticket)
    if ticket_repo is not None:
        return ticket_repo
    try:
        return _discover_repository(_store_root(store), "github")
    except Exception:
        return None


def ticket_revision(ticket: Any) -> str | None:
    """Return the exact optimistic-CAS revision token for a ticket."""
    if ticket is None:
        return None
    updated_at = ticket.get("updated_at") if isinstance(ticket, Mapping) else getattr(ticket, "updated_at", None)
    return _format_ts(updated_at)


def _status_text(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "value"):
        return str(value.value).strip().lower()
    return str(value).strip().lower()


def classify_ticket_outcome(
    ticket: Any,
    *,
    read_back_verified: bool | None = None,
    ledger_receipt: Mapping[str, Any] | None = None,
) -> str:
    """Distinguish planned, claimed, terminal_without_read_back, and verified_terminal."""
    if ticket is None:
        return OUTCOME_PLANNED
    if isinstance(ticket, Mapping):
        status = _status_text(ticket.get("status"))
        execution = ticket.get("execution") if isinstance(ticket.get("execution"), Mapping) else {}
        outputs = ticket.get("outputs") if isinstance(ticket.get("outputs"), Mapping) else {}
        exec_state = _status_text(execution.get("state"))
        assigned_to = execution.get("assigned_to")
        completion_receipt = outputs.get("completion_receipt")
        if read_back_verified is None:
            read_back_verified = bool(
                completion_receipt
                or (isinstance(ledger_receipt, Mapping) and ledger_receipt.get("read_back_verified") is True)
                or (isinstance(outputs.get("result"), Mapping) and outputs["result"].get("read_back_verified") is True)
                or (execution.get("read_back_verified") is True)
            )
    else:
        status = _status_text(getattr(ticket, "status", None))
        execution_obj = getattr(ticket, "execution", None)
        outputs_obj = getattr(ticket, "outputs", None)
        exec_state = _status_text(getattr(execution_obj, "state", None))
        assigned_to = getattr(execution_obj, "assigned_to", None) if execution_obj else None
        completion_receipt = getattr(outputs_obj, "completion_receipt", None) if outputs_obj else None
        result_val = getattr(outputs_obj, "result", None) if outputs_obj else None
        if read_back_verified is None:
            read_back_verified = bool(
                completion_receipt
                or (isinstance(ledger_receipt, Mapping) and ledger_receipt.get("read_back_verified") is True)
                or (isinstance(result_val, Mapping) and result_val.get("read_back_verified") is True)
            )

    if status in _TERMINAL_STATUSES or exec_state in _TERMINAL_STATUSES:
        return OUTCOME_VERIFIED_TERMINAL if read_back_verified else OUTCOME_TERMINAL_NO_READBACK
    if exec_state == "running" or (exec_state == "ready" and bool(assigned_to)):
        return OUTCOME_CLAIMED
    return OUTCOME_PLANNED


def enrich_ticket_payload(
    payload: dict[str, Any],
    store,
    *,
    claim_receipt: dict[str, Any] | None = None,
    ledger_claims: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Attach authoritative identity and optional claim receipt to a serialized ticket dict."""
    enriched = dict(payload)
    enriched["store_identity"] = authoritative_store_identity(store)
    if "repository" not in enriched or not enriched["repository"]:
        enriched["repository"] = authoritative_repository(store, payload)
    if "revision" not in enriched or not enriched["revision"]:
        enriched["revision"] = _format_ts(payload.get("updated_at"))
    ticket_id = str(payload.get("id") or "")
    receipt = claim_receipt
    if receipt is None and ledger_claims is None and ticket_id:
        receipt = ClaimReceiptLedger(store).read_for_ticket(ticket_id)
    elif receipt is None and isinstance(ledger_claims, Mapping) and ticket_id:
        candidate = ledger_claims.get(ticket_id)
        if isinstance(candidate, Mapping):
            receipt = dict(candidate)
    enriched["outcome"] = classify_ticket_outcome(payload, ledger_receipt=receipt)
    if claim_receipt is not None:
        enriched["claim_receipt"] = claim_receipt
    return enriched


class ClaimReceiptLedger:
    """File-backed, lock-serialized durable ledger of idempotent claim receipts per store."""

    def __init__(self, store) -> None:
        self.store = store
        self.store_identity = authoritative_store_identity(store)
        self.claims_dir = _store_root(store) / "claims"
        self.ledger_path = self.claims_dir / "receipts.json"
        self.lock_path = self.claims_dir / "receipts.json.lock"

    def _load(self) -> dict[str, Any]:
        if not self.ledger_path.is_file():
            return {"schema": CLAIM_LEDGER_SCHEMA, "store_identity": self.store_identity, "claims": {}, "by_key": {}}
        try:
            data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"schema": CLAIM_LEDGER_SCHEMA, "store_identity": self.store_identity, "claims": {}, "by_key": {}}
        if not isinstance(data, dict):
            return {"schema": CLAIM_LEDGER_SCHEMA, "store_identity": self.store_identity, "claims": {}, "by_key": {}}
        data.setdefault("claims", {})
        data.setdefault("by_key", {})
        return data

    def _save(self, ledger: dict[str, Any]) -> None:
        self.claims_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "schema": CLAIM_LEDGER_SCHEMA,
                "store_identity": self.store_identity,
                "claims": ledger.get("claims", {}),
                "by_key": ledger.get("by_key", {}),
            },
            indent=2,
            sort_keys=True,
        )
        _atomic_write_text(self.ledger_path, payload + "\n")
        os.chmod(self.ledger_path, 0o600)

    def read_claims_map(self) -> dict[str, Any]:
        """Read durable claim map without creating locks when the ledger file does not exist."""
        if not self.ledger_path.is_file():
            return {}
        data = self._load()
        claims = data.get("claims")
        return dict(claims) if isinstance(claims, dict) else {}

    def read_for_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        if not self.ledger_path.is_file():
            return None
        receipt = self.read_claims_map().get(ticket_id)
        return dict(receipt) if isinstance(receipt, dict) else None

    def get_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        if not self.ledger_path.is_file():
            return None
        with FileLock(str(self.lock_path)):
            ledger = self._load()
            receipt = ledger["by_key"].get(f"{self.store_identity}:{idempotency_key}")
            return dict(receipt) if isinstance(receipt, dict) else None

    def get_for_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        if not self.ledger_path.is_file():
            return None
        with FileLock(str(self.lock_path)):
            ledger = self._load()
            receipt = ledger["claims"].get(ticket_id)
            return dict(receipt) if isinstance(receipt, dict) else None


def _active_lease_unexpired(ticket: Ticket, now: datetime) -> bool:
    execution = ticket.execution
    if execution is None or execution.lease_expires_at is None:
        return False
    exp = execution.lease_expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return exp > now


def claim_ticket_with_receipt(
    pf,
    ticket_id: str,
    assigned_to: str | None = None,
    lease_seconds: int | None = None,
    *,
    run_id: str | None = None,
    idempotency_key: str | None = None,
    expected_revision: str | None = None,
    reason: str | None = None,
    actor: str | None = None,
) -> tuple[Ticket, dict[str, Any]] | None:
    """Atomically claim a ticket and bind a durable claim receipt to `(store_identity, run_id, idempotency_key)`."""
    if idempotency_key is not None and not str(idempotency_key).strip():
        raise ClaimConflictError("claim_idempotency_key_empty")
    if run_id is not None and not str(run_id).strip():
        raise ClaimConflictError("claim_run_id_empty")

    ledger = ClaimReceiptLedger(pf.store)
    store_identity = ledger.store_identity

    from contextlib import nullcontext

    ledger = ClaimReceiptLedger(pf.store)
    store_identity = ledger.store_identity
    lock_ctx = pf.store.mutation_lock() if callable(getattr(pf.store, "mutation_lock", None)) else nullcontext()

    with lock_ctx:
        ledger.claims_dir.mkdir(parents=True, exist_ok=True)
        with FileLock(str(ledger.lock_path)):
            data = ledger._load()
            composite_key = f"{store_identity}:{idempotency_key}" if idempotency_key else None
            if composite_key and composite_key in data["by_key"]:
                existing = dict(data["by_key"][composite_key])
                if existing.get("ticket_id") != ticket_id:
                    raise ClaimConflictError("claim_idempotency_ticket_mismatch")
                if run_id is not None and existing.get("run_id") != run_id:
                    raise ClaimConflictError("claim_idempotency_run_mismatch")
                ticket = pf.get_ticket(ticket_id, repair_index=False)
                if ticket is None:
                    return None
                existing["replay"] = True
                existing["current_outcome"] = classify_ticket_outcome(ticket, ledger_receipt=existing)
                return ticket, existing

            ticket = pf.get_ticket(ticket_id, repair_index=False)
            if not ticket:
                return None

            current_rev = ticket_revision(ticket)
            expected_norm = _format_ts(expected_revision) if expected_revision is not None else None
            if expected_norm is not None and current_rev != expected_norm:
                raise ClaimConflictError(f"claim_revision_conflict:{current_rev or 'none'}")

            now = _utcnow()
            status_str = _status_text(ticket.status)
            if status_str in _TERMINAL_STATUSES and (idempotency_key is not None or run_id is not None):
                raise ClaimConflictError(f"ticket_already_terminal:{status_str}")

            active_receipt = data["claims"].get(ticket_id)
            if (idempotency_key is not None or run_id is not None) and isinstance(active_receipt, dict):
                existing_run = active_receipt.get("run_id")
                if _active_lease_unexpired(ticket, now) and (
                    (run_id is not None and existing_run != run_id)
                    or (
                        run_id is None
                        and assigned_to
                        and ticket.execution
                        and ticket.execution.assigned_to != assigned_to
                    )
                ):
                    raise ClaimConflictError("ticket_already_claimed")

            # A claim without a lease changes no execution state the store could gate on.
            ensure_autonomous_admission(ticket)

            lease_expires_at = now + timedelta(seconds=lease_seconds) if lease_seconds else None
            execution = pf._merge_model(
                ticket.execution,
                TicketExecution,
                assigned_to=assigned_to or (ticket.execution.assigned_to if ticket.execution else None),
                lease_expires_at=lease_expires_at,
                state="ready" if (ticket.execution.state if ticket.execution else "pending") == "pending" else None,
            )
            updater = getattr(pf.store, "_update_ticket_unlocked", None)
            if callable(updater):
                updated = updater(ticket_id, execution=execution, reason=reason, actor=actor)
            else:
                updated = pf.update_ticket(ticket_id, execution=execution, reason=reason, actor=actor)
            if updated is None:
                return None

            receipt = {
                "schema": CLAIM_RECEIPT_SCHEMA,
                "store_identity": store_identity,
                "repository": authoritative_repository(pf.store, updated),
                "ticket_id": updated.id,
                "revision": ticket_revision(updated),
                "pre_claim_revision": current_rev,
                "run_id": run_id,
                "idempotency_key": idempotency_key,
                "assigned_to": updated.execution.assigned_to if updated.execution else assigned_to,
                "lease_expires_at": _format_ts(updated.execution.lease_expires_at if updated.execution else None),
                "claimed_at": _format_ts(now),
                "outcome": OUTCOME_CLAIMED,
                "current_outcome": classify_ticket_outcome(updated),
                "read_back_verified": False,
                "replay": False,
            }
            data["claims"][updated.id] = receipt
            if composite_key:
                data["by_key"][composite_key] = receipt
            ledger._save(data)
            return updated, receipt


def record_terminal_read_back(pf, ticket_id: str, *, run_id: str | None = None, verified: bool = True) -> dict[str, Any] | None:
    """Confirm or clear terminal read-back verification in the claim ledger without mutating ticket outputs."""
    from contextlib import nullcontext

    ledger = ClaimReceiptLedger(pf.store)
    lock_ctx = pf.store.mutation_lock() if callable(getattr(pf.store, "mutation_lock", None)) else nullcontext()
    with lock_ctx:
        ledger.claims_dir.mkdir(parents=True, exist_ok=True)
        with FileLock(str(ledger.lock_path)):
            ticket = pf.get_ticket(ticket_id, repair_index=False)
            if not ticket:
                return None
            status_str = _status_text(ticket.status)
            if status_str not in _TERMINAL_STATUSES:
                raise ClaimConflictError(f"ticket_not_terminal:{status_str}")
            data = ledger._load()
            entry = dict(data["claims"].get(ticket_id) or {
                "schema": CLAIM_RECEIPT_SCHEMA,
                "store_identity": ledger.store_identity,
                "repository": authoritative_repository(pf.store, ticket),
                "ticket_id": ticket.id,
                "run_id": run_id,
                "idempotency_key": None,
            })
            entry["revision"] = ticket_revision(ticket)
            entry["read_back_verified"] = bool(verified)
            entry["current_outcome"] = classify_ticket_outcome(
                ticket, read_back_verified=bool(verified), ledger_receipt=entry
            )
            data["claims"][ticket.id] = entry
            idem = entry.get("idempotency_key")
            if idem:
                data["by_key"][f"{ledger.store_identity}:{idem}"] = entry
            ledger._save(data)
            return entry
