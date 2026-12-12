"""Backend utilities for apply commands."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import typer

from planfile.cli.core import console, print_error
from planfile.integrations.generic import GenericBackend
from planfile.integrations.github import GitHubBackend
from planfile.integrations.gitlab import GitLabBackend
from planfile.integrations.jira import JiraBackend
from planfile.loaders.yaml_loader import load_strategy_yaml
from planfile.models import Strategy
from planfile.sync.github_token import resolve_github_token
from planfile.sync.mock import MockBackend

BACKEND_REGISTRY = {
    "github": GitHubBackend,
    "jira": JiraBackend,
    "gitlab": GitLabBackend,
    "generic": GenericBackend,
    "mock": MockBackend
}


def get_backend(backend_type: str, config: dict) -> Any:
    """Get backend instance by type and config."""
    backend_class = BACKEND_REGISTRY.get(backend_type)
    if not backend_class:
        raise ValueError(f"Unknown backend type: {backend_type}")

    if backend_type == "github":
        return backend_class(repo=config["repo"], token=config.get("token"))
    elif backend_type == "jira":
        return backend_class(base_url=config["base_url"], email=config.get("email"), token=config.get("token"), project=config.get("project"))
    elif backend_type == "gitlab":
        return backend_class(url=config.get("url", "https://gitlab.com"), token=config.get("token"), project_id=config.get("project_id"))
    elif backend_type == "generic":
        return backend_class(base_url=config["base_url"], api_key=config.get("api_key"), headers=config.get("headers"))
    elif backend_type == "mock":
        return backend_class()


def load_and_validate_strategy(strategy_path: Path) -> Strategy:
    """Load and validate strategy file."""
    try:
        strategy = load_strategy_yaml(strategy_path)
        console.print(f"[green]✓[/green] Loaded strategy: {strategy.name}")
        return strategy
    except Exception as e:
        print_error(f"Failed to load strategy: {e}")
        raise typer.Exit(1) from e


def load_backend_config(backend: str, config_file: Path | None) -> dict:
    """Load backend configuration from file or environment."""
    backend_config = {}

    if config_file:
        with open(config_file) as f:
            backend_config = json.load(f)
    else:
        if backend == "github":
            backend_config = {
                "repo": os.environ.get("GITHUB_REPO"),
                "token": resolve_github_token(),
            }
        elif backend == "jira":
            backend_config = {
                "base_url": os.environ.get("JIRA_URL"),
                "email": os.environ.get("JIRA_EMAIL"),
                "token": os.environ.get("JIRA_TOKEN"),
                "project": os.environ.get("JIRA_PROJECT")
            }
        elif backend == "gitlab":
            backend_config = {
                "url": os.environ.get("GITLAB_URL", "https://gitlab.com"),
                "token": os.environ.get("GITLAB_TOKEN"),
                "project_id": os.environ.get("GITLAB_PROJECT_ID")
            }
        elif backend == "generic":
            backend_config = {
                "base_url": os.environ.get("GENERIC_BASE_URL", ""),
                "api_key": os.environ.get("GENERIC_API_KEY"),
            }

    return backend_config


def parse_sprint_filter(sprint_filter: str | None) -> list[int] | None:
    """Parse sprint filter from string."""
    if not sprint_filter:
        return None

    try:
        return [int(s.strip()) for s in sprint_filter.split(",")]
    except ValueError:
        print_error("Invalid sprint filter format. Use comma-separated integers.")
        raise typer.Exit(1) from None


def select_backend(backend: str, backend_config: dict) -> dict:
    """Select and initialize backend."""
    try:
        backend_instance = get_backend(backend, backend_config)
        return {"default": backend_instance}
    except Exception as e:
        print_error(f"Failed to initialize backend: {e}")
        raise typer.Exit(1) from e
