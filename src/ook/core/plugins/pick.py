"""Pick: what to read next from the to-read list, and why.

The ranking is meant to be read, not trusted blindly, so every pick says why
it ranks where it does. In order:

1. **The next book of a series in progress** -- as the series command has
   it -- comes first: a series once started is usually worth finishing.
2. **How you rate its author**: your average rating of their books you have
   read. An author you have not read sits at your overall average, so a new
   author is neither rewarded nor held back.
3. **How well it fits your taste**: the average, over its genres and moods,
   of how far above or below your usual you rate them (as the taste command
   has it), counting those with two books or more behind them. Mostly it
   orders books by authors you have not read.
4. **What Hardcover's readers rate it.**
5. **How long it has waited**: the longest first, as the last tie-break.

A book not yet published is never picked -- one Hardcover knows with no
release date, such as an unannounced "Untitled", counts as not yet
published -- but a book with no Hardcover data at all, never looked up or
never found, counts as published: nothing says otherwise, and a reader
without a Hardcover token would otherwise be offered nothing. Nor is a
later book of a
series while an earlier one, published, is also on the to-read list: The
Return of the King waits for The Fellowship of the Ring, and the earlier
book's reasons name what follows it. That holds whatever the filters, so a
mood never hands over the third book of a trilogy. The series is the book's
main one, Discworld included, by design -- except for
the next book of a series in progress, which is never held back.

Filters then narrow the list: moods (Hardcover readers' tags, every one
asked for), genres (any genre containing the word, so "fantasy" finds "High
Fantasy"), and length.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any, Literal

from ook.core import db
from ook.core import series as series_core
from ook.core import taste as taste_core
from ook.core.errors import OokError
from ook.core.registry import plugin
from ook.core.results import Result
from ook.core.taste import genre_key

Length = Literal["short", "medium", "long"]

#: Pages below which a book is short, and above which it is long.
SHORT_UNDER = 250
LONG_OVER = 450

#: Genres named in an error when a genre matches nothing.
GENRES_SHOWN = 20


class UnknownFilterError(OokError):
    """A mood or genre no book on the to-read list has."""


class Pick(Result):
    """A book to read next, and why."""

    book_id: int
    """The book. Pass it to book for the full card."""
    title: str
    """The book's title."""
    author: str | None
    """Its first author."""
    pages: int | None
    """Its length, if known."""
    series: str | None
    """Its series and number, such as "Discworld #1"."""
    reasons: list[str]
    """Why it ranks where it does, most weighty first."""
    moods: list[str]
    """The moods asked for, or without a mood filter, its first three."""
    genres: list[str]
    """Its genres that matched, or without a genre filter, its first three."""
    next_in_series: bool
    """True if it is the next book of a series you are partway through."""
    author_rating: float | None
    """Your average rating of its author's books, if you have read any."""
    taste_fit: float | None
    """How far above (or below) your usual you rate its genres and moods, on
    average. None if none has two rated books behind it."""
    community_rating: float | None
    """Hardcover readers' average rating."""
    days_waiting: int | None
    """Days since it went on your to-read list."""


class Picks(Result):
    """Books to read next."""

    picks: list[Pick]
    """The best, first."""
    to_read: int
    """Books on your to-read list."""
    matched: int
    """Of those, books published and matching every filter."""
    unreleased: int
    """To-read books Hardcover has as not published yet, never picked."""
    held_back: int
    """To-read books waiting behind an earlier book of their series that is
    also on the list."""
    without_moods: int
    """Books left out by a mood filter because they carry no moods at all."""
    without_pages: int
    """Books left out by a length filter because their length is unknown."""


@plugin(category="explore")
def pick(
    mood: str | None = None,
    genre: str | None = None,
    length: Length | None = None,
    limit: int = 5,
) -> Picks:
    """Pick what to read next from your to-read list, by mood, genre and length.

    The next book of a series you are partway through comes first; then
    books by authors you rate highly, an author you have not read counting
    as your average; then Hardcover readers' rating; then the book that has
    waited longest. Each pick says why. Moods are Hardcover readers' tags
    (funny, dark, adventurous, ...); a genre matches as part of a name, so
    fantasy finds High Fantasy. Unpublished books are never picked.

    Args:
        mood: Moods the book must have, separated by commas, such as
            "funny,adventurous".
        genre: Genres, separated by commas: the book needs one containing
            each, such as "fantasy" or "mystery,classics".
        length: short (under 250 pages), medium (250 to 450) or long (over
            450). A book of unknown length is left out when one is asked for.
        limit: How many to pick.

    Returns:
        The picks with their reasons, and how many books each filter left.

    Raises:
        UnknownFilterError: If no to-read book has a mood or genre asked for;
            the message lists the ones that are there.
    """
    if length is not None and length not in ("short", "medium", "long"):
        raise UnknownFilterError(f"length must be short, medium or long, not {length!r}.")
    moods = _split(mood, str.lower)
    genres = _split(genre, genre_key)

    today = date.today()
    wanted = db.query(
        "SELECT book_id, title, authors, pages, genres, moods, community_rating, "
        "date_added, release_date, release_year, series, series_position, metadata_source "
        "FROM books WHERE status = 'want' ORDER BY book_id"
    )
    _check_known(moods, genres, wanted)
    published = [b for b in wanted if _published(b, today)]
    next_up = _series_next()
    held, followers = _held_back(published, next_up)

    candidates, without_moods, without_pages = [], 0, 0
    for book in published:
        if book["book_id"] in held:
            continue
        book_moods = {m.lower() for m in book["moods"]}
        if moods and not book_moods:
            without_moods += 1
            continue
        if length and book["pages"] is None:
            without_pages += 1
            continue
        if not set(moods) <= book_moods:
            continue
        if not all(any(g in genre_key(name) for name in book["genres"]) for g in genres):
            continue
        if length and _length(book["pages"]) != length:
            continue
        candidates.append(book)

    authors, average = _author_ratings()
    rated = taste_core.rated_books()
    tastes = (taste_core.scores("genre", rated), taste_core.scores("mood", rated))
    ranked = sorted(
        (_ranked(book, next_up, followers, authors, average, tastes, today, moods, genres) for book in candidates),
        key=lambda p: (
            not p.next_in_series,
            -(p.author_rating if p.author_rating is not None else average),
            -(p.taste_fit or 0),
            -(p.community_rating if p.community_rating is not None else -1),
            -(p.days_waiting if p.days_waiting is not None else -1),
            p.title,
        ),
    )
    return Picks(
        picks=ranked[:max(limit, 0)],
        to_read=len(wanted),
        matched=len(candidates),
        unreleased=len(wanted) - len(published),
        held_back=len(held),
        without_moods=without_moods,
        without_pages=without_pages,
    )


def _split(value: str | None, normalise) -> list[str]:
    return [normalise(part.strip()) for part in (value or "").split(",") if part.strip()]


def _length(pages: int) -> Length:
    if pages < SHORT_UNDER:
        return "short"
    return "long" if pages > LONG_OVER else "medium"



def _published(book: dict[str, Any], today: date) -> bool:
    """Whether a to-read book is out, as far as anything knows.

    A book with no Hardcover data at all ("sites": not looked up, or not
    found) has no release date because nobody asked, not because it is
    unannounced, so it counts as out.
    """
    return book["metadata_source"] == "sites" or series_core.released(book, today)

def _check_known(moods: list[str], genres: list[str], wanted: list[dict[str, Any]]) -> None:
    """Refuse a mood or genre no to-read book has, saying which there are."""
    have_moods = Counter(m.lower() for b in wanted for m in b["moods"])
    unknown = [m for m in moods if m not in have_moods]
    if unknown:
        listed = ", ".join(m for m, _ in have_moods.most_common())
        raise UnknownFilterError(
            f"No book on your to-read list has the mood {', '.join(map(repr, unknown))}. "
            f"Moods there: {listed}."
        )
    have_genres = Counter(g for b in wanted for g in b["genres"])
    unknown = [g for g in genres if not any(g in genre_key(name) for name in have_genres)]
    if unknown:
        listed = ", ".join(g for g, _ in have_genres.most_common(GENRES_SHOWN))
        raise UnknownFilterError(
            f"No genre on your to-read list contains {', '.join(map(repr, unknown))}. "
            f"The most common there: {listed}."
        )


def _series_next() -> dict[int, list[series_core.SeriesProgress]]:
    """For each library book that is next in a series in progress, the series."""
    states, _ = series_core.read_all()
    found: dict[int, list[series_core.SeriesProgress]] = {}
    for state in states.values():
        upcoming = state.progress.next
        if state.started and upcoming is not None and upcoming.book_id is not None:
            found.setdefault(upcoming.book_id, []).append(state.progress)
    return found


def _held_back(
    published: list[dict[str, Any]], next_up: dict[int, list[series_core.SeriesProgress]]
) -> tuple[set[int], dict[int, list[str]]]:
    """Books waiting behind an earlier book of their main series on the
    list, and for each book that others wait behind, their titles in order."""
    by_series: dict[str, list[dict[str, Any]]] = {}
    for book in published:
        if book["series"] and book["series_position"] is not None:
            by_series.setdefault(book["series"], []).append(book)
    held: set[int] = set()
    followers: dict[int, list[str]] = {}
    for books in by_series.values():
        books.sort(key=lambda b: b["series_position"])
        first = books[0]
        for book in books[1:]:
            if book["book_id"] in next_up or book["series_position"] == first["series_position"]:
                continue
            held.add(book["book_id"])
            followers.setdefault(first["book_id"], []).append(book["title"])
    return held, followers


def _author_ratings() -> tuple[dict[str, tuple[float, int]], float]:
    """Your average rating per author, over books read and rated, with how
    many books it is over; and your average over every rated book read."""
    rows = db.query(
        "SELECT authors, my_rating FROM books WHERE status = 'read' AND my_rating IS NOT NULL"
    )
    by_author: dict[str, list[float]] = {}
    for row in rows:
        for author in row["authors"]:
            by_author.setdefault(author, []).append(row["my_rating"])
    average = sum(r["my_rating"] for r in rows) / len(rows) if rows else 0.0
    return {a: (sum(r) / len(r), len(r)) for a, r in by_author.items()}, average


def _ranked(
    book: dict[str, Any],
    next_up: dict[int, list[series_core.SeriesProgress]],
    followers: dict[int, list[str]],
    authors: dict[str, tuple[float, int]],
    average: float,
    tastes: tuple[taste_core.Scores, taste_core.Scores],
    today: date,
    moods: list[str],
    genres: list[str],
) -> Pick:
    reasons = []
    in_series = next_up.get(book["book_id"], [])
    for progress in in_series:
        reasons.append(
            f"next in {progress.name} (you have read {progress.read} of {progress.released})"
        )

    if book["book_id"] in followers:
        reasons.append(f"first of its series on your list: then {', '.join(followers[book['book_id']])}")

    # The author you have read most, if any.
    known = [(a, *authors[a]) for a in book["authors"] if a in authors]
    author_rating = None
    if known:
        name, rating, count = max(known, key=lambda k: k[2])
        author_rating = round(rating, 2)
        books = "book" if count == 1 else "books"
        reasons.append(f"you rate {name} {author_rating:g} over {count} {books} (your average is {average:.2f})")

    taste_fit, parts = taste_core.fit(book["genres"], book["moods"], *tastes)
    if taste_fit is not None:
        how = "fits your taste" if taste_fit >= 0 else "less your taste"
        shown = ", ".join(f"{s.name} {s.difference:+.2f}" for s in parts[:3])
        reasons.append(f"{how}: {shown}")

    if book["community_rating"] is not None:
        reasons.append(f"Hardcover readers rate it {book['community_rating']:.2f}")

    days = (today - book["date_added"]).days if book["date_added"] else None
    if days is not None:
        reasons.append(f"on your list {_ago(days)}")

    position = book["series_position"]
    series = None
    if book["series"]:
        number = f" #{position:g}" if position is not None else ""
        series = f"{book['series']}{number}"

    return Pick(
        book_id=book["book_id"],
        title=book["title"],
        author=book["authors"][0] if book["authors"] else None,
        pages=book["pages"],
        series=series,
        reasons=reasons,
        moods=[m for m in book["moods"] if m.lower() in moods] if moods else book["moods"][:3],
        genres=(
            [g for g in book["genres"] if any(w in genre_key(g) for w in genres)]
            if genres else book["genres"][:3]
        ),
        next_in_series=bool(in_series),
        author_rating=author_rating,
        taste_fit=taste_fit,
        community_rating=round(book["community_rating"], 2) if book["community_rating"] is not None else None,
        days_waiting=days,
    )


def _ago(days: int) -> str:
    if days >= 730:
        return f"{days // 365} years"
    if days >= 60:
        return f"{days // 30} months"
    return f"{days} day{'s' if days != 1 else ''}"
