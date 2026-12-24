"""Deterministic idempotent working backlog projection from a selected variant (PF-01)."""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

SCHEMA = "semcod.planfile.variant-backlog/v1"


def _canonical_digest(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


class VariantBacklogWriter:
    """Create a deterministic working backlog without duplicate writes, execution, or deploy PASS."""

    def __init__(self) -> None:
        self._by_key: dict[str, dict[str, Any]] = {}

    def record_variant(
        self,
        *,
        source: str,
        version: str,
        variant_id: str,
        items: list[dict[str, Any]],
        deployed: bool = False,
    ) -> dict[str, Any]:
        if not source.strip() or not version.strip() or not variant_id.strip():
            raise ValueError("source, version, and variant_id must be non-empty")
        if not isinstance(items, list) or not items:
            raise ValueError("items must be a non-empty list")

        normalized = sorted(
            (copy.deepcopy(item) for item in items),
            key=lambda row: str(row.get("id", "")),
        )
        key = _canonical_digest({"source": source, "version": version, "variant_id": variant_id})
        if key in self._by_key:
            cached = copy.deepcopy(self._by_key[key])
            cached["duplicate_write_blocked"] = True
            return cached

        record = {
            "schema": SCHEMA,
            "source": source,
            "version": version,
            "variant_id": variant_id,
            "idempotency_key": key,
            "status": "draft_backlog_deployed" if deployed else "draft_backlog_not_deployed",
            "deployment_status": "DEPLOYED" if deployed else "NOT_DEPLOYED",
            "pass_claimed": bool(deployed),
            "executed": False,
            "published": False,
            "duplicate_write_blocked": False,
            "items": normalized,
        }
        record["backlog_digest"] = _canonical_digest(record)
        self._by_key[key] = copy.deepcopy(record)
        return record
