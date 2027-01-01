"""CLI for the optional ticket due time relative to a confirmed event."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import Any

import typer

from planfile.cli.core import console

due_app = typer.Typer(help="Due time relative to a confirmed event (pilot; needs uritime-urt)", no_args_is_help=True)

_TICKET = typer.Argument(..., help="Ticket ID (e.g. PLF-001)")
_JSON = typer.Option(False, "--json", help="Print the result as JSON")
_ACTOR = typer.Option("human:cli", "--actor", help="Who records the change")


def _run(action: Callable[[Any], dict[str, Any]], as_json: bool) -> None:
    from planfile import Planfile
    from planfile.relative_due import RelativeDueError

    try:
        report = action(Planfile.auto_discover())
    except RelativeDueError as exc:
        console.print(f"[red]✗[/red] {exc}", markup=True, highlight=False)
        raise typer.Exit(1) from exc
    if as_json:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        return
    lines = {
        "none": "no relative due time",
        "waiting": "no date yet; waiting for {after}",
        "scheduled": "due at {due_at}",
        "due": "due since {due_at}",
    }
    typer.echo(f"{report['ticket_id']}: " + lines[report["state"]].format(**report))


@due_app.command("set")
def due_set(
    ticket_id: str = _TICKET,
    after: str = typer.Option(..., "--after", help="Absolute URI of the event, e.g. a pull request URL with #merged"),
    offset: str = typer.Option(..., "--offset", help="Time after the event, e.g. PT48H"),
    actor: str = _ACTOR,
    as_json: bool = _JSON,
) -> None:
    """Make the due time depend on an event; there is no date until the event is confirmed."""
    from planfile.relative_due import set_rule

    _run(lambda pf: set_rule(pf, ticket_id, after=after, offset=offset, actor=actor), as_json)


@due_app.command("confirm")
def due_confirm(
    ticket_id: str = _TICKET,
    at: str = typer.Option(..., "--at", help="When the event happened, e.g. 2027-01-01T15:00:00Z"),
    reference: str = typer.Option(..., "--ref", help="Where the evidence of the event is"),
    actor: str = _ACTOR,
    as_json: bool = _JSON,
) -> None:
    """Confirm the awaited event. Its time cannot be changed afterwards."""
    from planfile.relative_due import confirm_event

    _run(lambda pf: confirm_event(pf, ticket_id, at=at, reference=reference, actor=actor), as_json)


@due_app.command("show")
def due_show(ticket_id: str = _TICKET, as_json: bool = _JSON) -> None:
    """Show the due time without changing the ticket."""
    from planfile.relative_due import evaluate

    _run(lambda pf: evaluate(pf, ticket_id), as_json)
