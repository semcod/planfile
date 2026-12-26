"""An owner can change a proposal's source digest without repeating intake."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from threading import Barrier

import pytest

from planfile import Planfile
from planfile.contracts import TicketProposalV1
from planfile.core.store import TicketUpdatedAtConflictError
from planfile.proposals import rebind_artifact
from planfile.sync.retry import RetryQueue

OWNER = "example/service"
KEY = f"{OWNER}/task-one"


def proposal(digest):
    return TicketProposalV1.model_validate({
        "proposal_id": KEY, "dedupe_key": f"scope:{KEY}",
        "name": "Check the existing artifact", "description": "Review the same checks.",
        "source": {
            "tool": "scope-project-projection", "tool_version": "1",
            "finding_id": KEY, "artifact_digest": digest,
        },
        "priority": "high", "labels": ["scope-reconcile"], "files": ["app.py"],
        "acceptance_criteria": ["A", "B"], "evidence_refs": ["docs/check.md"],
    })


def isolated(root, *, sharded=False, done=False):
    pf = Planfile(str(root))
    old, new = proposal("a" * 64), proposal("b" * 64)
    fields = old.to_ticket_kwargs()
    fields["labels"] += ["needs-human"]
    ticket = pf.create_ticket(**fields, dedupe_key=old.dedupe_key, integration=["github"])
    if done:
        pf.update_ticket(ticket.id, status="done", reason="Existing independent result")
        pf.store.move_ticket(ticket.id, "history-2026-01-02")
    if sharded:
        pf.store.migrate_to_sharded_yaml()
    (pf.store.base_dir / "integrations.oql.planfile.yaml").write_text(
        f"integrations:\n  github:\n    repo: {OWNER}\n    sync:\n      enqueue_on_done: true\n"
    )
    kwargs = {
        "ticket_id": ticket.id, "previous": old, "proposed": new, "repository": OWNER,
        "expected_store_identity": pf.store_identity, "actor": "fixture-owner",
        "expected_updated_at": pf.get_ticket(ticket.id).updated_at.isoformat(),
    }
    return pf, kwargs


def snapshot(pf):
    return deepcopy(list(pf.store.ticket_records("all")))


@pytest.mark.parametrize("sharded", [False, True])
@pytest.mark.parametrize("done", [False, True])
def test_one_source_change_preserves_content_and_replays_without_authorizing_again(
    tmp_path, sharded, done, monkeypatch,
):
    pf, args = isolated(tmp_path, sharded=sharded, done=done)
    before, = snapshot(pf)
    observed = []

    def authorize(subject):
        observed.append(subject)
        return True

    def unexpected_archive(*args, **kwargs):
        pytest.fail("unrelated current tickets must not be archived")

    monkeypatch.setattr(pf.store, "_archive_completed_unlocked", unexpected_archive)
    ticket, changed = rebind_artifact(pf, **args, authorize=authorize)
    assert changed and ticket.id == args["ticket_id"]
    assert ticket.updated_at.isoformat() != args["expected_updated_at"]
    request, = observed
    assert request.actor == args["actor"] and request.repository == OWNER
    assert request.store_identity == pf.store_identity and request.ticket_id == ticket.id
    assert request.expected_updated_at == args["expected_updated_at"]
    assert request.previous_hash == args["previous"].proposal_hash
    assert request.proposed_hash == args["proposed"].proposal_hash
    assert request.proposal_id == KEY
    assert request.previous_digest == "a" * 64 and request.proposed_digest == "b" * 64
    after, = snapshot(pf)
    expected = deepcopy(before)
    expected["source"]["context"].update(
        artifact_digest="b" * 64, proposal_hash=args["proposed"].proposal_hash,
    )
    expected["updated_at"] = after["updated_at"]
    last = after["history"][-1]
    assert last["actor"] == args["actor"] and last["changes"] == ["source"]
    expected.setdefault("history", []).append(last)
    assert after == expected
    assert not RetryQueue(pf.store.base_dir).path.exists()
    again, repeated = rebind_artifact(Planfile(str(tmp_path)), **args, authorize=authorize)
    assert not repeated and again.id == ticket.id and len(observed) == 1
    assert snapshot(pf) == [after]
    with pytest.raises(ValueError):
        rebind_artifact(pf, **{**args, "actor": "another-owner"}, authorize=authorize)
    assert len(observed) == 1 and snapshot(pf) == [after]


@pytest.mark.parametrize("invalid", [
    "missing", "same", "alias", "name", "acceptance_criteria", "dedupe_key", "finding_id",
    "evidence_refs", "tool_version", "proposal_id", "files", "labels", "priority", "invalid_digest",
])
def test_refuse_changes_outside_one_digest_before_authority(tmp_path, invalid):
    pf, args = isolated(tmp_path)
    before = snapshot(pf)
    new = args["proposed"]
    if invalid in {"missing", "same", "alias", "invalid_digest"}:
        digest = {"missing": None, "same": "a" * 64, "alias": "sha256:" + "A" * 64,
                  "invalid_digest": "bogus"}[invalid]
        new = new.model_copy(update={"source": new.source.model_copy(update={"artifact_digest": digest})})
    elif invalid in {"finding_id", "tool_version"}:
        new = new.model_copy(update={"source": new.source.model_copy(update={invalid: "different"})})
    else:
        replacement = {"priority": "low", "labels": ("other",), "files": ("changed.py",),
                       "evidence_refs": ("docs/other.md",), "acceptance_criteria": ("B", "A")}
        new = new.model_copy(update={invalid: replacement.get(invalid, "other")})
    with pytest.raises(ValueError):
        rebind_artifact(pf, **{**args, "proposed": new}, authorize=lambda _: pytest.fail())
    assert snapshot(pf) == before


@pytest.mark.parametrize("decision", [None, False, 1, {"authorized": True}])
def test_authority_is_external_and_requires_an_explicit_positive_decision(tmp_path, decision):
    pf, args = isolated(tmp_path)
    before = snapshot(pf)
    with pytest.raises(PermissionError):
        rebind_artifact(pf, **args, authorize=lambda _: decision)
    assert snapshot(pf) == before


@pytest.mark.parametrize("field", ["expected_store_identity", "repository", "actor",
                                   "expected_updated_at", "ticket_id"])
def test_require_owner_target_and_revision(tmp_path, field):
    pf, args = isolated(tmp_path)
    args[field] = "different/owner" if field == "repository" else ""
    before = snapshot(pf)
    with pytest.raises(ValueError):
        rebind_artifact(pf, **args, authorize=lambda _: pytest.fail())
    assert snapshot(pf) == before


@pytest.mark.parametrize("condition", [
    "criteria", "source", "text", "owner", "conflict", "duplicate", "label", "unrecorded",
])
def test_inconsistent_native_record_never_reaches_authority(tmp_path, condition):
    pf, args = isolated(tmp_path)
    ticket = pf.get_ticket(args["ticket_id"])
    if condition == "duplicate":
        pf.create_ticket("Another observation", source=ticket.source)
    else:
        source = ticket.source.model_dump(mode="json")
        source["context"]["proposal_hash"] = "0" * 64
        updates = {
            "criteria": {"acceptance_criteria": ["B", "A"]},
            "source": {"source": source}, "text": {"description": "Changed."},
            "owner": {"sync": {"github": {"repository": "other/repo"}}},
            "conflict": {"sync": {"github": {"repository": OWNER},
                                  "mirror": {"repository": "another/service"}}},
            "label": {"labels": ["dedupe:scope:other"]},
            "unrecorded": {"source": args["proposed"].to_ticket_kwargs()["source"]},
        }
        pf.update_ticket(ticket.id, **updates[condition])
        args["expected_updated_at"] = pf.get_ticket(ticket.id).updated_at.isoformat()
    before = snapshot(pf)
    with pytest.raises(ValueError):
        rebind_artifact(pf, **args, authorize=lambda _: pytest.fail())
    assert snapshot(pf) == before


@pytest.mark.parametrize("race", ["content", "evidence", "duplicate", "owner", "client"])
def test_recheck_binding_after_authority(tmp_path, race):
    pf, args = isolated(tmp_path)
    other = Planfile(str(tmp_path))
    tid = args["ticket_id"]

    def authorize(subject):
        if race == "content":
            other.update_ticket(tid, title="intervening edit")
        elif race == "evidence":
            other.append_ticket_evidence(
                tid, idempotency_key="sample", collection="checks",
                evidence={"sample": "observed"}, actor="reviewer", reason="independent observation",
            )
        elif race == "duplicate":
            other.create_ticket("duplicate", source=other.get_ticket(tid).source)
        elif race == "owner":
            (other.store.base_dir / "integrations.oql.planfile.yaml").write_text(
                "integrations:\n  github:\n    repo: another/owner\n"
            )
        else:
            pf.store = Planfile(str(tmp_path / "elsewhere")).store
        return True

    error = TicketUpdatedAtConflictError if race in {"content", "evidence"} else ValueError
    with pytest.raises(error):
        rebind_artifact(pf, **args, authorize=authorize)
    assert other.get_ticket(tid).source.context["artifact_digest"] == "a" * 64


def test_stale_cas_fails_before_requesting_authority(tmp_path):
    pf, args = isolated(tmp_path)
    args["expected_updated_at"] = datetime(2001, 1, 1, tzinfo=timezone.utc).isoformat()
    with pytest.raises(TicketUpdatedAtConflictError):
        rebind_artifact(pf, **args, authorize=lambda _: pytest.fail())


@pytest.mark.parametrize("sharded", [False, True])
def test_existing_history_and_pending_completion_survive(tmp_path, sharded):
    pf, args = isolated(tmp_path, sharded=sharded, done=True)
    tid = args["ticket_id"]
    history = [{"action": "check", "sequence": n} for n in range(210)]
    pf.update_ticket(tid, history=history)
    args["expected_updated_at"] = pf.get_ticket(tid).updated_at.isoformat()
    queue = RetryQueue(pf.store.base_dir)
    pending = queue.entries(tid)
    assert pending
    _, changed = rebind_artifact(pf, **args, authorize=lambda _: True)
    assert changed and snapshot(pf)[0]["history"][:-1] == history
    assert queue.entries(tid) == pending


@pytest.mark.parametrize("sharded", [False, True])
def test_concurrent_rebind_has_one_effect(tmp_path, sharded):
    pf, args = isolated(tmp_path, sharded=sharded)
    before, = snapshot(pf)
    ready = Barrier(2, timeout=10)

    def authorize(_):
        ready.wait()
        return True

    def apply(client):
        return rebind_artifact(client, **args, authorize=authorize)[1]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(apply, (pf, Planfile(str(tmp_path))))) == [False, True]
    after, = snapshot(Planfile(str(tmp_path)))
    assert after["history"][:-1] == before.get("history", [])
