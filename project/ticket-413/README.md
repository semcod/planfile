# ticket-413: Verify and harden legacy sprint YAML detection and safe migration for issue #195

- **ID**: ticket-413
- **Owner**: agent:coding-agent
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION

## Goal and scope

Ensure legacy sprint YAML files with top-level or nested tasks lists are detected, validated with clear schema errors, and safely migrated to sprint.tickets idempotently without AttributeError or silent destructive rewrites.

SESSION_EXECUTION_AUTHORIZATION: validated native ticket PLF-38538; Willman request f66bef4c-3086-431a-869f-a89ec9cafda2; protected publication only.

## Acceptance criteria

- [x] AC-01: AC-1: SchemaValidator.validate_sprint and detect_document_type detect legacy top-level or nested tasks lists before interpreting planfile.sprint/v1.
- [x] AC-02: AC-2: Store.migrate_legacy_sprint_tasks explicitly and safely migrates legacy tasks to sprint.tickets while preserving IDs, titles, statuses, and custom fields without silent destructive rewrites.
- [x] AC-03: AC-3: Malformed sprint documents and non-mapping sprint/tickets fields produce explicit schema validation errors or safe handling instead of AttributeError.
- [x] AC-04: AC-4: Repeated migration runs are idempotent and legacy migration tests including malformed-input cases pass.

## Evidence

Focused validation (base `675a2844b6385a39b183b988ab8b231418f8d6be`):

- `python3 -m pytest tests/test_legacy_sprint_migration.py -q` -> 16 passed; governance plugin `GOV-PASS`.

Hardening added on top of the existing migration:

- `SchemaValidator.validate_sprint` now reports non-mapping entries inside legacy top-level and nested `tasks` lists instead of only the list itself.
- `Store.migrate_legacy_sprint_tasks` fails closed without writing when a legacy task is not a mapping, when legacy IDs are duplicated, or when a legacy record conflicts with an existing `sprint.tickets` entry.
- Identical already-copied legacy records are treated as migrated (idempotent), and generated IDs for tasks without IDs avoid existing ticket IDs and other legacy IDs.
- Tests cover malformed entries, duplicate IDs, conflicting existing tickets, identical existing tickets, and collision-free generated IDs.
