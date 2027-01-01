"""Authenticated GitHub transport for enrolled workspace repositories."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from email.utils import parsedate_to_datetime


class Mismatch(ValueError):
    """The provider result does not match the authorized identity."""


def checked(value, reason):
    if not value:
        raise Mismatch(reason)


class RateLimited(RuntimeError):
    """Only expose public retry hints, never the command, headers or response body."""

    def __init__(self, retry_after_seconds=None, retry_at_unix=None):
        super().__init__("rate_limited")
        self.retry_after_seconds = retry_after_seconds
        self.retry_at_unix = retry_at_unix


_observing = ContextVar("workspace_observing", default=False)


@contextmanager
def observation_headers():
    """Request provider feedback only for the read-only CLI."""
    token = _observing.set(True)
    try:
        yield
    finally:
        _observing.reset(token)


def _observe_response(text):
    text = (text or "").replace("\r\n", "\n")
    while text.startswith("HTTP/"):
        headers, _, text = text.partition("\n\n")
        lines = headers.splitlines()
        status = lines[0].split()[1:2]
        fields = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            fields[name.lower()] = value.strip()
        retry = fields.get("retry-after", "")
        reset = fields.get("x-ratelimit-reset", "")
        if status == ["429"] or (
            status == ["403"] and (retry or fields.get("x-ratelimit-remaining") == "0")
        ):
            seconds = int(retry) if re.fullmatch(r"[0-9]{1,10}", retry) else None
            epoch = int(reset) if re.fullmatch(r"[0-9]{1,12}", reset) else None
            if retry and seconds is None and len(retry) < 80:
                try:
                    when = parsedate_to_datetime(retry)
                    if when.tzinfo:
                        epoch = max(epoch or 0, int(when.timestamp()))
                except (TypeError, ValueError, OverflowError, OSError):
                    pass
            raise RateLimited(seconds, epoch)
    return text


def api(path, payload=None):
    command = ["gh", "api", "--hostname", "github.com", path]
    if payload is not None:
        command += ["--method", "POST", "--input", "-"]
    if _observing.get():
        command.append("--include")
    try:
        result = subprocess.run(
            command,
            input=json.dumps(payload) if payload else None,
            text=True,
            capture_output=True,
            timeout=40,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        if _observing.get():
            _observe_response(exc.stdout)
        raise
    return json.loads(_observe_response(result.stdout) if _observing.get() else result.stdout)


def graphql(query, **variables):
    response = api("graphql", {"query": query, "variables": variables})
    if response.get("errors"):
        if _observing.get() and any(
            isinstance(e, dict) and e.get("type") == "RATE_LIMITED" for e in response["errors"]
        ):
            raise RateLimited()
        raise RuntimeError("incomplete_graphql_response")
    return response["data"]


def view(item):
    state = item["state"].lower()
    reason = item.get("stateReason") or item.get("state_reason")
    if state == "closed":
        state = (reason or "unknown").lower()
    text = json.dumps([item["title"], item["body"] or ""], ensure_ascii=False)
    return {
        "node": item.get("node_id") or item["id"],
        "number": item["number"],
        "state": state,
        "revision": hashlib.sha256(text.encode()).hexdigest(),
        "url": item.get("html_url") or item["url"],
    }


class GitHub:
    def __init__(self, config):
        self.config = config
        self.incoming = []
        self.valid = set()
        self.owner = config["account"]
        checked(api("user")["id"] == self.owner, "account")

    def verify_observation_repository(self, repo):
        """Check only the enrollment, without fetching unrelated issue listings."""
        checked(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo), "repository")
        owner, name = repo.split("/")
        data = graphql(
            "query{viewer{databaseId} "
            f'r0:repository(owner:"{owner}",name:"{name}")'
            "{databaseId nameWithOwner isPrivate isArchived hasIssuesEnabled viewerPermission}}"
        )
        checked(data["viewer"]["databaseId"] == self.owner, "viewer")
        pin = self.config["repositories"][repo]
        observed = data["r0"]
        checked(
            observed
            and observed["databaseId"] == pin["id"]
            and observed["nameWithOwner"] == repo
            and observed["isPrivate"] is pin["private"]
            and not observed.get("isArchived")
            and observed["hasIssuesEnabled"]
            and observed["viewerPermission"] in {"WRITE", "MAINTAIN", "ADMIN"},
            "repository",
        )
        self.valid.add(repo)

    def snapshot(self, requests):
        """One coherent read per group. No use of partial data after transport errors."""
        out = {}
        self.incoming = []
        self.valid.clear()
        for start in range(0, len(requests), 12):
            group = list(requests)[start : start + 12]
            fields = []
            for idx, repo in enumerate(group):
                checked(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo), "repository")
                owner, name = repo.split("/")
                issues = []
                for n in requests[repo]:
                    checked(type(n) is int and n > 0, "number")
                    issues.append(
                        f"i{n}:issue(number:{n})" + "{id number state stateReason title body url}"
                    )
                fields.append(
                    f'r{idx}:repository(owner:"{owner}",name:"{name}")'
                    + "{databaseId nameWithOwner isPrivate hasIssuesEnabled viewerPermission "
                    + 'issues(first:50,states:OPEN,labels:["planfile-workspace"]){pageInfo{hasNextPage} nodes{id number state stateReason title body url author{...on User{databaseId}}}} '
                    + " ".join(issues)
                    + "}"
                )
            try:
                data = graphql("query{viewer{databaseId} " + " ".join(fields) + "}")
            except RateLimited:
                # Abort remaining batches immediately once rate-limited.
                raise
            except (subprocess.SubprocessError, RuntimeError):
                # The affected batch is unverified. Keep observing other batches.
                continue
            checked(data["viewer"]["databaseId"] == self.owner, "viewer")
            for idx, repo in enumerate(group):
                r = data[f"r{idx}"]
                pin = self.config["repositories"][repo]
                if not (
                    r
                    and r["databaseId"] == pin["id"]
                    and r["nameWithOwner"] == repo
                    and r["isPrivate"] is pin["private"]
                    and r["hasIssuesEnabled"]
                    and r["viewerPermission"] in {"WRITE", "MAINTAIN", "ADMIN"}
                ):
                    continue
                if r["issues"]["pageInfo"]["hasNextPage"]:
                    continue
                self.valid.add(repo)
                for n in requests[repo]:
                    if r[f"i{n}"]:
                        out[repo, n] = view(r[f"i{n}"])
                incoming = r["issues"]
                for i in incoming["nodes"]:
                    if (i.get("author") or {}).get(
                        "databaseId"
                    ) == self.owner and "planfile:deduplication-key=" not in (i["body"] or ""):
                        self.incoming.append((repo, view(i)))
        return out

    def endpoint(self, repo):
        pin = self.config["repositories"][repo]
        checked(repo in self.valid, "repository")
        path = "repositories/" + str(pin["id"])
        current = api(path)
        checked(
            current["id"] == pin["id"]
            and current["private"] is pin["private"]
            and current["full_name"] == repo
            and current["has_issues"]
            and current["permissions"]["push"]
            and api("user")["id"] == self.owner,
            "repository",
        )
        return path + "/issues"

    def find(self, repo, marker, *, ticket=None):
        path = self.endpoint(repo)
        found = []
        # A truncated search is not proof of absence.
        for page in range(1, 101):
            rows = api(f"{path}?state=all&per_page=100&page={page}&sort=created&direction=asc")
            checked(isinstance(rows, list), "incomplete_search")
            for row in rows:
                if "pull_request" in row:
                    continue
                body = row["body"] or ""
                if ticket and marker not in body:
                    checked(
                        f"[{ticket}]" not in row["title"] and f"`{ticket}`" not in body,
                        "possible_edited_issue",
                    )
                if marker in body:
                    checked(row["user"]["id"] == self.owner, "marker_author")
                    found.append(view(row))
            if len(rows) < 100:
                checked(len(found) < 2, "duplicate_marker")
                return found[0] if found else None
        raise Mismatch("incomplete_search")

    def read(self, repo, n):
        raw = api(f"{self.endpoint(repo)}/{n}")
        checked(
            "pull_request" not in raw
            and raw["html_url"] == f"https://github.com/{repo}/issues/{n}",
            "readback",
        )
        return raw

    def create(self, repo, payload):
        result = api(self.endpoint(repo), payload)
        return view(self.read(repo, result["number"]))

    def patch(self, repo, old, changes):
        item = self.read(repo, old["number"])
        checked(view(item) == old, "concurrent_remote_edit")
        # Update only explicitly controlled fields by immutable node ID.
        if "stateReason" in changes:
            graphql(
                "mutation($input:CloseIssueInput!){closeIssue(input:$input){issue{id}}}",
                input={"issueId": old["node"], "stateReason": changes["stateReason"]},
            )
            return view(self.read(repo, old["number"]))
        variables = {"id": old["node"], **changes}
        graphql(
            "mutation($input:UpdateIssueInput!){updateIssue(input:$input){issue{id}}}",
            input=variables,
        )
        return view(self.read(repo, old["number"]))
