"""Books written differently on each site, or outside the Latin alphabet.

The international fixtures hold five books, each on Goodreads and
StoryGraph, each spelt a little differently or in another script. With
nothing looked up on Hardcover, the merge falls back to matching rows by
title and first author, so these check that fallback: every book should
come out once, with both sites behind it.
"""

from __future__ import annotations

import pytest
from conftest import FIXTURES

from ook.core import db, merge, resolve
from ook.core.ingest import ingest_file

INTERNATIONAL = FIXTURES / "international"


@pytest.fixture
def library(empty_conn):
    for export in sorted(INTERNATIONAL.glob("*.csv")):
        ingest_file(export)
    merge.merge_all()
    return empty_conn


def test_every_book_is_merged_once_with_both_sites(library):
    books = db.query("SELECT title, sources FROM books ORDER BY title")
    assert len(books) == 5, books
    for book in books:
        assert sorted(book["sources"]) == ["goodreads", "storygraph"], book


@pytest.mark.parametrize(
    "title",
    ["Cien años de soledad", "Мастер и Маргарита", "ノルウェイの森", "The Odyssey", "Slaughterhouse-Five"],
)
def test_each_title_survives_the_trip(library, title):
    """Titles in any script come through import and merge intact."""
    found = db.query("SELECT title FROM books WHERE ook_text_key(title) = ook_text_key(?)", [title])
    assert len(found) == 1, (title, found)


def test_a_read_on_both_sites_is_one_read(library):
    reads = db.query(
        "SELECT count(*) AS n FROM reads r JOIN books b USING (book_id) WHERE b.title LIKE 'Slaughterhouse%'"
    )
    assert reads == [{"n": 1}]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Kurt Vonnegut Jr.", "vonnegut"),
        ("Martin Luther King, Jr.", "king"),
        ("Henry Louis Gates Jr", "gates"),
        ("Robert Downey Sr.", "downey"),
        ("Pope John Paul II", "paul"),
        ("Homer", "homer"),
        ("Gabriel García Márquez", "marquez"),
        ("村上春樹", "村上春樹"),
        ("  Tom     King ", "king"),
    ],
)
def test_the_surname_skips_a_generational_suffix(empty_conn, name, expected):
    """Python's surname and the SQL lookup key agree, suffix or none."""
    assert resolve.surname(name) == expected
    key = db.query("SELECT ook_lookup_key('t', [?]) AS k", [name])[0]["k"]
    assert key == f"t|{expected}"


def test_authors_agree_with_and_without_a_suffix():
    assert resolve.authors_agree("Kurt Vonnegut Jr.", ["Kurt Vonnegut"])
    assert resolve.authors_agree("Kurt Vonnegut", ["Kurt Vonnegut, Jr."])
