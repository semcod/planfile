"""CLI commands for ``in_progress`` reconciliation and canonical executable queue reporting."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import typer
import yaml
from rich.table import Table

from planfile.cli.core import console


def _emit_structured(payload: dict[str, Any], fmt: str) -> bool:
    normalized = fmt.strip().lower()
    if normalized == "json":
        sys.stdout.write(json.dumps(payload, indent=2, sort_keys=False) + "\n")
        return True
    if normalized == "yaml":
        sys.stdout.write(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True))
        return True
    return False


def _render_reconcile_table(report: dict[str, Any]) -> None:
    counts = report["counts"]
    mode_label = "APPLIED" if report["mode"] == "apply" else "DRY-RUN"
    console.print(
        f"[bold]in_progress reconciliation ({mode_label})[/bold] — "
        f"scanned={counts['scanned_in_progress']} "
        f"merged->done={counts['merged_to_done']} "
        f"abandoned->open={counts['abandoned_to_open']} "
        f"active={counts['active_retained']} "
        f"unobserved={counts['unobserved_preserved']}"
        + (f" open->done={counts['open_declared_done']}" if "open_declared_done" in counts else "")
    )
    decisions = report.get("decisions") or []
    if not decisions:
        console.print("[dim]No matching tickets found in scope.[/dim]")
        return

    table = Table(show_header=True)
    table.add_column("Ticket", style="cyan", no_wrap=True)
    table.add_column("Sprint")
    table.add_column("Class")
    table.add_column("Transition", no_wrap=True)
    table.add_column("Applied")
    table.add_column("Reason / Evidence")

    for item in decisions:
        evidence = str(item.get("reason") or "")
        if item.get("terminalSha"):
            evidence = f"{evidence} ({str(item['terminalSha'])[:12]})"
        elif item.get("leaseId"):
            evidence = f"{evidence}"
        table.add_row(
            str(item.get("id") or ""),
            str(item.get("sprint") or ""),
            str(item.get("classification") or ""),
            f"{item.get('previous_status')} -> {item.get('proposed_status')}",
            "yes" if item.get("applied") else "no",
            evidence,
        )
    console.print(table)


def _render_executable_queue_table(report: dict[str, Any]) -> None:
    counts = report["counts"]
    console.print(
        f"[bold]Executable Pending Queue ({report['schema']})[/bold] — "
        f"executable={counts['executable']} "
        f"open={counts['open']} "
        f"in_progress={counts['in_progress']} "
        f"excluded={counts['excluded']} "
        f"scanned={counts['total_scanned']}"
    )
    candidates = report.get("candidates") or []
    if not candidates:
        console.print("[dim]No executable candidates in scope.[/dim]")
        return

    table = Table(show_header=True)
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Priority", no_wrap=True)
    table.add_column("Sprint", no_wrap=True)
    table.add_column("Repository")
    table.add_column("Name")

    for cand in candidates:
        table.add_row(
            str(cand.get("id") or ""),
            str(cand.get("priority") or "normal"),
            str(cand.get("sprint") or "current"),
            str(cand.get("repository") or cand.get("repo_path") or ""),
            str(cand.get("name") or ""),
        )
    console.print(table)


def ticket_reconcile(
    project: str = typer.Option(".", "--project", "-p", help="Project directory"),
    sprint: str = typer.Option(
        "active",
        "--sprint",
        "-s",
        help="Sprint scope ('active', 'current', 'backlog', 'all', or sprint ID)",
    ),
    workspace_root: str | None = typer.Option(
        None,
        "--workspace-root",
        "-w",
        help="Workspace directory for resolving external target repositories",
    ),
    fleet: bool = typer.Option(
        False,
        "--fleet",
        help="Reconcile all .planfile repositories discovered under workspace root",
    ),
    apply: bool = typer.Option(
        False,
        "--apply",
        help="Atomically apply status transitions (default is dry-run report)",
    ),
    include_open: bool = typer.Option(
        False,
        "--include-open",
        help="Also close open tickets named by a '- **Completes**: ID' line in a landed ticket README",
    ),
    closed_issues_file: str | None = typer.Option(
        None,
        "--closed-issues-file",
        help="JSON file of closed GitHub issue observations to verify against merge evidence",
    ),
    actor: str = typer.Option(
        "planfile.reconcile",
        "--actor",
        help="Audit actor recorded when --apply mutates tickets",
    ),
    fmt: str = typer.Option(
        "table",
        "--format",
        "-f",
        help="Output format: table, json, or yaml",
    ),
) -> None:
    """Reconcile in_progress tickets with live leases, worktrees, and merge receipts."""
    if include_open and fleet:
        console.print("[red]--include-open reads one project; do not combine it with --fleet[/red]")
        raise typer.Exit(2)
    if closed_issues_file is not None and fleet:
        console.print("[red]--closed-issues-file reads one project; do not combine it with --fleet[/red]")
        raise typer.Exit(2)
    if fmt.strip().lower() not in {"table", "json", "yaml"}:
        console.print(f"[red]Unsupported format: {fmt} (choose table, json, or yaml)[/red]")
        raise typer.Exit(2)

    from planfile.reconcile import reconcile_fleet_in_progress, reconcile_in_progress

    if fleet:
        root_dir = workspace_root or project
        report = reconcile_fleet_in_progress(
            root_dir,
            apply=apply,
            sprint=sprint,
            actor=actor,
        )
    else:
        report = reconcile_in_progress(
            project,
            apply=apply,
            sprint=sprint,
            workspace_root=workspace_root,
            actor=actor,
        )
        if include_open:
            from planfile import Planfile
            from planfile.reconcile_open import reconcile_declared_open

            declared = reconcile_declared_open(Planfile(project), apply=apply, sprint=sprint, actor=actor)
            report["decisions"].extend(declared)
            report["counts"]["open_declared_done"] = len(declared)
            report["counts"]["applied"] += sum(item["applied"] for item in declared)
            report["counts"]["cas_conflicts"] += sum(item["outcome"] == "cas_conflict" for item in declared)
        if closed_issues_file is not None:
            from planfile.reconcile_github_closures import reconcile_github_issue_closures

            try:
                raw_payload = json.loads(Path(closed_issues_file).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                console.print(f"[red]Failed to read closed issues file '{closed_issues_file}': {exc}[/red]")
                raise typer.Exit(2) from exc
            issues = raw_payload.get("issues") if isinstance(raw_payload, dict) else raw_payload
            if not isinstance(issues, list):
                console.print("[red]Closed issues file must be a JSON list or an object with an 'issues' list[/red]")
                raise typer.Exit(2)
            gh_report = reconcile_github_issue_closures(
                project,
                issues,
                apply=apply,
                sprint=sprint,
                workspace_root=workspace_root,
                actor=actor,
            )
            gh_counts = gh_report["counts"]
            report["decisions"].extend(gh_report["decisions"])
            report["counts"]["github_closures_verified_done"] = gh_counts["verified_to_done"]
            report["counts"]["github_closures_unverified"] = gh_counts["unverified_preserved"]
            report["counts"]["github_closures_store_collisions"] = gh_counts["store_collisions_preserved"]
            report["counts"]["applied"] += gh_counts["applied"]
            report["counts"]["cas_conflicts"] += gh_counts["cas_conflicts"]

    if not _emit_structured(report, fmt):
        _render_reconcile_table(report)


def ticket_executable_queue(
    project: str = typer.Option(".", "--project", "-p", help="Project directory"),
    sprint: str = typer.Option(
        "active",
        "--sprint",
        "-s",
        help="Sprint scope ('active', 'current', 'backlog', 'all', or sprint ID)",
    ),
    workspace_root: str | None = typer.Option(
        None,
        "--workspace-root",
        "-w",
        help="Workspace directory for resolving external target repositories",
    ),
    fleet: bool = typer.Option(
        False,
        "--fleet",
        help="Aggregate canonical executable queue across all fleet repositories",
    ),
    queue: str | None = typer.Option(
        None,
        "--queue",
        "-q",
        help="Filter candidates by execution queue name",
    ),
    fmt: str = typer.Option(
        "table",
        "--format",
        "-f",
        help="Output format: table, json, or yaml",
    ),
) -> None:
    """Evaluate and report the canonical planfile.executable-queue/v1 pending queue."""
    if fmt.strip().lower() not in {"table", "json", "yaml"}:
        console.print(f"[red]Unsupported format: {fmt} (choose table, json, or yaml)[/red]")
        raise typer.Exit(2)

    from planfile.executable_queue import executable_queue, fleet_executable_queue

    if fleet:
        root_dir = workspace_root or project
        report = fleet_executable_queue(
            root_dir,
            sprint=sprint,
            queue=queue,
        )
    else:
        report = executable_queue(
            project,
            sprint=sprint,
            workspace_root=workspace_root,
            queue=queue,
        )

    if not _emit_structured(report, fmt):
        _render_executable_queue_table(report)


def _render_cross_store_table(report: dict[str, Any]) -> None:
    summary = report["summary"]
    console.print(
        f"[bold]Cross-Store Readiness ({report['schema']})[/bold] — "
        f"has_cycles={report['has_cycles']} "
        f"nodes={summary['total_nodes']} "
        f"edges={summary['total_edges']} "
        f"satisfied={summary['satisfied_edges']} "
        f"unsatisfied={summary['unsatisfied_edges']} "
        f"ready_open={summary['ready_open_nodes']} "
        f"held_open={summary['held_open_nodes']}"
    )
    if summary.get("unavailable_stores"):
        console.print(f"Unavailable stores: {', '.join(summary['unavailable_stores'])}")
    if report.get("ready_nodes"):
        console.print(f"Ready open nodes: {', '.join(report['ready_nodes'])}")
    if report.get("held_nodes"):
        console.print(f"Held open nodes: {', '.join(report['held_nodes'])}")


def ticket_cross_store_readiness(
    edges_file: str = typer.Option(
        ...,
        "--edges-file",
        "-e",
        help="JSON file containing an edge list or an object with an 'edges' key",
    ),
    workspace_root: str = typer.Option(
        ".",
        "--workspace-root",
        "-w",
        help="Workspace directory for resolving qualified repository and workspace stores",
    ),
    fmt: str = typer.Option(
        "table",
        "--format",
        "-f",
        help="Output format: table, json, or yaml",
    ),
    fail_on_cycle: bool = typer.Option(
        False,
        "--fail-on-cycle",
        help="Exit with code 1 when cross-store dependency cycles are detected",
    ),
) -> None:
    """Evaluate a qualified cross-store Planfile dependency graph without executing tasks."""
    if fmt.strip().lower() not in {"table", "json", "yaml"}:
        console.print(f"[red]Unsupported format: {fmt} (choose table, json, or yaml)[/red]")
        raise typer.Exit(2)

    edges_path = Path(edges_file)
    try:
        payload = json.loads(edges_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        console.print(f"[red]Failed to read edges file '{edges_file}': {exc}[/red]")
        raise typer.Exit(2) from exc

    if isinstance(payload, dict):
        edges = payload.get("edges")
    else:
        edges = payload
    if not isinstance(edges, list):
        console.print("[red]Edges file must contain a JSON list or an object with an 'edges' list[/red]")
        raise typer.Exit(2)

    normalized_edges = [
        tuple(item) if isinstance(item, list) and len(item) == 2 else item
        for item in edges
    ]

    from planfile.cross_store_deps import evaluate_cross_store_graph

    try:
        report = evaluate_cross_store_graph(normalized_edges, workspace_root=workspace_root)
    except ValueError as exc:
        console.print(f"[red]Invalid cross-store dependency graph: {exc}[/red]")
        raise typer.Exit(2) from exc

    if not _emit_structured(report, fmt):
        _render_cross_store_table(report)

    if fail_on_cycle and report.get("has_cycles"):
        raise typer.Exit(1)


def _render_projection_table(report: dict[str, Any]) -> None:
    summary = report["summary"]
    console.print(
        f"[bold]{report['schema']}[/bold] — ok={report['ok']} "
        f"total={summary['total_tickets']} ready={summary['ready_count']} "
        f"held={summary['held_count']} satisfied={summary['satisfied_count']}"
    )
    table = Table(show_header=True)
    table.add_column("Source Ref", style="cyan", no_wrap=True)
    table.add_column("Target ID", no_wrap=True)
    table.add_column("Stage")
    table.add_column("Detail")
    for item in report.get("items") or []:
        detail = item.get("action") or (
            ", ".join(item.get("missing_qualification") or item.get("missing_dependencies") or ["ok"])
        )
        table.add_row(
            str(item.get("ref") or ""),
            str(item.get("target_ticket_id") or "-"),
            str(item.get("stage_state") or "-"),
            str(detail),
        )
    console.print(table)


def ticket_cross_store_project(
    spec_file: str = typer.Option(
        ...,
        "--spec-file",
        "-s",
        help="JSON file containing qualified cross-store projection specs",
    ),
    workspace_root: str = typer.Option(
        ".",
        "--workspace-root",
        "-w",
        help="Workspace directory for resolving qualified repository and workspace stores",
    ),
    target_project: str | None = typer.Option(
        None,
        "--target-project",
        "-t",
        help="Local target Planfile repository directory",
    ),
    target_api_url: str | None = typer.Option(
        None,
        "--target-api-url",
        "-u",
        help="Target Planfile HTTP API base URL (e.g. http://127.0.0.1:18769)",
    ),
    group_label: str | None = typer.Option(
        None,
        "--group-label",
        "-g",
        help="Group label added to projected target tickets",
    ),
    apply: bool = typer.Option(
        False,
        "--apply",
        help="Apply idempotent projections to target store (default: dry-run)",
    ),
    inspect_only: bool = typer.Option(
        False,
        "--inspect-only",
        help="Run read-only queue readback and missing qualification diagnostics",
    ),
    fmt: str = typer.Option(
        "table",
        "--format",
        "-f",
        help="Output format: table, json, or yaml",
    ),
    fail_on_mismatch: bool = typer.Option(
        False,
        "--fail-on-mismatch",
        help="Exit with code 1 when any binding, criteria, status, or dependency mismatch exists",
    ),
) -> None:
    """Project qualified source tickets into a central queue or inspect queue alignment."""
    if fmt.strip().lower() not in {"table", "json", "yaml"}:
        console.print(f"[red]Unsupported format: {fmt} (choose table, json, or yaml)[/red]")
        raise typer.Exit(2)
    if inspect_only and apply:
        console.print("[red]--inspect-only cannot be combined with --apply[/red]")
        raise typer.Exit(2)

    try:
        payload = json.loads(Path(spec_file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        console.print(f"[red]Failed to read spec file '{spec_file}': {exc}[/red]")
        raise typer.Exit(2) from exc

    from planfile.cross_store_projection import (
        inspect_cross_store_queue,
        sync_cross_store_projections,
    )

    try:
        if inspect_only:
            report = inspect_cross_store_queue(
                payload,
                target_planfile=target_project,
                target_api_url=target_api_url,
                workspace_root=workspace_root,
            )
        else:
            report = sync_cross_store_projections(
                payload,
                target_planfile=target_project,
                target_api_url=target_api_url,
                workspace_root=workspace_root,
                group_label=group_label,
                apply=apply,
            )
    except (ValueError, RuntimeError) as exc:
        console.print(f"[red]Cross-store projection error: {exc}[/red]")
        raise typer.Exit(2) from exc

    if not _emit_structured(report, fmt):
        _render_projection_table(report)

    if fail_on_mismatch and not report.get("ok"):
        raise typer.Exit(1)
