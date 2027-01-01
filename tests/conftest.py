"""Keep tickets that tests create out of the real Planfile store."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest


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
