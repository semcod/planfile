"""ticket-354 / TW-082-12: idempotent admission of analyzer proposal bundles."""

from __future__ import annotations

import json

import pytest

from planfile import Planfile
from planfile.contracts import TicketProposalV1
from planfile.proposals import admit, load_bundle, validate_bundle


@pytest.fixture()
def pf(tmp_path):
    return Planfile(str(tmp_path))


def proposal(digest="a" * 64, *, key="testwins:tw-overlap", pid="testwins:tw-overlap",
             labels=("testwins", "testwins-confirmed"), extra=None, **over):
    payload = {
        "schema": "planfile.ticket-proposal.v1",
        "proposal_id": pid,
        "dedupe_key": key,
        "name": "[TW-TEXT-OVERLAP] Overlap",
        "description": "Observed overlap; confirm intent before a fix.",
        "priority": "normal",
        "source": {"tool": "testwins", "tool_version": "0.4.2",
                   "finding_id": "tw-overlap", "artifact_digest": "sha256:" + digest},
        "labels": list(labels),
        "files": [],
        "acceptance_criteria": ["Reproduce the observation."],
        "evidence_refs": ["testwins-artifact:run/report.json#sha256:" + digest],
    }
    payload.update(over)
    if extra:
        payload.update(extra)
    return payload


# --- idempotency ---------------------------------------------------------

def test_same_bundle_twice_creates_one_ticket(pf):
    first = admit(pf, [proposal()])
    second = admit(pf, [proposal()])
    assert (first["created"], first["reused"]) == (1, 0)
    assert (second["created"], second["reused"]) == (0, 1)
    assert first["receipts"][0]["ticket_id"] == second["receipts"][0]["ticket_id"]
    assert len(pf.list_tickets(sprint="all")) == 1


def test_a_new_artifact_digest_still_reuses_the_same_ticket(pf):
    first = admit(pf, [proposal("a" * 64)])
    second = admit(pf, [proposal("b" * 64)])
    assert second["receipts"][0]["created"] is False
    assert second["receipts"][0]["ticket_id"] == first["receipts"][0]["ticket_id"]
    assert second["receipts"][0]["proposal_hash"] != first["receipts"][0]["proposal_hash"]
    assert len(pf.list_tickets(sprint="all")) == 1


def test_a_different_dedupe_key_creates_a_second_ticket(pf):
    admit(pf, [proposal(key="testwins:tw-one", pid="testwins:tw-one")])
    second = admit(pf, [proposal(key="testwins:tw-two", pid="testwins:tw-two")])
    assert second["created"] == 1
    assert len(pf.list_tickets(sprint="all")) == 2


def test_dedupe_label_is_derived_from_the_key(pf):
    ticket_id = admit(pf, [proposal()])["receipts"][0]["ticket_id"]
    assert "dedupe:testwins:tw-overlap" in pf.get_ticket(ticket_id).labels


# --- review gate ---------------------------------------------------------

def test_default_admission_adds_the_review_label(pf):
    ticket_id = admit(pf, [proposal()])["receipts"][0]["ticket_id"]
    assert "needs-human" in pf.get_ticket(ticket_id).labels


def test_ready_bundle_is_admitted_without_the_review_label(pf):
    result = admit(pf, [proposal()], ready=True)
    assert result["review_required"] is False
    assert "needs-human" not in pf.get_ticket(result["receipts"][0]["ticket_id"]).labels


def test_require_labels_filters_before_any_mutation(pf):
    bundle = [proposal(), proposal(key="other", pid="other", labels=("testwins",))]
    result = admit(pf, bundle, require_labels=["testwins-confirmed"])
    assert result["eligible_total"] == 1
    assert [row["proposal_id"] for row in result["receipts"]] == ["testwins:tw-overlap"]
    assert len(pf.list_tickets(sprint="all")) == 1


# --- fail-closed validation ---------------------------------------------

def test_an_invalid_entry_admits_nothing(pf):
    bundle = [proposal(), proposal(key="bad", pid="bad", priority="urgent")]
    with pytest.raises(ValueError, match=r"proposal\[1\] is invalid"):
        admit(pf, bundle)
    assert pf.list_tickets(sprint="all") == []


def test_authority_bearing_field_is_rejected(pf):
    bundle = [proposal(extra={"executor": "agent"})]
    with pytest.raises(ValueError, match=r"proposal\[0\] is invalid"):
        admit(pf, bundle)
    assert pf.list_tickets(sprint="all") == []


def test_empty_bundle_is_rejected(pf):
    with pytest.raises(ValueError, match="non-empty list"):
        admit(pf, [])


def test_bundle_size_limit_is_enforced(pf):
    with pytest.raises(ValueError, match="exceeds 500"):
        load_bundle([proposal()] * 501)


# --- dry run and pagination ---------------------------------------------

def test_dry_run_mutates_nothing(pf):
    result = admit(pf, [proposal()], dry_run=True)
    assert result["mode"] == "dry-run"
    assert result["selected"] == 1 and result["receipts"] == []
    assert pf.list_tickets(sprint="all") == []


def test_pagination_is_deterministic_and_ordered_by_proposal_id(pf):
    bundle = [proposal(key=f"k-{name}", pid=f"testwins:{name}")
              for name in ("charlie", "alpha", "bravo")]
    first = admit(pf, bundle, limit=2)
    second = admit(pf, bundle, limit=2, offset=2)
    assert [row["proposal_id"] for row in first["receipts"]] == ["testwins:alpha",
                                                                "testwins:bravo"]
    assert first["next_offset"] == 2
    assert [row["proposal_id"] for row in second["receipts"]] == ["testwins:charlie"]
    assert second["next_offset"] is None


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
def test_invalid_pagination_is_rejected(pf, kwargs):
    with pytest.raises(ValueError):
        admit(pf, [proposal()], **kwargs)


# --- bundle sources and hashing -----------------------------------------

def test_bundle_can_be_read_from_a_json_file(tmp_path, pf):
    path = tmp_path / "proposals.json"
    path.write_text(json.dumps([proposal()]), encoding="utf-8")
    assert admit(pf, path)["created"] == 1


def test_proposal_hash_ignores_label_order_and_whitespace():
    left = validate_bundle([proposal(labels=("a", "b"))])[0]
    right = validate_bundle([proposal(labels=("b", "a"))])[0]
    assert left.proposal_hash == right.proposal_hash
    baseline = validate_bundle([proposal()])[0]
    spaced = validate_bundle([proposal(name="  [TW-TEXT-OVERLAP] Overlap  ")])[0]
    assert spaced.proposal_hash == baseline.proposal_hash


def test_receipt_carries_the_contract_identity(pf):
    receipt = admit(pf, [proposal()])["receipts"][0]
    expected = TicketProposalV1.model_validate(proposal())
    assert receipt["proposal_hash"] == expected.proposal_hash
    assert receipt["dedupe_key"] == "testwins:tw-overlap"


def test_ambiguous_live_dedupe_key_is_rejected_without_choosing_oldest(pf):
    first, second = pf.create_tickets_bulk([
        {"name": "first", "labels": ["dedupe:testwins:tw-overlap"]},
        {"name": "second", "labels": ["dedupe:testwins:tw-overlap"]},
    ])
    expected_ids = ",".join(sorted((first.id, second.id)))
    with pytest.raises(ValueError, match=f"ambiguous_dedupe_key:dedupe:testwins:tw-overlap:{expected_ids}"):
        admit(pf, [proposal()])
    assert [t.id for t in pf.list_tickets(sprint="all")] == [first.id, second.id]
