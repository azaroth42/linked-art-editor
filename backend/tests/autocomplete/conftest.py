"""Fixtures for the tests of the names tables: the stacks of the publish, merge, batch and
sidecar tests, and the tables' state set to ``ready``."""

from __future__ import annotations

import pytest

from tests.autocomplete.support import set_state
from tests.batch.conftest import (  # noqa: F401  (fixtures: the names without _fixture)
    curated_fixture,
    editor,
    fresh_index_fixture,
    index_fixture,
    network,
    served,
)
from tests.bootstrap.conftest import bootstrap_settings  # noqa: F401  (fixture)
from tests.sidecar.conftest import (  # noqa: F401  (fixtures)
    clean_sidecars,
    graph_store,
    sidecar_settings,
)


@pytest.fixture
async def ready(db_url: str) -> None:
    """The names tables are ready: earlier tests of this database may have emptied
    ``sync_state``."""
    await set_state(db_url)
