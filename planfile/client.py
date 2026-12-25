"""Stable in-process client for Planfile ticket lifecycle operations."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal

from filelock import Timeout as FileLockTimeout
from pydantic import BaseModel, ConfigDict, Field

from planfile.core.models import Ticket
from planfile.utils.uri import load_planfile_instance

if TYPE_CHECKING:
    from planfile import Planfile

TICKET_TRANSITION_RESULT_SCHEMA_ID = "planfile.ticket-transition-result.v1"

TransitionCode = Literal[
    "ok",
    "ticket_not_found",
    "invalid_transition",
    "version_conflict",
    "lock_timeout",
    "store_error",
]
TransitionOperation = Literal[
    "claim",
    "start",
    "complete",
    "fail",
    "ready",
    "block",
    "note",
    "reprioritize",
]


class TicketTransitionResult(BaseModel):
    """Machine-readable lifecycle result; callers decide only from ``code``."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        populate_by_name=True,
        strict=True,
    )

    schema_id: Literal["planfile.ticket-transition-result.v1"] = Field(
        default=TICKET_TRANSITION_RESULT_SCHEMA_ID,
        alias="schema",
    )
    operation: TransitionOperation
    code: TransitionCode
    retryable: bool = False
    attempts: int = Field(default=1, ge=1)
    ticket: dict[str, Any] | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.code == "ok"


class PlanfileClient:
    """Bounded SDK facade over :class:`planfile.Planfile`.

    Retry belongs here because it is a storage/transport concern. Scheduling,
    authorization and deciding whether a transition should happen remain with
    the caller (for example Koru).
    """

    def __init__(
        self,
        project_path: str = ".",
        *,
        backend: Planfile | None = None,
        lock_retry_attempts: int = 3,
        lock_retry_delay_seconds: float = 0.25,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if lock_retry_attempts < 1:
            raise ValueError("lock_retry_attempts must be at least 1")
        if lock_retry_delay_seconds < 0:
            raise ValueError("lock_retry_delay_seconds cannot be negative")
        self._backend = backend or load_planfile_instance(project_path, discover=False)
        self._lock_retry_attempts = lock_retry_attempts
        self._lock_retry_delay_seconds = lock_retry_delay_seconds
        self._sleep = sleep

    def next_ticket(
        self,
        sprint: str = "current",
        queue: str | None = None,
    ) -> Ticket | None:
        """Return the next ticket; selecting whether to execute it is caller policy."""

        return self._backend.next_ticket(sprint=sprint, queue=queue)

    def discover(
        self,
        *,
        mode: Literal["issue", "queue"],
        repository: str | None = None,
        issue: int | None = None,
        queue: str | None = None,
        state: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        view: Literal["summary", "full"] = "summary",
    ) -> dict[str, Any]:
        """Read one bounded cursor page from the existing store discovery API.

        Discovery never repairs indexes, creates a second queue or claims work.
        """

        return self._backend.discover_tickets(
            mode=mode,
            repository=repository,
            issue=issue,
            queue=queue,
            state=state,
            limit=limit,
            cursor=cursor,
            view=view,
        )

    def reprioritize(
        self,
        ticket_id: str,
        priority: str,
        *,
        expected_updated_at: str,
        reason: str | None = None,
        actor: str | None = None,
    ) -> TicketTransitionResult:
        """Change only ticket priority using mandatory ``expected_updated_at`` CAS.

        Status, scope (``files``), execution state and assignee/executor remain
        untouched. Returns the post-write ticket snapshot as readback.
        """

        if not isinstance(expected_updated_at, str) or not expected_updated_at.strip():
            return TicketTransitionResult(
                operation="reprioritize",
                code="invalid_transition",
                attempts=1,
                error="expected_updated_at_required",
            )
        from planfile.core.store import (
            StoreLockTimeoutError,
            TicketUpdatedAtConflictError,
        )
        from planfile.sync.priority import normalize_inbound_priority

        try:
            normalized = normalize_inbound_priority(
                {"id": ticket_id, "priority": priority}
            )
        except ValueError as exc:
            return TicketTransitionResult(
                operation="reprioritize",
                code="invalid_transition",
                attempts=1,
                error=str(exc),
            )
        return self._apply(
            "reprioritize",
            lambda: self._backend.update_ticket(
                ticket_id,
                priority=normalized,
                reason=reason,
                actor=actor,
                expected_updated_at=expected_updated_at,
            ),
            conflict_exc=TicketUpdatedAtConflictError,
            lock_exc=StoreLockTimeoutError,
        )

    def claim(
        self,
        ticket_id: str,
        *,
        assigned_to: str | None = None,
        lease_seconds: int | None = None,
    ) -> TicketTransitionResult:
        return self._apply(
            "claim",
            lambda: self._backend.claim_ticket(
                ticket_id,
                assigned_to=assigned_to,
                lease_seconds=lease_seconds,
            ),
        )

    def start(
        self,
        ticket_id: str,
        *,
        assigned_to: str | None = None,
        reason: str | None = None,
        actor: str | None = None,
    ) -> TicketTransitionResult:
        return self._apply(
            "start",
            lambda: self._backend.start_ticket(
                ticket_id,
                assigned_to=assigned_to,
                reason=reason,
                actor=actor,
            ),
        )

    def complete(
        self,
        ticket_id: str,
        *,
        note: str | None = None,
        result: Any = None,
        artifacts: list[str] | None = None,
        completion_receipt: dict[str, Any] | None = None,
        reason: str | None = None,
        actor: str | None = None,
    ) -> TicketTransitionResult:
        return self._apply(
            "complete",
            lambda: self._backend.complete_ticket(
                ticket_id,
                note=note,
                result=result,
                artifacts=artifacts,
                completion_receipt=completion_receipt,
                reason=reason,
                actor=actor,
            ),
        )

    def fail(
        self,
        ticket_id: str,
        *,
        error: str,
        reason: str | None = None,
        actor: str | None = None,
        expected_updated_at: str | None = None,
    ) -> TicketTransitionResult:
        """Record one failed attempt, optionally only for an observed ticket revision."""

        return self._apply(
            "fail",
            lambda: self._backend.fail_ticket(
                ticket_id,
                error=error,
                reason=reason,
                actor=actor,
                expected_updated_at=expected_updated_at,
            ),
        )

    def ready(
        self,
        ticket_id: str,
        *,
        note: str | None = None,
        reason: str | None = None,
        actor: str | None = None,
    ) -> TicketTransitionResult:
        """Make a failed or waiting ticket runnable again for an explicit retry."""

        return self._apply(
            "ready",
            lambda: self._backend.ready_ticket(
                ticket_id,
                note=note,
                reason=reason,
                actor=actor,
            ),
        )

    def block(
        self,
        ticket_id: str,
        *,
        reason: str | None = None,
        note: str | None = None,
        actor: str | None = None,
    ) -> TicketTransitionResult:
        return self._apply(
            "block",
            lambda: self._backend.block_ticket(
                ticket_id,
                reason=reason,
                note=note,
                actor=actor,
            ),
        )

    def note(
        self,
        ticket_id: str,
        note: str,
        *,
        actor: str | None = None,
    ) -> TicketTransitionResult:
        return self._apply(
            "note",
            lambda: self._backend.add_ticket_note(ticket_id, note=note, actor=actor),
        )

    def _apply(
        self,
        operation: TransitionOperation,
        mutation: Callable[[], Any],
        *,
        conflict_exc: type[BaseException] | None = None,
        lock_exc: type[BaseException] | None = None,
    ) -> TicketTransitionResult:
        lock_errors: tuple[type[BaseException], ...] = (
            (FileLockTimeout, lock_exc) if lock_exc is not None else (FileLockTimeout,)
        )
        for attempt in range(1, self._lock_retry_attempts + 1):
            try:
                ticket = mutation()
            except lock_errors as exc:
                if attempt < self._lock_retry_attempts:
                    self._sleep(self._lock_retry_delay_seconds * attempt)
                    continue
                return TicketTransitionResult(
                    operation=operation,
                    code="lock_timeout",
                    retryable=True,
                    attempts=attempt,
                    error=str(exc),
                )
            except ValueError as exc:
                return TicketTransitionResult(
                    operation=operation,
                    code="invalid_transition",
                    attempts=attempt,
                    error=str(exc),
                )
            except OSError as exc:
                return TicketTransitionResult(
                    operation=operation,
                    code="store_error",
                    retryable=True,
                    attempts=attempt,
                    error=str(exc),
                )
            except BaseException as exc:
                if conflict_exc is not None and isinstance(exc, conflict_exc):
                    return TicketTransitionResult(
                        operation=operation,
                        code="version_conflict",
                        retryable=False,
                        attempts=attempt,
                        error=str(exc),
                    )
                raise

            if ticket is None:
                return TicketTransitionResult(
                    operation=operation,
                    code="ticket_not_found",
                    attempts=attempt,
                )
            return TicketTransitionResult(
                operation=operation,
                code="ok",
                attempts=attempt,
                ticket=ticket.model_dump(mode="json"),
            )

        raise AssertionError("unreachable")


__all__ = [
    "PlanfileClient",
    "TICKET_TRANSITION_RESULT_SCHEMA_ID",
    "TicketTransitionResult",
    "TransitionCode",
    "TransitionOperation",
]
