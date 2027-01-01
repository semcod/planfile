"""Protect workspace projections at repository sync boundaries, without network I/O."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from planfile.core.store import Store, Ticket
from planfile.sync.github import GitHubBackend
from planfile.sync.operations import _process_external_ticket, sync_from_external
from planfile.sync.outbound import sync_to_external
from planfile.sync.workspace import link, projection

REPO = "example/library"
STORE = "0123456789abcdef"
TICKET = "PLF-123"
MARKER = f"<!-- planfile:deduplication-key={REPO}:{STORE}:{TICKET} -->"
TRACKING = projection(TICKET, {"status": "open", "priority": "high"}, MARKER)
TITLE, BODY = TRACKING["title"], TRACKING["body"]
ADVICE = "\n\n**Ticket impact radar (advisory)**\n\n- Complexity: M"
MIRROR = BODY + ADVICE
ECHO = GitHubBackend._merge_description(BODY, MIRROR)


def provider(tmp_path, body=BODY, title=TITLE):
    issue = SimpleNamespace(
        title=title,
        body=body,
        state="open",
        labels=[],
        number=42,
        pull_request=None,
        html_url=link(REPO, 42)["url"],
        edit=Mock(),
        set_labels=Mock(),
    )
    client = GitHubBackend.__new__(GitHubBackend)
    client.config = {"repo": REPO, "cache_dir": str(tmp_path / "cache")}
    client.repo = SimpleNamespace(
        full_name=REPO,
        get_issue=Mock(return_value=issue),
        get_issues=Mock(return_value=[issue]),
        get_labels=Mock(return_value=[]),
        create_label=Mock(),
        create_issue=Mock(),
    )
    client._mutation_interval = client._last_mutation_at = 0
    return client, issue


def no_writes(client, issue):
    client.repo.create_label.assert_not_called()
    client.repo.create_issue.assert_not_called()
    issue.edit.assert_not_called()
    issue.set_labels.assert_not_called()


@pytest.mark.parametrize("body", [BODY, ECHO])
@pytest.mark.parametrize("sharded", [False, True])
def test_two_rounds_leave_workspace_issue_and_existing_mirror_untouched(tmp_path, body, sharded):
    client, issue = provider(tmp_path, body)
    store = Store(tmp_path)
    store.init()
    if sharded:
        store.migrate_to_sharded_yaml()
    for _ in range(2):
        sync_from_external(client, store, False, "github", incremental_since=False)
        assert store.get_ticket("GITHUB-42") is None
        assert store.get_ticket(TICKET) is None

    mirror = Ticket(
        id="GITHUB-42",
        name=TITLE,
        status="open",
        sprint="backlog",
        description=MIRROR,
        priority="normal",
        integration=["github"],
        sync={"github": link(REPO, 42)},
    )
    store.create_ticket(mirror)
    before = store.get_ticket(mirror.id).model_dump()
    client.preflight = Mock()
    for _ in range(2):
        sync_from_external(client, store, False, "github", ticket_ids=[mirror.id])
        record = store.get_ticket(mirror.id).model_dump()
        assert record == before
        result = sync_to_external(client, [(mirror.id, record)], False, store, "github")
        assert result.skipped == (mirror.id,)
        assert not result.succeeded and not result.failed and not result.updated
        assert store.get_ticket(mirror.id).model_dump() == before
    client.preflight.assert_not_called()
    no_writes(client, issue)


@pytest.mark.parametrize(
    "body",
    [
        BODY,
        ECHO,
        BODY + "\n\nHuman follow-up",
        BODY.replace(REPO, "other/library"),
        BODY.replace(STORE, "invalid"),
        BODY.replace("PLF-123", "PLF-124", 1),
        BODY + "\n" + MARKER.replace(STORE, "fedcba9876543210"),
    ],
)
def test_live_issue_is_protected_before_any_edits_even_if_the_local_body_drifted(tmp_path, body):
    client, issue = provider(tmp_path, body)
    with pytest.raises(ValueError, match="sync_github_workspace_tracking"):
        client.update_ticket(
            "42",
            body="stale copy",
            status="done",
            assignee="example",
            labels=["managed"],
            priority="normal",
        )
    no_writes(client, issue)


def test_durable_create_match_cannot_close_a_workspace_issue(tmp_path):
    client, issue = provider(tmp_path)
    client._find_issue_by_markers = Mock(return_value=issue)
    with pytest.raises(ValueError, match="sync_github_workspace_tracking"):
        client.create_ticket({"name": "retired local mapping", "status": "done"})
    no_writes(client, issue)


def test_ordinary_issue_with_another_store_marker_still_imports(tmp_path):
    client, issue = provider(tmp_path, MARKER + "\nA human report.", "Example report")
    store = Store(tmp_path)
    store.init()
    sync_from_external(client, store, False, "github", incremental_since=False)
    assert store.get_ticket("GITHUB-42").name == issue.title
    no_writes(client, issue)


def test_non_github_backend_does_not_apply_the_workspace_rule():
    state = SimpleNamespace(repository=REPO, get_local_id=Mock(return_value=None))
    ticket = {"id": "42", "name": TITLE, "description": BODY, "status": "open"}
    local = {}
    counts = _process_external_ticket(deepcopy(ticket), {}, local, state, "gitlab", True, 0, 0)
    assert counts == (0, 0)  # Dry runs do not increment the import counter.
    state.get_local_id.assert_called_once_with("42")


def test_mixed_dry_run_omits_only_the_workspace_mirror(tmp_path):
    client, issue = provider(tmp_path)
    store = Store(tmp_path)
    store.init()
    protected = {"name": TITLE, "description": MIRROR, "status": "open"}
    ordinary = {"name": "Ordinary", "description": MARKER + "\nUser text", "status": "open"}
    for rows in (
        [("GITHUB-42", protected), ("PLF-7", ordinary)],
        [("PLF-7", ordinary), ("GITHUB-42", protected)],
    ):
        result = sync_to_external(client, rows, True, store, "github")
        assert result.planned == ("PLF-7",)
        assert result.skipped == ("GITHUB-42",)
    no_writes(client, issue)


def test_outer_workspace_identity_survives_managed_description_extraction(tmp_path):
    client, issue = provider(tmp_path, GitHubBackend._merge_description(BODY, "human text"))
    remote = client.get_ticket("42")
    assert remote.description == "human text"
    assert remote.metadata["workspace_tracking"] == "ambiguous"
    state = SimpleNamespace(repository=REPO, get_local_id=Mock(return_value=None))
    assert _process_external_ticket(remote, {}, {}, state, "github", False, 2, 3) == (2, 3)
    state.get_local_id.assert_not_called()
    no_writes(client, issue)


def test_workspace_creation_refused_before_template_and_label_processing(tmp_path):
    client, issue = provider(tmp_path)
    client.preflight = Mock()
    with pytest.raises(ValueError, match="sync_github_workspace_tracking"):
        client.create_ticket({"name": TITLE, "description": MIRROR, "priority": "low"})
    no_writes(client, issue)


def test_recognize_the_projection_but_never_infer_a_store_from_the_ticket_number():
    from planfile.sync.workspace import ACTIVE, TERMINAL
    from planfile.sync.workspace_tracking import tracking_kind

    for status in ACTIVE | TERMINAL:
        for priority in ("critical", "high", "normal", "low"):
            expected = projection(TICKET, {"status": status, "priority": priority}, MARKER)
            assert tracking_kind(REPO, expected["title"], expected["body"]) == "workspace"
    assert tracking_kind(REPO.upper(), TITLE, BODY.replace("\n", "\r\n")) == "workspace"
    assert tracking_kind("different/repo", TITLE, BODY) == "ambiguous"
    assert tracking_kind(REPO, TITLE, BODY.replace(STORE, "unknown")) == "ambiguous"
    assert tracking_kind(REPO, TITLE, ECHO) == "ambiguous"
    assert tracking_kind(REPO, TITLE, BODY.replace("PLF-123", "PLF-124", 1)) == "ambiguous"
    assert tracking_kind(REPO, "Example", MARKER + "\nManual description") is None
    assert tracking_kind(REPO, "Example", "Quoted example\n" + BODY) is None
    assert tracking_kind(REPO, TITLE, "Manual description") is None


def test_mixed_publication_only_sends_ordinary_tickets_to_the_provider(tmp_path):
    client, issue = provider(tmp_path, "User report", "Ordinary ticket")
    client.preflight = Mock(wraps=client.preflight)
    store = Store(tmp_path)
    store.init()
    protected = {
        "name": TITLE,
        "description": MIRROR,
        "status": "done",
        "sync": {"github": link(REPO, 17)},
    }
    ordinary = {
        "name": issue.title,
        "status": "open",
        "sync": {"github": link(REPO, 42)},
    }
    rows = [("GITHUB-17", protected), ("PLF-7", ordinary)]
    result = sync_to_external(client, rows, False, store, "github")
    assert result.skipped == ("GITHUB-17",)
    assert result.updated == ("PLF-7",)
    client.preflight.assert_called_once_with([rows[1]])
    assert client.repo.get_issue.call_args_list
    assert {call.args[0] for call in client.repo.get_issue.call_args_list} == {42}
    no_writes(client, issue)
