"""Tests for safe diagnostic error codes recorded by API auto-sync."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest

from planfile import Planfile
from planfile.sync.auto import _auto_sync_error_code, run_auto_sync
from planfile.sync.github_token import MISSING_GITHUB_AUTH_MESSAGE
from planfile.sync.retry import RetryQueue


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (ValueError(MISSING_GITHUB_AUTH_MESSAGE), "github_token_missing"),
        (ValueError("sync_retry_repository_changed"), "sync_retry_repository_changed"),
        (ValueError("secret token ghp_1234567890"), "ValueError"),
        (RuntimeError("Network offline"), "RuntimeError"),
        (ValueError("a" * 81), "ValueError"),
    ],
)
def test_auto_sync_error_code_classifies_safely(exc: Exception, expected: str) -> None:
    assert _auto_sync_error_code(exc) == expected


def test_run_auto_sync_records_github_token_missing_in_retry_journal(
    tmp_path, caplog: pytest.LogCaptureFixture
) -> None:
    pf = Planfile(str(tmp_path))
    pf.store.init()
    ticket = pf.create_ticket(
        "Central sync diagnostic test",
        labels=["repository:owner/repo"],
        integration=["github"],
    )

    with (
        patch(
            "planfile.integrations.config.IntegrationConfig.get_integration_backend",
            side_effect=ValueError(MISSING_GITHUB_AUTH_MESSAGE),
        ),
        caplog.at_level(logging.WARNING, logger="planfile.sync.auto"),
    ):
        report = run_auto_sync(tmp_path, ticket.id)

    assert report["integrations"] == [
        {"integration": "github", "state": "failed", "error": "github_token_missing"}
    ]
    entries = RetryQueue(tmp_path / ".planfile").entries()
    assert len(entries) == 1
    assert entries[0]["state"] == "failed"
    assert entries[0]["last_error"] == "github_token_missing"
    assert "github_token_missing" in caplog.text
