"""Default integrations for new tickets.

A ticket is published only to the integrations named in its ``integration`` field
(``planfile.cli.groups.sync.core._ticket_matches_integration``). Two gaps left new
tickets local even in projects whose issues live on GitHub:

* the SDK (``Planfile.create_ticket``, used by tools such as scanners) never set the
  field, so the hourly ``sync fleet --direction both`` skipped those tickets forever;
* ``planfile ticket create`` in a GitHub-bound checkout without an integration only
  warned, so every ticket there stayed local until someone configured GitHub by hand.

``default_ticket_integrations`` gives the SDK the same default as the CLI.
``configure_github_integration`` backs the ``configure`` local-only policy of
``ticket create``: it enables GitHub for the checkout's ``origin``. It runs only when
someone creates a ticket in that checkout, never from fleet discovery, so
repositories nobody files tickets in are not pulled into two-way sync.
"""

from __future__ import annotations

from pathlib import Path


def has_integration_files(project_dir: str | Path) -> bool:
    """True when the project has any ``*.planfile.yaml`` integration file.

    Cheap pre-check: without such a file there is no remote integration, and the
    SDK's ticket path must not import the configuration loader at all
    (tests/test_public_api_startup.py).
    """
    root = Path(project_dir)
    return any(
        next(base.glob(pattern), None) is not None
        for base in (root, root / ".planfile")
        for pattern in ("*.planfile.yaml", "*.planfile.yml")
    )


def default_ticket_integrations(project_dir: str | Path) -> list[str]:
    """Integrations a new ticket targets when the caller names none.

    The same rule as ``planfile ticket create``: every configured integration that
    validates, but only when at least one remote (non-markdown) integration does.
    """
    if not has_integration_files(project_dir):
        return []
    from planfile.integrations.config import IntegrationConfig

    config = IntegrationConfig(str(project_dir))
    config.load_configs()
    configured = list((config.config.get("integrations") or {}).keys())
    valid = [name for name in configured if config.validate_integration(name)]
    if not any(name != "markdown" for name in valid):
        return []
    return valid


def configure_github_integration(project_dir: str | Path, repository: str) -> bool:
    """Set ``integrations.github.repo`` when the project has no integration at all.

    Written through the validated configuration contract (the same path as
    ``planfile config set``). Returns False, changing nothing, when any integration
    is already configured: an existing choice, such as a fork or another tracker,
    is never replaced.
    """
    from planfile.integrations.config import IntegrationConfig

    config = IntegrationConfig(str(project_dir))
    config.load_configs()
    if config.has_configured_integrations():
        return False
    from planfile import Planfile

    Planfile(str(project_dir)).configuration.set_many(
        {"integrations.github.repo": repository},
        actor="planfile.ticket-create",
        reason="first ticket in a checkout whose origin is on GitHub",
    )
    return True
