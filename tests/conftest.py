"""Shared fixtures.

Every test runs against made-up exports in tests/fixtures -- no personal
library data is needed to exercise the code. `make_fixtures.py` writes them.
"""

from __future__ import annotations

import os
from pathlib import Path

# Typer forces coloured help when GITHUB_ACTIONS, FORCE_COLOR or PY_COLORS is
# set, and the escape codes split strings like "--json" that the CLI tests
# look for. It reads this switch once, at import, so it must be set before
# anything imports Typer.
os.environ["_TYPER_FORCE_DISABLE_TERMINAL"] = "1"

import pytest

from ook.core import db, registry
from ook.core.ingest import ingest_file

FIXTURES = Path(__file__).with_name("fixtures")
GOODREADS = FIXTURES / "goodreads_library_export.csv"
STORYGRAPH = FIXTURES / "storygraph_export.csv"
HARDCOVER = FIXTURES / "hardcover_export.csv"
EXPORTS = (GOODREADS, STORYGRAPH, HARDCOVER)


@pytest.fixture(autouse=True)
def no_real_env(monkeypatch):
    """Keep the developer's own .env out of every test.

    Settings such as OOK_RATING_PRIORITY change what the merge produces, so
    a test must see the defaults unless it sets one itself.
    """
    from ook import config

    monkeypatch.setattr(config, "_env_loaded", True)
    for name in (config.SOURCE_PRIORITY_ENV, config.RATING_PRIORITY_ENV,
                 config.HARDCOVER_TOKEN_ENV, config.DB_PATH_ENV):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def restore_registry():
    """Put the plugin registry back as each test found it.

    Discovery adds plugins and never removes them, which is right for a
    process that discovers once. Across tests it is not: a throwaway plugin
    loaded by one test would otherwise turn up as a CLI command or MCP tool
    in the next.
    """
    saved = dict(registry.all_plugins())
    yield
    registry.clear()
    registry._REGISTRY.update(saved)


@pytest.fixture
def conn():
    """An in-memory database with all three fixture exports imported."""
    db.close_connection()
    connection = db.get_connection(":memory:")
    for export in EXPORTS:
        ingest_file(export)
    yield connection
    db.close_connection()


@pytest.fixture
def empty_conn():
    """An in-memory database with the schema applied but no rows."""
    db.close_connection()
    connection = db.get_connection(":memory:")
    yield connection
    db.close_connection()


@pytest.fixture
def exports(tmp_path) -> Path:
    """A folder holding copies of the three fixture exports."""
    folder = tmp_path / "export"
    folder.mkdir()
    for export in EXPORTS:
        (folder / export.name).write_bytes(export.read_bytes())
    return folder
