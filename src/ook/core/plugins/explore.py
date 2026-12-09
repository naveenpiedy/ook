"""Explore plugins: look at the data directly, rather than through a feature."""

from __future__ import annotations

from datetime import date, datetime

import duckdb

from ook.core import db
from ook.core.catalog import SchemaDescription, describe
from ook.core.db import LibraryState
from ook.core.errors import OokError
from ook.core.merge import MergeResult, library_summary
from ook.core.querying import DEFAULT_MAX_ROWS, QueryResult, run_select
from ook.core.registry import plugin
from ook.core.results import Result


class UnavailableError(OokError):
    """Something optional could not be started."""


class UiServer(Result):
    """Where DuckDB's web UI is being served."""

    url: str
    """The address to open in a browser."""
    database: str
    """The database file the UI is attached to."""
    state: LibraryState
    """How far through the pipeline that database is."""


class SourceSummary(Result):
    """What one site's imported export holds."""

    source: str
    """The site: goodreads, storygraph or hardcover."""
    file_name: str
    """The export file imported from it."""
    imported_at: datetime
    """When that file was imported."""
    rows: int
    """Rows in the export. StoryGraph lists some books more than once, as
    extra editions with no reading data."""
    read: int
    """Rows marked read."""
    reading: int
    """Rows marked currently reading."""
    want: int
    """Rows on the to-read list."""
    dnf: int
    """Rows marked did not finish. Always 0 for Goodreads, which has no such
    status."""
    rated: int
    """Rows with a rating."""
    on_hardcover: int
    """Rows placed on a Hardcover book, by the export itself or by resolve."""
    not_looked_up: int
    """Rows resolve has not looked up yet."""
    first_finished: date | None
    """The earliest finish date in the export."""
    last_finished: date | None
    """The most recent finish date in the export."""


class Overview(Result):
    """What your library holds, and how far through the pipeline it is."""

    state: LibraryState
    """`empty`: nothing imported. `staged`: an export is imported but the
    library has no books yet. `ready`: books are merged and queryable."""
    library: MergeResult
    """The merged library: books, reads, editions, and how complete their
    metadata is."""
    sources: list[SourceSummary]
    """One entry per site imported, in the order goodreads, storygraph,
    hardcover."""


# "write" because loading the ui extension downloads and installs it, which a
# read-only connection forbids.
@plugin(category="explore", serves=True, access="write")
def ui(open_browser: bool = True) -> UiServer:
    """Open DuckDB's built-in web UI on your library.

    A SQL notebook and table browser over every table and view, against the
    database this command is using. Its column explorer shows a histogram and
    summary statistics for each column of a result; it does not plot one
    column against another. It is part of DuckDB itself, so there is nothing
    extra to install beyond the extension, which is downloaded once on first
    use.

    The server runs for as long as the command does.

    Args:
        open_browser: Also open the UI in your default browser. Turn this off
            on a machine with no browser, and use the returned URL yourself.

    Returns:
        The URL the UI is served on, and the database it is attached to.

    Raises:
        UnavailableError: If the `ui` extension cannot be installed or
            loaded, which usually means no internet on first use.
    """
    conn = db.get_connection()

    try:
        conn.execute("INSTALL ui")
        conn.execute("LOAD ui")
    except duckdb.Error as error:
        raise UnavailableError(
            "Could not load DuckDB's `ui` extension. It is downloaded the "
            f"first time it is used, so this usually means no internet "
            f"connection. Underlying error: {error}"
        ) from None

    # start_ui opens a browser as well; start_ui_server just serves.
    statement = "CALL start_ui()" if open_browser else "CALL start_ui_server()"
    conn.execute(statement)

    # get_ui_url is a table function, so it belongs in FROM, not SELECT.
    url = conn.execute("SELECT * FROM get_ui_url()").fetchone()[0]
    return UiServer(url=url, database=str(db.database_path()), state=db.library_state())


@plugin(category="explore")
def overview() -> Overview:
    """Summarise what is in your library, without opening anything.

    Works at any stage of the pipeline, so it is also the quickest way to see
    whether an import landed and what is left to do: how many books, reads
    and editions the library holds, how many still lack metadata or a cover,
    and for each site imported, its file and how many rows are read,
    reading, to-read, abandoned and placed on Hardcover.

    Returns:
        The pipeline's state, the merged library, and each site imported.
    """
    sources = [
        SourceSummary(**row)
        for row in db.query(
            """
            SELECT i.source, i.file_name, i.imported_at, i.rows,
                   count(*) FILTER (b.status = 'read')    AS read,
                   count(*) FILTER (b.status = 'reading') AS reading,
                   count(*) FILTER (b.status = 'want')    AS want,
                   count(*) FILTER (b.status = 'dnf')     AS dnf,
                   count(b.my_rating)                     AS rated,
                   count(b.hardcover_book_id)             AS on_hardcover,
                   count(*) FILTER (b.method = 'pending') AS not_looked_up,
                   min(b.date_finished)                   AS first_finished,
                   max(b.date_finished)                   AS last_finished
            FROM imports i
            LEFT JOIN (
                SELECT s.*, i.hardcover_book_id, i.method
                FROM staged_books s
                JOIN book_identity i USING (source, row_number)
            ) b USING (source)
            GROUP BY i.source, i.file_name, i.imported_at, i.rows
            ORDER BY list_position(['goodreads', 'storygraph', 'hardcover'], i.source)
            """
        )
    ]
    return Overview(state=db.library_state(), library=library_summary(), sources=sources)


@plugin(category="explore")
def describe_schema(
    table: str | None = None,
    column: str | None = None,
    search: str | None = None,
    include_internal: bool = False,
) -> SchemaDescription:
    """Describe your library's tables, one level of detail at a time.

    Call this before writing SQL for the query tool. With no arguments it
    lists the tables and what each holds. Name a table to see its columns,
    types and meanings. Name a column too to see the values it actually
    holds, most common first -- worth doing before filtering on text, since
    a filter only matches the exact spelling stored (the genre is "Humour",
    not "Humor"). Add search to find a particular value, such as an
    author's name, including near misspellings.

    Args:
        table: A table or view to describe, e.g. "books".
        column: A column of that table whose values to show, e.g. "genres".
        search: Text to look for among that column's values. Case-insensitive,
            and tolerant of small misspellings.
        include_internal: Also list the pipeline's internal tables, which
            hold each site's raw export and cached lookups, and are rarely what
            a question needs.

    Returns:
        The tables, one table's columns, or one column's values, with a hint
        for the next step.

    Raises:
        NoResultError: If the table or column does not exist.
        InvalidArgumentError: If a column is named without a table, or a
            search without a column.
    """
    return describe(table, column, search, include_internal)


@plugin(category="explore")
def query(sql: str, max_rows: int = DEFAULT_MAX_ROWS) -> QueryResult:
    """Run a read-only SQL query against your library.

    DuckDB SQL: one SELECT statement (WITH and FROM-first are fine). Use
    describe_schema first to find tables, columns and exact values. The main
    tables are books (one row per book, merged across Goodreads, StoryGraph
    and Hardcover: your status, rating and dates, with description, genres,
    moods, series and cover), reads (one row per read, re-reads separate,
    with dates and the edition read), editions, book_contributors (everyone
    credited, by role) and book_series. Join on book_id. List columns such
    as authors, genres and moods hold lists: filter them with
    list_contains(genres, 'Fantasy') and count across them with
    unnest(genres).

    Prefer asking the database for the answer -- counts, averages, top tens --
    over fetching rows to work it out, and select only the columns needed:
    results are capped at max_rows and at about 20,000 characters, and a
    query is stopped after 30 seconds.

    Args:
        sql: A single SELECT statement.
        max_rows: Most rows to return, from 1 to 1000.

    Returns:
        The result's columns and rows, and whether rows were cut off.

    Raises:
        InvalidQueryError: If the text is not a single SELECT, or DuckDB
            rejects it. The message says why, so the query can be corrected.
        QueryTimeoutError: If the query runs for more than 30 seconds.
    """
    return run_select(sql, max_rows=max_rows)
