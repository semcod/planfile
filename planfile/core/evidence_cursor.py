"""Resume sanitized ticket evidence in its immutable journal order."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .models.ticket import RUN_EVENT_COLLECTION

MAX_PAGE_SIZE = 200
MAX_CURSOR_SIZE = 512
MAX_RECORD_BYTES = 8 * 1024 * 1024
MAX_PAGE_BYTES = 16 * 1024 * 1024
_SHA = re.compile(r"[a-f0-9]{64}")
_SURROGATE = re.compile(r"[\ud800-\udfff]")
_FIELDS = ("timestamp", "actor", "collection", "idempotency_key", "reason")


class EvidenceCursorError(ValueError):
    """A read that cannot safely continue without reconciliation."""

    def __init__(self, code: str, *, status: int = 409) -> None:
        super().__init__(code)
        self.status = status


@dataclass(frozen=True)
class EvidencePage:
    ticket_id: str
    receipts: list[dict[str, str]]
    cursor: str
    has_more: bool


def _encoded(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()


def _read_cursor(cursor: str | None, scope: str) -> tuple[int, str]:
    empty = hashlib.sha256().hexdigest()
    if cursor is None:
        return 0, empty
    if not isinstance(cursor, str) or not 1 <= len(cursor) <= MAX_CURSOR_SIZE:
        raise EvidenceCursorError("ticket_evidence_cursor_invalid", status=422)
    try:
        version, source, position, digest = json.loads(
            base64.b64decode(cursor, altchars=b"-_", validate=True)
        )
    except (ValueError, TypeError) as exc:
        raise EvidenceCursorError("ticket_evidence_cursor_invalid", status=422) from exc
    if (
        type(version) is not int
        or version != 1
        or type(position) is not int
        or position < 0
        or not isinstance(digest, str)
        or not _SHA.fullmatch(digest)
        or not isinstance(source, str)
        or not _SHA.fullmatch(source)
    ):
        raise EvidenceCursorError("ticket_evidence_cursor_invalid", status=422)
    if source != scope:
        raise EvidenceCursorError("ticket_evidence_cursor_scope_mismatch")
    return position, digest


def _iter_receipts(journal: BinaryIO, end: int, ticket_id: str) -> Iterator[dict[str, str]]:
    while (remaining := end - journal.tell()) > 0:
        line = journal.readline(min(remaining, MAX_RECORD_BYTES + 1))
        if len(line) > MAX_RECORD_BYTES:
            raise EvidenceCursorError("ticket_evidence_record_too_large")
        if not line.endswith(b"\n"):
            # A concurrent append can leave an incomplete line at the snapshot boundary.
            return
        if not line.strip():
            continue
        try:
            entry = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise EvidenceCursorError("ticket_evidence_record_invalid") from exc
        if not isinstance(entry, dict) or entry.get("ticket_id") not in (ticket_id, None):
            raise EvidenceCursorError("ticket_evidence_record_invalid")
        collection = entry.get("collection")
        if not isinstance(collection, str) or not collection:
            raise EvidenceCursorError("ticket_evidence_record_invalid")
        if collection != RUN_EVENT_COLLECTION:
            metadata = {
                field: entry[field] for field in _FIELDS if isinstance(entry.get(field), str)
            }
            if any(_SURROGATE.search(value) for value in metadata.values()):
                raise EvidenceCursorError("ticket_evidence_record_invalid")
            yield metadata


def _page(
    receipts: Iterator[dict[str, str]],
    scope: str,
    ticket_id: str,
    position: int,
    expected_digest: str,
    limit: int,
) -> EvidencePage:
    digest = hashlib.sha256()
    for _ in range(position):
        acknowledged = next(receipts, None)
        if acknowledged is None:
            raise EvidenceCursorError("ticket_evidence_cursor_expired")
        digest.update(_encoded(acknowledged) + b"\n")
    if digest.hexdigest() != expected_digest:
        raise EvidenceCursorError("ticket_evidence_cursor_expired")

    pending = []
    size = 0
    has_more = False
    for receipt in receipts:
        if len(pending) == limit:
            has_more = True
            break
        data = _encoded(receipt) + b"\n"
        if len(data) > MAX_PAGE_BYTES:
            raise EvidenceCursorError("ticket_evidence_record_too_large")
        if size + len(data) > MAX_PAGE_BYTES:
            has_more = True
            break
        digest.update(data)
        pending.append(receipt)
        size += len(data)
    cursor = base64.urlsafe_b64encode(
        _encoded([1, scope, position + len(pending), digest.hexdigest()])
    ).decode("ascii")
    return EvidencePage(ticket_id, pending, cursor, has_more)


def read_evidence_page(
    path: Path,
    *,
    store_identity: str,
    ticket_id: str,
    created_at: str,
    cursor: str | None,
    limit: int,
) -> EvidencePage:
    """Read one bounded page against the file size observed when it was opened."""
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
        raise EvidenceCursorError("ticket_evidence_page_limit_invalid", status=422)
    scope = hashlib.sha256(_encoded([store_identity, ticket_id, created_at])).hexdigest()
    position, expected_digest = _read_cursor(cursor, scope)

    def open_regular(filename: str, flags: int) -> int:
        return os.open(
            filename, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )

    try:
        if path.is_symlink() or path.parent.is_symlink():
            raise EvidenceCursorError("ticket_evidence_journal_unavailable", status=503)
        with open(path, "rb", opener=open_regular) as journal:
            info = os.fstat(journal.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise EvidenceCursorError("ticket_evidence_journal_unavailable", status=503)
            if position > info.st_size:
                raise EvidenceCursorError("ticket_evidence_cursor_expired")
            return _page(
                _iter_receipts(journal, info.st_size, ticket_id),
                scope,
                ticket_id,
                position,
                expected_digest,
                limit,
            )
    except FileNotFoundError:
        return _page(iter(()), scope, ticket_id, position, expected_digest, limit)
    except OSError as exc:
        raise EvidenceCursorError("ticket_evidence_journal_unavailable", status=503) from exc
