"""Migrations: changes to existing tables, applied in order on open."""

from __future__ import annotations

import duckdb
import pytest

from ook.core import db, migrations
from ook.core.migrations import Migration


@pytest.fixture
def library(tmp_path):
    """A library file at the current version, with a correction in it: the
    one table nothing can rebuild, so the one a migration must not lose."""
    db.close_connection()
    path = tmp_path / "library.duckdb"
    with db.session(path) as conn:
        conn.execute(
            "INSERT INTO corrections (correction_key, book_id, field, value) "
            "VALUES ('501|rating|all', 501, 'rating', '4.5')"
        )
    yield path
    db.close_connection()


def with_migrations(monkeypatch, *steps: Migration) -> None:
    monkeypatch.setattr(migrations, "MIGRATIONS", tuple(steps))


def version_of(path) -> str:
    raw = duckdb.connect(str(path))
    try:
        return db.schema_version(raw)
    finally:
        raw.close()


ADD_REASON = Migration(2, "add a reason to corrections", ("ALTER TABLE corrections ADD COLUMN reason VARCHAR",))
RENAME_REASON = Migration(3, "rename reason to why", ("ALTER TABLE corrections RENAME COLUMN reason TO why",))


def test_the_real_migrations_are_numbered_one_after_another():
    migrations.check()


def test_a_new_library_is_made_at_the_latest_version_without_running_migrations(tmp_path, monkeypatch):
    """schema.sql already describes the end state; migrations are for old libraries."""
    with_migrations(monkeypatch, Migration(2, "would fail on a new library", ("ALTER TABLE nowhere ADD COLUMN x INT",)))
    db.close_connection()
    with db.session(tmp_path / "new.duckdb"):
        pass
    assert version_of(tmp_path / "new.duckdb") == "2"


def test_an_older_library_gets_what_it_lacks_and_keeps_its_data(library, monkeypatch):
    with_migrations(monkeypatch, ADD_REASON)
    with db.session(library):
        rows = db.query("SELECT value, reason FROM corrections")
    assert rows == [{"value": "4.5", "reason": None}]
    assert version_of(library) == "2"


def test_migrations_run_in_order(library, monkeypatch):
    with_migrations(monkeypatch, ADD_REASON, RENAME_REASON)
    with db.session(library):
        columns = {c["column_name"] for c in db.query(
            "SELECT column_name FROM duckdb_columns() WHERE table_name = 'corrections'"
        )}
    assert "why" in columns and "reason" not in columns
    assert version_of(library) == "3"


def test_only_what_is_missing_runs(library, monkeypatch):
    with_migrations(monkeypatch, ADD_REASON)
    with db.session(library):
        pass
    # Migration 2 again would fail: the column exists. It must not run.
    with_migrations(monkeypatch, ADD_REASON, RENAME_REASON)
    with db.session(library):
        pass
    assert version_of(library) == "3"


def test_a_failed_migration_is_undone_and_explained(library, monkeypatch):
    broken = Migration(2, "add a column, then fail", (
        "ALTER TABLE corrections ADD COLUMN reason VARCHAR",
        "SELECT * FROM no_such_table",
    ))
    with_migrations(monkeypatch, broken)
    with pytest.raises(db.MigrationError, match="version 2.*undone"):
        with db.session(library):
            pass

    with_migrations(monkeypatch)
    with db.session(library):
        columns = {c["column_name"] for c in db.query(
            "SELECT column_name FROM duckdb_columns() WHERE table_name = 'corrections'"
        )}
        assert db.query("SELECT count(*) AS n FROM corrections") == [{"n": 1}]
    assert "reason" not in columns
    assert version_of(library) == "1"


def test_a_library_from_a_newer_ook_is_refused(library):
    raw = duckdb.connect(str(library))
    raw.execute("UPDATE sync_state SET value = '9' WHERE key = 'schema_version'")
    raw.close()
    with pytest.raises(db.SchemaVersionError, match="newer ook"):
        with db.session(library):
            pass


def test_a_read_only_open_says_how_to_upgrade(library, monkeypatch):
    """The MCP server reads through read-only sessions, which cannot migrate."""
    with_migrations(monkeypatch, ADD_REASON)
    with pytest.raises(db.SchemaVersionError, match="ook overview"):
        with db.session(library, read_only=True):
            pass
    with db.session(library):  # what any ook command does on the way
        pass
    with db.session(library, read_only=True):
        assert db.query("SELECT count(*) AS n FROM corrections") == [{"n": 1}]


def test_schema_sql_is_reapplied_after_migrating(library, monkeypatch):
    """Descriptions and views come from schema.sql, so it runs after migrations."""
    raw = duckdb.connect(str(library))
    raw.execute("COMMENT ON TABLE books IS NULL")
    raw.close()
    with_migrations(monkeypatch, ADD_REASON)
    with db.session(library):
        comment = db.query("SELECT comment FROM duckdb_tables() WHERE table_name = 'books'")[0]["comment"]
    assert comment


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        ((Migration(3, "skips 2", ("SELECT 1",)),), "should be numbered 2"),
        ((Migration(2, "a", ("SELECT 1",)), Migration(2, "again", ("SELECT 1",))), "should be numbered 3"),
        ((Migration(2, "empty", ()),), "no statements"),
    ],
)
def test_a_badly_numbered_list_is_refused(steps, message):
    with pytest.raises(ValueError, match=message):
        migrations.check(steps)
