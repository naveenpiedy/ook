"""The book card."""

from __future__ import annotations

from datetime import date

import pytest
from test_merge import library  # noqa: F401 -- the merged, enriched fixture library

from ook.core.errors import NoResultError
from ook.core.plugins.books import AmbiguousBookError, book

D = date.fromisoformat


def test_a_book_is_found_by_its_title(library):
    card = book("Mort")
    assert (card.book_id, card.title, card.subtitle) == (501, "Mort", "A Discworld Novel")
    assert card.authors == ["Terry Pratchett"]


@pytest.mark.parametrize("which", ["mort", "  MORT  ", "importance of being earnest", "Hogfathr"])
def test_case_articles_and_small_misspellings_do_not_matter(library, which):
    assert book(which).title in {"Mort", "The Importance of Being Earnest", "Hogfather"}


def test_part_of_a_title_finds_the_book(library):
    assert book("Piranes").title == "Piranesi"


def test_a_number_is_a_book_id_when_a_book_has_it(library):
    assert book("501").title == "Mort"
    assert book("505").title == "The Importance of Being Earnest"


def test_a_number_that_is_no_book_id_is_searched_as_a_title(library):
    with pytest.raises(NoResultError, match="'1984'"):
        book("1984")


def test_a_title_matching_several_books_lists_them_with_ids(library):
    with pytest.raises(AmbiguousBookError) as error:
        book("the")
    message = str(error.value)
    assert "501: Mort" not in message  # "the" is not in Mort
    assert "505: The Importance of Being Earnest" in message
    assert "book's id" in message


def test_nothing_matching_says_so(library):
    with pytest.raises(NoResultError, match="Moby"):
        book("Moby Dick")


def test_the_card_shows_each_sites_view(library):
    sites = book("Mort").sites
    assert [(s.source, s.status, s.rating) for s in sites] == [
        ("goodreads", "read", 5.0),
        ("storygraph", "read", 4.75),
        ("storygraph", None, None),  # the extra edition StoryGraph lists
        ("hardcover", "read", 4.5),
    ]
    assert sites[0].matched_by == "hardcover_library"
    assert sites[-1].matched_by == "hardcover_export"
    assert sites[0].edition == "Paperback, Corgi, 1987"
    assert sites[0].date_finished == D("2024-03-09")  # Goodreads' day-early date


def test_the_card_shows_every_read_and_its_edition(library):
    [read] = book("Mort").reads
    assert (read.started, read.finished, read.days) == (D("2024-03-02"), D("2024-03-10"), 9)  # both days count, as in stats
    assert read.edition == "Paperback, Corgi, 1987"
    assert read.recorded_by == ["goodreads", "storygraph", "hardcover"]
    assert read.edition_named_by == ["goodreads", "storygraph", "hardcover"]


def test_undated_rereads_appear_as_reads(library):
    reads = book("Batman #77").reads
    assert [(r.read_number, r.finished) for r in reads] == [(1, None), (2, None)]


def test_the_card_shows_merged_status_rating_and_metadata(library):
    card = book("Mort")
    assert (card.status, card.my_rating, card.my_rating_source, card.read_count) == ("read", 4.75, "storygraph", 1)
    assert card.series == ["Discworld #4", "Discworld - Death #1"]
    assert card.genres == ["Fantasy", "Humour"]
    assert card.cover_url == "https://example.test/mort.jpg"
    assert card.metadata_from == "hardcover"
    assert [e.hardcover_edition_id for e in card.editions] == [9001]
    assert card.editions[0].owned is True


def test_borrowed_metadata_is_marked_with_where_it_came_from(library):
    earnest = book("The Importance of Being Earnest")
    assert earnest.description.endswith("[from open library]")
    batman = book("Batman #77")
    assert batman.metadata_from == "hardcover_duplicate"
    assert batman.cover_url == "https://example.test/batman77.jpg"  # no note: the usual source here
    assert batman.contributors == ["Mikel Janín (Penciller)"]


def test_a_dnf_shows_as_such(library):
    card = book("Earnest")
    assert card.status == "dnf"
    assert [r.status for r in card.reads] == ["dnf"]


def test_the_card_shows_your_shelves_and_impressions(library):
    card = book("Mort")
    assert card.shelves == ["Discworld", "Favorites"]
    assert card.my_impressions[:2] == ["moods: adventurous, funny", "pace: fast"]
    assert book("Piranesi").my_impressions == []
