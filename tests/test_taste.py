"""Taste, on a small library written straight into the merged tables.

Seven rated reads: Pat (5, 5, 4), Agatha (3, 3), an untagged comic by Tom
(2) and a book of poems by Solo (5). A DNF and an unrated read are there
too, and must count for nothing.
"""

from __future__ import annotations

import json

import pytest
from test_cli import runner

from ook.cli import build_app
from ook.core import taste as taste_core
from ook.core.errors import OokError
from ook.core.plugins.taste import taste

BOOKS = [
    # book_id, status, rating, authors, genres, moods
    (1, "read", 5.0, ["Pat"], ["Humour", "Fantasy"], ["funny"]),
    (2, "read", 5.0, ["Pat"], ["Humor", "Fantasy"], ["funny", "Dark"]),
    (3, "read", 4.0, ["Pat"], ["Fantasy", "Humour"], ["dark"]),
    (4, "read", 3.0, ["Agatha"], ["Mystery"], ["tense"]),
    (5, "read", 3.0, ["Agatha"], ["Mystery", "Fantasy"], ["tense"]),
    (6, "read", 2.0, ["Tom"], [], []),
    (7, "read", 5.0, ["Solo"], ["Poetry"], []),
    (8, "dnf", 1.0, ["Agatha"], ["Mystery"], ["tense"]),
    (9, "read", None, ["Pat"], ["Fantasy"], ["funny"]),
]

#: The reader's own moods, from StoryGraph reviews.
MINE = {1: ["funny"], 4: ["tense", "dark"], 5: ["tense"]}


@pytest.fixture
def shelf(empty_conn):
    for book_id, status, rating, authors, genres, moods in BOOKS:
        empty_conn.execute(
            "INSERT INTO books (book_id, title, authors, status, my_rating, genres, moods, read_count, "
            "owned, sources, content_warnings, tags, metadata_source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1, false, ['storygraph'], [], [], 'test')",
            [book_id, f"Book {book_id}", authors, status, rating, genres, moods],
        )
    for book_id, moods in MINE.items():
        empty_conn.execute(
            "INSERT INTO my_impressions (book_id, moods, content_warnings, sources) VALUES (?, ?, [], ['storygraph'])",
            [book_id, moods],
        )
    return empty_conn


def group(result, kind):
    [found] = [g for g in result.groups if g.kind == kind]
    return found


def row(found, name):
    [r] = [r for r in found.above + found.below if r.name == name]
    return r


def shrunk(ratings, baseline):
    return (sum(ratings) + taste_core.PRIOR_BOOKS * baseline) / (len(ratings) + taste_core.PRIOR_BOOKS)


# ------------------------------------------------------------------ scoring

def test_only_rated_reads_count(shelf):
    result = taste()
    assert result.rated == 7
    assert row(group(result, "author"), "Agatha").books == 2   # the DNF is not one


def test_each_kind_has_its_own_baseline(shelf):
    """The untagged comic (2 stars) counts for authors, but not for genres
    or moods, or every tag would look better than average."""
    result = taste()
    assert group(result, "author").baseline == round(27 / 7, 2)
    assert group(result, "genre").baseline == round(25 / 6, 2)
    assert group(result, "mood").baseline == 4.0
    assert group(result, "my_mood").baseline == round(11 / 3, 2)
    assert [group(result, k).books for k in ("author", "genre", "mood", "my_mood")] == [7, 6, 5, 3]


def test_a_small_sample_is_pulled_towards_the_baseline(shelf):
    pat = row(group(taste(), "author"), "Pat")
    baseline = 27 / 7
    assert (pat.books, pat.average) == (3, 4.67)
    assert pat.adjusted == round(shrunk([5, 5, 4], baseline), 2)
    assert pat.difference == round(shrunk([5, 5, 4], baseline) - baseline, 2)


def test_spellings_of_a_genre_are_one_shown_as_the_commonest(shelf):
    humour = row(group(taste(), "genre"), "Humour")
    assert (humour.books, humour.average) == (3, 4.67)


def test_moods_are_grouped_whatever_their_case(shelf):
    dark = row(group(taste(), "mood"), "Dark")
    assert (dark.books, dark.average) == (2, 4.5)


def test_above_and_below_the_furthest_first(shelf):
    genres = group(taste(), "genre")
    assert [r.name for r in genres.above] == ["Humour", "Fantasy"]
    assert [r.name for r in genres.below] == ["Mystery"]


def test_too_few_books_are_not_listed(shelf):
    assert "Poetry" not in [r.name for r in group(taste(), "genre").above]
    assert "Poetry" in [r.name for r in group(taste(min_books=1), "genre").above]


def test_your_own_moods(shelf):
    mine = group(taste(by="my_mood"), "my_mood")
    assert [r.name for r in mine.below] == ["tense"]
    assert mine.above == []          # funny and dark have one book each


def test_one_kind(shelf):
    assert [g.kind for g in taste(by="genre").groups] == ["genre"]


def test_an_unknown_kind_is_refused(shelf):
    with pytest.raises(OokError, match="by must be one of author, genre, mood, my_mood"):
        taste(by="decade")  # type: ignore[arg-type]


def test_an_empty_library_has_no_baselines(empty_conn):
    result = taste()
    assert result.rated == 0
    assert all(g.baseline is None and g.above == [] == g.below for g in result.groups)


# ------------------------------------------------------------------ fit, for pick

def test_a_books_fit_averages_its_genres_and_moods_with_enough_books(shelf):
    rated = taste_core.rated_books()
    genres, moods = taste_core.scores("genre", rated), taste_core.scores("mood", rated)
    value, parts = taste_core.fit(["Humor", "Fantasy", "Poetry"], ["Funny"], genres, moods)
    # Poetry has one book behind it, so does not count.
    assert [p.name for p in parts] == ["funny", "Humour", "Fantasy"]
    assert value == round(sum(p.difference for p in parts) / 3, 2)


def test_no_fit_without_known_genres_or_moods(shelf):
    rated = taste_core.rated_books()
    genres, moods = taste_core.scores("genre", rated), taste_core.scores("mood", rated)
    assert taste_core.fit(["Westerns"], [], genres, moods) == (None, [])


# ------------------------------------------------------------------ the CLI

def test_the_cli(shelf):
    result = runner.invoke(build_app(), ["taste", "--by", "author", "--json"])
    assert result.exit_code == 0, result.output
    [authors] = json.loads(result.output)["groups"]
    assert [r["name"] for r in authors["above"]] == ["Pat"]
