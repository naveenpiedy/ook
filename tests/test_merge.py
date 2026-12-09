"""Merging the sites into books, reads and editions, and enriching them."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import EXPORTS
from test_resolve import EDITIONS, FakeHardcover, FakeOpenLibrary

from ook import config
from ook.core import db, merge
from ook.core.enrich import enrich_all
from ook.core.hardcover import (
    BookDetails,
    Contributor,
    EditionDetails,
    SearchHit,
    SeriesBook,
    SeriesDetails,
    SeriesEntry,
)
from ook.core.ingest import ingest_file
from ook.core.merge import ReadEvent, chosen_edition, chosen_rating, group_reads, merged_status
from ook.core.openlibrary import Work
from ook.core.resolve import match_hardcover_library, resolve_all

PRIORITY = ("storygraph", "hardcover", "goodreads")
D = date.fromisoformat


# ------------------------------------------------------------------ status

@pytest.mark.parametrize(
    ("statuses", "dated", "expected"),
    [
        ({"goodreads": "read", "storygraph": "dnf"}, False, "dnf"),         # Goodreads has no dnf
        ({"goodreads": "read", "hardcover": "dnf"}, False, "dnf"),
        ({"goodreads": "read", "storygraph": "dnf", "hardcover": "read"}, False, "read"),
        ({"goodreads": "want", "storygraph": "reading"}, False, "reading"),
        ({"hardcover": "want", "goodreads": "read"}, False, "read"),        # furthest along
        ({"hardcover": "want"}, True, "read"),                              # a finish date means read
        ({"storygraph": "reading"}, True, "reading"),                       # a re-read under way
        ({"hardcover": "paused", "goodreads": "want"}, False, "paused"),
        ({}, False, "want"),
    ],
)
def test_merged_status(statuses, dated, expected):
    assert merged_status(statuses, has_dated_read=dated) == expected


# ------------------------------------------------------------------ rating

def test_the_rating_comes_from_the_first_site_that_has_one():
    ratings = {"storygraph": None, "hardcover": 4.5, "goodreads": 5.0}
    assert chosen_rating(ratings, PRIORITY) == (4.5, "hardcover")
    assert chosen_rating(ratings, ("goodreads", "storygraph", "hardcover")) == (5.0, "goodreads")
    assert chosen_rating({}, PRIORITY) == (None, None)


# ------------------------------------------------------------------ edition

def test_two_sites_agreeing_on_an_edition_win_over_priority():
    named = [("storygraph", 1), ("hardcover", 2), ("goodreads", 2)]
    assert chosen_edition(named, PRIORITY) == (2, ["goodreads", "hardcover"])


def test_with_no_agreement_the_first_site_in_priority_decides():
    named = [("storygraph", 1), ("hardcover", 2), ("goodreads", 3)]
    assert chosen_edition(named, ("goodreads", "storygraph", "hardcover")) == (3, ["goodreads"])
    assert chosen_edition(named, PRIORITY) == (1, ["storygraph"])


def test_a_site_without_an_edition_is_passed_over():
    assert chosen_edition([("storygraph", None), ("goodreads", 7)], PRIORITY) == (7, ["goodreads"])
    assert chosen_edition([("storygraph", None)], PRIORITY) == (None, [])


def test_one_site_naming_an_edition_twice_is_not_agreement():
    """Goodreads listing a book twice, once per edition, is one site."""
    named = [("goodreads", 1), ("goodreads", 1), ("storygraph", 2)]
    assert chosen_edition(named, ("goodreads", "storygraph"))[0] == 1
    assert chosen_edition(named, ("storygraph", "goodreads"))[0] == 2


# ------------------------------------------------------------------ reads

def test_a_timezone_shift_is_one_read_and_the_later_date_wins_a_tie():
    reads = group_reads(
        [ReadEvent("goodreads", D("2024-03-09")), ReadEvent("storygraph", D("2024-03-10"), D("2024-03-02"))],
        {}, [], "read", PRIORITY,
    )
    assert len(reads) == 1
    assert (reads[0].started, reads[0].finished) == (D("2024-03-02"), D("2024-03-10"))
    assert reads[0].sources == ["goodreads", "storygraph"]


def test_the_date_most_sites_give_wins():
    reads = group_reads(
        [ReadEvent("goodreads", D("2024-03-11")), ReadEvent("storygraph", D("2024-03-10")),
         ReadEvent("hardcover", D("2024-03-10"))],
        {}, [], "read", PRIORITY,
    )
    assert [r.finished for r in reads] == [D("2024-03-10")]


def test_reads_more_than_a_week_apart_are_rereads():
    reads = group_reads(
        [ReadEvent("storygraph", D("2019-12-24")), ReadEvent("storygraph", D("2023-12-23")),
         ReadEvent("hardcover", D("2023-12-23"))],
        {}, [], "read", PRIORITY,
    )
    assert [(r.finished, r.sources) for r in reads] == [
        (D("2019-12-24"), ["storygraph"]),
        (D("2023-12-23"), ["storygraph", "hardcover"]),
    ]


def test_one_site_reading_twice_in_a_week_reads_twice():
    reads = group_reads(
        [ReadEvent("storygraph", D("2024-01-01")), ReadEvent("storygraph", D("2024-01-04"))],
        {}, [], "read", PRIORITY,
    )
    assert len(reads) == 2


def test_a_count_with_too_few_dates_adds_undated_reads():
    """Goodreads: read twice, one date. StoryGraph dated the same read."""
    reads = group_reads(
        [ReadEvent("goodreads", D("2024-03-09")), ReadEvent("storygraph", D("2024-03-10"))],
        {"goodreads": [ReadEvent("goodreads", None)]},
        [], "read", PRIORITY,
    )
    assert [(r.finished, r.sources) for r in reads] == [
        (D("2024-03-10"), ["goodreads", "storygraph"]),
        (None, ["goodreads"]),
    ]


def test_an_undated_read_another_site_dated_is_not_counted_twice():
    reads = group_reads(
        [ReadEvent("hardcover", D("2024-03-10"))],
        {"storygraph": [ReadEvent("storygraph", None)]},
        [], "read", PRIORITY,
    )
    assert len(reads) == 1


def test_a_read_in_progress_is_kept_only_while_still_reading():
    current = [ReadEvent("hardcover", None, D("2026-11-02"), "reading", edition=5)]
    assert group_reads([], {}, current, "read", PRIORITY) == []
    reads = group_reads([], {}, current, "reading", PRIORITY)
    assert [(r.status, r.started, r.edition) for r in reads] == [("reading", D("2026-11-02"), 5)]


def test_a_dnf_on_any_site_ends_that_read_as_dnf():
    reads = group_reads(
        [ReadEvent("goodreads", D("2025-05-01")), ReadEvent("storygraph", D("2025-05-02"), status="dnf")],
        {}, [], "dnf", PRIORITY,
    )
    assert reads[0].status == "dnf"


# ------------------------------------------------------------------ end to end

BOOKS = {
    501: BookDetails(
        book_id=501, slug="mort", title="Mort", subtitle="A Discworld Novel",
        description="Death takes an apprentice.", release_date="1987-11-12", release_year=1987,
        pages=272, rating=4.3, ratings_count=900, users_count=2000, users_read_count=1500,
        cover_url="https://example.test/mort.jpg", cover_color="#112233",
        genres=["Fantasy", "Humour"], moods=["funny"], tags=["Plot driven"], content_warnings=["Death"],
        series=[SeriesEntry(1018, "Discworld", 4.0), SeriesEntry(5677, "Discworld - Death", 1.0)],
        contributors=[Contributor(227859, "Terry Pratchett", "Author")],
    ),
    # Your library's thin duplicate of a comic: no cover, no credits.
    502: BookDetails(
        book_id=502, slug="batman-77", title="Batman #77", subtitle=None, description=None,
        release_date=None, release_year=None, pages=None, rating=None, ratings_count=0,
        users_count=1, users_read_count=0, cover_url=None, cover_color=None,
        genres=[], moods=[], tags=[], content_warnings=[], series=[], contributors=[],
    ),
    # The fuller record of the same issue.
    3004282: BookDetails(
        book_id=3004282, slug="batman-77-2", title="Batman #77", subtitle=None, description=None,
        release_date="2019-08-21", release_year=2019, pages=28, rating=None, ratings_count=0,
        users_count=3, users_read_count=1, cover_url="https://example.test/batman77.jpg",
        cover_color="#333647", genres=["Comics"], moods=[], tags=[], content_warnings=[],
        series=[SeriesEntry(14262, "Batman (2016) (Single Issues)", 77.0)],
        contributors=[Contributor(242317, "Tom King", "Author"), Contributor(249006, "Mikel Janín", "Penciller")],
    ),
    # No description anywhere on Hardcover: Open Library has one.
    505: BookDetails(
        book_id=505, slug="earnest", title="The Importance of Being Earnest", subtitle=None,
        description=None, release_date="1895-02-14", release_year=1895, pages=54, rating=3.9,
        ratings_count=50, users_count=80, users_read_count=60, cover_url="https://example.test/earnest.jpg",
        cover_color=None, genres=[], moods=[], tags=[], content_warnings=[], series=[],
        contributors=[Contributor(1, "Oscar Wilde", "Author")],
    ),
}
EDITION_DETAILS = {
    9001: EditionDetails(9001, 501, "Mort", None, "9780552131063", "0552131067", None, "Paperback", "Read",
                         288, None, "1987-11-12", "Corgi", "English", "en", "United Kingdom",
                         "https://example.test/mort-9001.jpg"),
}



def _entry(book_id, position, title, users, *, released="1990-01-01", year=None,
           compilation=False, canonical=None):
    return SeriesBook(book_id=book_id, position=position, title=title, release_date=released,
                      release_year=year, users_count=users, featured=True,
                      compilation=compilation, canonical_id=canonical)


#: Two series Mort is in, as Hardcover lists them: duplicates, a translation,
#: a short story at 1.5, an omnibus, and an unannounced book.
SERIES = {
    1018: SeriesDetails(1018, "Discworld", 51, 5, True, [
        _entry(9900, 1.0, "The Discworld Collection", 9999, compilation=True),
        _entry(700, 1.0, "The Colour of Magic", 5000, released="1983-11-24"),
        _entry(7001, 1.0, "La couleur de la magie", 10),
        _entry(7002, 1.0, "The Colour Of Magic", 3, canonical=700),
        _entry(7015, 1.5, "Troll Bridge", 300),
        _entry(7020, 2.0, "The Light Fantastic", 2500, released="1986-06-02"),
        _entry(7030, 3.0, "Equal Rites", 2500, released=None, year=1987),
        _entry(501, 4.0, "Mort", 3400, released="1987-11-12"),
        _entry(7050, 5.0, "Sourcery", 1800, released="1988-05-01"),
    ]),
    5677: SeriesDetails(5677, "Discworld - Death", 3, 3, None, [
        _entry(501, 1.0, "Mort", 3400, released="1987-11-12"),
        _entry(7060, 2.0, "Reaper Man", 1700, released="1991-05-01"),
        _entry(7099, 3.0, "Untitled", 400, released=None),
    ]),
}


class EnrichingHardcover(FakeHardcover):
    def __init__(self, **kwargs):
        searches = {
            "The Colour of Magic Terry Pratchett": [SearchHit(700, "The Colour of Magic", ["Terry Pratchett"])],
            "Hogfather Terry Pratchett": [SearchHit(800, "Hogfather", ["Terry Pratchett"], users_count=3000)],
            "Batman #77 Tom King": [SearchHit(3004282, "Batman #77", ["Tom King"], users_count=3)],
            "The Importance of Being Earnest Oscar Wilde": [],
        }
        super().__init__(searches=kwargs.pop("searches", searches), **kwargs)
        self.book_calls: list[list[int]] = []
        self.series_calls: list[list[int]] = []

    def books_by_id(self, ids):
        self.requests_made += 1
        self.book_calls.append(list(ids))
        return [BOOKS[i] for i in ids if i in BOOKS]

    def editions_by_id(self, ids):
        self.requests_made += 1
        return [EDITION_DETAILS[i] for i in ids if i in EDITION_DETAILS]

    def series_by_id(self, ids):
        self.requests_made += 1
        self.series_calls.append(list(ids))
        return [SERIES[i] for i in ids if i in SERIES]


class DescribingOpenLibrary(FakeOpenLibrary):
    def __init__(self):
        super().__init__(works={
            "Good Omens": [Work("OL1W", "Good Omens", ["Terry Pratchett"], ["9780060853969"])],
            "The Importance of Being Earnest": [
                Work("OL2W", "The Importance of Being Earnest", ["Oscar Wilde"], [], cover_id=99),
            ],
        })

    def description(self, work_id):
        self.requests_made += 1
        return {"OL2W": "A trivial comedy for serious people."}.get(work_id)


@pytest.fixture
def library(conn):
    """The fixture exports, resolved, enriched and merged."""
    match_hardcover_library()
    resolve_all(EnrichingHardcover(), DescribingOpenLibrary())
    enrich_all(EnrichingHardcover(), DescribingOpenLibrary())
    merge.merge_all()
    return conn


def book(title: str) -> dict:
    rows = db.query("SELECT * FROM books WHERE title = ?", [title])
    assert len(rows) == 1, (title, rows)
    return rows[0]


def reads_of(title: str) -> list[dict]:
    return db.query(
        "SELECT r.* FROM reads r JOIN books b USING (book_id) WHERE b.title = ? ORDER BY read_number",
        [title],
    )


def test_one_book_per_work_across_sites(library):
    assert db.query("SELECT count(*) AS n FROM books")[0]["n"] == 9
    mort = book("Mort")
    assert mort["sources"] == ["goodreads", "storygraph", "hardcover"]
    assert mort["book_id"] == mort["hardcover_book_id"] == 501


def test_a_timezone_shift_is_one_read_with_the_agreed_dates(library):
    [read] = reads_of("Mort")
    assert (read["started"], read["finished"]) == (D("2024-03-02"), D("2024-03-10"))
    assert read["sources"] == ["goodreads", "storygraph", "hardcover"]
    assert read["hardcover_edition_id"] == 9001
    assert read["edition_named_by"] == ["goodreads", "storygraph", "hardcover"]


def test_rereads_are_separate_reads(library):
    hogfather = reads_of("Hogfather")
    assert [(r["read_number"], r["finished"]) for r in hogfather] == [
        (1, D("2019-12-24")), (2, D("2023-12-23")),
    ]
    assert book("Hogfather")["read_count"] == 2


def test_a_reread_with_no_dates_is_still_counted(library):
    """Goodreads says Batman #77 was read twice and dates neither."""
    batman = reads_of("Batman #77")
    assert [(r["status"], r["finished"]) for r in batman] == [("read", None), ("read", None)]
    assert book("Batman #77")["status"] == "read"  # Hardcover says want


def test_a_dnf_beats_a_goodreads_read(library):
    earnest = book("The Importance of Being Earnest")
    assert earnest["status"] == "dnf"
    assert (earnest["goodreads_status"], earnest["storygraph_status"]) == ("read", "dnf")
    [read] = reads_of("The Importance of Being Earnest")
    assert (read["status"], read["started"], read["finished"]) == ("dnf", D("2025-04-28"), D("2025-05-02"))


def test_a_book_being_read_has_a_read_in_progress(library):
    [read] = reads_of("Piranesi")
    assert (read["status"], read["finished"]) == ("reading", None)
    assert book("Piranesi")["read_count"] == 0


def test_a_to_read_book_has_no_reads_and_no_edition(library):
    assert book("The Colour of Magic")["status"] == "want"
    assert reads_of("The Colour of Magic") == []
    assert db.query(
        "SELECT count(*) AS n FROM editions e JOIN books b USING (book_id) WHERE b.title LIKE 'Tomorrow%'"
    ) == [{"n": 0}]


def test_a_book_on_one_site_is_kept(library):
    stormbreaker = book("Stormbreaker")
    assert stormbreaker["sources"] == ["hardcover"]
    assert [r["finished"] for r in reads_of("Stormbreaker")] == [D("2022-01-01")]


def test_the_rating_follows_the_rating_priority(library, monkeypatch):
    mort = book("Mort")
    assert (mort["my_rating"], mort["my_rating_source"]) == (4.75, "storygraph")
    assert (mort["goodreads_rating"], mort["hardcover_rating"]) == (5.0, 4.5)

    monkeypatch.setenv(config.RATING_PRIORITY_ENV, "goodreads")
    merge.merge_all()
    assert book("Mort")["my_rating"] == 5.0


def test_the_edition_follows_the_source_priority_when_sites_disagree(library, monkeypatch):
    # Make Goodreads' and StoryGraph's Mort different editions, with
    # Hardcover agreeing with neither.
    library.execute("INSERT OR REPLACE INTO isbn_lookups VALUES ('9780552131063', 501, 1111, now())")
    library.execute("UPDATE staging_hardcover SET hardcover_edition_id = 2222 WHERE hardcover_book_id = 501")
    library.execute(
        "UPDATE staging_storygraph SET isbn13 = '9780062225719' WHERE title = 'Mort' AND row_number = 1"
    )
    merge.merge_all()
    assert reads_of("Mort")[0]["hardcover_edition_id"] == 7777  # StoryGraph first by default

    monkeypatch.setenv(config.SOURCE_PRIORITY_ENV, "goodreads,storygraph,hardcover")
    merge.merge_all()
    assert reads_of("Mort")[0]["hardcover_edition_id"] == 1111


def test_editions_are_the_ones_read_or_owned(library):
    editions = db.query("SELECT hardcover_edition_id, times_read, owned, edition_format FROM editions ORDER BY 1")
    mort = next(e for e in editions if e["hardcover_edition_id"] == 9001)
    assert (mort["times_read"], mort["owned"], mort["edition_format"]) == (1, True, "Paperback")


# ------------------------------------------------------------------ metadata

def test_books_carry_hardcovers_metadata(library):
    mort = book("Mort")
    assert mort["subtitle"] == "A Discworld Novel"
    assert mort["description"] == "Death takes an apprentice."
    assert mort["genres"] == ["Fantasy", "Humour"]
    assert (mort["series"], mort["series_position"]) == ("Discworld", 4.0)
    assert (mort["cover_url"], mort["cover_source"]) == ("https://example.test/mort.jpg", "hardcover")
    assert mort["hardcover_url"] == "https://hardcover.app/books/mort"
    assert mort["metadata_source"] == "hardcover"
    series = db.query("SELECT series, position FROM book_series WHERE book_id = 501 ORDER BY series")
    assert series == [{"series": "Discworld", "position": 4.0},
                      {"series": "Discworld - Death", "position": 1.0}]


def test_a_thin_record_borrows_from_a_fuller_one(library):
    batman = book("Batman #77")
    assert batman["book_id"] == 502  # still the record in your library
    assert (batman["cover_url"], batman["cover_source"]) == (
        "https://example.test/batman77.jpg", "hardcover_duplicate",
    )
    assert batman["authors"] == ["Tom King"]
    assert batman["metadata_source"] == "hardcover_duplicate"
    credits = db.query("SELECT name, role FROM book_contributors WHERE book_id = 502 ORDER BY position")
    assert credits == [{"name": "Tom King", "role": "Author"}, {"name": "Mikel Janín", "role": "Penciller"}]


def test_open_library_fills_a_missing_description(library):
    earnest = book("The Importance of Being Earnest")
    assert (earnest["description"], earnest["description_source"]) == (
        "A trivial comedy for serious people.", "open_library",
    )
    assert earnest["cover_source"] == "hardcover"


def test_without_metadata_the_sites_fill_in(conn):
    match_hardcover_library()
    merge.merge_all()
    colour = book("The Colour of Magic")
    assert colour["metadata_source"] == "sites"
    assert colour["authors"] == ["Terry Pratchett"]
    assert (colour["series"], colour["series_position"]) == ("Discworld", 1.0)  # from Goodreads' title


def test_enrich_fetches_only_what_is_new(library):
    again = EnrichingHardcover()
    done = enrich_all(again, DescribingOpenLibrary())
    assert (done.books_fetched, done.editions_fetched, done.books_checked_for_gaps) == (0, 0, 0)
    assert again.requests_made == 0


def test_enrich_records_ids_hardcover_does_not_have(library):
    missing = db.query("SELECT hardcover_book_id FROM hardcover_books WHERE NOT found ORDER BY 1")
    assert {row["hardcover_book_id"] for row in missing} >= {503, 504, 600}


# ------------------------------------------------------------------ the plugins

def test_merge_reports_the_library(library):
    from ook.core.plugins.library import merge as merge_plugin

    result = merge_plugin()
    assert result.books == 9
    statuses = {item.status: item.books for item in result.by_status}
    assert statuses["dnf"] == 1 and statuses["reading"] == 1
    # The fake Hardcover has metadata for Mort, Batman and Earnest only.
    assert result.books_without_metadata == 6


def test_overview_includes_the_library(library):
    from ook.core.plugins.explore import overview

    summary = overview()
    assert summary.state == "ready"
    assert summary.library.books == 9


def test_enrich_refuses_a_library_with_nothing_placed(empty_conn):
    from ook.core.errors import EmptyDatabaseError
    from ook.core.plugins.library import enrich

    with pytest.raises(EmptyDatabaseError, match="resolve"):
        enrich()


def test_a_record_with_no_author_anywhere_borrows_nothing(conn):
    """Many books share a title; without an author a match is a guess."""
    from dataclasses import replace

    # Mort only on Hardcover, its record thin, and no author anywhere.
    conn.execute("UPDATE staging_hardcover SET authors = [] WHERE hardcover_book_id = 501")
    conn.execute("DELETE FROM staging_goodreads WHERE goodreads_book_id = 1001")
    conn.execute("DELETE FROM staging_storygraph WHERE title = 'Mort'")
    thin = {**BOOKS, 501: replace(BOOKS[502], book_id=501, title="Mort")}
    hardcover = EnrichingHardcover(searches={"Mort": [SearchHit(9, "Mort", ["Terry Pratchett"])]})
    hardcover.books_by_id = lambda ids: [thin[i] for i in ids if i in thin]
    openlibrary = DescribingOpenLibrary()

    enrich_all(hardcover, openlibrary)

    assert "Mort" not in hardcover.search_calls
    assert all(title != "Mort" for title, _ in openlibrary.calls)
    assert db.query("SELECT donor_book_id FROM metadata_fallbacks WHERE hardcover_book_id = 501") == [
        {"donor_book_id": None}
    ]


# ------------------------------------------------------------------ shelves and impressions

def shelves_of(book_id: int) -> list[tuple[str, list[str]]]:
    return [
        (row["shelf"], row["sources"])
        for row in db.query("SELECT shelf, sources FROM book_shelves WHERE book_id = ? ORDER BY shelf", [book_id])
    ]


def test_one_shelf_across_sites_is_one_row(library):
    """Goodreads' "discworld", StoryGraph's "discworld", Hardcover's "Discworld"."""
    assert shelves_of(501) == [
        ("Discworld", ["goodreads", "storygraph", "hardcover"]),
        ("Favorites", ["goodreads", "storygraph", "hardcover"]),
    ]


def test_hardcover_names_the_shelf_when_it_has_it(library):
    assert shelves_of(502) == [("Batman", ["goodreads", "hardcover"]), ("Comics", ["goodreads", "hardcover"])]


def test_a_shelf_has_one_name_across_the_library(library):
    """Hogfather is on Discworld only on StoryGraph, but Hardcover names the
    shelf on Mort, so it is "Discworld" everywhere."""
    assert shelves_of(800) == [("Discworld", ["storygraph"])]


def test_a_shelf_hardcover_never_names_keeps_the_first_sites_name(library):
    library.execute("UPDATE staging_goodreads SET shelves = ['cosy-crime'] WHERE goodreads_book_id = 1005")
    merge.merge_all()
    assert shelves_of(505) == [("cosy crime", ["goodreads"])]


def test_goodreads_status_shelves_are_not_shelves(library):
    assert shelves_of(700) == [("Discworld", ["goodreads"])]  # to-read left out
    assert shelves_of(600) == []  # currently-reading left out


def test_your_impressions_combine_storygraph_and_hardcover(library):
    [mine] = db.query("SELECT * FROM my_impressions WHERE book_id = 501")
    assert mine["moods"] == ["adventurous", "funny"]
    assert (mine["pace"], mine["plot_or_character_driven"], mine["flawed_characters"]) == (
        "fast", "A mix", "It's complicated",
    )
    assert mine["sources"] == ["storygraph", "hardcover"]


def test_only_books_with_impressions_have_a_row(library):
    books = {row["book_id"] for row in db.query("SELECT book_id FROM my_impressions")}
    assert books == {501}
