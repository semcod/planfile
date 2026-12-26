from __future__ import annotations

import asyncio
import fcntl
import inspect
import logging
import threading
import time

import anyio.to_thread
import httpx
import pytest

from planfile import Planfile
from planfile.api import server
from planfile.core import sqlite_index


def _setup_store(tmp_path):
    pf = Planfile(str(tmp_path))
    config = pf.store._read_config()
    config["archive"]["enabled"] = False
    pf.store._write_config(config)
    return pf


def test_health_endpoint_is_async_and_responds_when_threadpool_is_exhausted():
    assert inspect.iscoroutinefunction(server.health)

    blocker_started = threading.Event()
    release_blocker = threading.Event()

    def occupy_only_worker() -> None:
        blocker_started.set()
        release_blocker.wait(timeout=5.0)

    async def exercise() -> dict:
        limiter = anyio.to_thread.current_default_thread_limiter()
        original_tokens = limiter.total_tokens
        limiter.total_tokens = 1
        try:
            worker_task = asyncio.create_task(
                anyio.to_thread.run_sync(occupy_only_worker)
            )
            await asyncio.to_thread(blocker_started.wait, 2.0)
            transport = httpx.ASGITransport(app=server.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                response = await asyncio.wait_for(client.get("/health"), timeout=1.0)
            release_blocker.set()
            await worker_task
            assert response.status_code == 200
            return response.json()
        finally:
            release_blocker.set()
            limiter.total_tokens = original_tokens

    payload = asyncio.run(exercise())
    assert payload["status"] == "ok"
    assert "ticket.discovery.current_scoped_pages" in payload["capabilities"]


def test_background_index_maintenance_coalesces_active_rebuild_lock_without_blocking(
    tmp_path, monkeypatch, caplog
):
    pf = _setup_store(tmp_path)
    pf.create_ticket(name="Stale index entry")
    pf.store.configure_ticket_index(True)
    # Invalidate SQLite projection so _maintain_ticket_index attempts repair.
    pf.store._ticket_index_invalidation_path.write_text("stale-token", encoding="ascii")

    monkeypatch.setattr(server, "get_planfile", lambda: pf)

    lock_path = pf.store._ticket_index_rebuild_lock_path
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as held_lock:
        fcntl.flock(held_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            started = time.monotonic()
            coalesced = server._repair_ticket_index()
            elapsed = time.monotonic() - started
            assert coalesced == {"rebuilt": False, "coalesced": True}
            assert elapsed < 0.5

            ticks = 0

            async def fast_tick(_interval: float) -> None:
                nonlocal ticks
                ticks += 1
                if ticks >= 2:
                    raise asyncio.CancelledError

            monkeypatch.setattr(asyncio, "sleep", fast_tick)
            with caplog.at_level(logging.WARNING, logger="planfile.api"):
                with pytest.raises(asyncio.CancelledError):
                    asyncio.run(server._maintain_ticket_index(interval_seconds=0.01))

            assert ticks == 2
            assert not [
                rec
                for rec in caplog.records
                if "ticket index background repair failed" in rec.getMessage()
            ]
        finally:
            fcntl.flock(held_lock.fileno(), fcntl.LOCK_UN)


def test_sqlite_index_checkpoints_and_truncates_wal_after_rebuild_without_blocking_readers(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sqlite_index, "_WAL_JOURNAL_SIZE_LIMIT_BYTES", 4096)
    pf = _setup_store(tmp_path)
    for idx in range(25):
        pf.create_ticket(name=f"Ticket {idx}", description="x" * 4096)
    pf.store.configure_ticket_index(True)

    index = pf.store._sqlite_ticket_index()
    wal_path = index.path.with_name(index.path.name + "-wal")
    report = pf.store.ensure_ticket_index(force=True)
    assert report["rebuilt"] is True
    if wal_path.exists():
        assert wal_path.stat().st_size <= 4096

    # Holding an open read snapshot must not cause rebuild's post-commit
    # checkpoint to block for SQLite's default 10s busy_timeout.
    with index._connection() as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM tickets").fetchone()
        started = time.monotonic()
        rebuilt_under_reader = pf.store.ensure_ticket_index(force=True)
        elapsed = time.monotonic() - started
        assert rebuilt_under_reader["rebuilt"] is True
        assert elapsed < 2.0


def test_non_forced_rebuild_does_not_double_rebuild_and_backs_off_exponentially(
    tmp_path, monkeypatch
):
    from planfile.core import index_repair
    from planfile.core.store import TicketIndexContentionError

    pf = _setup_store(tmp_path)
    pf.create_ticket(name="Contended ticket")
    pf.store.configure_ticket_index(True)
    index = pf.store._sqlite_ticket_index()
    index_cls = type(index)

    now = [100.0]
    monkeypatch.setattr("planfile.core.store.time.monotonic", lambda: now[0])
    monkeypatch.setattr(index_repair, "reconcile_index", lambda *args, **kwargs: None)
    monkeypatch.setattr(index_repair, "capture_locator_snapshot", lambda *args, **kwargs: None)

    calls = {"rebuild": 0}
    orig_rebuild = index_cls.rebuild

    def changing_sig():
        calls["sig"] = calls.get("sig", 0) + 1
        return ("sig", calls["sig"])

    def counting_rebuild(self, records, sig):
        calls["rebuild"] += 1
        return orig_rebuild(self, records, sig)

    monkeypatch.setattr(pf.store, "_ticket_index_signature", changing_sig)
    monkeypatch.setattr(index_cls, "is_current", lambda self, _sig: False)
    monkeypatch.setattr(index_cls, "rebuild", counting_rebuild)

    expected_delays = [5.0, 10.0, 20.0, 40.0, 60.0, 60.0]
    for step, expected_delay in enumerate(expected_delays, start=1):
        with pytest.raises(
            TicketIndexContentionError,
            match="ticket_index_sources_changed_during_rebuild",
        ):
            pf.store.ensure_ticket_index(force=False)
        assert calls["rebuild"] == step
        assert pf.store._ticket_index_rebuild_deferred_until == now[0] + expected_delay
        # Calling again before expiry defers without touching rebuild.
        with pytest.raises(
            TicketIndexContentionError,
            match="ticket_index_rebuild_deferred_after_source_contention",
        ):
            pf.store.ensure_ticket_index(force=False)
        assert calls["rebuild"] == step
        now[0] += expected_delay

    # A clean rebuild resets the backoff state.
    stable_sig = ("stable",)
    monkeypatch.setattr(pf.store, "_ticket_index_signature", lambda: stable_sig)
    monkeypatch.setattr(index_cls, "is_current", lambda self, _sig: False)
    result = pf.store.ensure_ticket_index(force=False)
    assert result["rebuilt"] is True
    assert pf.store._ticket_index_rebuild_deferred_until == 0.0
    assert pf.store._ticket_index_rebuild_contention_count == 0


def test_sqlite_contention_during_rebuild_uses_exponential_backoff(tmp_path, monkeypatch):
    import sqlite3

    from planfile.core import index_repair
    from planfile.core.store import TicketIndexContentionError

    pf = _setup_store(tmp_path)
    pf.create_ticket(name="Busy rebuild ticket")
    pf.store.configure_ticket_index(True)
    index_cls = type(pf.store._sqlite_ticket_index())

    now = [200.0]
    monkeypatch.setattr("planfile.core.store.time.monotonic", lambda: now[0])
    monkeypatch.setattr(index_repair, "reconcile_index", lambda *args, **kwargs: None)
    monkeypatch.setattr(index_repair, "capture_locator_snapshot", lambda *args, **kwargs: None)
    monkeypatch.setattr(index_cls, "is_current", lambda self, _sig: False)
    monkeypatch.setattr(
        index_cls,
        "rebuild",
        lambda self, *_args, **_kwargs: (_ for _ in ()).throw(
            sqlite3.OperationalError("database is locked")
        ),
    )

    with pytest.raises(TicketIndexContentionError, match="ticket_index_rebuild_busy"):
        pf.store.ensure_ticket_index(force=False)
    assert pf.store._ticket_index_rebuild_deferred_until == 205.0

    now[0] = 205.0
    with pytest.raises(TicketIndexContentionError, match="ticket_index_rebuild_busy"):
        pf.store.ensure_ticket_index(force=False)
    assert pf.store._ticket_index_rebuild_deferred_until == 215.0


def test_forced_rebuild_keeps_bounded_second_attempt_on_source_change(tmp_path, monkeypatch):
    from planfile.core import index_repair
    from planfile.core.store import TicketIndexContentionError

    pf = _setup_store(tmp_path)
    pf.create_ticket(name="Forced rebuild ticket")
    pf.store.configure_ticket_index(True)
    index_cls = type(pf.store._sqlite_ticket_index())

    monkeypatch.setattr(index_repair, "reconcile_index", lambda *args, **kwargs: None)
    monkeypatch.setattr(index_repair, "capture_locator_snapshot", lambda *args, **kwargs: None)
    calls = {"sig": 0, "rebuild": 0}
    orig_rebuild = index_cls.rebuild

    def changing_sig():
        calls["sig"] += 1
        return ("sig", calls["sig"])

    def counting_rebuild(self, records, sig):
        calls["rebuild"] += 1
        return orig_rebuild(self, records, sig)

    monkeypatch.setattr(pf.store, "_ticket_index_signature", changing_sig)
    monkeypatch.setattr(index_cls, "rebuild", counting_rebuild)

    with pytest.raises(
        TicketIndexContentionError,
        match="ticket_index_sources_changed_during_rebuild",
    ):
        pf.store.ensure_ticket_index(force=True)
    assert calls["rebuild"] == 2
