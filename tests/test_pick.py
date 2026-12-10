"""Picking what to read next from the to-read list.

The fixture library, with its to-read books given metadata and a few more
added: The Colour of Magic is next in Discworld (Mort is read); Good Omens
shares Pratchett, whom the reader rates 4.5 over two books; the rest are by
authors never read, so they sit at the reader's average of 4.0.
"""

from __future__ import annotations

import json

import pytest
from test_cli import runner
from test_merge import library  # noqa: F401 -- library is a fixture

from ook.cli import build_app
from ook.core.errors import OokError
from ook.core.plugins.pick import genre_key, pick

TO_READ = [
    # book_id, title, authors, pages, genres, moods, community, added, released
    (700, "The Colour of Magic", ["Terry Pratchett"], 288, ["Fantasy", "Humour"], ["funny", "adventurous"], 3.9, "2024-02-02", "1983-11-24"),
    (900, "Good Omens", ["Terry Pratchett", "Neil Gaiman"], 412, ["Fantasy", "Humor"], ["funny", "Dark"], 4.2, "2025-01-06", "1990-05-01"),
    (503, "Tomorrow, and Tomorrow, and Tomorrow", ["Gabrielle Zevin"], 480, ["Literary Fiction"], ["emotional", "reflective"], 4.3, "2025-01-05", "2022-07-05"),
    (960, "A Short One", ["Agatha Christie"], 150, ["Mystery"], [], 4.5, "2020-01-01", "1930-01-01"),
    (961, "Untitled Sequel", ["Somebody"], None, ["Fantasy"], ["funny"], None, "2026-01-01", None),
    (962, "Unknown Length", ["Someone New"], None, ["Fantasy"], ["funny"], 4.0, "2023-01-01", "2001-01-01"),
]


@pytest.fixture
def shelf(library):
    library.execute("UPDATE books SET my_rating = NULL")
    for title, authors, rating in [
        ("Mort", ["Terry Pratchett"], 5.0),
        ("Hogfather", ["Terry Pratchett"], 4.0),
        ("Batman #77", ["Tom King"], 3.0),
        ("Stormbreaker", ["Anthony Horowitz"], 4.0),
    ]:
        library.execute("UPDATE books SET authors = ?, my_rating = ? WHERE title = ?", [authors, rating, title])
    for book_id, title, authors, pages, genres, moods, community, added, released in TO_READ:
        library.execute("DELETE FROM books WHERE book_id = ?", [book_id])
        library.execute(
            "INSERT INTO books (book_id, title, authors, status, pages, genres, moods, community_rating, "
            "date_added, release_date, read_count, owned, sources, content_warnings, tags, metadata_source) "
            "VALUES (?, ?, ?, 'want', ?, ?, ?, ?, ?::DATE, ?::DATE, 0, false, ['goodreads'], [], [], 'test')",
            [book_id, title, authors, pages, genres, moods, community, added, released],
        )
    return library


def titles(result) -> list[str]:
    return [p.title for p in result.picks]


# ------------------------------------------------------------------ ranking

def test_the_ranking(shelf):
    """Series next first; then author rating; then Hardcover readers."""
    result = pick(limit=10)
    assert titles(result) == [
        "The Colour of Magic",                    # next in Discworld
        "Good Omens",                             # Pratchett, rated 4.5
        "A Short One",                            # 4.5 with readers
        "Tomorrow, and Tomorrow, and Tomorrow",   # 4.3
        "Unknown Length",                         # 4.0
    ]
    assert (result.to_read, result.matched, result.unreleased) == (6, 5, 1)


def test_each_pick_says_why(shelf):
    colour, omens = pick(limit=2).picks
    assert colour.next_in_series is True
    assert colour.reasons[0] == "next in Discworld (you have read 1 of 5)"
    assert omens.reasons[0] == "you rate Terry Pratchett 4.5 over 2 books (your average is 4.00)"
    assert omens.reasons[1] == "Hardcover readers rate it 4.20"
    assert omens.reasons[2].startswith("on your list ")
    assert (omens.author_rating, omens.community_rating) == (4.5, 4.2)


def test_an_unread_author_sits_at_the_average(shelf):
    """Neither rewarded nor held back: A Short One outranks Tomorrow only
    on readers' rating, and gives no author reason."""
    short = next(p for p in pick(limit=10).picks if p.title == "A Short One")
    assert short.author_rating is None
    assert not any(r.startswith("you rate") for r in short.reasons)


def test_ties_go_to_the_book_that_has_waited_longest(shelf):
    shelf.execute("UPDATE books SET community_rating = 4.3 WHERE book_id = 960")
    assert titles(pick(limit=10))[2:4] == ["A Short One", "Tomorrow, and Tomorrow, and Tomorrow"]
    shelf.execute("UPDATE books SET date_added = '2026-06-01' WHERE book_id = 960")
    assert titles(pick(limit=10))[2:4] == ["Tomorrow, and Tomorrow, and Tomorrow", "A Short One"]


def test_an_unpublished_book_is_never_picked(shelf):
    assert "Untitled Sequel" not in titles(pick(limit=10))
    assert "Untitled Sequel" not in titles(pick(mood="funny", limit=10))


def test_a_book_with_no_hardcover_data_counts_as_published(shelf):
    """Not looked up, so no date: nothing says it is unannounced."""
    shelf.execute("UPDATE books SET metadata_source = 'sites' WHERE book_id = 961")
    result = pick(limit=10)
    assert "Untitled Sequel" in titles(result)
    assert result.unreleased == 0


def test_limit(shelf):
    assert len(pick(limit=2).picks) == 2


# ------------------------------------------------------------------ filters

def test_by_mood(shelf):
    result = pick(mood="funny", limit=10)
    assert titles(result) == ["The Colour of Magic", "Good Omens", "Unknown Length"]
    assert result.without_moods == 1      # A Short One carries none
    assert result.picks[0].moods == ["funny"]


def test_every_mood_asked_for_is_needed_whatever_its_case(shelf):
    assert titles(pick(mood="Funny, dark", limit=10)) == ["Good Omens"]


def test_by_genre_as_part_of_a_name_in_either_spelling(shelf):
    assert titles(pick(genre="fantasy", limit=10)) == ["The Colour of Magic", "Good Omens", "Unknown Length"]
    result = pick(genre="fantasy,humor", limit=10)
    assert titles(result) == ["The Colour of Magic", "Good Omens"]
    assert result.picks[0].genres == ["Fantasy", "Humour"]


def test_by_length(shelf):
    assert titles(pick(length="short", limit=10)) == ["A Short One"]
    assert titles(pick(length="medium", limit=10)) == ["The Colour of Magic", "Good Omens"]
    result = pick(length="long", limit=10)
    assert titles(result) == ["Tomorrow, and Tomorrow, and Tomorrow"]
    assert result.without_pages == 1      # Unknown Length


def test_filters_combine(shelf):
    assert titles(pick(mood="funny", genre="humour", length="medium", limit=10)) == [
        "The Colour of Magic", "Good Omens",
    ]


def test_an_unknown_mood_lists_the_moods_there_are(shelf):
    with pytest.raises(OokError, match="mood 'cozy'. Moods there: funny,"):
        pick(mood="cozy")


def test_an_unknown_genre_lists_the_common_ones(shelf):
    with pytest.raises(OokError, match="contains 'western'. The most common there: Fantasy"):
        pick(genre="western")


@pytest.mark.parametrize(("name", "key"), [
    ("Humour", "humor"),
    ("Science Fiction & Fantasy", "sciencefictionfantasy"),
    ("Colour", "color"),
])
def test_genre_key(name, key):
    assert genre_key(name) == key


# ------------------------------------------------------------------ the CLI

def test_the_cli(shelf):
    result = runner.invoke(build_app(), ["pick", "--mood", "funny", "--length", "medium", "--json"])
    assert result.exit_code == 0, result.output
    assert [p["title"] for p in json.loads(result.output)["picks"]] == ["The Colour of Magic", "Good Omens"]


# ------------------------------------------------------------------ series order

@pytest.fixture
def trilogy(shelf):
    """A trilogy not started, and two more Discworld books: Equal Rites (3),
    and Reaper Man (11), next in Discworld - Death after Mort."""
    shelf.execute("UPDATE books SET series = 'Discworld', series_position = 1 WHERE book_id = 700")
    for book_id, title, series, position, moods, community in [
        (970, "The Fellowship of the Ring", "The Lord of the Rings", 1, ["adventurous"], 4.4),
        (971, "The Two Towers", "The Lord of the Rings", 2, ["dark"], 4.5),
        (972, "The Return of the King", "The Lord of the Rings", 3, ["dark"], 4.6),
        (7030, "Equal Rites", "Discworld", 3, ["funny"], 3.8),
        (7060, "Reaper Man", "Discworld", 11, ["funny"], 4.3),
    ]:
        shelf.execute(
            "INSERT INTO books (book_id, title, authors, status, pages, genres, moods, community_rating, "
            "date_added, release_date, series, series_position, read_count, owned, sources, "
            "content_warnings, tags, metadata_source) "
            "VALUES (?, ?, ['Somebody'], 'want', 300, ['Fantasy'], ?, ?, '2024-01-01', '1990-01-01', ?, ?, "
            "0, false, ['goodreads'], [], [], 'test')",
            [book_id, title, moods, community, series, position],
        )
    return shelf


def test_a_later_book_waits_for_an_earlier_one_on_the_list(trilogy):
    result = pick(limit=20)
    assert "The Fellowship of the Ring" in titles(result)
    assert not {"The Two Towers", "The Return of the King", "Equal Rites"} & set(titles(result))
    assert result.held_back == 3
    fellowship = next(p for p in result.picks if p.title == "The Fellowship of the Ring")
    assert "first of its series on your list: then The Two Towers, The Return of the King" in fellowship.reasons


def test_a_filter_never_hands_over_a_later_book(trilogy):
    """Only the second and third books are dark; the first still holds them."""
    assert not {"The Two Towers", "The Return of the King"} & set(titles(pick(mood="dark", limit=20)))


def test_the_next_book_of_a_series_in_progress_is_never_held_back(trilogy):
    """Reaper Man is Discworld 11, behind The Colour of Magic, but next in
    Discworld - Death."""
    reaper = next(p for p in pick(limit=20).picks if p.title == "Reaper Man")
    assert reaper.next_in_series is True
    assert reaper.reasons[0] == "next in Discworld - Death (you have read 1 of 2)"


# ------------------------------------------------------------------ taste

def test_taste_orders_books_by_authors_never_read(shelf):
    """Fantasy and funny are rated above the usual, Mystery and tense
    below: Unknown Length (Fantasy, funny) rises past A Short One (Mystery),
    which readers rate higher. Authors the reader knows keep their place."""
    for title, genres, moods in [
        ("Mort", ["Fantasy"], ["funny"]),
        ("Hogfather", ["Fantasy"], ["funny"]),
        ("Batman #77", ["Mystery"], ["tense"]),
        ("Stormbreaker", ["Mystery"], ["tense"]),
    ]:
        shelf.execute("UPDATE books SET genres = ?, moods = ? WHERE title = ?", [genres, moods, title])
    result = pick(limit=10)
    assert titles(result) == [
        "The Colour of Magic", "Good Omens",
        "Unknown Length", "Tomorrow, and Tomorrow, and Tomorrow", "A Short One",
    ]
    unknown, short = result.picks[2], result.picks[4]
    assert unknown.taste_fit == 0.2
    assert "fits your taste: Fantasy +0.20, funny +0.20" in unknown.reasons
    assert short.taste_fit == -0.2
    assert "less your taste: Mystery -0.20" in short.reasons
    assert result.picks[3].taste_fit is None
