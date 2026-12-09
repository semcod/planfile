"""Delivery-plan command group for planfile CLI."""

import typer

from planfile.cli.core import register_typer_group
from planfile.cli.groups.delivery.commands import create_delivery_app


def register_delivery_commands(app: typer.Typer) -> None:
    """Register delivery-plan commands on the typer app."""
    register_typer_group(app, "delivery", create_delivery_app)
