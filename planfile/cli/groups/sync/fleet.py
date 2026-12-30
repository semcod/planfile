"""Fleet GitHub synchronization across local repositories with 6h schedule integration."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import typer
import yaml
from procache import ProviderCooldownError, SQLiteResponseCache, is_rate_limit_error
from rich.table import Table

from planfile.cli.core import console, print_error, print_success
from planfile.cli.groups.sync.core import sync_integration
from planfile.integrations.config import IntegrationConfig
from planfile.sync.deadline import SyncDeadlineExceededError
from planfile.sync.outbound import OutboundSyncError

DEFAULT_INTERVAL_HOURS = 6
DEFAULT_REPO_DELAY_SECONDS = 0.5
DEFAULT_FAILURE_BACKOFF_SECONDS = 21600.0
SERVICE_NAME = "planfile-fleet-sync.service"
TIMER_NAME = "planfile-fleet-sync.timer"


def get_systemd_user_dir() -> Path:
    """Return user systemd directory, creating it if needed."""
    user_dir = Path.home() / ".config" / "systemd" / "user"
    user_dir.mkdir(parents=True, exist_ok=True)
    return user_dir


def generate_service_content(root: Path | None = None, planfile_bin: str | None = None) -> str:
    """Generate systemd user service unit content."""
    root_str = str(root.resolve()) if root else "%h/github"
    bin_str = planfile_bin or shutil.which("planfile") or "%h/miniconda3/bin/planfile"
    return f"""[Unit]
Description=Planfile Fleet GitHub Inbound Synchronization
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
RuntimeDirectory=planfile-fleet-sync
RuntimeDirectoryMode=0700
ExecStart=/usr/bin/flock --nonblock --conflict-exit-code 0 %t/planfile-fleet-sync/sync.lock {bin_str} sync fleet {root_str} --timeout 45
TimeoutStartSec=20min
Nice=10
UMask=0077
NoNewPrivileges=true
"""


def generate_timer_content(interval_hours: int = DEFAULT_INTERVAL_HOURS) -> str:
    """Generate systemd user timer unit content."""
    return f"""[Unit]
Description=Run Planfile Fleet GitHub synchronization every {interval_hours} hours

[Timer]
OnBootSec=5min
OnUnitActiveSec={interval_hours}h
Persistent=true
Unit={SERVICE_NAME}

[Install]
WantedBy=timers.target
"""


def install_fleet_systemd_timer(
    interval_hours: int = DEFAULT_INTERVAL_HOURS,
    root: Path | None = None,
) -> tuple[bool, str]:
    """Install and enable systemd user service and timer."""
    user_dir = get_systemd_user_dir()
    service_path = user_dir / SERVICE_NAME
    timer_path = user_dir / TIMER_NAME

    service_path.write_text(generate_service_content(root=root), encoding="utf-8")
    timer_path.write_text(generate_timer_content(interval_hours=interval_hours), encoding="utf-8")

    try:
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, capture_output=True, text=True)
        subprocess.run(["systemctl", "--user", "enable", "--now", TIMER_NAME], check=True, capture_output=True, text=True)
        return True, f"Installed and started {TIMER_NAME} (cycle: every {interval_hours}h)"
    except Exception as exc:
        return False, f"Failed to activate systemd timer: {exc}"


def uninstall_fleet_systemd_timer() -> tuple[bool, str]:
    """Disable and remove systemd user service and timer."""
    user_dir = get_systemd_user_dir()
    service_path = user_dir / SERVICE_NAME
    timer_path = user_dir / TIMER_NAME

    try:
        subprocess.run(["systemctl", "--user", "disable", "--now", TIMER_NAME], check=False, capture_output=True, text=True)
    except Exception:
        pass

    if service_path.exists():
        service_path.unlink()
    if timer_path.exists():
        timer_path.unlink()

    try:
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False, capture_output=True, text=True)
    except Exception:
        pass

    return True, f"Uninstalled {TIMER_NAME} and {SERVICE_NAME}"


def status_fleet_systemd_timer() -> str:
    """Check status of the systemd fleet timer."""
    try:
        res = subprocess.run(
            ["systemctl", "--user", "status", TIMER_NAME],
            capture_output=True,
            text=True,
            check=False,
        )
        return res.stdout or res.stderr
    except Exception as exc:
        return f"Could not inspect systemctl: {exc}"


def _has_git_tracked_planfile_sprints(repo_path: Path) -> bool:
    """Return True when .planfile/sprints is tracked in Git so fleet sync will not dirty primary checkouts."""
    if not (repo_path / ".git").exists():
        return False
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_path), "ls-files", "--", ".planfile/sprints"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0 and bool(res.stdout.strip())


def discover_fleet_repositories(
    root: Path,
    max_depth: int = 2,
) -> list[tuple[Path, str]]:
    """Scan subdirectories up to max_depth for .planfile stores configured with GitHub.

    Non-Git container directories (such as organization folders under
    ``~/github/<org>`` that hold an org-level ``.planfile``) are still traversed
    so child repositories are not shadowed, and any non-Git container that has
    discovered child repositories is omitted from the result.
    """
    candidates: list[tuple[Path, str, bool]] = []
    if not root.is_dir():
        return []

    # Breadth-first search bounded by max_depth
    queue: list[tuple[Path, int]] = [(root, 0)]
    while queue:
        current, depth = queue.pop(0)
        is_git_repo = (current / ".git").exists()
        if depth > 0 or (current == root and (current / ".git").is_dir()):
            try:
                planfile_dir = current / ".planfile"
                if planfile_dir.is_dir() and not planfile_dir.is_symlink():
                    try:
                        config = IntegrationConfig(str(current))
                        config.load_configs()
                        gh_cfg = config.get_integration_config("github")
                        repo_name = gh_cfg.get("repo") if isinstance(gh_cfg, dict) else None
                        if repo_name and config.validate_integration("github"):
                            if not (is_git_repo and _has_git_tracked_planfile_sprints(current)):
                                candidates.append((current, str(repo_name), is_git_repo))
                    except Exception:
                        pass
                    # Stop descending only inside an actual Git repository.
                    if is_git_repo:
                        continue
            except (PermissionError, OSError):
                continue

        if depth < max_depth:
            try:
                for entry in sorted(current.iterdir()):
                    if entry.is_dir() and not entry.name.startswith(".") and not entry.is_symlink():
                        queue.append((entry, depth + 1))
            except PermissionError:
                continue

    all_paths = [path for path, _, _ in candidates]
    return [
        (path, repo_name)
        for path, repo_name, is_git_repo in candidates
        if is_git_repo or not any(other != path and other.is_relative_to(path) for other in all_paths)
    ]


def _last_synced_timestamp(repo_path: Path) -> float:
    """Return last inbound GitHub sync epoch seconds, or 0.0 when unsynced/unreadable."""
    state_file = repo_path / ".planfile" / "sync" / "github.state.yaml"
    try:
        if not state_file.is_file() or state_file.is_symlink():
            return 0.0
        raw_yaml = state_file.read_text(encoding="utf-8")[:65536]
        data = yaml.safe_load(raw_yaml)
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return 0.0
    if not isinstance(data, dict):
        return 0.0
    raw = data.get("synced_at")
    if not isinstance(raw, str) or not raw.strip():
        return 0.0
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts = dt.timestamp()
    except (ValueError, TypeError, OverflowError):
        return 0.0
    return ts if math.isfinite(ts) else 0.0


PRIORITY_LANE_URGENT = 0
PRIORITY_LANE_ACTIVE = 1
PRIORITY_LANE_NONE = 2
PRIORITY_LANE_ACTIVE_STATUSES = frozenset({"open", "in_progress"})
PRIORITY_LANE_URGENT_PRIORITIES = frozenset({"critical", "high"})
ARCHIVED_SPRINT_PREFIXES = ("history-", "archive-")
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _priority_lane_rank(repo_path: Path) -> int:
    """Rank one fleet repository by its local active work.

    PRIORITY_LANE_URGENT marks a repository with critical or high priority
    open work, PRIORITY_LANE_ACTIVE a repository with other open work and
    PRIORITY_LANE_NONE a repository without active work. The lane lets fleet
    sync refresh busy repositories before the oldest last-sync rotation
    reaches them. Archived sprints never contribute active work.
    """
    sprints_dir = repo_path / ".planfile" / "sprints"
    try:
        paths = sorted(sprints_dir.glob("*.yaml"))
    except OSError:
        return PRIORITY_LANE_NONE
    active = False
    urgent = False
    for path in paths:
        if path.stem.startswith(ARCHIVED_SPRINT_PREFIXES):
            continue
        try:
            raw = path.read_text(encoding="utf-8")
            data = yaml.load(raw, Loader=_YAML_LOADER) if raw.strip() else None
        except (OSError, yaml.YAMLError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        sprint = data.get("sprint", data)
        tickets = sprint.get("tickets") if isinstance(sprint, dict) else None
        if not isinstance(tickets, dict):
            continue
        for ticket in tickets.values():
            if not isinstance(ticket, dict):
                continue
            status = str(ticket.get("status") or "").strip().lower()
            if status not in PRIORITY_LANE_ACTIVE_STATUSES:
                continue
            active = True
            priority = str(ticket.get("priority") or "").strip().lower()
            if priority in PRIORITY_LANE_URGENT_PRIORITIES:
                urgent = True
                break
        if urgent:
            break
    if urgent:
        return PRIORITY_LANE_URGENT
    if active:
        return PRIORITY_LANE_ACTIVE
    return PRIORITY_LANE_NONE


VALID_FLEET_DIRECTIONS = frozenset({"from", "to", "both"})
_NON_TRANSIENT_PROVIDER_MARKERS = (
    "403",
    "429",
    "rate limit",
    "ratelimit",
    "secondary limit",
    "abuse detection",
    "permission",
    "unauthorized",
    "401",
)
_TRANSIENT_FLEET_NETWORK_MARKERS = (
    "nameresolutionerror",
    "temporary failure in name resolution",
    "tls handshake timeout",
    "remotedisconnected",
    "read timed out",
    "connection aborted",
    "connection reset",
    "sync_inbound_fetch_failed",
    "sync_readback_failed",
    "httpsconnectionpool",
    "bad gateway",
    "service unavailable",
    "gateway timeout",
    "server error: 502",
    "server error: 503",
    "server error: 504",
)


def _is_rate_limit_or_cooldown_error(exc: BaseException) -> bool:
    """Return True when an exception chain signals a provider rate limit or procache cooldown."""
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ProviderCooldownError):
            return True
        if isinstance(cur, OutboundSyncError) and cur.rate_limited:
            return True
        if isinstance(cur, Exception) and is_rate_limit_error(cur):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _fleet_backoff_cache() -> SQLiteResponseCache | None:
    """Return a bounded procache store for per-repo failure rotation timestamps."""
    configured = os.environ.get("PLANFILE_FLEET_BACKOFF_PATH") or os.environ.get("SUBACTOR_PROCACHE_PATH")
    if configured:
        path = Path(configured)
    else:
        cache_root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        path = cache_root / "subactor" / "planfile-fleet-backoff.sqlite3"
    try:
        return SQLiteResponseCache(path, namespace="planfile-fleet-failure-backoff-v1")
    except Exception:
        return None


def _last_failed_timestamp(cache: SQLiteResponseCache | None, repo_path: Path) -> float:
    """Return recent failure epoch timestamp so failing repos do not starve --max-projects."""
    if cache is None:
        return 0.0
    try:
        entry = cache.get(cache.key("repo-fail-v1", str(repo_path.resolve())))
        if entry is None:
            return 0.0
        ts = float(entry.value.decode("utf-8"))
        return ts if math.isfinite(ts) and ts > 0.0 else 0.0
    except Exception:
        return 0.0


def _record_failed_timestamp(
    cache: SQLiteResponseCache | None,
    repo_path: Path,
    *,
    ttl: float = DEFAULT_FAILURE_BACKOFF_SECONDS,
) -> None:
    if cache is None or ttl <= 0:
        return
    try:
        cache.put(
            cache.key("repo-fail-v1", str(repo_path.resolve())),
            f"{time.time():.3f}".encode("utf-8"),
            ttl=ttl,
        )
    except Exception:
        pass


def _is_transient_fleet_network_error(exc: BaseException) -> bool:
    """Return True only for short-lived transport/DNS errors during read-only inbound sync."""
    if isinstance(exc, (SyncDeadlineExceededError, SystemExit, KeyboardInterrupt)):
        return False
    parts: list[str] = []
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        parts.append(str(cur))
        parts.append(type(cur).__name__)
        cur = cur.__cause__ or cur.__context__
    text = " ".join(parts).lower()
    if any(marker in text for marker in _NON_TRANSIENT_PROVIDER_MARKERS):
        return False
    return any(marker in text for marker in _TRANSIENT_FLEET_NETWORK_MARKERS)


def sync_fleet(
    root: Path,
    max_depth: int = 2,
    dry_run: bool = False,
    exclude_incident_noise: bool = True,
    managed_only: bool = False,
    max_projects: int | None = None,
    timeout_seconds: float | None = 45.0,
    direction: str = "from",
    isolate_ticket_conflicts: bool = True,
    transient_retries: int = 1,
    transient_retry_delay_seconds: float = 1.0,
    priority_lane: bool = True,
    repo_delay_seconds: float = DEFAULT_REPO_DELAY_SECONDS,
) -> dict[str, Any]:
    """Execute GitHub sync across all discovered fleet repositories."""
    norm_direction = str(direction or "from").strip().lower()
    if norm_direction not in VALID_FLEET_DIRECTIONS:
        raise ValueError(
            f"Invalid fleet sync direction {direction!r}; expected one of: from, to, both"
        )
    discovered = discover_fleet_repositories(root, max_depth=max_depth)
    lane_ranks = {
        path: (_priority_lane_rank(path) if priority_lane else PRIORITY_LANE_NONE)
        for path, _ in discovered
    }
    backoff_cache = _fleet_backoff_cache()
    last_synced = {
        path: max(_last_synced_timestamp(path), _last_failed_timestamp(backoff_cache, path))
        for path, _ in discovered
    }
    discovered.sort(
        key=lambda item: (lane_ranks[item[0]], last_synced[item[0]], str(item[0]))
    )
    priority_repositories = sum(
        1 for rank in lane_ranks.values() if rank < PRIORITY_LANE_NONE
    )
    total_discovered = len(discovered)
    if max_projects:
        discovered = discovered[:max_projects]

    stats: dict[str, Any] = {
        "scanned": len(discovered),
        "total_discovered": total_discovered,
        "deferred_by_project_limit": total_discovered - len(discovered),
        "synced": 0,
        "deferred": 0,
        "failed": 0,
        "rate_limited": False,
        "skipped_due_to_cooldown": 0,
        "direction": norm_direction,
        "priority_repositories": priority_repositories,
        "results": [],
    }

    if not discovered:
        console.print(f"[dim]ℹ️ No GitHub-integrated repositories found under {root}[/dim]")
        return stats

    dir_labels = {
        "from": "from (inbound GitHub ➔ Planfile)",
        "to": "to (outbound Planfile ➔ GitHub)",
        "both": "both (bidirectional GitHub ⇄ Planfile)",
    }
    console.print(f"\n[bold blue]🚀 Starting Fleet Sync across {len(discovered)} repositories...[/bold blue]")
    console.print(f"[dim]   Root: {root} (depth: {max_depth})[/dim]")
    console.print(f"[dim]   Direction: {dir_labels[norm_direction]}[/dim]")
    console.print(f"[dim]   Filter incident noise: {exclude_incident_noise}[/dim]")
    console.print(f"[dim]   Managed labels only: {managed_only}[/dim]")
    console.print(
        f"[dim]   Priority lane: {priority_repositories} repositories with active work[/dim]\n"
    )

    max_attempts = 1 + (max(0, transient_retries) if norm_direction == "from" else 0)
    pacing_delay = max(0.0, float(repo_delay_seconds))
    for idx, (repo_path, gh_repo) in enumerate(discovered):
        repo_name = repo_path.name
        console.print(f"[bold cyan]📁 {repo_name}[/bold cyan] [dim]({gh_repo})[/dim]")
        sync_kwargs: dict[str, Any] = {
            "dry_run": dry_run,
            "direction": norm_direction,
            "show_header": False,
            "managed_only": managed_only,
            "exclude_incident_noise": exclude_incident_noise,
            "isolate_ticket_conflicts": isolate_ticket_conflicts,
        }
        if timeout_seconds is not None:
            sync_kwargs["timeout_seconds"] = timeout_seconds
        stop_for_cooldown = False
        for attempt in range(1, max_attempts + 1):
            try:
                sync_integration("github", str(repo_path), **sync_kwargs)
                stats["synced"] += 1
                stats["results"].append({"repo": repo_name, "github": gh_repo, "status": "ok"})
                break
            except (Exception, SystemExit) as exc:
                exit_code = getattr(exc, "exit_code", getattr(exc, "code", None))
                if (
                    isinstance(exc, (typer.Exit, SystemExit))
                    and exit_code == 2
                    and norm_direction in {"to", "both"}
                ):
                    stats["deferred"] += 1
                    stats["results"].append({
                        "repo": repo_name,
                        "github": gh_repo,
                        "status": "deferred",
                        "reason": "deferred_outbound_conflicts",
                    })
                    console.print(
                        f"  [yellow]⚠ Synced with deferred outbound conflicts for {repo_name}[/yellow]"
                    )
                    break
                if _is_rate_limit_or_cooldown_error(exc):
                    stats["failed"] += 1
                    stats["rate_limited"] = True
                    remaining_repos = len(discovered) - (idx + 1)
                    stats["skipped_due_to_cooldown"] = remaining_repos
                    stats["results"].append({
                        "repo": repo_name,
                        "github": gh_repo,
                        "status": "error",
                        "error": str(exc) or type(exc).__name__,
                        "rate_limited": True,
                    })
                    console.print(
                        f"  [red]✗ Rate limit / procache cooldown reached on {repo_name}; "
                        f"pausing fleet sync ({remaining_repos} remaining repo(s) deferred)[/red]"
                    )
                    stop_for_cooldown = True
                    break
                if attempt < max_attempts and _is_transient_fleet_network_error(exc):
                    console.print(
                        f"  [yellow]↻ Transient fetch error for {repo_name}; "
                        f"retrying ({attempt}/{max_attempts - 1})[/yellow]"
                    )
                    if transient_retry_delay_seconds > 0:
                        time.sleep(transient_retry_delay_seconds)
                    continue
                stats["failed"] += 1
                if not dry_run:
                    _record_failed_timestamp(backoff_cache, repo_path)
                stats["results"].append({
                    "repo": repo_name,
                    "github": gh_repo,
                    "status": "error",
                    "error": str(exc) or type(exc).__name__,
                })
                console.print(f"  [red]✗ Sync error for {repo_name}: {exc}[/red]")
                break
        if stop_for_cooldown:
            break
        if not dry_run and pacing_delay > 0 and idx + 1 < len(discovered):
            time.sleep(pacing_delay)

    return stats


def fleet_cmd(
    root: str = typer.Argument(
        str(Path.home() / "github"),
        help="Root directory containing repositories (e.g. ~/github)",
    ),
    depth: int = typer.Option(2, "--depth", "-d", help="Directory search depth (default: 2 for ~/github/*/*)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview sync without saving changes"),
    exclude_incident_noise: bool = typer.Option(
        True,
        "--exclude-incident-noise/--include-incidents",
        help="Filter out transient browser/system crash dumps and incident logs",
    ),
    managed_only: bool = typer.Option(
        False,
        "--managed-only",
        help="Only sync issues with 'planfile' or 'managed' labels",
    ),
    max_projects: int | None = typer.Option(
        None,
        "--max-projects",
        min=1,
        help="Limit number of repositories synchronized in this invocation",
    ),
    timeout: float = typer.Option(
        45.0,
        "--timeout",
        min=1.0,
        help="Per-repository monotonic deadline in seconds for GitHub sync",
    ),
    direction: str = typer.Option(
        "from",
        "--direction",
        help="Sync direction: from (inbound), to (outbound), or both (bidirectional)",
    ),
    isolate_conflicts: bool = typer.Option(
        True,
        "--isolate-conflicts/--no-isolate-conflicts",
        help="Quarantine per-ticket inbound conflicts instead of aborting the repository sync",
    ),
    priority_lane: bool = typer.Option(
        True,
        "--priority-lane/--no-priority-lane",
        help="Sync repositories with active/priority local work before the oldest last-sync rotation",
    ),
    repo_delay: float = typer.Option(
        DEFAULT_REPO_DELAY_SECONDS,
        "--repo-delay",
        min=0.0,
        help="Pacing delay in seconds between repositories during non-dry-run fleet sync",
    ),
    install_timer: bool = typer.Option(
        False,
        "--install-timer",
        help="Install and activate 6-hour systemd user timer for automated fleet sync",
    ),
    uninstall_timer: bool = typer.Option(
        False,
        "--uninstall-timer",
        help="Uninstall and deactivate systemd user timer",
    ),
    status_timer: bool = typer.Option(
        False,
        "--status-timer",
        help="Show status of systemd fleet timer",
    ),
    interval_hours: int = typer.Option(
        DEFAULT_INTERVAL_HOURS,
        "--interval-hours",
        "-i",
        help="Timer interval in hours (default: 6)",
    ),
) -> None:
    """Synchronize GitHub issues into local Planfile backlogs across a fleet of projects."""
    if install_timer:
        ok, msg = install_fleet_systemd_timer(interval_hours=interval_hours, root=Path(root))
        if ok:
            print_success(msg)
        else:
            print_error(msg)
            raise typer.Exit(1)
        return

    if uninstall_timer:
        ok, msg = uninstall_fleet_systemd_timer()
        print_success(msg)
        return

    if status_timer:
        status_output = status_fleet_systemd_timer()
        console.print(status_output)
        return

    root_path = Path(root).expanduser().resolve()
    if not root_path.exists():
        print_error(f"Root path does not exist: {root_path}")
        raise typer.Exit(1)

    if str(direction).strip().lower() not in VALID_FLEET_DIRECTIONS:
        print_error(f"Invalid --direction value: {direction!r} (expected: from, to, both)")
        raise typer.Exit(2)

    stats = sync_fleet(
        root_path,
        max_depth=depth,
        dry_run=dry_run,
        exclude_incident_noise=exclude_incident_noise,
        managed_only=managed_only,
        max_projects=max_projects,
        timeout_seconds=timeout,
        direction=direction,
        isolate_ticket_conflicts=isolate_conflicts,
        priority_lane=priority_lane,
        repo_delay_seconds=repo_delay,
    )

    table = Table(title="Fleet Sync Summary", show_header=True, header_style="bold magenta")
    table.add_column("Project", style="cyan")
    table.add_column("GitHub Target", style="dim")
    table.add_column("Status", justify="center")

    for res in stats["results"]:
        if res["status"] == "ok":
            status_styled = "[green]✓ synced[/green]"
        elif res["status"] == "deferred":
            status_styled = "[yellow]⚠ deferred[/yellow]"
        else:
            status_styled = f"[red]✗ {res.get('error', 'failed')}[/red]"
        table.add_row(res["repo"], res["github"], status_styled)

    console.print(table)
    console.print(f"Discovered: {stats['total_discovered']} | Deferred by project limit: {stats['deferred_by_project_limit']}")
    console.print(
        f"[bold]Total scanned:[/bold] {stats['scanned']} | "
        f"[green bold]Synced:[/green bold] {stats['synced']} | "
        f"[yellow bold]Deferred:[/yellow bold] {stats['deferred']} | "
        f"[red bold]Failed:[/red bold] {stats['failed']}\n"
    )
