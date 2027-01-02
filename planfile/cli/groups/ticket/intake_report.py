"""CLI for the report of ready tickets that the admission gate refuses."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import typer

from planfile.cli.core import console


def _tickets(project: str, sprint: str, from_json: Path | None) -> list[Any]:
    if from_json is None:
        from planfile import Planfile

        return list(Planfile(project).list_tickets(sprint=sprint))
    data = json.loads(from_json.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("tickets", data.get("items"))
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise ValueError("Expected a JSON list of tickets, or an object with the key tickets or items")
    return data


def ticket_intake_report(
    project: str = typer.Option(".", "--project", "-p", help="Project directory"),
    sprint: str = typer.Option("current", "--sprint", "-s", help="Sprint ID, or 'all'"),
    queue: str | None = typer.Option(None, "--queue", "-q", help="Only this execution queue"),
    from_json: Path | None = typer.Option(
        None, "--from-json", help="Read full tickets from a file, for example from GET /tickets"
    ),
    drafts: Path | None = typer.Option(
        None, "--drafts", help="Write one intake draft per ticket to this directory; consent stays missing"
    ),
    as_json: bool = typer.Option(False, "--json", help="Print the whole report as JSON"),
    fmt: str | None = typer.Option(None, "--format", help="Output format: text or json."),
) -> None:
    """List ready tickets that the admission gate refuses. Changes no ticket and gives no consent."""
    from planfile.core.intake_report import intake_report, write_drafts

    if fmt not in (None, "text", "json"):
        raise typer.BadParameter("Choose text or json.", param_hint="--format")
    if as_json and fmt == "text":
        raise typer.BadParameter("Cannot combine text with --json.", param_hint="--format")

    try:
        report = intake_report(_tickets(project, sprint, from_json), queue=queue)
        written = write_drafts(report, drafts) if drafts is not None else []
    except (OSError, ValueError) as exc:
        console.print(f"[red]✗[/red] {exc}", highlight=False)
        raise typer.Exit(1) from exc
    if as_json or fmt == "json":
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        return
    typer.echo(f"Ready: {report['ready']}, refused by the gate: {report['refused']}")
    for group, count in report["groups"].items():
        typer.echo(f"  {group}: {count}")
    for row in report["tickets"]:
        typer.echo(f"{row['ticket_id']}  {row['group']}  missing: {', '.join(row['missing_fields']) or '-'}")
    if drafts is not None:
        typer.echo(f"Drafts written: {len(written)} in {drafts}. Each one still needs the owner's consent.")
