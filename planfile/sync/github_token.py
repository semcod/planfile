"""Shared GitHub token resolution for sync backends and CLI commands."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from typing import Literal, overload

MISSING_GITHUB_AUTH_MESSAGE = (
    "GitHub token not found. Configure a token via integration config (token=), "
    "set GITHUB_TOKEN or GH_TOKEN in the environment, or authenticate the GitHub CLI "
    "with `gh auth login`."
)

_GH_CLI_TIMEOUT_SECONDS = 5
_UNSET = object()
_gh_cli_token_cache: str | None | object = _UNSET


def _normalize_token(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or "${" in cleaned:
        return None
    return cleaned


def clear_github_token_cache() -> None:
    """Reset the in-process `gh auth token` cache (primarily for tests)."""
    global _gh_cli_token_cache
    _gh_cli_token_cache = _UNSET


def _resolve_from_gh_cli() -> str | None:
    global _gh_cli_token_cache
    if _gh_cli_token_cache is not _UNSET:
        return _gh_cli_token_cache if isinstance(_gh_cli_token_cache, str) else None

    resolved: str | None = None
    try:
        completed = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            timeout=_GH_CLI_TIMEOUT_SECONDS,
            check=False,
        )
        if completed.returncode == 0:
            resolved = _normalize_token(completed.stdout)
    except (OSError, subprocess.SubprocessError):
        resolved = None

    _gh_cli_token_cache = resolved
    return resolved


@overload
def resolve_github_token(
    explicit_token: str | None = None,
    *,
    env_lookup: Callable[[str], str | None] | None = None,
    required: Literal[True],
) -> str: ...


@overload
def resolve_github_token(
    explicit_token: str | None = None,
    *,
    env_lookup: Callable[[str], str | None] | None = None,
    required: Literal[False] = False,
) -> str | None: ...


def resolve_github_token(
    explicit_token: str | None = None,
    *,
    env_lookup: Callable[[str], str | None] | None = None,
    required: bool = False,
) -> str | None:
    """Resolve a GitHub token from config, GITHUB_TOKEN, GH_TOKEN, or `gh auth token`.

    Resolution order:
    1. Explicit ``explicit_token`` from integration config or constructor argument.
    2. ``GITHUB_TOKEN`` environment variable (or ``env_lookup`` callback).
    3. ``GH_TOKEN`` environment variable (or ``env_lookup`` callback).
    4. ``gh auth token`` subprocess (short timeout, no shell, cached in-process).
    """
    token = _normalize_token(explicit_token)
    if token is not None:
        return token

    lookup = env_lookup or os.environ.get
    for env_name in ("GITHUB_TOKEN", "GH_TOKEN"):
        token = _normalize_token(lookup(env_name))
        if token is not None:
            return token

    token = _resolve_from_gh_cli()
    if token is not None:
        return token

    if required:
        raise ValueError(MISSING_GITHUB_AUTH_MESSAGE)
    return None
