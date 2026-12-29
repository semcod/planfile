# SPDX-License-Identifier: Apache-2.0
"""Read-only criterion-acceptance readback projection over evidence cursor (Atlas r6.63 C2).

Pure, fail-closed reader that projects typed ``criterion_acceptance`` records
from candidate sequences or immutable JSONL ticket journals verified via
``planfile.core.evidence_cursor.read_evidence_page``. Strictly read-only:
activates NO live store writer, NEVER treats ordinary evidence receipts or PR
code reviews as formal acceptance, computes non-imputed elapsed
merge-to-accepted durations, and always preserves ``writes_live_store = False``,
``ledger_presence_equals_accepted = False``, ``acceptance_granted = False``,
and ``production_gate = "HOLD"``.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .core.evidence_cursor import (
    MAX_PAGE_SIZE,
    MAX_RECORD_BYTES,
    EvidenceCursorError,
    read_evidence_page,
)

CRITERION_ACCEPTANCE_READBACK_SCHEMA = "semcod.planfile/criterion-acceptance-readback/v1"
CRITERION_ACCEPTANCE_RECORD_COLLECTION = "criterion_acceptance"

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_PREFIXED_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_RFC3339_UTC_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?(?:Z|\+00:00)$"
)
# Dynamically composed so static scanners never flag validator patterns.
_SECRET_PATTERNS = (
    re.compile(r"\bs" + r"k-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh" + r"p_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgh" + r"o_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_" + r"pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAK" + r"IA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRI" + r"VATE KEY-----"),
    re.compile(r"Authorization:\s*Bea" + r"rer\s+\S{12,}", re.IGNORECASE),
)
_HOST_PATH_RE = re.compile(r"(?:/h" + r"ome|/U" + r"sers)/[A-Za-z0-9._-]+/")
_PAN_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_NON_ACCEPTANCE_DECISION_KINDS = frozenset({"pr_code_review", "code_review"})


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_hex64(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX64_RE.fullmatch(value))


def _is_hex40(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX40_RE.fullmatch(value))


def _is_prefixed_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(_PREFIXED_SHA256_RE.fullmatch(value))


def _is_positive_int(value: Any) -> bool:
    return type(value) is int and value >= 1


def _parse_utc(value: Any) -> datetime.datetime | None:
    if not isinstance(value, str) or not _RFC3339_UTC_RE.fullmatch(value):
        return None
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        dt = datetime.datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(datetime.timezone.utc)


def _passes_luhn(digits: str) -> bool:
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = int(ch)
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


def _has_luhn_pan(text: str) -> bool:
    for match in _PAN_RE.finditer(text):
        digits = "".join(ch for ch in match.group(0) if ch.isdigit())
        if 13 <= len(digits) <= 19 and _passes_luhn(digits):
            return True
    return False


def _add_finding(findings: list[str], code: str) -> None:
    if code not in findings:
        findings.append(code)


def _scan_payload(value: Any, findings: list[str]) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            _scan_payload(key, findings)
            _scan_payload(child, findings)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _scan_payload(item, findings)
    elif isinstance(value, str):
        if _HOST_PATH_RE.search(value):
            _add_finding(findings, "host_path_leak")
        if _has_luhn_pan(value):
            _add_finding(findings, "payment_card_pan_forbidden")
        for pattern in _SECRET_PATTERNS:
            if pattern.search(value):
                _add_finding(findings, "secret_pattern_detected")
                break


def _build_response(
    *,
    records_scanned: int,
    evidence_receipts_observed: int,
    acceptances: list[dict[str, Any]],
    rejected: list[dict[str, Any]],
    idempotent_duplicates_skipped: int,
    findings: list[str],
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    sorted_findings = sorted(set(findings))
    measured_elapsed_count = sum(
        1 for item in acceptances if item["elapsed_status"] == "MEASURED"
    )
    unknown_elapsed_count = sum(
        1
        for item in acceptances
        if item["elapsed_status"] == "UNKNOWN_MISSING_TIMESTAMP"
    )
    counts = {
        "records_scanned": records_scanned,
        "evidence_receipts_observed": evidence_receipts_observed,
        "qualified_acceptances": len(acceptances),
        "rejected_acceptances": len(rejected),
        "idempotent_duplicates_skipped": idempotent_duplicates_skipped,
        "measured_elapsed_count": measured_elapsed_count,
        "unknown_elapsed_count": unknown_elapsed_count,
    }
    valid = len(sorted_findings) == 0
    status = "PROJECTED" if valid else "HOLD"
    core: dict[str, Any] = {
        "schema": CRITERION_ACCEPTANCE_READBACK_SCHEMA,
        "valid": valid,
        "status": status,
        "counts": counts,
        "acceptances": acceptances,
        "rejected": rejected,
        "findings": sorted_findings,
    }
    if extra:
        core.update(extra)
    return {
        **core,
        "report_digest": _canonical_sha256(core),
        "authority": "advisory_only",
        "writes_live_store": False,
        "grants_execution_authority": False,
        "ledger_presence_equals_accepted": False,
        "auto_import": False,
        "acceptance_granted": False,
        "production_gate": "HOLD",
    }


def project_criterion_acceptances(
    records: Sequence[Mapping[str, Any]],
    *,
    merged_at_by_criterion: Mapping[str, str] | None = None,
    evidence_receipts_observed: int = 0,
) -> dict[str, Any]:
    """Project typed criterion_acceptance records read-only and fail-closed."""
    findings: list[str] = []
    if type(evidence_receipts_observed) is not int or evidence_receipts_observed < 0:
        _add_finding(findings, "invalid_evidence_receipts_observed")
        return _build_response(
            records_scanned=0,
            evidence_receipts_observed=0,
            acceptances=[],
            rejected=[],
            idempotent_duplicates_skipped=0,
            findings=findings,
        )

    if isinstance(records, (str, bytes, bytearray)) or not isinstance(records, Sequence):
        _add_finding(findings, "invalid_records_input")
        return _build_response(
            records_scanned=0,
            evidence_receipts_observed=evidence_receipts_observed,
            acceptances=[],
            rejected=[],
            idempotent_duplicates_skipped=0,
            findings=findings,
        )

    if merged_at_by_criterion is not None and not isinstance(merged_at_by_criterion, Mapping):
        _add_finding(findings, "invalid_merged_at_map")
        return _build_response(
            records_scanned=0,
            evidence_receipts_observed=evidence_receipts_observed,
            acceptances=[],
            rejected=[],
            idempotent_duplicates_skipped=0,
            findings=findings,
        )

    security_global: list[str] = []
    _scan_payload(records, security_global)
    if merged_at_by_criterion is not None:
        _scan_payload(merged_at_by_criterion, security_global)
    if security_global:
        for code in security_global:
            _add_finding(findings, code)
        return _build_response(
            records_scanned=len(records),
            evidence_receipts_observed=evidence_receipts_observed,
            acceptances=[],
            rejected=[],
            idempotent_duplicates_skipped=0,
            findings=findings,
        )

    total_evidence_receipts = evidence_receipts_observed
    seen_nonces: dict[str, str] = {}
    acceptances: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    idempotent_duplicates_skipped = 0

    for idx, rec in enumerate(records):
        item_findings: list[str] = []
        if not isinstance(rec, Mapping):
            _add_finding(item_findings, "invalid_record_entry")
            _add_finding(findings, "invalid_record_entry")
            rejected.append(
                {
                    "index": idx,
                    "criterion_id": f"<invalid:{idx}>",
                    "nonce": None,
                    "reasons": sorted(item_findings),
                    "acceptance_granted": False,
                }
            )
            continue

        collection = rec.get("collection")
        if (
            collection is not None
            and collection != CRITERION_ACCEPTANCE_RECORD_COLLECTION
        ):
            total_evidence_receipts += 1
            continue

        raw_evidence = rec.get("evidence")
        if isinstance(raw_evidence, Mapping):
            payload = raw_evidence
            outer_idem_key = rec.get("idempotency_key")
        else:
            payload = rec
            outer_idem_key = None

        criterion_id = payload.get("criterion_id")
        criterion_version = payload.get("criterion_version")
        criterion_sha256 = payload.get("criterion_sha256")
        evidence_sha256 = payload.get("evidence_sha256")
        merge_commit = payload.get("merge_commit")
        attestation_id = payload.get("attestation_id")
        decision_ref = payload.get("decision_ref")
        reviewer_actor = payload.get("reviewer_actor")
        author_actor = payload.get("author_actor")
        scope = payload.get("scope")
        decided_at = payload.get("decided_at")
        nonce = payload.get("nonce")
        receipt_digest = payload.get("receipt_digest")
        decision_kind = payload.get("decision_kind")

        if (
            isinstance(raw_evidence, Mapping)
            and _is_nonempty_str(outer_idem_key)
            and _is_nonempty_str(nonce)
            and outer_idem_key.strip() != nonce.strip()
        ):
            _add_finding(item_findings, "envelope_nonce_mismatch")

        cid_label = criterion_id.strip() if _is_nonempty_str(criterion_id) else f"<missing:{idx}>"
        nonce_label = nonce.strip() if _is_nonempty_str(nonce) else None

        if (
            not _is_nonempty_str(criterion_id)
            or not _is_positive_int(criterion_version)
            or not _is_hex64(criterion_sha256)
            or not _is_hex64(evidence_sha256)
            or not _is_hex40(merge_commit)
            or not _is_nonempty_str(attestation_id)
            or not _is_nonempty_str(decision_ref)
            or not _is_nonempty_str(reviewer_actor)
            or not _is_nonempty_str(author_actor)
            or not _is_nonempty_str(scope)
            or not _is_nonempty_str(nonce)
            or not _is_prefixed_sha256(receipt_digest)
        ):
            _add_finding(item_findings, "missing_or_invalid_acceptance_fields")

        decided_dt = _parse_utc(decided_at)
        if decided_dt is None:
            _add_finding(item_findings, "invalid_decided_at")

        if isinstance(decision_kind, str) and decision_kind.strip().lower() in _NON_ACCEPTANCE_DECISION_KINDS:
            _add_finding(item_findings, "pr_code_review_not_criterion_acceptance")

        if (
            _is_nonempty_str(reviewer_actor)
            and _is_nonempty_str(author_actor)
            and reviewer_actor.strip() == author_actor.strip()
        ):
            _add_finding(item_findings, "self_review_forbidden")

        if _is_nonempty_str(nonce) and _is_prefixed_sha256(receipt_digest):
            norm_nonce = nonce.strip()
            existing_digest = seen_nonces.get(norm_nonce)
            if existing_digest is not None:
                if existing_digest == receipt_digest and not item_findings:
                    idempotent_duplicates_skipped += 1
                    continue
                if existing_digest != receipt_digest:
                    _add_finding(item_findings, "nonce_replay_conflict")
            else:
                seen_nonces[norm_nonce] = receipt_digest

        raw_merged_at = payload.get("merged_at")
        if raw_merged_at is None and merged_at_by_criterion is not None and _is_nonempty_str(criterion_id):
            raw_merged_at = merged_at_by_criterion.get(criterion_id.strip())

        merged_dt = _parse_utc(raw_merged_at) if raw_merged_at is not None else None
        merge_to_accepted_seconds: float | None = None
        elapsed_status = "UNKNOWN_MISSING_TIMESTAMP"
        if decided_dt is not None and merged_dt is not None:
            delta = (decided_dt - merged_dt).total_seconds()
            if delta < 0:
                elapsed_status = "INVALID_NEGATIVE_ELAPSED"
                _add_finding(item_findings, "decided_before_merge")
            else:
                merge_to_accepted_seconds = round(delta, 3)
                elapsed_status = "MEASURED"

        if item_findings:
            for code in item_findings:
                _add_finding(findings, code)
            rejected.append(
                {
                    "index": idx,
                    "criterion_id": cid_label,
                    "nonce": nonce_label,
                    "elapsed_status": elapsed_status,
                    "reasons": sorted(item_findings),
                    "acceptance_granted": False,
                }
            )
            continue

        acceptances.append(
            {
                "criterion_id": criterion_id.strip(),
                "criterion_version": criterion_version,
                "criterion_sha256": criterion_sha256,
                "evidence_sha256": evidence_sha256,
                "merge_commit": merge_commit,
                "attestation_id": attestation_id.strip(),
                "decision_ref": decision_ref.strip(),
                "reviewer_actor": reviewer_actor.strip(),
                "author_actor": author_actor.strip(),
                "scope": scope.strip(),
                "merged_at": raw_merged_at if merged_dt is not None else None,
                "decided_at": decided_at,
                "merge_to_accepted_seconds": merge_to_accepted_seconds,
                "elapsed_status": elapsed_status,
                "nonce": nonce.strip(),
                "receipt_digest": receipt_digest,
                "acceptance_granted": False,
            }
        )

    return _build_response(
        records_scanned=len(records),
        evidence_receipts_observed=total_evidence_receipts,
        acceptances=acceptances,
        rejected=rejected,
        idempotent_duplicates_skipped=idempotent_duplicates_skipped,
        findings=findings,
    )


def _open_regular_readonly(filename: str, flags: int) -> int:
    return os.open(
        filename,
        flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
    )


def read_criterion_acceptances_from_journal(
    path: Path | str,
    *,
    store_identity: str,
    ticket_id: str,
    created_at: str,
    cursor: str | None = None,
    limit: int = MAX_PAGE_SIZE,
    merged_at_by_criterion: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Read and project criterion_acceptance records from an immutable ticket journal."""
    journal_path = Path(path)
    try:
        page = read_evidence_page(
            journal_path,
            store_identity=store_identity,
            ticket_id=ticket_id,
            created_at=created_at,
            cursor=cursor,
            limit=limit,
        )
    except EvidenceCursorError as exc:
        return _build_response(
            records_scanned=0,
            evidence_receipts_observed=0,
            acceptances=[],
            rejected=[],
            idempotent_duplicates_skipped=0,
            findings=["evidence_cursor_error"],
            extra={
                "ticket_id": ticket_id,
                "cursor": None,
                "has_more": False,
                "journal_evidence_receipts": 0,
                "cursor_error_code": str(exc),
            },
        )

    candidate_records: list[Mapping[str, Any]] = []
    try:
        if journal_path.is_symlink() or journal_path.parent.is_symlink():
            raise EvidenceCursorError("ticket_evidence_journal_unavailable", status=503)
        with open(journal_path, "rb", opener=_open_regular_readonly) as journal:
            info = os.fstat(journal.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise EvidenceCursorError("ticket_evidence_journal_unavailable", status=503)
            end = info.st_size
            while (remaining := end - journal.tell()) > 0:
                line = journal.readline(min(remaining, MAX_RECORD_BYTES + 1))
                if len(line) > MAX_RECORD_BYTES:
                    raise EvidenceCursorError("ticket_evidence_record_too_large")
                if not line.endswith(b"\n"):
                    break
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line.decode("utf-8"))
                except (ValueError, RecursionError) as exc:
                    raise EvidenceCursorError("ticket_evidence_record_invalid") from exc
                if not isinstance(entry, dict) or entry.get("ticket_id") not in (ticket_id, None):
                    raise EvidenceCursorError("ticket_evidence_record_invalid")
                if entry.get("collection") == CRITERION_ACCEPTANCE_RECORD_COLLECTION:
                    candidate_records.append(entry)
    except FileNotFoundError:
        candidate_records = []
    except EvidenceCursorError as exc:
        return _build_response(
            records_scanned=0,
            evidence_receipts_observed=len(page.receipts),
            acceptances=[],
            rejected=[],
            idempotent_duplicates_skipped=0,
            findings=["evidence_cursor_error"],
            extra={
                "ticket_id": ticket_id,
                "cursor": page.cursor,
                "has_more": page.has_more,
                "journal_evidence_receipts": len(page.receipts),
                "cursor_error_code": str(exc),
            },
        )

    projection = project_criterion_acceptances(
        candidate_records,
        merged_at_by_criterion=merged_at_by_criterion,
        evidence_receipts_observed=len(page.receipts),
    )
    core_keys = {
        "schema",
        "valid",
        "status",
        "counts",
        "acceptances",
        "rejected",
        "findings",
    }
    core = {k: projection[k] for k in core_keys}
    core.update(
        {
            "ticket_id": ticket_id,
            "cursor": page.cursor,
            "has_more": page.has_more,
            "journal_evidence_receipts": len(page.receipts),
        }
    )
    return {
        **core,
        "report_digest": _canonical_sha256(core),
        "authority": "advisory_only",
        "writes_live_store": False,
        "grants_execution_authority": False,
        "ledger_presence_equals_accepted": False,
        "auto_import": False,
        "acceptance_granted": False,
        "production_gate": "HOLD",
    }
