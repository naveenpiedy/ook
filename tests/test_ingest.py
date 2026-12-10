"""Importing exports from Goodreads, StoryGraph and Hardcover."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import FIXTURES, GOODREADS, HARDCOVER, STORYGRAPH

from ook.core import db, ingest
from ook.core.ingest import ExportFormatError, ingest_file
from ook.core.plugins.library import ingest as ingest_plugin


def one(sql: str, params: list | None = None) -> dict:
    rows = db.query(sql, params)
    assert len(rows) == 1, rows
    return rows[0]


# ------------------------------------------------------------------ detection

@pytest.mark.parametrize(
    ("path", "source"),
    [(GOODREADS, "goodreads"), (STORYGRAPH, "storygraph"), (HARDCOVER, "hardcover")],
)
def test_each_site_is_recognised_by_its_columns(path, source):
    assert ingest.source_of(path) == source


def test_an_unrecognised_csv_is_refused(tmp_path, empty_conn):
    other = tmp_path / "letterboxd.csv"
    other.write_text("Date,Name,Year,Letterboxd URI\n2024-01-01,Heat,1995,x\n", encoding="utf-8")
    with pytest.raises(ExportFormatError, match="not an export ook recognises"):
        ingest_file(other)


def test_a_missing_required_column_is_named(tmp_path, empty_conn):
    text = GOODREADS.read_text(encoding="utf-8").replace(",Read Count,", ",Times Read,", 1)
    broken = tmp_path / "goodreads.csv"
    broken.write_text(text, encoding="utf-8")
    with pytest.raises(ExportFormatError, match="'Read Count'"):
        ingest_file(broken)


def test_a_file_that_is_not_utf8_says_to_export_again(tmp_path, empty_conn):
    saved = tmp_path / "goodreads.csv"
    saved.write_bytes(GOODREADS.read_text(encoding="utf-8").encode("utf-16"))
    with pytest.raises(ExportFormatError, match="not UTF-8"):
        ingest_file(saved)


def test_a_bad_value_names_the_row_and_changes_nothing(tmp_path, conn):
    before = one("SELECT count(*) AS n FROM staging_goodreads")["n"]
    text = GOODREADS.read_text(encoding="utf-8").replace("2024/03/09", "next tuesday", 1)
    broken = tmp_path / "goodreads.csv"
    broken.write_text(text, encoding="utf-8")

    with pytest.raises(ExportFormatError, match="row 1: expected a date"):
        ingest_file(broken)
    assert one("SELECT count(*) AS n FROM staging_goodreads")["n"] == before


# ------------------------------------------------------------------ Goodreads

def test_goodreads_rows_are_typed_and_cleaned(conn):
    mort = one("SELECT * FROM staging_goodreads WHERE goodreads_book_id = 1001")
    assert mort["title"] == "Mort"
    assert (mort["series"], mort["series_position"]) == ("Discworld", 4.0)
    assert (mort["isbn10"], mort["isbn13"]) == ("0552131067", "9780552131063")
    assert mort["my_rating"] == 5.0
    assert mort["date_finished"] == date(2024, 3, 9)
    assert mort["date_started"] is None
    assert mort["shelves"] == ["discworld", "favorites"]
    assert mort["owned"] is True
    assert mort["review"] == "Loved it.\nDeath is wonderful."


def test_goodreads_unrated_and_isbnless_books_are_null_not_zero(conn):
    colour = one("SELECT * FROM staging_goodreads WHERE goodreads_book_id = 1002")
    assert colour["my_rating"] is None
    assert colour["isbn10"] is None and colour["isbn13"] is None
    assert colour["status"] == "want"
    assert colour["pages"] is None


def test_goodreads_names_lose_their_runs_of_spaces(conn):
    batman = one("SELECT * FROM staging_goodreads WHERE goodreads_book_id = 1003")
    assert batman["authors"] == ["Tom King", "Tony S. Daniel", "Mikel Janín"]
    assert batman["contributors"] == [
        {"name": "Tom King", "role": "Author"},
        {"name": "Tony S. Daniel", "role": None},
        {"name": "Mikel Janín", "role": None},
    ]


def test_a_custom_exclusive_shelf_counts_as_read_once_read(conn):
    batman = one("SELECT * FROM staging_goodreads WHERE goodreads_book_id = 1003")
    assert batman["exclusive_shelf"] == "comics"
    assert batman["status"] == "read"
    assert batman["read_count"] == 2


def test_goodreads_statuses(conn):
    statuses = {
        row["goodreads_book_id"]: row["status"]
        for row in db.query("SELECT goodreads_book_id, status FROM staging_goodreads")
    }
    assert statuses == {1001: "read", 1002: "want", 1003: "read", 1004: "reading", 1005: "read"}


def test_goodreads_spoilers_and_private_notes(conn):
    earnest = one("SELECT * FROM staging_goodreads WHERE goodreads_book_id = 1005")
    assert earnest["review_has_spoilers"] is True
    assert earnest["private_notes"] == "Assigned at school."
    assert earnest["original_publication_year"] == 1895


# ------------------------------------------------------------------ StoryGraph

def test_storygraph_read_with_start_and_finish(conn):
    mort = one("SELECT * FROM staging_storygraph WHERE row_number = 1")
    assert mort["reads"] == [{"started": date(2024, 3, 2), "finished": date(2024, 3, 10)}]
    assert (mort["date_started"], mort["date_finished"]) == (date(2024, 3, 2), date(2024, 3, 10))
    assert mort["my_rating"] == 4.75
    assert mort["moods"] == ["adventurous", "funny"]
    assert mort["pace"] == "fast"
    assert mort["flawed_characters"] == "It's complicated"
    assert mort["owned"] is True


def test_storygraph_extra_edition_rows_have_no_status(conn):
    extra = one("SELECT * FROM staging_storygraph WHERE row_number = 2")
    assert extra["title"] == "Mort"
    assert extra["status"] is None
    assert extra["reads"] == []
    assert extra["tags"] == ["discworld"]


def test_storygraph_rereads_are_kept_oldest_first(conn):
    hogfather = one("SELECT * FROM staging_storygraph WHERE title = 'Hogfather'")
    assert hogfather["reads"] == [
        {"started": None, "finished": date(2019, 12, 24)},
        {"started": date(2023, 12, 18), "finished": date(2023, 12, 23)},
    ]
    assert hogfather["date_finished"] == date(2023, 12, 23)
    assert hogfather["read_count"] == 2


def test_storygraph_did_not_finish(conn):
    earnest = one("SELECT * FROM staging_storygraph WHERE title = 'The Importance of Being Earnest'")
    assert earnest["status"] == "dnf"
    assert earnest["read_status"] == "did-not-finish"
    assert earnest["date_finished"] == date(2025, 5, 2)


def test_storygraph_isbn_or_uid_is_split_by_length(conn):
    rows = {
        row["title"]: row
        for row in db.query("SELECT title, isbn_or_uid, isbn10, isbn13 FROM staging_storygraph")
    }
    assert rows["Tomorrow, and Tomorrow, and Tomorrow"]["isbn10"] == "0593321200"
    assert rows["Tomorrow, and Tomorrow, and Tomorrow"]["isbn13"] is None
    assert rows["Good Omens"]["isbn_or_uid"] == "a1b2c3d4"
    assert rows["Good Omens"]["isbn10"] is None and rows["Good Omens"]["isbn13"] is None


def test_storygraph_contributors_keep_their_roles(conn):
    tomorrow = one("SELECT * FROM staging_storygraph WHERE title LIKE 'Tomorrow%'")
    assert tomorrow["authors"] == ["Gabrielle Zevin"]
    assert tomorrow["contributors"] == [
        {"name": "Gabrielle Zevin", "role": "Author"},
        {"name": "Julian Cihi", "role": "Narrator"},
        {"name": "Jennifer Kim", "role": "Narrator"},
    ]
    omens = one("SELECT authors FROM staging_storygraph WHERE title = 'Good Omens'")
    assert omens["authors"] == ["Terry Pratchett", "Neil Gaiman"]


# ------------------------------------------------------------------ Hardcover

def test_hardcover_rows_are_typed(conn):
    mort = one("SELECT * FROM staging_hardcover WHERE hardcover_book_id = 501")
    assert (mort["series"], mort["series_position"]) == ("Discworld", 4.0)
    assert mort["genres"] == ["fantasy"]
    assert mort["moods"] == ["funny", "adventurous"]
    assert mort["lists"] == ["Discworld", "Favorites"]
    assert mort["my_rating"] == 4.5
    assert mort["review_date"] == date(2024, 3, 10)
    assert mort["publish_date"] == date(1987, 1, 1)
    assert mort["status"] == "read" and mort["hardcover_status"] == "Read"


def test_hardcover_narrators_are_contributors_not_authors(conn):
    tomorrow = one("SELECT * FROM staging_hardcover WHERE hardcover_book_id = 503")
    assert tomorrow["authors"] == ["Gabrielle Zevin"]
    assert {"name": "Jennifer Kim", "role": "Narrator"} in tomorrow["contributors"]
    assert tomorrow["duration_seconds"] == 49920
    assert tomorrow["asin"] == "B09N5S3FFC"


def test_hardcover_book_with_no_author(conn):
    batman = one("SELECT * FROM staging_hardcover WHERE hardcover_book_id = 502")
    assert batman["authors"] == []
    assert batman["status"] == "want"


def test_hardcover_series_names_with_brackets_and_without_positions(conn):
    rows = {
        row["hardcover_book_id"]: (row["series"], row["series_position"])
        for row in db.query("SELECT hardcover_book_id, series, series_position FROM staging_hardcover")
    }
    assert rows[504] == ("Alex Rider (Books)", 1.0)
    assert rows[505] == ("Dover Thrift Editions", None)


# ------------------------------------------------------------------ side by side

def test_staged_books_puts_the_sites_side_by_side(conn):
    rows = db.query(
        """
        SELECT source, status, my_rating, date_started, date_finished
        FROM staged_books WHERE isbn13 = '9780552131063' ORDER BY source
        """
    )
    assert rows == [
        {"source": "goodreads", "status": "read", "my_rating": 5.0,
         "date_started": None, "date_finished": date(2024, 3, 9)},
        {"source": "hardcover", "status": "read", "my_rating": 4.5,
         "date_started": date(2024, 3, 2), "date_finished": date(2024, 3, 10)},
        {"source": "storygraph", "status": "read", "my_rating": 4.75,
         "date_started": date(2024, 3, 2), "date_finished": date(2024, 3, 10)},
    ]


def test_staged_books_counts_every_row(conn):
    counts = {
        row["source"]: row["n"]
        for row in db.query("SELECT source, count(*) AS n FROM staged_books GROUP BY source")
    }
    assert counts == {"goodreads": 5, "storygraph": 7, "hardcover": 5}


# ------------------------------------------------------------------ re-importing

def test_reimporting_replaces_a_sites_rows(tmp_path, conn):
    smaller = tmp_path / "goodreads.csv"
    lines = GOODREADS.read_text(encoding="utf-8").splitlines(keepends=True)
    # Header plus the first book, whose review spans two lines.
    smaller.write_text("".join(lines[:3]), encoding="utf-8")

    result = ingest_file(smaller)
    assert (result.rows, result.replaced_rows, result.same_file_as_before) == (1, 5, False)
    assert one("SELECT count(*) AS n FROM staging_goodreads")["n"] == 1
    assert one("SELECT count(*) AS n FROM staging_hardcover")["n"] == 5


def test_reimporting_the_same_file_says_so(conn):
    again = ingest_file(HARDCOVER)
    assert again.same_file_as_before is True
    assert (again.rows, again.replaced_rows) == (5, 5)


def test_each_import_is_recorded(conn):
    imports = {row["source"]: row for row in db.query("SELECT * FROM imports")}
    assert set(imports) == {"goodreads", "storygraph", "hardcover"}
    assert imports["storygraph"]["file_name"] == STORYGRAPH.name
    assert imports["storygraph"]["rows"] == 7


# ------------------------------------------------------------------ the plugin

def test_ingest_takes_a_folder(exports, empty_conn):
    result = ingest_plugin([exports])
    assert sorted(item.source for item in result.imported) == ["goodreads", "hardcover", "storygraph"]
    assert db.library_state() == "ready"  # ingest ends by merging


def test_ingest_refuses_two_exports_from_one_site(tmp_path, empty_conn):
    second = tmp_path / "another.csv"
    second.write_bytes(GOODREADS.read_bytes())
    with pytest.raises(ExportFormatError, match="both goodreads exports"):
        ingest_plugin([GOODREADS, second])
    assert db.library_state() == "empty"


def test_ingest_reports_a_missing_path(tmp_path, empty_conn):
    with pytest.raises(ExportFormatError, match="No file or folder"):
        ingest_plugin([tmp_path / "nowhere.csv"])


# ------------------------------------------------------------------ values

@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Mort (Discworld, #4)", ("Mort", "Discworld", 4.0)),
        ("Thud! (Discworld #34)", ("Thud!", "Discworld", 34.0)),
        ("Eye (Series, #4.5)", ("Eye", "Series", 4.5)),
        ("Batman #77", ("Batman #77", None, None)),
        ("A Title (With Brackets)", ("A Title (With Brackets)", None, None)),
        ("Omnibus (Series, #1-3)", ("Omnibus (Series, #1-3)", None, None)),
    ],
)
def test_split_title_series(raw, expected):
    assert ingest.split_title_series(raw) == expected


@pytest.mark.parametrize(
    ("raw", "length", "expected"),
    [
        ('="9780552131063"', 13, "9780552131063"),
        ('=""', 13, None),
        ("0-552-13106-9", 10, "0552131069"),
        ("080442957x", 10, "080442957X"),
        ("9780552131063", 10, None),
    ],
)
def test_isbn(raw, length, expected):
    assert ingest.isbn(raw, length) == expected


def test_a_rating_out_of_range_is_refused():
    with pytest.raises(ValueError, match="0 to 5"):
        ingest.rating("7")


def test_an_unknown_status_is_refused_rather_than_guessed():
    with pytest.raises(ValueError, match="'Lost'"):
        ingest.parse_hardcover({"Hardcover Book ID": "1", "Title": "x", "Status": "Lost"})


def test_paused_is_its_own_status():
    row = ingest.parse_hardcover({"Hardcover Book ID": "1", "Title": "x", "Status": "Paused"})
    assert row["status"] == "paused"


def test_type_structure_covers_every_staging_column(empty_conn):
    for table in ("staging_goodreads", "staging_storygraph", "staging_hardcover"):
        columns = db.table_columns(table)
        assert set(db._structure(table, columns)) == set(columns)
    assert db.type_structure('STRUCT("name" VARCHAR, "role" VARCHAR)[]') == [
        {"name": "VARCHAR", "role": "VARCHAR"}
    ]


def test_fixtures_are_what_make_fixtures_writes(tmp_path, monkeypatch):
    """Keeps the checked-in fixtures from drifting from the script that made them."""
    import make_fixtures

    monkeypatch.setattr(make_fixtures, "FIXTURES", tmp_path)
    make_fixtures.main()
    written = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*.csv"))
    checked_in = sorted(p.relative_to(FIXTURES) for p in FIXTURES.rglob("*.csv"))
    assert written == checked_in
    for name in written:
        assert (tmp_path / name).read_bytes() == (FIXTURES / name).read_bytes(), name
