"""Series: reading Hardcover's series lists, and where the reader is in each.

Shared by the series and pick commands.

Hardcover lists every record it holds in a series -- translations,
duplicates, omnibuses, and short stories between the novels -- so the list
needs reading before it can say what comes next. The rules:

* **The series' books** are the ones at whole-number positions (1, 2, 3),
  as Hardcover's own count of a series' main books has it. Novellas at 1.5
  and unnumbered entries are left out. A position holding only duplicate
  records (each naming a canonical book elsewhere) is left out too: in
  practice a translation numbered wrongly.
* **One book per position**: the library's own book if it has one there,
  otherwise a canonical record -- one that is not an omnibus if there is
  one, as Hardcover sometimes marks a novel as one -- the one most
  Hardcover users have: the real book has thousands, a duplicate a handful.
* **A library book's place** comes from its own record's series too, so a
  thin duplicate record in the library still counts.
* **Released** means a release date on or before today, or, without a
  date, a release year before this one. A book whose record has neither
  borrows them from the duplicates at its position, which often have
  them. Failing that, like an unannounced "Untitled", it is upcoming --
  even with later books out, since a series' numbers are often a reading
  order across sub-series rather than the order of publication.
* **In progress**: at least one of the series' books read or being read,
  and a released one not yet read, being read, or given up on. The next
  book is the first of those, so a gap earlier in the series comes first.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from ook.core import db
from ook.core.results import Result

#: Statuses that mean a book of the series is done with or under way.
STARTED = ("read", "reading")
_NOT_NEXT = ("read", "reading", "dnf")
_STATUS_RANK = {"want": 0, "paused": 1, "reading": 2, "dnf": 3, "read": 4}


class SeriesBook(Result):
    """One of a series' books."""

    title: str
    """Its title: the library's if you have it, otherwise Hardcover's."""
    position: float
    """Its place in the series."""
    status: str | None
    """Your status for it: read, reading, paused, want or dnf. None if it is
    not in your library."""
    released: bool
    """False for a book not yet published, or not even announced."""
    release_date: date | None
    """When it was or will be published, if known."""
    book_id: int | None
    """The book in your library, if you have it. Pass it to book."""
    hardcover_book_id: int
    """The Hardcover book."""


class SeriesProgress(Result):
    """How far through a series you are."""

    series_id: int
    """The Hardcover series."""
    name: str
    """The series' name."""
    read: int
    """Its books you have read."""
    released: int
    """Its books published so far."""
    total: int
    """Its books, published or not, as Hardcover lists them."""
    completed: bool | None
    """True if Hardcover says the series is finished; None if it does not
    say."""
    next: SeriesBook | None
    """The first published book not yet read, being read or given up on.
    None if you are caught up."""
    upcoming: SeriesBook | None
    """The first book not yet published, if one is announced."""
    last_finished: date | None
    """When you last finished a book of the series: how recently you were
    in it."""


@dataclass(frozen=True, slots=True)
class SeriesState:
    """One series of the library, read."""

    progress: SeriesProgress
    books: list[SeriesBook]
    started: bool
    """True if one of its books is read or being read."""


def read_all() -> tuple[dict[int, SeriesState], int]:
    """Every fetched series of a library book, by Hardcover series id, and
    how many series of library books are not fetched yet."""
    library = _library_series()
    fetched = {row["series_id"]: row for row in db.query("SELECT * FROM hardcover_series WHERE found")}
    not_fetched = sum(1 for series_id in library if series_id not in fetched)
    entries: dict[int, list[dict[str, Any]]] = {}
    for row in db.query(
        "SELECT * FROM hardcover_series_books WHERE series_id IN (SELECT unnest(?::BIGINT[]))",
        [[i for i in library if i in fetched]],
    ):
        entries.setdefault(row["series_id"], []).append(row)
    books = {row["book_id"]: row for row in db.query(
        "SELECT book_id, title, status, last_finished FROM books"
    )}
    states = {}
    for series_id, placed in library.items():
        if series_id not in fetched:
            continue
        listed = _books_of(series_id, entries.get(series_id, []), placed, books)
        states[series_id] = SeriesState(
            progress=_progress(fetched[series_id], listed, placed, books),
            books=listed,
            started=any(b.status in STARTED for b in listed),
        )
    return states, not_fetched


def _library_series() -> dict[int, dict[float | None, list[int]]]:
    """For each series of a library book: its positions and the library's
    books at each, as the books' own records place them."""
    placed: dict[int, dict[float | None, list[int]]] = {}
    for row in db.query(
        "SELECT hardcover_series_id, position, book_id FROM book_series "
        "WHERE hardcover_series_id IS NOT NULL ORDER BY ALL"
    ):
        placed.setdefault(row["hardcover_series_id"], {}).setdefault(row["position"], []).append(row["book_id"])
    return placed


def _is_main(position: float | None) -> bool:
    return position is not None and position >= 1 and float(position).is_integer()


def released(entry: dict[str, Any], today: date) -> bool:
    if entry.get("release_date") is not None:
        return entry["release_date"] <= today
    return entry.get("release_year") is not None and entry["release_year"] < today.year


def _books_of(
    series_id: int,
    entries: list[dict[str, Any]],
    placed: dict[float | None, list[int]],
    books: dict[int, dict[str, Any]],
) -> list[SeriesBook]:
    """The series' main books in order, one per position."""
    today = date.today()
    by_position: dict[float, list[dict[str, Any]]] = {}
    for entry in entries:
        if _is_main(entry["position"]):
            by_position.setdefault(entry["position"], []).append(entry)

    # Each library book belongs at one position. Hardcover files duplicate
    # records at wrong positions, and a duplicate's link back to the
    # library's book would otherwise claim it there too; so the book's own
    # record decides first, then where Hardcover lists the record itself,
    # and a duplicate's link only failing both.
    assigned: dict[int, tuple[int, float]] = {}

    def offer(book_id: int | None, rank: int, position: float) -> None:
        if book_id in books and (book_id not in assigned or (rank, position) < assigned[book_id]):
            assigned[book_id] = (rank, position)

    for position, ids in placed.items():
        if position is not None:
            for book_id in ids:
                offer(book_id, 0, position)
    for position, candidates in by_position.items():
        for entry in candidates:
            offer(entry["hardcover_book_id"], 1, position)
            offer(entry["canonical_id"], 2, position)

    found = []
    for position in sorted(by_position):
        candidates = by_position[position]
        mine = [b for b, (_, at) in assigned.items() if at == position]
        if not mine and all(e["canonical_id"] is not None for e in candidates):
            continue
        candidates.sort(key=lambda e: (e["canonical_id"] is not None, e["compilation"], -e["users_count"]))
        chosen = candidates[0]
        # Several library records at one position: the one furthest along.
        own = max(mine, key=lambda b: _STATUS_RANK.get(books[b]["status"], -1)) if mine else None
        dates = [e["release_date"] for e in candidates if e["release_date"] is not None]
        years = [e["release_year"] for e in candidates if e["release_year"] is not None]
        dated = {
            "release_date": chosen["release_date"] or (min(dates) if dates else None),
            "release_year": chosen["release_year"] or (min(years) if years else None),
        }
        found.append((position, chosen, own, dated))

    return [
        SeriesBook(
            position=position,
            title=books[own]["title"] if own is not None else chosen["title"],
            hardcover_book_id=chosen["hardcover_book_id"],
            book_id=own,
            release_date=dated["release_date"],
            released=released(dated, today) or (own is not None and books[own]["status"] in _NOT_NEXT),
            status=books[own]["status"] if own is not None else None,
        )
        for position, chosen, own, dated in found
    ]


def _progress(
    info: dict[str, Any],
    listed: list[SeriesBook],
    placed: dict[float | None, list[int]],
    books: dict[int, dict[str, Any]],
) -> SeriesProgress:
    finished = [
        books[b]["last_finished"] for ids in placed.values() for b in ids
        if b in books and books[b]["last_finished"] is not None
    ]
    return SeriesProgress(
        series_id=info["series_id"],
        name=info["name"],
        read=sum(1 for b in listed if b.status == "read"),
        released=sum(1 for b in listed if b.released),
        total=len(listed),
        completed=info["is_completed"],
        next=next((b for b in listed if b.released and b.status not in _NOT_NEXT), None),
        upcoming=next((b for b in listed if not b.released), None),
        last_finished=max(finished) if finished else None,
    )
