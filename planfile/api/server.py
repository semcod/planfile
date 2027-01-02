"""FastAPI server for planfile — REST + WebSocket + DSL API.

Run with: uvicorn planfile.api.server:app --reload
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from collections import deque
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from threading import BoundedSemaphore, RLock
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import yaml

if TYPE_CHECKING:
    from planfile import Planfile

try:
    from fastapi import (
        BackgroundTasks,
        Body,
        Depends,
        FastAPI,
        HTTPException,
        Query,
        Request,
        WebSocket,
        WebSocketDisconnect,
    )
    from fastapi.encoders import jsonable_encoder
    from fastapi.exceptions import RequestValidationError
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
    from pydantic import (
        AwareDatetime,
        BaseModel,
        ConfigDict,
        Field,
        StrictBool,
        StrictStr,
        StringConstraints,
        ValidationError,
        ValidationInfo,
        field_validator,
    )
except ImportError as exc:
    raise ImportError("FastAPI required: pip install 'fastapi[all]' uvicorn") from exc

from planfile import __version__
from planfile.api.standby import (
    MUTATING_HTTP_METHODS,
    READ_ONLY_RETRY_AFTER_SECONDS,
    evaluate_deep_readiness,
    evaluate_readiness,
    is_read_only_mode,
    maintenance_disabled_for_standby,
    read_only_rejection_payload,
)
from planfile.autonomous_intake import (
    AutonomousAdmissionError,
    StrictIntakeJsonError,
    strict_intake_json_loads,
)
from planfile.core.comparative_findings import ComparativeFindingProposal
from planfile.core.evidence_cursor import (
    MAX_CURSOR_SIZE,
    MAX_PAGE_SIZE,
    EvidenceCursorError,
    EvidencePage,
)
from planfile.core.models import (
    HealthRefactorContract,
    Ticket,
    TicketExecution,
    TicketExecutor,
    TicketInputs,
    TicketOutputs,
    TicketSource,
    TicketUriProcess,
)
from planfile.core.models.ticket import (
    RUN_EVENT_COLLECTION,
    UNASSIGNED_HARNESS,
    RunIdentifier,
    TicketHardness,
    TicketRunEvent,
)
from planfile.core.store import (
    EvidenceTargetMismatchError,
    ImmutableTerminalReopenError,
    PriorityWriteRequestConflictError,
    StoreLockTimeoutError,
    TicketIndexContentionError,
    TicketUpdatedAtConflictError,
)
from planfile.cross_store_deps import normalize_external_blocked_by
from planfile.delivery_plan_contracts import preflight_delivery_plan_payload
from planfile.runtime_context import (
    DEFAULT_CONFIG as DEFAULT_RUNTIME_CONFIG,
)
from planfile.runtime_context import (
    build_runtime_context,
    load_runtime_context_config,
)
from planfile.server_common import get_planfile
from planfile.version_identity import get_runtime_identity

_DEFAULT_GET_PLANFILE = get_planfile


@asynccontextmanager
async def lifespan(_: FastAPI):
    await _start_archive_maintenance()
    await _start_ticket_index_maintenance()
    await _start_planfile_watcher()
    try:
        yield
    finally:
        await _stop_planfile_watcher()
        await _stop_ticket_index_maintenance()
        await _stop_archive_maintenance()


app = FastAPI(
    title="planfile",
    description="Universal ticket standard — REST + WebSocket + DSL API",
    version=__version__,
    lifespan=lifespan,
)

API_CAPABILITIES = [
    "ticket.fail.expected_updated_at",
    "ticket.update.expected_updated_at",
    "ticket.update.priority_write_receipt.v1",
    "ticket.complete.expected_updated_at",
    "ticket.create.dag_relationships",
    "ticket.update.dag_relationships",
    "ticket.execution_events.append.v1",
    "ticket.evidence.metadata_cursor.v1",
    "ticket.evidence.expected_target.v1",
    "findings.comparative.admit",
    "ticket.store_lock_timeout.retryable_503",
    "ticket.discovery.current_scoped_pages",
    "ticket.list.label_filter",
    "autonomy.payload_validation.strict_v1",
    "delivery_plan.preflight.import_namespace_separation",
    "delivery_plan.placement.verified_targets_v2",
    "delivery_plan.bundle.multi_repo_v1",
    "store_identity.health.v1",
    "store_identity.transition_preflight.v1",
]


def _custom_openapi() -> dict[str, Any]:
    from fastapi.openapi.utils import get_openapi

    import planfile

    identity = get_runtime_identity(runtime_version=planfile.__version__)
    if app.openapi_schema and app.openapi_schema.get("info", {}).get("version") == planfile.__version__:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=planfile.__version__,
        description=app.description,
        routes=app.routes,
    )
    info = schema.setdefault("info", {})
    info["version"] = planfile.__version__
    info["x-planfile-source-identity"] = {
        "install_mode": identity["install_mode"],
        "source_sha": identity["source_sha"],
        "package_version": planfile.__version__,
        "version_identifies_active_deployment": False,
    }
    info["x-planfile-schema-versions"] = identity["schema_versions"]
    info["x-planfile-capabilities"] = list(API_CAPABILITIES)
    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = _custom_openapi


def _format_validation_errors(
    errors: Sequence[Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    details: list[dict[str, Any]] = []
    formatted: list[dict[str, Any]] = []
    for raw in errors:
        item = dict(jsonable_encoder(raw))
        loc = [part for part in (raw.get("loc") or ()) if part != "body"]
        field_path = ".".join(str(part) for part in loc)
        item["field_path"] = field_path
        details.append(item)
        formatted.append(
            {
                "field_path": field_path,
                "type": str(item.get("type") or "validation_error"),
                "message": str(item.get("msg") or "Validation failed"),
            }
        )
    return details, formatted


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(
    _: Request,
    exc: RequestValidationError,
):
    details, formatted = _format_validation_errors(exc.errors())
    return JSONResponse(
        status_code=422,
        content={
            "detail": details,
            "code": "payload_validation_failed",
            "errors": formatted,
        },
        headers=NO_STORE_HEADERS,
    )

STORE_LOCK_RETRY_AFTER_SECONDS = 5
DAG_FALLBACK_DEFAULT_MAX_BYTES = 2 * 1024 * 1024


def _dag_fallback_max_bytes() -> int:
    raw = os.environ.get("PLANFILE_DAG_FALLBACK_MAX_BYTES")
    if raw is None or not raw.strip():
        return DAG_FALLBACK_DEFAULT_MAX_BYTES
    try:
        return max(1024, int(raw))
    except ValueError:
        return DAG_FALLBACK_DEFAULT_MAX_BYTES


class DagValidationUnavailableError(RuntimeError):
    """Typed retryable refusal when DAG validation cannot verify an oversized stale index."""

    def __init__(self, reason: str, *, stage: str = "dag_validation") -> None:
        self.reason = str(reason)
        self.stage = str(stage)
        super().__init__(self.reason)


@app.exception_handler(ImmutableTerminalReopenError)
async def immutable_terminal_reopen_handler(
    _: Request,
    __: ImmutableTerminalReopenError,
):
    return JSONResponse(status_code=409, content={"detail": "immutable_terminal_reopen"})


@app.exception_handler(AutonomousAdmissionError)
async def autonomous_admission_handler(_: Request, exc: AutonomousAdmissionError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


async def _require_strict_intake_json(request: Request) -> None:
    """Refuse ambiguous JSON in a request that carries an autonomous intake document."""
    raw = await request.body()
    try:
        strict_intake_json_loads(raw)
    except StrictIntakeJsonError as exc:
        try:
            lenient = json.loads(raw)
        except (ValueError, RecursionError):
            return  # Not JSON at all: request validation reports it.
        inputs = lenient.get("inputs") if isinstance(lenient, dict) else None
        if b"autonomous_intake" in raw or (
            isinstance(inputs, dict) and inputs.get("autonomous_intake") is not None
        ):
            raise HTTPException(422, f"invalid_autonomous_intake_json: {exc}") from exc


@app.exception_handler(TicketUpdatedAtConflictError)
async def ticket_updated_at_conflict_handler(
    _: Request,
    __: TicketUpdatedAtConflictError,
):
    return JSONResponse(
        status_code=409,
        content={"detail": "ticket_updated_at_precondition_failed"},
        headers={
            **NO_STORE_HEADERS,
            "X-Planfile-Mutation-Stage": "canonical_write",
        },
    )


@app.exception_handler(StoreLockTimeoutError)
async def store_lock_timeout_handler(
    _: Request,
    __: StoreLockTimeoutError,
):
    return JSONResponse(
        status_code=503,
        content={
            "detail": "ticket_store_lock_timeout",
            "code": "ticket_store_lock_timeout",
            "retryable": True,
            "retry_after_seconds": STORE_LOCK_RETRY_AFTER_SECONDS,
        },
        headers={
            **NO_STORE_HEADERS,
            "Retry-After": str(STORE_LOCK_RETRY_AFTER_SECONDS),
            "X-Planfile-Mutation-Stage": "canonical_write",
        },
    )


@app.exception_handler(DagValidationUnavailableError)
async def dag_validation_unavailable_handler(
    _: Request,
    exc: DagValidationUnavailableError,
):
    return JSONResponse(
        status_code=503,
        content={
            "detail": "dag_validation_index_unavailable",
            "code": "dag_validation_index_unavailable",
            "stage": exc.stage,
            "reason": exc.reason,
            "retryable": True,
            "retry_after_seconds": STORE_LOCK_RETRY_AFTER_SECONDS,
        },
        headers={
            **NO_STORE_HEADERS,
            "Retry-After": str(STORE_LOCK_RETRY_AFTER_SECONDS),
            "X-Planfile-Mutation-Stage": exc.stage,
        },
    )


@app.exception_handler(TicketIndexContentionError)
async def ticket_index_contention_handler(
    _: Request,
    __: TicketIndexContentionError,
):
    return JSONResponse(
        status_code=503,
        content={
            "detail": "ticket_index_repair_pending",
            "code": "ticket_index_repair_pending",
            "retryable": True,
            "retry_after_seconds": STORE_LOCK_RETRY_AFTER_SECONDS,
        },
        headers={
            **NO_STORE_HEADERS,
            "Retry-After": str(STORE_LOCK_RETRY_AFTER_SECONDS),
        },
    )

_cors_origins = [
    origin.strip()
    for origin in os.environ.get("PLANFILE_CORS_ORIGINS", "").split(",")
    if origin.strip()
]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=[
            "X-Planfile-View",
            "X-Result-Count",
            "X-Total-Count",
            "X-Planfile-Recommended-Limit",
        ],
    )

NO_STORE_HEADERS = {"Cache-Control": "no-store, max-age=0"}


@app.middleware("http")
async def enforce_read_only_standby(request: Request, call_next):
    if is_read_only_mode() and request.method.upper() in MUTATING_HTTP_METHODS:
        return JSONResponse(
            status_code=503,
            content=read_only_rejection_payload(),
            headers={**NO_STORE_HEADERS, "Retry-After": str(READ_ONLY_RETRY_AFTER_SECONDS)},
        )
    response = await call_next(request)
    if request.url.path == "/health" and "X-Planfile-Store-Identity" not in response.headers:
        store_id = _safe_health_store_identity()
        if store_id:
            response.headers["X-Planfile-Store-Identity"] = store_id
    return response


# ── Schemas ────────────────────────────────────────────────────────────────────

TICKET_CREATE_SCHEMAS = frozenset({"planfile.ticket-create/v1", "planfile.ticket/v1"})
TICKET_UPDATE_SCHEMAS = frozenset({"planfile.ticket-update/v1", "planfile.ticket/v1"})
COMPARATIVE_ADMIT_REQUEST_SCHEMAS = frozenset(
    {
        "planfile.comparative-findings-admit-request/v1",
        "planfile.comparative-finding-admission/v1",
    }
)
_SECTION_MODEL_MAP: dict[str, type[BaseModel]] = {
    "executor": TicketExecutor,
    "execution": TicketExecution,
    "inputs": TicketInputs,
    "outputs": TicketOutputs,
    "source": TicketSource,
}


_NonEmptyDepId = Annotated[StrictStr, StringConstraints(min_length=1, pattern=r"\S")]


def _validate_section_unknown_keys(value: Any, info: ValidationInfo) -> Any:
    if not isinstance(value, dict) or not info.field_name:
        return value
    model_cls = _SECTION_MODEL_MAP.get(info.field_name)
    if model_cls is None:
        return value
    unknown = sorted(set(value) - set(model_cls.model_fields))
    if unknown:
        raise ValueError(
            f"Unknown field(s) in {info.field_name}: {', '.join(unknown)}"
        )
    if info.field_name == "inputs" and isinstance(value.get("uri_processes"), list):
        allowed_proc = set(TicketUriProcess.model_fields)
        for index, item in enumerate(value["uri_processes"]):
            if isinstance(item, dict):
                unknown_proc = sorted(set(item) - allowed_proc)
                if unknown_proc:
                    raise ValueError(
                        f"Unknown field(s) in inputs.uri_processes[{index}]: {', '.join(unknown_proc)}"
                    )
    if info.field_name == "inputs" and isinstance(value.get("health_refactor"), dict):
        allowed_hr = set(HealthRefactorContract.model_fields) | {"schema"}
        unknown_hr = sorted(set(value["health_refactor"]) - allowed_hr)
        if unknown_hr:
            raise ValueError(
                f"Unknown field(s) in inputs.health_refactor: {', '.join(unknown_hr)}"
            )
    return value


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: StrictStr | None = Field(default=None, alias="schema")
    name: StrictStr
    title: StrictStr | None = None
    origin: RunIdentifier | None = None
    priority: StrictStr = "normal"
    hardness: TicketHardness | None = None
    sprint: StrictStr = Field("current", pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    description: StrictStr = ""
    acceptance_criteria: list[StrictStr] = Field(default_factory=list)
    labels: list[StrictStr] = Field(default_factory=list)
    integration: list[StrictStr] | None = None
    auto_sync: StrictBool = True
    harness: RunIdentifier = UNASSIGNED_HARNESS
    blocked_by: list[_NonEmptyDepId] = Field(default_factory=list)
    external_blocked_by: list[_NonEmptyDepId] = Field(default_factory=list)
    blocks: list[_NonEmptyDepId] = Field(default_factory=list)
    parent: StrictStr | None = None
    children: list[_NonEmptyDepId] = Field(default_factory=list)
    group: StrictStr | None = None
    files: list[StrictStr] = Field(default_factory=list)
    sync: dict[str, Any] = Field(default_factory=dict)
    executor: TicketExecutor | None = None
    execution: TicketExecution | None = None
    inputs: TicketInputs | None = None
    outputs: TicketOutputs | None = None
    source: TicketSource | None = None
    dedupe_key: StrictStr | None = None

    @field_validator("schema_version")
    @classmethod
    def _validate_schema_version(cls, value: str | None) -> str | None:
        if value is not None and value not in TICKET_CREATE_SCHEMAS:
            raise ValueError(f"unsupported_schema_version:{value}")
        return value

    @field_validator("parent")
    @classmethod
    def _check_parent_id(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Empty parent ticket identifier")
        return value

    @field_validator("external_blocked_by", mode="before")
    @classmethod
    def _validate_external_blocked_by(cls, value: Any) -> list[str]:
        return normalize_external_blocked_by(value)

    @field_validator("executor", "execution", "inputs", "outputs", "source", mode="before")
    @classmethod
    def _check_sections(cls, value: Any, info: ValidationInfo) -> Any:
        return _validate_section_unknown_keys(value, info)


class TicketUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: StrictStr | None = Field(default=None, alias="schema")
    status: StrictStr | None = None
    priority: StrictStr | None = None
    hardness: TicketHardness | None = None
    name: StrictStr | None = None
    title: StrictStr | None = None
    origin: RunIdentifier | None = None
    description: StrictStr | None = None
    acceptance_criteria: list[StrictStr] | None = None
    labels: list[StrictStr] | None = None
    blocked_by: list[_NonEmptyDepId] | None = None
    external_blocked_by: list[_NonEmptyDepId] | None = None
    blocks: list[_NonEmptyDepId] | None = None
    parent: StrictStr | None = None
    children: list[_NonEmptyDepId] | None = None
    group: StrictStr | None = None
    files: list[StrictStr] | None = None
    sync: dict[str, Any] | None = None
    executor: TicketExecutor | None = None
    execution: TicketExecution | None = None
    inputs: TicketInputs | None = None
    outputs: TicketOutputs | None = None
    harness: RunIdentifier | None = None
    expected_updated_at: StrictStr | None = None
    reason: StrictStr | None = None
    actor: StrictStr | None = None

    @field_validator("schema_version")
    @classmethod
    def _validate_schema_version(cls, value: str | None) -> str | None:
        if value is not None and value not in TICKET_UPDATE_SCHEMAS:
            raise ValueError(f"unsupported_schema_version:{value}")
        return value

    @field_validator("parent")
    @classmethod
    def _check_parent_id(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Empty parent ticket identifier")
        return value

    @field_validator("external_blocked_by", mode="before")
    @classmethod
    def _validate_external_blocked_by(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        return normalize_external_blocked_by(value)

    @field_validator("executor", "execution", "inputs", "outputs", mode="before")
    @classmethod
    def _check_sections(cls, value: Any, info: ValidationInfo) -> Any:
        return _validate_section_unknown_keys(value, info)


class TicketUpdateIfCurrentRequest(TicketUpdate):
    expected_updated_at: StrictStr = Field(..., min_length=1, pattern=r"\S")
    request_id: StrictStr | None = Field(
        default=None, pattern=r"^[A-Za-z0-9._:/-]{1,128}$",
        description="Priority-only replay key, retained for the last 50 keyed writes on this ticket.",
    )


class TicketPriorityWriteReceiptResponse(BaseModel):
    request_id: StrictStr
    by: StrictStr
    native_revision: AwareDatetime


class TicketPriorityWriteResponse(BaseModel):
    ticket_id: StrictStr
    replayed: StrictBool
    receipt: TicketPriorityWriteReceiptResponse


class TicketConditionalWriteSnapshot(BaseModel):
    """Fields shared by legacy unkeyed ticket responses."""

    model_config = ConfigDict(extra="allow")

    id: StrictStr
    priority: StrictStr
    updated_at: AwareDatetime


class ComparativeFindingsAdmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: StrictStr = Field(
        default="planfile.comparative-findings-admit-request/v1",
        alias="schema",
    )
    findings: list[ComparativeFindingProposal]
    current_target_heads: dict[StrictStr, StrictStr] | None = None
    sprint: StrictStr = Field("current", pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    dry_run: StrictBool = False

    @field_validator("schema_version")
    @classmethod
    def _validate_schema_version(cls, value: str) -> str:
        if value not in COMPARATIVE_ADMIT_REQUEST_SCHEMAS:
            raise ValueError(f"unsupported_schema_version:{value}")
        return value


class EvidenceTarget(BaseModel):
    """The ticket that the writer observed; the same ID can exist in another store."""

    model_config = ConfigDict(extra="forbid")

    store_identity: StrictStr = Field(..., pattern=r"^[0-9a-f]{16}$")
    name: StrictStr = Field(..., min_length=1)
    repository: StrictStr | None = Field(None, min_length=3, max_length=256)


class TicketEvidenceAppendRequest(BaseModel):
    """Atomic, retry-safe evidence append.

    ``idempotency_key`` identifies the external effect, not the HTTP attempt.
    Retrying the same request after a client timeout therefore cannot duplicate
    evidence, notes or artifact references.
    """

    model_config = ConfigDict(extra="forbid")

    idempotency_key: StrictStr = Field(..., min_length=1, max_length=240)
    collection: StrictStr = Field("evidence", pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    evidence: dict[str, Any]
    notes: list[StrictStr] = Field(default_factory=list)
    artifacts: list[StrictStr] = Field(default_factory=list)
    actor: StrictStr = Field(..., min_length=1, max_length=240)
    reason: StrictStr = Field(..., min_length=1, max_length=2000)
    expected_updated_at: StrictStr | None = None
    expected_target: EvidenceTarget | None = None


class SprintCreate(BaseModel):
    id: str | None = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    name: str
    length_days: int = 14
    objectives: list[str] = Field(default_factory=list)


VOICE_DIGEST_TEXT_MAX_LENGTH = 1000


class VoiceSprintDigestResponse(BaseModel):
    sprint: str
    total_tickets: int
    done_tickets: int
    in_progress_tickets: int
    blocked_tickets: int
    todo_tickets: int
    summary_text: str = Field(..., max_length=VOICE_DIGEST_TEXT_MAX_LENGTH)
    tts_text: str = Field(..., max_length=VOICE_DIGEST_TEXT_MAX_LENGTH)


class DSLRequest(BaseModel):
    command: str
    project_path: str = "."


class QueryRequest(BaseModel):
    query: str
    project_path: str = "."
    allow_llm_fallback: bool = True


class DSLResponse(BaseModel):
    ok: bool
    command: dict
    data: Any = None
    error: str | None = None
    message: str | None = None
    source_layer: str | None = "direct_dsl"


class AssistantActionRequest(BaseModel):
    action: str
    name: str | None = None
    title: str | None = None
    ticket_id: str | None = None
    status: str | None = None
    priority: str | None = "normal"
    sprint: str | None = "current"
    reason: str | None = None
    project_path: str = "."


class YAMLPatchRequest(BaseModel):
    path: str
    value: Any


class TicketClaimRequest(BaseModel):
    assigned_to: str | None = None
    lease_seconds: int | None = None
    run_id: str | None = None
    idempotency_key: str | None = None
    expected_revision: str | None = None
    reason: str | None = None
    actor: str | None = None


class TicketReadBackVerifyRequest(BaseModel):
    run_id: str | None = None
    verified: bool = True


class TicketCompleteRequest(BaseModel):
    note: str | None = None
    result: Any = None
    artifacts: list[str] = Field(default_factory=list)
    completion_receipt: dict[str, Any] | None = None
    reason: str | None = None
    actor: str | None = None


class TicketCompleteIfCurrentRequest(TicketCompleteRequest):
    expected_updated_at: str = Field(..., min_length=1, pattern=r"\S")


class TicketFailRequest(BaseModel):
    error: str
    reason: str | None = None
    actor: str | None = None
    expected_updated_at: str | None = None


class TicketFailIfCurrentRequest(TicketFailRequest):
    expected_updated_at: str


class TicketInputRequest(BaseModel):
    prompt: str
    env_keys: list[str] = Field(default_factory=list)
    reason: str | None = None
    actor: str | None = None


class TicketResponseRequest(BaseModel):
    note: str
    # Omitted keeps the API's backwards-compatible READY transition. The GUI
    # sends null explicitly when the operator chooses "keep current status".
    next_state: Literal["ready", "in_progress"] | None = "ready"
    actor: str = "founder"
    reason: str | None = None
    delegate_to: str | None = None
    delegate_kind: Literal["human", "bot"] | None = None


class TestEventRequest(BaseModel):
    queue: str = "default"
    message: str = "Synthetic dashboard error event"
    state: str = "failed"


class ManagementEventRequest(BaseModel):
    source: str = "koru"
    tool: str = "koru"
    action: str
    ticket_id: str | None = None
    status: str = "info"
    message: str = ""
    queue: str = "default"
    level: str = "info"
    actor: str | None = None
    correlation_id: str | None = None
    causation_id: str | None = None
    receipt_ref: str | None = None
    reason: str | None = None
    decision: str | None = None
    outcome: str | None = None
    error: str | None = None
    idempotency_key: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class RuntimeContextConfigRequest(BaseModel):
    enabled: dict[str, bool] = Field(default_factory=dict)
    overrides: dict[str, Any] = Field(default_factory=dict)


class ConfigurationUpdateRequest(BaseModel):
    changes: dict[str, Any]
    mode: Literal["apply", "dry-run"] = "apply"
    actor: str = "rest"
    reason: str = ""
    expected_revision: str | None = None


COMPLETION_RECEIPT_SCHEMA = "subactor.completion-receipt.v1"
PROCESS_ENVELOPE_SCHEMA = "subactor.process-envelope.v2"


def _is_enveloped(labels, manifest) -> bool:
    return (
        "process-envelope:v2" in set(labels or [])
        or (isinstance(manifest, dict) and manifest.get("schema") == PROCESS_ENVELOPE_SCHEMA)
    )


def _requires_completion_receipt(ticket) -> bool:
    return _is_enveloped(ticket.labels, ticket.inputs.process_manifest if ticket.inputs else None)


def _guard_envelope_removal(current, updates: dict[str, Any]) -> None:
    """Keep a generic update from releasing a ticket from its process envelope.

    ``updates`` are the values about to be stored. Correcting the manifest is
    allowed; without this rule one update could drop the envelope and the next
    one close the ticket without a receipt.
    """
    if not _requires_completion_receipt(current):
        return
    labels = updates["labels"] if updates.get("labels") is not None else current.labels
    manifest = current.inputs.process_manifest if current.inputs else None
    if updates.get("inputs") is not None:
        inputs = updates["inputs"]
        manifest = inputs.get("process_manifest") if isinstance(inputs, dict) else None
    if not _is_enveloped(labels, manifest):
        raise HTTPException(409, "process_envelope_removal_refused")


def _guard_governed_completion(current, status, outputs: TicketOutputs | None = None) -> None:
    """Hold every generic update to the receipt rule of ``/complete``.

    The receipt may arrive with the update or already be stored. Aliases such
    as ``closed`` count as done, exactly as the ticket model normalizes them.
    """
    if status is None or Ticket._normalize_status(status) != "done":
        return
    if current.status == "done" or not _requires_completion_receipt(current):
        return
    source = current.outputs
    if outputs is not None and "completion_receipt" in outputs.model_fields_set:
        source = outputs
    _validate_completion_receipt(source.completion_receipt if source else None, current.id)


def _guard_command_update(pf, ticket_id: str, updates: dict[str, Any]) -> None:
    current = pf.get_ticket(ticket_id, repair_index=False)
    if current:
        _guard_governed_completion(current, updates.get("status"))
        _guard_envelope_removal(current, updates)


def _require_governed_history_metadata(ticket, actor: str | None, reason: str | None) -> None:
    if not _requires_completion_receipt(ticket):
        return
    if not str(actor or "").strip():
        raise HTTPException(422, "history_actor_required")
    if not str(reason or "").strip():
        raise HTTPException(422, "history_reason_required")


def _validate_process_envelope(
    labels: list[str] | None,
    inputs: TicketInputs | None,
    *,
    require_for_legacy: bool = True,
) -> None:
    label_set = set(labels or [])
    manifest = inputs.process_manifest if inputs else None
    governed = "process-envelope:v2" in label_set or (
        isinstance(manifest, dict) and manifest.get("schema") == PROCESS_ENVELOPE_SCHEMA
    )
    if not governed:
        if require_for_legacy and os.environ.get("PLANFILE_REQUIRE_PROCESS_ENVELOPE", "").strip().lower() in {"1", "true", "yes", "on"}:
            raise HTTPException(422, "process_envelope_required")
        return
    if not isinstance(manifest, dict) or manifest.get("schema") != PROCESS_ENVELOPE_SCHEMA:
        raise HTTPException(422, "process_envelope_required")
    if not str(manifest.get("reason") or "").strip():
        raise HTTPException(422, "process_reason_required")
    if not str(manifest.get("requested_by") or "").strip():
        raise HTTPException(422, "process_requested_by_required")
    definitions = manifest.get("definitions")
    if not isinstance(definitions, dict):
        raise HTTPException(422, "process_definitions_required")
    missing = [kind for kind in ("aql", "eql", "oql", "uri") if not isinstance(definitions.get(kind), list) or not definitions[kind]]
    if missing:
        raise HTTPException(422, f"process_definitions_incomplete:{','.join(missing)}")
    declared = {str(item.get("uri")) for item in definitions["uri"] if isinstance(item, dict) and item.get("uri")}
    supplied = {str(item.uri) for item in (inputs.uri_processes if inputs else [])}
    if not declared or declared != supplied:
        raise HTTPException(422, "process_uri_inputs_mismatch")


def _validate_completion_receipt(receipt: dict[str, Any] | None, ticket_id: str) -> None:
    if not isinstance(receipt, dict):
        raise HTTPException(409, "completion_receipt_required")
    if receipt.get("schema") != COMPLETION_RECEIPT_SCHEMA:
        raise HTTPException(422, "completion_receipt_schema_invalid")
    if str(receipt.get("ticket_id") or "") != ticket_id:
        raise HTTPException(422, "completion_receipt_ticket_mismatch")
    if receipt.get("outcome") != "succeeded":
        raise HTTPException(422, "completion_outcome_invalid")
    if not str(receipt.get("actor") or "").strip():
        raise HTTPException(422, "completion_actor_required")
    if not str(receipt.get("reason") or "").strip():
        raise HTTPException(422, "completion_reason_required")
    assertions = receipt.get("eql")
    if not isinstance(assertions, list) or not assertions:
        raise HTTPException(422, "completion_eql_required")
    if any(not isinstance(item, dict) or item.get("passed") is not True for item in assertions):
        raise HTTPException(409, "completion_eql_failed")


# ── Tickets ────────────────────────────────────────────────────────────────────

_TICKET_LIST_RESPONSE_CACHE: dict[tuple, tuple[bytes, int, int]] = {}
_TICKET_LIST_RESPONSE_CACHE_LIMIT = 4
_TICKET_LIST_RESPONSE_CACHE_LOCK = RLock()
_TICKET_LIST_RESPONSE_BUILD_LOCKS = {
    workload: tuple(RLock() for _ in range(32))
    for workload in ("full", "operational", "summary", "archive-operational")
}
_TICKET_ARCHIVE_OPERATIONAL_BUILD_SLOTS = BoundedSemaphore(4)
_TICKET_LIST_LATEST: dict[tuple, tuple[float, bytes, int, int]] = {}
_TICKET_LIST_LATEST_STALE_KEYS: set[tuple] = set()
_TICKET_LIST_RESPONSE_CACHE_DEFAULT_BYTES = 256 * 1024 * 1024
_TICKET_LIST_RESPONSE_CACHE_MIN_BYTES = 1024 * 1024
_TICKET_LIST_RESPONSE_CACHE_MAX_BYTES = 512 * 1024 * 1024
_TICKET_LIST_RESPONSE_DEFAULT_MAX_BYTES = 64 * 1024 * 1024
_TICKET_LIST_RESPONSE_MIN_MAX_BYTES = 1024 * 1024
_TICKET_LIST_RESPONSE_MAX_MAX_BYTES = 512 * 1024 * 1024
_DASHBOARD_STALE_WINDOW_SECONDS = 30.0
# A repair on the production store (about 22k tickets, 517 MB) takes 5-9 minutes, so a
# five-minute window expires in the middle of it: the projection is still a coherent
# last-known-good snapshot, yet machine callers were answered with 503 and clients saw an
# API that flapped on every write. The window stays bounded - a permanently broken index
# must still fail closed, and `require_fresh` never accepts stale data - but it now covers
# a real repair rather than a guess at one.
_INDEX_REPAIR_STALE_WINDOW_SECONDS = 3600.0
_SPRINT_SUMMARY_CACHE: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
_SPRINT_SUMMARY_CACHE_LOCK = RLock()


def _ticket_snapshot_signature(pf, sprint: str) -> tuple:
    if pf.store.ticket_index_enabled():
        return pf.store._cached_ticket_index_signature()
    return pf.store.sprint_signature(sprint), pf.store._evidence_revision()


def _identity_headers(pf) -> dict[str, str]:
    from planfile.core.claim_receipts import authoritative_repository, authoritative_store_identity

    headers = {"X-Planfile-Store-Identity": authoritative_store_identity(pf.store)}
    repo = authoritative_repository(pf.store)
    if repo:
        headers["X-Planfile-Repository"] = repo
    return headers


def _enrich_payload_list(pf, payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from planfile.core.claim_receipts import ClaimReceiptLedger, enrich_ticket_payload

    claims_map = ClaimReceiptLedger(pf.store).read_claims_map()
    return [enrich_ticket_payload(item, pf.store, ledger_claims=claims_map) for item in payload]


def _ticket_operational_payload(ticket) -> dict[str, Any]:
    """Return the bounded ticket contract required by queue controllers.

    The full ticket remains available through the default list view and the
    single-ticket endpoint. Operational consumers need lifecycle state,
    dependencies and the executable process contract, but not an ever-growing
    journal of history, human notes or artifact references on every poll.
    """
    payload = (
        ticket.model_dump(mode="json", exclude_none=True)
        if hasattr(ticket, "model_dump")
        else dict(ticket)
    )
    for field in ("history", "dsl", "file", "files", "integration", "llm_hints", "sync"):
        payload.pop(field, None)
    source = payload.get("source")
    if isinstance(source, dict):
        source.pop("context", None)
        if not source:
            payload.pop("source", None)
    outputs = payload.get("outputs")
    if isinstance(outputs, dict):
        outputs.pop("notes", None)
        outputs.pop("artifacts", None)
        if not outputs:
            payload.pop("outputs", None)
    return payload


def _ticket_summary_payload(ticket) -> dict[str, Any]:
    """Return only fields needed to render and filter a ticket queue."""
    return ticket.model_dump(
        mode="json",
        exclude_none=True,
        include={
            "id",
            "name",
            "contract_version",
            "status",
            "priority",
            "sprint",
            "labels",
            "blocked_by",
            "external_blocked_by",
            "blocks",
            "parent",
            "children",
            "group",
            "executor",
            "execution",
            "created_at",
            "updated_at",
        },
    )


def _ticket_list_response_cache_byte_limit() -> int:
    try:
        configured = int(
            os.environ.get(
                "PLANFILE_TICKET_RESPONSE_CACHE_MAX_BYTES",
                _TICKET_LIST_RESPONSE_CACHE_DEFAULT_BYTES,
            )
        )
    except (TypeError, ValueError):
        configured = _TICKET_LIST_RESPONSE_CACHE_DEFAULT_BYTES
    return max(
        _TICKET_LIST_RESPONSE_CACHE_MIN_BYTES,
        min(configured, _TICKET_LIST_RESPONSE_CACHE_MAX_BYTES),
    )


def _ticket_list_response_byte_limit() -> int:
    try:
        configured = int(
            os.environ.get(
                "PLANFILE_TICKET_RESPONSE_MAX_BYTES",
                _TICKET_LIST_RESPONSE_DEFAULT_MAX_BYTES,
            )
        )
    except (TypeError, ValueError):
        configured = _TICKET_LIST_RESPONSE_DEFAULT_MAX_BYTES
    return max(
        _TICKET_LIST_RESPONSE_MIN_MAX_BYTES,
        min(configured, _TICKET_LIST_RESPONSE_MAX_MAX_BYTES),
    )


def _ticket_list_response_cached_bytes() -> int:
    """Count retained response bodies once even when latest shares the object."""
    bodies: dict[int, bytes] = {}
    for body, _, _ in _TICKET_LIST_RESPONSE_CACHE.values():
        bodies[id(body)] = body
    for _, body, _, _ in _TICKET_LIST_LATEST.values():
        bodies[id(body)] = body
    return sum(len(body) for body in bodies.values())


def _ticket_list_response_build_lock(query_key: tuple) -> RLock:
    """Coalesce identical cache misses without blocking unrelated queue views."""
    _, sprint, filters, _, limit, view = query_key
    workload = (
        "archive-operational"
        if _ticket_list_is_heavy_archive(
            sprint=sprint,
            filters=filters,
            limit=limit,
            view=view,
        )
        else str(view)
    )
    locks = _TICKET_LIST_RESPONSE_BUILD_LOCKS[workload]
    return locks[hash(query_key) % len(locks)]


def _ticket_list_is_heavy_archive(
    *,
    sprint: str,
    filters,
    limit: int | None,
    view: str,
) -> bool:
    if filters:
        return False
    if limit is not None and limit < 250:
        return False
    return view == "operational" or (sprint == "all" and view == "full")


@contextmanager
def _ticket_list_workload_slot(
    *,
    sprint: str,
    filters: dict,
    limit: int | None,
    view: Literal["full", "operational", "summary"],
):
    """Bound CPU-heavy archive projections while reserving queue-read capacity."""
    if _ticket_list_is_heavy_archive(
        sprint=sprint,
        filters=filters,
        limit=limit,
        view=view,
    ):
        with _TICKET_ARCHIVE_OPERATIONAL_BUILD_SLOTS:
            yield
        return
    yield


def _evict_ticket_list_cache_locked(*, byte_limit: int, incoming_bytes: int) -> None:
    """Evict oldest cached ticket list projections incrementally to stay bounded."""
    while _TICKET_LIST_RESPONSE_CACHE and (
        len(_TICKET_LIST_RESPONSE_CACHE) >= _TICKET_LIST_RESPONSE_CACHE_LIMIT
        or _ticket_list_response_cached_bytes() + incoming_bytes > byte_limit
    ):
        oldest_key = next(iter(_TICKET_LIST_RESPONSE_CACHE))
        _TICKET_LIST_RESPONSE_CACHE.pop(oldest_key, None)
        evicted_query = oldest_key[:-1]
        _TICKET_LIST_LATEST.pop(evicted_query, None)
        _TICKET_LIST_LATEST_STALE_KEYS.discard(evicted_query)
    while _TICKET_LIST_LATEST and (
        len(_TICKET_LIST_LATEST) >= _TICKET_LIST_RESPONSE_CACHE_LIMIT
        or _ticket_list_response_cached_bytes() + incoming_bytes > byte_limit
    ):
        oldest_query = next(iter(_TICKET_LIST_LATEST))
        _TICKET_LIST_LATEST.pop(oldest_query, None)
        _TICKET_LIST_LATEST_STALE_KEYS.discard(oldest_query)


def _cache_ticket_list_response(
    *,
    query_key: tuple,
    versioned_key: tuple,
    body: bytes,
    total: int,
    count: int,
) -> None:
    """Retain only bounded ticket projections; full archives can be hundreds of MB."""
    with _TICKET_LIST_RESPONSE_CACHE_LOCK:
        for existing_key in tuple(_TICKET_LIST_RESPONSE_CACHE):
            if existing_key[:-1] == query_key:
                _TICKET_LIST_RESPONSE_CACHE.pop(existing_key, None)
        _TICKET_LIST_LATEST.pop(query_key, None)
        _TICKET_LIST_LATEST_STALE_KEYS.discard(query_key)

        byte_limit = _ticket_list_response_cache_byte_limit()
        if len(body) > byte_limit:
            return
        _evict_ticket_list_cache_locked(byte_limit=byte_limit, incoming_bytes=len(body))
        _TICKET_LIST_RESPONSE_CACHE[versioned_key] = (body, total, count)
        _TICKET_LIST_LATEST[query_key] = (time.monotonic(), body, total, count)


def _cache_stale_latest_response(
    *,
    query_key: tuple,
    body: bytes,
    total: int,
    count: int,
) -> None:
    """Record a bounded stale snapshot in _TICKET_LIST_LATEST for repeated repair polls."""
    with _TICKET_LIST_RESPONSE_CACHE_LOCK:
        _TICKET_LIST_LATEST.pop(query_key, None)
        _TICKET_LIST_LATEST_STALE_KEYS.discard(query_key)
        byte_limit = _ticket_list_response_cache_byte_limit()
        if len(body) > byte_limit:
            return
        _evict_ticket_list_cache_locked(byte_limit=byte_limit, incoming_bytes=len(body))
        _TICKET_LIST_LATEST[query_key] = (time.monotonic(), body, total, count)
        _TICKET_LIST_LATEST_STALE_KEYS.add(query_key)


def _oversized_ticket_response(
    *,
    estimated_bytes: int,
    response_limit: int,
    total: int,
    count: int,
    offset: int,
    view: str,
) -> JSONResponse | None:
    if estimated_bytes <= response_limit:
        return None
    requested_rows = max(1, count)
    recommended_limit = max(
        1,
        min(1000, int(requested_rows * response_limit / estimated_bytes)),
    )
    return JSONResponse(
        status_code=413,
        content={
            "detail": "ticket_response_too_large",
            "estimated_bytes": estimated_bytes,
            "max_bytes": response_limit,
            "recommended_limit": recommended_limit,
            "offset": offset,
        },
        headers={
            **NO_STORE_HEADERS,
            "X-Planfile-View": view,
            "X-Total-Count": str(total),
            "X-Result-Count": str(count),
            "X-Planfile-Recommended-Limit": str(recommended_limit),
        },
    )


def _durable_filters(filters: dict[str, Any]) -> dict[str, Any]:
    durable = dict(filters)
    if "label" in durable:
        label_value = durable.pop("label")
        existing = durable.get("labels")
        if existing is None:
            durable["labels"] = [label_value]
        elif isinstance(existing, list):
            durable["labels"] = [*existing, label_value]
        else:
            durable["labels"] = [existing, label_value]
    return durable


def _durable_ticket_page_payload(
    pf,
    *,
    sprint: str,
    filters: dict[str, Any],
    offset: int,
    limit: int | None,
    view: Literal["full", "operational", "summary"],
) -> tuple[list[dict[str, Any]], int, int]:
    """Stream durable ticket records without populating store._ticket_model_cache."""
    durable_filters = _durable_filters(filters)
    store = getattr(pf, "store", None)
    default_list_tickets = getattr(type(pf), "list_tickets", None)
    instance_list_tickets = getattr(pf, "__dict__", {}).get("list_tickets")
    has_custom_list_tickets = instance_list_tickets is not None and (
        getattr(instance_list_tickets, "__func__", None) is not default_list_tickets
    )
    if (
        has_custom_list_tickets
        or store is None
        or not callable(getattr(store, "ticket_records", None))
        or not callable(getattr(store, "_ticket_from_data", None))
    ):
        tickets = pf.list_tickets(sprint=sprint, **durable_filters)
        total = len(tickets)
        tickets = tickets[offset:] if limit is None else tickets[offset : offset + limit]
        count = len(tickets)
        payload = [
            _ticket_operational_payload(ticket) if view == "operational"
            else _ticket_summary_payload(ticket) if view == "summary"
            else ticket.model_dump(mode="json", exclude_none=True)
            for ticket in tickets
        ]
        return payload, total, count

    page_models: list[Ticket] = []
    total = 0
    end = None if limit is None else offset + limit
    if not durable_filters:
        for record in store.ticket_records(sprint=sprint):
            if "id" not in record:
                continue
            index = total
            total += 1
            if index < offset or (end is not None and index >= end):
                continue
            ticket = store._ticket_from_data(record)
            if ticket is not None:
                page_models.append(ticket)
    else:
        for record in store.ticket_records(sprint=sprint):
            ticket = store._ticket_from_data(record)
            if ticket is None or not store._apply_filters([ticket], **durable_filters):
                continue
            index = total
            total += 1
            if index >= offset and (end is None or index < end):
                page_models.append(ticket)
    count = len(page_models)
    payload = [
        _ticket_operational_payload(ticket) if view == "operational"
        else _ticket_summary_payload(ticket) if view == "summary"
        else ticket.model_dump(mode="json", exclude_none=True)
        for ticket in page_models
    ]
    return payload, total, count


def _ticket_list_headers(
    *,
    view: str,
    total: int,
    count: int,
    filters: dict[str, Any] | None = None,
    identity: dict[str, str] | None = None,
    stale: bool = False,
) -> dict[str, str]:
    headers = {
        **NO_STORE_HEADERS,
        **(identity or {}),
        "X-Planfile-View": view,
        "X-Total-Count": str(total),
        "X-Result-Count": str(count),
    }
    if stale:
        headers["X-Planfile-Index-State"] = "stale"
    label_filter = (filters or {}).get("label")
    if label_filter:
        headers["X-Planfile-Label-Filter"] = str(label_filter)
    return headers


def _bounded_stale_index_response(
    pf,
    *,
    sprint: str,
    filters: dict,
    offset: int,
    limit: int | None,
    view: Literal["full", "operational", "summary"],
    allow_unbounded_summary: bool = False,
    require_fresh: bool = False,
    query_key: tuple | None = None,
) -> Response | None:
    """Serve a recent, coherent projection while its source index is repaired."""
    if require_fresh:
        # The caller asked for freshness, not for availability: a marked-stale body is
        # still stale data, so it must fall through to the explicit 503 instead.
        return None
    archive_queue = sprint == "all" and limit is not None
    operational_bounded = view == "operational" and limit is not None
    legacy_summary = allow_unbounded_summary and view == "summary"
    if view == "full" or not (archive_queue or operational_bounded or legacy_summary):
        return None
    index = pf.store._sqlite_ticket_index()
    if not index.has_fresh_snapshot(_INDEX_REPAIR_STALE_WINDOW_SECONDS):
        return None
    try:
        if view == "summary":
            payload, total = index.list_summaries(
                sprint=sprint,
                filters=filters,
                offset=offset,
                limit=limit,
            )
        elif view == "operational":
            body, total, count = index.render_operational_payloads(
                sprint=sprint,
                filters=filters,
                offset=offset,
                limit=limit,
            )
            payload = None
        else:
            payload, total = index.list_payloads(
                sprint=sprint,
                filters=filters,
                offset=offset,
                limit=limit,
            )
    except (json.JSONDecodeError, OSError, sqlite3.DatabaseError):
        return None
    if view != "operational":
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        result_count = len(payload)
    else:
        result_count = count
        oversized = _oversized_ticket_response(
            estimated_bytes=len(body),
            response_limit=_ticket_list_response_byte_limit(),
            total=total,
            count=result_count,
            offset=offset,
            view=view,
        )
        if oversized is not None:
            return oversized
    if query_key is not None:
        _cache_stale_latest_response(
            query_key=query_key,
            body=body,
            total=total,
            count=result_count,
        )
    return Response(
        content=body,
        media_type="application/json",
        headers=_ticket_list_headers(
            view=view, total=total, count=result_count, filters=filters, stale=True,
        ),
    )


def _ticket_list_response(
    pf,
    *,
    sprint: str,
    filters: dict,
    offset: int,
    limit: int | None,
    view: Literal["full", "operational", "summary"] = "full",
    allow_stale: bool = False,
    allow_index_stale: bool = False,
    require_fresh: bool = False,
) -> Response:
    # FastAPI runs this sync endpoint in a worker pool. Serialize cache misses so
    # a burst of websocket-driven dashboard refreshes builds one 5+ MB response,
    # not one copy per browser tab.
    query_key = (str(pf.store.project_dir), sprint, tuple(sorted(filters.items())), offset, limit, view)
    with _ticket_list_response_build_lock(query_key), _ticket_list_workload_slot(
        sprint=sprint,
        filters=filters,
        limit=limit,
        view=view,
    ):
        with _TICKET_LIST_RESPONSE_CACHE_LOCK:
            latest = _TICKET_LIST_LATEST.get(query_key)
            latest_is_stale = query_key in _TICKET_LIST_LATEST_STALE_KEYS
        if (
            allow_stale
            and not require_fresh
            and latest is not None
            and time.monotonic() - latest[0] < _DASHBOARD_STALE_WINDOW_SECONDS
        ):
            _, body, total, count = latest
            return Response(
                content=body,
                media_type="application/json",
                headers=_ticket_list_headers(
                    view=view,
                    total=total,
                    count=count,
                    filters=filters,
                    identity=_identity_headers(pf),
                    stale=latest_is_stale,
                ),
            )
        signature = _ticket_snapshot_signature(pf, sprint)
        key = query_key + (signature,)
        cached = None
        if not require_fresh:
            with _TICKET_LIST_RESPONSE_CACHE_LOCK:
                cached = _TICKET_LIST_RESPONSE_CACHE.get(key)
        if cached is not None:
            body, total, count = cached
        else:
            body = None
            use_durable_sources = not pf.store.ticket_index_enabled()
            if not use_durable_sources:
                try:
                    if view == "summary":
                        payload, total = pf.store.indexed_ticket_summaries(
                            sprint=sprint,
                            filters=filters,
                            offset=offset,
                            limit=limit,
                            repair=False,
                            signature=signature,
                        )
                        count = len(payload)
                    elif view == "full":
                        total, count, estimated_bytes = pf.store.indexed_ticket_json_metrics(
                            sprint=sprint,
                            filters=filters,
                            offset=offset,
                            limit=limit,
                            repair=False,
                            signature=signature,
                        )
                        oversized = _oversized_ticket_response(
                            estimated_bytes=estimated_bytes,
                            response_limit=_ticket_list_response_byte_limit(),
                            total=total,
                            count=count,
                            offset=offset,
                            view=view,
                        )
                        if oversized is not None:
                            return oversized
                        body, total, count = pf.store.indexed_ticket_json_response(
                            sprint=sprint,
                            filters=filters,
                            offset=offset,
                            limit=limit,
                            repair=False,
                            signature=signature,
                        )
                    elif view == "operational":
                        body, total, count = pf.store.indexed_ticket_operational_response(
                            sprint=sprint,
                            filters=filters,
                            offset=offset,
                            limit=limit,
                            repair=False,
                            signature=signature,
                        )
                        oversized = _oversized_ticket_response(
                            estimated_bytes=len(body),
                            response_limit=_ticket_list_response_byte_limit(),
                            total=total,
                            count=count,
                            offset=offset,
                            view=view,
                        )
                        if oversized is not None:
                            return oversized
                    else:
                        payload, total = pf.store.indexed_ticket_payloads(
                            sprint=sprint,
                            filters=filters,
                            offset=offset,
                            limit=limit,
                            repair=False,
                            signature=signature,
                        )
                        count = len(payload)
                except (TicketIndexContentionError, StoreLockTimeoutError):
                    if (
                        not require_fresh
                        and latest is not None
                        and time.monotonic() - latest[0]
                        < _INDEX_REPAIR_STALE_WINDOW_SECONDS
                    ):
                        _, stale_body, stale_total, stale_count = latest
                        return Response(
                            content=stale_body,
                            media_type="application/json",
                            headers=_ticket_list_headers(
                                view=view,
                                total=stale_total,
                                count=stale_count,
                                filters=filters,
                                identity=_identity_headers(pf),
                                stale=True,
                            ),
                        )
                    stale_index_response = _bounded_stale_index_response(
                        pf,
                        sprint=sprint,
                        filters=filters,
                        offset=offset,
                        limit=limit,
                        view=view,
                        allow_unbounded_summary=allow_stale or allow_index_stale,
                        require_fresh=require_fresh,
                        query_key=query_key,
                    )
                    if stale_index_response is not None:
                        return stale_index_response
                    if (
                        require_fresh
                        or view == "full"
                        or sprint == "all"
                        or (view == "operational" and pf.store.ticket_index_enabled())
                    ):
                        return JSONResponse(
                            status_code=503,
                            content={"detail": "ticket_index_repair_pending"},
                            headers={**NO_STORE_HEADERS, "Retry-After": "5"},
                        )
                    use_durable_sources = True
            if use_durable_sources:
                payload, total, count = _durable_ticket_page_payload(
                    pf,
                    sprint=sprint,
                    filters=filters,
                    offset=offset,
                    limit=limit,
                    view=view,
                )
            if body is None:
                payload = _enrich_payload_list(pf, payload)
                body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                if view == "operational":
                    oversized = _oversized_ticket_response(
                        estimated_bytes=len(body),
                        response_limit=_ticket_list_response_byte_limit(),
                        total=total,
                        count=count,
                        offset=offset,
                        view=view,
                    )
                    if oversized is not None:
                        return oversized
            elif len(body) <= 1_048_576:
                decoded = json.loads(body)
                if isinstance(decoded, list):
                    body = json.dumps(
                        _enrich_payload_list(pf, decoded),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode("utf-8")
            # SQLite reads are transactionally coherent and version-keyed. The
            # durable-file fallback still needs a second source check because it
            # can span multiple independently replaced YAML files.
            if pf.store.ticket_index_enabled() or signature == _ticket_snapshot_signature(pf, sprint):
                _cache_ticket_list_response(
                    query_key=query_key,
                    versioned_key=key,
                    body=body,
                    total=total,
                    count=count,
                )
    return Response(
        content=body,
        media_type="application/json",
        headers=_ticket_list_headers(
            view=view,
            total=total,
            count=count,
            filters=filters,
            identity=_identity_headers(pf),
        ),
    )

@app.get("/tickets", tags=["tickets"])
def list_tickets(
    request: Request,
    response: Response,
    sprint: str = Query("current", pattern=r"^(?:all|[A-Za-z0-9][A-Za-z0-9_-]{0,127})$"),
    status: str | None = Query(None),
    priority: str | None = Query(None),
    source: str | None = Query(None),
    label: str | None = Query(None, min_length=1, max_length=240),
    offset: int = Query(0, ge=0),
    limit: int | None = Query(None, ge=1, le=5000),
    view: Literal["full", "operational", "summary"] = Query("full"),
    require_fresh: bool = Query(False),
):
    response.headers.update(NO_STORE_HEADERS)
    pf = get_planfile()
    filters: dict = {}
    if status:
        filters["status"] = status
    if priority:
        filters["priority"] = priority
    if source:
        filters["source"] = source
    if label:
        filters["label"] = label
    browser_client = "mozilla/" in request.headers.get("user-agent", "").lower()
    explicit_view = "view" in request.query_params
    legacy_unbounded_request = sprint == "all" and not explicit_view
    effective_view = (
        "summary"
        if (browser_client and not explicit_view) or legacy_unbounded_request
        else view
    )
    # Dashboards shipped before the bounded queue view requested `sprint=all`
    # after every WebSocket event.  Keep those already-open tabs useful without
    # forcing the server to materialize every archived sprint.  A caller that
    # intentionally needs the archive can opt in with an explicit `view`.
    effective_sprint = (
        "current"
        if legacy_unbounded_request
        else sprint
    )
    return _ticket_list_response(
        pf,
        sprint=effective_sprint,
        filters=filters,
        offset=offset,
        limit=limit,
        view=effective_view,
        allow_stale=browser_client,
        allow_index_stale=legacy_unbounded_request,
        require_fresh=require_fresh,
    )


@app.get("/tickets/discovery", tags=["tickets"])
def discover_tickets(
    mode: Literal["issue", "queue"],
    repository: str | None = Query(None, max_length=500),
    issue: int | None = Query(None, ge=1),
    queue: str | None = Query(None, min_length=1, max_length=240),
    state: str | None = Query(None, min_length=1, max_length=240),
    limit: int = Query(50, ge=1, le=500),
    cursor: str | None = Query(None, max_length=1024),
    view: Literal["summary", "full"] = Query("summary"),
):
    """Discover one current indexed scope; this does not admit or claim work."""
    try:
        page = get_planfile().discover_tickets(
            mode=mode, repository=repository, issue=issue, queue=queue,
            state=state, limit=limit, cursor=cursor, view=view,
        )
    except (TicketIndexContentionError, StoreLockTimeoutError) as error:
        raise HTTPException(503, str(error), headers={"Retry-After": "2", **NO_STORE_HEADERS}) from error
    except ValueError as error:
        code = 409 if str(error) == "ticket_discovery_cursor_expired" else 422
        raise HTTPException(code, str(error), headers=NO_STORE_HEADERS) from error
    return JSONResponse(content=page, headers={**NO_STORE_HEADERS, **_identity_headers(get_planfile())})


def _reconcile_dag_index_if_stale(store) -> None:
    """Repair small incremental index deltas before acquiring mutation_lock."""
    if store is None or not callable(getattr(store, "ticket_index_enabled", None)):
        return
    try:
        if not store.ticket_index_enabled():
            return
        index = store._sqlite_ticket_index()
        signature = store._ticket_index_signature()
        if index.is_current(signature):
            return
        from planfile.core.index_repair import reconcile_index

        reconcile_index(store, index)
    except (sqlite3.DatabaseError, OSError, TicketIndexContentionError, StoreLockTimeoutError):
        return


def _load_dag_graph_state(
    pf,
    *,
    subject_id: str,
    references: list[str],
) -> dict[str, Any]:
    """Load minimal DAG edges/references via SQLite index or bounded record scan."""
    store = getattr(pf, "store", None)
    if store is not None and callable(getattr(store, "ticket_index_enabled", None)):
        if store.ticket_index_enabled():
            from planfile.core.sqlite_index import RoutingSnapshotUnavailableError

            index = store._sqlite_ticket_index()
            try:
                return index.dag_snapshot(
                    store._ticket_index_signature(),
                    references=references,
                    subject_id=subject_id,
                )
            except RoutingSnapshotUnavailableError:
                pass

    if (
        store is not None
        and callable(getattr(store, "_all_sprint_ids", None))
        and callable(getattr(store, "_sprint_storage_files", None))
        and callable(getattr(store, "ticket_records", None))
    ):
        total_bytes = 0
        for sprint_id in store._all_sprint_ids():
            for path in store._sprint_storage_files(sprint_id):
                try:
                    total_bytes += path.stat().st_size
                except OSError:
                    continue
        if total_bytes > _dag_fallback_max_bytes():
            raise DagValidationUnavailableError("ticket_index_stale_exceeds_fallback_budget")

        present_refs: set[str] = set()
        ref_set = set(references)
        subject_blocked_by: list[str] = []
        blocked_by_edges: list[tuple[str, str]] = []
        blocks_edges: list[tuple[str, str]] = []
        for record in store.ticket_records(sprint="all"):
            rec_id = str(record.get("id") or "")
            if not rec_id:
                continue
            if rec_id in ref_set:
                present_refs.add(rec_id)
            rec_blocked_by = [str(dep) for dep in (record.get("blocked_by") or []) if dep]
            if rec_id == subject_id:
                subject_blocked_by = rec_blocked_by
            else:
                for dep in rec_blocked_by:
                    blocked_by_edges.append((rec_id, dep))
            for target in record.get("blocks") or []:
                if target:
                    blocks_edges.append((str(target), rec_id))
        return {
            "present_refs": present_refs,
            "subject_blocked_by": subject_blocked_by,
            "blocked_by_edges": blocked_by_edges,
            "blocks_edges": blocks_edges,
            "source": "bounded_records_fallback",
        }

    existing_tickets = list(pf.list_tickets(sprint="all"))
    present_refs = {t.id for t in existing_tickets}
    current_ticket = next((t for t in existing_tickets if t.id == subject_id), None)
    return {
        "present_refs": present_refs,
        "subject_blocked_by": (
            [str(dep) for dep in (current_ticket.blocked_by or []) if dep]
            if current_ticket
            else []
        ),
        "blocked_by_edges": [
            (t.id, dep)
            for t in existing_tickets
            if t.id != subject_id
            for dep in (t.blocked_by or [])
            if dep
        ],
        "blocks_edges": [
            (str(target), t.id)
            for t in existing_tickets
            for target in (getattr(t, "blocks", None) or [])
            if target
        ],
        "source": "list_tickets_fallback",
    }


def _validate_api_dag_relations(
    pf,
    *,
    subject_id: str,
    blocked_by: list[str] | None = None,
    blocks: list[str] | None = None,
    parent: str | None = None,
    children: list[str] | None = None,
    lock_held: bool = False,
) -> None:
    """Validate existence and DAG acyclicity for blocked_by/blocks/parent/children."""
    from planfile.core.decompose import _check_dag_edges

    references = [*(blocked_by or []), *(blocks or []), *(children or []), *([parent] if parent else [])]
    for ref in references:
        if ref == subject_id:
            raise HTTPException(
                409,
                f"self_dependency_or_hierarchy_forbidden:{subject_id}",
                headers={"X-Planfile-Mutation-Stage": "dag_validation"},
            )

    store = getattr(pf, "store", None)
    if not lock_held:
        _reconcile_dag_index_if_stale(store)
    lock_ctx = (
        nullcontext()
        if lock_held or store is None or not callable(getattr(store, "mutation_lock", None))
        else store.mutation_lock()
    )
    with lock_ctx:
        state = _load_dag_graph_state(pf, subject_id=subject_id, references=references)
        present_refs: set[str] = state["present_refs"]
        for ref in references:
            if ref not in present_refs:
                raise HTTPException(
                    422,
                    f"related_ticket_not_found:{ref}",
                    headers={"X-Planfile-Mutation-Stage": "dag_validation"},
                )

        edges: list[tuple[str, str]] = [
            (src, dst) for src, dst in state["blocked_by_edges"] if src != subject_id
        ]
        for target, blocker in state["blocks_edges"]:
            if blocker != subject_id or blocks is None:
                edges.append((target, blocker))

        effective_blocked_by = (
            [str(dep) for dep in blocked_by if dep]
            if blocked_by is not None
            else list(state["subject_blocked_by"])
        )
        for dep in effective_blocked_by:
            edges.append((subject_id, dep))
        for dep_target in blocks or []:
            if dep_target:
                edges.append((dep_target, subject_id))

        edges = list(dict.fromkeys(edges))
        all_nodes = sorted({subject_id, *(src for src, _ in edges), *(dst for _, dst in edges)})
        is_dag, cycle_nodes = _check_dag_edges(edges, all_nodes)
        if not is_dag:
            raise HTTPException(
                409,
                f"dependency_cycle_detected:{cycle_nodes}",
                headers={"X-Planfile-Mutation-Stage": "dag_validation"},
            )


def _mark_ticket_index_degraded(store, stage: str, error: Exception) -> None:
    """Record cross-process index invalidation after a durable canonical write."""
    if store is not None:
        from planfile.core.fastio import _atomic_write_text

        invalidation_path = getattr(store, "_ticket_index_invalidation_path", None)
        if invalidation_path is not None:
            _atomic_write_text(invalidation_path, os.urandom(16).hex())
        if callable(getattr(store, "_invalidate_ticket_index_signature_cache", None)):
            store._invalidate_ticket_index_signature_cache()
    logging.getLogger("planfile.api").warning(
        "ticket mutation persisted canonically; derived index update failed stage=%s: %s",
        stage,
        error,
    )


def _resolved_create_integrations(pf, body: TicketCreate) -> list[str] | None:
    """Apply the same default integration route as the CLI and the SDK."""
    if body.integration is not None:
        return list(body.integration)
    from planfile.core.ticket_integrations import default_ticket_integrations

    try:
        defaults = default_ticket_integrations(pf.store.project_dir) or None
    except Exception:
        defaults = None
    if defaults:
        return defaults
    from planfile.sync.auto import ticket_repository

    if ticket_repository({"labels": body.labels, "sync": body.sync}):
        return ["github"]
    return None


def _create_ticket_atomic(pf, body: TicketCreate) -> tuple[Ticket, bool, str]:
    """Serialize deduplication, DAG validation, and canonical ticket creation."""
    _validate_process_envelope(body.labels, body.inputs)
    integrations = _resolved_create_integrations(pf, body)
    store = getattr(pf, "store", None)
    has_dag_fields = bool(body.blocked_by or body.blocks or body.parent or body.children)

    if (
        store is None
        or "create_ticket_deduplicated" in getattr(pf, "__dict__", {})
        or not callable(getattr(store, "deduplication_lock", None))
        or not callable(getattr(store, "_next_id_unlocked", None))
        or not callable(getattr(store, "_create_ticket_unlocked", None))
    ):
        if has_dag_fields:
            _validate_api_dag_relations(
                pf,
                subject_id="__new_ticket__",
                blocked_by=body.blocked_by,
                blocks=body.blocks,
                parent=body.parent,
                children=body.children,
            )
        ticket, created = pf.create_ticket_deduplicated(
            name=body.name,
            priority=body.priority,
            hardness=body.hardness,
            harness=body.harness,
            sprint=body.sprint,
            description=body.description,
            acceptance_criteria=body.acceptance_criteria,
            labels=body.labels,
            integration=integrations,
            blocked_by=body.blocked_by,
            external_blocked_by=body.external_blocked_by,
            blocks=body.blocks,
            parent=body.parent,
            children=body.children,
            group=body.group,
            files=body.files,
            sync=body.sync,
            executor=body.executor,
            execution=body.execution,
            inputs=body.inputs,
            outputs=body.outputs,
            **({"title": body.title} if body.title is not None else {}),
            **({"origin": body.origin} if body.origin is not None else {}),
            source=body.source or TicketSource(tool="planfile-api", version=__version__),
            dedupe_key=body.dedupe_key,
        )
        return ticket, created, ("committed" if created else "deduplicated_readback")

    if has_dag_fields:
        _reconcile_dag_index_if_stale(store)

    labels = list(body.labels or [])
    dedupe_label = pf._ticket_dedupe_label(body.dedupe_key, labels)
    if dedupe_label and dedupe_label not in labels:
        labels.append(dedupe_label)

    with store.deduplication_lock(dedupe_label) as live:
        if dedupe_label and live:
            oldest = min(live, key=lambda record: str(record.get("created_at") or ""))
            existing = store.get_ticket(str(oldest.get("id") or ""), repair_index=False)
            if existing is not None:
                return existing, False, "deduplicated_readback"

        ticket_id = store._next_id_unlocked()
        if has_dag_fields:
            _validate_api_dag_relations(
                pf,
                subject_id=ticket_id,
                blocked_by=body.blocked_by,
                blocks=body.blocks,
                parent=body.parent,
                children=body.children,
                lock_held=True,
            )
        create_kwargs: dict[str, Any] = {
            "id": ticket_id,
            "name": body.name,
            "priority": body.priority,
            "hardness": body.hardness,
            "harness": body.harness,
            "sprint": body.sprint,
            "description": body.description,
            "acceptance_criteria": body.acceptance_criteria,
            "labels": labels,
            "blocked_by": body.blocked_by,
            "external_blocked_by": body.external_blocked_by,
            "blocks": body.blocks,
            "parent": body.parent,
            "children": body.children,
            "group": body.group,
            "files": body.files,
            "sync": body.sync,
            "source": body.source or TicketSource(tool="planfile-api", version=__version__),
        }
        if integrations is not None:
            create_kwargs["integration"] = integrations
        for opt_key in ("executor", "execution", "inputs", "outputs", "origin", "title"):
            opt_val = getattr(body, opt_key)
            if opt_val is not None:
                create_kwargs[opt_key] = opt_val
        ticket_model = Ticket(**create_kwargs)
        try:
            created_ticket = store._create_ticket_unlocked(ticket_model)
            return created_ticket, True, "committed"
        except (sqlite3.DatabaseError, TicketIndexContentionError) as exc:
            persisted = store.get_ticket(ticket_id, repair_index=False)
            if persisted is None:
                raise
            _mark_ticket_index_degraded(store, "derived_index_update", exc)
            return persisted, True, "derived_index_degraded"


def _run_ticket_auto_sync(project_dir: str, ticket_id: str) -> None:
    """Publish one freshly created API ticket after the response has been sent."""
    from planfile.sync.auto import run_auto_sync

    try:
        report = run_auto_sync(project_dir, ticket_id)
        logging.getLogger("planfile.api").info(
            "ticket auto-sync %s: %s", ticket_id, report
        )
    except Exception:
        logging.getLogger("planfile.api").exception(
            "ticket auto-sync failed for %s", ticket_id
        )


def _schedule_create_auto_sync(
    pf,
    ticket: Ticket,
    body: TicketCreate,
    background_tasks: BackgroundTasks,
    response: Response,
) -> None:
    """Default API creation to the CLI's publish-on-create behavior."""
    if not body.auto_sync:
        response.headers["X-Planfile-Auto-Sync"] = "disabled"
        return

    from planfile.sync.auto import auto_sync_targets, is_ingested_ticket

    if is_ingested_ticket(ticket):
        response.headers["X-Planfile-Auto-Sync"] = "already-mapped"
        return
    targets = auto_sync_targets(pf.store.project_dir, ticket)
    if not targets:
        response.headers["X-Planfile-Auto-Sync"] = "local-only"
        return

    background_tasks.add_task(_run_ticket_auto_sync, str(pf.store.project_dir), ticket.id)
    response.headers["X-Planfile-Auto-Sync"] = "scheduled"
    response.headers["X-Planfile-Auto-Sync-Targets"] = ",".join(targets)


@app.post(
    "/tickets",
    status_code=201,
    tags=["tickets"],
    dependencies=[Depends(_require_strict_intake_json)],
)
async def create_ticket(
    body: TicketCreate,
    response: Response,
    background_tasks: BackgroundTasks,
):
    pf = get_planfile()
    ticket, created, stage = await asyncio.to_thread(_create_ticket_atomic, pf, body)
    response.headers["X-Planfile-Mutation-Stage"] = stage
    if stage == "derived_index_degraded":
        response.headers["X-Planfile-Index-State"] = "degraded"
    if created:
        await _broadcast_ticket_event("ticket.changed", "create", ticket)
    else:
        response.status_code = 200
    _schedule_create_auto_sync(pf, ticket, body, background_tasks, response)
    return ticket.model_dump(mode="json", exclude_none=True)


@app.post("/findings/comparative/admit", tags=["tickets"])
async def admit_comparative_findings_endpoint(body: ComparativeFindingsAdmitRequest):
    """Admit comparative improvement findings as idempotent repository-scoped ticket DAGs."""
    from planfile.core.comparative_findings import (
        ComparativeDependencyError,
        ComparativeFindingError,
        ObsoleteTargetHeadError,
        admit_comparative_findings,
    )

    pf = get_planfile()
    try:
        report = admit_comparative_findings(
            pf,
            body.findings,
            current_target_heads=body.current_target_heads,
            sprint=body.sprint,
            dry_run=body.dry_run,
        )
    except ValidationError as exc:
        details, formatted = _format_validation_errors(exc.errors())
        return JSONResponse(
            status_code=422,
            content={
                "detail": details,
                "code": "payload_validation_failed",
                "errors": formatted,
            },
            headers=NO_STORE_HEADERS,
        )
    except (ObsoleteTargetHeadError, ComparativeDependencyError) as exc:
        raise HTTPException(409, str(exc)) from exc
    except (ComparativeFindingError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    if not body.dry_run:
        for decision in report.get("decisions", []):
            if decision.get("mutated") and decision.get("ticket_id"):
                admitted = pf.get_ticket(str(decision["ticket_id"]), repair_index=False)
                if admitted is not None:
                    await _broadcast_ticket_event("ticket.changed", "comparative_admit", admitted)
    return report


@app.post("/delivery-plans/preflight", tags=["tickets"])
async def preflight_delivery_plan_endpoint(payload: Any = Body(...)):
    """Classify and validate a delivery-plan or import envelope without mutating storage."""
    report = preflight_delivery_plan_payload(payload)
    if not report.get("ok"):
        return JSONResponse(status_code=422, content=report, headers=NO_STORE_HEADERS)
    return report


@app.get("/tickets/next", tags=["tickets"])
def next_ticket(
    response: Response,
    sprint: str = Query("current", pattern=r"^(?:all|[A-Za-z0-9][A-Za-z0-9_-]{0,127})$"),
    queue: str | None = Query(None),
):
    from planfile.core.claim_receipts import enrich_ticket_payload

    pf = get_planfile()
    response.headers.update(_identity_headers(pf))
    ticket = pf.next_ticket(sprint=sprint, queue=queue)
    if not ticket:
        return None
    return enrich_ticket_payload(ticket.model_dump(mode="json", exclude_none=True), pf.store)


@app.get("/tickets/{ticket_id}", tags=["tickets"])
def get_ticket(ticket_id: str, response: Response):
    from planfile.core.claim_receipts import ClaimReceiptLedger, enrich_ticket_payload

    pf = get_planfile()
    response.headers.update(_identity_headers(pf))
    ticket = pf.get_ticket(ticket_id, repair_index=False)
    if not ticket:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    receipt = ClaimReceiptLedger(pf.store).read_for_ticket(ticket.id)
    return enrich_ticket_payload(
        ticket.model_dump(mode="json", exclude_none=True),
        pf.store,
        claim_receipt=receipt,
    )


@app.get("/tickets/{ticket_id}/sync/github", tags=["tickets"])
def get_ticket_github_publication(
    ticket_id: str,
    response: Response,
    dedupe_key: str | None = Query(None, min_length=1, max_length=512),
    expected_repository: str | None = Query(None, min_length=3, max_length=256),
    expected_digest: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
):
    """Report durable proof for the current outbound issue payload."""
    from planfile.sync.publication_status import github_publication_status
    from planfile.utils.repository import normalize_repository

    pf = get_planfile()
    ticket = pf.get_ticket(ticket_id, repair_index=False)
    if not ticket or (
        dedupe_key is not None and pf._ticket_dedupe_label(dedupe_key, []) not in (ticket.labels or [])
    ):
        raise HTTPException(404, "ticket_publication_not_found", headers=NO_STORE_HEADERS)
    try:
        repository = normalize_repository(expected_repository)
    except ValueError:
        raise HTTPException(422, "ticket_publication_repository_invalid", headers=NO_STORE_HEADERS) from None
    try:
        status = github_publication_status(pf.store, ticket)
    except (OSError, sqlite3.Error, ValueError, KeyError):
        raise HTTPException(503, "ticket_publication_evidence_unavailable", headers=NO_STORE_HEADERS) from None
    if repository is not None and repository != status["repository"]:
        raise HTTPException(404, "ticket_publication_not_found", headers=NO_STORE_HEADERS)
    if expected_digest is not None and expected_digest != status.get("payload_digest"):
        raise HTTPException(409, "ticket_publication_revision_changed", headers=NO_STORE_HEADERS)
    response.headers.update(NO_STORE_HEADERS)
    return status


@app.get("/operations", tags=["observability"])
def list_operational_events(
    ticket_id: str | None = Query(None),
    limit: int = Query(200, ge=1, le=5000),
):
    """Canonical SODL/1 task lifecycle journal, newest first."""
    return {"ok": True, "ticket_id": ticket_id, "operations": get_planfile().store.operational_events(limit=limit, ticket_id=ticket_id)}


@app.get("/logs.dsl.txt", response_class=PlainTextResponse, tags=["observability"])
def public_forensic_log(
    ticket_id: str | None = Query(None),
    event_type: str | None = Query(None),
    day: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int = Query(500, ge=1, le=5000),
):
    """Bounded PLOG/1 text projection for applications, operators and LLMs."""
    selected_day = day or datetime.now(timezone.utc).date().isoformat()
    lines = get_planfile().store.forensic_log_lines(
        date=selected_day,
        ticket_id=ticket_id,
        event_type=event_type,
        limit=limit,
    )
    return PlainTextResponse(
        "".join(f"{line}\n" for line in lines),
        headers={
            **NO_STORE_HEADERS,
            "X-Planfile-Log-Format": "PLOG/1",
            "X-Planfile-Log-Date": selected_day,
            "X-Result-Count": str(len(lines)),
        },
    )


@app.get("/logs", tags=["observability"])
def public_forensic_log_json(
    ticket_id: str | None = Query(None),
    event_type: str | None = Query(None),
    day: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int = Query(500, ge=1, le=5000),
):
    """Parsed PLOG/1 records with the same bounded filters as the text file."""
    from planfile.core.forensic_log_dsl import parse

    selected_day = day or datetime.now(timezone.utc).date().isoformat()
    lines = get_planfile().store.forensic_log_lines(
        date=selected_day,
        ticket_id=ticket_id,
        event_type=event_type,
        limit=limit,
    )
    return {
        "schema": "planfile.forensic-log-response/v1",
        "format": "PLOG/1",
        "date": selected_day,
        "count": len(lines),
        "events": [parse(line) for line in lines],
    }


@app.get("/logs/days", tags=["observability"])
def public_forensic_log_days():
    """List available daily PLOG partitions without exposing storage paths."""
    return {
        "schema": "planfile.forensic-log-days/v1",
        "format": "PLOG/1",
        "days": get_planfile().store.forensic_log_days(),
    }


#: Sub-models a PATCH may address. A request carries each of them as a complete
#: object, so they are merged rather than written through.
_MERGEABLE_TICKET_SECTIONS = ("executor", "execution", "inputs", "outputs")


def _merged_ticket_updates(body: TicketUpdate, current) -> dict:
    """Apply only the fields a PATCH actually sent.

    FastAPI parses `{"inputs": {"uri_processes": [...]}}` into a complete
    `TicketInputs`, filling every omitted field with its model default. Writing
    that straight through replaces the stored section, so one partial update
    silently erases everything the caller did not mention — `inputs.api_body`,
    `execution.started_at`, `execution.last_error` and the rest.

    Pydantic records which fields were present at each level, so merge the sent
    keys onto what is stored. An explicitly sent `null` still clears its field;
    only omission is now inert.
    """
    updates = {
        k: v
        for k, v in body.model_dump(exclude={"schema_version"}).items()
        if v is not None
    }
    for section in _MERGEABLE_TICKET_SECTIONS:
        if section not in body.model_fields_set:
            continue
        sent = getattr(body, section)
        if sent is None:
            continue
        supplied = sent.model_dump(mode="json", exclude_unset=True)
        stored = getattr(current, section, None)
        base = stored.model_dump(mode="json", exclude_none=True) if stored is not None else {}
        merged = {**base, **supplied}
        if (
            section == "inputs"
            and isinstance(base.get("autonomous_intake"), dict)
            and isinstance(supplied.get("autonomous_intake"), dict)
        ):
            merged["autonomous_intake"] = {
                **base["autonomous_intake"],
                **supplied["autonomous_intake"],
            }
        updates[section] = merged
    return updates


def _update_ticket_atomic(pf, ticket_id: str, body: TicketUpdate) -> tuple[Ticket, str]:
    """Serialize CAS guard, DAG validation, and canonical ticket update under one lock."""
    store = getattr(pf, "store", None)
    has_dag_fields = (
        body.blocked_by is not None
        or body.blocks is not None
        or body.parent is not None
        or body.children is not None
    )
    if (
        store is None
        or "update_ticket" in getattr(pf, "__dict__", {})
        or not callable(getattr(store, "mutation_lock", None))
        or not callable(getattr(store, "_update_ticket_unlocked", None))
    ):
        current = pf.get_ticket(ticket_id, repair_index=False)
        if not current:
            raise HTTPException(404, f"Ticket {ticket_id} not found")
        _require_governed_history_metadata(current, body.actor, body.reason)
        _guard_governed_completion(current, body.status, body.outputs)
        _validate_process_envelope(
            body.labels if body.labels is not None else current.labels,
            body.inputs if body.inputs is not None else current.inputs,
            require_for_legacy=False,
        )
        if has_dag_fields:
            _validate_api_dag_relations(
                pf,
                subject_id=ticket_id,
                blocked_by=body.blocked_by,
                blocks=body.blocks,
                parent=body.parent,
                children=body.children,
            )
        updates = _merged_ticket_updates(body, current)
        _guard_envelope_removal(current, updates)
        if body.status is not None and str(body.status) != str(current.status.value):
            updates["actor"] = body.actor or "unknown:api"
            updates["reason"] = (
                body.reason or f"status_transition:{current.status.value}->{body.status}"
            )
        ticket = pf.update_ticket(ticket_id, **updates)
        if not ticket:
            raise HTTPException(404, f"Ticket {ticket_id} not found")
        return ticket, "committed"

    if has_dag_fields:
        _reconcile_dag_index_if_stale(store)

    with store.mutation_lock():
        current = store.get_ticket(ticket_id, repair_index=False)
        if not current:
            raise HTTPException(404, f"Ticket {ticket_id} not found")
        _require_governed_history_metadata(current, body.actor, body.reason)
        _guard_governed_completion(current, body.status, body.outputs)
        _validate_process_envelope(
            body.labels if body.labels is not None else current.labels,
            body.inputs if body.inputs is not None else current.inputs,
            require_for_legacy=False,
        )
        expected_updated_at = getattr(body, "expected_updated_at", None)
        if expected_updated_at is not None and callable(
            getattr(store, "_guard_expected_updated_at", None)
        ):
            store._guard_expected_updated_at(
                current.model_dump(mode="json", exclude_none=True),
                expected_updated_at,
            )
        if has_dag_fields:
            _validate_api_dag_relations(
                pf,
                subject_id=ticket_id,
                blocked_by=body.blocked_by,
                blocks=body.blocks,
                parent=body.parent,
                children=body.children,
                lock_held=True,
            )
        updates = _merged_ticket_updates(body, current)
        _guard_envelope_removal(current, updates)
        if body.status is not None and str(body.status) != str(current.status.value):
            updates["actor"] = body.actor or "unknown:api"
            updates["reason"] = (
                body.reason or f"status_transition:{current.status.value}->{body.status}"
            )
        before_updated_at = current.updated_at
        stage = "committed"
        try:
            ticket = store._update_ticket_unlocked(ticket_id, **updates)
        except (sqlite3.DatabaseError, TicketIndexContentionError) as exc:
            persisted = store.get_ticket(ticket_id, repair_index=False)
            if persisted is None or persisted.updated_at == before_updated_at:
                raise
            _mark_ticket_index_degraded(store, "derived_index_update", exc)
            ticket = persisted
            stage = "derived_index_degraded"
        if not ticket:
            raise HTTPException(404, f"Ticket {ticket_id} not found")
        if ticket.status == "done":
            from planfile.sync.completion import enqueue_completion

            try:
                enqueue_completion(store, ticket)
            except Exception:
                import warnings

                warnings.warn(
                    "sync_completion_enqueue_failed: local ticket committed; "
                    "remote completion unverified; retry worker will reconcile",
                    RuntimeWarning,
                    stacklevel=2,
                )
        return ticket, stage


@app.patch(
    "/tickets/{ticket_id}",
    tags=["tickets"],
    dependencies=[Depends(_require_strict_intake_json)],
)
async def update_ticket(ticket_id: str, body: TicketUpdate, response: Response):
    pf = get_planfile()
    ticket, stage = await asyncio.to_thread(_update_ticket_atomic, pf, ticket_id, body)
    response.headers["X-Planfile-Mutation-Stage"] = stage
    if stage == "derived_index_degraded":
        response.headers["X-Planfile-Index-State"] = "degraded"
    await _broadcast_ticket_event("ticket.changed", "update", ticket)
    return ticket.model_dump(mode="json", exclude_none=True)


@app.post(
    "/tickets/{ticket_id}/update-if-current",
    tags=["tickets"],
    dependencies=[Depends(_require_strict_intake_json)],
    responses={
        200: {
            "model": TicketConditionalWriteSnapshot | TicketPriorityWriteResponse,
            "description": (
                "The updated ticket for an unkeyed request, or the native priority "
                "receipt for a request with request_id. An exact keyed replay returns "
                "the original receipt with replayed set to true."
            ),
        },
        409: {"description": "Stale native revision or a retained request ID used with different input."},
    },
)
async def update_ticket_if_current(
    ticket_id: str,
    body: TicketUpdateIfCurrentRequest,
    response: Response,
):
    # A separate route prevents older servers silently ignoring the guard.
    # Keep validation, the store mutation lock and event delivery shared.
    if body.request_id is None:
        return await update_ticket(ticket_id, body, response)
    if body.priority is None or body.model_fields_set - {
        "request_id", "priority", "expected_updated_at", "actor", "reason", "schema_version",
    }:
        raise HTTPException(422, "request_id_requires_priority_only")
    pf = get_planfile()

    def validate(current: Ticket) -> None:
        _require_governed_history_metadata(current, body.actor, body.reason)
        _validate_process_envelope(current.labels, current.inputs, require_for_legacy=False)

    try:
        result = await asyncio.to_thread(
            pf.store.reprioritize_with_receipt,
            ticket_id,
            body.priority,
            request_id=body.request_id,
            expected_updated_at=body.expected_updated_at,
            actor=body.actor or "",
            reason=body.reason or "",
            validate=validate,
        )
    except PriorityWriteRequestConflictError as exc:
        raise HTTPException(409, "request_id_reused") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if result is None:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    ticket, receipt, replayed = result
    response.headers["X-Planfile-Mutation-Stage"] = "deduplicated_readback" if replayed else "committed"
    if not replayed:
        await _broadcast_ticket_event("ticket.changed", "update", ticket)
    return {
        "ticket_id": ticket_id,
        "replayed": replayed,
        "receipt": {
            "request_id": body.request_id,
            "by": body.actor,
            "native_revision": receipt.model_dump(mode="json")["native_revision"],
        },
    }


@app.get("/tickets/{ticket_id}/evidence/page", tags=["tickets"], response_model=EvidencePage)
def get_ticket_evidence_page(
    ticket_id: str,
    response: Response,
    cursor: str | None = Query(None, min_length=1, max_length=MAX_CURSOR_SIZE),
    limit: int = Query(100, ge=1, le=MAX_PAGE_SIZE),
) -> EvidencePage:
    """Read evidence metadata in journal order and return a separate resume cursor."""
    pf = get_planfile()
    try:
        page = pf.store.read_ticket_evidence_page(ticket_id, cursor=cursor, limit=limit)
    except EvidenceCursorError as exc:
        raise HTTPException(exc.status, str(exc), headers=NO_STORE_HEADERS) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc), headers=NO_STORE_HEADERS) from exc
    if page is None:
        raise HTTPException(404, "ticket_not_found", headers=NO_STORE_HEADERS)
    response.headers.update(NO_STORE_HEADERS)
    return page


@app.post("/tickets/{ticket_id}/evidence", tags=["tickets"])
def append_ticket_evidence(
    ticket_id: str,
    body: TicketEvidenceAppendRequest,
    background_tasks: BackgroundTasks,
):
    """Append one external-effect receipt atomically and idempotently.

    The response is intentionally a small acknowledgement. Full ticket
    serialization and WebSocket delivery happen after it, so a slow dashboard
    cannot make a committed evidence write look like a failed operation.
    """

    if body.collection == RUN_EVENT_COLLECTION:
        raise HTTPException(422, "use_execution_events_endpoint")
    pf = get_planfile()
    try:
        ticket, recorded = pf.append_ticket_evidence(
            ticket_id,
            idempotency_key=body.idempotency_key,
            collection=body.collection,
            evidence=body.evidence,
            notes=body.notes,
            artifacts=body.artifacts,
            actor=body.actor,
            reason=body.reason,
            expected_updated_at=body.expected_updated_at,
            expected_target=body.expected_target.model_dump(exclude_none=True) if body.expected_target else None,
        )
    except (EvidenceTargetMismatchError, TicketUpdatedAtConflictError) as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        status_code = 409 if str(exc) == "evidence_idempotency_conflict" else 422
        raise HTTPException(status_code, str(exc)) from exc
    if ticket is None:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    if recorded:
        background_tasks.add_task(
            _broadcast_ticket_event,
            "ticket.evidence.changed",
            "evidence_append",
            ticket,
        )
    return {
        "ok": True,
        "ticket_id": ticket.id,
        "idempotency_key": body.idempotency_key,
        "recorded": recorded,
        "deduplicated": not recorded,
        "updated_at": ticket.updated_at,
    }


@app.post("/tickets/{ticket_id}/execution-events", tags=["tickets"])
def append_execution_observation(ticket_id: str, body: TicketRunEvent):
    """Commit an observation, then project it to UriBus. Resubmission retries delivery."""
    from planfile.urtlog_bridge import record_execution_observation

    try:
        receipt = record_execution_observation(get_planfile(), ticket_id, body)
    except ValueError as exc:
        status_code = 409 if str(exc) == "evidence_idempotency_conflict" else 422
        raise HTTPException(status_code, str(exc)) from exc
    if receipt is None:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    return receipt


@app.delete("/tickets/{ticket_id}", status_code=204, tags=["tickets"])
async def delete_ticket(ticket_id: str):
    pf = get_planfile()
    ok = pf.store.delete_ticket(ticket_id)
    if not ok:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    await _broadcast_ticket_event("ticket.changed", "delete", ticket_id=ticket_id)


@app.post("/tickets/{ticket_id}/move", tags=["tickets"])
async def move_ticket(
    ticket_id: str,
    to_sprint: str = Query(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"),
):
    pf = get_planfile()
    try:
        ok = pf.store.move_ticket(ticket_id, to_sprint)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not ok:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    await _broadcast_ticket_event("ticket.changed", "move", ticket_id=ticket_id)
    return {"moved": ticket_id, "to": to_sprint}


async def _publish_ticket_outcome(pf: Planfile, action: str, ticket: Ticket) -> None:
    if os.environ.get("URTLOG_STATE_DIR"):
        from planfile.urtlog_bridge import maybe_emit_api_ticket_outcome

        await asyncio.to_thread(maybe_emit_api_ticket_outcome, action, ticket, pf.store.project_dir)
    await _broadcast_ticket_event("ticket.execution.changed", action, ticket)


@app.post("/tickets/{ticket_id}/done", tags=["tickets"])
async def done_ticket(ticket_id: str):
    pf = get_planfile()
    current = pf.get_ticket(ticket_id, repair_index=False)
    if not current:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    if _requires_completion_receipt(current):
        raise HTTPException(409, "completion_receipt_required")
    ticket = pf.complete_ticket(ticket_id, reason="legacy_done_endpoint", actor="legacy:api")
    if not ticket:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    await _publish_ticket_outcome(pf, "done", ticket)
    return ticket.model_dump(mode="json", exclude_none=True)


@app.post("/tickets/{ticket_id}/start", tags=["tickets"])
async def start_ticket(ticket_id: str, body: TicketClaimRequest | None = None):
    pf = get_planfile()
    assigned_to = body.assigned_to if body else None
    ticket = pf.start_ticket(
        ticket_id,
        assigned_to=assigned_to,
        reason=(body.reason if body else None) or "execution_started",
        actor=(body.actor if body else None) or assigned_to or "automation:planfile-api",
    )
    if not ticket:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    await _broadcast_ticket_event("ticket.execution.changed", "start", ticket)
    return ticket.model_dump(mode="json", exclude_none=True)


@app.post("/tickets/{ticket_id}/claim", tags=["tickets"])
async def claim_ticket(ticket_id: str, body: TicketClaimRequest, response: Response):
    from planfile.core.claim_receipts import ClaimConflictError, enrich_ticket_payload

    pf = get_planfile()
    try:
        claimed = pf.claim_ticket_with_receipt(
            ticket_id,
            assigned_to=body.assigned_to,
            lease_seconds=body.lease_seconds,
            run_id=body.run_id,
            idempotency_key=body.idempotency_key,
            expected_revision=body.expected_revision,
            reason=body.reason or "execution_claimed",
            actor=body.actor or body.assigned_to or "automation:planfile-api",
        )
    except ClaimConflictError as exc:
        raise HTTPException(409, str(exc), headers={**NO_STORE_HEADERS, **_identity_headers(pf)}) from exc
    if not claimed:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    ticket, receipt = claimed
    response.headers.update(_identity_headers(pf))
    if not receipt.get("replay"):
        await _broadcast_ticket_event("ticket.execution.changed", "claim", ticket)
    return enrich_ticket_payload(
        ticket.model_dump(mode="json", exclude_none=True),
        pf.store,
        claim_receipt=receipt,
    )


@app.post("/tickets/{ticket_id}/claim/verify", tags=["tickets"])
async def verify_claim_read_back(ticket_id: str, response: Response, body: TicketReadBackVerifyRequest | None = None):
    from planfile.core.claim_receipts import ClaimConflictError

    pf = get_planfile()
    response.headers.update(_identity_headers(pf))
    try:
        receipt = pf.verify_ticket_read_back(
            ticket_id,
            run_id=body.run_id if body else None,
            verified=body.verified if body else True,
        )
    except ClaimConflictError as exc:
        raise HTTPException(409, str(exc), headers={**NO_STORE_HEADERS, **_identity_headers(pf)}) from exc
    if receipt is None:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    return receipt


@app.post("/tickets/{ticket_id}/complete", tags=["tickets"])
async def complete_ticket(ticket_id: str, body: TicketCompleteRequest):
    pf = get_planfile()
    current = pf.get_ticket(ticket_id, repair_index=False)
    if not current:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    if _requires_completion_receipt(current):
        _validate_completion_receipt(body.completion_receipt, ticket_id)
    ticket = pf.complete_ticket(
        ticket_id,
        note=body.note,
        result=body.result,
        artifacts=body.artifacts,
        completion_receipt=body.completion_receipt,
        reason=body.reason or (body.completion_receipt or {}).get("reason") or body.note or "ticket_completed_via_api",
        actor=body.actor or (body.completion_receipt or {}).get("actor") or "unknown:api",
        expected_updated_at=getattr(body, "expected_updated_at", None),
    )
    if not ticket:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    await _publish_ticket_outcome(pf, "complete", ticket)
    return ticket.model_dump(mode="json", exclude_none=True)


@app.post("/tickets/{ticket_id}/complete-if-current", tags=["tickets"])
async def complete_ticket_if_current(ticket_id: str, body: TicketCompleteIfCurrentRequest):
    return await complete_ticket(ticket_id, body)


async def _fail_ticket(ticket_id: str, body: TicketFailRequest):
    pf = get_planfile()
    current = pf.get_ticket(ticket_id, repair_index=False)
    if not current:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    _require_governed_history_metadata(current, body.actor, body.reason)
    ticket = pf.fail_ticket(
        ticket_id,
        error=body.error,
        reason=body.reason or body.error,
        actor=body.actor or "unknown:api",
        expected_updated_at=body.expected_updated_at,
    )
    if not ticket:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    await _publish_ticket_outcome(pf, "fail", ticket)
    return ticket.model_dump(mode="json", exclude_none=True)


@app.post("/tickets/{ticket_id}/fail", tags=["tickets"])
async def fail_ticket(ticket_id: str, body: TicketFailRequest):
    return await _fail_ticket(ticket_id, body)


@app.post("/tickets/{ticket_id}/fail-if-current", tags=["tickets"])
async def fail_ticket_if_current(ticket_id: str, body: TicketFailIfCurrentRequest):
    """Fail a ticket only when it is still the exact observed revision."""

    return await _fail_ticket(ticket_id, body)


@app.post("/tickets/{ticket_id}/input-required", tags=["tickets"])
async def wait_for_input(ticket_id: str, body: TicketInputRequest):
    pf = get_planfile()
    current = pf.get_ticket(ticket_id, repair_index=False)
    if not current:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    _require_governed_history_metadata(current, body.actor, body.reason)
    ticket = pf.wait_for_input(ticket_id, prompt=body.prompt, env_keys=body.env_keys, reason=body.reason or "input_required", actor=body.actor or "unknown:api")
    if not ticket:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    await _broadcast_ticket_event("ticket.execution.changed", "input_required", ticket)
    return ticket.model_dump(mode="json", exclude_none=True)


@app.post("/tickets/{ticket_id}/ready", tags=["tickets"])
async def ready_ticket(ticket_id: str):
    pf = get_planfile()
    ticket = pf.ready_ticket(ticket_id, reason="execution_ready", actor="automation:planfile-api")
    if not ticket:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    await _broadcast_ticket_event("ticket.execution.changed", "ready", ticket)
    return ticket.model_dump(mode="json", exclude_none=True)


@app.post("/tickets/{ticket_id}/respond", tags=["tickets"])
async def respond_ticket(ticket_id: str, body: TicketResponseRequest):
    pf = get_planfile()
    try:
        ticket = pf.respond_ticket(
            ticket_id,
            note=body.note,
            next_state=body.next_state,
            actor=body.actor.strip() or "dashboard-user",
            reason=body.reason or body.note,
            delegate_to=body.delegate_to,
            delegate_kind=body.delegate_kind,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not ticket:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    await _broadcast_ticket_event("ticket.execution.changed", "respond", ticket)
    return ticket.model_dump(mode="json", exclude_none=True)


@app.get("/delegation/actors", tags=["tickets"])
def list_delegation_actors(response: Response):
    """Return the only actors/queues accepted by ticket delegation."""
    response.headers.update(NO_STORE_HEADERS)
    return [actor.model_dump() for actor in get_planfile().delegation_actors()]


@app.get("/access-panel", tags=["tickets"])
def open_access_panel(
    request: Request,
    actor: str | None = Query(default=None),
    view: Literal["access", "delegation"] = Query(default="access"),
):
    """Redirect from a ticket to the external AQL actor/contract editor."""
    configured = os.environ.get("PLANFILE_ACCESS_PANEL_URL", "auto").strip()
    if configured in {"", "auto"}:
        host = request.url.hostname or "127.0.0.1"
        port = os.environ.get("PLANFILE_ACCESS_PANEL_PORT", "8091").strip()
        if not port.isdigit():
            raise HTTPException(status_code=503, detail="access_panel_port_invalid")
        configured = f"{request.url.scheme}://{host}:{port}/"
    parsed = urlsplit(configured)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(status_code=503, detail="access_panel_url_invalid")
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query.update({"tab": view, "action": "edit" if actor and view == "access" else "view"})
    if actor:
        if get_planfile().resolve_delegation_actor(actor) is None:
            raise HTTPException(status_code=422, detail="unknown_delegation_actor")
        query["actor"] = actor
    location = urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", urlencode(query), ""))
    return Response(status_code=307, headers={"Location": location, **NO_STORE_HEADERS})


# ── Sprints ────────────────────────────────────────────────────────────────────

@app.get("/sprints", tags=["sprints"])
def list_sprints(response: Response):
    """List canonical sprint files from `.planfile/sprints`."""
    from planfile.core.fastio import read_yaml_fast

    response.headers.update(NO_STORE_HEADERS)
    pf = get_planfile()
    if pf.store.storage_backend() == "sharded-yaml":
        return pf.store.list_sprint_summaries()
    result = []
    sprint_files = pf.store._all_sprint_files()
    with _SPRINT_SUMMARY_CACHE_LOCK:
        live_paths = {str(path) for path in sprint_files}
        for stale_path in set(_SPRINT_SUMMARY_CACHE) - live_paths:
            _SPRINT_SUMMARY_CACHE.pop(stale_path, None)
        for sprint_file in sprint_files:
            path_key = str(sprint_file)
            try:
                stat = sprint_file.stat()
                signature = (stat.st_mtime_ns, stat.st_size)
            except FileNotFoundError:
                continue
            cached = _SPRINT_SUMMARY_CACHE.get(path_key)
            if cached is not None and cached[0] == signature:
                result.append(dict(cached[1]))
                continue
            data = read_yaml_fast(sprint_file) or {}
            sprint = data.get("sprint", data)
            tickets = sprint.get("tickets", {}) if isinstance(sprint, dict) else {}
            declared_id = sprint.get("id")
            metadata = {
                key: value
                for key, value in sprint.items()
                if key not in {"id", "tickets"}
            }
            if declared_id and declared_id != sprint_file.stem:
                metadata["declared_id"] = declared_id
            summary = metadata | {"id": sprint_file.stem, "ticket_count": len(tickets)}
            _SPRINT_SUMMARY_CACHE[path_key] = (signature, summary)
            result.append(dict(summary))
    return result


@app.post("/sprints", status_code=201, tags=["sprints"])
def create_sprint(body: SprintCreate):
    """Create one canonical sprint file without touching legacy `planfile.yaml`."""
    pf = get_planfile()
    sprint_id = body.id or re.sub(r"[^A-Za-z0-9_-]+", "-", body.name.strip()).strip("-").lower()
    if not sprint_id or not pf.store.SPRINT_ID_PATTERN.fullmatch(sprint_id):
        raise HTTPException(422, "invalid_sprint_id")
    metadata = {
        "name": body.name,
        "status": "active",
        "length_days": body.length_days,
        "objectives": body.objectives,
    }
    try:
        return pf.store.create_sprint(sprint_id, metadata)
    except ValueError as exc:
        if str(exc).startswith("sprint_exists:"):
            raise HTTPException(409, str(exc)) from exc
        raise


# ── Voice sprint digest ────────────────────────────────────────────────────────

@app.get("/api/voice-digest", response_model=VoiceSprintDigestResponse, tags=["sprints", "voice"])
def get_voice_sprint_digest(
    response: Response,
    sprint: str = Query("current", pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"),
    lang: str = Query("en", pattern=r"^(?:en|pl)$"),
):
    """Return a read-only, bounded natural-language sprint summary suitable for TTS."""
    response.headers.update(NO_STORE_HEADERS)
    pf = get_planfile()
    try:
        tickets = pf.list_tickets(sprint=sprint)
    except StoreLockTimeoutError:
        raise
    except Exception:
        tickets = []

    total = len(tickets)
    done_count = 0
    in_progress_count = 0
    blocked_count = 0
    todo_count = 0

    for ticket in tickets:
        status = (getattr(ticket, "status", None) or "open").lower().strip()
        if status in {"done", "completed", "closed"}:
            done_count += 1
        elif status in {"in_progress", "in-progress", "active", "claimed", "running"}:
            in_progress_count += 1
        elif status in {"blocked"}:
            blocked_count += 1
        else:
            todo_count += 1

    if lang == "pl":
        if total == 0:
            summary = f"Sprint '{sprint}' jest pusty (0 zgłoszeń)."
            tts = f"Sprint {sprint} nie zawiera obecnie żadnych zadań."
        else:
            pct = round((done_count / total) * 100)
            summary = (
                f"Sprint '{sprint}': {done_count}/{total} ukończonych ({pct}%), "
                f"{in_progress_count} w toku, {blocked_count} zablokowanych, {todo_count} do zrobienia."
            )
            tts_parts = [
                f"Podsumowanie sprintu {sprint}: łącznie {total} zgłoszeń.",
                f"{done_count} ukończonych, {in_progress_count} w toku, {todo_count} do zrobienia.",
            ]
            if blocked_count > 0:
                tts_parts.append(f"Uwaga: {blocked_count} zgłoszeń jest zablokowanych.")
            if done_count == total:
                tts_parts.append("Wszystkie zadania w tym sprincie zostały ukończone.")
            tts = " ".join(tts_parts)
    else:
        if total == 0:
            summary = f"Sprint '{sprint}' is empty with 0 tickets."
            tts = f"Sprint {sprint} currently has no active tickets."
        else:
            pct = round((done_count / total) * 100)
            summary = (
                f"Sprint '{sprint}': {done_count}/{total} done ({pct}%), "
                f"{in_progress_count} in progress, {blocked_count} blocked, {todo_count} to do."
            )
            tts_parts = [
                f"Sprint {sprint} digest: {total} total tickets.",
                f"{done_count} completed, {in_progress_count} in progress, {todo_count} to do.",
            ]
            if blocked_count > 0:
                block_word = "ticket is" if blocked_count == 1 else "tickets are"
                tts_parts.append(f"Notice: {blocked_count} {block_word} blocked.")
            if done_count == total:
                tts_parts.append("All tickets in this sprint are complete.")
            tts = " ".join(tts_parts)

    return VoiceSprintDigestResponse(
        sprint=sprint,
        total_tickets=total,
        done_tickets=done_count,
        in_progress_tickets=in_progress_count,
        blocked_tickets=blocked_count,
        todo_tickets=todo_count,
        summary_text=summary,
        tts_text=tts,
    )


# ── YAML direct operations ─────────────────────────────────────────────────────

@app.get("/yaml", tags=["yaml"])
def get_yaml():
    pf = get_planfile()
    pf_path = Path(pf.store.project_dir) / "planfile.yaml"
    if not pf_path.exists():
        raise HTTPException(404, "planfile.yaml not found")
    with open(pf_path) as f:
        return yaml.safe_load(f) or {}


@app.patch("/yaml", tags=["yaml"])
def patch_yaml(body: YAMLPatchRequest):
    """Patch a top-level key in planfile.yaml. path=key, value=new_value."""
    pf = get_planfile()
    pf_path = Path(pf.store.project_dir) / "planfile.yaml"
    if not pf_path.exists():
        raise HTTPException(404, "planfile.yaml not found")
    with pf.store.mutation_lock():
        with open(pf_path) as f:
            data = yaml.safe_load(f) or {}
        keys = body.path.split(".")
        node = data
        for key in keys[:-1]:
            if key not in node or not isinstance(node[key], dict):
                node[key] = {}
            node = node[key]
        node[keys[-1]] = body.value
        with open(pf_path, "w") as f:
            yaml.dump(data, f, default_flow_style=False, sort_keys=False, allow_unicode=True)
    return {"patched": body.path, "value": body.value}


# ── DSL endpoint ───────────────────────────────────────────────────────────────

@app.get("/api/config", tags=["configuration"])
def list_configuration(response: Response):
    """Return effective redacted values and the writable OQL contract."""
    result = get_planfile().configuration.list()
    response.headers["ETag"] = f'"{result["revision"]}"'
    return result


@app.get("/api/config/value/{path:path}", tags=["configuration"])
def show_configuration(path: str, response: Response):
    """Return one effective, redacted configuration value."""
    try:
        result = get_planfile().configuration.show(path)
        response.headers["ETag"] = f'"{result["revision"]}"'
        return result
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.patch("/api/config", tags=["configuration"])
def update_configuration(
    body: ConfigurationUpdateRequest,
    request: Request,
    response: Response,
):
    """Apply a validated configuration batch and record a config.set OQL event."""
    header_revision = request.headers.get("if-match", "").strip()
    if header_revision.startswith("W/"):
        header_revision = header_revision[2:].strip()
    header_revision = header_revision.strip('"') or None
    if (
        body.expected_revision
        and header_revision
        and body.expected_revision != header_revision
    ):
        raise HTTPException(400, "config_revision_preconditions_disagree")
    expected_revision = body.expected_revision or header_revision
    try:
        result = get_planfile().configuration.set_many(
            body.changes,
            mode=body.mode,
            actor=body.actor,
            reason=body.reason,
            expected_revision=expected_revision,
        )
    except ValueError as exc:
        status = 409 if str(exc).startswith("config_revision_conflict:") else 400
        raise HTTPException(status, str(exc)) from exc
    response.headers["ETag"] = f'"{result["revision"]}"'
    return result


@app.post("/dsl", response_model=DSLResponse, tags=["dsl"])
def dsl_command(body: DSLRequest) -> DSLResponse:
    """Execute a DSL / natural language command against planfile."""
    from planfile.dsl import DSLExecutor
    executor = DSLExecutor(project_path=body.project_path, update_guard=_guard_command_update)
    result = executor.run(body.command)
    if result.error and str(result.error).startswith("planfile_store_lock_timeout"):
        raise StoreLockTimeoutError("planfile_store_lock_timeout")
    return DSLResponse(**result.to_dict())


@app.post("/query", response_model=DSLResponse, tags=["dsl"])
def query_command(body: QueryRequest) -> DSLResponse:
    """Execute a natural language query against planfile via NL-DSL-LLM."""
    from planfile.dsl import DSLExecutor
    executor = DSLExecutor(project_path=body.project_path, update_guard=_guard_command_update)
    result = executor.run(body.query, allow_llm_fallback=body.allow_llm_fallback)
    if result.error and str(result.error).startswith("planfile_store_lock_timeout"):
        raise StoreLockTimeoutError("planfile_store_lock_timeout")
    return DSLResponse(**result.to_dict())


@app.post("/api/assistant/execute", tags=["assistant"])
def assistant_execute(body: AssistantActionRequest):
    """Execute a confirmed conversational action (create, update, block)."""
    from planfile import Planfile, TicketSource
    pf = Planfile(body.project_path)
    action = (body.action or "").lower()

    if action in ("create_ticket", "create"):
        name = body.name or body.title
        if not name:
            return JSONResponse(status_code=400, content={"ok": False, "error": "Nazwa zadania jest wymagana (name required)"})
        priority = (body.priority or "normal").lower()
        sprint = body.sprint or "current"
        ticket = pf.create_ticket(
            name=name,
            priority=priority,
            sprint=sprint,
            source=TicketSource(tool="conversational_assistant"),
        )
        return {
            "ok": True,
            "message": f"Utworzono zadanie {ticket.id}: {ticket.name}",
            "ticket": ticket.model_dump(mode="json", exclude_none=True),
        }

    if action in ("update_status", "status", "done"):
        ticket_id = body.ticket_id
        if not ticket_id:
            return JSONResponse(status_code=400, content={"ok": False, "error": "Identyfikator zadania (ticket_id) jest wymagany"})
        status = body.status or "done"
        _guard_command_update(pf, ticket_id, {"status": status})
        ticket = pf.update_ticket(ticket_id, status=status)
        if not ticket:
            return JSONResponse(status_code=404, content={"ok": False, "error": f"Nie znaleziono zadania {ticket_id}"})
        return {
            "ok": True,
            "message": f"Zaktualizowano status zadania {ticket_id} na '{status}'",
            "ticket": ticket.model_dump(mode="json", exclude_none=True),
        }

    if action in ("change_priority", "priority"):
        ticket_id = body.ticket_id
        if not ticket_id:
            return JSONResponse(status_code=400, content={"ok": False, "error": "Identyfikator zadania (ticket_id) jest wymagany"})
        priority = (body.priority or "normal").lower()
        ticket = pf.update_ticket(ticket_id, priority=priority)
        if not ticket:
            return JSONResponse(status_code=404, content={"ok": False, "error": f"Nie znaleziono zadania {ticket_id}"})
        return {
            "ok": True,
            "message": f"Zmieniono priorytet zadania {ticket_id} na '{priority}'",
            "ticket": ticket.model_dump(mode="json", exclude_none=True),
        }

    if action in ("block_ticket", "block"):
        ticket_id = body.ticket_id
        if not ticket_id:
            return JSONResponse(status_code=400, content={"ok": False, "error": "Identyfikator zadania (ticket_id) jest wymagany"})
        ticket = pf.block_ticket(ticket_id, reason=body.reason)
        if not ticket:
            return JSONResponse(status_code=404, content={"ok": False, "error": f"Nie znaleziono zadania {ticket_id}"})
        return {
            "ok": True,
            "message": f"Zablokowano zadanie {ticket_id}",
            "ticket": ticket.model_dump(mode="json", exclude_none=True),
        }

    return JSONResponse(status_code=400, content={"ok": False, "error": f"Nieobsługiwana akcja: {body.action}"})



@app.get("/dsl/help", tags=["dsl"])
def dsl_help():
    """Return DSL command reference."""
    from planfile.dsl import DSLCommand, DSLExecutor
    executor = DSLExecutor()
    result = executor.execute(DSLCommand(verb="help"))
    return {"help": result.message}


# ── WebSocket ──────────────────────────────────────────────────────────────────

class ConnectionManager:
    def __init__(self):
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, message: dict):
        async def send(ws: WebSocket) -> None:
            try:
                await asyncio.wait_for(ws.send_json(message), timeout=1.0)
            except Exception:
                self.disconnect(ws)

        # A persisted ticket mutation must not look like a failed request just
        # because one dashboard tab stopped consuming its WebSocket. Deliver
        # to clients concurrently and bound the whole broadcast by the
        # per-client timeout; unreachable clients are removed from the set.
        await asyncio.gather(*(send(ws) for ws in list(self.active)))


_manager = ConnectionManager()
_EVENT_HISTORY_LIMIT = 200
_event_history: deque[dict[str, Any]] = deque(maxlen=_EVENT_HISTORY_LIMIT)
_watch_task: asyncio.Task | None = None
_archive_maintenance_task: asyncio.Task | None = None
_ticket_index_maintenance_task: asyncio.Task | None = None
_watch_snapshot: dict[str, str] = {}
_watch_source_signature: tuple = ()


def _event_queue(event: dict[str, Any]) -> str:
    if event.get("queue"):
        return str(event["queue"])
    ticket = event.get("ticket")
    if not isinstance(ticket, dict):
        return "default"
    execution = ticket.get("execution")
    if not isinstance(execution, dict):
        return "default"
    return str(execution.get("queue") or "default")


def _event_ticket_id(event: dict[str, Any]) -> str:
    ticket_id = event.get("ticket_id")
    if ticket_id and ticket_id != "-":
        return str(ticket_id)

    ticket = event.get("ticket")
    if isinstance(ticket, dict) and ticket.get("id"):
        return str(ticket["id"])

    details = event.get("details")
    if isinstance(details, dict) and details.get("ticket_id"):
        return str(details["ticket_id"])

    return ""


def _remember_event(event: dict[str, Any]) -> None:
    _event_history.append(event)


def _remember_durable_event(event: dict[str, Any]) -> None:
    """Keep the dashboard event and its compact durable forensic projection."""
    _remember_event(event)
    append = getattr(get_planfile().store, "append_management_event", None)
    if not callable(append):
        return
    try:
        append(event)
    except Exception as exc:  # pragma: no cover - logging must not mask the event
        __import__("logging").getLogger("planfile.api").warning(
            "forensic management event was not persisted: %s", exc
        )


def _ticket_signature(ticket) -> str:
    data = ticket.model_dump(mode="json", exclude_none=True)
    execution = data.get("execution") or {}
    return json.dumps(
        {
            "status": data.get("status"),
            "priority": data.get("priority"),
            "name": data.get("name"),
            "updated_at": data.get("updated_at"),
            "execution_state": execution.get("state"),
            "execution_queue": execution.get("queue"),
            "execution_assigned_to": execution.get("assigned_to"),
            "execution_last_error": execution.get("last_error"),
            "execution_finished_at": execution.get("finished_at"),
        },
        sort_keys=True,
    )


def _current_ticket_snapshot() -> tuple[tuple, dict[str, str], dict[str, Any]]:
    pf = get_planfile()
    tickets = pf.list_tickets(sprint="current")
    snapshot = {ticket.id: _ticket_signature(ticket) for ticket in tickets}
    by_id = {ticket.id: ticket for ticket in tickets}
    return _ticket_snapshot_signature(pf, "current"), snapshot, by_id


async def _watch_planfile_changes(interval_seconds: float = 3.0) -> None:
    """Broadcast status changes made outside this API, such as CLI updates."""
    global _watch_snapshot, _watch_source_signature
    try:
        _watch_source_signature, _watch_snapshot, _ = await asyncio.to_thread(
            _current_ticket_snapshot
        )
    except Exception as exc:  # pragma: no cover - defensive runtime telemetry
        _watch_snapshot = {}
        _watch_source_signature = ()
        _remember_event(
            {
                "type": "dashboard",
                "action": "watch-error",
                "ticket_id": "-",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "ticket": {"execution": {"state": "failed", "last_error": str(exc)}},
            }
        )

    while True:
        await asyncio.sleep(interval_seconds)
        try:
            pf = get_planfile()
            source_signature = await asyncio.to_thread(
                _ticket_snapshot_signature, pf, "current"
            )
            if source_signature == _watch_source_signature:
                continue
            source_signature, current, by_id = await asyncio.to_thread(
                _current_ticket_snapshot
            )
        except Exception as exc:  # pragma: no cover - defensive runtime telemetry
            payload = {
                "type": "dashboard",
                "action": "watch-error",
                "ticket_id": "-",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "ticket": {"execution": {"state": "failed", "last_error": str(exc)}},
            }
            _remember_event(payload)
            await _manager.broadcast(payload)
            continue

        previous = _watch_snapshot
        for ticket_id, signature in current.items():
            old_signature = previous.get(ticket_id)
            if old_signature is None:
                await _broadcast_ticket_event("ticket.external.changed", "external-create", by_id[ticket_id])
            elif old_signature != signature:
                await _broadcast_ticket_event("ticket.external.changed", "external-update", by_id[ticket_id])
        _watch_snapshot = current
        _watch_source_signature = source_signature


async def _archive_history_daily(interval_seconds: float = 300.0) -> None:
    """Run the idempotent history sweep once on startup and per UTC date."""
    last_run_date = None
    while True:
        today = datetime.now(timezone.utc).date()
        if today != last_run_date:
            try:
                report = await asyncio.to_thread(
                    get_planfile().store.archive_completed
                )
            except Exception as exc:  # pragma: no cover - defensive runtime telemetry
                _remember_durable_event(
                    {
                        "type": "management.event",
                        "action": "daily-history-error",
                        "ticket_id": "-",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "source": "planfile",
                        "tool": "planfile.api",
                        "level": "error",
                        "status": "failed",
                        "message": "daily terminal-ticket history sweep failed",
                        "details": {"error": str(exc)},
                    }
                )
            else:
                last_run_date = today
                if report.get("archived"):
                    try:
                        await asyncio.to_thread(
                            _persist_current_locator_snapshot, get_planfile().store
                        )
                    except Exception:  # pragma: no cover - best-effort metadata sync
                        pass
                    _remember_durable_event(
                        {
                            "type": "management.event",
                            "action": "daily-history",
                            "ticket_id": "-",
                            "created_at": datetime.now(timezone.utc).isoformat(),
                            "source": "planfile",
                            "tool": "planfile.api",
                            "level": "info",
                            "status": "done",
                            "message": "terminal tickets moved to daily history",
                            "details": report,
                        }
                    )
        await asyncio.sleep(interval_seconds)


def _persist_current_locator_snapshot(store, index=None) -> bool:
    """Persist the verified locator while the SQLite projection matches sources."""
    if not store.ticket_index_enabled():
        return False
    index = index or store._sqlite_ticket_index()
    signature = store._ticket_index_signature()
    if not index.is_current(signature):
        return False
    from planfile.core.index_repair import capture_locator_snapshot, persist_locator_snapshot

    snapshot = capture_locator_snapshot(store, signature)
    if snapshot is None:
        return False
    return persist_locator_snapshot(index, signature, snapshot)


def _repair_ticket_index(*, locator_snapshot=None) -> dict:
    """Repair the newest state without requiring a quiet writer interval."""
    store = get_planfile().store
    index = store._sqlite_ticket_index()
    if not store.ticket_index_enabled():
        return index.status()
    if time.monotonic() < store._ticket_index_rebuild_deferred_until:
        raise TicketIndexContentionError(
            "ticket_index_rebuild_deferred_after_source_contention"
        )
    signature = store._ticket_index_signature()
    if index.is_current(signature):
        return index.status(signature) | {"rebuilt": False}
    # Non-blocking lock probe coalesces multi-worker background loops without
    # pinning an AnyIO worker thread for LOCK_TIMEOUT_SECONDS.
    try:
        with store.ticket_index_rebuild_lock(timeout_seconds=0.0):
            signature = store._ticket_index_signature()
            if index.is_current(signature):
                return index.status(signature) | {"rebuilt": False}
            from planfile.core.index_repair import reconcile_index

            try:
                repaired = reconcile_index(store, index, locator_snapshot=locator_snapshot)
            except sqlite3.DatabaseError as exc:
                from planfile.core.sqlite_index import _is_sqlite_contention

                if _is_sqlite_contention(exc):
                    raise TicketIndexContentionError("ticket_index_repair_busy") from exc
                # The existing full-rebuild path handles damaged
                # projections through the store's normal recovery protocol.
                repaired = None
            if repaired is not None:
                return repaired
            result = store._rebuild_ticket_index_unlocked(index, force=False)
            if isinstance(result, dict) and result.get("current"):
                _persist_current_locator_snapshot(store, index)
            return result
    except StoreLockTimeoutError:
        return {"rebuilt": False, "coalesced": True}


async def _maintain_ticket_index(interval_seconds: float = 3.0) -> None:
    """Coalesce stale-index repair away from latency-sensitive API requests."""
    from planfile.core.index_repair import capture_locator_snapshot, persist_locator_snapshot

    locator_snapshot = None
    locator_snapshot_saved = False
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            store = get_planfile().store
            if not store.ticket_index_enabled():
                continue
            signature = await asyncio.to_thread(store._ticket_index_signature)
            index = store._sqlite_ticket_index()
            if await asyncio.to_thread(index.is_current, signature):
                if locator_snapshot is None or not locator_snapshot.matches(store, signature):
                    locator_snapshot = await asyncio.to_thread(capture_locator_snapshot, store, signature)
                    locator_snapshot_saved = False
                if locator_snapshot is not None and not locator_snapshot_saved:
                    locator_snapshot_saved = await asyncio.to_thread(
                        persist_locator_snapshot, index, signature, locator_snapshot
                    )
                continue
            if locator_snapshot is None:
                await asyncio.to_thread(_repair_ticket_index)
            else:
                await asyncio.to_thread(_repair_ticket_index, locator_snapshot=locator_snapshot)
        except (StoreLockTimeoutError, TicketIndexContentionError):
            # Another worker or request already owns .rebuild.lock or deferred
            # rebuilds after contention; retry quietly on the next tick.
            continue
        except Exception as exc:  # pragma: no cover - defensive runtime telemetry
            __import__("logging").getLogger("planfile.api").warning(
                "ticket index background repair failed: %s", exc
            )


async def _start_ticket_index_maintenance() -> None:
    global _ticket_index_maintenance_task
    if maintenance_disabled_for_standby("PLANFILE_DISABLE_INDEX_MAINTENANCE"):
        return
    if (
        _ticket_index_maintenance_task is None
        or _ticket_index_maintenance_task.done()
    ):
        _ticket_index_maintenance_task = asyncio.create_task(
            _maintain_ticket_index(interval_seconds=3.0)
        )


async def _stop_ticket_index_maintenance() -> None:
    global _ticket_index_maintenance_task
    if _ticket_index_maintenance_task is None:
        return
    _ticket_index_maintenance_task.cancel()
    try:
        await _ticket_index_maintenance_task
    except asyncio.CancelledError:
        pass
    _ticket_index_maintenance_task = None


async def _start_archive_maintenance() -> None:
    global _archive_maintenance_task
    if maintenance_disabled_for_standby("PLANFILE_DISABLE_ARCHIVE_MAINTENANCE"):
        return
    if _archive_maintenance_task is None or _archive_maintenance_task.done():
        _archive_maintenance_task = asyncio.create_task(
            _archive_history_daily(interval_seconds=300.0)
        )


async def _stop_archive_maintenance() -> None:
    global _archive_maintenance_task
    if _archive_maintenance_task is None:
        return
    _archive_maintenance_task.cancel()
    try:
        await _archive_maintenance_task
    except asyncio.CancelledError:
        pass
    _archive_maintenance_task = None


async def _start_planfile_watcher() -> None:
    global _watch_task
    if is_read_only_mode():
        return
    _remember_durable_event(
        {
            "type": "management.event",
            "action": "started",
            "ticket_id": "-",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source": "planfile",
            "tool": "planfile.api",
            "queue": "koru-management",
            "level": "info",
            "status": "running",
            "message": "planfile API server started",
            "details": {"watcher_enabled": os.environ.get("PLANFILE_DISABLE_WATCHER") != "1"},
        }
    )
    if os.environ.get("PLANFILE_DISABLE_WATCHER") == "1":
        return
    if _watch_task is None or _watch_task.done():
        _watch_task = asyncio.create_task(
            _watch_planfile_changes(interval_seconds=3.0)
        )


async def _stop_planfile_watcher() -> None:
    global _watch_task
    if _watch_task is None:
        return
    _watch_task.cancel()
    try:
        await _watch_task
    except asyncio.CancelledError:
        pass
    _watch_task = None


@app.get("/events", tags=["events"])
def list_events(
    response: Response,
    limit: int = Query(100, ge=1, le=500),
    queue: str | None = Query(None),
    ticket_id: str | None = Query(None),
):
    """Return recent ticket events for dashboards that reconnect late."""
    response.headers.update(NO_STORE_HEADERS)
    events = list(_event_history)
    if queue:
        events = [event for event in events if _event_queue(event) == queue]
    if ticket_id:
        events = [event for event in events if _event_ticket_id(event) == ticket_id]
    return events[-limit:]


@app.post("/events/test", tags=["events"])
async def create_test_event(body: TestEventRequest):
    """Broadcast a synthetic dashboard event without mutating a real ticket."""
    created_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "type": "dashboard.test",
        "action": "error",
        "ticket_id": "TEST",
        "created_at": created_at,
        "ticket": {
            "id": "TEST",
            "name": body.message,
            "execution": {
                "queue": body.queue,
                "state": body.state,
                "last_error": body.message,
                "updated_at": created_at,
            },
        },
    }
    _remember_durable_event(payload)
    await _manager.broadcast(payload)
    return payload


@app.post("/events/ingest", tags=["events"])
async def ingest_management_event(body: ManagementEventRequest):
    """Ingest a management-layer event for dashboards and operators."""
    ticket_id = str(body.ticket_id or body.details.get("ticket_id") or "-")
    details = dict(body.details)
    if ticket_id != "-":
        details.setdefault("ticket_id", ticket_id)
    payload = {
        "type": "management.event",
        "action": body.action,
        "ticket_id": ticket_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source": body.source,
        "tool": body.tool,
        "queue": body.queue,
        "level": body.level,
        "status": body.status,
        "message": body.message,
        "actor": body.actor,
        "correlation_id": body.correlation_id,
        "causation_id": body.causation_id,
        "receipt_ref": body.receipt_ref,
        "reason": body.reason,
        "decision": body.decision,
        "outcome": body.outcome,
        "error": body.error,
        "idempotency_key": body.idempotency_key,
        "details": details,
    }
    _remember_durable_event(payload)
    await _manager.broadcast(payload)
    return payload


def _runtime_context_project() -> Path:
    return get_planfile().store.project_dir


def _runtime_context_source_project() -> Path:
    configured = os.environ.get("PLANFILE_RUNTIME_CONTEXT_ROOT", "").strip()
    return Path(configured).resolve() if configured else _runtime_context_project()


@app.get("/api/runtime-context", tags=["runtime-context"])
def get_runtime_context():
    return build_runtime_context(
        _runtime_context_source_project(),
        config_project=_runtime_context_project(),
    )


@app.get("/api/runtime-context/config", tags=["runtime-context"])
def get_runtime_context_config():
    return load_runtime_context_config(_runtime_context_project())


@app.put("/api/runtime-context/config", tags=["runtime-context"])
def update_runtime_context_config(body: RuntimeContextConfigRequest):
    unknown = sorted(set(body.enabled) - set(DEFAULT_RUNTIME_CONFIG["enabled"]))
    if unknown:
        raise HTTPException(400, f"config_path_not_writable:runtime.enabled.{unknown[0]}")
    changes = {
        **{
            f"runtime.enabled.{name}": body.enabled.get(name, default)
            for name, default in DEFAULT_RUNTIME_CONFIG["enabled"].items()
        },
        "runtime.overrides": body.overrides,
    }
    try:
        get_planfile().configuration.set_many(
            changes,
            actor="runtime-context-api",
            reason="replace runtime context configuration",
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return load_runtime_context_config(_runtime_context_project())


@app.get("/runtime-context", response_class=HTMLResponse, tags=["runtime-context"])
def runtime_context_page():
    return HTMLResponse(_runtime_context_html(), headers=NO_STORE_HEADERS)


def _runtime_context_html() -> str:
    return r"""<!doctype html>
<html lang="pl">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Planfile Runtime Context</title>
  <style>
    :root { color-scheme: dark; }
    body { margin: 0; font-family: Inter, system-ui, sans-serif; background: #020617; color: #e5e7eb; }
    header { position: sticky; top: 0; z-index: 2; padding: 16px 24px; border-bottom: 1px solid #1e293b; background: rgba(15,23,42,.96); backdrop-filter: blur(10px); }
    h1 { margin: 0 0 6px; font-size: 24px; }
    h2 { margin: 0 0 12px; font-size: 18px; }
    h3 { margin: 14px 0 8px; font-size: 15px; color: #bae6fd; }
    button { cursor: pointer; border: 1px solid #334155; border-radius: 10px; padding: 8px 12px; color: #e5e7eb; background: #0f172a; }
    button.primary { border-color: #0284c7; background: #0369a1; }
    main { display: grid; grid-template-columns: 280px 1fr; gap: 18px; padding: 18px; }
    aside, section { border: 1px solid #1e293b; border-radius: 14px; background: #0f172a; padding: 16px; }
    label { display: flex; align-items: center; gap: 8px; margin: 10px 0; color: #cbd5e1; }
    input[type="checkbox"] { width: 18px; height: 18px; }
    .toolbar { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; }
    .card { border: 1px solid #334155; border-radius: 12px; padding: 14px; background: #111827; }
    .muted { color: #94a3b8; }
    .pill { display: inline-block; margin: 2px; padding: 3px 8px; border-radius: 999px; background: #1e293b; color: #bfdbfe; font-size: 12px; }
    pre { overflow: auto; max-height: 520px; padding: 12px; border-radius: 10px; background: #020617; border: 1px solid #1e293b; }
    code { color: #bae6fd; }
    .copyable-code { position: relative; margin: 8px 0; }
    .copyable-code pre { margin: 0; padding-top: 46px; }
    .copy-control { position: absolute; top: 8px; right: 8px; z-index: 2; padding: 5px 9px; font-size: 11px; }
    .copy-control.copied { border-color: #16a34a; color: #bbf7d0; }
    .summary { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 8px; }
    .summary span { padding: 6px 10px; border-radius: 999px; background: #172554; color: #bfdbfe; }
    a { color: #7dd3fc; text-decoration: none; }
    @media (max-width: 820px) { main { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
<header>
  <h1>Topology / Runtime Context</h1>
  <div class="muted">Systemy, biblioteki, algorytmy, API, aplikacje i pipeline’y aktualnego projektu planfile.</div>
  <div class="summary" id="summary"></div>
</header>
<main>
  <aside>
    <h2>Widoczność sekcji</h2>
    <div id="checks"></div>
    <div class="toolbar">
      <button class="primary" onclick="saveConfig()">Zapisz</button>
      <button onclick="loadContext()">Odśwież</button>
      <button onclick="showRaw()">JSON</button>
    </div>
    <p class="muted">Checkboxy zapisują konfigurację w <code>.koru/runtime-context.json</code>.</p>
    <p><a href="/">← dashboard</a></p>
  </aside>
  <section>
    <div id="content"></div>
  </section>
</main>
<script>
const labels = {
  systems: 'Systemy / kontenery', libraries: 'Biblioteki i zależności', algorithms: 'Algorytmy',
  apis: 'API', applications: 'Aplikacje', pipelines: 'Pipeline’y / taski', topology: 'Graf topologii'
};
let ctx = null;
let cfg = null;
async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let detail = '';
    try { detail = (await response.json()).detail || ''; } catch { /* response was not JSON */ }
    throw new Error(detail || `${url} returned HTTP ${response.status}`);
  }
  return response.json();
}
function showError(error) {
  document.getElementById('content').innerHTML = `<pre>${escapeHtml(String(error))}</pre>`;
}
async function loadContext() {
  try {
    ctx = await fetchJson('/api/runtime-context', {cache: 'no-store'});
    cfg = ctx.config;
    renderChecks(); renderSummary(); renderContent();
  } catch (error) { showError(error); }
}
function renderChecks() {
  document.getElementById('checks').innerHTML = Object.entries(labels).map(([key, label]) =>
    `<label><input type="checkbox" data-key="${key}" ${cfg.enabled[key] ? 'checked' : ''}> ${label}</label>`
  ).join('');
}
function renderSummary() {
  const s = ctx.summary || {};
  document.getElementById('summary').innerHTML = [
    `project: ${s.project || '-'}`, `version: ${s.version || '-'}`, `services: ${s.services || 0}`,
    `workspaces: ${s.workspaces || 0}`, `pipelines: ${s.pipelines || 0}`, `topology nodes: ${s.topology_nodes || 0}`
  ].map(v => `<span>${escapeHtml(v)}</span>`).join('');
}
async function saveConfig() {
  const enabled = {};
  document.querySelectorAll('input[type="checkbox"]').forEach(input => enabled[input.dataset.key] = input.checked);
  cfg = await fetchJson('/api/runtime-context/config', {
    method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({...cfg, enabled})
  });
  await loadContext();
}
function showRaw() { document.getElementById('content').innerHTML = `<pre>${escapeHtml(JSON.stringify(ctx, null, 2))}</pre>`; }
function renderContent() {
  const parts = [];
  if (ctx.systems?.length) parts.push(section('Systemy', ctx.systems.map(service => card(
    service.name,
    [`compose: ${(service.compose_files || []).join(', ')}`, `ports: ${(service.ports || []).join(', ') || '-'}`, `depends: ${(service.depends_on || []).join(', ') || '-'}`],
    Object.keys(service.environment || {}).slice(0, 12)
  )).join('')));
  if (ctx.libraries?.node || ctx.libraries?.python) parts.push(section('Biblioteki', [
    ctx.libraries.node ? card(`Node: ${ctx.libraries.node.name}`, [ctx.libraries.node.description || '', `workspaces: ${(ctx.libraries.node.workspaces || []).length}`], Object.keys(ctx.libraries.node.dependencies || {}).concat(Object.keys(ctx.libraries.node.devDependencies || {}))) : '',
    ctx.libraries.python ? card(`Python: ${ctx.libraries.python.name}`, [ctx.libraries.python.description || '', `version: ${ctx.libraries.python.version || '-'}`], ctx.libraries.python.dependencies || []) : ''
  ].join('')));
  if (ctx.algorithms?.length) parts.push(section('Algorytmy', ctx.algorithms.map(a => card(a.name, [a.role, a.source], [])).join('')));
  if (ctx.apis?.length) parts.push(section('API', ctx.apis.map(a => card(a.name, [a.base_url], a.endpoints || [])).join('')));
  if (ctx.applications?.length) parts.push(section('Aplikacje', ctx.applications.map(a => card(a.name, [a.role, a.url], [])).join('')));
  if (ctx.pipelines?.length) parts.push(section('Pipeline’y', ctx.pipelines.map(p => card(p.name, [p.description || '-', p.interactive ? 'interactive' : 'batch'], [])).join('')));
  if (ctx.topology?.node_count !== undefined) parts.push(section('Topologia', card('TestQL topology', [`nodes: ${ctx.topology.node_count}`, `edges: ${ctx.topology.edge_count}`, `traces: ${ctx.topology.trace_count}`, `confidence: ${ctx.topology.confidence || '-'}`], (ctx.topology.metadata?.source_types || [])) + `<pre>${escapeHtml(JSON.stringify({nodes: ctx.topology.nodes, edges: ctx.topology.edges, traces: ctx.topology.traces}, null, 2))}</pre>`));
  document.getElementById('content').innerHTML = parts.join('') || '<p class="muted">Brak aktywnych sekcji. Włącz sekcje checkboxami.</p>';
}
function section(title, html) { return `<h2>${escapeHtml(title)}</h2><div class="grid">${html}</div>`; }
function card(title, lines, pills) { return `<div class="card"><h3>${escapeHtml(title || '-')}</h3>${(lines || []).filter(Boolean).map(line => `<div class="muted">${escapeHtml(String(line))}</div>`).join('')}<div>${(pills || []).slice(0, 30).map(p => `<span class="pill">${escapeHtml(String(p))}</span>`).join('')}</div></div>`; }
function escapeHtml(value) { return String(value).replace(/[&<>'"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch])); }
async function copyText(text) {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
  const field=document.createElement('textarea');field.value=text;field.style.position='fixed';field.style.opacity='0';document.body.append(field);field.select();document.execCommand('copy');field.remove();
}
function enhanceCopyBlocks(root=document) {
  const blocks=[...(root.matches?.('pre:not([data-copy-enhanced])')?[root]:[]),...(root.querySelectorAll?.('pre:not([data-copy-enhanced])')||[])];
  for(const pre of blocks){pre.dataset.copyEnhanced='';const wrap=document.createElement('div');wrap.className='copyable-code';const button=document.createElement('button');button.type='button';button.className='copy-control';button.textContent='Kopiuj';pre.before(wrap);wrap.append(pre,button);}
}
function installCopyBlocks(){enhanceCopyBlocks();new MutationObserver(records=>records.forEach(record=>record.addedNodes.forEach(node=>{if(node.nodeType===1)enhanceCopyBlocks(node)}))).observe(document.body,{childList:true,subtree:true});document.addEventListener('click',async event=>{const button=event.target.closest('.copy-control');if(!button)return;const pre=button.closest('.copyable-code')?.querySelector('pre');if(!pre)return;await copyText(pre.textContent);button.textContent='Skopiowano';button.classList.add('copied');setTimeout(()=>{button.textContent='Kopiuj';button.classList.remove('copied')},1600);});}
installCopyBlocks();
loadContext();
</script>
</body>
</html>"""


def _dashboard_html() -> str:
    """Return the small built-in queue dashboard."""
    return r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>planfile queue</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #101114;
      --panel: #181b20;
      --panel-2: #20242b;
      --text: #f4f6f8;
      --muted: #a8b0ba;
      --line: #303640;
      --ok: #53d18a;
      --warn: #f5c451;
      --err: #ff6b6b;
      --info: #7ab8ff;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font: 14px/1.5 ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }
    header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      padding: 18px 22px;
      border-bottom: 1px solid var(--line);
      background: #14171c;
      position: sticky;
      top: 0;
      z-index: 2;
    }
    h1 { font-size: 18px; margin: 0; font-weight: 650; }
    main {
      display: grid;
      grid-template-columns: minmax(280px, 360px) minmax(300px, 420px) minmax(320px, 440px) minmax(240px, 1fr);
      gap: 16px;
      padding: 16px;
    }
    section {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      min-width: 0;
    }
    .section-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 12px 14px;
      border-bottom: 1px solid var(--line);
    }
    h2 { font-size: 14px; margin: 0; color: var(--muted); font-weight: 620; }
    button {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 7px 10px;
      cursor: pointer;
    }
    button:hover { border-color: var(--info); }
    select {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 7px 10px;
    }
    .status {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      color: var(--muted);
      white-space: nowrap;
    }
    .dot {
      width: 9px;
      height: 9px;
      border-radius: 50%;
      background: var(--warn);
      display: inline-block;
    }
    .dot.ok { background: var(--ok); }
    .dot.err { background: var(--err); }
    .controls { display: flex; flex-wrap: wrap; gap: 8px; }
    .toolbar {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      padding: 12px 14px;
      border-bottom: 1px solid var(--line);
    }
    .metrics {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
      padding: 14px;
    }
    .metric {
      background: var(--panel-2);
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 12px;
    }
    .metric strong { display: block; font-size: 24px; line-height: 1.1; }
    .metric span { color: var(--muted); }
    .list, .events, .detail { max-height: calc(100vh - 178px); overflow: auto; }
    .ticket, .event {
      border-bottom: 1px solid var(--line);
      padding: 10px 14px;
    }
    .ticket {
      cursor: pointer;
      outline: 0;
    }
    .ticket:hover, .ticket:focus-visible {
      background: #1c2026;
    }
    .ticket.selected {
      background: #202936;
      box-shadow: inset 3px 0 0 var(--info);
    }
    .ticket:last-child, .event:last-child { border-bottom: 0; }
    .title { font-weight: 620; word-break: break-word; }
    .meta { color: var(--muted); margin-top: 4px; display: flex; flex-wrap: wrap; gap: 8px; }
    .pill {
      display: inline-flex;
      align-items: center;
      border: 1px solid var(--line);
      border-radius: 999px;
      padding: 1px 8px;
      color: var(--muted);
      background: #15181d;
    }
    .pill.failed, .pill.error { color: var(--err); border-color: #6a3333; }
    .pill.running { color: var(--info); border-color: #31516f; }
    .pill.done { color: var(--ok); border-color: #2b6040; }
    .pill.waiting_input { color: var(--warn); border-color: #715d2c; }
    .empty { color: var(--muted); padding: 14px; }
    .new-ticket {
      padding: 14px;
      border-top: 1px solid var(--line);
    }
    .new-ticket h3 {
      margin: 0 0 10px;
      font-size: 13px;
      color: var(--muted);
      font-weight: 620;
    }
    .form-grid { display: grid; gap: 10px; }
    .form-row {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      align-items: flex-end;
    }
    .form-row label.field {
      display: flex;
      flex-direction: column;
      gap: 4px;
      color: var(--muted);
      font-size: 12px;
      min-width: 100px;
      flex: 1;
    }
    .form-row input, .form-row textarea, .form-row select {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 8px 10px;
      font: inherit;
    }
    .form-row textarea { min-height: 72px; resize: vertical; width: 100%; }
    .form-msg { font-size: 12px; margin-top: 8px; min-height: 1.2em; }
    .form-msg.err { color: var(--err); }
    .form-msg.ok { color: var(--ok); }
    label.field-block {
      display: flex;
      flex-direction: column;
      gap: 4px;
      color: var(--muted);
      font-size: 12px;
    }
    .detail { padding: 14px; }
    .detail h3 {
      margin: 0 0 10px;
      font-size: 17px;
      line-height: 1.25;
    }
    .detail-block {
      border-top: 1px solid var(--line);
      padding-top: 12px;
      margin-top: 12px;
    }
    .detail-block h4 {
      margin: 0 0 8px;
      color: var(--muted);
      font-size: 12px;
      text-transform: uppercase;
      letter-spacing: 0;
    }
    .kv {
      display: grid;
      grid-template-columns: minmax(96px, 150px) minmax(0, 1fr);
      gap: 6px 10px;
      color: var(--muted);
    }
    .kv strong { color: var(--text); font-weight: 560; word-break: break-word; }
    .timeline { display: grid; gap: 10px; }
    .timeline-item {
      border-left: 3px solid var(--line);
      padding-left: 10px;
    }
    .timeline-item.error, .timeline-item.failed { border-left-color: var(--err); }
    .timeline-item.warning, .timeline-item.waiting_input { border-left-color: var(--warn); }
    .timeline-item.info, .timeline-item.running { border-left-color: var(--info); }
    .timeline-item.done, .timeline-item.completed { border-left-color: var(--ok); }
    .related { display: flex; flex-wrap: wrap; gap: 8px; }
    .related .pill { cursor: pointer; }
    .tabs {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin: 12px 0;
    }
    .tab.active {
      border-color: var(--info);
      color: var(--text);
      background: #213048;
    }
    .detail-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      margin: 0 0 12px;
    }
    .detail-actions .copy-feedback {
      font-size: 12px;
      color: var(--ok);
    }
    .detail-actions .copy-feedback.err {
      color: var(--err);
    }
    .detail-actions a {
      display: inline-flex;
      align-items: center;
      padding: 7px 10px;
      border: 1px solid var(--line);
      border-radius: 6px;
      color: var(--text);
      background: var(--panel-2);
      text-decoration: none;
    }
    .ticket-response {
      margin: 0 0 14px;
      padding: 12px;
      border: 1px solid #31516f;
      border-radius: 8px;
      background: #182230;
    }
    .ticket-response h4 {
      margin: 0 0 8px;
      font-size: 13px;
    }
    .ticket-response textarea {
      min-height: 110px;
      width: 100%;
      resize: vertical;
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 9px 10px;
      font: inherit;
    }
    .ticket-response .response-controls {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      gap: 10px;
      margin-top: 10px;
    }
    .ticket-response .response-controls label {
      display: flex;
      flex-direction: column;
      gap: 4px;
      color: var(--muted);
      font-size: 12px;
    }
    .ticket-response .response-controls button { margin-left: auto; }
    .ticket-response .form-msg { flex-basis: 100%; }
    pre {
      margin: 8px 0 0;
      color: var(--muted);
      white-space: pre-wrap;
      word-break: break-word;
      font-size: 12px;
    }
    .copyable-code { position: relative; margin: 8px 0; }
    .copyable-code > pre { margin: 0; padding: 42px 10px 10px; }
    .copy-control { padding: 5px 9px; font-size: 11px; line-height: 1.2; }
    .copyable-code > .copy-control { position: absolute; top: 7px; right: 7px; z-index: 2; }
    .copy-inline-control { margin-left: 5px; vertical-align: middle; }
    .copy-control.copied { border-color: var(--ok); color: var(--ok); }
    /* Conversational Assistant & Voice styles */
    .assistant-panel {
      display: flex;
      flex-direction: column;
    }
    .assistant-toolbar {
      padding: 8px 12px;
      border-bottom: 1px solid var(--line);
      background: var(--panel-2);
    }
    .suggestions-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .pill-btn {
      background: #14181f;
      border: 1px solid var(--line);
      color: var(--muted);
      border-radius: 999px;
      font-size: 11px;
      padding: 3px 8px;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .pill-btn:hover {
      border-color: var(--info);
      color: var(--text);
      background: #1d232e;
    }
    .chat-history {
      flex: 1;
      min-height: 240px;
      max-height: calc(100vh - 280px);
      overflow-y: auto;
      padding: 12px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .chat-msg {
      padding: 8px 12px;
      border-radius: 8px;
      max-width: 92%;
      font-size: 13px;
      line-height: 1.4;
      word-break: break-word;
    }
    .chat-msg.user {
      align-self: flex-end;
      background: #1e3a5f;
      border: 1px solid #2b5488;
      color: #eaf2ff;
    }
    .chat-msg.assistant {
      align-self: flex-start;
      background: var(--panel-2);
      border: 1px solid var(--line);
      color: var(--text);
    }
    .chat-msg .msg-header {
      font-size: 10px;
      color: var(--muted);
      margin-bottom: 4px;
      font-weight: 600;
      text-transform: uppercase;
    }
    .chat-msg.user .msg-header {
      color: #9ac2f4;
    }
    .chat-ticket-card {
      margin-top: 6px;
      padding: 6px 8px;
      background: #101216;
      border: 1px solid var(--line);
      border-radius: 6px;
      font-size: 12px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      cursor: pointer;
    }
    .chat-ticket-card:hover {
      border-color: var(--info);
    }
    .assistant-input-bar {
      display: flex;
      gap: 8px;
      padding: 10px 12px;
      border-top: 1px solid var(--line);
      background: #14171c;
      align-items: center;
    }
    .assistant-input-bar input {
      flex: 1;
      background: var(--panel-2);
      border: 1px solid var(--line);
      color: var(--text);
      border-radius: 6px;
      padding: 7px 10px;
      font-size: 13px;
    }
    .assistant-input-bar input:focus {
      outline: none;
      border-color: var(--info);
    }
    .mic-btn {
      background: var(--panel-2);
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 6px 10px;
      font-size: 14px;
      cursor: pointer;
      line-height: 1;
    }
    .mic-btn.recording {
      border-color: var(--err);
      color: var(--err);
      background: #381a1a;
      animation: pulse-mic 1s infinite alternate;
    }
    @keyframes pulse-mic {
      from { box-shadow: 0 0 2px var(--err); }
      to { box-shadow: 0 0 8px var(--err); }
    }
    @media (max-width: 1400px) {
      main { grid-template-columns: minmax(280px, 1fr) minmax(320px, 1fr); }
    }
    @media (max-width: 820px) {
      header { align-items: flex-start; flex-direction: column; }
      main { grid-template-columns: 1fr; }
      .list, .events, .detail, .chat-history { max-height: none; }
    }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>planfile queue dashboard <a href="/runtime-context" style="color: var(--info); font-size: 13px; margin-left: 12px; text-decoration: none;">Topology / Runtime Context</a></h1>
      <div class="status"><span id="dot" class="dot"></span><span id="status">connecting...</span></div>
    </div>
    <div class="controls">
      <button id="notify">Enable notifications</button>
      <button id="test-notify">Test notification</button>
      <button id="refresh">Refresh tickets</button>
      <button id="docs">API docs</button>
    </div>
  </header>
  <main>
    <section>
      <div class="section-head"><h2>Queue Summary</h2><span id="updated" class="status">never</span></div>
      <div class="toolbar">
        <label for="queue-filter" class="status">Queue</label>
        <select id="queue-filter">
          <option value="all">all</option>
        </select>
        <label for="status-filter" class="status">Status</label>
        <select id="status-filter">
          <option value="active">active</option>
          <option value="all">all</option>
        </select>
      </div>
      <div class="metrics">
        <div class="metric"><strong id="m-open">0</strong><span>open</span></div>
        <div class="metric"><strong id="m-running">0</strong><span>running</span></div>
        <div class="metric"><strong id="m-waiting">0</strong><span>waiting</span></div>
        <div class="metric"><strong id="m-failed">0</strong><span>failed</span></div>
      </div>
      <div class="new-ticket">
        <h3>New ticket</h3>
        <form id="new-ticket-form">
          <div class="form-grid">
            <div class="form-row">
              <label class="field">Title
                <input type="text" id="nt-name" required maxlength="500" placeholder="Short title" autocomplete="off" />
              </label>
              <label class="field">Priority
                <select id="nt-priority">
                  <option value="normal">normal</option>
                  <option value="low">low</option>
                  <option value="high">high</option>
                  <option value="critical">critical</option>
                </select>
              </label>
              <label class="field">Sprint
                <input type="text" id="nt-sprint" value="current" />
              </label>
              <label class="field">Queue
                <input type="text" id="nt-queue" placeholder="defaults from filter or default" autocomplete="off" />
              </label>
            </div>
            <label class="field-block">Description
              <textarea id="nt-desc" placeholder="Optional details"></textarea>
            </label>
            <div class="form-row">
              <label class="field">Labels
                <input type="text" id="nt-labels" placeholder="comma-separated, e.g. bug, triage" autocomplete="off" />
              </label>
              <label class="field">Executor kind
                <select id="nt-executor">
                  <option value="human">human</option>
                  <option value="shell">shell</option>
                  <option value="llm">llm</option>
                </select>
              </label>
            </div>
            <div class="form-row">
              <button type="submit" id="nt-submit">Create ticket</button>
            </div>
          </div>
          <div id="nt-msg" class="form-msg" aria-live="polite"></div>
        </form>
      </div>
      <div id="tickets-count" class="status" aria-live="polite"></div>
      <div id="tickets" class="list"></div>
    </section>
    <section>
      <div class="section-head"><h2>Ticket Detail</h2><span id="detail-status" class="status">select a ticket</span></div>
      <div id="ticket-detail" class="detail empty">Select a ticket from the queue to inspect status history, tool logs, related work, and human input blockers.</div>
    </section>
    <section class="assistant-panel" id="assistant-panel">
      <div class="section-head">
        <h2>Rozmawiaj z planem (Voice &amp; NL)</h2>
        <span id="assistant-status" class="status"><span class="dot ok"></span> gotowy</span>
      </div>
      <div class="assistant-toolbar">
        <div id="assistant-suggestions" class="suggestions-bar">
          <button type="button" class="pill-btn" data-query="co jest zablokowane?">⚠️ Zablokowane</button>
          <button type="button" class="pill-btn" data-query="co jest następne?">⚡ Następne zadanie</button>
          <button type="button" class="pill-btn" data-query="stan sprintu">📊 Stan sprintu</button>
          <button type="button" class="pill-btn" data-query="wysoki priorytet">🔥 Wysoki priorytet</button>
          <button type="button" class="pill-btn" data-query="dodaj zadanie Nowe zadanie z priorytetem wysokim">➕ Dodaj zadanie</button>
          <button type="button" class="pill-btn" data-query="pokaż otwarte zadania">📋 Otwarte</button>
        </div>
      </div>
      <div id="chat-messages" class="chat-history">
        <div class="chat-msg assistant">
          <div class="msg-header">Asystent Planu</div>
          <div class="msg-body">Cześć! Możesz rozmawiać z planem za pomocą głosu lub tekstu. Kliknij podpowiedź, napisz pytanie lub naciśnij 🎤, aby mówić.</div>
        </div>
      </div>
      <div class="assistant-input-bar">
        <button id="mic-btn" type="button" class="mic-btn" title="Naciśnij mikrofon, aby mówić (Voice-to-Text)">🎤</button>
        <input type="text" id="chat-input" placeholder="Powiedz lub wpisz np. 'co jest zablokowane?' lub 'dodaj zadanie...'" autocomplete="off" />
        <button id="chat-send" type="button">Wyślij</button>
      </div>
    </section>
    <section>
      <div class="section-head"><h2>Live Events</h2><span id="event-count" class="status">0 events</span></div>
      <div id="events" class="events"></div>
    </section>
  </main>
  <script>
    const state = {
      events: 0,
      notifications: "Notification" in window && Notification.permission === "granted",
      queue: "all",
      statusFilter: "active",
      selectedTicketId: null,
      selectedTicket: null,
      ticketEvents: [],
      detailTab: "overview",
      responseFeedback: null,
      responseSubmitting: false,
      delegationActors: [],
      seenTicketStates: new Map(),
      lastTickets: [],
    };
    const $ = (id) => document.getElementById(id);
    const dot = $("dot");
    const status = $("status");
    const ticketsEl = $("tickets");
    const eventsEl = $("events");
    const detailEl = $("ticket-detail");
    const detailStatusEl = $("detail-status");
    const detailTabs = new Set(["overview", "timeline", "logs", "raw"]);
    const commonStatusFilters = ["active", "all", "open", "in_progress", "ready", "pending", "running", "waiting_input", "waiting", "failed", "done", "canceled"];

    function normalizeTab(tab) {
      return detailTabs.has(tab) ? tab : "overview";
    }

    function applyUrlState() {
      const params = new URLSearchParams(location.search);
      state.queue = params.get("queue") || localStorage.getItem("planfile.queue") || "all";
      state.statusFilter = params.get("status") || localStorage.getItem("planfile.statusFilter") || "active";
      state.selectedTicketId = params.get("ticket") || params.get("ticket_id") || null;
      state.detailTab = normalizeTab(params.get("tab") || localStorage.getItem("planfile.detailTab") || "overview");
    }

    function syncUrlState(options = {}) {
      const params = new URLSearchParams(location.search);
      if (state.queue && state.queue !== "all") params.set("queue", state.queue);
      else params.delete("queue");
      if (state.statusFilter && state.statusFilter !== "active") params.set("status", state.statusFilter);
      else params.delete("status");
      if (state.selectedTicketId) params.set("ticket", state.selectedTicketId);
      else {
        params.delete("ticket");
        params.delete("ticket_id");
      }
      if (state.detailTab && state.detailTab !== "overview") params.set("tab", state.detailTab);
      else params.delete("tab");
      const query = params.toString();
      const nextUrl = `${location.pathname}${query ? `?${query}` : ""}${location.hash || ""}`;
      const currentUrl = `${location.pathname}${location.search}${location.hash || ""}`;
      if (nextUrl === currentUrl) return;
      const payload = { queue: state.queue, status: state.statusFilter, ticket: state.selectedTicketId, tab: state.detailTab };
      if (options.replace) history.replaceState(payload, "", nextUrl);
      else history.pushState(payload, "", nextUrl);
    }

    function setStatus(text, kind) {
      status.textContent = text;
      dot.className = "dot " + (kind || "");
    }

    function escapeHtml(value) {
      return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }[ch]));
    }

    async function copyText(text) {
      if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
      const field = document.createElement("textarea");
      field.value = text; field.style.position = "fixed"; field.style.opacity = "0";
      document.body.append(field); field.select(); document.execCommand("copy"); field.remove();
    }

    function copyCandidates(root, selector) {
      return [...(root.matches?.(selector) ? [root] : []), ...(root.querySelectorAll?.(selector) || [])];
    }

    function enhanceCopyControls(root = document) {
      for (const pre of copyCandidates(root, "pre:not([data-copy-enhanced])")) {
        pre.dataset.copyEnhanced = "";
        const wrapper = document.createElement("div"); wrapper.className = "copyable-code";
        const button = document.createElement("button"); button.type = "button"; button.className = "copy-control"; button.textContent = "Copy";
        pre.before(wrapper); wrapper.append(pre, button);
      }
      for (const code of copyCandidates(root, "code:not([data-copy-enhanced])")) {
        code.dataset.copyEnhanced = "";
        if (code.closest("pre")) continue;
        const value = code.textContent.trim();
        if (!(/[a-z][a-z0-9+.-]*:\/\/\S+/i.test(value) || /\.aql\b/i.test(value) || /^[\[{].*[\]}]$/.test(value))) continue;
        const button = document.createElement("button"); button.type = "button"; button.className = "copy-control copy-inline-control"; button.textContent = "Copy";
        code.after(button);
      }
    }

    function installCopyControls() {
      enhanceCopyControls();
      new MutationObserver((records) => records.forEach((record) => record.addedNodes.forEach((node) => { if (node.nodeType === 1) enhanceCopyControls(node); }))).observe(document.body, {childList: true, subtree: true});
      document.addEventListener("click", async (event) => {
        const button = event.target.closest(".copy-control"); if (!button) return;
        const source = button.closest(".copyable-code")?.querySelector("pre") || button.previousElementSibling;
        if (!source) return;
        await copyText(source.textContent || "");
        button.textContent = "Copied"; button.classList.add("copied");
        setTimeout(() => { button.textContent = "Copy"; button.classList.remove("copied"); }, 1600);
      });
    }

    function stringifyDetail(value) {
      if (value === null || value === undefined || value === "") return "";
      return typeof value === "string" ? value : JSON.stringify(value, null, 2);
    }

    function formatDate(value) {
      if (!value) return "-";
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return String(value);
      return date.toLocaleString();
    }

    function ticketState(ticket) {
      return ticket?.execution?.state || ticket?.status || "unknown";
    }

    function ticketEventId(event) {
      if (event?.ticket_id && event.ticket_id !== "-") return String(event.ticket_id);
      if (event?.ticket?.id) return String(event.ticket.id);
      if (event?.details?.ticket_id) return String(event.details.ticket_id);
      return "";
    }

    function isNotifiableEvent(event) {
      if (event?.type === "management.event") {
        return ["error", "failed", "warning"].includes(String(event.level || event.status || "").toLowerCase());
      }
      if (!event?.ticket) return false;
      if (event.type === "raw") return false;
      return Boolean(event.ticket_id || event.ticket.id || event.action);
    }

    function ticketSignature(ticket) {
      return `${ticket?.status || "unknown"}:${ticketState(ticket)}:${ticket?.execution?.last_error || ""}`;
    }

    function statusLabel(ticket) {
      const statusName = ticket?.status || "unknown";
      const stateName = ticketState(ticket);
      return statusName === stateName ? stateName : `${statusName}/${stateName}`;
    }

    function ticketQueue(ticket) {
      return ticket?.execution?.queue || "default";
    }

    function isFailedTicket(ticket) {
      const stateName = ticketState(ticket);
      return stateName === "failed" || stateName === "error" || Boolean(ticket?.execution?.last_error);
    }

    function isRunningTicket(ticket) {
      const stateName = ticketState(ticket);
      if (isWaitingTicket(ticket) || isFailedTicket(ticket) || stateName === "done") return false;
      return ticket?.status === "in_progress" || stateName === "running" || stateName === "in_progress";
    }

    function isWaitingTicket(ticket) {
      const stateName = ticketState(ticket);
      return stateName === "waiting_input" || stateName === "waiting";
    }

    function eventQueue(event) {
      if (event?.queue) return String(event.queue);
      return event?.ticket ? ticketQueue(event.ticket) : "default";
    }

    function eventMatchesQueue(event) {
      return state.queue === "all" || eventQueue(event) === state.queue;
    }

    function ticketLifecycleValues(ticket) {
      return new Set([
        String(ticket?.status || "unknown"),
        String(ticketState(ticket)),
      ]);
    }

    function isActiveTicket(ticket) {
      const values = ticketLifecycleValues(ticket);
      return !values.has("done") && !values.has("canceled") && !values.has("cancelled");
    }

    function ticketMatchesStatus(ticket) {
      if (state.statusFilter === "all") return true;
      if (state.statusFilter === "active") return isActiveTicket(ticket);
      return ticketLifecycleValues(ticket).has(state.statusFilter);
    }

    function eventLevel(event) {
      const raw = String(event?.level || event?.status || event?.ticket?.execution?.state || event?.action || "info").toLowerCase();
      if (["error", "failed", "failure"].includes(raw) || event?.ticket?.execution?.last_error) return "error";
      if (["warning", "warn", "waiting_input", "waiting"].includes(raw)) return "warning";
      if (["done", "completed", "ok", "success"].includes(raw)) return "done";
      if (["running", "started", "claim"].includes(raw)) return "running";
      return "info";
    }

    function notifyTicket(ticket, reason) {
      if (!state.notifications || Notification.permission !== "granted" || !ticket) return;
      const body = ticket.execution?.last_error || ticket.name || reason || "planfile event";
      new Notification(`planfile ${ticket.id || "ticket"} ${statusLabel(ticket)}`, { body });
    }

    function notify(event) {
      if (!isNotifiableEvent(event)) return;
      if (event?.type === "management.event") {
        if (!state.notifications || Notification.permission !== "granted") return;
        const body = event.message || JSON.stringify(event.details || {});
        new Notification(`${event.tool || event.source || "koru"} ${event.action || "event"}`, { body });
        return;
      }
      notifyTicket(event.ticket, event.action);
    }

    function selectedTickets(tickets) {
      return tickets.filter((ticket) => {
        const queueMatches = state.queue === "all" || ticketQueue(ticket) === state.queue;
        return queueMatches && ticketMatchesStatus(ticket);
      });
    }

    function updateQueueOptions(tickets) {
      const queues = Array.from(new Set(tickets.map(ticketQueue))).sort();
      const select = $("queue-filter");
      const html = ['<option value="all">all</option>', ...queues.map((queue) => `<option value="${escapeHtml(queue)}">${escapeHtml(queue)}</option>`)].join("");
      if (select.innerHTML !== html) select.innerHTML = html;
      if (!["all", ...queues].includes(state.queue)) state.queue = "all";
      select.value = state.queue;
    }

    function updateStatusOptions(tickets) {
      const discovered = new Set(commonStatusFilters);
      for (const ticket of tickets) {
        for (const value of ticketLifecycleValues(ticket)) {
          if (value && value !== "unknown") discovered.add(value);
        }
      }
      const statuses = Array.from(discovered);
      const labels = {
        active: "active",
        all: "all",
        in_progress: "in progress",
        waiting_input: "waiting input",
      };
      const select = $("status-filter");
      const html = statuses.map((status) => `<option value="${escapeHtml(status)}">${escapeHtml(labels[status] || status)}</option>`).join("");
      if (select.innerHTML !== html) select.innerHTML = html;
      if (!statuses.includes(state.statusFilter)) state.statusFilter = "active";
      select.value = state.statusFilter;
    }

    function scanTicketStatuses(tickets, { notifyChanges = false, resetSeen = false } = {}) {
      if (resetSeen) state.seenTicketStates.clear();
      for (const ticket of tickets) {
        const key = ticket?.id || "unknown";
        const signature = ticketSignature(ticket);
        const previous = state.seenTicketStates.get(key);
        if (notifyChanges && previous && previous !== signature) {
          notifyTicket(ticket, `status changed: ${previous} -> ${signature}`);
        } else if (notifyChanges && !previous) {
          notifyTicket(ticket, "new ticket detected by dashboard polling");
        }
        state.seenTicketStates.set(key, signature);
      }
    }

    function resetEvents() {
      state.events = 0;
      eventsEl.innerHTML = "";
      $("event-count").textContent = "0 events";
    }

    function renderTickets(tickets) {
      $("tickets-count").textContent = `${tickets.length} ticket${tickets.length === 1 ? "" : "s"} shown`;
      ticketsEl.innerHTML = tickets
        .map((t) => {
          const stateName = ticketState(t);
          const queue = ticketQueue(t);
          const selectedClass = t.id === state.selectedTicketId ? " selected" : "";
          return `
            <div class="ticket${selectedClass}" data-ticket-id="${escapeHtml(t.id)}" role="button" tabindex="0">
              <div class="title">${escapeHtml(t.id)} ${escapeHtml(t.name)}</div>
              <div class="meta">
                <span class="pill ${escapeHtml(stateName)}">${escapeHtml(stateName)}</span>
                <span class="pill">${escapeHtml(t.priority || "normal")}</span>
                <span class="pill">${escapeHtml(queue)}</span>
              </div>
            </div>
          `;
        })
        .join("") || '<div class="empty">No active tickets in this queue</div>';
    }

    function detailBlock(title, body) {
      if (!body) return "";
      return `<div class="detail-block"><h4>${escapeHtml(title)}</h4>${body}</div>`;
    }

    function keyValues(rows) {
      const visible = rows.filter(([, value]) => value !== undefined && value !== null && value !== "" && value !== "-");
      if (!visible.length) return "";
      return `<div class="kv">${visible.map(([key, value]) => `<span>${escapeHtml(key)}</span><strong>${escapeHtml(value)}</strong>`).join("")}</div>`;
    }

    function relatedTicketIds(ticket, events) {
      const ids = new Set([...(ticket?.blocked_by || []), ...(ticket?.blocks || [])]);
      const textParts = [
        ticket?.description,
        ticket?.inputs?.prompt,
        ...(ticket?.outputs?.notes || []),
        ...events.map((event) => `${event.message || ""} ${stringifyDetail(event.details)}`),
      ];
      for (const text of textParts) {
        for (const match of String(text || "").matchAll(/\bPLF-\d+\b/g)) {
          if (match[0] !== ticket?.id) ids.add(match[0]);
        }
      }
      return Array.from(ids).sort();
    }

    function renderRelated(ids) {
      if (!ids.length) return '<div class="empty">No linked tickets detected yet.</div>';
      return `<div class="related">${ids.map((id) => `<button class="pill" data-related-ticket-id="${escapeHtml(id)}">${escapeHtml(id)}</button>`).join("")}</div>`;
    }

    function addTimelineItem(items, when, level, title, body = "", details = null) {
      if (!when && !title && !body && !details) return;
      items.push({
        when: when || null,
        level: level || "info",
        title,
        body,
        details,
        order: items.length,
      });
    }

    function buildTicketTimeline(ticket, events) {
      const items = [];
      const execution = ticket?.execution || {};
      addTimelineItem(items, ticket?.created_at, "info", "ticket created", ticket?.source?.tool ? `source: ${ticket.source.tool}` : "");
      if (execution.started_at) addTimelineItem(items, execution.started_at, "running", "execution started", execution.assigned_to || "");
      if (execution.state === "waiting_input") {
        addTimelineItem(items, ticket?.updated_at, "warning", "waiting for human input", ticket?.inputs?.prompt || execution.last_error || "");
      }
      if (execution.last_error) addTimelineItem(items, ticket?.updated_at, "error", "last error", execution.last_error);
      if (execution.finished_at) addTimelineItem(items, execution.finished_at, execution.state || "done", "execution finished", execution.state || "");
      for (const entry of ticket?.history || []) {
        addTimelineItem(items, entry.created_at || entry.timestamp || entry.when, entry.level || entry.status || "info", entry.action || "history", entry.message || entry.note || "", entry);
      }
      for (const note of ticket?.outputs?.notes || []) {
        addTimelineItem(items, ticket?.updated_at, "info", "output note", note);
      }
      for (const event of events) {
        const management = event.type === "management.event";
        const title = management
          ? `${event.source || "koru"} / ${event.tool || "tool"} / ${event.action || "-"}`
          : `${event.type || "event"} / ${event.action || "-"}`;
        const body = management ? event.message : event.ticket?.name;
        const details = management ? event.details : event.ticket?.execution?.last_error;
        addTimelineItem(items, event.created_at, eventLevel(event), title, body, details);
      }
      if (ticket?.updated_at && ticket.updated_at !== ticket.created_at) {
        addTimelineItem(items, ticket.updated_at, ticketState(ticket), "ticket updated", statusLabel(ticket));
      }
      return items.sort((a, b) => {
        const at = a.when ? new Date(a.when).getTime() : 0;
        const bt = b.when ? new Date(b.when).getTime() : 0;
        if (at === bt) return a.order - b.order;
        return at - bt;
      });
    }

    function renderTimelineItem(item) {
      const details = stringifyDetail(item.details);
      return `
        <div class="timeline-item ${escapeHtml(item.level)}">
          <div class="title">${escapeHtml(item.title || "event")}</div>
          <div class="meta"><span class="pill ${escapeHtml(item.level)}">${escapeHtml(item.level)}</span><span>${escapeHtml(formatDate(item.when))}</span></div>
          ${item.body ? `<pre>${escapeHtml(item.body)}</pre>` : ""}
          ${details ? `<pre>${escapeHtml(details)}</pre>` : ""}
        </div>
      `;
    }

    function renderTicketTimeline(ticket, events) {
      const items = buildTicketTimeline(ticket, events);
      if (!items.length) return '<div class="empty">No ticket timeline entries yet.</div>';
      return `<div class="timeline">${items.map(renderTimelineItem).join("")}</div>`;
    }

    function ticketDetailExportPayload(tab) {
      const ticket = state.selectedTicket;
      const events = state.ticketEvents || [];
      const activeTab = tab || state.detailTab || "overview";
      const base = {
        exported_at: new Date().toISOString(),
        ticket_id: ticket?.id || null,
        tab: activeTab,
      };
      if (!ticket) return base;
      if (activeTab === "timeline") {
        return {
          ...base,
          ticket,
          timeline: buildTicketTimeline(ticket, events),
          events,
        };
      }
      if (activeTab === "logs") {
        return { ...base, ticket, events };
      }
      if (activeTab === "raw") {
        return { ...base, ticket };
      }
      return {
        ...base,
        ticket,
        timeline: buildTicketTimeline(ticket, events),
        events,
      };
    }

    async function copyJsonToClipboard(text) {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        return;
      }
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.left = "-9999px";
      document.body.appendChild(area);
      area.select();
      try {
        if (!document.execCommand("copy")) {
          throw new Error("execCommand('copy') failed");
        }
      } finally {
        document.body.removeChild(area);
      }
    }

    async function copyTicketDetailJson(options = {}) {
      if (!state.selectedTicket) {
        throw new Error("Select a ticket first");
      }
      const tab = options.tab || state.detailTab;
      const json = JSON.stringify(ticketDetailExportPayload(tab), null, 2);
      await copyJsonToClipboard(json);
      return json.length;
    }

    function renderDetailTabs() {
      const labels = {
        overview: "Overview",
        timeline: "Timeline",
        logs: "Tool logs",
        raw: "Raw JSON",
      };
      return `<div class="tabs">${Array.from(detailTabs).map((tab) => `
        <button class="tab ${tab === state.detailTab ? "active" : ""}" data-detail-tab="${escapeHtml(tab)}">${escapeHtml(labels[tab] || tab)}</button>
      `).join("")}</div>`;
    }

    function renderDetailActions() {
      if (!state.selectedTicket) return "";
      const execution = state.selectedTicket.execution || {};
      const executor = state.selectedTicket.executor || {};
      const actorId = executor.handler || execution.assigned_to || "";
      const actor = state.delegationActors.find((item) => item.id === actorId);
      const accessHref = actor ? `/access-panel?actor=${encodeURIComponent(actor.id)}` : "/access-panel";
      const canStart = executor.kind === "human"
        && executor.mode === "interactive"
        && !["running", "done"].includes(String(execution.state || ""))
        && !["done", "canceled", "blocked", "in_progress"].includes(String(state.selectedTicket.status || ""));
      return `<div class="detail-actions">
        ${canStart ? '<button type="button" data-start-ticket>Start work</button>' : ""}
        <button type="button" data-copy-ticket-json title="Copy ticket payload for the active tab as JSON">Copy JSON to clipboard</button>
        <a href="${escapeHtml(accessHref)}" target="_blank" rel="noopener noreferrer" title="Edit the actor position and AQL contract">Manage actor permissions ↗</a>
        <a href="/access-panel?view=delegation" target="_blank" rel="noopener noreferrer" title="Open role-based manual and automatic routing">Delegation manager ↗</a>
        <span class="copy-feedback" id="copy-json-feedback" hidden aria-live="polite"></span>
      </div>`;
    }

    function renderTicketResponseForm(ticket) {
      if (!ticket) return "";
      const terminal = ["done", "canceled", "blocked"].includes(String(ticket.status || ""))
        || ticket?.execution?.state === "done";
      if (terminal) return "";
      const feedback = state.responseFeedback?.ticketId === ticket.id ? state.responseFeedback : null;
      const disabled = state.responseSubmitting ? "disabled" : "";
      const groupedActors = ["human", "bot"].map((kind) => ({
        kind,
        actors: state.delegationActors.filter((actor) => actor.kind === kind),
      })).filter((group) => group.actors.length);
      const delegationOptions = groupedActors.length
        ? `<option value="">Keep current actor / queue</option>${groupedActors.map((group) => `
            <optgroup label="${group.kind === "human" ? "People" : "Bots"}">
              ${group.actors.map((actor) => `<option value="${escapeHtml(actor.id)}">${escapeHtml(actor.label)} — ${escapeHtml(actor.queue)}</option>`).join("")}
            </optgroup>`).join("")}`
        : '<option value="" disabled selected>No delegation actors configured</option>';
      return `<form class="ticket-response" data-ticket-response-form data-ticket-id="${escapeHtml(ticket.id)}">
        <h4>Respond to this ticket</h4>
        <label class="field-block" for="ticket-response-note">Response</label>
        <textarea id="ticket-response-note" name="note" required placeholder="Write the decision, answer, or information needed to continue..." ${disabled}></textarea>
        <div class="response-controls">
          <label for="ticket-delegate-to">Delegate to actor / queue
            <select id="ticket-delegate-to" name="delegate_to" ${disabled}>${delegationOptions}</select>
          </label>
          <label for="ticket-response-state">Status after response
            <select id="ticket-response-state" name="next_state" ${disabled}>
              <option value="" selected>Keep current status</option>
              <option value="ready">READY — response complete</option>
              <option value="in_progress">IN PROGRESS — continue working</option>
            </select>
          </label>
          <button type="submit" ${disabled}>${state.responseSubmitting ? "Sending..." : "Send response"}</button>
          <div class="form-msg ${feedback?.kind === "error" ? "err" : feedback ? "ok" : ""}" data-response-feedback aria-live="polite">${escapeHtml(feedback?.text || "")}</div>
        </div>
      </form>`;
    }

    function renderTicketEventLog(events) {
      if (!events.length) return '<div class="empty">No management or tool events linked to this ticket yet.</div>';
      return `<div class="timeline">${events.map((event) => {
        const management = event.type === "management.event";
        const title = management
          ? `${event.source || "koru"} / ${event.tool || "tool"} / ${event.action || "-"}`
          : `${event.type || "event"} / ${event.action || "-"}`;
        const message = management ? event.message : event.ticket?.name;
        const details = management ? event.details : event.ticket?.execution?.last_error;
        const level = eventLevel(event);
        return `
          <div class="timeline-item ${escapeHtml(level)}">
            <div class="title">${escapeHtml(title)}</div>
            <div class="meta"><span class="pill ${escapeHtml(level)}">${escapeHtml(level)}</span><span>${escapeHtml(formatDate(event.created_at))}</span></div>
            ${message ? `<pre>${escapeHtml(message)}</pre>` : ""}
            ${details ? `<pre>${escapeHtml(stringifyDetail(details))}</pre>` : ""}
          </div>
        `;
      }).join("")}</div>`;
    }

    function renderTicketDetail(ticket, events = []) {
      if (!ticket) {
        detailStatusEl.textContent = "select a ticket";
        detailEl.className = "detail empty";
        detailEl.textContent = "Select a ticket from the queue to inspect status history, tool logs, related work, and human input blockers.";
        return;
      }
      const execution = ticket.execution || {};
      const executor = ticket.executor || {};
      const inputs = ticket.inputs || {};
      const outputs = ticket.outputs || {};
      const uriProcesses = inputs.uri_processes || [];
      const source = ticket.source || {};
      const stateName = ticketState(ticket);
      const related = relatedTicketIds(ticket, events);
      const overviewHtml = `
        ${ticket.description ? `<pre>${escapeHtml(ticket.description)}</pre>` : ""}
        ${detailBlock("Lifecycle", keyValues([
          ["created", formatDate(ticket.created_at)],
          ["updated", formatDate(ticket.updated_at)],
          ["source", [source.tool, source.version].filter(Boolean).join(" ")],
          ["labels", (ticket.labels || []).join(", ")],
        ]))}
        ${detailBlock("Current work", keyValues([
          ["executor", [executor.kind, executor.mode, executor.handler].filter(Boolean).join(" / ")],
          ["state", execution.state],
          ["assigned_to", execution.assigned_to],
          ["attempt", execution.attempt !== undefined ? `${execution.attempt}/${execution.max_attempts || 1}` : ""],
          ["started", formatDate(execution.started_at)],
          ["finished", formatDate(execution.finished_at)],
          ["lease_expires", formatDate(execution.lease_expires_at)],
          ["last_error", execution.last_error],
        ]))}
        ${detailBlock("Human/API/Tool inputs", keyValues([
          ["prompt", inputs.prompt],
          ["env_keys", (inputs.env_keys || []).join(", ")],
          ["script", inputs.script],
          ["api", [inputs.api_method, inputs.api_endpoint].filter(Boolean).join(" ")],
          ["mcp_tool", inputs.mcp_tool],
          ["llm_model", inputs.llm_model],
        ]))}
        ${detailBlock("URI Process plan", uriProcesses.length
          ? `<div class="timeline">${uriProcesses.map((process) => `<div class="timeline-item">
              <strong>${escapeHtml(process.id)} · ${escapeHtml(process.name || process.id)}</strong>
              <div><code>${escapeHtml(process.uri)}</code></div>
              <small>${escapeHtml(process.actor || "system")} · ${escapeHtml(process.status || "pending")}${process.human_approval ? " · human approval" : ""}</small>
            </div>`).join("")}</div>`
          : '<div class="empty">No URI Process plan provided.</div>')}
        ${detailBlock("Outputs", keyValues([
          ["artifacts", (outputs.artifacts || []).join(", ")],
          ["notes", (outputs.notes || []).join(" | ")],
          ["result", stringifyDetail(outputs.result)],
        ]))}
        ${detailBlock("Related tickets and splits", renderRelated(related))}
      `;
      const tabHtml = {
        overview: overviewHtml,
        timeline: detailBlock("Timeline", renderTicketTimeline(ticket, events)),
        logs: detailBlock("Tool logs", renderTicketEventLog(events)),
        raw: detailBlock("Raw ticket JSON", `<pre>${escapeHtml(JSON.stringify(ticket, null, 2))}</pre>`),
      }[state.detailTab] || overviewHtml;
      detailStatusEl.textContent = ticket.id;
      detailEl.className = "detail";
      detailEl.innerHTML = `
        <h3>${escapeHtml(ticket.id)} ${escapeHtml(ticket.name)}</h3>
        <div class="meta">
          <span class="pill ${escapeHtml(stateName)}">${escapeHtml(statusLabel(ticket))}</span>
          <span class="pill">${escapeHtml(ticket.priority || "normal")}</span>
          <span class="pill">${escapeHtml(ticketQueue(ticket))}</span>
        </div>
        ${renderDetailTabs()}
        ${renderDetailActions()}
        ${renderTicketResponseForm(ticket)}
        ${tabHtml}
      `;
    }

    async function startSelectedTicket() {
      const ticket = state.selectedTicket;
      if (!ticket) throw new Error("Select a ticket first");
      const executor = ticket.executor || {};
      const execution = ticket.execution || {};
      const assignedTo = executor.handler || execution.assigned_to || ticketQueue(ticket) || "dashboard-human";
      const response = await fetch(`/tickets/${encodeURIComponent(ticket.id)}/start`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ assigned_to: assignedTo }),
      });
      if (!response.ok) throw new Error(`Starting ${ticket.id} returned HTTP ${response.status}`);
      state.selectedTicket = await response.json();
      await refreshTickets({ notifyChanges: false });
      renderTicketDetail(state.selectedTicket, state.ticketEvents);
    }

    async function selectTicket(ticketId, options = {}) {
      if (!ticketId) return;
      state.selectedTicketId = ticketId;
      if (options.updateUrl !== false) syncUrlState();
      renderTickets(selectedTickets(state.lastTickets));
      if (!options.silent) {
        detailStatusEl.textContent = "loading...";
        detailEl.className = "detail empty";
        detailEl.textContent = `Loading ${ticketId}...`;
      }
      const [ticketResponse, eventsResponse] = await Promise.all([
        fetch(`/tickets/${encodeURIComponent(ticketId)}`, { cache: "no-store" }),
        fetch(`/events?ticket_id=${encodeURIComponent(ticketId)}&limit=500`, { cache: "no-store" }),
      ]);
      if (!ticketResponse.ok) throw new Error(`Ticket ${ticketId} returned HTTP ${ticketResponse.status}`);
      state.selectedTicket = await ticketResponse.json();
      state.ticketEvents = eventsResponse.ok ? await eventsResponse.json() : [];
      renderTicketDetail(state.selectedTicket, state.ticketEvents);
      renderTickets(selectedTickets(state.lastTickets));
    }

    function refreshSelectedTicket() {
      if (!state.selectedTicketId) return;
      selectTicket(state.selectedTicketId, { silent: true }).catch((error) => {
        detailStatusEl.textContent = "error";
        detailEl.className = "detail";
        detailEl.innerHTML = `<pre>${escapeHtml(String(error))}</pre>`;
      });
    }

    let ticketRefreshTimer = null;
    function scheduleTicketRefresh() {
      if (ticketRefreshTimer !== null) return;
      ticketRefreshTimer = setTimeout(() => {
        ticketRefreshTimer = null;
        refreshTickets({ notifyChanges: false }).catch((error) => addEvent({
          type: "dashboard",
          action: "error",
          ticket_id: "-",
          ticket: { execution: { state: "failed", last_error: String(error) } },
        }, { refresh: false }));
      }, 2000);
    }

    function addEvent(event, options = {}) {
      if (!eventMatchesQueue(event)) return;
      const notifyEvent = options.notifyEvent !== false;
      const refresh = options.refresh !== false;
      state.events += 1;
      $("event-count").textContent = `${state.events} events`;
      const item = document.createElement("div");
      item.className = "event";
      const stateName = ticketState(event.ticket);
      const when = event.created_at ? new Date(event.created_at) : new Date();
      const management = event.type === "management.event";
      const eventTitle = management
        ? `${event.source || "koru"} / ${event.tool || "tool"} / ${event.action || "-"}`
        : `${event.type || "event"} / ${event.action || "-"} / ${event.ticket_id || "-"}`;
      const eventState = management ? (event.status || event.level || "info") : stateName;
      const eventMessage = management ? event.message : event.ticket?.name;
      const eventDetail = management ? event.details : event.ticket?.execution?.last_error;
      item.innerHTML = `
        <div class="title">${escapeHtml(eventTitle)}</div>
        <div class="meta"><span class="pill ${escapeHtml(eventState)}">${escapeHtml(eventState)}</span><span class="pill">${escapeHtml(eventQueue(event))}</span><span>${when.toLocaleTimeString()}</span></div>
        ${eventMessage ? `<pre>${escapeHtml(eventMessage)}</pre>` : ""}
        ${eventDetail ? `<pre>${escapeHtml(stringifyDetail(eventDetail))}</pre>` : ""}
      `;
      eventsEl.prepend(item);
      while (eventsEl.children.length > 100) eventsEl.lastChild.remove();
      if (state.selectedTicketId && ticketEventId(event) === state.selectedTicketId) {
        state.ticketEvents.push(event);
        renderTicketDetail(state.selectedTicket, state.ticketEvents);
        refreshSelectedTicket();
      }
      if (notifyEvent) notify(event);
      if (refresh) scheduleTicketRefresh();
    }

    async function loadEventHistory() {
      const queueParam = state.queue === "all" ? "" : `&queue=${encodeURIComponent(state.queue)}`;
      const response = await fetch(`/events?limit=100${queueParam}`, { cache: "no-store" });
      if (!response.ok) throw new Error(`Event history returned HTTP ${response.status}`);
      const events = await response.json();
      resetEvents();
      for (const event of events) {
        addEvent(event, { notifyEvent: false, refresh: false });
      }
    }

    let ticketRefreshPromise = null;
    let ticketRefreshQueued = false;
    async function refreshTickets(options = {}) {
      if (ticketRefreshPromise) {
        ticketRefreshQueued = true;
        return ticketRefreshPromise;
      }
      ticketRefreshPromise = (async () => {
        const response = await fetch("/tickets?limit=1000&view=summary", { cache: "no-store" });
        if (!response.ok) throw new Error(`Ticket list returned HTTP ${response.status}`);
        const tickets = await response.json();
        if (!Array.isArray(tickets)) throw new Error("Ticket list returned an invalid payload");
        state.lastTickets = tickets;
        updateQueueOptions(tickets);
        updateStatusOptions(tickets);
        const visibleTickets = selectedTickets(tickets);
        scanTicketStatuses(visibleTickets, options);
        const open = visibleTickets.filter((t) => t.status === "open").length;
        const running = visibleTickets.filter(isRunningTicket).length;
        const waiting = visibleTickets.filter(isWaitingTicket).length;
        const failed = visibleTickets.filter(isFailedTicket).length;
        $("m-open").textContent = open;
        $("m-running").textContent = running;
        $("m-waiting").textContent = waiting;
        $("m-failed").textContent = failed;
        $("updated").textContent = new Date().toLocaleTimeString();
        renderTickets(visibleTickets);
      })();
      try {
        return await ticketRefreshPromise;
      } finally {
        ticketRefreshPromise = null;
        if (ticketRefreshQueued) {
          ticketRefreshQueued = false;
          scheduleTicketRefresh();
        }
      }
    }

    function connect() {
      const protocol = location.protocol === "https:" ? "wss:" : "ws:";
      const ws = new WebSocket(`${protocol}//${location.host}/ws`);
      ws.onopen = () => setStatus("connected", "ok");
      ws.onclose = () => {
        setStatus("disconnected, retrying...", "err");
        setTimeout(connect, 2000);
      };
      ws.onerror = () => setStatus("websocket error", "err");
      ws.onmessage = (message) => {
        try {
          addEvent(JSON.parse(message.data));
        } catch {
          addEvent({ type: "raw", action: "message", ticket_id: "-", ticket: { name: message.data } });
        }
      };
    }

    ticketsEl.addEventListener("click", (event) => {
      const node = event.target.closest("[data-ticket-id]");
      if (node) selectTicket(node.dataset.ticketId).catch((error) => addEvent({ type: "dashboard", action: "error", ticket_id: node.dataset.ticketId, ticket: { execution: { state: "failed", last_error: String(error) } } }));
    });
    ticketsEl.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      const node = event.target.closest("[data-ticket-id]");
      if (!node) return;
      event.preventDefault();
      selectTicket(node.dataset.ticketId).catch((error) => addEvent({ type: "dashboard", action: "error", ticket_id: node.dataset.ticketId, ticket: { execution: { state: "failed", last_error: String(error) } } }));
    });
    detailEl.addEventListener("click", (event) => {
      const startBtn = event.target.closest("[data-start-ticket]");
      if (startBtn) {
        startBtn.disabled = true;
        startSelectedTicket().catch((error) => {
          state.responseFeedback = { ticketId: state.selectedTicketId, kind: "error", text: String(error) };
          renderTicketDetail(state.selectedTicket, state.ticketEvents);
        });
        return;
      }
      const copyBtn = event.target.closest("[data-copy-ticket-json]");
      if (copyBtn) {
        event.preventDefault();
        const feedback = $("copy-json-feedback");
        if (feedback) {
          feedback.hidden = false;
          feedback.className = "copy-feedback";
          feedback.textContent = "Copying...";
        }
        copyTicketDetailJson()
          .then((length) => {
            if (feedback) {
              feedback.textContent = `Copied ${length} characters`;
              feedback.className = "copy-feedback";
            } else if (state.selectedTicketId) {
              detailStatusEl.textContent = `${state.selectedTicketId} — JSON copied`;
            }
          })
          .catch((error) => {
            const message = String(error);
            if (feedback) {
              feedback.textContent = message;
              feedback.className = "copy-feedback err";
            } else {
              alert(message);
            }
          });
        return;
      }
      const tabNode = event.target.closest("[data-detail-tab]");
      if (tabNode) {
        state.detailTab = normalizeTab(tabNode.dataset.detailTab);
        localStorage.setItem("planfile.detailTab", state.detailTab);
        syncUrlState();
        renderTicketDetail(state.selectedTicket, state.ticketEvents);
        return;
      }
      const node = event.target.closest("[data-related-ticket-id]");
      if (node) selectTicket(node.dataset.relatedTicketId).catch((error) => addEvent({ type: "dashboard", action: "error", ticket_id: node.dataset.relatedTicketId, ticket: { execution: { state: "failed", last_error: String(error) } } }));
    });

    detailEl.addEventListener("submit", async (event) => {
      const form = event.target.closest("[data-ticket-response-form]");
      if (!form) return;
      event.preventDefault();
      const ticketId = form.dataset.ticketId;
      const data = new FormData(form);
      const note = String(data.get("note") || "").trim();
      const nextState = String(data.get("next_state") || "").trim();
      const delegateTo = String(data.get("delegate_to") || "").trim();
      const feedback = form.querySelector("[data-response-feedback]");
      if (!note) {
        if (feedback) {
          feedback.className = "form-msg err";
          feedback.textContent = "Response is required.";
        }
        return;
      }
      if (delegateTo && !nextState) {
        if (feedback) {
          feedback.className = "form-msg err";
          feedback.textContent = "Choose READY or IN PROGRESS when delegating a ticket.";
        }
        return;
      }
      state.responseSubmitting = true;
      for (const control of form.querySelectorAll("button, textarea, select")) control.disabled = true;
      if (feedback) {
        feedback.className = "form-msg";
        feedback.textContent = "Sending response...";
      }
      try {
        const actor = state.selectedTicket?.executor?.handler
          || state.selectedTicket?.execution?.assigned_to
          || ticketQueue(state.selectedTicket)
          || "dashboard-user";
        const response = await fetch(`/tickets/${encodeURIComponent(ticketId)}/respond`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            note, next_state: nextState || null, actor,
            delegate_to: delegateTo || null,
          }),
        });
        if (!response.ok) {
          const payload = await response.json().catch(() => ({}));
          throw new Error(payload.detail || `Response failed with HTTP ${response.status}`);
        }
        state.selectedTicket = await response.json();
        state.responseFeedback = {
          ticketId,
          kind: "success",
          text: nextState
            ? `Response saved. Ticket is ${nextState === "ready" ? "READY" : "IN PROGRESS"}${delegateTo ? ` and delegated to ${delegateTo}` : ""}.`
            : "Response saved. Ticket status was not changed.",
        };
        await refreshTickets({ notifyChanges: false });
      } catch (error) {
        state.responseFeedback = { ticketId, kind: "error", text: String(error) };
      } finally {
        state.responseSubmitting = false;
        renderTicketDetail(state.selectedTicket, state.ticketEvents);
      }
    });

    $("notify").onclick = async () => {
      if (!("Notification" in window)) {
        alert("Browser notifications are not supported here.");
        return;
      }
      const permission = await Notification.requestPermission();
      state.notifications = permission === "granted";
      $("notify").textContent = state.notifications ? "Notifications enabled" : `Notifications: ${permission}`;
      if (state.notifications) {
        refreshTickets({ notifyChanges: false, resetSeen: true });
      }
    };
    $("test-notify").onclick = async () => {
      if (!("Notification" in window)) {
        alert("Browser notifications are not supported here.");
        return;
      }
      if (Notification.permission !== "granted") {
        const permission = await Notification.requestPermission();
        state.notifications = permission === "granted";
      }
      if (state.notifications) {
        new Notification("planfile notifications are enabled", { body: "Ticket status changes and errors will appear while this dashboard is open." });
      }
    };
    $("refresh").onclick = () => {
      refreshTickets({ notifyChanges: true }).catch((error) => addEvent({ type: "dashboard", action: "error", ticket_id: "-", ticket: { execution: { state: "failed", last_error: String(error) } } }));
      refreshSelectedTicket();
    };

    $("new-ticket-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const msg = $("nt-msg");
      msg.textContent = "";
      msg.className = "form-msg";
      const name = $("nt-name").value.trim();
      if (!name) {
        msg.textContent = "Title is required.";
        msg.classList.add("err");
        return;
      }
      const queueInput = $("nt-queue").value.trim();
      const queue =
        queueInput || (state.queue === "all" ? "default" : state.queue);
      const labels = $("nt-labels")
        .value.split(",")
        .map((part) => part.trim())
        .filter(Boolean);
      const execKind = $("nt-executor").value;
      const mode = execKind === "human" ? "interactive" : "automatic";
      const body = {
        name,
        priority: $("nt-priority").value,
        sprint: $("nt-sprint").value.trim() || "current",
        description: $("nt-desc").value.trim(),
        labels,
        executor: { kind: execKind, mode },
        execution: { queue, state: "ready" },
      };
      try {
        const response = await fetch("/tickets", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        if (!response.ok) {
          let detail = response.statusText || "Create failed";
          try {
            const err = await response.json();
            if (Array.isArray(err.detail)) {
              detail = err.detail
                .map((item) =>
                  typeof item === "object" && item.msg ? item.msg : String(item)
                )
                .join("; ");
            } else if (typeof err.detail === "string") {
              detail = err.detail;
            }
          } catch {
            /* ignore */
          }
          msg.textContent = detail;
          msg.classList.add("err");
          return;
        }
        const created = await response.json();
        msg.textContent = `Created ${created.id}`;
        msg.classList.add("ok");
        $("nt-name").value = "";
        $("nt-desc").value = "";
        $("nt-labels").value = "";
        await refreshTickets({ notifyChanges: false, resetSeen: false });
        await selectTicket(created.id);
      } catch (error) {
        msg.textContent = String(error);
        msg.classList.add("err");
      }
    });
    $("queue-filter").onchange = (event) => {
      state.queue = event.target.value;
      localStorage.setItem("planfile.queue", state.queue);
      syncUrlState();
      refreshTickets({ notifyChanges: false, resetSeen: true }).catch((error) => addEvent({ type: "dashboard", action: "error", ticket_id: "-", ticket: { execution: { state: "failed", last_error: String(error) } } }));
      loadEventHistory().catch((error) => addEvent({ type: "dashboard", action: "error", ticket_id: "-", ticket: { execution: { state: "failed", last_error: String(error) } } }));
    };
    $("status-filter").onchange = (event) => {
      state.statusFilter = event.target.value;
      localStorage.setItem("planfile.statusFilter", state.statusFilter);
      syncUrlState();
      refreshTickets({ notifyChanges: false, resetSeen: true }).catch((error) => addEvent({ type: "dashboard", action: "error", ticket_id: "-", ticket: { execution: { state: "failed", last_error: String(error) } } }));
    };
    $("docs").onclick = () => location.href = "/docs";

    $("notify").textContent = state.notifications ? "Notifications enabled" : "Enable notifications";

    async function initializeDashboard() {
      applyUrlState();
      syncUrlState({ replace: true });
      const actorsResponse = await fetch("/delegation/actors", { cache: "no-store" });
      if (!actorsResponse.ok) throw new Error(`Delegation actor catalogue failed: ${actorsResponse.status}`);
      state.delegationActors = await actorsResponse.json();
      await refreshTickets();
      await loadEventHistory();
      if (state.selectedTicketId) {
        await selectTicket(state.selectedTicketId, { silent: true, updateUrl: false });
      }
    }

    window.addEventListener("popstate", () => {
      applyUrlState();
      refreshTickets({ notifyChanges: false, resetSeen: true })
        .then(() => loadEventHistory())
        .then(() => {
          if (state.selectedTicketId) return selectTicket(state.selectedTicketId, { silent: true, updateUrl: false });
          renderTicketDetail(null);
          return null;
        })
        .catch((error) => addEvent({ type: "dashboard", action: "error", ticket_id: "-", ticket: { execution: { state: "failed", last_error: String(error) } } }));
    });

    installCopyControls();
    initializeDashboard().catch((error) => addEvent({ type: "dashboard", action: "error", ticket_id: "-", ticket: { execution: { state: "failed", last_error: String(error) } } }));
    setInterval(() => {
      refreshTickets({ notifyChanges: true }).catch((error) => addEvent({ type: "dashboard", action: "error", ticket_id: "-", ticket: { execution: { state: "failed", last_error: String(error) } } }));
      refreshSelectedTicket();
    }, 60000);

    // Conversational Assistant & Voice
    const chatInput = $("chat-input");
    const chatSend = $("chat-send");
    const chatMessages = $("chat-messages");
    const micBtn = $("mic-btn");
    const assistantStatus = $("assistant-status");
    let isRecording = false;
    let recognitionInstance = null;

    function addChatBubble(sender, text, data = null) {
      const bubble = document.createElement("div");
      bubble.className = `chat-msg ${sender}`;
      const header = document.createElement("div");
      header.className = "msg-header";
      header.textContent = sender === "user" ? "Ty" : "Asystent Planu";
      bubble.appendChild(header);

      const body = document.createElement("div");
      body.className = "msg-body";
      body.textContent = text;
      bubble.appendChild(body);

      if (data && data.proposal && data.action) {
        const action = data.action;
        const card = document.createElement("div");
        card.className = "chat-action-card";
        card.style.cssText = "margin-top:8px; padding:10px 12px; background:rgba(30,41,59,0.7); border:1px solid rgba(99,102,241,0.3); border-radius:8px;";

        const titleDiv = document.createElement("div");
        titleDiv.style.cssText = "font-weight:600; color:#a5b4fc; margin-bottom:6px; font-size:12px;";
        let actionDesc = "";
        if (action.type === "create_ticket") {
          actionDesc = `➕ Propozycja utworzenia: <strong>${escapeHtml(action.name || "")}</strong> (priorytet: ${escapeHtml(action.priority || "normal")})`;
        } else if (action.type === "update_status") {
          actionDesc = `✅ Propozycja oznaczenia: <strong>${escapeHtml(action.ticket_id || "")}</strong> → ${escapeHtml(action.status || "done")}`;
        } else if (action.type === "change_priority") {
          actionDesc = `🚨 Propozycja zmiany priorytetu: <strong>${escapeHtml(action.ticket_id || "")}</strong> → ${escapeHtml(action.priority || "")}`;
        } else if (action.type === "block_ticket") {
          actionDesc = `🚫 Propozycja zablokowania: <strong>${escapeHtml(action.ticket_id || "")}</strong>` + (action.reason ? ` (powód: ${escapeHtml(action.reason)})` : "");
        } else {
          actionDesc = `⚡ Akcja: ${escapeHtml(action.type)}`;
        }
        titleDiv.innerHTML = actionDesc;
        card.appendChild(titleDiv);

        const btnRow = document.createElement("div");
        btnRow.style.cssText = "display:flex; gap:8px; margin-top:8px;";

        const confirmBtn = document.createElement("button");
        confirmBtn.className = "pill-btn";
        confirmBtn.style.cssText = "background:#22c55e; color:#fff; border:none; padding:4px 10px; font-size:12px; border-radius:4px; cursor:pointer;";
        confirmBtn.textContent = "✓ Zatwierdź";

        const cancelBtn = document.createElement("button");
        cancelBtn.className = "pill-btn";
        cancelBtn.style.cssText = "background:#64748b; color:#fff; border:none; padding:4px 10px; font-size:12px; border-radius:4px; cursor:pointer;";
        cancelBtn.textContent = "✕ Anuluj";

        confirmBtn.onclick = async () => {
          confirmBtn.disabled = true;
          cancelBtn.disabled = true;
          confirmBtn.textContent = "Wykonywanie...";
          try {
            const execRes = await fetch("/api/assistant/execute", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                action: action.type,
                name: action.name,
                title: action.name,
                ticket_id: action.ticket_id,
                status: action.status,
                priority: action.priority,
                reason: action.reason,
                sprint: action.sprint || "current",
              }),
            });
            const execData = await execRes.json();
            if (execRes.ok && execData.ok) {
              card.style.borderColor = "#22c55e";
              btnRow.innerHTML = `<span style="color:#22c55e; font-size:12px;">✓ ${escapeHtml(execData.message || "Wykonano pomyślnie")}</span>`;
              refreshTickets({ notifyChanges: false }).catch(() => {});
            } else {
              card.style.borderColor = "#ef4444";
              btnRow.innerHTML = `<span style="color:#ef4444; font-size:12px;">✕ Błąd: ${escapeHtml(execData.error || "Nie udało się wykonać")}</span>`;
            }
          } catch (e) {
            btnRow.innerHTML = `<span style="color:#ef4444; font-size:12px;">✕ Błąd połączenia</span>`;
          }
        };

        cancelBtn.onclick = () => {
          confirmBtn.disabled = true;
          cancelBtn.disabled = true;
          card.style.opacity = "0.6";
          btnRow.innerHTML = `<span style="color:#94a3b8; font-size:12px;">✕ Anulowano operację</span>`;
        };

        btnRow.appendChild(confirmBtn);
        btnRow.appendChild(cancelBtn);
        card.appendChild(btnRow);
        bubble.appendChild(card);
      }

      if (data && Array.isArray(data) && data.length > 0 && typeof data[0] === "object") {
        const cardList = document.createElement("div");
        cardList.style.marginTop = "6px";
        data.slice(0, 5).forEach((item) => {
          if (item && item.id) {
            const card = document.createElement("div");
            card.className = "chat-ticket-card";
            card.innerHTML = `<strong>${escapeHtml(item.id)}</strong> <span>${escapeHtml(item.name || "")}</span> <span class="pill ${escapeHtml(item.status || "")}">${escapeHtml(item.status || "")}</span>`;
            card.onclick = () => {
              state.selectedTicketId = item.id;
              syncUrlState();
              refreshSelectedTicket();
            };
            cardList.appendChild(card);
          }
        });
        bubble.appendChild(cardList);
      }

      chatMessages.appendChild(bubble);
      chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    async function executeAssistantQuery(queryText) {
      const q = (queryText || "").trim();
      if (!q) return;
      chatInput.value = "";
      addChatBubble("user", q);

      try {
        assistantStatus.innerHTML = '<span class="dot"></span> przetwarzam...';
        const res = await fetch("/query", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ query: q, allow_llm_fallback: true }),
        });
        if (!res.ok) {
          throw new Error(`Błąd serwera (${res.status})`);
        }
        const result = await res.json();
        assistantStatus.innerHTML = '<span class="dot ok"></span> gotowy';
        const replyMsg = result.message || (result.ok ? "Polecenie wykonane pomyślnie." : (result.error || "Nie udało się zrealizować zapytania."));
        addChatBubble("assistant", replyMsg, result.data);

        if (result.ok && result.command && ["create", "update", "done", "start", "block", "delete", "move"].includes(result.command.verb)) {
          refreshTickets({ notifyChanges: false }).catch(() => {});
        }
      } catch (err) {
        assistantStatus.innerHTML = '<span class="dot err"></span> błąd';
        addChatBubble("assistant", `Wystąpił błąd: ${err.message}`);
      }
    }

    if (chatSend && chatInput) {
      chatSend.addEventListener("click", () => executeAssistantQuery(chatInput.value));
      chatInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          executeAssistantQuery(chatInput.value);
        }
      });
    }

    document.querySelectorAll(".pill-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const q = btn.getAttribute("data-query");
        if (q) executeAssistantQuery(q);
      });
    });

    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SpeechRecognition && micBtn) {
      recognitionInstance = new SpeechRecognition();
      recognitionInstance.lang = "pl-PL";
      recognitionInstance.interimResults = true;
      recognitionInstance.continuous = false;

      recognitionInstance.onstart = () => {
        isRecording = true;
        micBtn.classList.add("recording");
        micBtn.title = "Słucham... Kliknij, aby zatrzymać";
        assistantStatus.innerHTML = '<span class="dot" style="background:#ff6b6b"></span> słucham...';
      };

      recognitionInstance.onresult = (event) => {
        let transcript = "";
        for (let i = event.resultIndex; i < event.results.length; i++) {
          transcript += event.results[i][0].transcript;
        }
        chatInput.value = transcript;
        if (event.results[0].isFinal) {
          executeAssistantQuery(transcript);
        }
      };

      recognitionInstance.onerror = (e) => {
        console.warn("Speech recognition error:", e.error);
        isRecording = false;
        micBtn.classList.remove("recording");
        assistantStatus.innerHTML = '<span class="dot ok"></span> gotowy';
      };

      recognitionInstance.onend = () => {
        isRecording = false;
        micBtn.classList.remove("recording");
        micBtn.title = "Naciśnij mikrofon, aby mówić (Voice-to-Text)";
        assistantStatus.innerHTML = '<span class="dot ok"></span> gotowy';
      };

      micBtn.addEventListener("click", () => {
        if (isRecording) {
          recognitionInstance.stop();
        } else {
          try {
            recognitionInstance.start();
          } catch (e) {
            console.error("Mic start failed", e);
          }
        }
      });
    } else if (micBtn) {
      micBtn.title = "Rozpoznawanie mowy nie jest obsługiwane w tej przeglądarce (użyj Chrome/Edge lub pisz tekstowo)";
      micBtn.style.opacity = "0.5";
    }

    connect();
  </script>
</body>
</html>"""


async def _broadcast_ticket_event(
    event_type: str,
    action: str,
    ticket=None,
    ticket_id: str | None = None,
) -> None:
    """Notify WebSocket clients about ticket lifecycle changes."""
    payload = {
        "type": event_type,
        "action": action,
        "ticket_id": ticket.id if ticket is not None else ticket_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if ticket is not None:
        payload["ticket"] = ticket.model_dump(mode="json", exclude_none=True)
        _watch_snapshot[ticket.id] = _ticket_signature(ticket)
    if event_type.startswith("ticket.external."):
        _remember_durable_event(payload)
    else:
        _remember_event(payload)
    await _manager.broadcast(payload)


@app.websocket("/ws", name="ws_dsl")
async def websocket_dsl(websocket: WebSocket, project_path: str = "."):
    """WebSocket endpoint — send DSL commands, receive JSON results.

    Protocol:
      Client sends: {"command": "list tickets sprint=current"}
      Server replies: {"ok": true, "data": [...], "message": "Found 3 ticket(s)"}
    """
    from planfile.dsl import DSLExecutor
    await _manager.connect(websocket)
    executor = DSLExecutor(project_path=project_path)
    try:
        await websocket.send_json({"ok": True, "message": "planfile DSL ready. Type 'help' for commands."})
        while True:
            raw = await websocket.receive_text()
            try:
                payload = json.loads(raw)
                command = payload.get("command", raw)
            except (json.JSONDecodeError, AttributeError):
                command = raw.strip()

            if not command:
                continue

            result = executor.run(command)
            await websocket.send_json(result.to_dict())
    except WebSocketDisconnect:
        _manager.disconnect(websocket)


# ── Health ─────────────────────────────────────────────────────────────────────

_STORE_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _safe_health_store_identity() -> str | None:
    try:
        from types import SimpleNamespace

        from planfile import server_common
        from planfile.core.claim_receipts import authoritative_store_identity

        if get_planfile is not _DEFAULT_GET_PLANFILE:
            return authoritative_store_identity(get_planfile().store)
        if server_common.get_planfile is not _DEFAULT_GET_PLANFILE:
            return authoritative_store_identity(server_common.get_planfile().store)
        if server_common._planfile is not None:
            return authoritative_store_identity(server_common._planfile.store)

        from planfile.project_paths import (
            canonical_project_root,
            ensure_project_root,
            is_operational_store_enabled,
            resolve_operational_base_dir,
        )

        project_dir = ensure_project_root(canonical_project_root("."))
        base_dir = (
            resolve_operational_base_dir(project_dir)
            if is_operational_store_enabled(project_dir)
            else (project_dir / ".planfile")
        )
        return authoritative_store_identity(SimpleNamespace(base_dir=base_dir.resolve()))
    except Exception:
        return None


def _ticket_to_store_snapshot(
    ticket: Any,
    store_identity: str,
    *,
    stable_external_key: str | None = None,
):
    from planfile.store_identity_contract import StoreTicketSnapshot

    raw_dump = ticket.model_dump(mode="json", exclude_none=True)
    digest = hashlib.sha256(
        json.dumps(raw_dump, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    raw_status = getattr(ticket, "status", "open")
    status = raw_status.value if hasattr(raw_status, "value") else str(raw_status)
    repository: str | None = None
    for lb in getattr(ticket, "labels", None) or ():
        text = str(lb)
        if text.startswith("repo:"):
            candidate = text.split(":", 1)[1].strip()
            if _STORE_REPO_SLUG_RE.fullmatch(candidate):
                repository = candidate
                break
    return StoreTicketSnapshot(
        store_identity=store_identity,
        ticket_id=str(ticket.id),
        status=status,
        payload_sha256=digest,
        repository=repository,
        stable_external_key=stable_external_key,
    )


def _parse_store_snapshot_dict(raw: Any):
    from planfile.store_identity_contract import StoreTicketSnapshot

    if not isinstance(raw, dict):
        raise ValueError("snapshot_must_be_object")
    return StoreTicketSnapshot(
        store_identity=raw["store_identity"],
        ticket_id=raw["ticket_id"],
        status=raw["status"],
        payload_sha256=raw["payload_sha256"],
        repository=raw.get("repository"),
        stable_external_key=raw.get("stable_external_key"),
    )


def _parse_github_binding_dict(raw: Any):
    from planfile.store_identity_contract import GitHubBindingSnapshot

    if not isinstance(raw, dict):
        raise ValueError("github_binding_must_be_object")
    return GitHubBindingSnapshot(
        repository=raw["repository"],
        issue_number=raw["issue_number"],
        issue_url=raw["issue_url"],
        marker_store_identity=raw.get("marker_store_identity"),
        marker_ticket_id=raw.get("marker_ticket_id"),
    )


@app.post("/store-identity/transition-preflight", tags=["system"])
async def store_identity_transition_preflight(payload: Any = Body(...)) -> JSONResponse:
    """Evaluate a cross-store transition receipt strictly in read-only dry-run mode."""
    from planfile.core.claim_receipts import authoritative_store_identity
    from planfile.store_identity_contract import (
        evaluate_store_transition,
        verify_store_transition_receipt,
    )

    if not isinstance(payload, dict):
        return JSONResponse(
            status_code=422,
            content={"ok": False, "error": "payload_must_be_object"},
            headers=NO_STORE_HEADERS,
        )

    inspect_live_target = bool(payload.get("inspect_live_target", True))
    try:
        stable_external_key = payload["stable_external_key"]
        source_snap = _parse_store_snapshot_dict(payload["source"])
        gh_binding = (
            _parse_github_binding_dict(payload["github_binding"])
            if payload.get("github_binding") is not None
            else None
        )
        pf = None
        response_headers = dict(NO_STORE_HEADERS)
        if inspect_live_target:
            pf = get_planfile()
            live_store_id = authoritative_store_identity(pf.store)
            response_headers.update(_identity_headers(pf))
            requested_target = payload.get("target_store_identity")
            if requested_target is not None and str(requested_target).strip().lower() != live_store_id:
                return JSONResponse(
                    status_code=422,
                    content={
                        "ok": False,
                        "error": "target_store_identity_mismatch",
                        "live_store_identity": live_store_id,
                        "requested_target_store_identity": requested_target,
                    },
                    headers=response_headers,
                )
            target_store_id = live_store_id
            if "target_same_id_record" in payload and payload["target_same_id_record"] is not None:
                target_same_id = _parse_store_snapshot_dict(payload["target_same_id_record"])
            else:
                existing = pf.get_ticket(source_snap.ticket_id, repair_index=False)
                target_same_id = (
                    _ticket_to_store_snapshot(existing, live_store_id)
                    if existing is not None
                    else None
                )
            if "target_stable_key_matches" in payload and payload["target_stable_key_matches"] is not None:
                raw_matches = payload["target_stable_key_matches"]
                if not isinstance(raw_matches, list):
                    raise ValueError("target_stable_key_matches_must_be_list")
                target_matches = [_parse_store_snapshot_dict(item) for item in raw_matches]
            else:
                wanted = {str(stable_external_key).strip(), f"dedupe:{str(stable_external_key).strip()}"}
                target_matches = []
                for candidate in pf.list_tickets(sprint="all"):
                    cand_labels = {str(lb).strip() for lb in (getattr(candidate, "labels", None) or ())}
                    if cand_labels & wanted:
                        target_matches.append(
                            _ticket_to_store_snapshot(
                                candidate,
                                live_store_id,
                                stable_external_key=str(stable_external_key).strip(),
                            )
                        )
        else:
            live_store_id = _safe_health_store_identity()
            target_store_id = payload["target_store_identity"]
            target_same_id = (
                _parse_store_snapshot_dict(payload["target_same_id_record"])
                if payload.get("target_same_id_record") is not None
                else None
            )
            raw_matches = payload.get("target_stable_key_matches") or []
            if not isinstance(raw_matches, list):
                raise ValueError("target_stable_key_matches_must_be_list")
            target_matches = [_parse_store_snapshot_dict(item) for item in raw_matches]

        receipt = evaluate_store_transition(
            stable_external_key=stable_external_key,
            source=source_snap,
            target_store_identity=target_store_id,
            target_same_id_record=target_same_id,
            target_stable_key_matches=target_matches,
            github_binding=gh_binding,
            mode="dry_run_preflight",
            authority=False,
        )
        verified, verify_errors = verify_store_transition_receipt(receipt)
        if not verified:
            raise ValueError("receipt_verification_failed:" + ",".join(verify_errors))
    except (KeyError, TypeError, ValueError) as exc:
        return JSONResponse(
            status_code=422,
            content={"ok": False, "error": str(exc)},
            headers=NO_STORE_HEADERS,
        )

    return JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "live_store_identity": live_store_id,
            "receipt": receipt,
        },
        headers=response_headers,
    )


@app.get("/health", tags=["system"])
async def health() -> dict[str, Any]:
    import planfile
    from planfile.urtlog_bridge import bridge_health_summary

    identity = get_runtime_identity(runtime_version=planfile.__version__)
    store_id = _safe_health_store_identity()
    return {
        "status": "ok",
        "version": planfile.__version__,
        "store_identity": store_id,
        "capabilities": API_CAPABILITIES,
        "source_identity": {
            "install_mode": identity["install_mode"],
            "source_sha": identity["source_sha"],
            "package_version": planfile.__version__,
            "version_identifies_active_deployment": False,
        },
        "schema_versions": identity["schema_versions"],
        "urtlog_bridge": bridge_health_summary(),
    }


_READINESS_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="planfile-ready")


@app.get("/readyz", tags=["system"])
async def readyz() -> JSONResponse:
    loop = asyncio.get_running_loop()
    status_code, payload = await loop.run_in_executor(
        _READINESS_EXECUTOR, evaluate_readiness, get_planfile()
    )
    headers = {**NO_STORE_HEADERS, **({"Retry-After": "2"} if status_code != 200 else {})}
    return JSONResponse(status_code=status_code, content=payload, headers=headers)


@app.get("/ready", tags=["system"])
async def ready() -> JSONResponse:
    loop = asyncio.get_running_loop()
    status_code, payload = await loop.run_in_executor(
        _READINESS_EXECUTOR, evaluate_deep_readiness, get_planfile()
    )
    headers = {**NO_STORE_HEADERS, **({"Retry-After": "2"} if status_code != 200 else {})}
    return JSONResponse(status_code=status_code, content=payload, headers=headers)


@app.get("/", response_class=HTMLResponse, tags=["system"])
def root():
    return HTMLResponse(_dashboard_html(), headers=NO_STORE_HEADERS)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)
