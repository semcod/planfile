"""planfile dsl — interactive DSL shell and single-command execution."""

from __future__ import annotations

import json
import sys

import typer
import yaml

from planfile.cli.core import console


def dsl_run(
    command: str | None = typer.Argument(None, help="DSL command to execute. Omit for interactive shell."),
    project: str = typer.Option(".", "--project", "-p", help="Project root directory"),
    fmt: str = typer.Option("text", "--format", "-f", help="Output format: text | json | yaml"),
    fail_on_error: bool = typer.Option(False, "--fail-on-error", help="Exit with code 1 if command fails"),
) -> None:
    """Execute a DSL / natural language command or start an interactive shell.

    Examples:
      planfile dsl "list tickets sprint=current"
      planfile dsl "create ticket 'Fix login bug' priority=high"
      planfile dsl "done ticket PLF-001"
      planfile dsl "validate"
      planfile dsl          # interactive shell
    """
    from planfile.dsl import DSLExecutor
    executor = DSLExecutor(project_path=project)

    if command:
        _run_single(executor, command, fmt, fail_on_error)
    else:
        _interactive_shell(executor, fmt)


def _run_single(executor, command: str, fmt: str, fail_on_error: bool) -> None:
    result = executor.run(command)

    if fmt == "json":
        print(json.dumps(result.to_dict(), indent=2, default=str))
    elif fmt == "yaml":
        console.print(yaml.dump(result.to_dict(), default_flow_style=False, sort_keys=False, allow_unicode=True))
    else:
        if result.ok:
            if result.message:
                console.print(f"[green]✓[/green] {result.message}")
            if result.data is not None:
                _pretty_data(result.data)
        else:
            console.print(f"[red]✗[/red] {result.error}")

    if fail_on_error and not result.ok:
        raise typer.Exit(1)


def _pretty_data(data) -> None:
    """Print structured data in a human-readable way."""
    if isinstance(data, list):
        if not data:
            console.print("[dim]  (empty)[/dim]")
            return
        if isinstance(data[0], dict):
            from rich.table import Table
            keys = list(data[0].keys())
            table = Table()
            for k in keys:
                table.add_column(k, style="cyan" if k in ("id", "ticket_id") else None)
            for row in data:
                table.add_row(*[str(row.get(k, "")) for k in keys])
            console.print(table)
        else:
            for item in data:
                console.print(f"  • {item}")
    elif isinstance(data, dict):
        for k, v in data.items():
            console.print(f"  [bold]{k}[/bold]: {v}")
    elif isinstance(data, str) and len(data) > 80:
        console.print(data)
    else:
        console.print(str(data))


def _interactive_shell(executor, fmt: str) -> None:
    """Run an interactive DSL REPL."""
    console.print("[bold cyan]planfile DSL shell[/bold cyan]  [dim](type 'help' for commands, 'exit' to quit)[/dim]")

    try:
        import readline  # noqa: F401 — enables history on Linux/macOS
    except ImportError:
        pass

    while True:
        try:
            line = input("[dim]planfile>[/dim] " if sys.stdin.isatty() else "")
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Bye.[/dim]")
            break

        line = line.strip()
        if not line:
            continue
        if line.lower() in ("exit", "quit", "q", ":q"):
            console.print("[dim]Bye.[/dim]")
            break

        _run_single(executor, line, fmt, fail_on_error=False)


def shell_cmd(
    command: str | None = typer.Argument(None, help="Optional DSL command to execute. Omit for interactive shell."),
    project: str = typer.Option(".", "--project", "-p", help="Project root directory"),
    fmt: str = typer.Option("text", "--format", "-f", help="Output format: text | json | yaml"),
    fail_on_error: bool = typer.Option(False, "--fail-on-error", help="Exit with code 1 if command fails"),
) -> None:
    """Start an interactive planfile DSL shell (REPL) or run a single DSL command."""
    dsl_run(command=command, project=project, fmt=fmt, fail_on_error=fail_on_error)


def ask_run(
    query: str = typer.Argument(..., help="Natural language query in Polish or English, e.g. 'pokaż otwarte zadania' or 'show open tickets'"),
    project: str = typer.Option(".", "--project", "-p", help="Project root directory"),
    fmt: str = typer.Option("text", "--format", "-f", help="Output format: text | json | yaml"),
    no_fallback: bool = typer.Option(False, "--no-fallback", help="Disable LLM translation fallback"),
    fail_on_error: bool = typer.Option(False, "--fail-on-error", help="Exit with code 1 if command fails"),
    preview_only: bool = typer.Option(
        False, "--preview", help="Preview a ticket list or lookup with optional ApiFit. Never execute it."
    ),
) -> None:
    """Execute a natural language request or preview a read-only ticket command."""
    if preview_only:
        from planfile.cli.groups.dsl.preview import preview

        try:
            data = preview(query, project)
        except ValueError as exc:
            typer.echo(f"planfile ask: {exc}", err=True)
            raise typer.Exit(2) from exc
        if fmt == "json":
            typer.echo(json.dumps(data, ensure_ascii=False))
        elif fmt == "yaml":
            typer.echo(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), nl=False)
        elif fmt == "text":
            typer.echo(f"Preview only (cwd={project!r})")
            typer.echo(" ".join(data["argv"]))
        else:
            raise typer.BadParameter("Choose text, json or yaml", param_hint="--format")
        return

    from planfile.dsl import DSLExecutor
    executor = DSLExecutor(project_path=project)
    result = executor.run(query, allow_llm_fallback=not no_fallback)

    if fmt == "json":
        print(json.dumps(result.to_dict(), indent=2, default=str))
    elif fmt == "yaml":
        console.print(yaml.dump(result.to_dict(), default_flow_style=False, sort_keys=False, allow_unicode=True))
    else:
        if result.ok:
            if result.message:
                console.print(f"[green]✓[/green] {result.message}")
            if result.data is not None:
                _pretty_data(result.data)
        else:
            console.print(f"[red]✗[/red] {result.error}")

    if fail_on_error and not result.ok:
        raise typer.Exit(1)


def mcp_run(
    project_root: str = typer.Option(".", "--project-root", "-p", help="Project root directory for MCP operations"),
    allow_mutation: bool = typer.Option(False, "--allow-mutation", help="Allow mutating tool operations"),
) -> None:
    """Run the Model Context Protocol (MCP) server over stdio for AI agents."""
    import os

    from planfile.mcp.server import main as run_mcp

    os.environ["PLANFILE_MCP_PROJECT_ROOT"] = project_root
    if allow_mutation:
        os.environ["PLANFILE_MCP_ALLOW_MUTATION"] = "1"
    run_mcp()


def register_dsl_commands(app: typer.Typer) -> None:
    """Register DSL commands on the main app."""
    dsl_app = typer.Typer(
        help="Execute DSL / natural language commands against planfile.",
        context_settings={"help_option_names": ["-h", "--help"]},
        invoke_without_command=True,
    )
    dsl_app.command("run", help="Run a DSL command or start interactive shell.")(dsl_run)

    @dsl_app.command("help")
    def dsl_help_cmd() -> None:
        """Show DSL command reference."""
        from planfile.dsl import DSLCommand, DSLExecutor
        executor = DSLExecutor()
        result = executor.execute(DSLCommand(verb="help"))
        console.print(result.message or "")

    @dsl_app.callback(invoke_without_command=True)
    def dsl_callback(
        ctx: typer.Context,
        command: str | None = typer.Argument(None, help="DSL command to execute. Omit for interactive shell."),
        project: str = typer.Option(".", "--project", "-p", help="Project root directory"),
        fmt: str = typer.Option("text", "--format", "-f", help="Output format: text | json | yaml"),
        fail_on_error: bool = typer.Option(False, "--fail-on-error", help="Exit with code 1 if command fails"),
    ) -> None:
        """Execute DSL / natural language commands or start interactive shell."""
        if ctx.invoked_subcommand is None:
            dsl_run(command=command, project=project, fmt=fmt, fail_on_error=fail_on_error)
            raise typer.Exit()

    app.add_typer(dsl_app, name="dsl", help="DSL / natural language commands")

    # Top-level shell aliases
    app.command("shell", help="Start an interactive planfile DSL shell (REPL).")(shell_cmd)
    app.command("sh", help="Alias for 'planfile shell' (interactive DSL shell).")(shell_cmd)

    # Top-level NL and MCP commands
    app.command("ask", help="Execute natural language query in Polish or English (NL-DSL-LLM)")(ask_run)
    app.command("mcp", help="Run Model Context Protocol (MCP) stdio server for AI agents")(mcp_run)
