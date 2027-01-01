from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 uses the locked tomli dependency.
    import tomli as tomllib

SPEC = importlib.util.spec_from_file_location("release_availability", Path(__file__).parents[1] / "planfile/release_availability.py")
CHECKER = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(CHECKER)


def test_repository_source_matches_release_metadata():
    root = Path(__file__).parents[1]
    result = CHECKER.check(root, source_only=True)
    assert result["ok"] is True, result["errors"]
    assert result["check_scope"] == "source"
    # The release number belongs to pyproject.toml; a test that repeats it breaks on every bump.
    declared = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    assert result["source_version"] == declared


def test_unpublished_candidate_passes_source_validation_only(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "planfile"\nversion = "0.1.127"\nrequires-python = ">=3.10"\n')
    (tmp_path / "planfile").mkdir()
    metadata = {"package": "planfile", "source": {"version": "0.1.127"}, "runtime": {"version": "0.1.127", "python_requires": ">=3.10"}, "published": {"index": "unused", "version": "0.1.126", "python_requires": ">=3.10"}}
    (tmp_path / "planfile/release-metadata.json").write_text(json.dumps(metadata))

    def unexpected_registry_access(url):
        pytest.fail(f"source validation contacted the registry at {url}")

    monkeypatch.setattr(CHECKER, "published_info", unexpected_registry_access)
    source = CHECKER.check(tmp_path, source_only=True)
    assert source["ok"] is True
    assert source["check_scope"] == "source"
    assert source["published_version"] is None
    assert source["python_requires"] == ">=3.10"

    result = CHECKER.check(tmp_path, offline=True)
    assert result["ok"] is False
    assert result["check_scope"] == "publication"
    assert result["published_version"] == "0.1.126"
    assert "newer than published" in result["errors"][0]

    monkeypatch.setattr(
        CHECKER, "published_info", lambda url: {"version": "0.1.127", "python_requires": ">=3.10"},
    )
    assert CHECKER.check(tmp_path)["ok"] is True


def test_stale_runtime_init_constant_is_detected(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "planfile"\nversion = "0.1.127"\nrequires-python = ">=3.10"\n')
    (tmp_path / "planfile").mkdir()
    (tmp_path / "planfile/__init__.py").write_text('__version__ = "0.1.126"\n')
    metadata = {
        "package": "planfile",
        "source": {"version": "0.1.127"},
        "runtime": {"version": "0.1.127", "python_requires": ">=3.10"},
        "published": {"index": "unused", "version": "0.1.127", "python_requires": ">=3.10"},
    }
    (tmp_path / "planfile/release-metadata.json").write_text(json.dumps(metadata))
    result = CHECKER.check(tmp_path, offline=True)
    assert result["ok"] is False
    assert result["runtime_version_constant"] == "0.1.126"
    assert any("does not match pyproject" in err for err in result["errors"])


@pytest.mark.parametrize("source_only", [False, True])
def test_stale_version_identity_constant_is_detected(tmp_path, source_only):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "planfile"\nversion = "0.1.127"\nrequires-python = ">=3.10"\n')
    (tmp_path / "planfile").mkdir()
    (tmp_path / "planfile/__init__.py").write_text(
        'from planfile.version_identity import RUNTIME_VERSION_CONSTANT, resolve_runtime_version\n'
        '__version__ = resolve_runtime_version(RUNTIME_VERSION_CONSTANT, package_file=__file__)\n'
    )
    (tmp_path / "planfile/version_identity.py").write_text('RUNTIME_VERSION_CONSTANT = "0.1.126"\n')
    metadata = {
        "package": "planfile",
        "source": {"version": "0.1.127"},
        "runtime": {"version": "0.1.127", "python_requires": ">=3.10"},
        "published": {"index": "unused", "version": "0.1.127", "python_requires": ">=3.10"},
    }
    (tmp_path / "planfile/release-metadata.json").write_text(json.dumps(metadata))
    result = CHECKER.check(tmp_path, offline=not source_only, source_only=source_only)
    assert result["ok"] is False
    assert result["runtime_version_constant"] == "0.1.126"
    assert any("does not match pyproject" in err for err in result["errors"])


def test_distribution_qualification_has_no_vcs_blocker_and_needs_clean_env_proof(tmp_path):
    root = Path(__file__).parents[1]
    repo_result = CHECKER.check(root, offline=True)
    qual = repo_result["distribution_qualification"]
    assert qual["minimal_sdk_import_is_full_qualification"] is False
    assert qual["qualified_full_offline_install"] is False
    assert qual["status"] == "unverified"
    assert qual["blockers"] == []

    # A direct reference still blocks: PyPI refuses it in Requires-Dist.
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "planfile"\nversion = "0.1.127"\nrequires-python = ">=3.10"\n'
        'dependencies = ["subactor-procache @ git+https://github.com/dockuri/procache.git@853441c"]\n'
    )
    blocked = CHECKER.qualify_distribution_install(tmp_path)
    assert blocked["status"] == "blocked"
    assert [b["tracking_issues"] for b in blocked["blockers"]] == [["#303", "#329"]]

    # Clean dependency graph still requires an explicit clean offline install proof.
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "planfile"\nversion = "0.1.127"\nrequires-python = ">=3.10"\ndependencies = ["pydantic>=2.0"]\n'
    )
    unverified = CHECKER.qualify_distribution_install(tmp_path)
    assert unverified["status"] == "unverified"
    assert unverified["qualified_full_offline_install"] is False
    assert unverified["minimal_sdk_import_is_full_qualification"] is False

    qualified = CHECKER.qualify_distribution_install(
        tmp_path,
        clean_env_result={
            "ok": True,
            "network_disabled": True,
            "all_public_dependencies_imported": True,
        },
    )
    assert qualified["status"] == "qualified"
    assert qualified["qualified_full_offline_install"] is True
    assert qualified["minimal_sdk_import_is_full_qualification"] is False


def _requirement_name(requirement):
    return re.split(r"[\s<>=!~;@\[(]", requirement.strip(), maxsplit=1)[0].lower().replace("_", "-")


def test_published_requirements_are_accepted_by_pypi_and_cover_procache():
    """0.1.128 was published without procache, so a clean install could not start the CLI."""
    root = Path(__file__).parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    optional = project["optional-dependencies"]
    direct = [req for reqs in (project["dependencies"], *optional.values()) for req in reqs if " @ " in req]
    assert direct == []
    imports_procache = any(
        re.search(r"^\s*(?:from|import) procache\b", path.read_text(), re.MULTILINE)
        for path in (root / "planfile").rglob("*.py")
    )
    if imports_procache:
        assert "procache" in {_requirement_name(req) for req in project["dependencies"]}


def test_workspace_policy_is_optional_and_hash_pinned():
    root = Path(__file__).parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    assert "urireactor" not in {_requirement_name(req) for req in project["dependencies"]}
    pin = (root / "docs/workspace-github/requirements.txt").read_text()
    lines = [line.strip().rstrip("\\").strip() for line in pin.splitlines() if not line.startswith("#")]
    assert re.fullmatch(r"urireactor==[0-9][0-9a-z.]*", lines[0])
    assert len(lines) == 3 and lines[1] != lines[2]
    assert all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", part) for part in lines[1:])


def test_workspace_help_without_optional_policy(monkeypatch, capsys):
    import sys

    monkeypatch.setitem(sys.modules, "urireactor", None)
    from planfile.sync.workspace import main

    monkeypatch.setattr(sys, "argv", ["workspace", "--help"])
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code == 0
    assert "--apply" in capsys.readouterr().out


def test_version_lookup_does_not_read_other_packages(tmp_path, monkeypatch) -> None:
    import importlib.metadata

    from planfile.version_identity import _matched_distribution_version

    for name, version in (("planfile", "9.9.1"), ("unrelated", "1.0")):
        (tmp_path / name).mkdir()
        dist_info = tmp_path / f"{name}-{version}.dist-info"
        dist_info.mkdir()
        (dist_info / "METADATA").write_text(
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="utf-8"
        )
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    read = []
    original = importlib.metadata.PathDistribution.read_text

    def recorded(self, filename):
        read.append(self._path.name)
        return original(self, filename)

    monkeypatch.setattr(importlib.metadata.PathDistribution, "read_text", recorded)
    assert _matched_distribution_version(tmp_path / "planfile") == "9.9.1"
    assert set(read) == {"planfile-9.9.1.dist-info"}
