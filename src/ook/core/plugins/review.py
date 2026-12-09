"""The year-in-review page: a year of reading as one HTML file.

Gathering and drawing live in :mod:`ook.core.review`.
"""

from __future__ import annotations

from pathlib import Path

from ook import config
from ook.core import review as review_core
from ook.core.errors import NoResultError
from ook.core.registry import plugin
from ook.core.results import Result


class ReviewPage(Result):
    """A year-in-review page, written."""

    path: str
    """The HTML file written. Open it in a browser."""
    year: int
    """The year it covers."""
    books: int
    """Books finished that year, re-reads counted again."""
    pages: int
    """Their pages, where known."""
    average_rating: float | None
    """The average rating of the books finished."""
    compared_with: int | None
    """The earlier year the numbers are compared with: the last before it
    with a read. None if there is none."""


@plugin(category="explore", access="write", mcp=True, destructive=True, idempotent=True)
def year_in_review(year: int | None = None, output: Path | None = None) -> ReviewPage:
    """Write a year-in-review page: an HTML file to open in a browser.

    The year in numbers against the year before, books month by month,
    every cover in the order finished, highlights (highest and lowest
    rated, longest, fastest, where you and Hardcover's readers differ),
    ratings against your all-time spread, authors and the ones new to you,
    genres and moods marked with your taste, and series. The numbers are
    the stats command's. Covers are linked from Hardcover, so they show
    when online; nothing else is fetched, and writing it needs no network.

    Args:
        year: The year. Defaults to the latest with a read finished.
        output: Where to write the page. Defaults to
            year-in-review-<year>.html in the output folder; over MCP, a
            path inside the output folder.

    Returns:
        The file written, and the year's headline numbers.

    Raises:
        NoResultError: If no read finished that year; the message lists the
            years that have them.
    """
    if year is None:
        years = review_core.years_with_reads()
        if not years:
            raise NoResultError("No read has a finish date yet. Import your exports and merge first.")
        year = years[-1]
    review = review_core.gather(year)
    path = Path(output) if output is not None else config.output_dir() / f"year-in-review-{year}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(review_core.render(review), encoding="utf-8")
    return ReviewPage(
        path=str(path),
        year=year,
        books=review.total.reads,
        pages=review.total.pages,
        average_rating=review.total.average_rating,
        compared_with=review.previous,
    )
