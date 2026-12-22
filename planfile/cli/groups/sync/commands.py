"""Sync command handlers for planfile CLI."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

import typer

from planfile.cli.core import console
from planfile.cli.groups.sync.core import sync_integration
from planfile.cli.groups.sync.fleet import fleet_cmd

__all__ = [
    "all_cmd",
    "fleet_cmd",
    "github_cmd",
    "gitlab_cmd",
    "jira_cmd",
    "markdown_cmd",
    "onedev_cmd",
    "publish_cmd",
    "retry_cmd",
    "watch_cmd",
]


def retry_cmd(
    directory: str = typer.Argument('.', help='Project containing the GitHub retry journal'),
    max_tickets: int = typer.Option(2, '--max-tickets', min=1, max=100, help='Maximum jobs per cycle'),
    cycles: int = typer.Option(1, '--cycles', min=1, max=100, help='Bounded polling cycles; opt in explicitly'),
    interval: float = typer.Option(30, '--interval', min=1, max=3600, help='Seconds between cycles'),
    dry_run: bool = typer.Option(False, '--dry-run', help='Preview due jobs without claiming or publishing'),
    status_only: bool = typer.Option(False, '--status', help='Show retry states without network effects'),
    ticket_ids: list[str] = typer.Option([], '--ticket', help='Retry only these local ticket IDs; repeat for multiple tickets'),
    recover_completions: bool = typer.Option(
        True,
        '--recover-completions/--no-recover-completions',
        help='Scan done tickets for missed completion enqueues before draining',
    ),
) -> None:
    """Retry queued GitHub autosync with revision fencing and persisted cooldowns.

    Uses the configured repository and exact ticket scope. Local creation remains
    valid after an implicit autosync failure; --no-sync creates no retry job.
    integrations.github.sync.enqueue_on_done=true also queues local completions.
    This explicit worker recovers missed done events before bounded delivery.
    --dry-run previews recovery without writes; --status only reads existing jobs.
    --ticket scopes both recovery and delivery and can be repeated.
    """
    import json

    from planfile import Planfile
    from planfile.sync.retry import RetryQueue, drain_retries

    pf = Planfile(directory)
    if status_only:
        jobs = RetryQueue(Path(pf.store.base_dir)).entries()
        if ticket_ids:
            selected = set(ticket_ids)
            jobs = [job for job in jobs if job['ticket_id'] in selected]
        print(json.dumps({'jobs': jobs}))
        return
    failed = False
    for cycle in range(cycles):
        options = {'max_tickets': max_tickets, 'dry_run': dry_run}
        if ticket_ids:
            options['ticket_ids'] = ticket_ids
        if not recover_completions:
            options['recover_completions'] = False
        result = drain_retries(pf, **options)
        print(json.dumps(result))
        failed = failed or bool(result['failed'])
        if not dry_run and cycle + 1 < cycles:
            time.sleep(interval)
    if failed:
        raise typer.Exit(1)


def github_cmd(
    directory: str = typer.Argument(".", help="Directory containing planfile configs"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Show what would be synced without doing it"
    ),
    direction: str = typer.Option("both", "--direction", help="Sync direction: to, from, or both"),
    ticket_ids: list[str] = typer.Option([], "--ticket", help="Sync only these local ticket IDs"),
    sprint_ids: list[str] = typer.Option([], "--sprint", help="Sync only these sprint IDs"),
    repo: str | None = typer.Option(
        None,
        "--repo",
        help="GitHub owner/repository override (useful in reusable GitHub Actions)",
    ),
    managed_only: bool = typer.Option(
        False,
        "--managed-only",
        help="Import only Issues carrying both the planfile and managed labels",
    ),
    incremental: bool = typer.Option(False, '--incremental', help='Queue changed/new outbound tickets; requires --direction to'),
    max_tickets: int = typer.Option(2, '--max-tickets', min=1, max=100, help='Maximum incremental deliveries per invocation'),
    timeout: float | None = typer.Option(
        None,
        "--timeout",
        min=0.01,
        help="Monotonic operation deadline in seconds for GitHub inbound sync",
    ),
    isolate_conflicts: bool = typer.Option(
        False,
        "--isolate-conflicts",
        help="Quarantine per-ticket local CAS/lease conflicts instead of aborting the whole repository sync",
    ),
) -> None:
    """Sync tickets with GitHub Issues."""
    resolved_timeout = (
        float(timeout)
        if isinstance(timeout, (int, float)) and not isinstance(timeout, bool)
        else None
    )
    sync_kwargs = {
        "ticket_ids": ticket_ids,
        "sprint_ids": sprint_ids,
        "repo": repo,
        "managed_only": managed_only,
        "incremental": incremental,
        "max_tickets": max_tickets,
    }
    if resolved_timeout is not None:
        sync_kwargs["timeout_seconds"] = resolved_timeout
    if isolate_conflicts is True:
        sync_kwargs["isolate_ticket_conflicts"] = True
    sync_integration(
        "github",
        directory,
        dry_run,
        direction,
        **sync_kwargs,
    )


def onedev_cmd(
    directory: str = typer.Argument(".", help="Directory containing planfile configs"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Show what would be synced without doing it"
    ),
    direction: str = typer.Option("both", "--direction", help="Sync direction: to, from, or both"),
    ticket_ids: list[str] = typer.Option([], "--ticket", help="Sync only these local ticket IDs"),
    sprint_ids: list[str] = typer.Option([], "--sprint", help="Sync only these sprint IDs"),
) -> None:
    """Sync tickets with a local OneDev Issue queue."""
    sync_integration(
        "onedev", directory, dry_run, direction, ticket_ids=ticket_ids, sprint_ids=sprint_ids
    )


def publish_cmd(
    source: str = typer.Argument("onedev", help="Source integration to import from"),
    targets: list[str] = typer.Argument(..., help="Target integration(s), for example github"),
    directory: str = typer.Option(
        ".", "--directory", "-d", help="Directory containing Planfile configs"
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show changes without writing"),
) -> None:
    """Import from one backend and publish the same Planfile tickets to target backends."""
    sync_integration(source, directory, dry_run, "from", publish_to=targets)
    for target in targets:
        sync_integration(target, directory, dry_run, "to")


def gitlab_cmd(
    directory: str = typer.Argument(".", help="Directory containing planfile configs"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Show what would be synced without doing it"
    ),
    direction: str = typer.Option("both", "--direction", help="Sync direction: to, from, or both"),
    ticket_ids: list[str] = typer.Option([], "--ticket", help="Sync only these local ticket IDs"),
    sprint_ids: list[str] = typer.Option([], "--sprint", help="Sync only these sprint IDs"),
) -> None:
    """Sync tickets with GitLab Issues."""
    sync_integration(
        "gitlab", directory, dry_run, direction, ticket_ids=ticket_ids, sprint_ids=sprint_ids
    )


def jira_cmd(
    directory: str = typer.Argument(".", help="Directory containing planfile configs"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Show what would be synced without doing it"
    ),
    direction: str = typer.Option("both", "--direction", help="Sync direction: to, from, or both"),
    ticket_ids: list[str] = typer.Option([], "--ticket", help="Sync only these local ticket IDs"),
    sprint_ids: list[str] = typer.Option([], "--sprint", help="Sync only these sprint IDs"),
) -> None:
    """Sync tickets with Jira."""
    sync_integration(
        "jira", directory, dry_run, direction, ticket_ids=ticket_ids, sprint_ids=sprint_ids
    )


def markdown_cmd(
    directory: str = typer.Argument(".", help="Directory containing planfile configs"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Show what would be synced without doing it"
    ),
    direction: str = typer.Option("both", "--direction", help="Sync direction: to, from, or both"),
    ticket_ids: list[str] = typer.Option([], "--ticket", help="Sync only these local ticket IDs"),
    sprint_ids: list[str] = typer.Option([], "--sprint", help="Sync only these sprint IDs"),
) -> None:
    """Sync tickets with markdown files (CHANGELOG.md, TODO.md)."""
    sync_integration(
        "markdown", directory, dry_run, direction, ticket_ids=ticket_ids, sprint_ids=sprint_ids
    )


def handle_no_integrations(directory: str, dry_run: bool, direction: str) -> None:
    """Handle syncing when no integrations are configured by falling back to markdown."""
    console.print("[yellow]⚠️ No integrations configured, using default markdown backend[/yellow]")
    sync_integration("markdown", directory, dry_run, direction)


def sync_all_integrations(
    integrations: list[str], directory: str, dry_run: bool, direction: str
) -> bool:
    """Sync with all configured integrations, handling errors per integration."""
    console.print(f"🔄 Syncing with integrations: {', '.join(integrations)}")

    succeeded = True
    for integration in integrations:
        console.print(f"\n📡 Syncing with {integration}...")
        try:
            sync_integration(integration, directory, dry_run, direction, show_header=False)
        except Exception as e:
            succeeded = False
            console.print(f"[red]❌ Failed to sync with {integration}: {e}[/red]")
    return succeeded


def all_cmd(
    directory: str = typer.Argument(".", help="Directory containing planfile configs"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Show what would be synced without doing it"
    ),
    direction: str = typer.Option("both", "--direction", help="Sync direction: to, from, or both"),
) -> None:
    """Sync tickets with all configured integrations."""
    from planfile.integrations.config import IntegrationConfig

    config = IntegrationConfig(directory)
    config.load_configs()

    # Check if any integrations are configured
    if not config.has_configured_integrations():
        handle_no_integrations(directory, dry_run, direction)
        return

    integrations = list(config.config.get("integrations", {}).keys())

    if not sync_all_integrations(integrations, directory, dry_run, direction):
        raise typer.Exit(1)


def _resolve_watch_integrations(config: Any, integrations: list[str] | None) -> list[str]:
    if integrations:
        return list(integrations)
    to_sync = list(config.config.get("integrations", {}).keys())
    if "markdown" not in to_sync:
        to_sync.append("markdown")
    return to_sync or ["markdown"]


def _get_planfile_dir_states(planfile_dir: Path) -> dict[str, str]:
    """Fingerprint content: an atomic writer may preserve file timestamps."""
    states: dict[str, str] = {}
    for path in planfile_dir.rglob("*"):
        # Delivery receipts are outputs, not pending input. Their timestamps
        # change after every sync and would otherwise keep the watcher busy.
        if path.relative_to(planfile_dir).parts[0] == "sync":
            continue
        if path.suffix not in {".yaml", ".yml"} or not path.is_file():
            continue
        try:
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(65536):
                    digest.update(chunk)
            states[str(path)] = digest.hexdigest()
        except OSError as error:
            # Do not silently lose the path; restored readability changes its
            # fingerprint even when timestamps remain unchanged.
            states[str(path)] = "unreadable:" + type(error).__name__
    return states


def _detect_changes(last: dict[str, str], current: dict[str, str]) -> bool:
    return last != current


def _run_sync_once(to_sync: list[str], directory: str, direction: str,
                   cooldowns: list[float] | None = None) -> bool:
    from planfile.sync.retry import retry_hint

    succeeded = True
    for integration in to_sync:
        try:
            sync_integration(integration, directory, False, direction, show_header=False)
        except Exception as error:
            succeeded = False
            hint = retry_hint(error)
            if cooldowns is not None and hint is not None:
                cooldowns.append(hint)
            console.print(f"[yellow]⚠️ Sync failed for {integration}: {type(error).__name__}[/yellow]")
    return succeeded


def watch_cmd(
    directory: str = typer.Argument(".", help="Directory to watch"),
    interval: int = typer.Option(5, "--interval", "-i", min=1, max=3600, help="Polling interval in seconds"),
    integrations: list[str] = typer.Option(
        None, "--integration", help="Specific integrations to watch (default: all configured)"
    ),
    direction: str = typer.Option("to", "--direction", help="Sync direction: to, from, or both"),
    once: bool = typer.Option(False, "--once", help="Run sync once and exit (no watch loop)"),
) -> None:
    """Reconcile .planfile at startup and watch SDK/import/file changes.

    Explicit invocation authorizes the configured integrations and direction.
    Inbound-only mode polls remote changes at the configured interval.
    SDK mutations alone remain local. Failed batches retry with backoff and
    provider cooldown; existing files are reconciled after a watcher restart.
    """
    if not 1 <= interval <= 3600:
        raise typer.BadParameter("interval must be between 1 and 3600 seconds")
    from planfile.integrations.config import IntegrationConfig

    planfile_dir = Path(directory) / ".planfile"
    if not planfile_dir.exists():
        console.print(f"[red]❌ No .planfile/ directory found in {directory}[/red]")
        raise typer.Exit(1)

    config = IntegrationConfig(directory)
    config.load_configs()
    to_sync = _resolve_watch_integrations(config, integrations)

    console.print(f"[blue]👁️ Watching {planfile_dir} for changes...[/blue]")
    console.print(f"[dim]   Sync targets: {', '.join(to_sync)}[/dim]")
    console.print(f"[dim]   Polling interval: {interval}s[/dim]")
    console.print(f"[dim]   Direction: {direction}[/dim]")
    console.print("[dim]   Press Ctrl+C to stop[/dim]\n")

    if once:
        console.print("[blue]🔄 Running one-time sync...[/blue]")
        if not _run_sync_once(to_sync, directory, direction):
            raise typer.Exit(1)
        return

    last_states: dict[str, str] = {}
    synced_once = False
    failures = 0
    next_attempt = 0.0
    try:
        while True:
            current_states = _get_planfile_dir_states(planfile_dir)
            local_changed = _detect_changes(last_states, current_states)
            pending = (
                direction in ("from", "both")
                or failures > 0
                or not synced_once
                or local_changed
            )
            effective_direction = (
                "from"
                if (direction == "both" and synced_once and not local_changed)
                else direction
            )
            if pending and time.monotonic() >= next_attempt:
                console.print("[blue]📝 Reconciling configured integrations...[/blue]")
                cooldowns: list[float] = []
                if _run_sync_once(to_sync, directory, effective_direction, cooldowns=cooldowns):
                    # Acknowledge the PRE-attempt snapshot. An edit during the
                    # provider call must remain visible to the next iteration.
                    last_states = current_states
                    synced_once = True
                    failures = 0
                    next_attempt = time.monotonic() + interval
                else:
                    failures += 1
                    backoff = min(300, 30 * 2 ** min(failures - 1, 4))
                    next_attempt = time.monotonic() + max(interval, backoff, *cooldowns)
                    console.print("[yellow]Pending changes retained for a bounded retry.[/yellow]")
            time.sleep(interval)
    except KeyboardInterrupt:
        console.print("\n[dim]👋 Watch stopped.[/dim]")
