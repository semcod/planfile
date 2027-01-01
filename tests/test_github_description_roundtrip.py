"""Exercise actual provider projection and durable outbound retries together."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from planfile.core.store import Store
from planfile.sync.github import GitHubBackend
from planfile.sync.operations import sync_from_external
from planfile.sync.outbound import OutboundSyncError, _verify_remote_readback, sync_to_external

START = GitHubBackend.DESCRIPTION_START
END = GitHubBackend.DESCRIPTION_END


class Issue(SimpleNamespace):
    def __init__(self, body="human evidence  \n", number=42):
        super().__init__(body=body, number=number, title="remote title", state="open",
                         html_url=f"https://github.com/owner/repo/issues/{number}",
                         labels=[], pull_request=None, edits=[], ignore_body=False)

    def edit(self, **fields):
        self.edits.append(fields)
        for key, value in fields.items():
            if key != "body" or not self.ignore_body:
                setattr(self, key, value)

    def set_labels(self, *labels):
        self.labels = list(labels)


class Repo:
    full_name = "owner/repo"

    def __init__(self, issue):
        self.issue = issue
        self.created = []
        self.missing = False

    def get_issue(self, number):
        if self.missing:
            raise RuntimeError("404 Not Found")
        assert number == self.issue.number
        return self.issue

    def get_issues(self, **kwargs):
        return [self.issue] if self.issue else []

    def get_labels(self):
        return []

    def create_label(self, **kwargs):
        pass

    def create_issue(self, **fields):
        self.created.append(fields)
        self.issue = Issue(fields["body"])
        self.issue.title = fields["title"]
        return self.issue


def backend(tmp_path, issue=None):
    result = GitHubBackend.__new__(GitHubBackend)
    result.config = {"repo": "owner/repo", "cache_dir": str(tmp_path / "cache")}
    result.repo = Repo(issue)
    result._mutation_interval = 0
    result._last_mutation_at = 0
    return result


def publication(tmp_path):
    issue = Issue()
    provider = backend(tmp_path, issue)
    store = Store(tmp_path)
    store.init()
    ticket = {"id": "PLF-1", "name": "local title", "description": "accepted plan",
              "status": "open", "sync": {"github": {"id": "42", "repository": "owner/repo"}}}
    return provider, issue, store, ticket


def test_repeated_roundtrips_project_only_owned_text_and_preserve_outside_bytes(tmp_path):
    issue = Issue()
    provider = backend(tmp_path, issue)
    provider.update_ticket("42", body="accepted plan")
    issue.body += "\n\nhuman decision  \n"
    expected = issue.body
    for _ in range(4):
        remote = provider.get_ticket("42")
        assert remote.description == "accepted plan"
        provider.update_ticket("42", body=remote.description)
    assert issue.body == expected
    assert issue.body.count(START) == 1
    assert len(issue.edits) == 1


def test_legacy_unmarked_imports_remain_explicit(tmp_path):
    issue = Issue("legacy human body  \n")
    assert backend(tmp_path, issue).get_ticket("42").description == issue.body


@pytest.mark.parametrize("suffix", ["", "  \r\n"])
def test_legacy_identity_echo_allows_state_only_and_never_copies_the_body(tmp_path, suffix):
    marker = "<!-- planfile:deduplication-key=owner/repo:1234567890abcdef:PLF-1 -->"
    original = f"{marker}\nPlanfile `PLF-1` · `open` · `normal`\n\nTracking only.{suffix}"
    issue = Issue(original)
    provider = backend(tmp_path, issue)

    for _ in range(3):
        imported = provider.get_ticket("42").description
        assert imported == original
        provider.update_ticket("42", body=imported.strip(), status="closed")

    assert issue.body == original
    assert issue.edits == [{"state": "closed"}]
    assert issue.body.count(marker) == 1


@pytest.mark.parametrize(
    "drift", ["evidence", "identity", "removed", "duplicate", "managed", "after"]
)
def test_conflicting_legacy_identity_echo_is_refused_before_any_mutation(tmp_path, drift):
    marker = "<!-- planfile:deduplication-key=owner/repo:1234567890abcdef:PLF-1 -->"
    issue = Issue(f"{marker}\noriginal")
    provider = backend(tmp_path, issue)
    imported = provider.get_ticket("42").description
    if drift == "evidence":
        issue.body += "\nnew human evidence"
    elif drift == "identity":
        issue.body = issue.body.replace("PLF-1", "PLF-2")
    elif drift == "removed":
        issue.body = "identity removed by the owner"
    elif drift == "duplicate":
        issue.body += "\n" + marker
        imported = issue.body
    elif drift == "managed":
        issue.body = GitHubBackend._merge_description(issue.body, "a different description")
    else:
        issue.body = GitHubBackend._merge_description(None, "new plan") + "\n" + marker
    before = issue.body

    with pytest.raises(ValueError, match="description_identity_conflict"):
        provider.update_ticket("42", body=imported, status="closed", labels=["change"])

    assert issue.body == before
    assert issue.state == "open" and issue.labels == [] and issue.edits == []


def repeated_identity(key="PLF-1", plan="accepted plan", outside="PLF-1"):
    marker = "<!-- planfile:deduplication-key=owner/repo:1234567890abcdef:{} -->"
    described = f"{marker.format(key)}\n{plan}"
    return described, f"{marker.format(outside)}\n\n{START}\n{described}\n{END}\n\nhuman decision  \n"


def test_repeated_own_identity_is_removed_and_everything_else_is_kept(tmp_path):
    described, body = repeated_identity()
    issue = Issue(body)
    provider = backend(tmp_path, issue)
    assert provider.get_ticket("42").description == "accepted plan"
    for _ in range(3):
        provider.update_ticket("42", body=described, status="closed")

    assert issue.body == body.replace(described, "accepted plan")
    assert len([edit for edit in issue.edits if "body" in edit]) == 1
    assert issue.state == "closed"


@pytest.mark.parametrize("described, body", [
    (repeated_identity(plan="another plan")[0], repeated_identity()[1]),
    (repeated_identity(key="PLF-2")[0], repeated_identity()[1]),
    (repeated_identity(key="PLF-2")[0], repeated_identity(key="PLF-2")[1]),
], ids=["text", "ticket-identity", "section-identity"])
def test_repeated_identity_with_any_other_difference_is_refused(tmp_path, described, body):
    issue = Issue(body)
    with pytest.raises(ValueError, match="description_identity_conflict"):
        backend(tmp_path, issue).update_ticket("42", body=described, status="closed")
    assert issue.body == body and issue.edits == []


def test_echo_does_not_prevent_later_owned_text_or_human_edits(tmp_path):
    marker = "<!-- planfile:deduplication-key=owner/repo:1234567890abcdef:PLF-1 -->"
    original = f"{marker}\ninitial note"
    issue = Issue(original)
    provider = backend(tmp_path, issue)
    provider.update_ticket("42", body=provider.get_ticket("42").description)
    assert issue.edits == []
    provider.update_ticket("42", body="local plan")
    issue.body += "\nexternal evidence"
    provider.update_ticket("42", body="next plan")

    assert issue.body == f"{original}\n\n{START}\nnext plan\n{END}\nexternal evidence"
    assert provider.get_ticket("42").description == "next plan"
    assert len(issue.edits) == 2


@pytest.mark.parametrize("sections", [1, 2])
def test_outbound_accepts_the_readback_without_the_repeated_own_identity(tmp_path, sections):
    provider, issue, store, ticket = publication(tmp_path)
    described, body = repeated_identity()
    marker = described.splitlines()[0]
    ticket["description"] = "\n".join([described] * sections)
    issue.body = body.replace(described, ticket["description"])
    first = sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    repeat = sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")

    assert first.succeeded == ("PLF-1",)
    assert repeat.failed == ()
    assert issue.body.count(marker) == 1
    assert issue.body.endswith("human decision  \n")
    assert len([edit for edit in issue.edits if "body" in edit]) == 1


@pytest.mark.parametrize("key, plan", [("PLF-2", "accepted plan"), ("PLF-11", "accepted plan"), ("PLF-1", "another plan")])
def test_readback_refuses_another_identity_or_text(tmp_path, key, plan):
    provider, issue, _, ticket = publication(tmp_path)
    issue.body = repeated_identity()[1]
    ticket["description"] = repeated_identity(key=key, plan=plan)[0]
    with pytest.raises(RuntimeError, match="sync_readback_description_mismatch"):
        _verify_remote_readback(provider, ticket, "PLF-1", "github", "42", check_title=False)


def test_outbound_receipt_reuses_the_unmodified_legacy_identity(tmp_path):
    provider, issue, store, ticket = publication(tmp_path)
    marker = "<!-- planfile:deduplication-key=owner/repo:1234567890abcdef:PLF-1 -->"
    issue.body = original = f"{marker}\nlegacy note  \n"
    ticket.update(description=provider.get_ticket("42").description, status="done")
    first = sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    repeat = sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")

    assert first.updated == ("PLF-1",)
    assert repeat.reused == ("PLF-1",)
    assert issue.body == original
    assert issue.edits == [{"state": "closed"}]
    assert provider.repo.created == []


def test_echo_of_an_identity_already_in_the_managed_section_is_idempotent(tmp_path):
    marker = "<!-- planfile:deduplication-key=owner/repo:1234567890abcdef:PLF-1 -->"
    original = GitHubBackend._merge_description("human evidence", f"{marker}\nmanaged text")
    issue = Issue(original)
    provider = backend(tmp_path, issue)

    provider.update_ticket("42", body=provider.get_ticket("42").description)

    assert issue.body == original
    assert issue.edits == []


def test_empty_clears_owned_description_and_none_leaves_it_unchanged(tmp_path):
    provider, issue, store, ticket = publication(tmp_path)
    sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    ticket.update(description="", body="stale legacy alias")
    sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert provider.get_ticket("42").description == ""
    assert "stale legacy alias" not in issue.body
    assert issue.body.startswith("human evidence  \n")
    expected = issue.body
    provider.update_ticket("42", body=None)
    assert issue.body == expected


@pytest.mark.parametrize("body", [START, END, END + START, START + START + END,
                                       START + END + END, START + END + START + END])
def test_ambiguous_markers_fail_reads_and_updates_before_mutation(tmp_path, body):
    issue = Issue(body)
    provider = backend(tmp_path, issue)
    with pytest.raises(ValueError, match="description_markers_ambiguous"):
        provider.get_ticket("42")
    with pytest.raises(ValueError, match="description_markers_ambiguous"):
        provider.update_ticket("42", body="new plan", status="closed", labels=[])
    assert issue.edits == []
    assert issue.body == body
    assert issue.state == "open"


@pytest.mark.parametrize("marker", [START, END])
def test_reserved_local_markers_fail_before_create_or_update(tmp_path, marker):
    issue = Issue()
    provider = backend(tmp_path, issue)
    with pytest.raises(ValueError, match="contains_reserved_marker"):
        provider.create_ticket({"name": "test", "description": marker})
    with pytest.raises(ValueError, match="contains_reserved_marker"):
        provider.update_ticket("42", body=marker)
    assert provider.repo.created == []
    assert issue.edits == []


@pytest.mark.parametrize("description", ["accepted plan", ""])
def test_managed_create_and_marker_recovery_preserve_one_region_and_payload(tmp_path, description):
    provider = backend(tmp_path)
    payload = {"name": "test", "description": description,
               "metadata": {"planfile_id": "store:PLF-1"}}
    original = deepcopy(payload)
    reference = provider.create_ticket(payload)
    assert payload == original
    issue = provider.repo.issue
    issue.body += "\nhuman recovery evidence"
    expected = issue.body
    recovered = provider.create_ticket(payload)
    assert recovered.id == reference.id
    assert len(provider.repo.created) == 1
    assert issue.body == expected
    assert issue.body.count(START) == 1
    assert provider.get_ticket(reference.id).description == description
    assert issue.body.index("planfile:deduplication-key=") < issue.body.index(START)
    changed = {**payload, "description": "changed accepted plan"}
    assert provider.create_ticket(changed).id == reference.id
    assert provider.get_ticket(reference.id).description == "changed accepted plan"
    assert issue.body.endswith("human recovery evidence")
    assert len(provider.repo.created) == 1


def test_ambiguous_marker_match_never_creates_or_changes_lifecycle(tmp_path):
    issue = Issue("<!-- planfile:deduplication-key=owner/repo:PLF-1 -->\n" + START)
    provider = backend(tmp_path, issue)
    with pytest.raises(ValueError, match="markers_ambiguous"):
        provider.create_ticket({"name": "test", "description": "accepted plan", "status": "closed",
                                "metadata": {"planfile_id": "PLF-1"}})
    assert issue.edits == []
    assert issue.state == "open"
    assert provider.repo.created == []


def test_receipt_reuse_verifies_owned_text_and_repairs_same_issue(tmp_path):
    provider, issue, store, ticket = publication(tmp_path)
    sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    issue.body += "\nnew human evidence"
    edits = len(issue.edits)
    reused = sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert reused.reused == ("PLF-1",)
    assert len(issue.edits) == edits
    issue.body = issue.body.replace("accepted plan", "remote drift")
    repaired = sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert repaired.updated == ("PLF-1",)
    assert provider.get_ticket("42").description == "accepted plan"
    assert issue.body.endswith("new human evidence")
    assert provider.repo.created == []


def test_ignored_provider_edit_is_failed_and_retry_keeps_identity(tmp_path):
    provider, issue, store, ticket = publication(tmp_path)
    issue.ignore_body = True
    with pytest.raises(OutboundSyncError) as error:
        sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert error.value.result.failed == ("PLF-1",)
    issue.ignore_body = False
    repaired = sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert repaired.succeeded == ("PLF-1",)
    assert ticket["sync"]["github"]["id"] == "42"
    assert provider.repo.created == []


def test_missing_mapped_issue_without_receipt_never_creates_or_remaps(tmp_path):
    provider, issue, store, ticket = publication(tmp_path)
    provider.repo.missing = True
    with pytest.raises(OutboundSyncError):
        sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert ticket["sync"]["github"]["id"] == "42"
    assert provider.repo.created == []


def test_wrong_repository_binding_fails_before_mutation(tmp_path):
    provider, issue, store, ticket = publication(tmp_path)
    ticket["sync"]["github"]["repository"] = "other/repo"
    with pytest.raises(OutboundSyncError):
        sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert issue.edits == []
    assert provider.repo.created == []


def test_transparent_proxy_retains_description_readback_contract(tmp_path):
    provider, issue, store, ticket = publication(tmp_path)

    class Proxy:
        def __getattr__(self, name):
            return getattr(provider, name)

    issue.ignore_body = True
    with pytest.raises(OutboundSyncError):
        sync_to_external(Proxy(), [("PLF-1", ticket)], False, store, "github")


@pytest.mark.parametrize("sharded", [False, True])
def test_real_sdk_roundtrip_keeps_description_and_concurrency_guards(tmp_path, sharded):
    from planfile.core.store import Ticket, TicketUpdatedAtConflictError

    store = Store(tmp_path)
    store.init()
    store.create_ticket(Ticket(id="PLF-001", name="local", description="accepted plan",
                               status="open", sprint="backlog", integration=["github"],
                               sync={"github": {"id": "42", "repository": "owner/repo"}}))
    if sharded:
        store.migrate_to_sharded_yaml()
    desired = store.get_ticket("PLF-001").description
    issue = Issue(GitHubBackend._merge_description("human evidence", desired))
    provider = backend(tmp_path, issue)
    sync_from_external(provider, store, False, "github", ticket_ids=["PLF-001"])
    before = store.get_ticket("PLF-001")
    assert before.description == desired
    issue.body += "\nnew human discussion"
    sync_from_external(provider, store, False, "github", ticket_ids=["PLF-001"])
    assert store.get_ticket("PLF-001").model_dump(mode="json") == before.model_dump(mode="json")
    issue.body = provider._merge_description(issue.body, "remote accepted edit")
    sync_from_external(provider, store, False, "github", ticket_ids=["PLF-001"])
    with pytest.raises(TicketUpdatedAtConflictError):
        store.update_ticket("PLF-001", expected_updated_at=before.updated_at, description="stale writer")
    assert store.get_ticket("PLF-001").description == "remote accepted edit"
    store.update_ticket("PLF-001", status="in_progress", execution={
        "state": "running", "assigned_to": "other", "lease_expires_at": "2099-01-01T00:00:00Z"})
    before = store.get_ticket("PLF-001").model_dump(mode="json")
    issue.state = "closed"
    issue.state_reason = "completed"
    with pytest.raises(ValueError, match="execution_reconciliation"):
        sync_from_external(provider, store, False, "github", ticket_ids=["PLF-001"])
    assert store.get_ticket("PLF-001").model_dump(mode="json") == before


@pytest.mark.parametrize("identity", [
    "owner/repo:1234567890abcdef:PLF-99",
    "external-key-42",
    "imported/adapter/v1#previous",
])
def test_imported_identity_uses_provider_evidence_and_reuses_receipt(tmp_path, identity):
    provider, issue, store, ticket = publication(tmp_path)
    marker = f"<!-- planfile:deduplication-key={identity} -->"
    ticket["id"] = "GITHUB-42"
    ticket["description"] = f"{marker}\naccepted plan"
    issue.body = f"{marker}\n\n{START}\n{ticket['description']}\n{END}\n\nhuman decision  \n"
    original = deepcopy(ticket)
    first = sync_to_external(provider, [(ticket["id"], ticket)], False, store, "github")
    repeat = sync_to_external(provider, [(ticket["id"], ticket)], False, store, "github")

    assert first.updated == repeat.reused == ("GITHUB-42",)
    assert ticket["description"] == original["description"]
    assert issue.body == f"{marker}\n\n{START}\naccepted plan\n{END}\n\nhuman decision  \n"
    assert issue.edits == [{"body": issue.body}]
    assert provider.repo.created == []


@pytest.mark.parametrize("change", [
    "absent", "another-store", "another-repo", "ambiguous", "mixed",
    "uncorrected", "no-section", "another-text", "missing-observation",
])
def test_only_canonical_external_identity_proves_the_projection(tmp_path, change):
    provider, issue, _, ticket = publication(tmp_path)
    desired, _ = repeated_identity()
    ticket["description"] = desired
    marker, text = desired.splitlines()
    outside = {
        "absent": "",
        "another-store": marker.replace("1234567890abcdef", "fedcba0987654321"),
        "another-repo": marker.replace("owner/repo", "other/repo"),
        "ambiguous": f"{marker}\n{marker}",
        "mixed": f"{marker}\n{marker.replace('PLF-1', 'PLF-2')}",
    }.get(change, marker)
    owned = {"uncorrected": desired, "another-text": "other"}.get(change, text)
    issue.body = f"{outside}\n{START}\n{owned}\n{END}"
    if change == "no-section":
        issue.body = text
    if change == "missing-observation":
        observed = provider.get_ticket("42")
        observed.metadata.clear()
        provider.get_ticket = lambda _: observed
    with pytest.raises(RuntimeError, match="sync_readback_description_mismatch"):
        _verify_remote_readback(provider, ticket, "PLF-1", "github", "42", check_title=False)


def test_refuse_duplicate_external_identity_before_editing_any_field(tmp_path):
    provider, issue, _, ticket = publication(tmp_path)
    desired, body = repeated_identity()
    issue.body = f"{desired.splitlines()[0]}\n{body}"
    with pytest.raises(ValueError, match="description_identity_conflict"):
        provider.update_ticket("42", body=desired, status="closed", labels=["change"])
    assert not issue.edits and not issue.labels and issue.state == ticket["status"]


def test_other_providers_do_not_strip_ticket_markers(tmp_path):
    _, _, _, ticket = publication(tmp_path)
    ticket["description"] = repeated_identity()[0]
    other = SimpleNamespace(
        _managed_description_projection=True,
        config={},
        get_ticket=lambda _: {"id": "42", "description": "accepted plan"},
    )
    with pytest.raises(RuntimeError, match="sync_readback_description_mismatch"):
        _verify_remote_readback(other, ticket, "PLF-1", "custom", "42", check_title=False)


@pytest.mark.parametrize("node", [None, "another-node"])
def test_bound_node_matches_before_writing_and_during_readback(tmp_path, node):
    provider, issue, store, ticket = publication(tmp_path)
    ticket["sync"]["github"]["node_id"] = "expected-node"
    issue.node_id = node
    issue.body = f"{START}\naccepted plan\n{END}"
    with pytest.raises(RuntimeError, match="node_mismatch"):
        _verify_remote_readback(provider, ticket, "PLF-1", "github", "42", check_title=False)
    ticket["status"] = "done"
    with pytest.raises(OutboundSyncError):
        sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert issue.edits == [] and issue.state == "open" and not provider.repo.created


def test_reused_receipt_checks_the_bound_node_again(tmp_path):
    provider, issue, store, ticket = publication(tmp_path)
    issue.raw_data = {"node_id": "expected-node"}
    ticket["sync"]["github"]["node"] = "expected-node"
    pairs = [("PLF-1", ticket)]
    first = sync_to_external(provider, pairs, False, store, "github")
    assert first.succeeded == ("PLF-1",)
    edits = deepcopy(issue.edits)
    issue.raw_data["node_id"] = "another-node"
    with pytest.raises(OutboundSyncError):
        sync_to_external(provider, pairs, False, store, "github")
    assert issue.edits == edits and not provider.repo.created


@pytest.mark.parametrize("kind", ["workspace", "ambiguous", "untyped"])
def test_tracking_or_untyped_observations_cannot_justify_an_echo(tmp_path, kind):
    provider, issue, _, ticket = publication(tmp_path)
    described, body = repeated_identity()
    issue.body = body.replace(described, "accepted plan")
    ticket["description"] = described
    observed = provider.get_ticket("42")
    if kind == "untyped":
        observed = observed.model_dump()
    else:
        observed.metadata["workspace_tracking"] = kind
    provider.get_ticket = lambda _: observed
    with pytest.raises(RuntimeError, match="sync_readback_description_mismatch"):
        _verify_remote_readback(provider, ticket, "PLF-1", "github", "42", check_title=False)


@pytest.mark.parametrize("node", ["", " ", None, 42, "different"])
def test_bad_node_binding_cannot_trigger_a_write(tmp_path, node):
    provider, issue, store, ticket = publication(tmp_path)
    issue.node_id = "expected"
    ticket["sync"]["github"].update(node="expected", node_id=node)
    with pytest.raises(OutboundSyncError):
        sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert issue.edits == []


@pytest.mark.parametrize("with_id", [False, True])
def test_node_cannot_be_ignored_when_the_mapping_or_guard_is_missing(tmp_path, with_id):
    provider, issue, store, ticket = publication(tmp_path)
    if not with_id:
        ticket["sync"]["github"].pop("id")
    ticket["sync"]["github"]["node_id"] = "bound"
    provider.bind_issue_node = None
    with pytest.raises(OutboundSyncError):
        sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert not issue.edits and not provider.repo.created


def test_node_guard_does_not_leak_into_later_updates(tmp_path):
    provider, issue, store, ticket = publication(tmp_path)
    ticket["sync"]["github"]["node"] = "expected"
    with pytest.raises(OutboundSyncError):
        sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert not issue.edits
    provider.update_ticket("42", body="separate unbound edit")
    assert len(issue.edits) == 1


@pytest.mark.parametrize("url", ["", "https://github.com/owner/repo/issues/43",
                                  "https://github.com/other/repo/issues/42"])
def test_echo_cannot_rely_on_a_missing_or_mismatched_issue_url(tmp_path, url):
    provider, issue, store, ticket = publication(tmp_path)
    desired, issue.body = repeated_identity()
    issue.html_url = url
    ticket["description"] = desired
    with pytest.raises(OutboundSyncError):
        sync_to_external(provider, [("PLF-1", ticket)], False, store, "github")
    assert issue.edits == []
    issue.body = issue.body.replace(desired, "accepted plan")
    with pytest.raises((ValueError, RuntimeError)):
        _verify_remote_readback(provider, ticket, "PLF-1", "github", "42", check_title=False)


def test_empty_marker_is_never_an_identity(tmp_path):
    provider, issue, _, ticket = publication(tmp_path)
    marker = "<!-- planfile:deduplication-key=  -->"
    issue.body = f"{marker}\n{START}\naccepted plan\n{END}"
    ticket["description"] = f"{marker}\naccepted plan"
    with pytest.raises(RuntimeError, match="sync_readback_description_mismatch"):
        _verify_remote_readback(provider, ticket, "PLF-1", "github", "42", check_title=False)
