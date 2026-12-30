"""Sync command group for planfile CLI."""

import typer

from planfile.cli.groups.sync.fleet_audit import fleet_audit_cmd

from planfile.cli.groups.sync.commands import (
    all_cmd,
    fleet_cmd,
    github_cmd,
    gitlab_cmd,
    jira_cmd,
    markdown_cmd,
    onedev_cmd,
    publish_cmd,
    retry_cmd,
    watch_cmd,
)


def register_sync_commands(app: typer.Typer) -> None:
    """Register all sync commands with the main CLI app."""
    sync_app = typer.Typer(help="Sync tickets with external systems")

    sync_app.command("github")(github_cmd)
    sync_app.command("onedev")(onedev_cmd)
    sync_app.command("publish")(publish_cmd)
    sync_app.command("gitlab")(gitlab_cmd)
    sync_app.command("jira")(jira_cmd)
    sync_app.command("markdown")(markdown_cmd)
    sync_app.command("all")(all_cmd)
    sync_app.command("watch")(watch_cmd)
    sync_app.command("retry")(retry_cmd)
    sync_app.command("fleet")(fleet_cmd)
    sync_app.command("fleet-audit")(fleet_audit_cmd)

    app.add_typer(sync_app, name="sync")
