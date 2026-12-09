"""describe_schema: tables, then columns, then what a column actually holds."""

from __future__ import annotations

import pytest
from conftest import EXPORTS

from ook.core import catalog, db
from ook.core.catalog import InvalidArgumentError
from ook.core.errors import NoResultError
from ook.core.ingest import ingest_file
from ook.core.plugins.explore import describe_schema


# ------------------------------------------------------------------- tables

def test_tables_list_the_public_ones_in_reading_order(conn):
    result = describe_schema()

    assert result.level == "tables"
    assert [t.name for t in result.tables] == list(catalog.PUBLIC_RELATIONS)
    books = result.tables[0]
    assert books.name == "books" and books.kind == "table"
    assert "reads" in books.description
    by_name = {t.name: t for t in result.tables}
    assert by_name["book_identity"].kind == "view"
    assert by_name["corrections"].kind == "table"


def test_the_staging_tables_are_internal_once_there_is_a_library(conn):
    shown = {t.name: t for t in describe_schema(include_internal=True).tables}
    assert shown["staged_books"].internal and shown["staging_goodreads"].internal
    assert shown["staged_books"].rows == 17


def test_internal_tables_are_listed_only_on_request(conn):
    hidden = {t.name for t in describe_schema().tables}
    assert not hidden & catalog.INTERNAL_RELATIONS

    shown = describe_schema(include_internal=True).tables
    internal = [t for t in shown if t.internal]
    assert {t.name for t in internal} == catalog.INTERNAL_RELATIONS
    assert shown[-len(internal):] == internal  # after the public ones


def test_every_public_table_and_column_is_described(conn):
    """The descriptions are what make the schema usable without guessing."""
    for name in catalog.PUBLIC_RELATIONS:
        table = describe_schema(table=name).table
        assert table.description, name
        undescribed = [c.name for c in table.columns if not c.description]
        assert undescribed == [], f"{name}: {undescribed}"


def test_every_table_is_either_public_or_internal(conn):
    """A new table has to be placed deliberately, or agents never hear of it."""
    every = {t.name for t in describe_schema(include_internal=True).tables}
    assert every == set(catalog.PUBLIC_RELATIONS) | catalog.INTERNAL_RELATIONS


# ------------------------------------------------------------------ columns

def test_a_table_shows_its_columns(conn):
    result = describe_schema(table="staging_goodreads")

    assert result.level == "columns"
    columns = {c.name: c for c in result.table.columns}
    assert columns["shelves"].is_list is True
    assert columns["shelves"].type == "VARCHAR[]"
    assert "shelf" in columns["shelves"].description
    assert columns["title"].is_list is False
    assert "column" in result.next_step


def test_an_internal_table_can_still_be_described_by_name(conn):
    result = describe_schema(table="imports")
    assert result.table.internal is True


def test_an_unknown_table_suggests_the_real_one(conn):
    with pytest.raises(NoResultError, match="Did you mean: staged_books"):
        describe_schema(table="staged_book")


# ------------------------------------------------------------------- values

def test_a_list_column_shows_its_items_most_common_first(conn):
    values = describe_schema(table="staging_goodreads", column="shelves").column

    assert values.is_list is True
    assert values.distinct_values == 6
    assert (values.values[0].value, values.values[0].rows) == ("discworld", 2)
    # Ties are broken alphabetically, so the order is stable.
    assert [v.value for v in values.values[1:4]] == ["batman", "comics", "currently-reading"]
    assert values.search is None and values.matching_values is None


def test_a_value_repeated_within_one_list_counts_that_row_once(conn):
    conn.execute("UPDATE staging_storygraph SET tags = ['cozy', 'cozy'] WHERE title = 'Piranesi'")
    values = describe_schema(table="staging_storygraph", column="tags").column
    counts = {v.value: v.rows for v in values.values}
    assert counts["cozy"] == 1


def test_rows_without_a_value_include_null_and_empty_lists(conn):
    tags = describe_schema(table="staging_storygraph", column="tags").column
    assert tags.rows == 7
    assert tags.rows_without_value == 4  # empty lists

    finished = describe_schema(table="staging_goodreads", column="date_finished").column
    assert finished.rows_without_value == 3  # NULLs


def test_numbers_and_dates_report_their_range(conn):
    values = describe_schema(table="staging_goodreads", column="original_publication_year").column
    assert (values.minimum, values.maximum) == (1895, 2020)

    text = describe_schema(table="staging_goodreads", column="title").column
    assert (text.minimum, text.maximum) == (None, None)


def test_more_values_than_shown_is_flagged(conn, monkeypatch):
    monkeypatch.setattr(catalog, "TOP_VALUES", 2)
    values = describe_schema(table="staging_goodreads", column="shelves").column
    assert len(values.values) == 2
    assert values.values_truncated is True


def test_next_step_shows_how_to_filter_each_kind_of_column(conn):
    assert "list_contains(shelves" in describe_schema(
        table="staging_goodreads", column="shelves"
    ).next_step
    assert "status = " in describe_schema(table="staged_books", column="status").next_step


def test_an_unknown_column_suggests_the_real_one(conn):
    with pytest.raises(NoResultError, match="Did you mean: shelves"):
        describe_schema(table="staging_goodreads", column="shelf")


# ------------------------------------------------------------------- search
#
# The reason search exists: the exact stored spelling of a name is what a
# filter needs, and guessing it silently returns nothing.

@pytest.mark.parametrize(
    ("search", "expected"),
    [
        ("pratchett", "Terry Pratchett"),       # part of a name
        ("OSCAR WILDE", "Oscar Wilde"),         # any case
        ("susana clarke", "Susanna Clarke"),    # a misspelling
        ("neilgaiman", "Neil Gaiman"),          # spacing
        ("horowits", "Anthony Horowitz"),       # a misspelt surname alone
        ("mikel janin", "Mikel Janín"),         # an accent left off
    ],
)
def test_search_finds_the_stored_spelling(conn, search, expected):
    values = describe_schema(table="staged_books", column="authors", search=search).column
    assert values.values[0].value == expected
    assert values.search == search
    assert values.matching_values >= 1


def test_punctuation_and_spacing_do_not_hide_a_name(conn):
    conn.execute(
        "UPDATE staging_goodreads SET authors = ['K. S. Ravikumar'] WHERE goodreads_book_id = 1005"
    )
    values = describe_schema(table="staging_goodreads", column="authors", search="ravi kumar").column
    assert [v.value for v in values.values] == ["K. S. Ravikumar"]


def test_values_containing_the_text_come_before_misspellings(conn):
    conn.execute(
        "UPDATE staging_goodreads SET authors = ['Terry Pratchet'] WHERE goodreads_book_id = 1005"
    )
    values = describe_schema(
        table="staging_goodreads", column="authors", search="terry pratchett"
    ).column
    assert [v.value for v in values.values] == ["Terry Pratchett", "Terry Pratchet"]


def test_a_search_with_no_match_is_an_empty_answer_not_an_error(conn):
    values = describe_schema(table="staged_books", column="authors", search="zzzzzz").column
    assert values.values == []
    assert values.matching_values == 0


# ------------------------------------------------------------ bad arguments

def test_a_column_needs_its_table(conn):
    with pytest.raises(InvalidArgumentError, match="table"):
        describe_schema(column="authors")


@pytest.mark.parametrize("search", ["", "   ", "--"])
def test_a_search_needs_something_to_look_for(conn, search):
    with pytest.raises(InvalidArgumentError, match="letter or digit"):
        describe_schema(table="staged_books", column="authors", search=search)


def test_a_search_needs_its_column(conn):
    with pytest.raises(InvalidArgumentError, match="column"):
        describe_schema(table="staged_books", search="pratchett")


# -------------------------------------------------- over a read-only session

def test_every_level_works_read_only(tmp_path):
    db.close_connection()
    path = tmp_path / "library.duckdb"
    try:
        with db.session(path):
            for export in EXPORTS:
                ingest_file(export)

        with db.session(path, read_only=True):
            assert describe_schema().tables
            assert describe_schema(table="staged_books").table.columns
            found = describe_schema(table="staged_books", column="authors", search="horowits")
            assert found.column.values[0].value == "Anthony Horowitz"
    finally:
        db.close_connection()
