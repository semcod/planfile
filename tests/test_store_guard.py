"""Tests that run with a temporary folder inside a checkout must not use its store."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from planfile import Planfile
from planfile.core.store import Store

ROOT = Path(__file__).resolve().parents[1]

INNER_TEST = """
import tempfile

from planfile import Planfile


def test_tmp_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Planfile.auto_discover().create_ticket(name="From tmp_path")


def test_tempfile(monkeypatch):
    with tempfile.TemporaryDirectory() as folder:
        monkeypatch.chdir(folder)
        Planfile.auto_discover().create_ticket(name="From tempfile")
        monkeypatch.undo()
"""


def test_test_tickets_stay_out_of_the_surrounding_store(tmp_path):
    checkout = tmp_path / "checkout"
    scratch = checkout / "scratch"
    tests = checkout / "tests"
    scratch.mkdir(parents=True)
    tests.mkdir()
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    Planfile(str(checkout)).create_ticket(name="Real ticket")
    shutil.copy(ROOT / "tests" / "conftest.py", tests / "conftest.py")
    (tests / "test_inner.py").write_text(INNER_TEST, encoding="utf-8")

    env = dict(os.environ, PYTHONPATH=str(ROOT), TMPDIR=str(scratch), PYTHONDONTWRITEBYTECODE="1")
    env.pop("GIT_CEILING_DIRECTORIES", None)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         f"--basetemp={scratch / 'base'}", "tests"],
        cwd=checkout, env=env, capture_output=True, text=True, timeout=60,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert [ticket.name for ticket in Store(checkout).list_tickets()] == ["Real ticket"]
