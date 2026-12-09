"""The series command: series in progress, and what comes next in each.

The rules for reading Hardcover's series lists live in :mod:`ook.core.series`,
shared with pick.
"""

from __future__ import annotations

from datetime import date

from ook.core import series as series_core
from ook.core.errors import NoResultError, OokError
from ook.core.registry import plugin
from ook.core.resolve import text_key
from ook.core.results import Result
from ook.core.series import SeriesBook, SeriesProgress


class AmbiguousSeriesError(OokError):
    """A name that matches several series."""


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
    states, not_fetched = series_core.read_all()
    if name is not None:
        state = states[_find(name, {i: s.progress.name for i, s in states.items()})]
        return SeriesReport(series=[state.progress], books=state.books, not_fetched=not_fetched)

    found = [
        s.progress for s in states.values()
        if s.started and (s.progress.next is not None or include_finished)
    ]
    found.sort(key=lambda p: (p.last_finished is None, -(p.last_finished or date.min).toordinal(), p.name))
    return SeriesReport(series=found, books=[], not_fetched=not_fetched)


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
