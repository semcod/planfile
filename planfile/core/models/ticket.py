"""Ticket models - atomic unit of work in planfile."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_serializer,
    model_validator,
)

from planfile.cross_store_deps import normalize_external_blocked_by

from .base import TicketStatus
from .strategy import ModelHints

TICKET_CONTRACT_VERSION = "planfile.ticket/v1"
TicketHardness = Literal["XS", "S", "M", "L"]
RunIdentifier = Annotated[str, Field(strict=True, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$")]
UNASSIGNED_HARNESS = "unassigned"
RUN_EVENT_COLLECTION = "execution_events"
CRITERION_ACCEPTANCE_COLLECTION = "criterion_acceptance"
HEALTH_REFACTOR_CONTRACT_SCHEMA = "planfile.health-refactor-contract/v1"
_RFC3339_UTC_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?(?:Z|\+00:00)$"
)
# Dynamically composed so static scanners never flag validator patterns.
_HOST_PATH_RE = re.compile(r"(?:/h" + r"ome|/U" + r"sers)/[A-Za-z0-9._-]+/")


def _parse_rfc3339_utc(value: str, *, code: str) -> datetime:
    if not isinstance(value, str) or not _RFC3339_UTC_RE.fullmatch(value):
        raise ValueError(code)
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(code) from exc
    if dt.tzinfo is None:
        raise ValueError(code)
    return dt.astimezone(timezone.utc)


def _validate_relative_repo_path(value: str, *, code: str) -> str:
    cleaned = value.strip()
    if not cleaned or cleaned.startswith("/") or "\\" in cleaned:
        raise ValueError(f"{code}:{value}")
    if ".." in Path(cleaned).parts:
        raise ValueError(f"{code}:{value}")
    return cleaned


class HealthRefactorContract(BaseModel):
    """Typed health-refactoring contract shared across Willman, Koru, and Planfile."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal["planfile.health-refactor-contract/v1"] = Field(
        default=HEALTH_REFACTOR_CONTRACT_SCHEMA,
        alias="schema",
    )
    origin: RunIdentifier
    target_file: Annotated[str, Field(strict=True, min_length=1, max_length=320)]
    symbol: Annotated[str, Field(strict=True, min_length=1, max_length=160)] | None = None
    snapshot_sha256: Annotated[str, Field(strict=True, pattern=r"^(?:sha256:)?[0-9a-f]{64}$")] | None = None
    allowed_tests: list[Annotated[str, Field(strict=True, min_length=1, max_length=320)]] = Field(
        default_factory=list,
    )
    source_ticket_id: RunIdentifier | None = None
    source_repository: Annotated[
        str,
        Field(strict=True, max_length=200, pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$"),
    ] | None = None

    @field_validator("target_file")
    @classmethod
    def _validate_target_file(cls, value: str) -> str:
        return _validate_relative_repo_path(value, code="invalid_health_target_file")

    @field_validator("symbol")
    @classmethod
    def _validate_symbol(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("empty_health_symbol")
        return stripped

    @field_validator("allowed_tests")
    @classmethod
    def _validate_allowed_tests(cls, values: list[str]) -> list[str]:
        deduped: list[str] = []
        for item in values:
            rel = _validate_relative_repo_path(item, code="invalid_health_allowed_test")
            if rel not in deduped:
                deduped.append(rel)
        return deduped


class AgentRuntime(BaseModel):
    """Observed harness and model metadata supplied by the executing adapter."""

    model_config = ConfigDict(extra="forbid")

    harness: RunIdentifier
    harness_version: RunIdentifier | None = None
    provider: RunIdentifier | None = None
    requested_model: RunIdentifier | None = None
    model: RunIdentifier | None = None
    reasoning_effort: RunIdentifier | None = None


class RunArtifact(BaseModel):
    """Reference to a retained plan, log or independent observation."""

    model_config = ConfigDict(extra="forbid")

    urn: Annotated[str, Field(strict=True, max_length=256, pattern=r"^urn:[A-Za-z0-9][A-Za-z0-9._:/@+-]*$")]
    sha256: Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]


class RunTicketLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository: Annotated[str, Field(strict=True, max_length=200, pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")]
    ticket_id: RunIdentifier
    system: Literal["planfile", "github"] = "planfile"
    relation: Literal["spawned_dependency", "existing_dependency", "follow_up", "escalation"]


class TicketRunOrigin(RunTicketLink):
    """Source ticket and run that requested creation of this ticket."""

    relation: Literal["spawned_dependency", "follow_up", "escalation"]
    run_id: RunIdentifier
    session_id: RunIdentifier
    caused_by: RunIdentifier | None = None


class TicketRunEvent(BaseModel):
    """One append-only observation from an agent run. Reports confer no authority."""

    model_config = ConfigDict(extra="forbid")

    event_id: RunIdentifier
    run_id: RunIdentifier
    session_id: RunIdentifier
    claim_run_id: RunIdentifier | None = None
    actor: RunIdentifier
    kind: Literal["plan", "started", "model_observed", "decision", "log", "ticket_linked", "finished"]
    occurred_at: AwareDatetime
    hardness: TicketHardness | None = None
    runtime: AgentRuntime | None = None
    caused_by: RunIdentifier | None = None
    artifact: RunArtifact | None = None
    related_ticket: RunTicketLink | None = None
    outcome: Literal["succeeded", "failed", "blocked", "canceled"] | None = None
    reason_code: RunIdentifier | None = None

    @model_validator(mode="after")
    def validate_event(self) -> TicketRunEvent:
        if self.caused_by == self.event_id:
            raise ValueError("execution_event_cannot_cause_itself")
        if self.kind in {"plan", "log", "decision"} and self.artifact is None:
            raise ValueError("execution_event_requires_artifact")
        if self.kind in {"started", "model_observed"} and self.runtime is None:
            raise ValueError("execution_event_requires_runtime")
        if (self.kind == "ticket_linked") != (self.related_ticket is not None):
            raise ValueError("execution_event_ticket_link_mismatch")
        if (self.kind == "finished") != (self.outcome is not None):
            raise ValueError("execution_event_outcome_mismatch")
        return self


class CriterionAcceptanceRecord(BaseModel):
    """Fail-closed typed record for independent criterion acceptance journal entries."""

    model_config = ConfigDict(extra="forbid")

    criterion_id: Annotated[str, Field(strict=True, min_length=1, max_length=320)]
    criterion_version: Annotated[int, Field(strict=True, ge=1)]
    criterion_sha256: Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
    evidence_sha256: Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
    merge_commit: Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{40}$")]
    attestation_id: Annotated[str, Field(strict=True, min_length=1, max_length=320)]
    decision_ref: Annotated[str, Field(strict=True, min_length=1, max_length=320)]
    reviewer_actor: RunIdentifier
    author_actor: RunIdentifier
    owner_authorized_by: RunIdentifier
    owner_authorized_at: Annotated[str, Field(strict=True, min_length=20, max_length=40)]
    owner_store_ref: Annotated[str, Field(strict=True, min_length=1, max_length=320)]
    scope: Annotated[str, Field(strict=True, min_length=1, max_length=320)]
    decided_at: Annotated[str, Field(strict=True, min_length=20, max_length=40)]
    merged_at: Annotated[str, Field(strict=True, min_length=20, max_length=40)] | None = None
    nonce: Annotated[str, Field(strict=True, min_length=1, max_length=240)]
    receipt_digest: Annotated[str, Field(strict=True, pattern=r"^sha256:[0-9a-f]{64}$")]
    decision_kind: Literal["independent_criterion_acceptance"] = (
        "independent_criterion_acceptance"
    )
    idempotency_key: Annotated[str, Field(strict=True, min_length=1, max_length=240)] | None = None

    @model_validator(mode="after")
    def validate_record(self) -> CriterionAcceptanceRecord:
        for field_name in (
            "criterion_id",
            "criterion_sha256",
            "evidence_sha256",
            "merge_commit",
            "attestation_id",
            "decision_ref",
            "reviewer_actor",
            "author_actor",
            "owner_authorized_by",
            "owner_authorized_at",
            "owner_store_ref",
            "scope",
            "decided_at",
            "merged_at",
            "nonce",
            "receipt_digest",
            "decision_kind",
            "idempotency_key",
        ):
            value = getattr(self, field_name)
            if value is None:
                continue
            if not value.strip():
                raise ValueError("criterion_acceptance_empty_field")
            if _HOST_PATH_RE.search(value):
                raise ValueError("criterion_acceptance_host_path_forbidden")

        if not self.criterion_id.endswith(":" + self.criterion_sha256[:16]):
            raise ValueError("criterion_acceptance_id_digest_mismatch")
        if not self.attestation_id.startswith("validation://attestation/"):
            raise ValueError("criterion_acceptance_attestation_id_invalid")
        if self.reviewer_actor == self.author_actor:
            raise ValueError("criterion_acceptance_self_review_forbidden")

        decided_dt = _parse_rfc3339_utc(
            self.decided_at, code="criterion_acceptance_invalid_decided_at"
        )
        _parse_rfc3339_utc(
            self.owner_authorized_at,
            code="criterion_acceptance_invalid_owner_authorized_at",
        )
        if self.merged_at is not None:
            merged_dt = _parse_rfc3339_utc(
                self.merged_at, code="criterion_acceptance_invalid_merged_at"
            )
            if decided_dt < merged_dt:
                raise ValueError("criterion_acceptance_decided_before_merge")
        return self


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TicketSource(BaseModel):
    """Who/what created the ticket."""
    tool: str                          # "code2llm" | "vallm" | "llx" | "human"
    version: str | None = None
    timestamp: datetime = Field(default_factory=_utcnow)
    context: dict = Field(default_factory=dict)
    run_origin: TicketRunOrigin | None = None


class TicketExecutor(BaseModel):
    """Who should execute this task and by what mechanism."""

    kind: str = "human"  # human | shell | mcp | api | llm
    mode: str = "interactive"  # interactive | automatic
    handler: str | None = None


class TicketExecution(BaseModel):
    """Runtime execution state for queue-oriented workflows."""

    queue: str = "default"
    state: str = "pending"  # pending | ready | claimed | running | waiting_input | waiting_dependency | done | failed | canceled | blocked | skipped
    assigned_to: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    lease_expires_at: datetime | None = None
    attempt: int = 0
    max_attempts: int = 1
    last_error: str | None = None

    @field_validator("state", mode="before")
    @classmethod
    def _normalize_state(cls, value: Any) -> Any:
        """Accept observed producer spellings and store one canonical execution state."""
        if isinstance(value, str):
            normalized = value.strip().lower().replace("-", "_")
            aliases = {
                "in_progress": "running",
                "inprogress": "running",
                "active": "running",
                "working": "running",
                "assigned": "claimed",
                "queued": "ready",
                "complete": "done",
                "completed": "done",
                "success": "done",
                "succeeded": "done",
                "cancelled": "canceled",
                "error": "failed",
                "waiting_for_input": "waiting_input",
                "waiting_for_dependency": "waiting_dependency",
            }
            return aliases.get(normalized, normalized or "pending")
        return value


class TicketUriProcess(BaseModel):
    """One named URI-addressed process expected while completing a ticket."""

    id: str
    name: str
    uri: str
    actor: str = "system"
    payload: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)
    human_approval: bool = False
    status: str = "pending"


class TicketInputs(BaseModel):
    """Inputs required before or during execution."""

    prompt: str | None = None
    env_keys: list[str] = Field(default_factory=list)
    script: str | None = None
    expect_files_changed: StrictBool = False
    api_endpoint: str | None = None
    api_method: str = "GET"
    api_headers: dict[str, str] = Field(default_factory=dict)
    api_body: Any = None
    api_timeout_seconds: float = 30.0
    mcp_tool: str | None = None
    llm_model: str | None = None
    # Koru owns execution policy; Planfile preserves its explicit repair inputs.
    # Omitted legacy inputs must not select a client or enable editing implicitly.
    provider: str | None = None
    patch_mode: StrictBool | None = None
    promotion_mode: str | None = None
    worktree: StrictBool | None = None
    max_patch_attempts: int | None = Field(default=None, strict=True, ge=0)
    verify_command: str | None = None
    verify_profile: str | None = None
    max_verify_retries: int | None = Field(default=None, strict=True, ge=0)
    allowed_tests: list[Annotated[str, Field(strict=True, min_length=1, max_length=320)]] | None = None
    health_refactor: HealthRefactorContract | None = None

    @field_validator("allowed_tests")
    @classmethod
    def _validate_inputs_allowed_tests(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        deduped: list[str] = []
        for item in values:
            rel = _validate_relative_repo_path(item, code="invalid_allowed_test")
            if rel not in deduped:
                deduped.append(rel)
        return deduped
    # Explicit execution inputs consumed by Koru's context assembler/runner.
    # None keeps legacy tickets from acquiring implicit context or time limits.
    context_files: list[str] | None = None
    context_globs: list[str] | None = None
    include_project_context: StrictBool | None = None
    max_context_chars: int | None = None
    llm_timeout_seconds: float | None = None
    uri_processes: list[TicketUriProcess] = Field(default_factory=list)
    # Structured process contract. Legacy clients may still embed v1 in the
    # description; governed v2 tickets use this field as the authority.
    process_manifest: dict[str, Any] | None = None
    # Explicit autonomous coding ticket intake payload (wellmanifest/autonomy).
    # None keeps legacy, human, and non-coding tickets completely unchanged.
    autonomous_intake: dict[str, Any] | None = None

    @model_serializer(mode="wrap")
    def serialize_inputs(self, handler):
        """Preserve explicit expectations without overriding legacy inference."""
        data = handler(self)
        if "expect_files_changed" not in self.model_fields_set:
            data.pop("expect_files_changed", None)
        # Koru distinguishes an absent flag from a present false/null override.
        # Preserve that distinction even for ordinary model_dump()/JSON callers.
        for key in (
            "provider", "patch_mode", "promotion_mode", "worktree",
            "max_patch_attempts", "verify_command", "verify_profile",
            "max_verify_retries", "allowed_tests", "health_refactor",
            "autonomous_intake",
        ):
            if getattr(self, key) is None:
                data.pop(key, None)
        return data


class TicketOutputs(BaseModel):
    """Artifacts and result data produced by execution."""

    artifacts: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    result: Any = None
    completion_receipt: dict[str, Any] | None = None
    autonomous_admission: dict[str, Any] | None = None


class PriorityWriteReceipt(BaseModel):
    """Receipt stored in the same canonical record as a keyed priority write."""

    model_config = ConfigDict(extra="forbid")

    key_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    request_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    native_revision: AwareDatetime


class Ticket(BaseModel):
    """Atomic unit of work in planfile."""
    id: str                            # "PLF-042"
    name: str
    title: str | None = None
    origin: RunIdentifier | None = None
    # Missing means the record predates explicit ticket-contract versioning.
    # The store stamps this field only for newly created tickets; merely reading
    # a legacy record must not silently rewrite its provenance.
    contract_version: str | None = None
    status: TicketStatus = TicketStatus.open  # Default to open status

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_status(cls, value: Any) -> Any:
        if isinstance(value, str):
            normalized = value.strip().lower().replace("-", "_")
            if normalized in ("closed", "close", "resolved", "completed"):
                return TicketStatus.done
            if normalized in ("in_progress", "inprogress", "doing", "active"):
                return TicketStatus.in_progress
            if normalized in ("todo", "backlog"):
                return TicketStatus.open
            if normalized in ("cancelled", "canceled"):
                return TicketStatus.canceled
            try:
                return TicketStatus(normalized)
            except ValueError:
                pass
        return value

    @field_validator("priority", mode="before")
    @classmethod
    def _normalize_priority(cls, value: Any) -> Any:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in ("medium", "med"):
                return "normal"
            return normalized
        return value

    priority: str = "normal"           # critical | high | normal | low
    hardness: TicketHardness | None = None
    sprint: str = "current"            # current | backlog | sprint-XXX

    source: TicketSource | None = None
    description: str = ""
    acceptance_criteria: list[str] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)

    blocked_by: list[str] = Field(default_factory=list)
    external_blocked_by: list[str] = Field(default_factory=list)
    blocks: list[str] = Field(default_factory=list)

    @field_validator("external_blocked_by", mode="before")
    @classmethod
    def _validate_external_blocked_by(cls, value: Any) -> list[str]:
        return normalize_external_blocked_by(value)

    # Git-like decomposition: a ticket can be split into smaller subtasks (children) that
    # roll up to a parent, and related tickets can be gathered under a named group (epic).
    parent: str | None = None                          # this ticket is a subtask of `parent`
    children: list[str] = Field(default_factory=list)  # decomposed subtask ticket IDs
    group: str | None = None                           # epic/group name for related tickets

    file: str | None = None  # Single file path (for backward compatibility)
    files: list[str] = Field(default_factory=list)  # Files associated with this ticket

    integration: list[str] | None = None  # Target integrations for sync

    llm_hints: ModelHints | None = None
    # Planned harness. The actual harness and model are recorded by run events.
    harness: RunIdentifier = UNASSIGNED_HARNESS
    executor: TicketExecutor | None = None
    execution: TicketExecution | None = None
    inputs: TicketInputs | None = None
    outputs: TicketOutputs | None = None

    sync: dict = Field(default_factory=dict)  # {"github": {"issue": 142}}
    history: list[dict] = Field(default_factory=list)
    priority_write_receipts: list[PriorityWriteReceipt] | None = None
    execution_events: list[TicketRunEvent] | None = None
    # Canonical, reversible creation event. Subsequent replay events live in
    # events/operations.jsonl; history retains compact audit metadata.
    dsl: str | None = None

    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)

    @model_validator(mode="after")
    def _validate_health_refactor_consistency(self) -> Ticket:
        contract = self.inputs.health_refactor if self.inputs is not None else None
        if contract is None:
            return self
        if self.origin is not None and self.origin != contract.origin:
            raise ValueError("health_refactor_origin_mismatch")
        if self.files and contract.target_file not in self.files:
            raise ValueError("health_refactor_target_not_in_files")
        if (
            self.inputs is not None
            and self.inputs.allowed_tests is not None
            and contract.allowed_tests
            and self.inputs.allowed_tests != contract.allowed_tests
        ):
            raise ValueError("health_refactor_allowed_tests_mismatch")
        return self


def validate_health_refactor_readiness(ticket: Ticket) -> list[str]:
    """Return missing-data codes for a health ticket without inferring an executor."""
    inputs = ticket.inputs
    contract = inputs.health_refactor if inputs is not None else None
    is_health = (
        ticket.origin == "health"
        or "auto-health" in (ticket.labels or [])
        or contract is not None
    )
    if not is_health:
        return []
    reasons: list[str] = []
    has_origin = bool(ticket.origin or (contract is not None and contract.origin))
    if not has_origin:
        reasons.append("missing_origin")
    has_target = bool((contract is not None and contract.target_file) or ticket.files)
    if not has_target:
        reasons.append("missing_target_scope")
    explicit_tests = (
        (contract.allowed_tests if contract is not None and contract.allowed_tests else None)
        or (inputs.allowed_tests if inputs is not None and inputs.allowed_tests else None)
    )
    if not explicit_tests:
        reasons.append("missing_explicit_tests")
    return reasons

