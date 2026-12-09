"""Series: fetching each series' books, and what comes next.

The fixture library has Mort read, in Discworld (4) and Discworld - Death
(1), and The Colour of Magic (Discworld 1) on the to-read list. Hardcover's
fake lists both series with the noise real series carry: an omnibus,
duplicates and a translation at position 1, a short story at 1.5, and an
unannounced book.
"""

from __future__ import annotations

from datetime import date

import pytest
from test_cli import runner
from test_merge import DescribingOpenLibrary, EnrichingHardcover, library  # noqa: F401 -- library is a fixture

from ook.cli import build_app
from ook.core import db
from ook.core.enrich import enrich_all
from ook.core.errors import NoResultError, OokError
from ook.core.plugins.series import series
from ook.core.series import released


def progress(result, name):
    [found] = [s for s in result.series if s.name == name]
    return found


# ------------------------------------------------------------------ fetching

def test_enrich_fetches_every_series_of_the_library(library):
    fetched = {row["series_id"]: row for row in db.query("SELECT * FROM hardcover_series")}
    assert fetched[1018]["name"] == "Discworld" and fetched[1018]["found"]
    assert fetched[5677]["primary_books_count"] == 3
    entries = db.query("SELECT count(*) AS n FROM hardcover_series_books WHERE series_id = 1018")
    assert entries[0]["n"] == 9


def test_a_series_hardcover_lacks_is_recorded_as_not_found(library):
    """Batman #77's fuller record names a series the fake does not know."""
    [batman] = db.query("SELECT found FROM hardcover_series WHERE series_id = 14262")
    assert batman["found"] is False


def test_a_second_enrich_fetches_no_series(library):
    hardcover = EnrichingHardcover()
    assert enrich_all(hardcover, DescribingOpenLibrary()).series_fetched == 0
    assert hardcover.series_calls == []


def test_a_series_over_a_month_old_is_fetched_again(library):
    library.execute("UPDATE hardcover_series SET fetched_at = current_timestamp - INTERVAL 31 DAY WHERE series_id = 5677")
    hardcover = EnrichingHardcover()
    assert enrich_all(hardcover, DescribingOpenLibrary()).series_fetched == 1
    assert hardcover.series_calls == [[5677]]
    assert db.query("SELECT count(*) AS n FROM hardcover_series_books WHERE series_id = 5677")[0]["n"] == 3


def test_refresh_fetches_every_series(library):
    assert enrich_all(EnrichingHardcover(), DescribingOpenLibrary(), refresh=True).series_fetched == 3


# ------------------------------------------------------------------ in progress

def test_series_in_progress_with_their_next_book(library):
    result = series()
    assert [s.name for s in result.series] == ["Discworld", "Discworld - Death"]
    death = progress(result, "Discworld - Death")
    assert (death.read, death.released, death.total) == (1, 2, 3)
    assert (death.next.title, death.next.position, death.next.status) == ("Reaper Man", 2.0, None)
    assert (death.upcoming.title, death.upcoming.released) == ("Untitled", False)


def test_a_gap_comes_before_the_latest(library):
    """Mort is Discworld 4, but 1 is unread: that is next, and it is
    already on the to-read list."""
    discworld = progress(series(), "Discworld")
    assert (discworld.next.position, discworld.next.title) == (1.0, "The Colour of Magic")
    assert (discworld.next.book_id, discworld.next.status) == (700, "want")
    assert discworld.completed is True
    assert discworld.last_finished == db.query("SELECT last_finished FROM books WHERE book_id = 501")[0]["last_finished"]


def test_a_caught_up_series_is_listed_only_when_asked(library):
    library.execute("DELETE FROM hardcover_series_books WHERE hardcover_book_id IN (7060, 7099)")
    assert "Discworld - Death" not in [s.name for s in series().series]
    death = progress(series(include_finished=True), "Discworld - Death")
    assert (death.read, death.total, death.next, death.upcoming) == (1, 1, None, None)


def test_a_series_with_nothing_read_is_not_in_progress(library):
    library.execute("UPDATE books SET status = 'want' WHERE book_id = 501")
    assert series().series == []
    assert series(include_finished=True).series == []


def test_unfetched_series_are_counted(library):
    before = series().not_fetched
    library.execute("DELETE FROM hardcover_series WHERE series_id = 5677")
    after = series()
    assert after.not_fetched == before + 1
    assert [s.name for s in after.series] == ["Discworld"]


# ------------------------------------------------------------------ one series

def test_one_series_in_full(library):
    result = series("discworld")
    assert [s.name for s in result.series] == ["Discworld"]
    assert [(b.position, b.title, b.status) for b in result.books] == [
        (1.0, "The Colour of Magic", "want"),
        (2.0, "The Light Fantastic", None),
        (3.0, "Equal Rites", None),
        (4.0, "Mort", "read"),
        (5.0, "Sourcery", None),
    ]


def test_the_book_at_a_position_is_the_one_most_users_have(library):
    """Not the omnibus with more, nor the translation or duplicate."""
    [first] = series("discworld").books[:1]
    assert first.hardcover_book_id == 700
    assert first.release_date == date(1983, 11, 24)


def test_a_canonical_record_marked_as_an_omnibus_is_still_the_book(library):
    """Hardcover marks The Lost Hero an omnibus in one series; with no other
    canonical record at its position, it is still the book there."""
    library.execute("UPDATE hardcover_series_books SET compilation = true WHERE hardcover_book_id = 7020")
    second = series("discworld").books[1]
    assert (second.position, second.title, second.hardcover_book_id) == (2.0, "The Light Fantastic", 7020)


def test_a_position_holding_only_duplicates_is_left_out(library):
    """A translation numbered wrongly, its canonical book elsewhere."""
    library.execute(
        "INSERT INTO hardcover_series_books VALUES "
        "(1018, 7666, 6.0, 'Sourcery (Turkish)', '2012-01-01', 2012, 0, false, false, 7050)"
    )
    assert [b.position for b in series("discworld").books] == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_a_missing_date_is_borrowed_from_the_duplicates(library):
    library.execute("UPDATE hardcover_series_books SET release_date = NULL, release_year = NULL WHERE hardcover_book_id = 7020")
    library.execute(
        "INSERT INTO hardcover_series_books VALUES "
        "(1018, 7021, 2.0, 'Das Licht der Phantasie', '1986-06-02', 1986, 0, false, false, 7020)"
    )
    second = series("discworld").books[1]
    assert (second.title, second.release_date, second.released) == ("The Light Fantastic", date(1986, 6, 2), True)


def test_an_undated_book_is_upcoming_even_with_later_books_out(library):
    """Camp Half-Blood numbers its sub-series in reading order, so the
    unannounced Percy Jackson #8 sits before books already published."""
    library.execute("UPDATE hardcover_series_books SET release_date = NULL, release_year = NULL WHERE hardcover_book_id = 7030")
    third = series("discworld").books[2]
    assert (third.title, third.release_date, third.released) == ("Equal Rites", None, False)
    assert progress(series(), "Discworld").upcoming.title == "Equal Rites"


def test_a_library_book_is_found_by_its_own_series_record(library):
    """A thin duplicate record in the library still takes its place: Mort's
    own record says Discworld 4, whatever id Hardcover lists there."""
    library.execute("UPDATE hardcover_series_books SET hardcover_book_id = 4444 WHERE hardcover_book_id = 501")
    mort = series("discworld").books[3]
    assert (mort.title, mort.book_id, mort.hardcover_book_id, mort.status) == ("Mort", 501, 4444, "read")


def test_a_series_by_part_of_its_name_or_its_id(library):
    assert series("death").series[0].series_id == 5677
    assert series("1018").series[0].name == "Discworld"


def test_a_name_matching_several_series_is_refused(library):
    with pytest.raises(OokError, match="2 series match 'disc"):
        series("disc")


def test_a_name_matching_none_is_refused(library):
    with pytest.raises(NoResultError, match="run enrich"):
        series("Wheel of Time")


@pytest.mark.parametrize(("release_date", "release_year", "expected"), [
    (date(2020, 1, 1), None, True),
    (date(2999, 1, 1), None, False),
    (None, 1987, True),
    (None, date.today().year, False),
    (None, None, False),
])
def test_released(release_date, release_year, expected):
    entry = {"release_date": release_date, "release_year": release_year}
    assert released(entry, date.today()) is expected


# ------------------------------------------------------------------ the CLI

def test_the_cli_lists_series(library):
    result = runner.invoke(build_app(), ["series"])
    assert result.exit_code == 0, result.output
    assert "Discworld - Death" in result.output and "Reaper Man" in result.output


def test_the_cli_shows_one_series(library):
    result = runner.invoke(build_app(), ["series", "--name", "death"])
    assert result.exit_code == 0, result.output
    assert "Untitled" in result.output


def test_a_library_book_belongs_at_one_position(library):
    """Hardcover files a duplicate of Mort at Discworld 5: Mort stays at 4,
    and 5 is still Sourcery."""
    library.execute(
        "INSERT INTO hardcover_series_books VALUES "
        "(1018, 7777, 5.0, 'Mort (Large Print)', '1999-01-01', 1999, 2, false, false, 501)"
    )
    listed = series("discworld").books
    assert [(b.position, b.title, b.status) for b in listed[3:]] == [(4.0, "Mort", "read"), (5.0, "Sourcery", None)]
    assert progress(series(), "Discworld").read == 1
