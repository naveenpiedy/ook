"""Explore plugins.

The UI plugin is not started here -- doing so would install a DuckDB
extension over the network and bind a port. What is tested is everything
around it: that it is declared as a serving command, and that the CLI knows
to keep the process alive for one.
"""

from __future__ import annotations

from datetime import date

from conftest import GOODREADS, HARDCOVER

from ook.core import registry
from ook.core.ingest import ingest_file
from ook.core.plugins.explore import overview


# ---------------------------------------------------------------- overview

def test_overview_works_on_an_empty_database(empty_conn):
    """It has to be usable precisely when nothing else is."""
    summary = overview()
    assert summary.state == "empty"
    assert summary.sources == []


def test_overview_lists_only_the_sites_imported(empty_conn):
    ingest_file(HARDCOVER)
    ingest_file(GOODREADS)
    summary = overview()

    assert summary.state == "staged"
    assert [source.source for source in summary.sources] == ["goodreads", "hardcover"]


def test_overview_counts_each_sites_statuses(conn):
    sources = {source.source: source for source in overview().sources}

    goodreads = sources["goodreads"]
    assert (goodreads.read, goodreads.reading, goodreads.want, goodreads.dnf) == (3, 1, 1, 0)
    assert goodreads.rated == 3
    assert goodreads.file_name == GOODREADS.name

    storygraph = sources["storygraph"]
    assert storygraph.rows == 7
    assert (storygraph.read, storygraph.reading, storygraph.want, storygraph.dnf) == (2, 1, 2, 1)


def test_overview_reports_each_sites_finish_dates(conn):
    sources = {source.source: source for source in overview().sources}
    assert sources["storygraph"].first_finished == date(2023, 12, 23)
    assert sources["storygraph"].last_finished == date(2025, 5, 2)
    assert sources["hardcover"].first_finished == date(2022, 1, 1)


# ---------------------------------------------------------------- serving

def test_ui_is_declared_as_a_serving_command():
    """The CLI must know to stay alive, or the server dies on return."""
    registry.discover()
    assert registry.get("ui").serves is True


def test_ordinary_plugins_do_not_serve():
    registry.discover()
    assert registry.get("overview").serves is False
    assert registry.get("ingest").serves is False
