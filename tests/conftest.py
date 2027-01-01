"""Keep test tickets out of the real Planfile store and give the CLI tests one terminal."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

# Typer colors and wraps its output when GITHUB_ACTIONS, FORCE_COLOR or PY_COLORS is set. A test
# that looked for plain text passed in OneDev and failed on GitHub, so semcod/planfile#837 needed
# one more commit and one more round of all checks. Typer reads the variables on import, so they
# are set here, before any test module.
for _name in ("FORCE_COLOR", "PY_COLORS"):
    os.environ.pop(_name, None)
os.environ.update(_TYPER_FORCE_DISABLE_TERMINAL="1", NO_COLOR="1", COLUMNS="1000", TERMINAL_WIDTH="1000")


@pytest.fixture(scope="session", autouse=True)
def _temporary_folders_outside_repository(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Stop Git discovery at the temporary folders of this test run.

    `--basetemp` and the `TMPDIR` of `wellman run` can put them inside a checkout.
    Planfile then finds the store of that checkout, and the next sync publishes the
    test tickets on GitHub.
    """
    folders = [tmp_path_factory.getbasetemp().resolve(), Path(tempfile.gettempdir()).resolve()]
    current = os.environ.get("GIT_CEILING_DIRECTORIES", "")
    ceiling = os.pathsep.join([*map(str, folders), *filter(None, [current])])
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GIT_CEILING_DIRECTORIES", ceiling)
        yield
