from __future__ import annotations

import multiprocessing
import os
import time

import pytest

from planfile.core.store import Store, StoreLockTimeoutError

pytest.importorskip("fcntl")

# A busy host may be slow, so the limits below only separate a bounded wait from a
# wait for the default lock timeout or for the holder, which keeps its lock longer.
DEFAULT_LOCK_TIMEOUT_SECONDS = Store.LOCK_TIMEOUT_SECONDS
HOLD_SECONDS = 180
PROCESS_SECONDS = 60


def _hold_lock(path, ready, release):
    import fcntl

    with open(path, "a+") as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        ready.set()
        release.wait(HOLD_SECONDS)


@pytest.mark.parametrize("index", [False, True])
@pytest.mark.parametrize("crash", [False, True])
def test_contention_is_bounded_preserves_data_and_recovers(tmp_path, index, crash):
    store = Store(tmp_path)
    store.LOCK_TIMEOUT_SECONDS = 0.1
    store.base_dir.mkdir()
    data = store.base_dir / "tickets.yaml"
    data.write_text("ticket: unchanged\n")
    lock_path = store._ticket_index_rebuild_lock_path if index else store._lock_path
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    context = multiprocessing.get_context("spawn")
    ready, release = context.Event(), context.Event()
    holder = context.Process(target=_hold_lock, args=(str(lock_path), ready, release))
    terminated = False
    holder.start()
    try:
        assert ready.wait(PROCESS_SECONDS)
        inode = lock_path.stat().st_ino
        acquire = store.ticket_index_rebuild_lock if index else store.mutation_lock
        for _ in range(2):
            started = time.monotonic()
            with pytest.raises(StoreLockTimeoutError, match="planfile_store_lock_timeout") as error:
                with acquire():
                    data.write_text("unsafe overwrite")
            assert time.monotonic() - started < DEFAULT_LOCK_TIMEOUT_SECONDS
            assert str(lock_path) in str(error.value)
            assert "timeout_seconds=0.1 " in str(error.value)
            assert "handoff" in str(error.value)
            assert lock_path.stat().st_ino == inode
            assert holder.is_alive()
            assert data.read_text() == "ticket: unchanged\n"
        if crash:
            holder.terminate()  # Only this test's child, never an existing owner.
            terminated = True
        else:
            release.set()
        holder.join(PROCESS_SECONDS)
        assert not holder.is_alive()
        with acquire():
            assert data.read_text() == "ticket: unchanged\n"
            data.write_text("ticket: recovered\n")
        assert data.read_text() == "ticket: recovered\n"
        assert lock_path.stat().st_ino == inode
    finally:
        # Terminating Event.wait can leave its multiprocessing condition locked.
        # The crash case must not reuse that child's synchronization primitive.
        if not terminated:
            release.set()
        holder.join(PROCESS_SECONDS)
        if holder.is_alive():
            holder.terminate()
            holder.join(PROCESS_SECONDS)


def test_nested_acquisition_times_out_without_unlocking_outer_owner(tmp_path):
    store = Store(tmp_path)
    store.LOCK_TIMEOUT_SECONDS = 0.05
    with store.mutation_lock():
        with pytest.raises(StoreLockTimeoutError):
            with store.mutation_lock():
                pytest.fail("second descriptor must not bypass the outer lock")
        with pytest.raises(StoreLockTimeoutError):
            with Store(tmp_path).mutation_lock(timeout_seconds=0):
                pytest.fail("timeout must leave the original lock held")
    with store.mutation_lock():
        pass


@pytest.mark.parametrize("timeout", [-1, float("inf"), float("nan")])
def test_invalid_timeout_rejected_before_entering_critical_section(tmp_path, timeout):
    with pytest.raises(ValueError, match="invalid_lock_timeout"):
        with Store(tmp_path).mutation_lock(timeout_seconds=timeout):
            pytest.fail("invalid timeout")


def test_kernel_owner_diagnostic_is_advisory(tmp_path):
    store = Store(tmp_path)
    with store.mutation_lock():
        with pytest.raises(StoreLockTimeoutError) as error:
            with store.mutation_lock(timeout_seconds=0):
                pass
        if os.path.exists("/proc/locks"):
            assert f"owner_pid={os.getpid()}" in str(error.value)


def test_api_initialization_and_ticket_update_preserve_store_on_timeout(tmp_path, monkeypatch):
    from planfile import Planfile

    pf = Planfile(tmp_path)
    ticket = pf.create_ticket(name="Preserve durable ticket")
    outbox = pf.store.base_dir / "sync" / "pending.json"
    outbox.parent.mkdir(exist_ok=True)
    outbox.write_text('{"pending": "preserve"}\n')
    pf.store._forensic_log_receipt_path.unlink()
    sprint = pf.store._sprint_file("current")
    original = sprint.read_bytes()
    monkeypatch.setattr(Store, "LOCK_TIMEOUT_SECONDS", 0.05)
    context = multiprocessing.get_context("spawn")
    ready, release = context.Event(), context.Event()
    holder = context.Process(target=_hold_lock, args=(str(pf.store._lock_path), ready, release))
    holder.start()
    try:
        assert ready.wait(PROCESS_SECONDS)
        with pytest.raises(StoreLockTimeoutError):
            Planfile(tmp_path)
        with pytest.raises(StoreLockTimeoutError):
            pf.update_ticket(ticket.id, name="Must not overwrite")
        assert sprint.read_bytes() == original
        assert outbox.read_text() == '{"pending": "preserve"}\n'
    finally:
        release.set()
        holder.join(PROCESS_SECONDS)
        if holder.is_alive():
            holder.terminate()
            holder.join(PROCESS_SECONDS)
    resumed = Planfile(tmp_path)
    assert resumed.get_ticket(ticket.id).name == "Preserve durable ticket"
    resumed.update_ticket(ticket.id, name="Recovered writer")
    assert resumed.get_ticket(ticket.id).name == "Recovered writer"
    assert outbox.read_text() == '{"pending": "preserve"}\n'


def test_api_mutation_endpoints_return_typed_retryable_503_on_lock_contention_and_recover(
    tmp_path, monkeypatch
):
    from starlette.testclient import TestClient

    from planfile import Planfile
    from planfile.api import server as api_server

    pf = Planfile(tmp_path)
    ticket = pf.create_ticket(
        name="Contention protected ticket",
        execution={"attempt": 1, "max_attempts": 3, "assigned_to": "agent:owner"},
    )
    (tmp_path / "planfile.yaml").write_text("project: test\n", encoding="utf-8")
    sprint_file = pf.store._sprint_file("current")
    original_sprint_bytes = sprint_file.read_bytes()
    original_dump = ticket.model_dump(mode="json")

    monkeypatch.setattr(Store, "LOCK_TIMEOUT_SECONDS", 0.05)
    pf.store.LOCK_TIMEOUT_SECONDS = 0.05
    monkeypatch.setattr(api_server, "get_planfile", lambda: pf)

    lock_path = pf.store._lock_path
    context = multiprocessing.get_context("spawn")
    ready, release = context.Event(), context.Event()
    holder = context.Process(target=_hold_lock, args=(str(lock_path), ready, release))
    holder.start()
    try:
        assert ready.wait(PROCESS_SECONDS)
        inode = lock_path.stat().st_ino
        with TestClient(api_server.app, raise_server_exceptions=False) as client:
            assert "ticket.store_lock_timeout.retryable_503" in api_server.API_CAPABILITIES

            requests_to_check = [
                ("PATCH", f"/tickets/{ticket.id}", {"name": "Blocked patch"}),
                (
                    "POST",
                    f"/tickets/{ticket.id}/update-if-current",
                    {"name": "Blocked CAS", "expected_updated_at": original_dump["updated_at"]},
                ),
                ("POST", "/tickets", {"name": "Blocked create"}),
                ("POST", f"/tickets/{ticket.id}/claim", {"assigned_to": "agent:other"}),
                ("POST", f"/tickets/{ticket.id}/start", {"assigned_to": "agent:other"}),
                ("POST", f"/tickets/{ticket.id}/complete", {"note": "Blocked complete"}),
                ("POST", f"/tickets/{ticket.id}/fail", {"error": "Blocked fail"}),
                (
                    "POST",
                    f"/tickets/{ticket.id}/evidence",
                    {
                        "idempotency_key": "ev-busy-1",
                        "collection": "checks",
                        "evidence": {"status": "busy"},
                        "actor": "agent:test",
                        "reason": "contention check",
                    },
                ),
                (
                    "POST",
                    "/dsl",
                    {
                        "command": f"update ticket {ticket.id} status=in_progress",
                        "project_path": str(tmp_path),
                    },
                ),
                ("PATCH", "/yaml", {"path": "project", "value": "mutated"}),
            ]

            for method, path, payload in requests_to_check:
                started = time.monotonic()
                resp = client.request(method, path, json=payload)
                assert time.monotonic() - started < DEFAULT_LOCK_TIMEOUT_SECONDS
                assert resp.status_code == 503, f"{method} {path} returned {resp.status_code}: {resp.text}"
                assert resp.headers.get("Retry-After") == "5"
                assert resp.headers.get("Cache-Control") == "no-store, max-age=0"
                body = resp.json()
                assert body == {
                    "detail": "ticket_store_lock_timeout",
                    "code": "ticket_store_lock_timeout",
                    "retryable": True,
                    "retry_after_seconds": 5,
                }
                # Ensure no host paths, lock filenames, or PIDs leak into the HTTP response
                raw_text = resp.text
                assert str(tmp_path) not in raw_text
                assert ".store.lock" not in raw_text
                assert "owner_pid=" not in raw_text

            # Verify writer ownership, lock inode, and ticket/store state are completely untouched
            assert holder.is_alive()
            assert lock_path.stat().st_ino == inode
            assert sprint_file.read_bytes() == original_sprint_bytes
            assert not pf.store._ticket_evidence_path(ticket.id).exists()
            current = pf.get_ticket(ticket.id, repair_index=False)
            assert current is not None
            assert current.model_dump(mode="json") == original_dump
            assert current.execution.attempt == 1
    finally:
        release.set()
        holder.join(PROCESS_SECONDS)
        if holder.is_alive():
            holder.terminate()
            holder.join(PROCESS_SECONDS)

    # The short limit belongs to the contention above. The daily history sweep at server start
    # takes the same lock, so a request may have to wait for it.
    monkeypatch.setattr(Store, "LOCK_TIMEOUT_SECONDS", DEFAULT_LOCK_TIMEOUT_SECONDS)
    pf.store.LOCK_TIMEOUT_SECONDS = DEFAULT_LOCK_TIMEOUT_SECONDS

    # After lock release, supported operations, CAS, and evidence idempotency work normally
    with TestClient(api_server.app, raise_server_exceptions=False) as client:
        # Stale CAS precondition still returns 409
        stale_cas = client.post(
            f"/tickets/{ticket.id}/update-if-current",
            json={"name": "Stale", "expected_updated_at": "1999-01-01T00:00:00+00:00"},
        )
        assert stale_cas.status_code == 409
        assert stale_cas.json()["detail"] == "ticket_updated_at_precondition_failed"

        # Valid PATCH succeeds
        ok_patch = client.patch(
            f"/tickets/{ticket.id}",
            json={"name": "Updated after release", "expected_updated_at": original_dump["updated_at"]},
        )
        assert ok_patch.status_code == 200
        assert ok_patch.json()["name"] == "Updated after release"

        # Evidence append and conflicting key check
        ev_payload = {
            "idempotency_key": "ev-busy-1",
            "collection": "checks",
            "evidence": {"status": "passed"},
            "actor": "agent:test",
            "reason": "post-release append",
        }
        ev1 = client.post(f"/tickets/{ticket.id}/evidence", json=ev_payload)
        assert ev1.status_code == 200
        assert ev1.json()["recorded"] is True

        ev_dup = client.post(f"/tickets/{ticket.id}/evidence", json=ev_payload)
        assert ev_dup.status_code == 200
        assert ev_dup.json()["deduplicated"] is True

        ev_conflict = client.post(
            f"/tickets/{ticket.id}/evidence",
            json={**ev_payload, "evidence": {"status": "different"}},
        )
        assert ev_conflict.status_code == 409

        # Unexpected internal error still surfaces as HTTP 500
        def _boom(*_args, **_kwargs):
            raise RuntimeError("unexpected_internal_failure")

        monkeypatch.setattr(pf, "update_ticket", _boom)
        err_resp = client.patch(f"/tickets/{ticket.id}", json={"name": "Boom"})
        assert err_resp.status_code == 500


def test_get_ticket_and_api_next_ticket_survive_rebuild_lock_contention(tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from planfile import Planfile
    from planfile.api import server as api_server

    monkeypatch.delenv("CURRENT_GOAL", raising=False)
    pf = Planfile(tmp_path)
    dep = pf.create_ticket(name="Archived prerequisite", status="done")
    assert pf.store.move_ticket(dep.id, "history-2026-12-01") is True
    with pf.store.mutation_lock():
        pf.store._write_yaml_atomic(
            pf.store._history_locations_path,
            {"schema": "planfile.history-locations/v1", "tickets": {dep.id: "history-2026-12-01"}},
        )
    runnable = pf.create_ticket(
        name="Next runnable ticket",
        blocked_by=[dep.id],
        execution={"state": "ready", "queue": "default"},
    )
    pf.store.ensure_ticket_index(force=True)
    pf.store._ticket_index_invalidation_path.write_text("stale-for-lock-test", encoding="ascii")
    pf.store._ticket_index_signature_cache = None

    monkeypatch.setattr(Store, "LOCK_TIMEOUT_SECONDS", 0.05)
    pf.store.LOCK_TIMEOUT_SECONDS = 0.05
    monkeypatch.setattr(api_server, "get_planfile", lambda: pf)

    rebuild_lock = pf.store._ticket_index_rebuild_lock_path
    mutation_lock = pf.store._lock_path
    rebuild_lock.parent.mkdir(parents=True, exist_ok=True)
    mutation_lock.parent.mkdir(parents=True, exist_ok=True)

    ctx = multiprocessing.get_context("spawn")
    ready_r, release_r = ctx.Event(), ctx.Event()
    ready_m, release_m = ctx.Event(), ctx.Event()
    holder_r = ctx.Process(target=_hold_lock, args=(str(rebuild_lock), ready_r, release_r))
    holder_m = ctx.Process(target=_hold_lock, args=(str(mutation_lock), ready_m, release_m))
    holder_r.start()
    holder_m.start()
    try:
        assert ready_r.wait(PROCESS_SECONDS)
        assert ready_m.wait(PROCESS_SECONDS)

        t0 = time.monotonic()
        loaded_dep = pf.store.get_ticket(dep.id, repair_index=True)
        assert time.monotonic() - t0 < DEFAULT_LOCK_TIMEOUT_SECONDS
        assert loaded_dep is not None and loaded_dep.id == dep.id

        with TestClient(api_server.app, raise_server_exceptions=False) as client:
            t1 = time.monotonic()
            resp = client.get("/tickets/next")
            assert time.monotonic() - t1 < DEFAULT_LOCK_TIMEOUT_SECONDS
            assert resp.status_code == 200, resp.text
            assert resp.json()["id"] == runnable.id
    finally:
        release_r.set()
        release_m.set()
        holder_r.join(PROCESS_SECONDS)
        holder_m.join(PROCESS_SECONDS)
        if holder_r.is_alive():
            holder_r.terminate()
            holder_r.join(PROCESS_SECONDS)
        if holder_m.is_alive():
            holder_m.terminate()
            holder_m.join(PROCESS_SECONDS)


def test_sqlite_contention_degrades_ticket_reads_and_list_without_500(tmp_path, monkeypatch):
    import sqlite3

    from starlette.testclient import TestClient

    from planfile import Planfile
    from planfile.api import server as api_server
    from planfile.core.sqlite_index import SQLiteTicketIndex
    from planfile.core.store import TicketIndexContentionError

    monkeypatch.delenv("CURRENT_GOAL", raising=False)
    pf = Planfile(tmp_path)
    ticket = pf.create_ticket(
        name="SQLite busy ticket",
        execution={"state": "ready", "queue": "default"},
    )
    pf.store.configure_ticket_index(True)
    pf.store.ensure_ticket_index(force=True)
    monkeypatch.setattr(api_server, "get_planfile", lambda: pf)
    api_server._TICKET_LIST_RESPONSE_CACHE.clear()
    api_server._TICKET_LIST_LATEST.clear()

    def _busy_error(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    index = pf.store._sqlite_ticket_index()
    for method_name in ("get_ticket", "list_summaries", "render_payloads"):
        monkeypatch.setattr(SQLiteTicketIndex, method_name, _busy_error)

    with pytest.raises(TicketIndexContentionError, match="ticket_index_sqlite_busy"):
        pf.store._run_indexed_read(lambda: index.get_ticket(ticket.id))

    loaded = pf.store.get_ticket(ticket.id, repair_index=True)
    assert loaded is not None and loaded.id == ticket.id

    with TestClient(api_server.app, raise_server_exceptions=False) as client:
        one = client.get(f"/tickets/{ticket.id}")
        assert one.status_code == 200, one.text
        assert one.json()["id"] == ticket.id

        nxt = client.get("/tickets/next")
        assert nxt.status_code == 200, nxt.text
        assert nxt.json()["id"] == ticket.id

        api_server._TICKET_LIST_RESPONSE_CACHE.clear()
        api_server._TICKET_LIST_LATEST.clear()
        summary = client.get("/tickets?status=open&view=summary")
        assert summary.status_code == 200, summary.text
        assert any(item["id"] == ticket.id for item in summary.json())

        api_server._TICKET_LIST_RESPONSE_CACHE.clear()
        api_server._TICKET_LIST_LATEST.clear()
        full = client.get("/tickets?status=open&view=full")
        assert full.status_code == 503, full.text
        assert full.json() == {"detail": "ticket_index_repair_pending"}

        monkeypatch.setattr(SQLiteTicketIndex, "payload_page_metrics", _busy_error)
        api_server._TICKET_LIST_RESPONSE_CACHE.clear()
        api_server._TICKET_LIST_LATEST.clear()
        full_metrics = client.get("/tickets?status=open&view=full")
        assert full_metrics.status_code == 503, full_metrics.text
        assert full_metrics.json() == {"detail": "ticket_index_repair_pending"}

        def _lock_timeout(*_args, **_kwargs):
            raise StoreLockTimeoutError("planfile_store_lock_timeout")

        monkeypatch.setattr(pf.store, "indexed_ticket_summaries", _lock_timeout)
        api_server._TICKET_LIST_RESPONSE_CACHE.clear()
        api_server._TICKET_LIST_LATEST.clear()
        summary_timeout = client.get("/tickets?status=open&view=summary")
        assert summary_timeout.status_code == 200, summary_timeout.text
        assert any(item["id"] == ticket.id for item in summary_timeout.json())

        monkeypatch.setattr(pf.store, "indexed_ticket_json_metrics", _lock_timeout)
        api_server._TICKET_LIST_RESPONSE_CACHE.clear()
        api_server._TICKET_LIST_LATEST.clear()
        full_timeout = client.get("/tickets?status=open&view=full")
        assert full_timeout.status_code == 503, full_timeout.text
        assert full_timeout.json() == {"detail": "ticket_index_repair_pending"}

        monkeypatch.setattr(pf, "discover_tickets", _lock_timeout)
        discovery_timeout = client.get("/tickets/discovery?mode=queue&queue=default")
        assert discovery_timeout.status_code == 503, discovery_timeout.text

