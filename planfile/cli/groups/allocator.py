"""Workspace ticket-ID allocator commands: status, seed and cross-repository collision check."""
from __future__ import annotations

import json
from pathlib import Path

import typer

from planfile.core.workspace_allocator import (
    WorkspaceAllocator,
    WorkspaceAllocatorError,
    find_collisions,
    resolve_path,
)


def _allocator(project: Path, allocator: str | None) -> tuple[WorkspaceAllocator, str]:
    from planfile.core.store import Store

    store = Store(project)
    config = store._read_config()
    value = allocator or config.get("workspace_allocator")
    if not value:
        raise typer.BadParameter("no workspace_allocator configured; pass --allocator", param_hint="--allocator")
    return WorkspaceAllocator(resolve_path(value, store.project_dir)), config.get("prefix", "PLF")


def _emit(payload: dict) -> None:
    typer.echo(json.dumps(payload, indent=2, sort_keys=True))


def create_allocator_app() -> typer.Typer:
    app = typer.Typer(help="Workspace-wide ticket ID allocator")

    @app.command("status")
    def status(
        project: Path = typer.Option(Path("."), "--project", help="Project whose configuration is read"),
        allocator: str | None = typer.Option(None, "--allocator", help="Shared allocator file"),
    ) -> None:
        """Show the shared high-water for this project's prefix."""
        try:
            shared, prefix = _allocator(project, allocator)
            _emit({"allocator": str(shared.path), "prefix": prefix, "highwater": shared.highwater(prefix)})
        except WorkspaceAllocatorError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(2) from None

    @app.command("seed")
    def seed(
        projects: list[Path] = typer.Option(..., "--project", help="Participating project (repeatable)"),
        allocator: str | None = typer.Option(None, "--allocator", help="Shared allocator file"),
    ) -> None:
        """Raise the shared high-water above every ID already known to the given projects."""
        from planfile.core.store import Store

        try:
            shared, prefix = _allocator(projects[0], allocator)
            known = {}
            for project in projects:
                store = Store(project)
                if store._read_config().get("prefix", "PLF") != prefix:
                    raise typer.BadParameter(f"{project} uses another prefix", param_hint="--project")
                known[str(store.project_dir)] = store._known_ticket_highwater(prefix)
            highwater = shared.seed(prefix, max(known.values()), project="seed")
            _emit({"allocator": str(shared.path), "prefix": prefix, "highwater": highwater, "projects": known})
        except WorkspaceAllocatorError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(2) from None

    @app.command("check")
    def check(
        projects: list[Path] = typer.Option(..., "--project", help="Project to compare (repeatable)"),
        prefix: str | None = typer.Option(None, "--prefix", help="Only report IDs with this prefix"),
    ) -> None:
        """Read-only: exit 1 when the same ticket ID exists in more than one project."""
        collisions = find_collisions(projects, prefix=prefix)
        _emit({"projects": [str(p) for p in projects], "collisions": collisions, "count": len(collisions)})
        if collisions:
            raise typer.Exit(1)

    return app


def register_allocator_commands(app: typer.Typer) -> None:
    app.add_typer(create_allocator_app(), name="allocator")
