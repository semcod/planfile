"""Ticket management CLI commands."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import typer
import yaml
from rich.table import Table

from planfile.cli.core import console
from planfile.utils.repository import normalize_repository

# Unfilled documentation-template placeholders, e.g. "<finding_key>",
# "<gate>", "<exact line + command + next step>". Automated callers
# sometimes copy example commands verbatim; such tickets are garbage.
_TEMPLATE_PLACEHOLDER_RE = re.compile(r"<[a-z][a-z0-9_+-]*(?:\s+[a-z0-9_+-]+)*>")


def _find_template_placeholders(*texts: str | None) -> list[str]:
    found: list[str] = []
    for text in texts:
        found.extend(_TEMPLATE_PLACEHOLDER_RE.findall(text or ""))
    return found


def _remote_integrations_for_ticket(ticket: Any) -> list[str]:
    remotes: list[str] = []
    sync_map = getattr(ticket, "sync", None)
    if isinstance(sync_map, dict):
        for name, payload in sync_map.items():
            if name != "markdown" and payload and name not in remotes:
                remotes.append(str(name))
    integrations = getattr(ticket, "integration", None) or []
    for name in integrations:
        if name and name != "markdown" and name not in remotes:
            remotes.append(str(name))
    if not remotes and getattr(ticket, "external_id", None):
        remotes.append("external")
    return remotes


def _notice_unsynced_remote_tickets(
    action: str,
    tickets: list[Any],
    *,
    sync: bool | None,
) -> None:
    if sync is not None:
        return
    affected: list[Any] = []
    remotes: list[str] = []
    for ticket in tickets:
        ticket_remotes = _remote_integrations_for_ticket(ticket)
        if ticket_remotes:
            affected.append(ticket)
            for name in ticket_remotes:
                if name not in remotes:
                    remotes.append(name)
    if not affected:
        return
    ids = [str(getattr(t, "id", "")) for t in affected]
    ids_text = ", ".join(ids[:10])
    if len(ids) > 10:
        ids_text += f" (+{len(ids) - 10} more)"
    console.print(
        f"[yellow]ℹ️ Local {action} saved, not synced to remote ({', '.join(remotes)}): "
        f"{ids_text}. Pass --sync (or run `planfile sync`) to push changes, "
        "or pass --no-sync to silence this notice.[/yellow]"
    )


_GITHUB_ORIGIN_PREFIXES = (
    "https://github.com/",
    "http://github.com/",
    "git@github.com:",
    "ssh://git@github.com/",
)
# configure (default): enable GitHub for the origin; warn: keep the ticket local and say so;
# error: refuse the local-only ticket; off: keep it local silently.
LOCAL_ONLY_POLICIES = ("configure", "warn", "error", "off")
LOCAL_ONLY_POLICY_ENV = "PLANFILE_LOCAL_ONLY_POLICY"
LOCAL_ONLY_POLICY_SETTING = "local_only_policy"


def _workspace_enrolled(pf: Any) -> bool:
    root = getattr(pf.store, "base_dir", None)
    return isinstance(root, Path) and (root / "sync" / "workspace.json").is_file()


def _workspace_github_target(store: Any, integrations: Any, row: dict) -> str | None:
    """Check local enrollment only. The workspace actor verifies the live account and issue."""
    import stat

    from planfile.sync.state import SyncState
    from planfile.sync.workspace import route
    from planfile.sync.workspace_github import Mismatch, checked

    path = store.base_dir / "sync/workspace.json"
    try:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        checked(stat.S_ISREG(info.st_mode) and path.resolve() == path, "enrollment_path")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            current = os.fstat(stream.fileno())
            checked(
                os.path.samestat(info, current) and current.st_uid == os.getuid()
                and not current.st_mode & 0o022,
                "enrollment_permissions",
            )
            config = json.load(stream)
        checked(config["schema"] == "planfile.workspace-github/v1", "schema")
        checked(type(config["account"]) is int and config["account"] > 0, "account")
        fallback = config["fallback"]
        repository, _ = route(row, config)
        for name in (fallback, repository):
            checked(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name), "repository")
            pin = config["repositories"][name]
            checked(type(pin["id"]) is int and pin["id"] > 0 and type(pin["private"]) is bool, "pin")
        checked(config["repositories"][fallback]["private"] is True, "fallback_visibility")
        identity = SyncState(store.base_dir, "github", repository=fallback).store_identity
        checked(config["store"] == identity, "store")

        if "github" in integrations.config.get("integrations", {}):
            standalone = integrations.get_integration_config("github").get("repo")
            checked(standalone and integrations.validate_integration("github"), "standalone_config")
            checked(normalize_repository(standalone) == repository.lower(), "repository_conflict")
        return repository
    except Mismatch as exc:
        raise typer.BadParameter(f"Workspace GitHub route rejected ({exc})") from None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise typer.BadParameter("Invalid workspace GitHub enrollment or route") from None


def _workspace_pending(store: Any, integrations: Any, row: dict, requested: str) -> bool:
    """Recheck the persisted route, including the original binding on a retry."""
    from planfile.sync.workspace import excluded

    if excluded(row):
        return False
    actual = _workspace_github_target(store, integrations, row)
    if actual != requested:
        raise typer.BadParameter(f"Workspace route changed or conflicts with {row['id']}")
    return True


def _workspace_choice(state: dict, enabled: bool) -> dict:
    result = dict(state or {})
    if enabled:
        result.pop("workspace_local_only", None)
    else:
        result["workspace_local_only"] = True
    return result


def _github_origin_repository(project_dir: Path) -> str | None:
    """Return the GitHub ``owner/name`` bound to the checkout's ``origin`` remote."""
    try:
        result = subprocess.run(
            ["git", "-C", str(project_dir), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    origin = result.stdout.strip()
    if not origin.lower().startswith(_GITHUB_ORIGIN_PREFIXES):
        return None
    try:
        return normalize_repository(origin)
    except ValueError:
        return None


def _local_only_policy(store: Any) -> str:
    """Resolve the local-only ticket policy: ``configure`` (default), ``warn``, ``error`` or ``off``."""
    raw = (os.environ.get(LOCAL_ONLY_POLICY_ENV) or "").strip().lower()
    if not raw:
        try:
            from planfile.core.configuration import ConfigurationManager

            manager = ConfigurationManager(SimpleNamespace(store=store))
            github = manager._integration_values().get("github") or {}
            sync = github.get("sync") if isinstance(github, dict) else None
            if isinstance(sync, dict):
                raw = str(sync.get(LOCAL_ONLY_POLICY_SETTING) or "").strip().lower()
        except Exception:
            raw = ""
    return raw if raw in LOCAL_ONLY_POLICIES else "configure"


def _local_only_notice(repository: str, subject: str) -> str:
    """Return the actionable message for a ticket that is not routed to GitHub."""
    return (
        f"{subject}: this checkout's Git origin is GitHub ({repository}) but "
        "integrations.github.repo is not configured, so the ticket is not routed to GitHub. "
        f"Run `planfile config set integrations.github.repo {repository}` to enable GitHub "
        "sync, or pass --no-sync to silence this notice."
    )


def _find_live_dedupe_readonly(store: Any, dedupe_label: str) -> dict[str, Any] | None:
    from planfile.core.allocator_sprints import records
    from planfile.core.fastio import load_yaml_text

    sources: list[tuple[str, Any]] = []
    if store._uses_sharded_storage():
        storage = store._sharded_storage()
        for sprint_id in storage.sprint_ids():
            shard_dir = storage.sprints_dir / f"{sprint_id}.shards"
            if shard_dir.is_dir():
                for path in sorted(shard_dir.glob("*.yaml")):
                    sources.append((sprint_id, path))
    else:
        for path in store._all_sprint_files():
            sources.append((path.stem, path))

    matches: list[dict[str, Any]] = []
    for sprint_id, path in sources:
        try:
            data = load_yaml_text(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        for row in records(data):
            status = str(row.get("status") or "")
            if status in {"done", "canceled"}:
                continue
            labels = row.get("labels") or []
            if dedupe_label in labels:
                matches.append({
                    **row,
                    "id": str(row.get("id") or ""),
                    "name": str(row.get("name") or ""),
                    "sprint": str(row.get("sprint") or sprint_id),
                    "created_at": str(row.get("created_at") or ""),
                })
    if not matches:
        return None
    return min(matches, key=lambda row: row["created_at"])


def _preview_ticket_create(
    *,
    name: str,
    sprint: str,
    labels: list[str],
    integration: list[str] | None,
    sync: bool | None,
    dedupe_key: str | None,
    intake: dict | None = None,
    sync_dry_run: bool = False,
    files: list[str] | None = None,
) -> None:
    from planfile import Planfile
    from planfile.core.store import PlanfileStore
    from planfile.integrations.config import IntegrationConfig
    from planfile.project_paths import canonical_project_root

    project_root = canonical_project_root(".")
    store = PlanfileStore(str(project_root))

    configured_integrations: list[str] = []
    valid_remote_integrations: list[str] = []
    integration_config = None
    if (project_root / ".planfile").is_dir():
        integration_config = IntegrationConfig(str(project_root))
        integration_config.load_configs()
        configured_integrations = list(integration_config.config.get("integrations", {}).keys())
        valid_remote_integrations = [
            k
            for k in configured_integrations
            if k != "markdown" and integration_config.validate_integration(k)
        ]

    target_integrations: list[str] = []
    if integration:
        target_integrations = list(integration)
    elif valid_remote_integrations:
        target_integrations = [
            k
            for k in configured_integrations
            if integration_config.validate_integration(k)
        ]
    elif sync is True:
        target_integrations = (
            list(configured_integrations) if configured_integrations else ["markdown"]
        )
        if "markdown" not in target_integrations:
            target_integrations.append("markdown")

    preview_id = "PLF-001"
    reused: dict[str, Any] | None = None
    dedupe_label = Planfile._ticket_dedupe_label(dedupe_key, list(labels))
    if store.is_initialized():
        config = store._read_config()
        preview_id = f"{config.get('prefix', 'PLF')}-{int(config.get('next_id', 1)):03d}"
        if dedupe_label:
            reused = _find_live_dedupe_readonly(store, dedupe_label)

    route_text = ", ".join(target_integrations) if target_integrations else "local-only"
    if integration and "github" in integration and integration_config is not None:
        if sync is False or sync_dry_run:
            if (store.base_dir / "sync/workspace.json").is_file():
                route_text = "local-only"
        else:
            row = {"labels": labels, "inputs": {"autonomous_intake": intake}}
            repository = _workspace_github_target(store, integration_config, row)
            if repository:
                deferred = f"github (workspace) {repository} deferred"
                if reused is not None:
                    if not _workspace_pending(store, integration_config, reused, repository):
                        deferred = "local-only"
                    target_integrations = reused.get("integration") or ["github"]
                route_text = ", ".join(
                    deferred if name == "github" else name for name in target_integrations
                )
    if not integration and (project_root / ".planfile/sync/workspace.json").is_file():
        route_text = "local-only" if sync is False else "github (workspace)"
        if reused is not None:
            route_text = "existing ticket policy"

    if reused is not None:
        console.print(
            f"[cyan]--dry-run[/cyan]: Would reuse {reused['id']}: {reused['name']} "
            f"(sprint={reused['sprint']}, integrations={route_text}; no local or remote changes made)."
        )
    else:
        console.print(
            f"[cyan]--dry-run[/cyan]: Would create {preview_id}: {name} "
            f"(sprint={sprint}, integrations={route_text}; no local or remote changes made)."
        )
        if files:
            console.print("Files", json.dumps(files), markup=False, highlight=False, soft_wrap=True)
    if (
        sync is not False
        and "github" not in valid_remote_integrations
        and "github" not in target_integrations
    ):
        repository = _github_origin_repository(project_root)
        if repository:
            console.print(
                f"[yellow]⚠️[/yellow] {_local_only_notice(repository, 'Local-only route')}"
            )


def _auto_sync(
    directory: str,
    integrations: list[str] | None = None,
    dry_run: bool = False,
    ticket_ids: list[str] | None = None,
    sprint_ids: list[str] | None = None,
) -> None:
    """Sync only the requested local records after a ticket modification."""
    from planfile.cli.groups.sync.core import sync_integration
    from planfile.integrations.config import IntegrationConfig

    config = IntegrationConfig(directory)
    config.load_configs()

    # Determine which integrations to sync
    if integrations:
        to_sync = integrations
    else:
        # Sync all configured integrations
        to_sync = list(config.config.get("integrations", {}).keys())
        # Always include markdown as fallback
        if "markdown" not in to_sync:
            to_sync.append("markdown")

    if not to_sync:
        console.print("[dim]ℹ️ No integrations configured for auto-sync[/dim]")
        return

    console.print(f"\n[blue]🔄 Auto-syncing to: {', '.join(to_sync)}...[/blue]")

    failures = []
    last_failure = None
    for integration in to_sync:
        try:
            sync_integration(
                integration,
                directory,
                dry_run,
                "to",
                show_header=False,
                ticket_ids=ticket_ids,
                sprint_ids=sprint_ids,
            )
        except typer.Exit:
            raise
        except Exception as e:
            failures.append(integration)
            last_failure = e
            console.print(f"[yellow]⚠️ Auto-sync failed for {integration}: {e}[/yellow]")
    if failures:
        console.print(
            f"[red]✗ Auto-sync failed for: {', '.join(failures)}; local ticket was retained[/red]"
        )
        raise typer.Exit(1) from last_failure


def _inbound_sync_before_create(
    directory: str,
    integrations: list[str],
    dry_run: bool = False,
    exclude_incident_noise: bool = True,
) -> None:
    """Sync remote records into local planfile before ticket creation."""
    from planfile.cli.groups.sync.core import sync_integration

    for integration in integrations:
        try:
            sync_integration(
                integration,
                directory,
                dry_run,
                "from",
                show_header=False,
                exclude_incident_noise=exclude_incident_noise,
            )
        except typer.Exit:
            pass
        except Exception as exc:
            console.print(
                f"[yellow]⚠️ Inbound sync from {integration} skipped: {exc}; proceeding with local ticket creation.[/yellow]"
            )


def format_markdown_tickets(tickets: list, details: bool = False, gh_repo: str = "") -> str:
    """Format ticket list as a markdown summary table, optionally with full details."""
    lines = []
    lines.append("| Ticket Planfile | Zewnętrzny ID / Issue | Status | Priorytet | Nazwa zadania |")
    lines.append("|:---|:---|:---:|:---:|:---|")
    for t in tickets:
        status_val = t.status.value if hasattr(t.status, 'value') else str(t.status)
        gh = t.sync.get('github', {}) if hasattr(t, 'sync') and isinstance(t.sync, dict) else {}
        issue_id = gh.get('id') or getattr(t, 'external_id', None)
        issue_url = gh.get('url') or (f"https://github.com/{gh_repo}/issues/{issue_id}" if gh_repo and issue_id else None)
        if issue_id and issue_url:
            ext_ref = f"[#{issue_id}]({issue_url})"
        elif issue_id:
            ext_ref = f"#{issue_id}"
        else:
            ext_ref = "-"
        lines.append(f"| **{t.id}** | {ext_ref} | `{status_val}` | `{t.priority}` | {t.name} |")

    if details:
        lines.append("\n---\n")
        lines.append("### 📝 Szczegóły zadań\n")
        for t in tickets:
            status_val = t.status.value if hasattr(t.status, 'value') else str(t.status)
            gh = t.sync.get('github', {}) if hasattr(t, 'sync') and isinstance(t.sync, dict) else {}
            issue_id = gh.get('id') or getattr(t, 'external_id', None)
            issue_url = gh.get('url') or (f"https://github.com/{gh_repo}/issues/{issue_id}" if gh_repo and issue_id else None)
            lines.append(f"#### {t.id}: {t.name}")
            lines.append(f"- **Status**: `{status_val}` | **Priorytet**: `{t.priority}`")
            if issue_url:
                lines.append(f"- **Zewnętrzne zgłoszenie**: [#{issue_id}]({issue_url})")
            if getattr(t, 'files', None):
                files_str = ', '.join(f"`{f}`" for f in t.files)
                lines.append(f"- **Pliki**: {files_str}")
            if getattr(t, 'labels', None):
                labels_str = ', '.join(f"`{label}`" for label in t.labels)
                lines.append(f"- **Etykiety**: {labels_str}")
            if getattr(t, 'blocked_by', None):
                lines.append(f"- **Zablokowane przez**: {', '.join(t.blocked_by)}")
            if getattr(t, 'blocks', None):
                lines.append(f"- **Blokuje**: {', '.join(t.blocks)}")
            if getattr(t, 'description', None):
                clean_lines = [
                    line for line in t.description.strip().splitlines()
                    if not line.startswith('<!-- planfile:') and not line.startswith('**Strategy Metadata:**') and not line.startswith('- repository:') and not line.startswith('- planfile_id:')
                ]
                clean_desc = '\n'.join(clean_lines).strip()
                if clean_desc:
                    lines.append(f"- **Opis**:\n  {clean_desc.replace(chr(10), chr(10) + '  ')}")
            if getattr(t, 'acceptance_criteria', None):
                lines.append("- **Kryteria akceptacji**:")
                for ac in t.acceptance_criteria:
                    lines.append(f"  - [ ] {ac}")
            lines.append("")

    return "\n".join(lines)


def _display_tickets(tickets, fmt: str = 'table', details: bool = False, gh_repo: str = "") -> None:
    """Display tickets in the requested format."""
    if fmt == 'json':
        print(json.dumps([t.model_dump(mode='json', exclude_none=True) for t in tickets], indent=2, default=str))
        return
    if fmt == 'yaml':
        console.print(yaml.dump([t.model_dump(mode='json', exclude_none=True) for t in tickets], default_flow_style=False, sort_keys=False))
        return
    if fmt in ('markdown', 'md'):
        if not tickets:
            print('Brak ticketów.')
            return
        print(format_markdown_tickets(tickets, details=details, gh_repo=gh_repo))
        return
    if not tickets:
        console.print('[dim]No tickets found.[/dim]')
        return
    table = create_ticket_table(tickets, gh_repo=gh_repo)
    console.print(table)


def _load_issue_records_from_file(issues_path: str | None) -> list[dict] | None:
    """Load optional issue records from a YAML/JSON file."""
    if not issues_path:
        return None

    path = Path(issues_path)
    if not path.exists():
        console.print(f"[red]✗[/red] Issues file not found: {issues_path}")
        raise typer.Exit(1)

    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
    except Exception as e:
        console.print(f"[red]✗[/red] Failed to read issues file: {e}")
        raise typer.Exit(1) from e

    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]

    if isinstance(data, dict):
        for key in ('issues', 'errors', 'findings', 'results', 'messages'):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]

    return []


def _print_ticket_validation_table(tickets: list[dict]) -> None:
    """Print ticket validation results in table format."""
    if not tickets:
        console.print('[dim]No matching tickets to validate.[/dim]')
        return

    table = Table(title=f'Ticket Validation ({len(tickets)})')
    table.add_column('ID', style='cyan', no_wrap=True)
    table.add_column('Status', style='bold')
    table.add_column('Reason')
    table.add_column('Files', style='dim')

    status_colors = {'current': 'green', 'stale': 'red', 'unknown': 'yellow'}

    for ticket in tickets:
        status = str(ticket.get('status', 'unknown'))
        ticket_id = str(ticket.get('ticket_id', 'unknown'))
        reason = str(ticket.get('reason', ''))
        files = ', '.join(ticket.get('files') or [])
        color = status_colors.get(status, 'white')
        table.add_row(ticket_id, f'[{color}]{status}[/{color}]', reason, files)

    console.print(table)


def ticket_validate(
    ticket_ids: list[str] = typer.Argument(None, help='Optional ticket ID(s) to validate (e.g., Q01 PLF-002)'),
    strategy: str = typer.Option('planfile.yaml', '--strategy', '-S', help='Path to strategy/planfile YAML'),
    project: str = typer.Option('.', '--project', '-p', help='Project root directory'),
    issues: str | None = typer.Option(None, '--issues', '-e', help='Optional YAML/JSON issue scan file'),
    fmt: str = typer.Option('table', '--format', help='table | json | yaml'),
    stale_only: bool = typer.Option(False, '--stale-only', help='Show only stale tickets in output'),
    fail_on_stale: bool = typer.Option(False, '--fail-on-stale', help='Exit with code 1 if stale tickets are found'),
) -> None:
    """Validate whether planfile tickets are still current against code and scan data."""
    from planfile import validate_planfile_tickets

    issue_records = _load_issue_records_from_file(issues)
    report = validate_planfile_tickets(
        strategy_path=strategy,
        project_path=project,
        issue_records=issue_records,
        ticket_ids=ticket_ids or None,
    )

    visible_tickets = report.get('tickets', [])
    if stale_only:
        visible_tickets = [ticket for ticket in visible_tickets if ticket.get('status') == 'stale']

    if fmt == 'json':
        payload = dict(report)
        payload['tickets'] = visible_tickets
        print(json.dumps(payload, indent=2, default=str))
    elif fmt == 'yaml':
        payload = dict(report)
        payload['tickets'] = visible_tickets
        console.print(yaml.dump(payload, default_flow_style=False, sort_keys=False))
    elif fmt == 'table':
        console.print(
            f"[bold]Validation:[/bold] total={report.get('total', 0)} "
            f"current={report.get('current', 0)} stale={report.get('stale', 0)} "
            f"unknown={report.get('unknown', 0)}"
        )
        _print_ticket_validation_table(visible_tickets)
    else:
        console.print(f"[red]✗[/red] Unsupported format: {fmt}")
        raise typer.Exit(1)

    if fail_on_stale and int(report.get('stale', 0)) > 0:
        raise typer.Exit(1)

def create_ticket_table(tickets, gh_repo: str = "") -> Table:
    """Create and populate a Rich table for displaying tickets."""
    table = Table(title=f'Tickets ({len(tickets)})')
    table.add_column('ID', style='cyan', no_wrap=True)
    table.add_column('External', style='magenta')
    table.add_column('Status', style='bold')
    table.add_column('Priority')
    table.add_column('Name')
    table.add_column('Labels', style='dim')
    table.add_column('Source', style='dim')
    status_colors = {'open': 'white', 'in_progress': 'yellow', 'review': 'blue', 'done': 'green', 'blocked': 'red'}
    priority_colors = {'critical': 'red bold', 'high': 'red', 'normal': 'white', 'low': 'dim'}
    for t in tickets:
        status_val = t.status.value if hasattr(t.status, 'value') else str(t.status)
        sc = status_colors.get(status_val, 'white')
        pc = priority_colors.get(t.priority, 'white')
        source_str = t.source.tool if t.source else ''
        gh = t.sync.get('github', {}) if hasattr(t, 'sync') and isinstance(t.sync, dict) else {}
        issue_id = gh.get('id') or getattr(t, 'external_id', None)
        ext_str = f"#{issue_id}" if issue_id else "-"
        table.add_row(t.id, ext_str, f'[{sc}]{status_val}[/{sc}]', f'[{pc}]{t.priority}[/{pc}]', t.name, ', '.join(t.labels) if t.labels else '', source_str)
    return table

def _unwrap_opt(val):
    return val.default if hasattr(val, "default") else val


def _parse_autonomous_intake_options(
    autonomous_intake_raw: str | None,
    repository: str | None,
    executor: str | None,
    operation: str | None,
    *,
    files: list[str] | None = None,
    criteria: list[str] | None = None,
    description: str | None = None,
    name: str | None = None,
) -> tuple[dict | None, dict | None]:
    """Parse optional autonomous coding intake CLI flags without synthesizing authority."""
    from pathlib import Path as _Path

    from planfile.autonomous_intake import (
        CANONICAL_INTAKE_SCHEMA,
        StrictIntakeJsonError,
        strict_intake_json_loads,
    )

    raw = _unwrap_opt(autonomous_intake_raw)
    repo = _unwrap_opt(repository)
    exec_name = _unwrap_opt(executor)
    op_name = _unwrap_opt(operation)
    if raw is None and repo is None and exec_name is None and op_name is None:
        return None, None

    # Flags alone describe a document built here; supplied JSON names its own schema.
    intake: dict = {"schema": CANONICAL_INTAKE_SCHEMA} if raw is None else {}
    if raw is not None:
        text = str(raw).strip()
        if text.startswith("@"):
            payload_text = _Path(text[1:]).read_text(encoding="utf-8")
        else:
            payload_text = text
        try:
            parsed = strict_intake_json_loads(payload_text)
        except StrictIntakeJsonError as exc:
            raise typer.BadParameter(
                f"invalid autonomous intake JSON: {exc}",
                param_hint="--autonomous-intake",
            ) from exc
        if not isinstance(parsed, dict):
            raise typer.BadParameter(
                "autonomous intake payload must be a JSON object",
                param_hint="--autonomous-intake",
            )
        intake.update(parsed)

    if repo is not None:
        intake["repository"] = str(repo).strip()
    if exec_name is not None or op_name is not None:
        route = dict(intake["route"]) if isinstance(intake.get("route"), dict) else {}
        if exec_name is not None:
            route["executor"] = str(exec_name).strip()
        if op_name is not None:
            route["operation"] = str(op_name).strip()
        intake["route"] = route
    if files:
        intake.setdefault("scope", list(files))
    if criteria:
        intake.setdefault("successCriteria", list(criteria))
    if "goal" not in intake:
        goal_text = (description or name or "").strip()
        if goal_text:
            intake["goal"] = goal_text

    executor_payload: dict | None = None
    if exec_name is not None:
        executor_payload = {
            "kind": "autonomous_coding",
            "mode": "automatic",
            "handler": str(exec_name).strip(),
        }
    return intake, executor_payload


def _intake_creation_files(intake: dict | None, files: list[str]) -> list[str]:
    """Project the declared scope once, keeping the consent document intact."""
    if intake is None or "scope" not in intake:
        return files

    from planfile.autonomous_intake_rules import classify_scope_path

    scope = intake["scope"]
    paths = scope.get("allowedPaths") if isinstance(scope, dict) else scope
    if not isinstance(paths, list) or not paths or any(classify_scope_path(p) for p in paths):
        raise typer.BadParameter(
            "Declare bounded paths in scope.allowedPaths and pass one --files argument per path.",
            param_hint="--autonomous-intake",
        )
    # Commas are legal filename characters. Only the exact declared names match.
    if files and set(files) != set(paths):
        raise typer.BadParameter(
            "Pass one --files argument per path, matching scope.allowedPaths exactly.",
            param_hint="--files",
        )
    return list(dict.fromkeys(paths))


def _print_autonomous_admission(ticket) -> None:
    outputs = getattr(ticket, "outputs", None)
    record = getattr(outputs, "autonomous_admission", None) if outputs is not None else None
    if not isinstance(record, dict):
        return
    decision = record.get("decision", "unknown")
    reasons = record.get("reasons") or []
    missing = record.get("missing_fields") or []
    if record.get("admitted"):
        console.print(
            f"[green]✓[/green] Autonomous intake: {decision} "
            f"(rev={record.get('revision')}, admissions={record.get('admission_count')})"
        )
    else:
        detail = f"reasons={','.join(reasons)}" if reasons else "reasons=none"
        if missing:
            detail += f" missing={','.join(missing)}"
        console.print(
            f"[yellow]⚠[/yellow] Autonomous intake: {decision} "
            f"(rev={record.get('revision')}, {detail}, grants_dispatch_authority=false)"
        )


def ticket_create(
    name: str = typer.Argument(..., help="Ticket name"),
    priority: str = typer.Option(
        "normal", "-p", "--priority", help="critical | high | normal | low"
    ),
    sprint: str = typer.Option("current", "-s", "--sprint"),
    source: str = typer.Option("human", help="Source tool name"),
    harness: str | None = typer.Option(None, "--harness", help="Planned execution harness identifier"),
    label: list[str] | None = typer.Option(None, "-l", "--label"),
    description: str = typer.Option("", "-d", "--description"),
    files: list[str] | None = typer.Option(
        None, "--files", help="File associated with this ticket. Repeat once per path."
    ),
    criteria: list[str] | None = typer.Option(
        None, "-c", "--criteria", help="Success/acceptance criteria (repeatable)"
    ),
    autonomous_intake: str | None = typer.Option(
        None, "--autonomous-intake", help="Autonomous coding intake JSON string or @file.json"
    ),
    repository: str | None = typer.Option(
        None, "--repository", help="Target repository owner/name for autonomous intake"
    ),
    executor: str | None = typer.Option(
        None, "--executor", help="Target autonomous executor handler"
    ),
    operation: str | None = typer.Option(
        None, "--operation", help="Target autonomous operation name"
    ),
    integration: list[str] | None = typer.Option(
        None, "-i", "--integration", help="Integration(s) to sync with (e.g., github, gitlab)"
    ),
    sync: bool | None = typer.Option(
        None,
        "--sync/--no-sync",
        help="Auto-sync to configured integrations after creation (defaults to true when remote integrations are configured)",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Preview ticket creation without writing to .planfile or syncing",
    ),
    sync_dry_run: bool = typer.Option(
        False,
        "--sync-dry-run",
        help="Preview remote sync only (still writes the local ticket; use --dry-run to avoid local writes)",
    ),
    inbound_sync: bool | None = typer.Option(
        None,
        "--inbound-sync/--no-inbound-sync",
        help="Inspect and sync remote issues from configured integrations before creating the ticket (defaults to true when remote integrations are configured, unless --no-sync is given)",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Create even if name/description contain unfilled <placeholder> tokens",
    ),
    dedupe_key: str | None = typer.Option(
        None, "--dedupe-key",
        help="Stable key: reuse a live ticket and append description (or name) as an occurrence note",
    ),
) -> None:
    """Create a new ticket."""
    from planfile import Planfile, TicketSource
    from planfile.core.models.ticket import TicketExecutor, TicketInputs
    from planfile.integrations.config import IntegrationConfig

    if dedupe_key is not None and not dedupe_key.strip():
        raise typer.BadParameter("dedupe key must not be empty", param_hint="--dedupe-key")
    placeholders = _find_template_placeholders(name, description)
    if placeholders and not force:
        console.print(
            f"[red]✗[/red] Refusing to create ticket with unfilled template placeholders: {', '.join(sorted(set(placeholders)))}"
        )
        console.print(
            "[dim]Fill in real values (finding key, failing line, command) or pass --force to override.[/dim]"
        )
        raise typer.Exit(2)
    criteria_list = list(_unwrap_opt(criteria) or [])
    files_list = list(_unwrap_opt(files) or [])
    intake_payload, executor_payload = _parse_autonomous_intake_options(
        autonomous_intake,
        repository,
        executor,
        operation,
        files=files_list or None,
        criteria=criteria_list or None,
        description=description,
        name=name,
    )
    files_list = _intake_creation_files(intake_payload, files_list)
    is_dry_run = bool(dry_run.default if hasattr(dry_run, "default") else dry_run)
    if is_dry_run:
        _preview_ticket_create(
            name=name,
            sprint=sprint,
            labels=list(label) if label else [],
            integration=list(integration) if integration else None,
            sync=sync.default if hasattr(sync, "default") else sync,
            dedupe_key=dedupe_key,
            intake=intake_payload,
            sync_dry_run=bool(_unwrap_opt(sync_dry_run)),
            files=files_list if intake_payload is not None else None,
        )
        return
    pf = Planfile.auto_discover()
    ticket_data = {
        "name": name,
        "priority": priority,
        "sprint": sprint,
        "source": TicketSource(tool=source),
        "labels": list(label) if label else [],
        "description": description,
    }
    if files_list:
        ticket_data["files"] = files_list
    if criteria_list:
        ticket_data["acceptance_criteria"] = criteria_list
    if harness is not None:
        ticket_data["harness"] = harness
    if intake_payload is not None:
        ticket_data["inputs"] = TicketInputs(autonomous_intake=intake_payload)
    if executor_payload is not None:
        ticket_data["executor"] = TicketExecutor(**executor_payload)

    workspace = _workspace_enrolled(pf)
    if workspace and (sync is False or sync_dry_run):
        ticket_data["sync"] = _workspace_choice({}, False)
    # A GitHub-bound checkout without any integration: under the default
    # ``configure`` policy, enable GitHub for its origin first, so this ticket and
    # every later one reaches the issue tracker. Not when the caller names
    # integrations or asks for no sync.
    if not workspace and not integration and sync is not False:
        origin_repository = _github_origin_repository(Path(pf.store.project_dir))
        if origin_repository and _local_only_policy(pf.store) == "configure":
            from planfile.core.ticket_integrations import configure_github_integration

            try:
                if configure_github_integration(pf.store.project_dir, origin_repository):
                    console.print(
                        f"[blue]ℹ️ Configured the GitHub integration from origin: {origin_repository} "
                        f"(set {LOCAL_ONLY_POLICY_ENV}=warn to keep tickets local)[/blue]"
                    )
            except Exception as exc:  # the ticket must still be created
                console.print(f"[yellow]⚠️ GitHub integration from origin not configured: {exc}[/yellow]")

    # Discover configured integrations
    integration_config = IntegrationConfig(str(pf.store.project_dir))
    integration_config.load_configs()
    configured_integrations = list(integration_config.config.get("integrations", {}).keys())
    valid_remote_integrations = [
        k
        for k in configured_integrations
        if k != "markdown" and integration_config.validate_integration(k)
    ]

    # Resolve before any inbound call or local write. An enrolled workspace owns
    # GitHub delivery, including when a matching standalone config also exists.
    workspace_repo = None
    if integration and "github" in integration and sync is not False and not sync_dry_run:
        workspace_repo = _workspace_github_target(
            pf.store, integration_config,
            {"labels": ticket_data["labels"], "inputs": {"autonomous_intake": intake_payload}},
        )
        if workspace_repo:
            valid_remote_integrations = [name for name in valid_remote_integrations if name != "github"]

    # Reconcile inbound tickets from remote integrations before creating the new ticket
    # ``--no-sync`` asks for no remote access; only an explicit ``--inbound-sync`` overrides it.
    should_inbound_sync = inbound_sync if inbound_sync is not None else sync is not False
    if should_inbound_sync and valid_remote_integrations:
        _inbound_sync_before_create(
            str(pf.store.project_dir),
            valid_remote_integrations,
            dry_run=sync_dry_run,
        )
        # Reload planfile store so newly fetched remote tickets/dedupe keys are in memory
        pf = Planfile.auto_discover()

    target_integrations: list[str] = []
    if integration:
        target_integrations = list(integration)
    elif valid_remote_integrations:
        target_integrations = [
            k
            for k in configured_integrations
            if integration_config.validate_integration(k)
        ]
    elif sync is True:
        target_integrations = (
            list(configured_integrations) if configured_integrations else ["markdown"]
        )
        if "markdown" not in target_integrations:
            target_integrations.append("markdown")

    if target_integrations:
        ticket_data["integration"] = list(target_integrations)

    # A GitHub-bound checkout must never silently create a local-only ticket.
    local_only_repository: str | None = None
    if (
        sync is not False
        and "github" not in valid_remote_integrations
        and "github" not in target_integrations
    ):
        local_only_repository = _github_origin_repository(Path(pf.store.project_dir))
    local_only_policy = _local_only_policy(pf.store) if local_only_repository else "off"
    if local_only_repository and local_only_policy == "error":
        console.print(
            "[red]✗[/red] "
            + _local_only_notice(
                local_only_repository, "Refusing to create a local-only ticket"
            )
        )
        raise typer.Exit(2)

    ticket, created = pf.create_ticket_deduplicated(
        **ticket_data, dedupe_key=dedupe_key,
        # A workspace retry must leave the original record intact, including
        # when its stored route conflicts with the requested repository.
        dedupe_note=(description or name) if dedupe_key is not None and not workspace_repo else None,
    )
    action = "Created" if created else "Reused"
    console.print(f"[green]✓[/green] {action} {ticket.id}: {ticket.name}")
    _print_autonomous_admission(ticket)
    # Still local-only after ``configure`` (it could not or would not change an
    # existing integration choice): say so, as under ``warn``.
    if local_only_repository and local_only_policy in ("warn", "configure"):
        subject = f"Local-only ticket {ticket.id}"
        console.print(f"[yellow]⚠️[/yellow] {_local_only_notice(local_only_repository, subject)}")
    if sync_dry_run:
        console.print(
            "[yellow]⚠️ --sync-dry-run previews remote sync only; local ticket was written. "
            "Use --dry-run to avoid local writes.[/yellow]"
        )
    try:
        from planfile.urtlog_bridge import maybe_emit_ticket_created

        maybe_emit_ticket_created(ticket, created=created, project_dir=pf.store.project_dir)
    except Exception:
        pass
    if not created:
        # The key identifies an existing record, including its original route.
        # Current defaults or incoming -i/-s must never retarget that record.
        target_integrations = list(ticket.integration or [])
        if sync is True and not target_integrations:
            target_integrations = ["markdown"]

    if workspace_repo or (workspace and integration and "github" in integration):
        # Only the workspace actor may publish this ticket to GitHub. Keep all
        # integration metadata and pass the other providers to the normal path.
        if workspace_repo:
            current = ticket.model_dump(mode="json")
            if _workspace_pending(pf.store, integration_config, current, workspace_repo):
                console.print(f"Workspace GitHub reconciliation pending for {ticket.id} ({workspace_repo}).")
            else:
                console.print(f"Ticket {ticket.id} retains its local-only policy.")
        target_integrations = [name for name in target_integrations if name != "github"]

    if workspace and not integration:
        if not (ticket.sync or {}).get("workspace_local_only"):
            console.print("Workspace GitHub reconciliation pending.")
        return

    # Determine whether to auto-sync
    if sync is True:
        should_sync = True
    elif sync is False:
        should_sync = False
    else:
        # sync is None: auto-sync by default if remote integrations configured or explicit -i passed
        should_sync = any(i != "markdown" for i in target_integrations)

    if should_sync and target_integrations:
        from planfile.sync.receipts import publish_intent, successful_receipt
        from planfile.sync.retry import RetryQueue, retry_hint

        queue = None
        job = None
        repository = integration_config.get_integration_config('github').get('repo')
        if 'github' in target_integrations and repository and not sync_dry_run:
            queue = RetryQueue(Path(pf.store.base_dir))
            queue.enqueue(repository, ticket.id, ticket.model_dump(mode='json'))
            job = queue.claim(repository=repository, ticket_id=ticket.id)
            if job is None:
                console.print('[yellow]GitHub delivery is already queued; use sync retry --status.[/yellow]')
                if sync is True:
                    raise typer.Exit(1)
                return
        try:
            _auto_sync(
                str(pf.store.project_dir),
                target_integrations,
                sync_dry_run,
                ticket_ids=[ticket.id],
                sprint_ids=[ticket.sprint],
            )
            if job is not None:
                current = pf.get_ticket(ticket.id)
                intent = publish_intent(ticket.id, current.model_dump(mode='json'), 'github', repository)
                receipt = successful_receipt(
                    Path(pf.store.base_dir), 'github', intent['idempotency_key'],
                )
                if intent['payload_digest'] != job['payload_digest']:
                    queue.enqueue(repository, ticket.id, current.model_dump(mode='json'))
                else:
                    if receipt is None:
                        raise RuntimeError('sync_receipt_missing')
                    queue.finish(job)
        except typer.Exit as exc:
            if job is not None:
                queue.finish(job, error=type(exc).__name__, retry_after=retry_hint(exc))
            if sync is True:
                raise
            console.print("[yellow]⚠️ Auto-sync failed; ticket was created locally.[/yellow]")
        except Exception as exc:
            if job is not None:
                queue.finish(job, error=type(exc).__name__, retry_after=retry_hint(exc))
            if sync is True:
                raise
            console.print(
                f"[yellow]⚠️ Auto-sync failed ({exc}); ticket was created locally.[/yellow]"
            )

def ticket_list(
    sprint: str = typer.Option('current', '-s', '--sprint'),
    status: str | None = typer.Option(None, help='open|in_progress|review|done|blocked|all'),
    source: str | None = typer.Option(None, help='Filter by source tool'),
    label: list[str] | None = typer.Option(None, '-l', '--label'),
    files: list[str] | None = typer.Option(None, '--files', help='Filter by file glob pattern(s)'),
    fmt: str = typer.Option('table', '--format', help='table | markdown | md | json | yaml'),
    details: bool = typer.Option(False, '-d', '--details', help='Show detailed description, files and criteria in markdown'),
) -> None:
    """List tickets with optional filters."""
    from planfile import Planfile
    from planfile.integrations.config import IntegrationConfig

    pf = Planfile.auto_discover()
    gh_repo = ""
    try:
        ic = IntegrationConfig(str(pf.store.project_dir))
        ic.load_configs()
        gh_repo = ic.config.get('integrations', {}).get('github', {}).get('repo', '')
    except Exception:
        pass

    filters = {}
    if status and status != 'all':
        filters['status'] = status
    if source:
        filters['source'] = source
    if label:
        filters['labels'] = list(label)
    if files:
        filters['files'] = files
    tickets = pf.list_tickets(sprint=sprint, **filters)
    _display_tickets(tickets, fmt, details=details, gh_repo=gh_repo)

def _annotate_blockers(pf: Any, data: dict) -> None:
    """Decorate `blocked_by` with each blocker's current status.

    Adds a sibling key ``blocker_states`` mapping each blocker ID to its
    current status (``done``, ``in_progress``, ``open``, …). Resolved
    blockers (``status == 'done'``) are additionally collected under
    ``resolved_blockers`` so it's obvious at a glance which dependencies
    are no longer gating the ticket.

    No-op when ``blocked_by`` is empty or missing. Never mutates the
    underlying ticket — purely a display enhancement (PLF-koru
    improvement #3).
    """
    blocked_by = data.get('blocked_by') or []
    if not blocked_by:
        return
    states: dict[str, str] = {}
    resolved: list[str] = []
    for blocker_id in blocked_by:
        blocker = pf.get_ticket(blocker_id, repair_index=False)
        if blocker is None:
            states[blocker_id] = 'missing'
            continue
        status_val = blocker.status
        status_str = (
            status_val.value if hasattr(status_val, 'value') else str(status_val)
        )
        states[blocker_id] = status_str
        if status_str == 'done':
            resolved.append(blocker_id)
    data['blocker_states'] = states
    if resolved:
        data['resolved_blockers'] = resolved


def ticket_show(ticket_id: str=typer.Argument(..., help='Ticket ID (e.g. PLF-001)'), fmt: str=typer.Option('yaml', '--format', help='yaml | json')) -> None:
    """Show details of a single ticket."""
    from planfile import Planfile
    pf = Planfile.auto_discover()
    # A read must not wait for index maintenance; a stale index falls back to the source.
    ticket = pf.get_ticket(ticket_id, repair_index=False)
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    data = ticket.model_dump(mode='json', exclude_none=True)
    _annotate_blockers(pf, data)
    from planfile.sync.retry import RetryQueue

    retries = RetryQueue(Path(pf.store.base_dir)).entries(ticket_id)
    if retries:
        data['sync_retry'] = retries
    if fmt == 'json':
        print(json.dumps(data, indent=2, default=str))
    else:
        console.print(yaml.dump(data, default_flow_style=False, sort_keys=False))


def ticket_next(
    sprint: str = typer.Option('current', '-s', '--sprint'),
    queue: str | None = typer.Option(None, '--queue', help='Only consider tickets in this execution queue'),
    count: int = typer.Option(1, '-c', '--count', help='Maximum number of runnable tickets to return'),
    disjoint_files: bool = typer.Option(True, '--disjoint-files/--no-disjoint-files', help='Ensure returned tickets have disjoint file scopes'),
    fmt: str = typer.Option('yaml', '--format', help='yaml | json'),
    debug: bool = typer.Option(False, '--debug', help='Explain runnability: which tickets are servable vs why each is skipped'),
) -> None:
    """Show the next runnable ticket (or disjoint batch) for queue-like workflows."""
    import os

    from planfile import Planfile

    # Normalize defaults when invoked directly as a Python callable in tests
    sprint = str(sprint.default if hasattr(sprint, 'default') else sprint)
    queue = queue.default if hasattr(queue, 'default') else queue
    count = int(count.default if hasattr(count, 'default') else count)
    disjoint_files = bool(disjoint_files.default if hasattr(disjoint_files, 'default') else disjoint_files)
    fmt = str(fmt.default if hasattr(fmt, 'default') else fmt)
    debug = bool(debug.default if hasattr(debug, 'default') else debug)

    pf = Planfile.auto_discover()
    if debug:
        report = pf.runnable_report(sprint=sprint, queue=queue)
        if os.environ.get('PLANFILE_NO_AUTONOMY_FILTER') == '1':
            report['warning'] = 'PLANFILE_NO_AUTONOMY_FILTER=1 — frontier/human tickets may be served as runnable'
        if fmt == 'json':
            print(json.dumps(report, indent=2, default=str))
        else:
            console.print(f"[bold]selected:[/bold] {report['selected']}")
            console.print(f"[green]servable ({len(report['servable'])}):[/green] {', '.join(report['servable']) or '—'}")
            for row in report['skipped']:
                console.print(f"  [dim]{row['id']} skipped:[/dim] {row['reason']}")
            if report.get('warning'):
                console.print(f"[yellow]WARNING: {report['warning']}[/yellow]")
        raise typer.Exit(0)

    if count <= 1:
        ticket = pf.next_ticket(sprint=sprint, queue=queue)
        if not ticket:
            if fmt == "json":
                print("null")
            else:
                console.print("[dim]No runnable ticket found.[/dim]")
            raise typer.Exit(0)

        data = ticket.model_dump(mode='json', exclude_none=True)
        if fmt == 'json':
            print(json.dumps(data, indent=2, default=str))
        else:
            console.print(yaml.dump(data, default_flow_style=False, sort_keys=False))
        return

    tickets = pf.next_tickets(
        count=count,
        sprint=sprint,
        queue=queue,
        disjoint_files=disjoint_files,
    )
    if not tickets:
        if fmt == "json":
            print("[]")
        else:
            console.print("[dim]No runnable tickets found.[/dim]")
        raise typer.Exit(0)

    data = [t.model_dump(mode='json', exclude_none=True) for t in tickets]
    if fmt == 'json':
        print(json.dumps(data, indent=2, default=str))
    else:
        console.print(yaml.dump(data, default_flow_style=False, sort_keys=False))


def ticket_waves(
    sprint: str = typer.Option('current', '-s', '--sprint'),
    fmt: str = typer.Option('table', '--format', help='table | json | yaml'),
) -> None:
    """Show tickets partitioned into parallel execution waves (topological layers)."""
    from planfile import Planfile

    sprint = str(sprint.default if hasattr(sprint, 'default') else sprint)
    fmt = str(fmt.default if hasattr(fmt, 'default') else fmt)

    pf = Planfile.auto_discover()
    waves = pf.execution_waves(sprint=sprint)
    if fmt == 'json':
        print(json.dumps(waves, indent=2))
        return
    if fmt == 'yaml':
        console.print(yaml.dump(waves, default_flow_style=False, sort_keys=False))
        return

    if not waves:
        console.print("[dim]No tickets found in execution waves.[/dim]")
        return

    table = Table(title=f"Execution Waves (Sprint: {sprint})")
    table.add_column("Wave", style="cyan", no_wrap=True)
    table.add_column("Count", style="magenta", justify="right")
    table.add_column("Tickets", style="green")

    for i, wave in enumerate(waves, 1):
        table.add_row(f"Wave {i}", str(len(wave)), ", ".join(wave))

    console.print(table)


def _update_status(value: str, option: str) -> str:
    """Workspace sync reads raw rows, so normalize before any update or sync decision."""
    from planfile.core.models import Ticket, TicketStatus

    status = Ticket._normalize_status(value)
    if not isinstance(status, TicketStatus):
        choices = ", ".join(item.value for item in TicketStatus)
        raise typer.BadParameter(f"Expected a ticket status ({choices}).", param_hint=option)
    return status.value


def _emit_transition(pf, action, ticket, **details):
    try:
        from planfile.urtlog_bridge import maybe_emit_ticket_event

        maybe_emit_ticket_event(action, ticket, project_dir=pf.store.project_dir, **details)
    except Exception:
        # Optional telemetry must never undo a committed ticket transition.
        pass


def ticket_update(ticket_id: str=typer.Argument(..., help='Ticket ID'), status: str | None=typer.Option(None, help='New status'), priority: str | None=typer.Option(None, '-p', '--priority'), name: str | None=typer.Option(None, help='New name'), description: str | None=typer.Option(None, '-d', '--description', help='New description (replaces existing)'), note: str | None=typer.Option(None, '-n', '--note', help='Append a note to outputs.notes (additive, does NOT replace description)'), files: list[str] | None=typer.Option(None, '--files', help='File(s) associated with this ticket'), criteria: list[str] | None=typer.Option(None, '-c', '--criteria', help='Success/acceptance criteria (repeatable)'), autonomous_intake: str | None=typer.Option(None, '--autonomous-intake', help='Autonomous coding intake JSON string or @file.json'), replace_autonomous_intake: bool=typer.Option(False, '--replace-autonomous-intake', help='Replace inputs.autonomous_intake instead of merging into the existing object (clears stale unknown keys)'), repository: str | None=typer.Option(None, '--repository', help='Target repository owner/name for autonomous intake'), executor: str | None=typer.Option(None, '--executor', help='Target autonomous executor handler'), operation: str | None=typer.Option(None, '--operation', help='Target autonomous operation name'), sync: bool | None=typer.Option(None, '--sync/--no-sync', help='Auto-sync to configured integrations after update (defaults to local-only; prints a notice for synced tickets unless --no-sync is set)'), sync_dry_run: bool=typer.Option(False, '--sync-dry-run', help='Preview sync without making changes'), harness: str | None=typer.Option(None, '--harness', help='Planned execution harness identifier')) -> None:
    """Update ticket fields. `--note` appends without replacing other fields.

    Explicit --no-sync on a completed ticket records local-only intent and
    cancels pending GitHub retries. A running attempt may already have sent
    data and is marked cancel_requested for reconciliation.
    """
    from planfile import Planfile
    sync = sync.default if hasattr(sync, 'default') else sync
    replace_intake = bool(_unwrap_opt(replace_autonomous_intake))
    if replace_intake and _unwrap_opt(autonomous_intake) is None:
        raise typer.BadParameter(
            '--replace-autonomous-intake requires --autonomous-intake',
            param_hint='--replace-autonomous-intake',
        )
    files_list = list(_unwrap_opt(files) or [])
    criteria_list = list(_unwrap_opt(criteria) or [])
    pf = Planfile.auto_discover()
    updates = {}
    if status is not None:
        status = _update_status(status, "--status")
        updates['status'] = status
    if priority:
        updates['priority'] = priority
    if name:
        updates['name'] = name
    if description is not None:
        updates['description'] = description
    if harness is not None:
        updates['harness'] = harness
    if files_list:
        updates['files'] = files_list
    if criteria_list:
        updates['acceptance_criteria'] = criteria_list
    intake_patch, executor_payload = _parse_autonomous_intake_options(
        autonomous_intake,
        repository,
        executor,
        operation,
        files=files_list or None,
        criteria=criteria_list or None,
        description=description,
        name=name,
    )
    current = None
    if intake_patch is not None or executor_payload is not None:
        current = pf.get_ticket(ticket_id)
        if current is None:
            console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
            raise typer.Exit(1)
        if intake_patch is not None:
            base_inputs = current.inputs.model_dump(mode='json', exclude_none=True) if current.inputs else {}
            if replace_intake:
                base_inputs['autonomous_intake'] = dict(intake_patch)
            else:
                existing_intake = dict(base_inputs.get('autonomous_intake') or {}) if isinstance(base_inputs.get('autonomous_intake'), dict) else {}
                if isinstance(intake_patch.get('route'), dict) and isinstance(existing_intake.get('route'), dict):
                    intake_patch['route'] = {**existing_intake['route'], **intake_patch['route']}
                base_inputs['autonomous_intake'] = {**existing_intake, **intake_patch}
            updates['inputs'] = base_inputs
        if executor_payload is not None:
            updates['executor'] = executor_payload
    if note:
        # Read the ticket first so we can append to its existing notes.
        if current is None:
            current = pf.get_ticket(ticket_id)
        if current is None:
            console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
            raise typer.Exit(1)
        updates['outputs'] = pf._append_note(current, note)
    if not updates:
        console.print('[yellow]⚠[/yellow] No updates specified.')
        raise typer.Exit(1)
    # Keep an explicit local-only decision in the same committed ticket payload,
    # so a later recovery scan cannot resurrect the completion.
    if sync is False or (sync is True and not sync_dry_run):
        from planfile.sync.completion import LOCAL_COMPLETION_KEY

        if current is None:
            current = pf.get_ticket(ticket_id)
        if current is None:
            console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
            raise typer.Exit(1)
        sync_state = dict(current.sync or {})
        prior = sync_state.get(LOCAL_COMPLETION_KEY) is True
        local_only = sync is False and (status == 'done' or (status is None and current.status == 'done'))
        if local_only:
            sync_state[LOCAL_COMPLETION_KEY] = True
        elif sync is True and not sync_dry_run:
            sync_state.pop(LOCAL_COMPLETION_KEY, None)
        if local_only != prior and (local_only or sync is True):
            updates['sync'] = sync_state
    if _workspace_enrolled(pf) and (sync is not None or sync_dry_run):
        current = current or pf.get_ticket(ticket_id)
        if current:
            updates["sync"] = _workspace_choice(
                updates.get("sync", current.sync), sync is True and not sync_dry_run
            )
    from planfile.autonomous_intake import AutonomousAdmissionError
    from planfile.core.store import TicketUpdatedAtConflictError

    # Inputs, notes and sync choices all depend on the revision read above.
    expected_updated_at = current.updated_at if current is not None else None
    try:
        ticket = pf.update_ticket(ticket_id, expected_updated_at=expected_updated_at, **updates)
    except TicketUpdatedAtConflictError as exc:
        console.print(f'[red]✗[/red] {ticket_id} changed during the update. Reload it and retry.')
        raise typer.Exit(1) from exc
    except AutonomousAdmissionError as exc:
        console.print(f'[red]✗[/red] Cannot update {ticket_id}: {exc}')
        raise typer.Exit(1) from exc
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    console.print(f'[green]✓[/green] Updated {ticket.id}')
    _print_autonomous_admission(ticket)
    _emit_transition(pf, 'update', ticket, note=note)

    if _workspace_enrolled(pf):
        return
    if sync is True:
        _auto_sync(str(pf.store.project_dir), None, sync_dry_run, ticket_ids=[ticket_id])
    else:
        _notice_unsynced_remote_tickets('update', [ticket], sync=sync)


def ticket_comment(
    ticket_id: str = typer.Argument(..., help="Mapped Planfile ticket ID"),
    message: str = typer.Argument(..., help="Text to publish as a public GitHub comment"),
    event_id: str | None = typer.Option(None, "--event-id", help="Stable id for retry-safe replay"),
    sync: bool = typer.Option(False, "--sync", help="Deliver immediately through configured GitHub sync"),
    sync_dry_run: bool = typer.Option(False, "--sync-dry-run", help="Queue only; do not deliver"),
) -> None:
    """Queue an explicitly public comment for the ticket's exact GitHub issue mapping."""
    from planfile import Planfile
    from planfile.sync.ticket_comments import queue_comment

    pf = Planfile.auto_discover()
    stable_event_id = event_id or f"cli-{__import__('time').time_ns()}"
    try:
        comment_id = queue_comment(
            pf.store, ticket_id, event_id=stable_event_id, public_body=message
        )
    except ValueError as exc:
        console.print(f"[red]✗[/red] {exc}")
        raise typer.Exit(1) from exc
    console.print(f"[green]✓[/green] Queued public comment {comment_id[:12]}…")
    if sync and not sync_dry_run:
        _auto_sync(str(pf.store.project_dir), ["github"], False, ticket_ids=[ticket_id])

def ticket_move(ticket_id: str=typer.Argument(..., help='Ticket ID'), to_sprint: str=typer.Argument(..., help='Target sprint')) -> None:
    """Move ticket to another sprint."""
    from planfile import Planfile
    pf = Planfile.auto_discover()
    ok = pf.store.move_ticket(ticket_id, to_sprint)
    if ok:
        console.print(f'[green]✓[/green] Moved {ticket_id} → {to_sprint}')
    else:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)

def ticket_import(source: str=typer.Option(..., help='Source tool name'), sprint: str=typer.Option('current', '-s', '--sprint'), from_file: str | None=typer.Option(None, '--from', help='Import from file')) -> None:
    """Import tickets from tool output (stdin JSON or file)."""
    from planfile import Planfile
    pf = Planfile.auto_discover()
    tickets = load_import_tickets(from_file, source)
    created = pf.create_tickets_bulk(tickets, source=source, sprint=sprint)
    console.print(f'[green]✓[/green] Created {len(created)} tickets from {source}')

def load_import_tickets(from_file: str | None, source: str) -> list:
    """Load tickets data from file or stdin."""
    if from_file:
        try:
            from planfile.importers import import_from_source
            tickets = import_from_source(from_file, source=source)
        except ImportError:
            with open(from_file) as f:
                data = json.load(f)
            tickets = data if isinstance(data, list) else [data]
    else:
        data = json.load(sys.stdin)
        tickets = data if isinstance(data, list) else [data]
    return tickets

def ticket_done(
    ticket_id: str=typer.Argument(..., help='Ticket ID to mark as done'),
    sync: bool=typer.Option(True, '--sync/--no-sync', help='Push the status change to configured integrations'),
) -> None:
    """Mark ticket as done (shortcut for update --status done).

    Creation already auto-syncs; closing must too, or the mapped GitHub issue
    stays open after the work is finished and the board lies.
    """
    from planfile import Planfile
    pf = Planfile.auto_discover()
    workspace = _workspace_enrolled(pf)
    current = pf.get_ticket(ticket_id) if workspace and not sync else None
    if current:
        ticket = pf.update_ticket(
            ticket_id, status="done", expected_updated_at=current.updated_at,
            sync=_workspace_choice(current.sync, False),
        )
    else:
        ticket = pf.complete_ticket(ticket_id)
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    console.print(f'[green]✓[/green] Marked {ticket.id} as [green]done[/green]')
    _emit_transition(pf, 'done', ticket)
    if sync and not workspace:
        _auto_sync(str(pf.store.project_dir), None, False, ticket_ids=[ticket.id])

def ticket_claim(
    ticket_id: str=typer.Argument(..., help='Ticket ID to claim'),
    assigned_to: str | None=typer.Option(None, '--assigned-to', help='Worker/agent claiming the ticket'),
    lease_seconds: int | None=typer.Option(None, '--lease-seconds', help='Optional soft lease duration in seconds'),
) -> None:
    """Claim a ticket for a worker without starting execution yet."""
    from planfile import Planfile
    from planfile.autonomous_intake import AutonomousAdmissionError
    pf = Planfile.auto_discover()
    try:
        ticket = pf.claim_ticket(ticket_id, assigned_to=assigned_to, lease_seconds=lease_seconds)
    except AutonomousAdmissionError as exc:
        console.print(f'[red]✗[/red] Cannot claim {ticket_id}: {exc}')
        raise typer.Exit(1) from exc
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    assignee = ticket.execution.assigned_to if ticket.execution else assigned_to
    suffix = f' by [cyan]{assignee}[/cyan]' if assignee else ''
    console.print(f'[green]✓[/green] Claimed {ticket.id}{suffix}')
    _emit_transition(pf, 'claim', ticket)

def ticket_start(
    ticket_id: str=typer.Argument(..., help='Ticket ID to start working on'),
    assigned_to: str | None=typer.Option(None, '--assigned-to', help='Worker/agent starting the ticket'),
) -> None:
    """Mark ticket as in_progress and execution state as running."""
    from planfile import Planfile
    from planfile.autonomous_intake import AutonomousAdmissionError
    pf = Planfile.auto_discover()
    try:
        ticket = pf.start_ticket(ticket_id, assigned_to=assigned_to)
    except AutonomousAdmissionError as exc:
        console.print(f'[red]✗[/red] Cannot start {ticket_id}: {exc}')
        raise typer.Exit(1) from exc
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    console.print(f'[green]✓[/green] Started {ticket.id} → [yellow]in_progress[/yellow]')
    _emit_transition(pf, 'start', ticket)

def ticket_ready(ticket_id: str=typer.Argument(..., help='Ticket ID to make runnable again'), note: str | None=typer.Option(None, '-n', '--note', help='Optional note appended to outputs.notes (e.g. resolution of the input phase)')) -> None:
    """Mark execution state as ready after human input or manual recovery."""
    from planfile import Planfile
    pf = Planfile.auto_discover()
    try:
        ticket = pf.ready_ticket(ticket_id, note=note)
    except ValueError as exc:
        console.print(f'[red]✗[/red] Cannot ready {ticket_id}: {exc}')
        raise typer.Exit(1) from exc
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    console.print(f'[green]✓[/green] Ticket {ticket.id} is [green]ready[/green]')
    _emit_transition(pf, 'ready', ticket, note=note)


def ticket_resume(
    ticket_id: str=typer.Argument(..., help='Ticket ID to resume from archive or failed state'),
    note: str | None=typer.Option(None, '-n', '--note', help='Optional note explaining recovery/resumption'),
) -> None:
    """Resume an archived or failed ticket and restore it to the current runnable queue."""
    from planfile import Planfile
    pf = Planfile.auto_discover()
    try:
        ticket = pf.resume_ticket(ticket_id, note=note)
    except ValueError as exc:
        console.print(f'[red]✗[/red] Cannot resume {ticket_id}: {exc}')
        raise typer.Exit(1) from exc
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    console.print(f'[green]✓[/green] Resumed {ticket.id} → [green]current (ready)[/green]')
    _emit_transition(pf, 'resume', ticket, note=note)


def ticket_fail(
    ticket_id: str=typer.Argument(..., help='Ticket ID to mark as failed'),
    error: str=typer.Option(..., '--error', '-e', help='Failure reason'),
) -> None:
    """Mark execution as failed and record the last error."""
    from planfile import Planfile
    pf = Planfile.auto_discover()
    ticket = pf.fail_ticket(ticket_id, error=error)
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    console.print(f'[green]✓[/green] Marked {ticket.id} as [red]failed[/red]')
    _emit_transition(pf, 'fail', ticket, reason=error)

def ticket_input(
    ticket_id: str=typer.Argument(..., help='Ticket ID waiting on human or external input'),
    prompt: str=typer.Option(..., '--prompt', help='Human-facing instruction or missing input'),
    env_key: list[str] | None=typer.Option(None, '--env-key', help='Required environment key(s)'),
    note: str | None=typer.Option(None, '-n', '--note', help='Optional note appended to outputs.notes (e.g. agent diagnosis context)'),
) -> None:
    """Mark a ticket as waiting for input and attach the prompt/env requirements."""
    from planfile import Planfile
    pf = Planfile.auto_discover()
    ticket = pf.wait_for_input(ticket_id, prompt=prompt, env_keys=list(env_key or []), note=note)
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    console.print(f'[green]✓[/green] Ticket {ticket.id} now waits for input')
    _emit_transition(pf, 'input', ticket, reason=prompt)


def ticket_complete(
    ticket_id: str=typer.Argument(..., help='Ticket ID to complete'),
    note: str | None=typer.Option(None, '--note', help='Completion note to append'),
    artifact: list[str] | None=typer.Option(None, '--artifact', help='Artifact path(s) produced by the task'),
    result_json: str | None=typer.Option(None, '--result-json', help='Structured JSON result payload'),
) -> None:
    """Complete a ticket and optionally attach outputs."""
    from planfile import Planfile
    pf = Planfile.auto_discover()
    result = json.loads(result_json) if result_json else None
    ticket = pf.complete_ticket(ticket_id, note=note, result=result, artifacts=list(artifact or []))
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    console.print(f'[green]✓[/green] Completed {ticket.id}')
    _emit_transition(pf, 'complete', ticket, note=note)

def ticket_block(ticket_id: str=typer.Argument(..., help='Ticket ID to block'), reason: str=typer.Option(None, '-r', '--reason', help='Block reason')) -> None:
    """Mark ticket as blocked and clear any running execution claim."""
    from planfile import Planfile
    pf = Planfile.auto_discover()
    ticket = pf.block_ticket(ticket_id, reason=reason)
    if not ticket:
        console.print(f'[red]✗[/red] Ticket {ticket_id} not found.')
        raise typer.Exit(1)
    console.print(f'[green]✓[/green] Blocked {ticket.id}')
    _emit_transition(pf, 'block', ticket, reason=reason)

def _collect_delete_ids(
    pf: Any,
    ticket_ids: list[str] | None,
    sprint: str | None,
    status: str | None,
    label: list[str] | None,
    source: str | None,
    files: list[str] | None,
) -> list[str]:
    to_delete: list[str] = list(ticket_ids or [])
    if sprint or status or label or source or files:
        filters: dict = {}
        if status:
            filters['status'] = status
        if source:
            filters['source'] = source
        if label:
            filters['labels'] = list(label)
        if files:
            filters['files'] = files
        sprint_arg = sprint if sprint else 'all'
        for t in pf.list_tickets(sprint=sprint_arg, **filters):
            if t.id not in to_delete:
                to_delete.append(t.id)
    return to_delete


def _confirm_and_delete(
    pf: Any, to_delete: list[str], dry_run: bool, force: bool
) -> tuple[list[str], list[str]]:
    console.print(f'[bold]Tickets to delete:[/bold] ({len(to_delete)} total)')
    for tid in sorted(to_delete):
        console.print(f'  - {tid}')
    if dry_run:
        console.print('[cyan]--dry-run[/cyan]: No tickets were deleted.')
        raise typer.Exit(0)
    if not force:
        if not typer.confirm(f'Delete {len(to_delete)} ticket(s)?'):
            console.print('[dim]Cancelled.[/dim]')
            raise typer.Exit(0)
    return pf.delete_tickets(to_delete)


def ticket_delete(
    ticket_ids: list[str] = typer.Argument(None, help='Ticket ID(s) to delete (e.g., PLF-001 PLF-002)'),
    sprint: str = typer.Option(None, '-s', '--sprint', help='Delete all tickets in sprint (use "all" for all sprints)'),
    status: str = typer.Option(None, '--status', help='Delete tickets with this status (open|in_progress|review|done|blocked)'),
    label: list[str] = typer.Option(None, '-l', '--label', help='Delete tickets with these labels'),
    source: str = typer.Option(None, '--source', help='Delete tickets from this source tool'),
    files: list[str] = typer.Option(None, '--files', help='Delete tickets associated with files matching glob pattern(s)'),
    dry_run: bool = typer.Option(False, '--dry-run', help='Preview what would be deleted without deleting'),
    force: bool = typer.Option(False, '-f', '--force', help='Skip confirmation prompt'),
    sync: bool | None = typer.Option(None, '--sync/--no-sync', help='Auto-sync to configured integrations after deletion (defaults to local-only; prints a notice for synced tickets unless --no-sync is set)'),
    sync_dry_run: bool = typer.Option(False, '--sync-dry-run', help='Preview sync without making changes'),
) -> None:
    """Delete tickets by ID(s) or filters (status, sprint, label, source, files)."""
    from planfile import Planfile
    sync = sync.default if hasattr(sync, 'default') else sync
    pf = Planfile.auto_discover()

    to_delete = _collect_delete_ids(pf, ticket_ids, sprint, status, label, source, files)
    if not to_delete:
        console.print('[yellow]⚠[/yellow] No tickets match the specified criteria.')
        raise typer.Exit(0)

    target_tickets = {tid: pf.get_ticket(tid) for tid in to_delete}
    deleted, not_found = _confirm_and_delete(pf, to_delete, dry_run, force)

    if deleted:
        console.print(f'[green]✓[/green] Deleted {len(deleted)} ticket(s): {", ".join(deleted)}')
    if not_found:
        console.print(f'[yellow]⚠[/yellow] {len(not_found)} ticket(s) not found: {", ".join(not_found)}')

    if deleted:
        if sync is True:
            _auto_sync(str(pf.store.project_dir), None, sync_dry_run, ticket_ids=deleted)
        else:
            _notice_unsynced_remote_tickets(
                'delete',
                [target_tickets[tid] for tid in deleted if target_tickets.get(tid) is not None],
                sync=sync,
            )

def _print_bulk_update_preview(
    tickets: list,
    new_status: str | None,
    new_priority: str | None,
    add_label: list[str] | None,
    remove_label: list[str] | None,
    move_to_sprint: str | None,
) -> None:
    console.print(f'[bold]Tickets to update:[/bold] ({len(tickets)} total)')
    for t in tickets:
        console.print(f'  - {t.id}: {t.name}')
    console.print('\n[bold]Updates to apply:[/bold]')
    if new_status:
        console.print(f'  status: {new_status}')
    if new_priority:
        console.print(f'  priority: {new_priority}')
    if add_label:
        console.print(f'  add labels: {", ".join(add_label)}')
    if remove_label:
        console.print(f'  remove labels: {", ".join(remove_label)}')
    if move_to_sprint:
        console.print(f'  move to sprint: {move_to_sprint}')


def _apply_label_changes(
    ticket: Any,
    base_updates: dict,
    add_label: list[str] | None,
    remove_label: list[str] | None,
) -> dict:
    updates = dict(base_updates)
    if add_label or remove_label:
        current_labels = set(ticket.labels or [])
        if add_label:
            current_labels.update(add_label)
        if remove_label:
            current_labels.difference_update(remove_label)
        updates['labels'] = list(current_labels)
    return updates


def _execute_bulk_updates(
    pf: Any,
    tickets: list,
    base_updates: dict,
    add_label: list[str] | None,
    remove_label: list[str] | None,
    move_to_sprint: str | None,
    workspace_sync: bool | None = None,
) -> tuple[list[str], list[tuple[str, str]]]:
    updated: list[str] = []
    failed: list[tuple[str, str]] = []
    for t in tickets:
        try:
            ticket_updates = _apply_label_changes(t, base_updates, add_label, remove_label)
            if workspace_sync is not None:
                ticket_updates["sync"] = _workspace_choice(t.sync, workspace_sync)
                ticket_updates["expected_updated_at"] = t.updated_at
            pf.update_ticket(t.id, **ticket_updates)
            if move_to_sprint:
                pf.store.move_ticket(t.id, move_to_sprint)
            updated.append(t.id)
        except Exception as e:
            failed.append((t.id, str(e)))
    return updated, failed


def ticket_bulk_update(
    sprint: str = typer.Option(None, '-s', '--sprint', help='Update tickets in sprint (use "all" for all sprints)'),
    status_filter: str = typer.Option(None, '--status-filter', help='Filter by current status (open|in_progress|review|done|blocked)'),
    label: list[str] = typer.Option(None, '-l', '--label', help='Filter by labels'),
    source: str = typer.Option(None, '--source', help='Filter by source tool'),
    files: list[str] = typer.Option(None, '--files', help='Filter by file glob pattern(s)'),
    # Update parameters
    new_status: str = typer.Option(None, '--new-status', help='Set new status'),
    new_priority: str = typer.Option(None, '--new-priority', help='Set new priority (critical|high|normal|low)'),
    add_label: list[str] = typer.Option(None, '--add-label', help='Add label(s)'),
    remove_label: list[str] = typer.Option(None, '--remove-label', help='Remove label(s)'),
    move_to_sprint: str = typer.Option(None, '--move-to-sprint', help='Move tickets to another sprint'),
    dry_run: bool = typer.Option(False, '--dry-run', help='Preview what would be updated without updating'),
    force: bool = typer.Option(False, '-f', '--force', help='Skip confirmation prompt'),
    sync: bool | None = typer.Option(None, '--sync/--no-sync', help='Auto-sync to configured integrations after update (defaults to local-only; prints a notice for synced tickets unless --no-sync is set)'),
    sync_dry_run: bool = typer.Option(False, '--sync-dry-run', help='Preview sync without making changes'),
) -> None:
    """Bulk update tickets matching filters. Update status, priority, labels, or sprint."""
    from planfile import Planfile
    if new_status is not None:
        new_status = _update_status(new_status, "--new-status")
    sync = sync.default if hasattr(sync, 'default') else sync
    pf = Planfile.auto_discover()

    filters: dict = {}
    if status_filter:
        filters['status'] = status_filter
    if source:
        filters['source'] = source
    if label:
        filters['labels'] = list(label)
    if files:
        filters['files'] = files

    sprint_arg = sprint if sprint else 'all'
    tickets = pf.list_tickets(sprint=sprint_arg, **filters)

    if not tickets:
        console.print('[yellow]⚠[/yellow] No tickets match the specified criteria.')
        raise typer.Exit(0)

    base_updates: dict = {}
    if new_status:
        base_updates['status'] = new_status
    if new_priority:
        base_updates['priority'] = new_priority

    if not base_updates and not add_label and not remove_label and not move_to_sprint:
        console.print('[yellow]⚠[/yellow] No updates specified. Use --new-status, --new-priority, --add-label, --remove-label, or --move-to-sprint.')
        raise typer.Exit(1)

    _print_bulk_update_preview(tickets, new_status, new_priority, add_label, remove_label, move_to_sprint)

    if dry_run:
        console.print('\n[cyan]--dry-run[/cyan]: No tickets were updated.')
        raise typer.Exit(0)

    if not force:
        if not typer.confirm(f'\nUpdate {len(tickets)} ticket(s)?'):
            console.print('[dim]Cancelled.[/dim]')
            raise typer.Exit(0)

    workspace = _workspace_enrolled(pf)
    updated, failed = _execute_bulk_updates(
        pf, tickets, base_updates, add_label, remove_label, move_to_sprint,
        (False if sync_dry_run else sync) if workspace else None,
    )

    if updated:
        console.print(f'[green]✓[/green] Updated {len(updated)} ticket(s): {", ".join(updated)}')
    if failed:
        console.print(f'[red]✗[/red] Failed to update {len(failed)} ticket(s):')
        for tid, err in failed:
            console.print(f'  - {tid}: {err}')

    if updated and not workspace:
        if sync is True:
            _auto_sync(str(pf.store.project_dir), None, sync_dry_run, ticket_ids=updated)
        else:
            updated_set = set(updated)
            _notice_unsynced_remote_tickets(
                'bulk-update',
                [t for t in tickets if t.id in updated_set],
                sync=sync,
            )


# ── Git-like decomposition: split / tree / group / merge ──────────────────────

def _parse_subtask_spec(spec: str) -> dict:
    """Parse a subtask CLI token. ``'name @ path/a.py, path/b.py'`` → file-scoped subtask
    (git-like: disjoint files never conflict); bare ``'name'`` → unscoped subtask."""
    if '@' in spec:
        name, _, files = spec.partition('@')
        flist = [f.strip() for f in files.split(',') if f.strip()]
        return {'name': name.strip(), 'files': flist}
    return {'name': spec.strip()}


def ticket_split(
    ticket_id: str=typer.Argument(..., help='Parent ticket ID to decompose'),
    subtasks: list[str]=typer.Argument(..., help="Subtask names; use 'name @ file1,file2' to scope files (conflict-free)"),
    agent: str | None=typer.Option(None, '--agent', help='Assign every subtask to ONE agent — single-owner, orchestrated without conflicts'),
    priority: str | None=typer.Option(None, '-p', '--priority', help='Override child priority (default: inherit parent)'),
    sprint: str | None=typer.Option(None, '-s', '--sprint', help='Override child sprint (default: inherit parent)'),
    no_block: bool=typer.Option(False, '--no-block', help='Do NOT block parent on children (default: parent is an epic blocked_by all subtasks)'),
    sequential: bool=typer.Option(False, '--sequential', '--seq', help='Stack subtasks in order (each blocked_by the previous) — one runnable front, conflict-free pipeline'),
    fmt: str=typer.Option('table', '--format', help='table | json'),
) -> None:
    """Split a ticket into smaller subtasks (git-like commit split). Children roll up to the
    parent, which becomes an epic blocked_by them unless --no-block. Use --sequential to run
    them strictly in order (git-stacked)."""
    from planfile import Planfile
    from planfile.core.decompose import DecomposeError, split_ticket
    pf = Planfile.auto_discover()
    specs = [_parse_subtask_spec(s) for s in subtasks]
    try:
        created = split_ticket(pf, ticket_id, specs, assignee=agent, priority=priority,
                               sprint=sprint, block_parent=not no_block, sequential=sequential)
    except DecomposeError as exc:
        console.print(f'[red]✗[/red] {exc}')
        raise typer.Exit(1) from exc
    if fmt == 'json':
        console.print(json.dumps({'parent': ticket_id, 'children': [c.id for c in created]}))
        return
    owner = f' → agent [cyan]{agent}[/cyan]' if agent else ''
    console.print(f'[green]✓[/green] Split {ticket_id} into {len(created)} subtask(s){owner}')
    for child in created:
        scope = f'  [dim]{", ".join(child.files)}[/dim]' if child.files else ''
        console.print(f'   [cyan]{child.id}[/cyan] {child.name}{scope}')


def _render_tree(node: dict, prefix: str='') -> None:
    mark = {'done': '[green]✓[/green]', 'canceled': '[dim]∅[/dim]',
            'blocked': '[red]⛔[/red]', 'in_progress': '[yellow]▶[/yellow]'}.get(node['status'], '[dim]○[/dim]')
    console.print(f"{prefix}{mark} [cyan]{node['id']}[/cyan] {node['name']} [dim]({node['status']})[/dim]")
    for child in node['children']:
        _render_tree(child, prefix + '   ')


def ticket_tree(
    ticket_id: str=typer.Argument(..., help='Root ticket ID of the decomposition'),
    fmt: str=typer.Option('table', '--format', help='table | json'),
) -> None:
    """Show a ticket's decomposition tree (parent → children) with roll-up progress."""
    from planfile import Planfile
    from planfile.core.decompose import DecomposeError, tree_progress
    pf = Planfile.auto_discover()
    try:
        prog = tree_progress(pf, ticket_id)
    except DecomposeError as exc:
        console.print(f'[red]✗[/red] {exc}')
        raise typer.Exit(1) from exc
    if fmt == 'json':
        console.print(json.dumps(prog))
        return
    _render_tree(prog['tree'])
    if prog['subtasks']:
        state = '[green]complete[/green]' if prog['complete'] else 'in progress'
        console.print(f"[dim]subtasks: {prog['done']}/{prog['subtasks']} done — {state}[/dim]")


def ticket_group(
    group_name: str=typer.Argument(..., help='Group/epic name'),
    ticket_ids: list[str]=typer.Argument(..., help='Ticket IDs to gather under the group'),
) -> None:
    """Gather related tickets under a named group (epic). Tags each with group:<name>."""
    from planfile import Planfile
    from planfile.core.decompose import DecomposeError, group_tickets
    pf = Planfile.auto_discover()
    try:
        updated = group_tickets(pf, group_name, list(ticket_ids))
    except DecomposeError as exc:
        console.print(f'[red]✗[/red] {exc}')
        raise typer.Exit(1) from exc
    console.print(f'[green]✓[/green] Grouped {len(updated)} ticket(s) under [cyan]{group_name}[/cyan]: {", ".join(updated)}')


def ticket_merge(
    child_id: str=typer.Argument(..., help='Subtask ticket to fold back'),
    into_id: str=typer.Argument(..., help='Target ticket to merge it into'),
) -> None:
    """Refactor: fold a subtask back into another ticket (git squash-like). Moves notes/files,
    cancels the child, and detaches it from its parent's children/blocked_by."""
    from planfile import Planfile
    from planfile.core.decompose import DecomposeError, merge_ticket
    pf = Planfile.auto_discover()
    try:
        result = merge_ticket(pf, child_id, into_id)
    except DecomposeError as exc:
        console.print(f'[red]✗[/red] {exc}')
        raise typer.Exit(1) from exc
    console.print(f"[green]✓[/green] Merged [cyan]{child_id}[/cyan] into [cyan]{into_id}[/cyan] "
                  f"({result['files']} file(s), {result['notes']} note(s)); child canceled")


def ticket_depend(
    ticket_id: str=typer.Argument(..., help='Ticket that gains the dependency'),
    after: list[str] | None=typer.Option(None, '--after', help='This ticket runs AFTER these (blocked_by them)'),
    before: list[str] | None=typer.Option(None, '--before', help='These run AFTER this ticket (they become blocked_by it)'),
) -> None:
    """Declare ordering between existing tickets (git-like sequencing): --after / --before."""
    from planfile import Planfile
    from planfile.core.decompose import DecomposeError, add_dependency
    pf = Planfile.auto_discover()
    if not after and not before:
        console.print('[red]✗[/red] give --after and/or --before')
        raise typer.Exit(1)
    try:
        result = add_dependency(pf, ticket_id, after=list(after or []), before=list(before or []))
    except DecomposeError as exc:
        console.print(f'[red]✗[/red] {exc}')
        raise typer.Exit(1) from exc
    parts = []
    if result['after']:
        parts.append(f"after {', '.join(result['after'])}")
    if result['before']:
        parts.append(f"before {', '.join(result['before'])}")
    console.print(f"[green]✓[/green] [cyan]{ticket_id}[/cyan] sequenced: {'; '.join(parts)}")
    try:
        from planfile.urtlog_bridge import maybe_emit_ticket_dependency

        maybe_emit_ticket_dependency(ticket_id, after=result['after'], before=result['before'], project_dir=pf.store.project_dir)
    except Exception:
        pass


# ── Semantic layer: duplicates / decompose / coverage ─────────────────────────

def ticket_duplicates(
    sprint: str=typer.Option('current', '-s', '--sprint'),
    threshold: float=typer.Option(0.85, '--threshold', '-t', help='Similarity cutoff 0..1 (embed default 0.85; lower for lexical)'),
    status: str | None=typer.Option(None, help='Only compare tickets of this status'),
    fmt: str=typer.Option('table', '--format', help='table | json'),
) -> None:
    """Detect semantically-duplicate tickets (embedding cosine, or lexical fallback offline)."""
    from planfile import Planfile
    from planfile.core.semantic import detect_duplicates
    pf = Planfile.auto_discover()
    rep = detect_duplicates(pf, threshold=threshold, sprint=sprint, status=status)
    if fmt == 'json':
        console.print(json.dumps(rep))
        return
    if not rep['duplicates']:
        console.print(f"[green]✓[/green] No duplicates ≥ {threshold} [dim]({rep['method']}, {rep['checked']} tickets)[/dim]")
        return
    console.print(f"[yellow]{len(rep['duplicates'])} possible duplicate pair(s)[/yellow] [dim]({rep['method']})[/dim]:")
    for d in rep['duplicates']:
        console.print(f"   [bold]{d['score']:.2f}[/bold]  [cyan]{d['a']}[/cyan] {d['a_name']}  ≈  [cyan]{d['b']}[/cyan] {d['b_name']}")


def ticket_decompose(
    ticket_id: str=typer.Argument(..., help='Ticket to decompose'),
    apply: bool=typer.Option(False, '--apply', help='Actually create the subtasks (via split); default is suggest-only'),
    agent: str | None=typer.Option(None, '--agent', help='Assign created subtasks to one agent'),
    sequential: bool=typer.Option(False, '--sequential', '--seq', help='Stack created subtasks in order'),
    max_subtasks: int=typer.Option(6, '--max', help='Maximum number of subtasks'),
    fmt: str=typer.Option('table', '--format', help='table | json'),
) -> None:
    """Suggest a subtask breakdown (LLM when a model is set, else heuristic). With --apply it
    creates them via split (file-scoped, single-owner)."""
    from planfile import Planfile
    from planfile.core.semantic import suggest_decomposition
    pf = Planfile.auto_discover()
    out = suggest_decomposition(pf, ticket_id, max_subtasks=max_subtasks)
    if out['atomic']:
        console.print(f"[dim]{ticket_id} looks atomic — nothing to split.[/dim]")
        raise typer.Exit(0)
    if fmt == 'json' and not apply:
        console.print(json.dumps(out))
        return
    console.print(f"[bold]{ticket_id}[/bold] → {len(out['subtasks'])} subtask(s) [dim]({out['method']})[/dim]:")
    for sub in out['subtasks']:
        scope = f"  [dim]{', '.join(sub['files'])}[/dim]" if sub.get('files') else ''
        console.print(f"   • {sub['name']}{scope}")
    if apply:
        from planfile.core.decompose import split_ticket
        created = split_ticket(pf, ticket_id, out['subtasks'], assignee=agent, sequential=sequential)
        console.print(f"[green]✓[/green] Applied: created {', '.join(c.id for c in created)}")


def ticket_coverage(
    sprint: str=typer.Option('current', '-s', '--sprint'),
    threshold: float=typer.Option(0.5, '--threshold', '-t', help='Objective↔ticket match cutoff 0..1'),
    fmt: str=typer.Option('table', '--format', help='table | json'),
) -> None:
    """Validate that a sprint's tickets semantically cover its objectives (milestones).
    Reports covered objectives and, crucially, the UNCOVERED ones — the gap in the plan."""
    from planfile import Planfile
    from planfile.core.semantic import coverage_report
    pf = Planfile.auto_discover()
    rep = coverage_report(pf, sprint=sprint, threshold=threshold)
    if fmt == 'json':
        console.print(json.dumps(rep))
        return
    if not rep['objectives']:
        console.print('[dim]No objectives declared on this sprint — nothing to cover.[/dim]')
        return
    console.print(f"[bold]Coverage[/bold] {sprint}: {rep['coverage']:.0%} "
                  f"({len(rep['covered'])}/{rep['objectives']}) [dim]({rep['method']})[/dim]")
    for c in rep['covered']:
        ids = ', '.join(f"{h['id']}" for h in c['tickets'][:3])
        console.print(f"   [green]✓[/green] {c['objective']} [dim]← {ids}[/dim]")
    for obj in rep['uncovered']:
        console.print(f"   [red]✗ UNCOVERED[/red] {obj}")


def ticket_prune_deps(
    sprint: str=typer.Option('current', '-s', '--sprint'),
    fmt: str=typer.Option('table', '--format', help='table | json'),
) -> None:
    """Remove blocked_by entries pointing at tickets that no longer exist (ghost deps that
    keep a ticket falsely blocked forever). High-value backlog-hygiene step."""
    from planfile import Planfile
    from planfile.core.decompose import prune_dangling_dependencies
    pf = Planfile.auto_discover()
    rep = prune_dangling_dependencies(pf, sprint=sprint)
    if fmt == 'json':
        console.print(json.dumps(rep))
        return
    if not rep['cleaned']:
        console.print(f"[green]\u2713[/green] No dangling dependencies [dim]({rep['scanned']} scanned)[/dim]")
        return
    for c in rep['cleaned']:
        tag = ' [green]\u2192 now runnable[/green]' if c['unblocked'] else ''
        console.print(f"   [cyan]{c['ticket']}[/cyan] dropped {', '.join(c['removed'])}{tag}")
    console.print(f"[green]\u2713[/green] Pruned {len(rep['cleaned'])} ticket(s); unblocked {len(rep['unblocked'])}")
