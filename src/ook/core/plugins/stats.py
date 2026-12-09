"""Reading statistics: how much, how long, how it rated, by year or month.

Everything is counted from the merged library's reads, so a book read on
two sites is one read, and a re-read is a second. A few rules keep the
numbers honest about what is not known:

* A read is placed in the period it finished. A read a site counts but
  never dated (Goodreads' "read twice") belongs to no period: it is counted
  in the all-time total and reported on its own.
* A DNF is counted as a DNF and nothing else: how far it got is unknown,
  so it adds no pages, length or rating.
* Pages are the edition read's, or the book's when the edition is unknown;
  a read with neither is counted, and the total says how many had pages.
* Ratings belong to books, not reads, so a period's average is over the
  books finished in it, each once, at the rating it has now.
* Pace needs both a start and a finish date, and is left empty where no
  read in the period has them.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from statistics import median
from typing import Any, Literal

from ook.core import db
from ook.core.errors import OokError
from ook.core.registry import plugin
from ook.core.results import Result

By = Literal["year", "month"]

#: Formats in the order they are listed.
FORMATS = ("hardcover", "paperback", "ebook", "audiobook", "other", "unknown")


class InvalidStatsError(OokError):
    """Statistics asked for in a way that cannot be answered."""


class FormatCount(Result):
    """Reads in one format."""

    format: str
    """hardcover, paperback, ebook, audiobook, other (a format none of
    those), or unknown (no edition, or one with no format)."""
    reads: int
    """Finished reads in that format."""


class PeriodStats(Result):
    """Reading in one year or month, or in all of them."""

    period: str
    """The year (2026), the month (2026-03), or "total"."""
    reads: int
    """Books finished, counting each re-read again."""
    rereads: int
    """Of those, reads of a book read before."""
    dnfs: int
    """Books given up on."""
    pages: int
    """Pages of the finished reads whose length is known."""
    pages_known: int
    """Finished reads whose length is known: pages is their total."""
    average_pages: int | None
    """Pages per finished read, over those whose length is known."""
    rated: int
    """Books finished and rated: each counted once, however often read."""
    average_rating: float | None
    """The average of their ratings, to two decimal places."""
    formats: list[FormatCount]
    """Finished reads by format, most first."""
    paced: int
    """Finished reads with both a start and a finish date."""
    median_days: float | None
    """The median days from start to finish of those, counting both days,
    so a book started and finished on one day took one."""
    pages_per_day: float | None
    """Their pages over their days, for those whose length is known."""


class RatingCount(Result):
    """How many books have one rating."""

    rating: float
    """The rating, in stars."""
    books: int
    """Books with it."""


class Stats(Result):
    """Reading statistics."""

    by: str
    """year or month: what each period is."""
    year: int | None
    """The one year counted, if one was asked for."""
    periods: list[PeriodStats]
    """One per year or month with a read finished or given up, in order."""
    total: PeriodStats
    """Every period together. With no year asked for, it also counts the
    undated reads."""
    undated_reads: int
    """Reads a site counts but never dated: in the total, in no period.
    Always 0 when a year is asked for, since their year is unknown."""
    reading_now: int
    """Books being read now: in no period, nor the total."""
    to_read: int
    """Books on the to-read list."""
    ratings: list[RatingCount]
    """How the total's rated books are spread across ratings, lowest first."""


@plugin(category="explore")
def stats(by: By = "year", year: int | None = None) -> Stats:
    """Count your reading by year or month: books, pages, DNFs, formats, ratings and pace.

    Each period has the books finished (re-reads counted again), DNFs,
    pages and the average length, the average rating of the books finished,
    the formats read, and pace -- median days per book and pages a day --
    for the reads with both a start and a finish date. A DNF counts only as
    a DNF. Reads no site dated are counted in the total but in no period.

    Args:
        by: year for a row per year, month for a row per month.
        year: Only this year, as one row or twelve months at most.

    Returns:
        A row per period, the total, undated reads, books being read now
        and to read, and how the ratings are spread.
    """
    if by not in ("year", "month"):
        raise InvalidStatsError(f"by must be year or month, not {by!r}.")

    reads = [_classify(row) for row in db.query(
        """
        SELECT r.book_id, r.status, r.started, r.finished,
               e.edition_format, e.reading_format,
               coalesce(e.pages, b.pages) AS pages, b.my_rating
        FROM reads r
        JOIN books b USING (book_id)
        LEFT JOIN editions e USING (hardcover_edition_id)
        WHERE r.status IN ('read', 'dnf')
        ORDER BY r.book_id, r.read_number
        """
    )]
    _mark_rereads(reads)

    if year is not None:
        reads = [r for r in reads if r["finished"] is not None and r["finished"].year == year]
    dated = [r for r in reads if r["finished"] is not None]
    undated = [r for r in reads if r["finished"] is None]

    groups: dict[str, list[dict[str, Any]]] = {}
    for read in sorted(dated, key=lambda r: r["finished"]):
        groups.setdefault(_period(read["finished"], by), []).append(read)
    periods = [_summarise(name, group) for name, group in groups.items()]
    total = _summarise("total", reads)

    counts = db.query(
        "SELECT count(*) FILTER (status = 'reading') AS reading, "
        "count(*) FILTER (status = 'want') AS want FROM books"
    )[0]
    rated = _rated_books(reads)
    spread = Counter(rated.values())
    return Stats(
        by=by,
        year=year,
        periods=periods,
        total=total,
        undated_reads=len(undated),
        reading_now=counts["reading"] or 0,
        to_read=counts["want"] or 0,
        ratings=[RatingCount(rating=rating, books=n) for rating, n in sorted(spread.items())],
    )


def format_of(edition_format: str | None, reading_format: str | None) -> str:
    """One of :data:`FORMATS`, from Hardcover's two descriptions of an edition.

    The edition's own format is trusted over the reading format, which
    Hardcover sometimes gets wrong (an Audible edition marked Ebook).
    """
    edition = (edition_format or "").lower()
    reading = (reading_format or "").lower()
    if "audible" in edition or "audio" in edition or reading == "listened":
        return "audiobook"
    if "kindle" in edition or "ebook" in edition or "e-book" in edition or "epub" in edition:
        return "ebook"
    if "hardcover" in edition or "hardback" in edition:
        return "hardcover"
    if "paperback" in edition:
        return "paperback"
    if edition:
        return "other"
    if reading == "ebook":
        return "ebook"
    return "unknown"


def _classify(row: dict[str, Any]) -> dict[str, Any]:
    return {**row, "format": format_of(row["edition_format"], row["reading_format"])}


def _mark_rereads(reads: list[dict[str, Any]]) -> None:
    """Mark each read of a book read before.

    Reads arrive in each book's order: dated ones by finish date, then
    undated. A site that dates one read and only counts the others dates
    the latest, so an undated read is taken to come before every dated one:
    the book's first read is its undated one if it has any, otherwise its
    earliest dated one.
    """
    by_book: dict[int, list[dict[str, Any]]] = {}
    for read in reads:
        by_book.setdefault(read["book_id"], []).append(read)
    for book_reads in by_book.values():
        undated = [r for r in book_reads if r["finished"] is None]
        dated = [r for r in book_reads if r["finished"] is not None]
        for n, read in enumerate(undated + dated):
            read["reread"] = n > 0


def _period(finished: date, by: By) -> str:
    return str(finished.year) if by == "year" else f"{finished.year}-{finished.month:02d}"


def _rated_books(reads: list[dict[str, Any]]) -> dict[int, float]:
    """Each finished, rated book among these reads, once, with its rating."""
    return {
        r["book_id"]: r["my_rating"]
        for r in reads
        if r["status"] == "read" and r["my_rating"] is not None
    }


def _summarise(period: str, reads: list[dict[str, Any]]) -> PeriodStats:
    finished = [r for r in reads if r["status"] == "read"]
    with_pages = [r for r in finished if r["pages"]]
    pages = sum(r["pages"] for r in with_pages)
    ratings = list(_rated_books(finished).values())
    formats = Counter(r["format"] for r in finished)

    paced = [r for r in finished if r["started"] and r["finished"] and r["finished"] >= r["started"]]
    days = {id(r): (r["finished"] - r["started"]).days + 1 for r in paced}
    paced_pages = [r for r in paced if r["pages"]]
    paced_days = sum(days[id(r)] for r in paced_pages)

    return PeriodStats(
        period=period,
        reads=len(finished),
        rereads=sum(1 for r in finished if r["reread"]),
        dnfs=sum(1 for r in reads if r["status"] == "dnf"),
        pages=pages,
        pages_known=len(with_pages),
        average_pages=round(pages / len(with_pages)) if with_pages else None,
        rated=len(ratings),
        average_rating=round(sum(ratings) / len(ratings), 2) if ratings else None,
        formats=[
            FormatCount(format=name, reads=n)
            for name, n in sorted(formats.items(), key=lambda item: (-item[1], FORMATS.index(item[0])))
        ],
        paced=len(paced),
        median_days=median(days.values()) if paced else None,
        pages_per_day=(
            round(sum(r["pages"] for r in paced_pages) / paced_days, 1) if paced_pages else None
        ),
    )
