"""Regression tests ensuring planfile.sync and planfile.integrations stay lazy."""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import pytest

import planfile.integrations as integrations
import planfile.sync as sync

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_config_import_does_not_eager_load_network_backends() -> None:
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(REPO_ROOT)!r}); "
        "from planfile.integrations.config import IntegrationConfig; "
        "heavy = [m for m in ('github', 'requests', 'planfile.sync.github', 'planfile.sync.generic') if m in sys.modules]; "
        "assert not heavy, f'eagerly imported: {heavy}'"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_all_exports_resolve_lazily_and_match_modules() -> None:
    assert integrations.__all__ == sync.__all__
    for name in sync.__all__:
        val_sync = getattr(sync, name)
        val_int = getattr(integrations, name)
        assert val_sync is val_int
        assert name in dir(sync)
        assert name in dir(integrations)

    from planfile.sync import base, github

    assert sync.PMBackend is base.PMBackend
    assert integrations.GitHubBackend is github.GitHubBackend
    assert importlib.import_module("planfile.sync.onedev").OneDevBackend is sync.OneDevBackend


def test_unknown_attribute_raises_attribute_error() -> None:
    with pytest.raises(AttributeError):
        _ = sync.NonExistentBackend
    with pytest.raises(AttributeError):
        _ = integrations.NonExistentBackend
