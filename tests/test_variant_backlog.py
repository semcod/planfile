"""Tests for deterministic idempotent variant backlog without execution or deploy PASS (PF-01)."""

from __future__ import annotations

import copy

import pytest

from planfile.variant_backlog import VariantBacklogWriter


def test_variant_backlog_is_deterministic_idempotent_and_never_claims_deploy_pass() -> None:
    writer = VariantBacklogWriter()
    items = [{"id": "t-2", "title": "Second"}, {"id": "t-1", "title": "First"}]
    before = copy.deepcopy(items)

    first = writer.record_variant(
        source="fixture://variants/offer-v1",
        version="0.1.129",
        variant_id="var-a",
        items=items,
    )
    second = writer.record_variant(
        source="fixture://variants/offer-v1",
        version="0.1.129",
        variant_id="var-a",
        items=list(reversed(items)),
    )

    assert items == before
    assert first["duplicate_write_blocked"] is False
    assert second["duplicate_write_blocked"] is True
    assert first["backlog_digest"] == second["backlog_digest"]
    assert [row["id"] for row in first["items"]] == ["t-1", "t-2"]
    assert first["status"] == "draft_backlog_not_deployed"
    assert first["deployment_status"] == "NOT_DEPLOYED"
    assert first["pass_claimed"] is False
    assert first["executed"] is False
    assert first["published"] is False


def test_rejects_empty_source_version_or_items() -> None:
    writer = VariantBacklogWriter()
    with pytest.raises(ValueError):
        writer.record_variant(source="", version="0.1.129", variant_id="v", items=[{"id": "1"}])
    with pytest.raises(ValueError):
        writer.record_variant(source="fixture://x", version="0.1.129", variant_id="v", items=[])
