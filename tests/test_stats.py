"""Reading statistics, on a small library written straight into the merged
tables, so each number can be worked out by hand."""

from __future__ import annotations

import json

import pytest
from test_cli import runner

from ook.cli import build_app
from ook.core.errors import OokError
from ook.core.plugins.stats import format_of, stats

BOOKS = [
    # book_id, title, status, rating, pages
    (1, "Mort", "read", 5.0, 300),
    (2, "Dune", "read", 4.0, 500),
    (3, "Earnest", "dnf", 2.0, 100),
    (4, "Piranesi", "reading", None, 250),
    (5, "Nation", "want", None, 400),
    (6, "Unknown Length", "read", None, None),
]

EDITIONS = [
    # edition, book, edition_format, reading_format, pages
    (11, 1, "Mass Market Paperback", "Read", 250),
    (12, 2, "Hardcover", "Read", 600),
    (13, 2, "Audible", "Ebook", None),
    (14, 3, "Kindle Edition", "Ebook", 100),
]

READS = [
    # book, number, status, started, finished, edition
    (1, 1, "read", "2026-03-01", "2026-03-10", 11),
    (1, 2, "read", None, None, None),           # Goodreads' "read twice"
    (2, 1, "read", None, "2025-12-20", 12),
    (2, 2, "read", "2026-03-20", "2026-03-20", 13),  # a re-read, in a day
    (3, 1, "dnf", None, "2026-04-02", 14),
    (4, 1, "reading", "2026-05-01", None, None),
    (6, 1, "read", None, "2026-04-15", None),
]


@pytest.fixture
def shelf(empty_conn):
    for book_id, title, status, rating, pages in BOOKS:
        empty_conn.execute(
            "INSERT INTO books (book_id, title, authors, status, my_rating, pages, read_count, "
            "owned, sources, genres, moods, content_warnings, tags, metadata_source) "
            "VALUES (?, ?, ['Someone'], ?, ?, ?, 0, false, ['goodreads'], [], [], [], [], 'test')",
            [book_id, title, status, rating, pages],
        )
    for edition, book_id, edition_format, reading_format, pages in EDITIONS:
        empty_conn.execute(
            "INSERT INTO editions (hardcover_edition_id, book_id, edition_format, reading_format, "
            "pages, times_read, owned, sources) VALUES (?, ?, ?, ?, ?, 1, false, ['goodreads'])",
            [edition, book_id, edition_format, reading_format, pages],
        )
    for book_id, number, status, started, finished, edition in READS:
        empty_conn.execute(
            "INSERT INTO reads (book_id, read_number, status, started, finished, "
            "hardcover_edition_id, sources, edition_named_by) "
            "VALUES (?, ?, ?, ?::DATE, ?::DATE, ?, ['goodreads'], [])",
            [book_id, number, status, started, finished, edition],
        )
    return empty_conn


def period(result, name):
    [row] = [p for p in result.periods if p.period == name]
    return row


def formats(row) -> dict[str, int]:
    return {f.format: f.reads for f in row.formats}


# ------------------------------------------------------------------ by year

def test_a_row_per_year_with_a_read(shelf):
    assert [p.period for p in stats().periods] == ["2025", "2026"]


def test_a_year_counts_reads_rereads_and_dnfs(shelf):
    """2026: Mort (a re-read: its undated read came first), Dune (a re-read
    of 2025's) and Unknown Length; Earnest given up."""
    row = period(stats(), "2026")
    assert (row.reads, row.rereads, row.dnfs) == (3, 2, 1)


def test_pages_come_from_the_edition_read_or_else_the_book(shelf):
    """Mort's paperback is 250 pages; Dune's audiobook has none, so the
    book's 500 stand in. Unknown Length has neither, and the dnf adds none."""
    row = period(stats(), "2026")
    assert (row.pages, row.pages_known, row.average_pages) == (750, 2, 375)


def test_a_period_rates_each_finished_book_once(shelf):
    """Earnest's rating is left out: it was given up on."""
    row = period(stats(), "2026")
    assert (row.rated, row.average_rating) == (2, 4.5)


def test_formats_trust_the_edition_over_the_reading_format(shelf):
    assert formats(period(stats(), "2026")) == {"paperback": 1, "audiobook": 1, "unknown": 1}
    assert [f.format for f in period(stats(), "2026").formats] == ["paperback", "audiobook", "unknown"]


def test_pace_only_where_both_dates_are_known(shelf):
    """Mort took ten days counting both ends, Dune's re-read one: 750
    pages over 11 days."""
    row = period(stats(), "2026")
    assert (row.paced, row.median_days, row.pages_per_day) == (2, 5.5, 68.2)
    assert period(stats(), "2025").paced == 0
    assert period(stats(), "2025").median_days is None


def test_the_total_counts_undated_reads_in_no_year(shelf):
    result = stats()
    assert result.undated_reads == 1
    assert (result.total.period, result.total.reads, result.total.rereads) == ("total", 5, 2)
    assert (result.total.pages, result.total.pages_known) == (1650, 4)
    assert sum(p.reads for p in result.periods) == result.total.reads - result.undated_reads


def test_books_being_read_and_to_read_are_counted_apart(shelf):
    result = stats()
    assert (result.reading_now, result.to_read) == (1, 1)
    assert all(p.reads + p.dnfs > 0 for p in result.periods)


def test_ratings_are_spread_over_finished_books(shelf):
    assert [(r.rating, r.books) for r in stats().ratings] == [(4.0, 1), (5.0, 1)]


# ------------------------------------------------------------------ by month, one year

def test_by_month(shelf):
    result = stats(by="month", year=2026)
    assert [p.period for p in result.periods] == ["2026-03", "2026-04"]
    march, april = result.periods
    assert (march.reads, march.dnfs, april.reads, april.dnfs) == (2, 0, 1, 1)


def test_by_month_across_years(shelf):
    assert [p.period for p in stats(by="month").periods] == ["2025-12", "2026-03", "2026-04"]


def test_one_year_leaves_out_undated_reads(shelf):
    result = stats(year=2026)
    assert result.undated_reads == 0
    only = period(result, "2026")
    assert result.total.model_dump() == {**only.model_dump(), "period": "total"}


def test_a_reread_stays_a_reread_when_one_year_is_asked_for(shelf):
    assert stats(year=2026).total.rereads == 2


def test_a_year_with_nothing_has_no_rows(shelf):
    result = stats(year=2019)
    assert result.periods == []
    assert (result.total.reads, result.total.average_rating, result.ratings) == (0, None, [])


def test_an_unknown_grouping_is_refused(shelf):
    # OokError rather than InvalidStatsError: discovery reloads plugin
    # modules, so the class imported here may not be the one raised.
    with pytest.raises(OokError, match="year or month"):
        stats(by="week")  # type: ignore[arg-type]


# ------------------------------------------------------------------ formats

@pytest.mark.parametrize(("edition_format", "reading_format", "expected"), [
    ("Hardcover", "Read", "hardcover"),
    ("Mass Market Paperback", "Read", "paperback"),
    ("Trade Paperback", "Read", "paperback"),
    ("Kindle Edition", "Read", "ebook"),
    ("ebook", "Ebook", "ebook"),
    ("Audible", "Ebook", "audiobook"),
    ("Audio CD", "Read", "audiobook"),
    (None, "Listened", "audiobook"),
    (None, "Ebook", "ebook"),
    ("Comic", "Read", "other"),
    (None, "Read", "unknown"),
    (None, None, "unknown"),
])
def test_format_of(edition_format, reading_format, expected):
    assert format_of(edition_format, reading_format) == expected


# ------------------------------------------------------------------ the CLI

def test_the_cli_shows_months(shelf):
    result = runner.invoke(build_app(), ["stats", "--by", "month", "--year", "2026"])
    assert result.exit_code == 0, result.output
    assert "2026-03" in result.output and "2026-04" in result.output


def test_the_cli_json(shelf):
    result = runner.invoke(build_app(), ["stats", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["total"]["reads"] == 5
