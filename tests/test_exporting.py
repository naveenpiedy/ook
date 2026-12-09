"""The to-read export: files that bring each site's to-read list into line."""

from __future__ import annotations

import json
from datetime import date

import pytest
from conftest import GOODREADS, STORYGRAPH
from test_cli import runner
from test_merge import library  # noqa: F401 -- library is a fixture

from ook import config
from ook.cli import build_app
from ook.core import db, merge
from ook.core.errors import EmptyDatabaseError
from ook.core.exporting import GOODREADS_COLUMNS, isbn10_to_13
from ook.core.ingest import _read_csv, detect_source, ingest_file, parse_goodreads
from ook.core.plugins.corrections import correct
from ook.core.plugins.exports import to_read_export

SITES = ("goodreads", "storygraph", "hardcover")


def titles(result, site: str) -> list[str]:
    [file] = [f for f in result.sites if f.site == site]
    return [book.title for book in file.books]


def rows_of(path) -> list[dict[str, str]]:
    _, records = _read_csv(path, path.read_bytes())
    return records


# ------------------------------------------------------------------ what goes where

def test_each_site_gets_only_the_to_read_books_it_lacks(library, tmp_path):
    """The library wants three books: The Colour of Magic (Goodreads only),
    Good Omens (StoryGraph only) and Tomorrow, and Tomorrow, and Tomorrow
    (StoryGraph and Hardcover)."""
    result = to_read_export(tmp_path)
    assert result.to_read == 3
    assert titles(result, "goodreads") == ["Tomorrow, and Tomorrow, and Tomorrow", "Good Omens"]
    assert titles(result, "storygraph") == ["The Colour of Magic"]
    assert titles(result, "hardcover") == ["The Colour of Magic", "Good Omens"]
    for site in SITES:
        assert [r["Title"] for r in rows_of(tmp_path / f"{site}.csv")] == titles(result, site)


def test_books_read_somewhere_are_never_put_back_on_a_to_read_list(library, tmp_path):
    """Hardcover still has Batman #77 as to-read, but Goodreads has it read:
    it must not reach StoryGraph as to-read."""
    result = to_read_export(tmp_path)
    exported = {title for site in SITES for title in titles(result, site)}
    assert exported.isdisjoint({"Batman #77", "Mort", "Piranesi", "Hogfather",
                                "Stormbreaker", "The Importance of Being Earnest"})
    assert result.elsewhere == []


def test_a_to_read_book_a_site_has_under_another_status_is_listed_to_fix_by_hand(library, tmp_path):
    correct("Mort", status="want")
    merge.merge_all()
    result = to_read_export(tmp_path)
    assert {(e.title, e.site, e.status) for e in result.elsewhere} == {
        ("Mort", "goodreads", "read"), ("Mort", "storygraph", "read"), ("Mort", "hardcover", "read"),
    }
    assert all("Mort" not in titles(result, site) for site in SITES)


def test_a_site_never_imported_gets_no_file(empty_conn, tmp_path):
    """Without its export, ook cannot tell what a site lacks: every book
    would look missing and be added again."""
    ingest_file(GOODREADS)
    ingest_file(STORYGRAPH)
    merge.merge_all()
    result = to_read_export(tmp_path)
    [hardcover] = [f for f in result.sites if f.site == "hardcover"]
    assert hardcover.path is None and hardcover.books == []
    assert not (tmp_path / "hardcover.csv").exists()
    assert (tmp_path / "goodreads.csv").exists()


def test_a_site_lacking_nothing_gets_a_file_with_no_books(library, tmp_path):
    """So a file left from an earlier run is never imported a second time."""
    (tmp_path / "goodreads.csv").write_text("left from before", encoding="utf-8")
    correct("Good Omens", status="read")
    correct("Tomorrow, and Tomorrow, and Tomorrow", status="read")
    merge.merge_all()
    result = to_read_export(tmp_path)
    assert titles(result, "goodreads") == []
    assert rows_of(tmp_path / "goodreads.csv") == []


def test_the_default_folder_is_inside_the_output_folder(library, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "output_dir", lambda: tmp_path / "output")
    result = to_read_export()
    assert result.folder == str(tmp_path / "output" / "to-read")
    assert (tmp_path / "output" / "to-read" / "storygraph.csv").exists()


def test_an_empty_library_is_refused(empty_conn, tmp_path):
    with pytest.raises(EmptyDatabaseError, match="ook merge"):
        to_read_export(tmp_path)


# ------------------------------------------------------------------ the rows

def test_the_files_have_goodreads_export_columns_in_order(library, tmp_path):
    to_read_export(tmp_path)
    expected = GOODREADS.read_text(encoding="utf-8-sig").splitlines()[0]
    assert ",".join(GOODREADS_COLUMNS) == expected
    for site in SITES:
        assert (tmp_path / f"{site}.csv").read_text(encoding="utf-8").splitlines()[0] == expected


def test_the_files_read_back_as_goodreads_to_read_rows(library, tmp_path):
    """ook's own Goodreads importer stands in for the sites': every row must
    parse, as to-read, with what was written."""
    to_read_export(tmp_path)
    path = tmp_path / "goodreads.csv"
    header, records = _read_csv(path, path.read_bytes())
    assert detect_source(header) == "goodreads"
    parsed = {row["title"]: row for row in map(parse_goodreads, records)}
    tomorrow = parsed["Tomorrow, and Tomorrow, and Tomorrow"]
    assert (tomorrow["status"], tomorrow["exclusive_shelf"]) == ("want", "to-read")
    assert tomorrow["authors"] == ["Gabrielle Zevin"]
    assert (tomorrow["isbn10"], tomorrow["isbn13"]) == ("0593321200", None)
    assert tomorrow["date_added"] == date(2025, 1, 5)
    assert tomorrow["read_count"] == 0
    assert parsed["Good Omens"]["authors"] == ["Terry Pratchett", "Neil Gaiman"]


def test_goodreads_own_id_goes_to_the_other_sites(library, tmp_path):
    to_read_export(tmp_path)
    [colour] = rows_of(tmp_path / "storygraph.csv")
    assert (colour["Book Id"], colour["Author l-f"]) == ("1002", "Pratchett, Terry")
    assert all(row["Book Id"] == "" for row in rows_of(tmp_path / "goodreads.csv"))


def test_a_book_without_an_isbn_is_listed_to_check(library, tmp_path):
    result = to_read_export(tmp_path)
    [storygraph] = [f for f in result.sites if f.site == "storygraph"]
    assert storygraph.without_isbn == ["The Colour of Magic"]
    [colour] = rows_of(tmp_path / "storygraph.csv")
    assert (colour["ISBN"], colour["ISBN13"]) == ('=""', '=""')


@pytest.fixture
def tomorrow_on_two_editions(library):
    library.execute(
        "UPDATE staging_storygraph SET isbn13 = '9780593321201', isbn10 = NULL "
        "WHERE title = 'Tomorrow, and Tomorrow, and Tomorrow'"
    )
    library.execute(
        "UPDATE staging_hardcover SET isbn13 = '9780593466490', isbn10 = '0593466497' "
        "WHERE title = 'Tomorrow, and Tomorrow, and Tomorrow'"
    )
    return library


def test_both_isbns_come_from_the_first_site_in_source_priority(tomorrow_on_two_editions, tmp_path):
    """By default StoryGraph comes before Hardcover. Its copy has no ISBN-10,
    and Hardcover's is not borrowed: the two would name different editions."""
    [book] = to_read_export(tmp_path).sites[0].books[:1]
    assert (book.isbn13, book.isbn10) == ("9780593321201", None)


def test_source_priority_picks_the_copy(tomorrow_on_two_editions, tmp_path, monkeypatch):
    monkeypatch.setenv(config.SOURCE_PRIORITY_ENV, "hardcover")
    [book] = to_read_export(tmp_path).sites[0].books[:1]
    assert (book.isbn13, book.isbn10) == ("9780593466490", "0593466497")


@pytest.mark.parametrize(("isbn10", "isbn13"), [
    ("0593135202", "9780593135204"),
    ("080442957X", "9780804429573"),
    ("3423026189", "9783423026185"),
])
def test_an_isbn10_converts_to_its_isbn13(isbn10, isbn13):
    assert isbn10_to_13(isbn10) == isbn13


def test_an_isbn10_of_another_edition_is_dropped(library, tmp_path, monkeypatch):
    """Hardcover's export can pair one edition's ISBN-13 with another's
    ISBN-10 (Dune: the Ace paperback and a German translation)."""
    library.execute(
        "UPDATE staging_hardcover SET isbn13 = '9780593321201', isbn10 = '3423026189' "
        "WHERE title = 'Tomorrow, and Tomorrow, and Tomorrow'"
    )
    monkeypatch.setenv(config.SOURCE_PRIORITY_ENV, "hardcover")
    [book] = to_read_export(tmp_path).sites[0].books[:1]
    assert (book.isbn13, book.isbn10) == ("9780593321201", None)
    [row] = [r for r in rows_of(tmp_path / "goodreads.csv") if r["Title"] == book.title]
    assert (row["ISBN"], row["ISBN13"]) == ('=""', '="9780593321201"')


def test_a_book_with_neither_author_nor_isbn_is_left_out(library, tmp_path):
    """Like the authorless duplicate records Hardcover keeps: no site could
    match it, and it would arrive as an empty second copy."""
    library.execute("UPDATE books SET authors = [] WHERE title = 'Good Omens'")
    result = to_read_export(tmp_path)
    [goodreads] = [f for f in result.sites if f.site == "goodreads"]
    assert goodreads.left_out == ["Good Omens"]
    assert titles(result, "goodreads") == ["Tomorrow, and Tomorrow, and Tomorrow"]
    assert [r["Title"] for r in rows_of(tmp_path / "goodreads.csv")] == ["Tomorrow, and Tomorrow, and Tomorrow"]


def test_an_authorless_book_with_an_isbn_is_kept(library, tmp_path):
    library.execute("UPDATE books SET authors = [] WHERE title = 'Tomorrow, and Tomorrow, and Tomorrow'")
    result = to_read_export(tmp_path)
    assert "Tomorrow, and Tomorrow, and Tomorrow" in titles(result, "goodreads")
    assert result.sites[0].left_out == []


def test_runs_of_spaces_in_author_names_are_collapsed(library, tmp_path):
    library.execute(
        "UPDATE books SET authors = ['Gabrielle  Zevin', ' Neil   Gaiman '] "
        "WHERE title = 'Tomorrow, and Tomorrow, and Tomorrow'"
    )
    result = to_read_export(tmp_path)
    assert result.sites[0].books[0].author == "Gabrielle Zevin"
    [row] = [r for r in rows_of(tmp_path / "goodreads.csv") if r["Title"].startswith("Tomorrow")]
    assert (row["Author"], row["Author l-f"], row["Additional Authors"]) == (
        "Gabrielle Zevin", "Zevin, Gabrielle", "Neil Gaiman",
    )


# ------------------------------------------------------------------ the CLI

def test_the_cli_writes_the_files(library, tmp_path):
    result = runner.invoke(build_app(), ["to-read-export", "--folder", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    assert [site["site"] for site in json.loads(result.output)["sites"]] == list(SITES)
    assert {p.name for p in tmp_path.iterdir()} == {f"{site}.csv" for site in SITES}
    assert db.query("SELECT count(*) AS n FROM books")[0]["n"] == 9
