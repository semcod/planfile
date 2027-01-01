"""planfile — universal ticket standard for developer toolchains.

This package provides:
- Strategy and sprint modeling in YAML
- Ticket-based project management (CRUD, import, sync)
- Task execution with intelligent model selection
- Integration with various LLM providers
- CLI and API for applying and reviewing strategies
"""

from planfile.version_identity import (
    RUNTIME_VERSION_CONSTANT as _RUNTIME_VERSION_CONSTANT,
)
from planfile.version_identity import (
    get_runtime_identity,
)
from planfile.version_identity import (
    resolve_runtime_version as _resolve_runtime_version,
)

__version__ = _resolve_runtime_version(_RUNTIME_VERSION_CONSTANT, package_file=__file__)
__author__ = "Tom Sapletta"
__email__ = "tom@sapletta.com"

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

# Core models (single source of truth)
from planfile.core.models import (
    HEALTH_REFACTOR_CONTRACT_SCHEMA,
    Goal,
    HealthRefactorContract,
    ModelHints,
    ModelTier,
    QualityGate,
    Sprint,
    Strategy,
    Task,
    TaskPattern,
    TaskType,
    Ticket,
    TicketExecution,
    TicketExecutor,
    TicketInputs,
    TicketOutputs,
    TicketSource,
    TicketStatus,
    TicketUriProcess,
    validate_health_refactor_readiness,
)
from planfile.core.store import ImmutableTerminalReopenError, PlanfileStore
from planfile.delegation import DelegationActor, load_delegation_actors
from planfile.delivery_plan import DeliveryPlanError, DeliveryPlanRepository
from planfile.delivery_plan_contracts import (
    AUTODO_PLANFILE_IMPORT_SCHEMA,
    COMPILED_WORK_PLAN_V2_SCHEMA,
    DEFAULT_TRUSTED_TARGET_POLICY,
    DELIVERY_PLACEMENT_V2_SCHEMA,
    DELIVERY_PLAN_BUNDLE_SCHEMA,
    TRUSTED_TARGET_POLICY_SCHEMA,
    AutodoPlanfileImportMetadataV1,
    CompiledWorkPlanV1,
    CompiledWorkPlanV2,
    CrossPlanDependencyRefV1,
    DeliveryCheckpointV1,
    DeliveryPlacementV2,
    DeliveryPlanBundleV1,
    DeliveryPlanSplitV1,
    TicketCandidateV1,
    TicketCandidateV2,
    TrustedDeliveryTarget,
    TrustedTargetPolicyV1,
    WorkPlanTerminalReceiptV1,
    compose_delivery_plan_bundle,
)
from planfile.dsl import DSLExecutor, DSLParser, DSLResult
from planfile.project_paths import canonical_project_root
from planfile.ticket_validation import validate_planfile_tickets
from planfile.todo_sync import sync_todo_checkboxes_from_planfile

# Backward compat aliases
StrategyV1 = Strategy
StrategyV2 = Strategy
ModelTierV2 = ModelTier

# Lazy loading for executors to improve startup performance
if TYPE_CHECKING:
    from planfile import executor_standalone, runner
    from planfile.executor_standalone import (
        LLMClient,
        StrategyExecutor,
        TaskResult,
        create_litellm_client,
        create_openai_client,
        execute_strategy,
    )
    from planfile.runner import load_valid_strategy, run_strategy, verify_strategy_post_execution
    from planfile.testql_integration import (
        build_testql_tickets,
        run_testql_validation,
        sync_testql_tickets,
        upsert_testql_tickets,
    )


class Planfile:
    """Main entry point — convenience wrapper around PlanfileStore."""

    MAX_BULK_TICKETS = 50

    @staticmethod
    def _utcnow() -> datetime:
        return datetime.now(timezone.utc)

    def __init__(self, project_path: str = "."):
        self.store = PlanfileStore(project_path)
        if not self.store.is_initialized():
            self.store.init()
        self.store.ensure_forensic_log_projection()

    @property
    def configuration(self):
        """Return the safe, typed project-configuration facade."""
        from planfile.core.configuration import ConfigurationManager

        return ConfigurationManager(self)

    def delegation_actors(self) -> tuple[DelegationActor, ...]:
        """Return the configured closed set of valid delegation targets."""
        return load_delegation_actors(self.store.project_dir)

    def resolve_delegation_actor(self, actor_id: str) -> DelegationActor | None:
        return next((actor for actor in self.delegation_actors() if actor.id == actor_id), None)

    @classmethod
    def auto_discover(cls, start_path: str = ".") -> "Planfile":
        """Find the owning ``.planfile`` without creating nested stores."""
        # ``canonical_project_root`` already resolves the nearest store while
        # respecting the current Git repository boundary.  Walking above that
        # result would let a nested checkout inherit a parent repository's
        # store, which binds tickets and integrations to the wrong project.
        return cls(str(canonical_project_root(start_path)))

    def create_ticket(self, name: str, **kwargs) -> Ticket:
        return self.create_ticket_deduplicated(name, **kwargs)[0]

    @staticmethod
    def _ticket_dedupe_label(dedupe_key: str | None, labels: list[str]) -> str | None:
        if str(dedupe_key or "").strip():
            return f"dedupe:{str(dedupe_key).strip()}"
        # A stable dedupe label must win over occurrence labels such as
        # incident:<operation_id>. Producers intentionally keep both.
        return next((label for label in labels if str(label).startswith("dedupe:") and str(label)[7:]), None)

    def create_ticket_deduplicated(self, name: str, **kwargs) -> tuple[Ticket, bool]:
        """Atomically create or reuse a live key, optionally appending an occurrence note."""
        dedupe_key = kwargs.pop("dedupe_key", None)
        dedupe_note = kwargs.pop("dedupe_note", None)
        reject_ambiguous = bool(kwargs.pop("reject_ambiguous", False))
        if dedupe_note is not None and not isinstance(dedupe_note, str):
            raise ValueError("dedupe_note must be a string")
        labels = list(kwargs.pop("labels", None) or [])
        dedupe_label = self._ticket_dedupe_label(dedupe_key, labels)
        if dedupe_label and dedupe_label not in labels:
            labels.append(dedupe_label)
        if labels:
            kwargs["labels"] = labels
        if kwargs.get("integration") is None:
            # Without an integration a ticket is never published by sync (CLI tickets
            # get one in `ticket create`); give SDK tickets the same default.
            from planfile.core.ticket_integrations import default_ticket_integrations

            try:
                defaults = default_ticket_integrations(self.store.project_dir)
            except Exception:  # an unreadable config must not block ticket creation
                defaults = []
            if defaults:
                kwargs["integration"] = defaults
        with self.store.deduplication_lock(dedupe_label) as live:
            if dedupe_label:
                if live:
                    if reject_ambiguous and len(live) > 1:
                        matched = ",".join(sorted(str(record.get("id") or "") for record in live))
                        raise ValueError(f"ambiguous_dedupe_key:{dedupe_label}:{matched}")
                    oldest = min(live, key=lambda record: str(record.get("created_at") or ""))
                    # Rebuilding a stale projection here would decode every archive
                    # while holding mutation_lock. Use the durable-source fallback.
                    existing = self.store.get_ticket(
                        str(oldest.get("id") or ""), repair_index=False,
                    )
                    if existing:
                        from planfile.autonomous_intake import is_same_unadmitted_intake

                        if (
                            dedupe_note
                            and dedupe_note.strip()
                            and not is_same_unadmitted_intake(
                                existing, {"name": name, **kwargs},
                            )
                        ):
                            outputs = existing.outputs.model_dump(mode="json") if existing.outputs else {}
                            outputs["notes"] = [*outputs.get("notes", []), dedupe_note]
                            existing = self.store._update_ticket_unlocked(
                                existing.id, outputs=outputs,
                                expected_updated_at=existing.updated_at,
                                reason="Append deduplicated occurrence", actor="planfile.dedupe",
                            )
                        return existing, False
            ticket_id = self.store._next_id_unlocked()
            ticket = Ticket(id=ticket_id, name=name, **kwargs)
            return self.store._create_ticket_unlocked(ticket), True

    @property
    def store_identity(self) -> str:
        from planfile.core.claim_receipts import authoritative_store_identity

        return authoritative_store_identity(self.store)

    @property
    def canonical_repository(self) -> str | None:
        from planfile.core.claim_receipts import authoritative_repository

        return authoritative_repository(self.store)

    def get_ticket(self, ticket_id: str, *, repair_index: bool = True):
        return self.store.get_ticket(ticket_id, repair_index=repair_index)

    def list_tickets(self, **filters):
        return self.store.list_tickets(**filters)

    def discover_tickets(self, **query) -> dict:
        """Return a bounded current identity/queue page, without claiming work."""
        from planfile.core.claim_receipts import (
            ClaimReceiptLedger,
            authoritative_repository,
            authoritative_store_identity,
            enrich_ticket_payload,
        )

        page = dict(self.store.discover_tickets(**query))
        store_id = authoritative_store_identity(self.store)
        default_repo = authoritative_repository(self.store)
        page["store_identity"] = store_id
        if "repository" not in page:
            page["repository"] = default_repo
        tickets = page.get("tickets")
        if isinstance(tickets, list):
            claims_map = ClaimReceiptLedger(self.store).read_claims_map()
            page["tickets"] = [
                enrich_ticket_payload(item, self.store, ledger_claims=claims_map)
                for item in tickets
                if isinstance(item, dict)
            ]
        return page

    # ── Planfile runnability contract ─────────────────────────────────────────
    # A ticket may be handed to an autonomous queue only when ALL hold:
    #   status == open · execution.state ∈ {pending, ready, ""} · every blocked_by is done/canceled
    #   · not autonomy-frontier · not waiting on a human/resource (actor:human / needs-human / waiting:*)
    #   · on the active CURRENT_GOAL (if any).
    # `blocked_by` models a ticket→ticket DEPENDENCY; `waiting:*` / `autonomy-frontier` model a
    # RESOURCE / autonomy-boundary wait — a distinct axis (never forced into blocked_by). Without
    # this, next_ticket kept re-serving the same un-doable ticket (pick→fail→reopen→pick), which is
    # why koru looped on frontier tickets regardless of the work:// control plane.
    _RUNNABLE_EXEC_STATES = {"pending", "ready", ""}
    _DEP_SATISFIED_STATES = {"done", "canceled"}

    @staticmethod
    def _autonomy_skip(ticket: "Ticket") -> str:
        """Autonomy-boundary / resource-wait reason this ticket is not agent-runnable, or ""."""
        import os
        if os.environ.get("PLANFILE_NO_AUTONOMY_FILTER") == "1":
            return ""
        require_envelope = os.environ.get("PLANFILE_REQUIRE_PROCESS_ENVELOPE", "").strip().lower() in {
            "1", "true", "yes", "on",
        }
        if require_envelope:
            manifest = ticket.inputs.process_manifest if ticket.inputs else None
            if not isinstance(manifest, dict) or manifest.get("schema") != "subactor.process-envelope.v2":
                return "process-envelope-required"
            definitions = manifest.get("definitions")
            valid = (
                bool(str(manifest.get("reason") or "").strip())
                and bool(str(manifest.get("requested_by") or "").strip())
                and isinstance(definitions, dict)
                and all(isinstance(definitions.get(kind), list) and definitions[kind]
                        for kind in ("aql", "eql", "oql", "uri"))
            )
            if not valid:
                return "process-envelope-invalid"
        labels = [str(label).lower() for label in (ticket.labels or [])]
        if "autonomy-frontier" in labels:
            return "autonomy-frontier"
        if "actor:human" in labels:
            return "actor:human"
        for label in labels:
            if label.startswith("waiting:") or label.startswith("needs-human"):
                return label
        from planfile.autonomous_intake import autonomous_intake_skip_reason

        intake_reason, _ = autonomous_intake_skip_reason(ticket)
        if intake_reason:
            return intake_reason
        return ""

    @staticmethod
    def _autonomy_blocked(ticket: "Ticket") -> bool:
        """Boolean form of :meth:`_autonomy_skip` (frozen frontier / human / resource wait)."""
        return bool(Planfile._autonomy_skip(ticket))

    @staticmethod
    def _goal_frozen(ticket: "Ticket") -> bool:
        """Goal-delivery mode: when a delivery goal is active (env ``CURRENT_GOAL``), only
        goal-related tickets are runnable — the rest is frozen so the queue can't escape the goal
        into unrelated code. No-op when ``CURRENT_GOAL`` is unset. Env-only (payload-only) by design
        so planfile core stays decoupled from any runtime state file."""
        import os
        goal = os.environ.get("CURRENT_GOAL") or ""
        if not goal:
            return False
        domain = goal.split(".")[0]
        labels = [str(label).lower() for label in (ticket.labels or [])]
        if f"goal:{goal}" in labels or f"goal:{domain}" in labels:
            return False
        blob = f"{ticket.name} {ticket.description or ''} {' '.join(labels)}".lower()
        return domain not in blob

    def _get_ticket_read_only(self, ticket_id: str) -> "Ticket | None":
        """Read a ticket without triggering SQLite index repair on read paths."""
        if hasattr(self, "store") and "get_ticket" not in getattr(self, "__dict__", {}):
            return self.store.get_ticket(ticket_id, repair_index=False)
        return self.get_ticket(ticket_id)

    def runnability_skip_reason(
        self,
        ticket: "Ticket",
        queue: str | None = None,
        *,
        ticket_by_id: dict[str, "Ticket"] | None = None,
        workspace_root: str | Path | None = None,
        store_map: dict[str, Path | str] | None = None,
    ) -> str:
        """"" if the ticket satisfies the runnability contract (may be served to a queue), else a
        short machine-readable reason (``exec_state:<s>`` / ``autonomy-frontier`` / ``actor:human`` /
        ``waiting:<x>`` / ``goal-frozen`` / ``blocked_by:<ID>`` / ``external_blocked_by:<REF>`` /
        ``external_store_unavailable:<REF>`` / ``queue:<q>``). Assumes the ticket is already status=open
        (the caller filters status)."""
        exec_state = (ticket.execution.state if ticket.execution else "") or ""
        if exec_state not in self._RUNNABLE_EXEC_STATES:
            return f"exec_state:{exec_state}"
        autonomy = self._autonomy_skip(ticket)
        if autonomy:
            return autonomy
        if self._goal_frozen(ticket):
            return "goal-frozen"
        if queue and ((ticket.execution.queue if ticket.execution else "default") != queue):
            return f"queue:{queue}"
        for blocked_id in (ticket.blocked_by or []):
            dep = (
                ticket_by_id.get(blocked_id)
                if ticket_by_id is not None
                else self._get_ticket_read_only(blocked_id)
            )
            dep_status = (dep.status.value if dep and hasattr(dep.status, "value") else str(dep.status)) if dep else None
            if not dep or dep_status not in self._DEP_SATISFIED_STATES:
                return f"blocked_by:{blocked_id}"
        ext_blocked_by = getattr(ticket, "external_blocked_by", None) or []
        if ext_blocked_by:
            from planfile.cross_store_deps import (
                parse_qualified_ticket_ref,
                resolve_qualified_ticket,
            )

            ws_root = workspace_root
            if ws_root is None and hasattr(self, "store"):
                # Default to fail-closed unless workspace_root or store_map explicitly provided.
                ws_root = None
            for raw_ext in ext_blocked_by:
                ext_text = str(raw_ext or "").strip()
                if not ext_text:
                    continue
                try:
                    ext_ref = parse_qualified_ticket_ref(ext_text)
                except ValueError:
                    return f"external_blocked_by_invalid:{ext_text}"
                obs = resolve_qualified_ticket(
                    ext_ref,
                    workspace_root=ws_root,
                    store_map=store_map,
                )
                if not obs.observable:
                    return f"external_store_unavailable:{ext_ref.canonical}"
                if not obs.satisfied:
                    return f"external_blocked_by:{ext_ref.canonical}"
        return ""

    @staticmethod
    def _ticket_sort_key(ticket: "Ticket"):
        """Bug-first ordering: priority, then bugs before features, then age, then id."""
        priority_order = {"critical": 0, "high": 1, "normal": 2, "medium": 2, "low": 3}
        is_bug = 0 if ticket.labels and "bug" in ticket.labels else 1
        priority_str = str(ticket.priority).strip().lower() if ticket.priority else "normal"
        return (priority_order.get(priority_str, 99), is_bug, str(ticket.created_at), ticket.id)

    def _ticket_snapshot_with_dependencies(self, tickets: list["Ticket"]) -> dict[str, "Ticket"]:
        """Extend one current snapshot with directly located archived dependencies."""
        ticket_by_id = {ticket.id: ticket for ticket in tickets}
        if not hasattr(self, "store"):
            return ticket_by_id
        locations = self.store._history_locations()
        dependency_ids = {
            dependency
            for ticket in tickets
            for dependency in (ticket.blocked_by or [])
            if dependency not in ticket_by_id and dependency in locations
        }
        for dependency in dependency_ids:
            archived = self._get_ticket_read_only(dependency)
            if archived is not None:
                ticket_by_id[dependency] = archived
        return ticket_by_id

    def runnable_report(self, sprint: str = "current", queue: str | None = None) -> dict:
        """Explain runnability for every open ticket — for ``planfile ticket next --debug`` and
        dashboards: ``{selected, servable: [ids], skipped: [{id, reason}]}`` (servable in serve order)."""
        servable, skipped = [], []
        tickets = self.list_tickets(sprint=sprint)
        ticket_by_id = self._ticket_snapshot_with_dependencies(tickets)
        for ticket in tickets:
            status = ticket.status.value if hasattr(ticket.status, "value") else str(ticket.status)
            if status != "open":
                continue
            reason = self.runnability_skip_reason(
                ticket,
                queue=queue,
                ticket_by_id=ticket_by_id,
            )
            (skipped.append({"id": ticket.id, "reason": reason}) if reason else servable.append(ticket))
        servable.sort(key=self._ticket_sort_key)
        return {"selected": servable[0].id if servable else None,
                "servable": [t.id for t in servable], "skipped": skipped}

    def next_ticket(self, sprint: str = "current", queue: str | None = None) -> Ticket | None:
        """Return the next RUNNABLE ticket (Planfile runnability contract) for queue-like workflows,
        bug-first within priority. Skips frozen-frontier / human-waiting / resource-waiting / off-goal
        / dependency-blocked tickets so an autonomous queue never loops on un-doable work."""
        tickets = self.list_tickets(sprint=sprint)
        ticket_by_id = self._ticket_snapshot_with_dependencies(tickets)
        runnable = (
            ticket
            for ticket in tickets
            if (ticket.status.value if hasattr(ticket.status, "value") else str(ticket.status))
            == "open"
            and not self.runnability_skip_reason(
                ticket,
                queue=queue,
                ticket_by_id=ticket_by_id,
            )
        )
        return min(runnable, key=self._ticket_sort_key, default=None)

    def next_tickets(
        self,
        count: int = 1,
        sprint: str = "current",
        queue: str | None = None,
        disjoint_files: bool = True,
        locked_files: set[str] | None = None,
        exclude_ids: set[str] | None = None,
    ) -> list[Ticket]:
        """Return up to `count` RUNNABLE tickets for parallel worker execution.

        Prioritizes tickets on the critical path (most downstream dependents).
        When disjoint_files is True, ensures no two returned tickets have overlapping
        file scopes, allowing multiple agents to run simultaneously without merge conflicts.
        """
        tickets = self.list_tickets(sprint=sprint)
        ticket_by_id = self._ticket_snapshot_with_dependencies(tickets)
        open_tickets = [
            t for t in tickets
            if (t.status.value if hasattr(t.status, "value") else str(t.status)) == "open"
        ]

        from planfile.core.decompose import calculate_critical_priority
        weights = calculate_critical_priority(open_tickets)

        excluded = set(exclude_ids or [])
        runnable = [
            ticket
            for ticket in open_tickets
            if ticket.id not in excluded
            and not self.runnability_skip_reason(
                ticket,
                queue=queue,
                ticket_by_id=ticket_by_id,
            )
        ]

        def sort_key(t: Ticket):
            base_key = self._ticket_sort_key(t)
            crit_weight = -weights.get(t.id, 0)
            return (base_key[0], base_key[1], crit_weight, base_key[2], base_key[3])

        runnable.sort(key=sort_key)

        active_locked_files: set[str] = set(locked_files or [])
        if not disjoint_files or (count <= 1 and not active_locked_files):
            return runnable[:count]

        selected: list[Ticket] = []
        for t in runnable:
            t_files: set[str] = set()
            for f in (t.files or []):
                if isinstance(f, str):
                    for part in f.split(","):
                        part = part.strip()
                        if part:
                            t_files.add(part)
            if t_files and not t_files.isdisjoint(active_locked_files):
                continue
            selected.append(t)
            active_locked_files.update(t_files)
            if len(selected) >= count:
                break
        return selected

    def execution_waves(self, sprint: str = "current", status: str | None = "open") -> list[list[str]]:
        """Return sprint tickets partitioned into parallel execution waves (topological layers)."""
        from planfile.core.decompose import execution_waves
        return execution_waves(self, sprint=sprint, status=status)

    def validate_dependencies(self, sprint: str = "current") -> tuple[bool, list[str]]:
        """Validate that all ticket dependencies in the sprint form an acyclic graph."""
        from planfile.core.decompose import validate_ticket_dag
        return validate_ticket_dag(self, sprint=sprint)

    def update_ticket(
        self,
        ticket_id: str,
        reason: str | None = None,
        actor: str | None = None,
        expected_updated_at: str | None = None,
        **updates,
    ):
        """Delegate with optional reason (why status/etc changed) and actor (who/by)."""
        return self.store.update_ticket(
            ticket_id,
            reason=reason,
            actor=actor,
            expected_updated_at=expected_updated_at,
            **updates,
        )

    def append_ticket_evidence(
        self,
        ticket_id: str,
        *,
        idempotency_key: str,
        collection: str,
        evidence: dict,
        notes: list[str] | None = None,
        artifacts: list[str] | None = None,
        reason: str,
        actor: str,
        expected_updated_at: str | None = None,
        expected_target: dict[str, str] | None = None,
    ):
        """Atomically append a receipt, optionally guarding new writes by ticket revision.

        An identical replay returns the current ticket and False even when the
        original append advanced the revision before its response was lost.
        ``expected_target`` refuses a ticket with the same ID in another store.
        """

        return self.store.append_ticket_evidence(
            ticket_id,
            idempotency_key=idempotency_key,
            collection=collection,
            evidence=evidence,
            notes=notes,
            artifacts=artifacts,
            reason=reason,
            actor=actor,
            expected_updated_at=expected_updated_at,
            expected_target=expected_target,
        )

    @staticmethod
    def _merge_model(current, model_cls, **changes):
        data = current.model_dump(mode="python", exclude_none=True) if current else {}
        for key, value in changes.items():
            if value is not None:
                data[key] = value
        return model_cls(**data)

    def claim_ticket(
        self,
        ticket_id: str,
        assigned_to: str | None = None,
        lease_seconds: int | None = None,
        *,
        run_id: str | None = None,
        idempotency_key: str | None = None,
        expected_revision: str | None = None,
        reason: str | None = None,
        actor: str | None = None,
    ) -> Ticket | None:
        claimed = self.claim_ticket_with_receipt(
            ticket_id,
            assigned_to=assigned_to,
            lease_seconds=lease_seconds,
            run_id=run_id,
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
            reason=reason,
            actor=actor,
        )
        return claimed[0] if claimed is not None else None

    def claim_ticket_with_receipt(
        self,
        ticket_id: str,
        assigned_to: str | None = None,
        lease_seconds: int | None = None,
        *,
        run_id: str | None = None,
        idempotency_key: str | None = None,
        expected_revision: str | None = None,
        reason: str | None = None,
        actor: str | None = None,
    ) -> tuple[Ticket, dict] | None:
        from planfile.core.claim_receipts import claim_ticket_with_receipt

        return claim_ticket_with_receipt(
            self,
            ticket_id,
            assigned_to=assigned_to,
            lease_seconds=lease_seconds,
            run_id=run_id,
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
            reason=reason,
            actor=actor,
        )

    def get_claim_receipt(
        self, ticket_id: str | None = None, *, idempotency_key: str | None = None
    ) -> dict | None:
        from planfile.core.claim_receipts import ClaimReceiptLedger

        ledger = ClaimReceiptLedger(self.store)
        if idempotency_key is not None:
            return ledger.get_by_idempotency_key(idempotency_key)
        if ticket_id is not None:
            return ledger.get_for_ticket(ticket_id)
        return None

    def verify_ticket_read_back(
        self, ticket_id: str, *, run_id: str | None = None, verified: bool = True
    ) -> dict | None:
        from planfile.core.claim_receipts import record_terminal_read_back

        return record_terminal_read_back(self, ticket_id, run_id=run_id, verified=verified)

    def start_ticket(self, ticket_id: str, assigned_to: str | None = None, *, reason: str | None = None, actor: str | None = None) -> Ticket | None:
        ticket = self.get_ticket(ticket_id)
        if not ticket:
            return None

        execution = self._merge_model(
            ticket.execution,
            TicketExecution,
            state="running",
            assigned_to=assigned_to or (ticket.execution.assigned_to if ticket.execution else None),
            started_at=ticket.execution.started_at if ticket.execution and ticket.execution.started_at else self._utcnow(),
        )
        return self.update_ticket(ticket_id, status="in_progress", execution=execution, reason=reason, actor=actor)

    def complete_ticket(
        self,
        ticket_id: str,
        note: str | None = None,
        result=None,
        artifacts: list[str] | None = None,
        completion_receipt: dict | None = None,
        *,
        reason: str | None = None,
        actor: str | None = None,
        expected_updated_at: str | None = None,
    ) -> Ticket | None:
        ticket = self.get_ticket(ticket_id, repair_index=False)
        if not ticket:
            return None

        existing_notes = list(ticket.outputs.notes) if ticket.outputs else []
        existing_artifacts = list(ticket.outputs.artifacts) if ticket.outputs else []
        outputs = self._merge_model(
            ticket.outputs,
            TicketOutputs,
            notes=existing_notes + ([note] if note else []),
            artifacts=existing_artifacts + list(artifacts or []),
            result=result if result is not None else (ticket.outputs.result if ticket.outputs else None),
            completion_receipt=(
                completion_receipt
                if completion_receipt is not None
                else (ticket.outputs.completion_receipt if ticket.outputs else None)
            ),
        )
        execution_data = ticket.execution.model_dump(mode="python", exclude_none=False) if ticket.execution else {}
        execution_data.update(
            state="done",
            finished_at=self._utcnow(),
            lease_expires_at=None,
            last_error=None,
        )
        execution = TicketExecution(**execution_data)
        return self.update_ticket(
            ticket_id, status="done", execution=execution, outputs=outputs,
            reason=reason, actor=actor, expected_updated_at=expected_updated_at,
        )

    def fail_ticket(
        self,
        ticket_id: str,
        error: str,
        *,
        reason: str | None = None,
        actor: str | None = None,
        expected_updated_at: str | None = None,
    ) -> Ticket | None:
        ticket = self.get_ticket(ticket_id, repair_index=False)
        if not ticket:
            return None

        current_attempt = ticket.execution.attempt if ticket.execution else 0
        next_attempt = current_attempt + 1
        max_attempts = ticket.execution.max_attempts if ticket.execution else 1
        exhausted = next_attempt >= max_attempts
        execution_data = ticket.execution.model_dump(mode="python", exclude_none=False) if ticket.execution else {}
        execution_data.update(
            state="failed" if exhausted else "ready",
            finished_at=self._utcnow() if exhausted else None,
            lease_expires_at=None,
            assigned_to=None,
            attempt=next_attempt,
            last_error=error,
        )
        execution = TicketExecution(**execution_data)
        return self.update_ticket(
            ticket_id,
            status="failed" if exhausted else "open",
            execution=execution,
            reason=reason or error,
            actor=actor,
            expected_updated_at=expected_updated_at,
        )

    def block_ticket(self, ticket_id: str, reason: str | None = None, note: str | None = None, *, actor: str | None = None) -> Ticket | None:
        """Mark a ticket blocked and terminate any active execution claim.

        ``update_ticket(status="blocked")`` only changes the board status. For a ticket that was
        already started, that leaves ``execution.state="running"`` behind, which watchdogs read as
        an active but idle claim. Blocking is a lifecycle transition, so it must clear the running
        execution state too.
        The `reason` is retained in history. A synthetic description is only used
        when the ticket has no accepted description to preserve.
        `actor` records who performed the block.
        """
        ticket = self.get_ticket(ticket_id)
        if not ticket:
            return None

        data = ticket.execution.model_dump(mode="python", exclude_none=False) if ticket.execution else {}
        data.update({
            "state": "blocked",
            "assigned_to": None,
            "finished_at": self._utcnow(),
            "lease_expires_at": None,
        })
        updates: dict = {"status": "blocked", "execution": TicketExecution(**data)}
        if reason:
            if not ticket.description:
                updates["description"] = f"BLOCKED: {reason}"
            updates["reason"] = reason  # for history
        if note:
            updates["outputs"] = self._append_note(ticket, note)
        if actor:
            updates["actor"] = actor
        return self.update_ticket(ticket_id, **updates)

    def _append_note(self, ticket: Ticket, note: str) -> TicketOutputs:
        """Build an updated TicketOutputs with `note` appended to existing notes.

        Preserves existing artifacts and result. Shared by ready_ticket,
        wait_for_input and update_ticket --note (PLF-koru improvement #7).
        """
        existing_notes = list(ticket.outputs.notes) if ticket.outputs else []
        existing_artifacts = list(ticket.outputs.artifacts) if ticket.outputs else []
        return self._merge_model(
            ticket.outputs,
            TicketOutputs,
            notes=existing_notes + [note],
            artifacts=existing_artifacts,
            result=ticket.outputs.result if ticket.outputs else None,
        )

    def add_ticket_note(
        self,
        ticket_id: str,
        note: str,
        *,
        actor: str | None = None,
    ) -> Ticket | None:
        """Append a note without changing ticket or execution state."""

        ticket = self.get_ticket(ticket_id)
        if not ticket:
            return None
        normalized = note.strip()
        if not normalized:
            raise ValueError("ticket_note_required")
        return self.update_ticket(
            ticket_id,
            outputs=self._append_note(ticket, normalized),
            actor=actor,
        )

    def wait_for_input(
        self,
        ticket_id: str,
        prompt: str,
        env_keys: list[str] | None = None,
        note: str | None = None,
        *,
        reason: str | None = None,
        actor: str | None = None,
    ) -> Ticket | None:
        ticket = self.get_ticket(ticket_id)
        if not ticket:
            return None

        existing_keys = list(ticket.inputs.env_keys) if ticket.inputs else []
        merged_keys = existing_keys + [key for key in (env_keys or []) if key not in existing_keys]
        inputs = self._merge_model(
            ticket.inputs,
            TicketInputs,
            prompt=prompt,
            env_keys=merged_keys,
        )
        execution = self._merge_model(
            ticket.execution,
            TicketExecution,
            state="waiting_input",
            lease_expires_at=None,
        )
        updates: dict = {"execution": execution, "inputs": inputs}
        if note:
            updates["outputs"] = self._append_note(ticket, note)
        return self.update_ticket(ticket_id, reason=reason, actor=actor, **updates)

    def ready_ticket(self, ticket_id: str, note: str | None = None, *, reason: str | None = None, actor: str | None = None) -> Ticket | None:
        ticket = self.get_ticket(ticket_id, repair_index=False)
        if not ticket:
            return None

        status_val = (
            ticket.status.value
            if hasattr(ticket.status, "value")
            else str(ticket.status)
        ).lower()
        if status_val in ("done", "canceled", "cancelled"):
            raise ImmutableTerminalReopenError("immutable_terminal_reopen")

        located = self.store._locate_ticket_source(ticket_id)
        if located is not None:
            source_sprint, _ = located
            if source_sprint.startswith(("history-", "archive-")):
                self.store.move_ticket(ticket_id, "current")
                ticket = self.get_ticket(ticket_id, repair_index=False)
                if not ticket:
                    return None

        execution_data = (
            ticket.execution.model_dump(mode="python", exclude_none=False)
            if ticket.execution
            else {}
        )
        execution_data.update(
            {
                "state": "ready",
                "assigned_to": None,
                "started_at": None,
                "finished_at": None,
                "lease_expires_at": None,
                "last_error": None,
            }
        )
        updates: dict = {
            "status": "open",
            "execution": TicketExecution(**execution_data),
        }
        if note:
            updates["outputs"] = self._append_note(ticket, note)
        if reason:
            updates["reason"] = reason
        if actor:
            updates["actor"] = actor
        return self.update_ticket(ticket_id, **updates)

    def resume_ticket(
        self,
        ticket_id: str,
        note: str | None = None,
        *,
        reason: str | None = "resumed",
        actor: str | None = None,
    ) -> Ticket | None:
        """Resume an unfinished ticket (e.g. failed or archived) and restore it to the current runnable queue."""
        return self.ready_ticket(ticket_id, note=note, reason=reason, actor=actor)


    def respond_ticket(
        self,
        ticket_id: str,
        note: str,
        next_state: str | None = "ready",
        *,
        actor: str | None = None,
        reason: str | None = None,
        delegate_to: str | None = None,
        delegate_kind: str | None = None,
    ) -> Ticket | None:
        """Persist a human response and atomically move the ticket to its next work state."""
        ticket = self.get_ticket(ticket_id)
        if not ticket:
            return None
        response = note.strip()
        if not response:
            raise ValueError("ticket_response_required")
        if next_state not in {None, "ready", "in_progress"}:
            raise ValueError("ticket_response_state_invalid")
        delegate = delegate_to.strip() if delegate_to else None
        if delegate_kind is not None and delegate_kind not in {"human", "bot"}:
            raise ValueError("ticket_delegate_kind_invalid")

        execution_data = (
            ticket.execution.model_dump(mode="python", exclude_none=False)
            if ticket.execution
            else {}
        )
        status = ticket.status
        if next_state is None:
            pass
        elif next_state == "ready":
            execution_data.update({
                "state": "ready",
                "assigned_to": None,
                "lease_expires_at": None,
                "last_error": None,
            })
            status = "open"
        else:
            execution_data.update({
                "state": "running",
                "assigned_to": actor or execution_data.get("assigned_to"),
                "started_at": execution_data.get("started_at") or self._utcnow(),
                "finished_at": None,
                "lease_expires_at": None,
                "last_error": None,
            })
            status = "in_progress"

        executor = ticket.executor
        if delegate:
            delegation_actor = self.resolve_delegation_actor(delegate)
            if delegation_actor is None:
                raise ValueError(f"ticket_delegate_not_allowed:{delegate}")
            if delegate_kind is not None and delegate_kind != delegation_actor.kind:
                raise ValueError(f"ticket_delegate_kind_mismatch:{delegate}")
            execution_data["queue"] = delegation_actor.queue
            if next_state == "in_progress":
                execution_data["assigned_to"] = delegation_actor.id
            executor = TicketExecutor(
                kind=delegation_actor.kind,
                mode="interactive" if delegation_actor.kind == "human" else "automatic",
                handler=delegation_actor.id,
            )

        return self.update_ticket(
            ticket_id,
            status=status,
            execution=TicketExecution(**execution_data),
            executor=executor,
            outputs=self._append_note(ticket, response),
            reason=reason or "human_response",
            actor=actor,
        )

    def delete_ticket(self, ticket_id: str) -> bool:
        """Delete a single ticket by ID. Returns True if deleted, False if not found."""
        return self.store.delete_ticket(ticket_id)

    def delete_tickets(self, ticket_ids: list[str]) -> tuple[list[str], list[str]]:
        """Delete multiple tickets by ID. Returns (deleted_ids, not_found_ids)."""
        return self.store.delete_tickets_bulk(ticket_ids)

    def create_tickets_bulk(
        self,
        tickets_data: list[dict],
        source: str | None = None,
        sprint: str = "current",
    ) -> list[Ticket]:
        """Validate and persist a bounded batch with one write per sprint/shard."""
        if len(tickets_data) > self.MAX_BULK_TICKETS:
            raise ValueError(
                f"bulk_ticket_limit_exceeded:{len(tickets_data)}:{self.MAX_BULK_TICKETS}"
            )
        if not tickets_data:
            return []
        with self.store.allocation_lock():
            ticket_ids = self.store._reserve_ids_unlocked(len(tickets_data))
            tickets = []
            for ticket_id, original in zip(ticket_ids, tickets_data, strict=True):
                data = dict(original)
                data.pop("id", None)
                if source and "source" not in data:
                    data["source"] = {"tool": source}
                data.setdefault("sprint", sprint)
                tickets.append(Ticket(id=ticket_id, **data))
            return self.store._create_tickets_bulk_unlocked(tickets)

    @property
    def delivery_plans(self) -> DeliveryPlanRepository:
        """Return the durable, execution-inert delivery-plan repository."""

        return DeliveryPlanRepository(self.store)

    def preflight_delivery_plan(
        self,
        payload: object,
        *,
        trusted_policy: TrustedTargetPolicyV1 = DEFAULT_TRUSTED_TARGET_POLICY,
    ) -> dict:
        """Validate and classify a compiled plan, bundle, or import envelope without writing storage."""

        return self.delivery_plans.preflight(payload, trusted_policy=trusted_policy)

    def materialize_delivery_plan(
        self,
        compiled_plan: dict,
        *,
        terminal_receipts: list[dict] | tuple[dict, ...] = (),
        trusted_policy: TrustedTargetPolicyV1 = DEFAULT_TRUSTED_TARGET_POLICY,
        external_ticket_bindings: dict[tuple[str, str], str] | None = None,
    ) -> dict:
        """Atomically materialize a Strategy DAG or recover its exact prior IDs."""

        return self.delivery_plans.materialize(
            compiled_plan,
            terminal_receipts=terminal_receipts,
            trusted_policy=trusted_policy,
            external_ticket_bindings=external_ticket_bindings,
        )

    def materialize_delivery_bundle(
        self,
        bundle: dict | DeliveryPlanBundleV1,
        *,
        trusted_policy: TrustedTargetPolicyV1 = DEFAULT_TRUSTED_TARGET_POLICY,
        dry_run: bool = False,
    ) -> dict:
        """Atomically materialize or resume a bounded multi-repo delivery bundle."""

        payload = (
            bundle.model_dump(mode="json", by_alias=True, exclude_none=False)
            if isinstance(bundle, DeliveryPlanBundleV1)
            else bundle
        )
        return self.delivery_plans.materialize_bundle(
            payload,
            trusted_policy=trusted_policy,
            dry_run=dry_run,
        )

    def migrate_delivery_plan_v1_to_v2(
        self,
        compiled_plan_v2: dict,
        *,
        trusted_policy: TrustedTargetPolicyV1 = DEFAULT_TRUSTED_TARGET_POLICY,
    ) -> dict:
        """Explicitly migrate a persisted v1 delivery plan to v2 while preserving exact ticket IDs."""

        return self.delivery_plans.migrate_v1_to_v2(
            compiled_plan_v2,
            trusted_policy=trusted_policy,
        )

    def checkpoint_delivery_candidate(self, checkpoint: dict) -> dict:
        """Append one explicit, hash-bound continuation checkpoint."""

        return self.delivery_plans.record_checkpoint(checkpoint)

    def record_delivery_terminal_receipt(self, plan_id: str, receipt: dict) -> dict:
        """Deduplicate a protected terminal receipt and close its exact slice."""

        return self.delivery_plans.record_terminal_receipt(plan_id, receipt)

    def record_delivery_split(self, split: dict) -> dict:
        """Link a split-required parent to already materialized bounded children."""

        return self.delivery_plans.record_split(split)

    def resume_delivery_plan(self, plan_id: str) -> dict:
        """Read the deterministic continuation frontier without executing tools."""

        return self.delivery_plans.resume(plan_id)

    def admit_comparative_findings(
        self,
        findings: list,
        *,
        current_target_heads: dict[str, str] | None = None,
        sprint: str = "current",
        dry_run: bool = False,
    ) -> dict:
        """Admit comparative improvement findings as idempotent repository-scoped ticket DAGs."""
        from planfile.core.comparative_findings import admit_comparative_findings

        return admit_comparative_findings(
            self,
            findings,
            current_target_heads=current_target_heads,
            sprint=sprint,
            dry_run=dry_run,
        )

    def reconcile_in_progress(
        self,
        *,
        apply: bool = False,
        sprint: str = "active",
        workspace_root: str | Path | None = None,
        now: datetime | None = None,
        actor: str = "planfile.reconcile",
    ) -> dict:
        """Reconcile ``in_progress`` tickets against live leases, worktrees, and merge receipts."""
        from planfile.reconcile import reconcile_in_progress

        return reconcile_in_progress(
            self,
            apply=apply,
            sprint=sprint,
            workspace_root=workspace_root,
            now=now,
            actor=actor,
        )

    reconcile = reconcile_in_progress

    def executable_queue(
        self,
        *,
        sprint: str = "active",
        workspace_root: str | Path | None = None,
        queue: str | None = None,
        now: datetime | None = None,
    ) -> dict:
        """Return the canonical ``planfile.executable-queue/v1`` summary for this repository."""
        from planfile.executable_queue import executable_queue

        return executable_queue(
            self,
            sprint=sprint,
            workspace_root=workspace_root,
            queue=queue,
            now=now,
        )


def quick_ticket(name: str, tool: str = "unknown", **kwargs) -> Ticket:
    """One-liner ticket creation for tools."""
    pf = Planfile.auto_discover()
    source = TicketSource(tool=tool, context=kwargs.pop("context", {}))
    return pf.create_ticket(name=name, source=source, **kwargs)


__all__ = [
    # Models
    "Strategy", "StrategyV1", "StrategyV2",
    "Sprint", "Task", "TaskPattern", "TaskType",
    "ModelHints", "ModelTier", "ModelTierV2",
    "Goal", "QualityGate",
    # Tickets
    "get_runtime_identity",
    "HEALTH_REFACTOR_CONTRACT_SCHEMA", "HealthRefactorContract",
    "validate_health_refactor_readiness",
    "Ticket", "TicketStatus", "TicketSource",
    "TicketExecutor", "TicketExecution", "TicketInputs", "TicketOutputs",
    "AUTODO_PLANFILE_IMPORT_SCHEMA", "AutodoPlanfileImportMetadataV1",
    "COMPILED_WORK_PLAN_V2_SCHEMA", "DEFAULT_TRUSTED_TARGET_POLICY",
    "DELIVERY_PLACEMENT_V2_SCHEMA", "DELIVERY_PLAN_BUNDLE_SCHEMA",
    "TRUSTED_TARGET_POLICY_SCHEMA",
    "CompiledWorkPlanV1", "CompiledWorkPlanV2",
    "CrossPlanDependencyRefV1", "DeliveryCheckpointV1",
    "DeliveryPlacementV2", "DeliveryPlanBundleV1", "DeliveryPlanError",
    "DeliveryPlanRepository", "DeliveryPlanSplitV1",
    "TicketCandidateV1", "TicketCandidateV2",
    "TrustedDeliveryTarget", "TrustedTargetPolicyV1",
    "WorkPlanTerminalReceiptV1", "compose_delivery_plan_bundle",
    "ComparativeDependencyError", "ComparativeFindingError",
    "ComparativeFindingProposal", "ExecutorOwnershipSpec",
    "ObsoleteTargetHeadError", "admit_comparative_findings",
    "compute_comparative_dedupe_key", "compute_requirement_fingerprint",
    # Reconciliation & Executable Queue
    "CROSS_STORE_BINDING_SCHEMA", "CROSS_STORE_PROJECTION_SCHEMA",
    "CROSS_STORE_QUEUE_DIAGNOSTICS_SCHEMA", "CROSS_STORE_READINESS_SCHEMA",
    "EXECUTABLE_QUEUE_SCHEMA", "PROJECTION_SOURCE_TOOL", "RECONCILE_REPORT_SCHEMA",
    "CandidateEvaluation", "QualifiedTicketObservation", "QualifiedTicketRef",
    "build_projection_dedupe_key",
    "evaluate_cross_store_graph", "evaluate_executable_candidate",
    "executable_queue", "executable_skip_reason",
    "fleet_executable_queue", "inspect_cross_store_queue",
    "is_executable_candidate",
    "parse_qualified_ticket_ref", "resolve_qualified_ticket",
    "reconcile", "reconcile_fleet_in_progress", "reconcile_in_progress",
    "sync_cross_store_projections",
    # Store & API
    "PlanfileStore", "Planfile", "quick_ticket",
    # Executors (lazy loaded)
    "StrategyExecutor", "execute_strategy", "TaskResult", "LLMClient",
    "create_openai_client", "create_litellm_client",
    # Runner (lazy loaded)
    "load_valid_strategy", "run_strategy", "verify_strategy_post_execution",
    "sync_todo_checkboxes_from_planfile",
    "run_testql_validation",
    "build_testql_tickets",
    "upsert_testql_tickets",
    "sync_testql_tickets",
    "validate_planfile_tickets",
    # DSL
    "DSLParser", "DSLExecutor", "DSLResult",
]

_COMPARATIVE_FINDING_EXPORTS = frozenset({
    "ComparativeDependencyError",
    "ComparativeFindingError",
    "ComparativeFindingProposal",
    "ExecutorOwnershipSpec",
    "ObsoleteTargetHeadError",
    "admit_comparative_findings",
    "compute_comparative_dedupe_key",
    "compute_requirement_fingerprint",
})

_RECONCILE_EXPORTS = frozenset({
    "RECONCILE_REPORT_SCHEMA",
    "reconcile",
    "reconcile_fleet_in_progress",
    "reconcile_in_progress",
})

_EXECUTABLE_QUEUE_EXPORTS = frozenset({
    "EXECUTABLE_QUEUE_SCHEMA",
    "CandidateEvaluation",
    "evaluate_executable_candidate",
    "executable_queue",
    "executable_skip_reason",
    "fleet_executable_queue",
    "is_executable_candidate",
})

_CROSS_STORE_EXPORTS = frozenset({
    "CROSS_STORE_READINESS_SCHEMA",
    "QualifiedTicketObservation",
    "QualifiedTicketRef",
    "evaluate_cross_store_graph",
    "parse_qualified_ticket_ref",
    "resolve_qualified_ticket",
})

_CROSS_STORE_PROJECTION_EXPORTS = frozenset({
    "CROSS_STORE_BINDING_SCHEMA",
    "CROSS_STORE_PROJECTION_SCHEMA",
    "CROSS_STORE_QUEUE_DIAGNOSTICS_SCHEMA",
    "PROJECTION_SOURCE_TOOL",
    "build_projection_dedupe_key",
    "inspect_cross_store_queue",
    "sync_cross_store_projections",
})

_TESTQL_EXPORTS = frozenset({
    "run_testql_validation",
    "build_testql_tickets",
    "upsert_testql_tickets",
    "sync_testql_tickets",
})


def __dir__():
    """Keep public exports discoverable before optional modules are loaded."""
    return sorted(set(globals()) | set(__all__))


# Lazy loading functions for optional integrations and executors
def __getattr__(name):
    """Lazy import optional modules when their public exports are accessed."""
    if name in _COMPARATIVE_FINDING_EXPORTS:
        from planfile.core import comparative_findings

        value = getattr(comparative_findings, name)
        globals()[name] = value
        return value
    if name in _RECONCILE_EXPORTS:
        import importlib

        reconcile_mod = importlib.import_module("planfile.reconcile")
        if name == "reconcile":
            return reconcile_mod
        value = getattr(reconcile_mod, name)
        globals()[name] = value
        return value
    if name in _EXECUTABLE_QUEUE_EXPORTS:
        import importlib

        executable_queue_mod = importlib.import_module("planfile.executable_queue")
        if name == "executable_queue":
            return executable_queue_mod
        value = getattr(executable_queue_mod, name)
        globals()[name] = value
        return value
    if name in _CROSS_STORE_EXPORTS:
        import importlib

        cross_store_mod = importlib.import_module("planfile.cross_store_deps")
        value = getattr(cross_store_mod, name)
        globals()[name] = value
        return value
    if name in _CROSS_STORE_PROJECTION_EXPORTS:
        import importlib

        proj_mod = importlib.import_module("planfile.cross_store_projection")
        value = getattr(proj_mod, name)
        globals()[name] = value
        return value
    if name in _TESTQL_EXPORTS:
        from planfile import testql_integration

        value = getattr(testql_integration, name)
        globals()[name] = value
        return value
    if name in ["runner", "executor_standalone"]:
        import importlib
        return importlib.import_module(f"planfile.{name}")
    elif name in ["load_valid_strategy", "run_strategy", "verify_strategy_post_execution"]:
        from planfile.runner import (
            load_valid_strategy,
            run_strategy,
            verify_strategy_post_execution,
        )
        if name == "load_valid_strategy":
            return load_valid_strategy
        elif name == "run_strategy":
            return run_strategy
        else:
            return verify_strategy_post_execution
    elif name in ["StrategyExecutor", "execute_strategy", "TaskResult", "LLMClient",
                 "create_openai_client", "create_litellm_client"]:
        from planfile.executor_standalone import (
            LLMClient,
            StrategyExecutor,
            TaskResult,
            create_litellm_client,
            create_openai_client,
            execute_strategy,
        )
        if name == "StrategyExecutor":
            return StrategyExecutor
        elif name == "execute_strategy":
            return execute_strategy
        elif name == "TaskResult":
            return TaskResult
        elif name == "LLMClient":
            return LLMClient
        elif name == "create_openai_client":
            return create_openai_client
        else:
            return create_litellm_client
    raise AttributeError(f"module 'planfile' has no attribute '{name}'")
