"""Series: the ones in progress, and what comes next in each.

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

from datetime import date
from typing import Any

from ook.core import db
from ook.core.errors import NoResultError, OokError
from ook.core.registry import plugin
from ook.core.resolve import text_key
from ook.core.results import Result

#: Statuses that mean a book of the series is done with or under way.
_STARTED = ("read", "reading")
_NOT_NEXT = ("read", "reading", "dnf")
_STATUS_RANK = {"want": 0, "paused": 1, "reading": 2, "dnf": 3, "read": 4}


class AmbiguousSeriesError(OokError):
    """A name that matches several series."""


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


class SeriesReport(Result):
    """Series in progress, or one series in full."""

    series: list[SeriesProgress]
    """The series, most recently read first."""
    books: list[SeriesBook]
    """With a name, that series' books in order; otherwise empty."""
    not_fetched: int
    """Series of your books whose book lists have not been fetched: run
    enrich to fetch them."""


@plugin(category="explore")
def series(name: str | None = None, include_finished: bool = False) -> SeriesReport:
    """See the series you are partway through, and the next book of each.

    For each series with a book read or being read, how many of its books
    you have read, how many are published, the next one to read -- the
    first published book you have not read, started or given up on, so a
    gap comes before the latest -- and the next one still to be published.
    Its books are the main ones Hardcover numbers 1, 2, 3; novellas and
    omnibuses are left out. Give a name to see one series in full. Series'
    book lists come from Hardcover, fetched by enrich.

    Args:
        name: A series, by name or Hardcover id: all its books, in order,
            with your status for each.
        include_finished: Also list series you have caught up with.

    Returns:
        Each series' progress and next book, and with a name, its books.

    Raises:
        NoResultError: If no series of your books matches the name.
        AmbiguousSeriesError: If several do.
    """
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

    if name is not None:
        series_id = _find(name, {i: fetched[i]["name"] for i in library if i in fetched})
        listed = _books_of(series_id, entries.get(series_id, []), library[series_id], books)
        progress = _progress(fetched[series_id], listed, library[series_id], books)
        return SeriesReport(series=[progress], books=listed, not_fetched=not_fetched)

    found = []
    for series_id, placed in library.items():
        if series_id not in fetched:
            continue
        listed = _books_of(series_id, entries.get(series_id, []), placed, books)
        if not any(b.status in _STARTED for b in listed):
            continue
        progress = _progress(fetched[series_id], listed, placed, books)
        if progress.next is not None or include_finished:
            found.append(progress)
    found.sort(key=lambda p: (p.last_finished is None, -(p.last_finished or date.min).toordinal(), p.name))
    return SeriesReport(series=found, books=[], not_fetched=not_fetched)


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


def _released(entry: dict[str, Any], today: date) -> bool:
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

    found = []
    for position in sorted(by_position):
        candidates = by_position[position]
        mine = [b for b in placed.get(position, []) if b in books]
        mine += [
            ref for e in candidates for ref in (e["hardcover_book_id"], e["canonical_id"])
            if ref in books and ref not in mine
        ]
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
            released=_released(dated, today) or (own is not None and books[own]["status"] in _NOT_NEXT),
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


def _find(name: str, names: dict[int, str]) -> int:
    """The series a name or id names, among your books' series."""
    text = name.strip()
    if text.isdigit() and int(text) in names:
        return int(text)
    wanted = text_key(text)
    for test in (lambda key: key == wanted, lambda key: wanted in key):
        matches = sorted((i for i, n in names.items() if wanted and test(text_key(n))), key=lambda i: names[i])
        if len(matches) == 1:
            return matches[0]
        if matches:
            listed = "; ".join(f"{i}: {names[i]}" for i in matches[:10])
            raise AmbiguousSeriesError(
                f"{len(matches)} series match {name!r}: {listed}. Ask again with the id, or the full name."
            )
    raise NoResultError(
        f"No series of your books matches {name!r}. Series come from Hardcover: "
        f"if a book of it was added recently, run enrich first."
    )
