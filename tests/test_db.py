"""Schema and connection behaviour."""

from __future__ import annotations

import duckdb
import pytest

from ook.core import db


def test_schema_is_idempotent(empty_conn):
    db.init_schema(empty_conn)
    db.init_schema(empty_conn)  # would raise if the DDL were not IF NOT EXISTS

    tables = {
        row[0]
        for row in empty_conn.execute(
            "SELECT table_name FROM information_schema.tables"
        ).fetchall()
    }
    assert {
        "staging_goodreads", "staging_storygraph", "staging_hardcover",
        "staged_books", "imports", "sync_state",
    } <= tables


def test_list_columns_round_trip_as_python_lists(conn):
    rows = db.query("SELECT shelves FROM staging_goodreads WHERE goodreads_book_id = 1001")
    assert rows[0]["shelves"] == ["discworld", "favorites"]


def test_list_contains_filters_without_string_splitting(conn):
    rows = db.query(
        "SELECT title FROM staging_storygraph WHERE list_contains(tags, 'discworld') ORDER BY title"
    )
    assert [r["title"] for r in rows] == ["Hogfather", "Mort", "Mort"]


def test_updating_a_list_column_inside_a_transaction_works(conn):
    """DuckDB rejects this on a row a foreign key references, which is why
    the schema has none."""
    conn.execute("BEGIN TRANSACTION")
    conn.execute(
        "UPDATE staging_goodreads SET shelves = ['discworld'] WHERE goodreads_book_id = 1001"
    )
    conn.execute("COMMIT")
    assert db.query(
        "SELECT shelves FROM staging_goodreads WHERE goodreads_book_id = 1001"
    )[0]["shelves"] == ["discworld"]


def test_every_public_column_is_described(empty_conn):
    """describe_schema is how an agent learns what a column means."""
    undescribed = db.query(
        """
        SELECT table_name, column_name FROM duckdb_columns()
        WHERE database_name = current_database() AND schema_name = 'main'
          AND comment IS NULL
        """
    )
    assert undescribed == []
    tables = db.query(
        """
        SELECT table_name FROM duckdb_tables()
        WHERE database_name = current_database() AND comment IS NULL
        UNION ALL
        SELECT view_name FROM duckdb_views()
        WHERE database_name = current_database() AND NOT internal AND comment IS NULL
        """
    )
    assert tables == []


def test_reopening_a_different_database_requires_closing(conn):
    with pytest.raises(RuntimeError, match="already open"):
        db.get_connection("some/other.duckdb")


# ------------------------------------------------------------ schema version
#
# Every DDL statement is CREATE ... IF NOT EXISTS, so an existing table is
# left untouched. Applying a newer schema over an older database would half
# work: new tables appear, changed ones silently do not, and the failure
# surfaces later as an unintelligible binder error about a missing column.

def test_a_fresh_database_records_the_current_version(empty_conn):
    assert db.schema_version(empty_conn) == db.SCHEMA_VERSION


def test_an_empty_database_has_no_version_yet():
    raw = duckdb.connect(":memory:")
    assert db.schema_version(raw) is None


def test_a_database_predating_version_tracking_reports_zero():
    raw = duckdb.connect(":memory:")
    raw.execute("CREATE TABLE books (book_id BIGINT PRIMARY KEY)")
    assert db.schema_version(raw) == "0"


def test_a_database_from_before_version_tracking_is_refused_with_a_clear_message():
    """Migrations start from the baseline; nothing older can be upgraded."""
    raw = duckdb.connect(":memory:")
    raw.execute("CREATE TABLE books (book_id BIGINT PRIMARY KEY)")

    with pytest.raises(db.SchemaVersionError) as error:
        db.init_schema(raw)

    message = str(error.value)
    assert "schema version 0" in message
    assert "delet" in message.lower()  # tells the user what to actually do


def test_a_database_at_the_current_version_reinitialises_cleanly(empty_conn):
    db.init_schema(empty_conn)
    db.init_schema(empty_conn)
    assert db.schema_version(empty_conn) == db.SCHEMA_VERSION


# -------------------------------------------------------------- library state

def test_library_state_is_empty_before_anything_is_imported(empty_conn):
    assert db.library_state() == "empty"


def test_library_state_is_staged_once_an_export_is_imported(conn):
    assert db.library_state() == "staged"
