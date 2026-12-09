"""Placing staged rows on Hardcover, with fake clients."""

from __future__ import annotations

import pytest
from conftest import GOODREADS

from ook.core import db, resolve
from ook.core.hardcover import Edition, SearchHit
from ook.core.ingest import ingest_file
from ook.core.openlibrary import Work
from ook.core.resolve import best_hit, resolve_all, titles_agree


class FakeHardcover:
    """Knows a few editions and answers a few searches; records every call."""

    def __init__(self, editions: dict[str, Edition] | None = None,
                 searches: dict[str, list[SearchHit]] | None = None):
        self.editions = editions if editions is not None else EDITIONS
        self.searches = searches if searches is not None else SEARCHES
        self.isbn_calls: list[tuple[list[str], list[str]]] = []
        self.search_calls: list[str] = []
        self.requests_made = 0

    def editions_by_isbn(self, isbn13, isbn10):
        self.requests_made += 1
        self.isbn_calls.append((list(isbn13), list(isbn10)))
        return [self.editions[isbn] for isbn in [*isbn13, *isbn10] if isbn in self.editions]

    def search_books(self, text, per_page=5):
        self.requests_made += 1
        self.search_calls.append(text)
        return self.searches.get(text, [])


class FakeOpenLibrary:
    def __init__(self, works: dict[str, list[Work]] | None = None):
        self.works = works if works is not None else WORKS
        self.calls: list[tuple[str, str | None]] = []
        self.requests_made = 0

    def search(self, title, author, limit=5):
        self.requests_made += 1
        self.calls.append((title, author))
        return self.works.get(title, [])


def edition(edition_id, book_id, isbn13=None, isbn10=None, title=None):
    return Edition(edition_id=edition_id, book_id=book_id, isbn13=isbn13, isbn10=isbn10, title=title)


MORT = edition(9001, 501, "9780552131063", "0552131067", "Mort")
EDITIONS = {
    "9780552131063": MORT,
    "0552131067": MORT,
    "9780062225719": edition(7777, 501, "9780062225719", None, "Mort"),
    "9781635575637": edition(6001, 600, "9781635575637", None, "Piranesi"),
    "9780486264783": edition(9005, 505, "9780486264783", None, "The Importance of Being Earnest"),
    "0593321200": edition(9100, 503, None, "0593321200", "Tomorrow, and Tomorrow, and Tomorrow"),
    "9780060853969": edition(9200, 900, "9780060853969", None, "Good Omens"),
}
SEARCHES = {
    "The Colour of Magic Terry Pratchett": [
        SearchHit(700, "The Colour of Magic", ["Terry Pratchett"], users_count=900),
    ],
    "Batman #77 Tom King": [
        SearchHit(502, "Batman #77", ["Tom King", "Tony S. Daniel"], users_count=1),
    ],
    "Hogfather Terry Pratchett": [
        SearchHit(801, "Terry Pratchett's Hogfather", ["Terry Pratchett"], users_count=5),
        SearchHit(799, "Hogfather", ["Terry Pratchett"], users_count=10),
        SearchHit(800, "Hogfather", ["Terry Pratchett"], users_count=3000),
    ],
}
WORKS = {
    "Good Omens": [Work("OL1W", "Good Omens", ["Terry Pratchett", "Neil Gaiman"], ["9780060853969"])],
}


def identity() -> dict[tuple[str, str], dict]:
    return {
        (row["source"], row["title"] + ("" if row["row_number"] != 2 or row["source"] != "storygraph" else " (extra)")): row
        for row in db.query("SELECT * FROM book_identity")
    }


# ------------------------------------------------------------------ end to end

def test_before_resolving_only_hardcover_rows_are_placed(conn):
    methods = {row["method"] for row in db.query("SELECT DISTINCT method FROM book_identity")}
    assert methods == {"hardcover_export", "pending"}


def test_every_row_is_placed_by_the_most_certain_evidence(conn):
    resolve_all(FakeHardcover(), FakeOpenLibrary())
    rows = identity()

    def placed(source, title):
        row = rows[(source, title)]
        return row["method"], row["hardcover_book_id"]

    assert placed("hardcover", "Mort") == ("hardcover_export", 501)
    # In your Hardcover library by title and author, so placed without asking.
    assert placed("goodreads", "Mort") == ("hardcover_library", 501)
    assert placed("storygraph", "Mort (extra)") == ("hardcover_library", 501)
    assert placed("goodreads", "Batman #77") == ("hardcover_library", 502)  # authorless there
    assert placed("storygraph", "Tomorrow, and Tomorrow, and Tomorrow") == ("hardcover_library", 503)
    # Not in your Hardcover library: ISBN, then search, then Open Library.
    assert placed("goodreads", "Piranesi") == ("isbn", 600)
    assert placed("goodreads", "The Colour of Magic") == ("search", 700)
    assert placed("storygraph", "Hogfather") == ("search", 800)  # the most-read exact title
    assert placed("storygraph", "Good Omens") == ("open_library", 900)
    assert rows[("storygraph", "Good Omens")]["openlibrary_work_id"] == "OL1W"
    assert {row["method"] for row in rows.values()} >= {
        "hardcover_library", "isbn", "search", "open_library",
    }
    assert "pending" not in {row["method"] for row in rows.values()}


def test_an_isbn_match_keeps_its_edition(conn):
    resolve_all(FakeHardcover(), FakeOpenLibrary())
    extra = identity()[("storygraph", "Mort (extra)")]
    assert extra["hardcover_edition_id"] == 7777


def test_the_same_book_on_three_sites_shares_one_id(conn):
    resolve_all(FakeHardcover(), FakeOpenLibrary())
    ids = db.query(
        "SELECT DISTINCT hardcover_book_id FROM book_identity WHERE title = 'The Importance of Being Earnest'"
    )
    assert ids == [{"hardcover_book_id": 505}]


def test_isbns_are_asked_once_and_titles_only_when_isbns_fail(conn):
    hardcover = FakeHardcover()
    done = resolve_all(hardcover, FakeOpenLibrary())
    assert done.isbns_looked_up == 9
    assert sorted(hardcover.search_calls) == [
        "Good Omens Terry Pratchett",
        "Hogfather Terry Pratchett",
        "The Colour of Magic Terry Pratchett",
    ]
    # Hardcover's own rows are never looked up.
    asked = {isbn for thirteens, tens in hardcover.isbn_calls for isbn in thirteens + tens}
    assert "0142406112" not in asked  # Stormbreaker, only on Hardcover


def test_a_second_run_asks_nothing(conn):
    resolve_all(FakeHardcover(), FakeOpenLibrary())
    again = FakeHardcover()
    done = resolve_all(again, FakeOpenLibrary())
    assert (done.isbns_looked_up, done.titles_looked_up, again.requests_made) == (0, 0, 0)


def test_retrying_asks_again_only_about_what_was_not_found(conn):
    resolve_all(FakeHardcover(searches={}), FakeOpenLibrary(works={}))
    again = FakeHardcover()
    done = resolve_all(again, FakeOpenLibrary(), retry_unresolved=True)
    assert done.titles_looked_up == 3
    asked = {isbn for thirteens, tens in again.isbn_calls for isbn in thirteens + tens}
    assert "9780552154284" in asked      # Hardcover did not know it
    assert "9780552131063" not in asked  # already placed
    assert identity()[("goodreads", "The Colour of Magic")]["method"] == "search"


def test_without_open_library_an_unplaced_title_is_not_found(conn):
    resolve_all(FakeHardcover(), None)
    assert identity()[("storygraph", "Good Omens")]["method"] == "not_found"


def test_answers_survive_a_reimport_that_renumbers_rows(tmp_path, conn):
    resolve_all(FakeHardcover(), FakeOpenLibrary())
    reordered = tmp_path / "goodreads.csv"
    lines = GOODREADS.read_text(encoding="utf-8").splitlines(keepends=True)
    # Header, then The Colour of Magic (row 2 of the original; Mort's review
    # spans two lines) before everything else.
    reordered.write_text(lines[0] + lines[3] + "".join(lines[1:3] + lines[4:]), encoding="utf-8")
    ingest_file(reordered)

    colour = db.query(
        "SELECT row_number, method, hardcover_book_id FROM book_identity "
        "WHERE source = 'goodreads' AND title = 'The Colour of Magic'"
    )
    assert colour == [{"row_number": 1, "method": "search", "hardcover_book_id": 700}]
    assert db.query("SELECT count(*) AS n FROM book_identity WHERE method = 'pending'") == [{"n": 0}]


def test_an_isbn_on_two_hardcover_editions_takes_the_lowest_edition(conn):
    duplicated = dict(EDITIONS)
    duplicated["9781635575637"] = edition(6001, 600, "9781635575637")
    hardcover = FakeHardcover(editions=duplicated)
    original = hardcover.editions_by_isbn

    def twice(isbn13, isbn10):
        found = original(isbn13, isbn10)
        return found + [edition(5999, 600, "9781635575637")]

    hardcover.editions_by_isbn = twice
    resolve_all(hardcover, FakeOpenLibrary())
    assert identity()[("goodreads", "Piranesi")]["hardcover_edition_id"] == 5999


# ------------------------------------------------------------------ your Hardcover library

def test_your_library_beats_an_isbn_that_names_a_duplicate_record(conn):
    """The Art of Batting: one site's edition belongs to a second record of
    the same book on Hardcover. The record in your library wins."""
    editions = dict(EDITIONS)
    editions["9780486264783"] = edition(4242, 9999, "9780486264783")  # the duplicate
    resolve_all(FakeHardcover(editions=editions), FakeOpenLibrary())
    earnest = identity()[("goodreads", "The Importance of Being Earnest")]
    assert (earnest["method"], earnest["hardcover_book_id"]) == ("hardcover_library", 505)
    assert earnest["hardcover_edition_id"] is None  # that edition is the other record's


def test_a_named_author_beats_an_authorless_record(conn):
    """Norse Mythology: your library holds Gaiman's book and an authorless
    record with the same title. A row by Gaiman is Gaiman's."""
    conn.execute("UPDATE staging_hardcover SET title = 'Mort', hardcover_book_id = 599 WHERE hardcover_book_id = 502")
    resolve.match_hardcover_library()
    assert identity()[("goodreads", "Mort")]["hardcover_book_id"] == 501


def test_two_books_with_one_title_and_author_are_left_to_isbn(conn):
    conn.execute(
        "UPDATE staging_hardcover SET title = 'Mort', authors = ['Terry Pratchett'], "
        "hardcover_book_id = 599 WHERE hardcover_book_id = 502"
    )
    resolve.match_hardcover_library()
    assert identity()[("goodreads", "Mort")]["method"] == "pending"
    resolve_all(FakeHardcover(), FakeOpenLibrary())
    assert identity()[("goodreads", "Mort")]["method"] == "isbn"


def test_an_import_matches_your_library_without_resolving(exports, empty_conn):
    from ook.core.plugins.library import ingest

    ingest([exports])
    mort = db.query(
        "SELECT method, hardcover_book_id FROM book_identity WHERE source = 'goodreads' AND title = 'Mort'"
    )
    assert mort == [{"method": "hardcover_library", "hardcover_book_id": 501}]


# ------------------------------------------------------------------ Open Library outcomes

def test_open_library_alone_keeps_its_work_id(conn):
    works = {"Good Omens": [Work("OL1W", "Good Omens", ["Neil Gaiman", "Terry Pratchett"], ["9999999999999"])]}
    resolve_all(FakeHardcover(), FakeOpenLibrary(works=works))
    row = identity()[("storygraph", "Good Omens")]
    assert (row["method"], row["hardcover_book_id"], row["openlibrary_work_id"]) == (
        "open_library_only", None, "OL1W",
    )


def test_open_library_isbns_vote_for_a_book(conn):
    works = {"Good Omens": [Work("OL1W", "Good Omens", ["Terry Pratchett"],
                                 ["9780060853969", "1111111111111", "2222222222222"])]}
    editions = dict(EDITIONS)
    editions["1111111111111"] = edition(1, 999, "1111111111111")  # a stray sequel
    editions["2222222222222"] = edition(2, 900, "2222222222222")
    resolve_all(FakeHardcover(editions=editions), FakeOpenLibrary(works=works))
    assert identity()[("storygraph", "Good Omens")]["hardcover_book_id"] == 900


def test_an_open_library_work_by_someone_else_is_not_taken(conn):
    works = {"Good Omens": [Work("OL2W", "Good Omens", ["Somebody Else"], ["9780060853969"])]}
    resolve_all(FakeHardcover(), FakeOpenLibrary(works=works))
    assert identity()[("storygraph", "Good Omens")]["method"] == "not_found"


# ------------------------------------------------------------------ the plugin

def test_resolve_refuses_an_empty_library(empty_conn):
    from ook.core.errors import EmptyDatabaseError
    from ook.core.plugins.library import resolve as resolve_plugin

    with pytest.raises(EmptyDatabaseError, match="ingest"):
        resolve_plugin()


def test_resolve_reports_counts_and_unplaced_rows(conn, monkeypatch):
    from ook.core.plugins import library

    monkeypatch.setattr(library, "HardcoverClient", lambda: FakeHardcover(searches={}))
    monkeypatch.setattr(library, "OpenLibraryClient", lambda: FakeOpenLibrary(works={}))
    result = library.resolve()

    counts = {item.method: item.rows for item in result.placed}
    assert counts["hardcover_export"] == 5
    assert counts["hardcover_library"] == 7  # Mort x3, Batman, Earnest x2, Tomorrow
    assert counts["not_found"] == 3
    assert result.unplaced_total == 3
    assert {row.title for row in result.unplaced} == {"The Colour of Magic", "Hogfather", "Good Omens"}


def test_overview_counts_rows_on_hardcover(conn):
    from ook.core.plugins.explore import overview

    before = {s.source: s for s in overview().sources}
    assert (before["hardcover"].on_hardcover, before["goodreads"].not_looked_up) == (5, 5)
    resolve_all(FakeHardcover(), FakeOpenLibrary())
    after = {s.source: s for s in overview().sources}
    assert (after["goodreads"].on_hardcover, after["goodreads"].not_looked_up) == (5, 0)


# ------------------------------------------------------------------ matching

@pytest.mark.parametrize(
    ("mine", "theirs", "agree"),
    [
        ("Hogfather", "Hogfather", True),
        ("The Blood of Olympus", "The Blood Of Olympus", True),
        ("Thief of Time", "Thief Of Time", True),
        ("Final Empire", "The Final Empire", True),                      # article
        ("I Have the Streets", "I Have the Streets: A Kutti Cricket Story", True),
        ("Mistborn: The Final Empire", "Mistborn", True),
        ("Mistborn: Secret History", "Mistborn: The Final Empire", False),
        ("Untitled", "Untitled Percy Jackson and the Olympians #8", False),
        ("Hogfather", "Terry Pratchett's Hogfather", False),
        ("Días", "Dias", True),                                          # accents
        ("The Art of Batting: The Craft of Cricket’s Greatest",
         "The Art of Batting: The Craft of Cricket's Greatest", True),     # curly apostrophe
    ],
)
def test_titles_agree(mine, theirs, agree):
    assert titles_agree(mine, theirs) is agree


def test_an_alternative_title_counts():
    assert titles_agree("The Final Empire", "Mistborn", ["Mistborn: The Final Empire", "The Final Empire"])


def test_a_hits_own_title_beats_a_more_popular_alternative_title():
    hits = [
        SearchHit(1, "The Fellowship of the Ring", ["J.R.R. Tolkien"],
                  alternative_titles=["The Two Towers"], users_count=9000),
        SearchHit(2, "The Two Towers", ["J.R.R. Tolkien"], users_count=5000),
    ]
    assert best_hit("The Two Towers", "J.R.R. Tolkien", hits).book_id == 2


def test_an_alternative_title_is_used_when_nothing_else_agrees():
    hits = [SearchHit(3, "Untitled Percy Jackson and the Olympians #8", ["Rick Riordan"],
                      alternative_titles=["Untitled"])]
    assert best_hit("Untitled", "Rick Riordan", hits).book_id == 3


def test_best_hit_needs_an_author_in_common():
    hits = [SearchHit(1, "Norse Mythology", ["Jackson Crawford"], users_count=4)]
    assert best_hit("Norse Mythology", "Neil Gaiman", hits) is None


def test_best_hit_matches_an_author_who_is_not_listed_first():
    hits = [SearchHit(1, "Days at the Morisaki Bookshop", ["Eric Ozawa", "Satoshi Yagisawa"])]
    assert best_hit("Days at the Morisaki Bookshop", "Satoshi Yagisawa", hits).book_id == 1


def test_the_text_key_matches_the_schema_macro(empty_conn):
    for text in ["Mistborn: The Final Empire", "Días de Morisaki", "Cricket’s", "  J.R.R.  "]:
        sql = db.query("SELECT ook_text_key(?) AS k", [text])[0]["k"]
        assert resolve.text_key(text) == sql, text
