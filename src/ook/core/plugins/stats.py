"""The stats command: reading counted by year or month.

The counting rules live in :mod:`ook.core.stats`, shared with the
year-in-review page.
"""

from __future__ import annotations

from ook.core import stats as stats_core
from ook.core.registry import plugin
from ook.core.stats import By, Stats, format_of  # noqa: F401 -- format_of for callers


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
    return stats_core.compute(by, year)
