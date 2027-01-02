# SPDX-License-Identifier: Apache-2.0
"""Canonical ``store_identity + ticket_id`` contract and cross-store transition receipts.

This pure, side-effect-free module prevents bare ticket ID collisions (such as
two independent Planfile stores both allocating ``PLF-44842`` for unrelated work)
by requiring store-scoped identities and verifiable transition receipts before
deduplication or cross-store synchronization.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlsplit

STORE_TICKET_IDENTITY_SCHEMA = "planfile.store-ticket-identity/v1"
STORE_TRANSITION_RECEIPT_SCHEMA = "planfile.store-transition-receipt/v1"

_STORE_IDENTITY_RE = re.compile(r"^[0-9a-f]{16,64}$")
_TICKET_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*-\d+$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_IDENTITY_PREFIX = "store:"
_VALID_MODES = frozenset({"dry_run_preflight", "applied"})
_VALID_COLLISION_STATUSES = frozenset({
    "SAME_STORE_REJECTED",
    "AMBIGUOUS_TARGET_STABLE_KEY",
    "EXISTING_STABLE_KEY_MATCH",
    "STORE_ID_NAMESPACE_COLLISION",
    "NO_COLLISION",
})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_json_bytes(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _compute_receipt_sha256(receipt_without_digest: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json_bytes(receipt_without_digest)).hexdigest()


def validate_store_identity(raw: object) -> str:
    """Validate and normalize a lowercase 16..64 hex store identity."""
    if not isinstance(raw, str):
        raise ValueError(f"invalid_store_identity:{raw!r}")
    text = raw.strip().lower()
    if not _STORE_IDENTITY_RE.fullmatch(text):
        raise ValueError(f"invalid_store_identity:{raw!r}")
    return text


def validate_ticket_id(raw: object) -> str:
    """Validate a Planfile ticket identifier such as ``PLF-44842``."""
    if not isinstance(raw, str):
        raise ValueError(f"invalid_ticket_id:{raw!r}")
    text = raw.strip()
    if not _TICKET_ID_RE.fullmatch(text):
        raise ValueError(f"invalid_ticket_id:{raw!r}")
    return text


def validate_sha256(raw: object, field_name: str = "sha256") -> str:
    """Validate and normalize a lowercase 64-hex SHA-256 digest."""
    if not isinstance(raw, str):
        raise ValueError(f"invalid_{field_name}:{raw!r}")
    text = raw.strip().lower()
    if not _SHA256_RE.fullmatch(text):
        raise ValueError(f"invalid_{field_name}:{raw!r}")
    return text


def validate_stable_external_key(raw: object) -> str:
    """Validate a namespaced external correlation key (e.g. ``onitok-ai:OAI-001``)."""
    if not isinstance(raw, str):
        raise ValueError(f"invalid_stable_external_key:{raw!r}")
    text = raw.strip()
    if not text or len(text) > 200:
        raise ValueError(f"invalid_stable_external_key:{raw!r}")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError(f"invalid_stable_external_key:{raw!r}")
    if ":" not in text:
        raise ValueError(f"invalid_stable_external_key:{raw!r}")
    namespace, key_value = text.split(":", 1)
    if not namespace or not key_value:
        raise ValueError(f"invalid_stable_external_key:{raw!r}")
    return text


def _validate_repository(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"invalid_repository:{raw!r}")
    text = raw.strip()
    if not _REPO_SLUG_RE.fullmatch(text):
        raise ValueError(f"invalid_repository:{raw!r}")
    return text


def _validate_issue_url(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"invalid_issue_url:{raw!r}")
    text = raw.strip()
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc or not parts.path:
        raise ValueError(f"invalid_issue_url:{raw!r}")
    if parts.query or parts.fragment:
        raise ValueError(f"invalid_issue_url:{raw!r}")
    return text


@dataclass(frozen=True)
class StoreTicketIdentity:
    """Store-qualified ticket identity: ``store:<store_identity>:<ticket_id>``."""

    store_identity: str
    ticket_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "store_identity", validate_store_identity(self.store_identity))
        object.__setattr__(self, "ticket_id", validate_ticket_id(self.ticket_id))

    @property
    def canonical(self) -> str:
        return f"{_IDENTITY_PREFIX}{self.store_identity}:{self.ticket_id}"

    def to_dict(self) -> dict[str, str]:
        return {
            "schema": STORE_TICKET_IDENTITY_SCHEMA,
            "store_identity": self.store_identity,
            "ticket_id": self.ticket_id,
            "canonical": self.canonical,
        }


def parse_store_ticket_identity(raw: object) -> StoreTicketIdentity:
    """Parse ``store:<store_identity>:<ticket_id>`` and reject bare ticket IDs."""
    if not isinstance(raw, str):
        raise ValueError(f"invalid_store_ticket_identity:{raw!r}")
    text = raw.strip()
    if not text or any(ch.isspace() for ch in text):
        raise ValueError(f"invalid_store_ticket_identity:{raw!r}")
    if ":" not in text:
        if _TICKET_ID_RE.fullmatch(text):
            raise ValueError(f"unscoped_bare_ticket_id_forbidden:{text}")
        raise ValueError(f"invalid_store_ticket_identity:{text}")
    if not text.startswith(_IDENTITY_PREFIX):
        raise ValueError(f"invalid_store_ticket_identity:{text}")
    parts = text.split(":")
    if len(parts) != 3:
        raise ValueError(f"invalid_store_ticket_identity:{text}")
    return StoreTicketIdentity(store_identity=parts[1], ticket_id=parts[2])


@dataclass(frozen=True)
class StoreTicketSnapshot:
    """Immutable read-only snapshot of one ticket within a specific Planfile store."""

    store_identity: str
    ticket_id: str
    status: str
    payload_sha256: str
    repository: str | None = None
    stable_external_key: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "store_identity", validate_store_identity(self.store_identity))
        object.__setattr__(self, "ticket_id", validate_ticket_id(self.ticket_id))
        if not isinstance(self.status, str) or not self.status.strip():
            raise ValueError(f"invalid_status:{self.status!r}")
        object.__setattr__(self, "status", self.status.strip().lower())
        object.__setattr__(self, "payload_sha256", validate_sha256(self.payload_sha256, "payload_sha256"))
        if self.repository is not None:
            object.__setattr__(self, "repository", _validate_repository(self.repository))
        if self.stable_external_key is not None:
            object.__setattr__(
                self,
                "stable_external_key",
                validate_stable_external_key(self.stable_external_key),
            )

    @property
    def identity(self) -> StoreTicketIdentity:
        return StoreTicketIdentity(store_identity=self.store_identity, ticket_id=self.ticket_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity": self.identity.to_dict(),
            "status": self.status,
            "payload_sha256": self.payload_sha256,
            "repository": self.repository,
            "stable_external_key": self.stable_external_key,
        }


@dataclass(frozen=True)
class GitHubBindingSnapshot:
    """Immutable observation of an existing GitHub issue binding and dedup marker."""

    repository: str
    issue_number: int
    issue_url: str
    marker_store_identity: str | None = None
    marker_ticket_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "repository", _validate_repository(self.repository))
        if isinstance(self.issue_number, bool) or not isinstance(self.issue_number, int) or self.issue_number < 1:
            raise ValueError(f"invalid_issue_number:{self.issue_number!r}")
        object.__setattr__(self, "issue_url", _validate_issue_url(self.issue_url))
        if self.marker_store_identity is not None:
            object.__setattr__(
                self,
                "marker_store_identity",
                validate_store_identity(self.marker_store_identity),
            )
        if self.marker_ticket_id is not None:
            object.__setattr__(self, "marker_ticket_id", validate_ticket_id(self.marker_ticket_id))


def evaluate_store_transition(
    *,
    stable_external_key: str,
    source: StoreTicketSnapshot,
    target_store_identity: str,
    target_same_id_record: StoreTicketSnapshot | None = None,
    target_stable_key_matches: Sequence[StoreTicketSnapshot] = (),
    github_binding: GitHubBindingSnapshot | None = None,
    mode: Literal["dry_run_preflight", "applied"] = "dry_run_preflight",
    authority: bool = False,
    allocated_target_ticket_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """Evaluate a cross-store transition and emit a verifiable receipt."""
    ext_key = validate_stable_external_key(stable_external_key)
    target_store = validate_store_identity(target_store_identity)
    if mode not in _VALID_MODES:
        raise ValueError(f"invalid_mode:{mode!r}")
    if not isinstance(authority, bool):
        raise ValueError(f"invalid_authority:{authority!r}")

    if mode == "dry_run_preflight":
        if authority:
            raise ValueError("dry_run_preflight_requires_authority_false")
        if allocated_target_ticket_id is not None:
            raise ValueError("dry_run_preflight_forbids_allocated_target_ticket_id")
    elif not authority:
        raise ValueError("applied_mode_requires_authority_true")

    if target_same_id_record is not None:
        if target_same_id_record.store_identity != target_store:
            raise ValueError("target_same_id_record_store_mismatch")
        if target_same_id_record.ticket_id != source.ticket_id:
            raise ValueError("target_same_id_record_ticket_id_mismatch")

    matches = tuple(target_stable_key_matches)
    for match in matches:
        if match.store_identity != target_store:
            raise ValueError("target_stable_key_match_store_mismatch")

    allocated_id: str | None = None
    if allocated_target_ticket_id is not None:
        allocated_id = validate_ticket_id(allocated_target_ticket_id)

    resolved_target_ticket_id: str | None = None
    target_identity_dict: dict[str, str] | None = None

    if source.store_identity == target_store:
        collision_status = "SAME_STORE_REJECTED"
        action = "REJECT_SAME_STORE"
        requires_fresh_target_id = False
        if mode == "applied":
            raise ValueError("same_store_transition_rejected")
    elif len(matches) > 1:
        collision_status = "AMBIGUOUS_TARGET_STABLE_KEY"
        action = "HOLD_MANUAL_DEDUP_REQUIRED"
        requires_fresh_target_id = False
        if mode == "applied":
            raise ValueError("ambiguous_target_stable_key")
    elif len(matches) == 1:
        collision_status = "EXISTING_STABLE_KEY_MATCH"
        action = "REUSE_EXISTING_TARGET_TICKET"
        requires_fresh_target_id = False
        existing = matches[0]
        if mode == "applied" and allocated_id is not None and allocated_id != existing.ticket_id:
            raise ValueError("existing_target_ticket_id_mismatch")
        resolved_target_ticket_id = existing.ticket_id
        target_identity_dict = existing.identity.to_dict()
    elif target_same_id_record is not None:
        collision_status = "STORE_ID_NAMESPACE_COLLISION"
        action = "ALLOCATE_FRESH_TARGET_ID_PRESERVE_COLLIDING"
        requires_fresh_target_id = True
        if mode == "applied":
            if allocated_id is None:
                raise ValueError("applied_mode_requires_allocated_target_ticket_id")
            if allocated_id == target_same_id_record.ticket_id:
                raise ValueError("colliding_target_id_overwrite_forbidden")
            resolved_target_ticket_id = allocated_id
            target_identity_dict = StoreTicketIdentity(target_store, allocated_id).to_dict()
    else:
        collision_status = "NO_COLLISION"
        action = "ALLOCATE_FRESH_TARGET_ID"
        requires_fresh_target_id = True
        if mode == "applied":
            if allocated_id is None:
                raise ValueError("applied_mode_requires_allocated_target_ticket_id")
            resolved_target_ticket_id = allocated_id
            target_identity_dict = StoreTicketIdentity(target_store, allocated_id).to_dict()

    if github_binding is None:
        binding_summary: dict[str, Any] = {
            "present": False,
            "repository": None,
            "issue_number": None,
            "issue_url": None,
            "marker_store_identity": None,
            "marker_ticket_id": None,
            "marker_matches_source": False,
            "rebind_required": False,
        }
    else:
        marker_matches_source = (
            github_binding.marker_store_identity == source.store_identity
            and github_binding.marker_ticket_id == source.ticket_id
        )
        binding_summary = {
            "present": True,
            "repository": github_binding.repository,
            "issue_number": github_binding.issue_number,
            "issue_url": github_binding.issue_url,
            "marker_store_identity": github_binding.marker_store_identity,
            "marker_ticket_id": github_binding.marker_ticket_id,
            "marker_matches_source": marker_matches_source,
            "rebind_required": source.store_identity != target_store,
        }

    ts = created_at if created_at is not None else _utc_now_iso()
    if not isinstance(ts, str) or not ts.strip():
        raise ValueError(f"invalid_created_at:{created_at!r}")

    payload: dict[str, Any] = {
        "schema": STORE_TRANSITION_RECEIPT_SCHEMA,
        "created_at": ts.strip(),
        "mode": mode,
        "authority": authority,
        "stable_external_key": ext_key,
        "source": source.to_dict(),
        "target_store_identity": target_store,
        "target_same_id_record": target_same_id_record.to_dict() if target_same_id_record else None,
        "target_stable_key_matches": [item.to_dict() for item in matches],
        "collision_status": collision_status,
        "action": action,
        "allocated_ticket_id": resolved_target_ticket_id,
        "target_identity": target_identity_dict,
        "github_binding": binding_summary,
        "invariants": {
            "overwrite_existing_target_forbidden": True,
            "bare_plf_import_forbidden": True,
            "requires_fresh_target_id": requires_fresh_target_id,
        },
    }
    digest = _compute_receipt_sha256(payload)
    payload["receipt_sha256"] = digest
    payload["receipt_id"] = f"tr-{digest[:16]}"
    return payload


def verify_store_transition_receipt(receipt: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """Verify structural invariants and canonical SHA-256 of a transition receipt."""
    errors: list[str] = []
    if not isinstance(receipt, Mapping):
        return False, ["receipt_not_mapping"]

    if receipt.get("schema") != STORE_TRANSITION_RECEIPT_SCHEMA:
        errors.append("invalid_schema")

    try:
        validate_stable_external_key(receipt.get("stable_external_key"))
    except ValueError:
        errors.append("invalid_stable_external_key")

    mode = receipt.get("mode")
    authority = receipt.get("authority")
    if mode not in _VALID_MODES:
        errors.append("invalid_mode")
    elif mode == "dry_run_preflight" and authority is not False:
        errors.append("dry_run_preflight_authority_must_be_false")
    elif mode == "applied" and authority is not True:
        errors.append("applied_mode_authority_must_be_true")

    source = receipt.get("source")
    source_store: str | None = None
    if isinstance(source, Mapping) and isinstance(source.get("identity"), Mapping):
        try:
            parsed_source = parse_store_ticket_identity(source["identity"].get("canonical"))
            source_store = parsed_source.store_identity
            if parsed_source.store_identity != validate_store_identity(source["identity"].get("store_identity")):
                errors.append("source_store_identity_mismatch")
            if parsed_source.ticket_id != validate_ticket_id(source["identity"].get("ticket_id")):
                errors.append("source_ticket_id_mismatch")
        except ValueError:
            errors.append("invalid_source_identity")
    else:
        errors.append("missing_source_identity")

    target_store: str | None = None
    try:
        target_store = validate_store_identity(receipt.get("target_store_identity"))
    except ValueError:
        errors.append("invalid_target_store_identity")

    collision_status = receipt.get("collision_status")
    if collision_status not in _VALID_COLLISION_STATUSES:
        errors.append("invalid_collision_status")

    invariants = receipt.get("invariants")
    if not isinstance(invariants, Mapping):
        errors.append("missing_invariants")
    else:
        if invariants.get("overwrite_existing_target_forbidden") is not True:
            errors.append("overwrite_invariant_violated")
        if invariants.get("bare_plf_import_forbidden") is not True:
            errors.append("bare_plf_invariant_violated")

    colliding = receipt.get("target_same_id_record")
    allocated = receipt.get("allocated_ticket_id")
    if mode == "dry_run_preflight" and collision_status != "EXISTING_STABLE_KEY_MATCH" and allocated is not None:
        errors.append("dry_run_preflight_unexpected_allocated_ticket_id")
    if colliding is not None and allocated is not None and isinstance(colliding, Mapping):
        colliding_id = (colliding.get("identity") or {}).get("ticket_id") if isinstance(colliding.get("identity"), Mapping) else None
        if colliding_id is not None and allocated == colliding_id and collision_status == "STORE_ID_NAMESPACE_COLLISION":
            errors.append("colliding_target_id_overwrite_forbidden")
    if collision_status == "SAME_STORE_REJECTED" and mode == "applied":
        errors.append("same_store_transition_applied_forbidden")
    if source_store is not None and target_store is not None and source_store == target_store and mode == "applied":
        errors.append("same_store_transition_applied_forbidden")

    claimed_sha = receipt.get("receipt_sha256")
    claimed_id = receipt.get("receipt_id")
    if not isinstance(claimed_sha, str) or not _SHA256_RE.fullmatch(claimed_sha):
        errors.append("invalid_receipt_sha256")
    else:
        body = {k: v for k, v in receipt.items() if k not in ("receipt_sha256", "receipt_id")}
        expected_sha = _compute_receipt_sha256(body)
        if claimed_sha != expected_sha:
            errors.append("receipt_sha256_mismatch")
        if claimed_id != f"tr-{expected_sha[:16]}":
            errors.append("receipt_id_mismatch")

    return len(errors) == 0, errors
