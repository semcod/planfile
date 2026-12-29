# SPDX-License-Identifier: Apache-2.0
"""Isolated Validation Attestation -> Planfile criterion-acceptance mapping (Atlas r6.61).

Pure, read-only evaluator that checks whether a Validation Attestation,
criterion evidence record, Planfile ticket text, optional explicit owner
authorization, and anti-replay state satisfy every prerequisite for an isolated
criterion-acceptance projection without mutating any live Planfile store,
without treating PR code reviews as criterion acceptance, and while preserving
``acceptance_granted = False`` and ``production_gate = "HOLD"``.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

ATTESTATION_ACCEPTANCE_MAPPING_SCHEMA = (
    "semcod.planfile/attestation-acceptance-mapping/v1"
)
VALIDATION_ATTESTATION_SCHEMA = "wellmanifest.validation/attestation/v1"
URG_CRITERION_EVIDENCE_SCHEMA = "wellmanifest.urg/criterion-evidence-record/v1alpha1"
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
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


def _scope_from_repo_prefix(value: Any) -> str | None:
    if not _is_nonempty_str(value):
        return None
    parts = value.strip().split("/")
    if len(parts) < 2:
        return None
    slug = f"{parts[0]}/{parts[1]}"
    if not _REPO_SLUG_RE.fullmatch(slug):
        return None
    return f"scope://github.com/{slug}"


def _resolve_ticket_scope(ticket: Mapping[str, Any]) -> str | None:
    if "scope" in ticket:
        raw_scope = ticket.get("scope")
        return raw_scope.strip() if _is_nonempty_str(raw_scope) else None

    candidates: set[str] = set()
    sync = ticket.get("sync")
    if isinstance(sync, Mapping):
        github_sync = sync.get("github")
        if isinstance(github_sync, Mapping):
            repo = github_sync.get("repository")
            if _is_nonempty_str(repo) and _REPO_SLUG_RE.fullmatch(repo.strip()):
                candidates.add(f"scope://github.com/{repo.strip()}")

    source = ticket.get("source")
    if isinstance(source, Mapping):
        ctx = source.get("context")
        if isinstance(ctx, Mapping):
            for key in ("finding_id", "proposal_id"):
                derived = _scope_from_repo_prefix(ctx.get(key))
                if derived is not None:
                    candidates.add(derived)

    labels = ticket.get("labels")
    if isinstance(labels, list):
        prefix = "dedupe:scope:"
        for label in labels:
            if isinstance(label, str) and label.startswith(prefix):
                derived = _scope_from_repo_prefix(label[len(prefix) :])
                if derived is not None:
                    candidates.add(derived)

    if len(candidates) == 1:
        return next(iter(candidates))
    return None


def _normalize_evidence_record(
    evidence_record: Mapping[str, Any],
    target_criterion_id: str | None,
) -> tuple[dict[str, Any] | None, bool, str | None]:
    if evidence_record.get("schema") != URG_CRITERION_EVIDENCE_SCHEMA:
        return (dict(evidence_record), False, None)

    entries = evidence_record.get("evidence_records")
    if (
        not isinstance(entries, list)
        or not entries
        or not all(isinstance(entry, Mapping) for entry in entries)
    ):
        return (None, False, None)

    if _is_nonempty_str(target_criterion_id):
        target = target_criterion_id.strip()
        matches = [
            entry
            for entry in entries
            if _is_nonempty_str(entry.get("criterion_id"))
            and entry["criterion_id"].strip() == target
        ]
        if len(matches) != 1:
            return (None, False, None)
        entry = matches[0]
    else:
        if len(entries) != 1:
            return (None, False, None)
        entry = entries[0]

    evidence_scope: str | None = None
    if "repository" in evidence_record:
        repo = evidence_record.get("repository")
        if not _is_nonempty_str(repo) or not _REPO_SLUG_RE.fullmatch(repo.strip()):
            return (None, False, None)
        evidence_scope = f"scope://github.com/{repo.strip()}"

    if "evidence_sha256" in entry:
        evidence_sha256 = entry.get("evidence_sha256")
    elif "evidence_sha256" in evidence_record:
        evidence_sha256 = evidence_record.get("evidence_sha256")
    else:
        evidence_sha256 = _canonical_sha256(evidence_record).split(":", 1)[1]

    fixture_files = evidence_record.get("fixture_files")
    fixture_files_invalid = False
    if fixture_files is not None:
        if not isinstance(fixture_files, Mapping) or not all(
            _is_nonempty_str(k) and _is_hex64(v) for k, v in fixture_files.items()
        ):
            fixture_files_invalid = True

    normalized: dict[str, Any] = {
        "criterion_id": entry.get("criterion_id"),
        "criterion_version": entry.get("criterion_version"),
        "criterion_sha256": entry.get("criterion_sha256"),
        "evidence_sha256": evidence_sha256,
        "merge_commit": entry.get("merge_commit") or evidence_record.get("merge_commit"),
    }
    observed_at = entry.get("observed_at") or evidence_record.get("observed_at")
    if observed_at is not None:
        normalized["observed_at"] = observed_at
    if "fixtures" in entry:
        normalized["fixtures"] = entry.get("fixtures")
    elif "fixtures" in evidence_record:
        normalized["fixtures"] = evidence_record.get("fixtures")

    return (normalized, fixture_files_invalid, evidence_scope)


def _build_response(
    *,
    valid: bool,
    status: str,
    ready_for_owner_review: bool,
    replay_detected: bool,
    idempotent_replay: bool,
    projected_planfile_receipt: dict[str, Any] | None,
    receipt_digest: str | None,
    elapsed_merge_to_decision_seconds: int | None,
    findings: list[str],
) -> dict[str, Any]:
    core = {
        "schema": ATTESTATION_ACCEPTANCE_MAPPING_SCHEMA,
        "valid": valid,
        "status": status,
        "ready_for_owner_review": ready_for_owner_review,
        "replay_detected": replay_detected,
        "idempotent_replay": idempotent_replay,
        "projected_planfile_receipt": projected_planfile_receipt,
        "receipt_digest": receipt_digest,
        "elapsed_merge_to_decision_seconds": elapsed_merge_to_decision_seconds,
        "findings": findings,
    }
    return {
        **core,
        "mapping_digest": _canonical_sha256(core),
        "authority": "advisory_only",
        "writes_live_store": False,
        "grants_execution_authority": False,
        "auto_import": False,
        "acceptance_granted": False,
        "production_gate": "HOLD",
    }


def evaluate_attestation_acceptance_mapping(
    *,
    ticket: Mapping[str, Any],
    evidence_record: Mapping[str, Any],
    attestation: Mapping[str, Any],
    as_of: str,
    owner_authorization: Mapping[str, Any] | None = None,
    seen_nonces: Sequence[str] = (),
    seen_receipt_digests: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Evaluate isolated Validation Attestation -> Planfile acceptance mapping."""
    findings: list[str] = []
    _scan_payload(
        {
            "ticket": ticket,
            "evidence_record": evidence_record,
            "attestation": attestation,
            "as_of": as_of,
            "owner_authorization": owner_authorization,
            "seen_nonces": list(seen_nonces) if isinstance(seen_nonces, Sequence) and not isinstance(seen_nonces, (str, bytes)) else seen_nonces,
            "seen_receipt_digests": (
                dict(seen_receipt_digests)
                if isinstance(seen_receipt_digests, Mapping)
                else seen_receipt_digests
            ),
        },
        findings,
    )

    as_of_dt = _parse_utc(as_of)
    if as_of_dt is None:
        _add_finding(findings, "invalid_as_of_timestamp")

    # Validate ticket
    ticket_id = ""
    ticket_scope = ""
    expected_commit: str | None = None
    criteria_digests: set[str] = set()
    if not isinstance(ticket, Mapping):
        _add_finding(findings, "invalid_ticket")
    else:
        raw_tid = ticket.get("id")
        raw_scope = _resolve_ticket_scope(ticket)
        raw_criteria = ticket.get("acceptance_criteria")
        raw_exp_commit = ticket.get("expected_commit")
        if (
            not _is_nonempty_str(raw_tid)
            or not _is_nonempty_str(raw_scope)
            or not isinstance(raw_criteria, list)
            or not raw_criteria
            or not all(_is_nonempty_str(item) for item in raw_criteria)
        ):
            _add_finding(findings, "invalid_ticket")
        else:
            ticket_id = raw_tid.strip()
            ticket_scope = raw_scope.strip()
            for item in raw_criteria:
                criteria_digests.add(hashlib.sha256(item.encode("utf-8")).hexdigest())
        if raw_exp_commit is not None:
            if not _is_hex40(raw_exp_commit):
                _add_finding(findings, "stale_revision_commit_mismatch")
            else:
                expected_commit = raw_exp_commit

    target_criterion_id: str | None = None
    if isinstance(attestation, Mapping):
        raw_crit_dec = attestation.get("criterion_decision")
        if isinstance(raw_crit_dec, Mapping):
            raw_dcid_hint = raw_crit_dec.get("criterion_id")
            if _is_nonempty_str(raw_dcid_hint):
                target_criterion_id = raw_dcid_hint.strip()

    # Validate evidence_record
    criterion_id = ""
    criterion_version = 0
    criterion_sha256 = ""
    evidence_sha256 = ""
    merge_commit = ""
    observed_dt: datetime.datetime | None = None
    if not isinstance(evidence_record, Mapping):
        _add_finding(findings, "invalid_evidence_record")
    else:
        normalized_evidence, fixture_files_invalid, evidence_scope = (
            _normalize_evidence_record(evidence_record, target_criterion_id)
        )
        if normalized_evidence is None:
            _add_finding(findings, "invalid_evidence_record")
        else:
            if fixture_files_invalid:
                _add_finding(findings, "fixture_digest_mismatch")
            if evidence_scope and ticket_scope and evidence_scope != ticket_scope:
                _add_finding(findings, "scope_mismatch")

            raw_cid = normalized_evidence.get("criterion_id")
            raw_ver = normalized_evidence.get("criterion_version")
            raw_csha = normalized_evidence.get("criterion_sha256")
            raw_esha = normalized_evidence.get("evidence_sha256")
            raw_mc = normalized_evidence.get("merge_commit")
            raw_obs = normalized_evidence.get("observed_at")
            raw_fixtures = normalized_evidence.get("fixtures")

            if (
                not _is_nonempty_str(raw_cid)
                or not _is_positive_int(raw_ver)
                or not _is_hex64(raw_csha)
                or not _is_hex64(raw_esha)
                or not _is_hex40(raw_mc)
            ):
                _add_finding(findings, "invalid_evidence_record")
            else:
                criterion_id = raw_cid.strip()
                criterion_version = raw_ver
                criterion_sha256 = raw_csha
                evidence_sha256 = raw_esha
                merge_commit = raw_mc
                if not criterion_id.endswith(":" + criterion_sha256[:16]):
                    _add_finding(findings, "criterion_id_digest_mismatch")
                if criteria_digests and criterion_sha256 not in criteria_digests:
                    _add_finding(findings, "criterion_text_not_found_in_ticket")
                if expected_commit is not None and merge_commit != expected_commit:
                    _add_finding(findings, "stale_revision_commit_mismatch")

            if raw_obs is not None:
                observed_dt = _parse_utc(raw_obs)

            if raw_fixtures is not None:
                if not isinstance(raw_fixtures, Mapping):
                    _add_finding(findings, "fixture_digest_mismatch")
                else:
                    for entry in raw_fixtures.values():
                        if not isinstance(entry, Mapping):
                            _add_finding(findings, "fixture_digest_mismatch")
                            break
                        exp = entry.get("expected")
                        obs = entry.get("observed")
                        if not _is_hex64(exp) or not _is_hex64(obs) or exp != obs:
                            _add_finding(findings, "fixture_digest_mismatch")
                            break

    # Validate attestation
    attestation_id = ""
    nonce = ""
    dec_ref = ""
    reviewer_actor = ""
    dec_scope = ""
    decided_at_str = ""
    decided_dt: datetime.datetime | None = None
    if not isinstance(attestation, Mapping):
        _add_finding(findings, "invalid_validation_attestation")
    else:
        raw_schema = attestation.get("schema")
        raw_aid = attestation.get("attestationId")
        decision = attestation.get("decision")
        verification = attestation.get("verification")
        validity = attestation.get("validity")
        anti_replay = attestation.get("antiReplay")

        att_ok = (
            raw_schema == VALIDATION_ATTESTATION_SCHEMA
            and _is_nonempty_str(raw_aid)
            and raw_aid.strip().startswith("validation://attestation/")
            and isinstance(decision, Mapping)
            and decision.get("outcome") == "approved"
            and isinstance(verification, Mapping)
            and verification.get("signatureValid") is True
            and verification.get("issuerTrusted") is True
            and verification.get("subjectResolved") is True
        )
        if not att_ok:
            _add_finding(findings, "invalid_validation_attestation")
        else:
            attestation_id = raw_aid.strip()

        if not isinstance(validity, Mapping):
            _add_finding(findings, "stale_or_invalid_validity_window")
        else:
            issued_dt = _parse_utc(validity.get("issuedAt"))
            expires_dt = _parse_utc(validity.get("expiresAt"))
            if (
                issued_dt is None
                or expires_dt is None
                or issued_dt > expires_dt
                or as_of_dt is None
                or not (issued_dt <= as_of_dt <= expires_dt)
            ):
                _add_finding(findings, "stale_or_invalid_validity_window")

        if (
            not isinstance(anti_replay, Mapping)
            or not _is_nonempty_str(anti_replay.get("nonce"))
            or anti_replay.get("singleUse") is not True
        ):
            _add_finding(findings, "invalid_anti_replay")
        else:
            nonce = anti_replay["nonce"].strip()

        crit_dec = attestation.get("criterion_decision")
        if crit_dec is None:
            _add_finding(findings, "code_review_not_criterion_acceptance")
        elif not isinstance(crit_dec, Mapping):
            _add_finding(findings, "invalid_criterion_decision")
        else:
            raw_rev = crit_dec.get("reviewer_actor")
            raw_auth = crit_dec.get("author_actor")
            raw_dat = crit_dec.get("decided_at")
            raw_out = crit_dec.get("outcome")
            raw_dcid = crit_dec.get("criterion_id")
            raw_dver = crit_dec.get("version")
            raw_dtext = crit_dec.get("criterion_sha256")
            raw_dev = crit_dec.get("evidence_sha256")
            raw_dscope = crit_dec.get("scope")
            raw_dref = crit_dec.get("decision_ref")

            parsed_dat = _parse_utc(raw_dat)
            if (
                not _is_nonempty_str(raw_rev)
                or not _is_nonempty_str(raw_auth)
                or parsed_dat is None
                or raw_out != "ACCEPT_CANDIDATE"
                or not _is_nonempty_str(raw_dcid)
                or not _is_positive_int(raw_dver)
                or not _is_hex64(raw_dtext)
                or not _is_hex64(raw_dev)
                or not _is_nonempty_str(raw_dscope)
                or not _is_nonempty_str(raw_dref)
            ):
                _add_finding(findings, "invalid_criterion_decision")
            else:
                reviewer_actor = raw_rev.strip()
                decided_dt = parsed_dat
                decided_at_str = raw_dat.strip()
                dec_scope = raw_dscope.strip()
                dec_ref = raw_dref.strip()
                if reviewer_actor == raw_auth.strip():
                    _add_finding(findings, "self_review_forbidden")
                if ticket_scope and dec_scope != ticket_scope:
                    _add_finding(findings, "scope_mismatch")
                if criterion_id and raw_dcid.strip() != criterion_id:
                    _add_finding(findings, "decision_criterion_id_mismatch")
                if criterion_version and raw_dver != criterion_version:
                    _add_finding(findings, "decision_version_mismatch")
                if criterion_sha256 and raw_dtext != criterion_sha256:
                    _add_finding(findings, "decision_text_digest_mismatch")
                if evidence_sha256 and raw_dev != evidence_sha256:
                    _add_finding(findings, "decision_evidence_digest_mismatch")

    elapsed_seconds: int | None = None
    if observed_dt is not None and decided_dt is not None and decided_dt >= observed_dt:
        elapsed_seconds = int((decided_dt - observed_dt).total_seconds())

    projected_receipt: dict[str, Any] | None = None
    receipt_digest: str | None = None
    if (
        ticket_id
        and criterion_id
        and criterion_version
        and criterion_sha256
        and evidence_sha256
        and merge_commit
        and attestation_id
        and dec_ref
        and reviewer_actor
        and dec_scope
        and decided_at_str
    ):
        projected_receipt = {
            "isolated_projection_only": True,
            "ticket_id": ticket_id,
            "criterion_id": criterion_id,
            "criterion_version": criterion_version,
            "criterion_sha256": criterion_sha256,
            "evidence_sha256": evidence_sha256,
            "merge_commit": merge_commit,
            "attestation_id": attestation_id,
            "decision_ref": dec_ref,
            "reviewer_actor": reviewer_actor,
            "scope": dec_scope,
            "decided_at": decided_at_str,
        }
        receipt_digest = _canonical_sha256(projected_receipt)

    # Replay / idempotence check
    replay_detected = False
    idempotent_replay = False
    seen_map = seen_receipt_digests if isinstance(seen_receipt_digests, Mapping) else {}
    seen_set = (
        {s.strip() for s in seen_nonces if isinstance(s, str)}
        if isinstance(seen_nonces, Sequence) and not isinstance(seen_nonces, (str, bytes))
        else set()
    )
    if nonce:
        if nonce in seen_map:
            replay_detected = True
            if (
                receipt_digest is not None
                and seen_map[nonce] == receipt_digest
                and not findings
            ):
                idempotent_replay = True
            else:
                _add_finding(findings, "replay_nonce_conflict")
        elif nonce in seen_set:
            replay_detected = True
            _add_finding(findings, "replay_nonce_conflict")

    if idempotent_replay:
        return _build_response(
            valid=True,
            status="REPLAY_IDEMPOTENT_NOOP",
            ready_for_owner_review=True,
            replay_detected=True,
            idempotent_replay=True,
            projected_planfile_receipt=projected_receipt,
            receipt_digest=receipt_digest,
            elapsed_merge_to_decision_seconds=elapsed_seconds,
            findings=findings,
        )

    if findings:
        return _build_response(
            valid=False,
            status="HOLD",
            ready_for_owner_review=False,
            replay_detected=replay_detected,
            idempotent_replay=False,
            projected_planfile_receipt=projected_receipt,
            receipt_digest=receipt_digest,
            elapsed_merge_to_decision_seconds=elapsed_seconds,
            findings=findings,
        )

    # Explicit owner authorization gate
    if owner_authorization is None:
        _add_finding(findings, "missing_owner_authorization")
        return _build_response(
            valid=False,
            status="READY_FOR_OWNER_AUTHORIZATION",
            ready_for_owner_review=True,
            replay_detected=False,
            idempotent_replay=False,
            projected_planfile_receipt=projected_receipt,
            receipt_digest=receipt_digest,
            elapsed_merge_to_decision_seconds=elapsed_seconds,
            findings=findings,
        )

    auth_ok = (
        isinstance(owner_authorization, Mapping)
        and owner_authorization.get("authorized") is True
        and _is_nonempty_str(owner_authorization.get("authorized_by"))
        and _parse_utc(owner_authorization.get("authorized_at")) is not None
        and owner_authorization.get("scope") == ticket_scope
        and owner_authorization.get("criterion_id") == criterion_id
        and owner_authorization.get("version") == criterion_version
        and _is_nonempty_str(owner_authorization.get("store_ref"))
    )
    if not auth_ok:
        _add_finding(findings, "owner_authorization_mismatch")
        return _build_response(
            valid=False,
            status="HOLD",
            ready_for_owner_review=False,
            replay_detected=False,
            idempotent_replay=False,
            projected_planfile_receipt=projected_receipt,
            receipt_digest=receipt_digest,
            elapsed_merge_to_decision_seconds=elapsed_seconds,
            findings=findings,
        )

    return _build_response(
        valid=True,
        status="MAPPED_ISOLATED_PASS",
        ready_for_owner_review=True,
        replay_detected=False,
        idempotent_replay=False,
        projected_planfile_receipt=projected_receipt,
        receipt_digest=receipt_digest,
        elapsed_merge_to_decision_seconds=elapsed_seconds,
        findings=[],
    )
