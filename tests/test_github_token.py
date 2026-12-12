from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from planfile.cli.groups.apply.utils import load_backend_config as load_apply_backend_config
from planfile.cli.groups.review.utils import _load_backend_config as load_review_backend_config
from planfile.sync import github as github_mod
from planfile.sync import github_projects as github_projects_mod
from planfile.sync import github_token as token_mod


@pytest.fixture(autouse=True)
def _reset_token_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    token_mod.clear_github_token_cache()
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)


def test_resolution_order_explicit_then_env_then_gh_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        assert kwargs.get("shell") is None
        assert kwargs.get("timeout") == 5
        return subprocess.CompletedProcess(cmd, 0, stdout="placeholder_cli\n", stderr="")

    monkeypatch.setattr(token_mod.subprocess, "run", fake_run)

    monkeypatch.setenv("GH_TOKEN", "placeholder_gh_env")
    monkeypatch.setenv("GITHUB_TOKEN", "placeholder_github_env")
    assert token_mod.resolve_github_token("placeholder_explicit") == "placeholder_explicit"
    assert token_mod.resolve_github_token("${GITHUB_TOKEN}") == "placeholder_github_env"
    assert calls == []

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert token_mod.resolve_github_token() == "placeholder_gh_env"
    assert calls == []

    monkeypatch.delenv("GH_TOKEN", raising=False)
    assert token_mod.resolve_github_token() == "placeholder_cli"
    assert token_mod.resolve_github_token() == "placeholder_cli"
    assert calls == [["gh", "auth", "token"]]


def test_gh_cli_failure_is_cached_and_required_raises_actionable_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal calls
        calls += 1
        raise FileNotFoundError("gh not installed")

    monkeypatch.setattr(token_mod.subprocess, "run", fake_run)

    assert token_mod.resolve_github_token() is None
    assert token_mod.resolve_github_token() is None
    assert calls == 1

    with pytest.raises(ValueError) as exc_info:
        token_mod.resolve_github_token(required=True)
    message = str(exc_info.value)
    assert "GITHUB_TOKEN" in message
    assert "GH_TOKEN" in message
    assert "gh auth login" in message


def test_github_backend_uses_gh_token_and_fails_with_actionable_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    captured_values: list[str | None] = []

    class _FakeGithub:
        def __init__(self, login_or_token: str | None, **kwargs: object) -> None:
            captured_values.append(login_or_token)
            self.requester = SimpleNamespace()
            self._Github__requester = self.requester

        def get_repo(self, repo: str) -> SimpleNamespace:
            return SimpleNamespace(full_name=repo)

    monkeypatch.setattr(github_mod, "Github", _FakeGithub)
    monkeypatch.setattr(
        token_mod.subprocess,
        "run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(
            cmd, 0, stdout="placeholder_cli_backend\n", stderr=""
        ),
    )

    backend = github_mod.GitHubBackend("org/repo", cache_dir=tmp_path)
    assert captured_values == ["placeholder_cli_backend"]
    assert backend.config["token"] == "placeholder_cli_backend"

    token_mod.clear_github_token_cache()
    monkeypatch.setattr(
        token_mod.subprocess,
        "run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="not logged in"),
    )
    with pytest.raises(ValueError, match="gh auth login"):
        github_mod.GitHubBackend("org/repo", cache_dir=tmp_path)


def test_read_cache_and_projects_and_cli_utils_use_shared_token_resolution(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("GH_TOKEN", "placeholder_shared")

    cache_a = github_mod.GitHubReadCache("org/repo", {"cache_dir": tmp_path})
    cache_b = github_mod.GitHubReadCache(
        "org/repo", {"cache_dir": tmp_path, "token": "placeholder_shared"}
    )
    assert cache_a.path == cache_b.path

    projects_backend = github_projects_mod.GitHubProjectsBackend(session=SimpleNamespace())
    assert projects_backend.token == "placeholder_shared"

    assert load_review_backend_config("github", None)["token"] == "placeholder_shared"
    assert load_apply_backend_config("github", None)["token"] == "placeholder_shared"
