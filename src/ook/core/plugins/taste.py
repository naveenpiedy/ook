"""The taste command: authors, genres and moods rated above or below average.

The scoring lives in :mod:`ook.core.taste`, shared with pick.
"""

from __future__ import annotations

from typing import Literal

from ook.core import taste as taste_core
from ook.core.errors import OokError
from ook.core.registry import plugin
from ook.core.results import Result

By = Literal["author", "genre", "mood", "my_mood"]

_TITLES = {
    "author": "authors",
    "genre": "genres (Hardcover readers' tags)",
    "mood": "moods (Hardcover readers' tags)",
    "my_mood": "your own moods (from your StoryGraph reviews)",
}


class InvalidTasteError(OokError):
    """Taste asked for in a way that cannot be answered."""


class TasteRow(Result):
    """How you rate one author, genre or mood."""

    name: str
    """The author, genre or mood, in its most common spelling."""
    books: int
    """Your rated books with it."""
    average: float
    """Your average rating of them."""
    adjusted: float
    """That average pulled towards the baseline, as if three more books at
    the baseline had been read: what ranks it."""
    difference: float
    """adjusted minus the baseline: how far above (or below) your usual."""


class TasteGroup(Result):
    """Authors, genres or moods, ranked."""

    kind: str
    """author, genre, mood or my_mood."""
    about: str
    """What these are."""
    baseline: float | None
    """Your average rating of the rated books with any of this kind: what
    each is compared with. None if no rated book has any."""
    books: int
    """Your rated books with any of this kind."""
    above: list[TasteRow]
    """Those you rate above the baseline, the furthest first."""
    below: list[TasteRow]
    """Those you rate below it, the furthest first."""


class TasteReport(Result):
    """What your ratings say about your taste."""

    rated: int
    """Your books read and rated: everything here is drawn from them."""
    groups: list[TasteGroup]
    """Authors, genres, moods, and your own moods, or the one asked for."""


@plugin(category="explore")
def taste(by: By | None = None, min_books: int = 2, limit: int = 8) -> TasteReport:
    """Find the authors, genres and moods you rate above or below your usual.

    Each is measured against its own baseline -- your average over the
    rated books that carry any of that kind -- since untagged books would
    otherwise make every tag look good. Small samples are pulled towards
    the baseline, as if three more books at the baseline had been read, so
    one 5-star book is a hint and twenty are a taste. Only rated, read
    books count. Moods are Hardcover readers' tags, and separately your own
    from StoryGraph reviews.

    Args:
        by: Only this: author, genre, mood (Hardcover readers'), or my_mood
            (your own). Leave out for all four.
        min_books: Fewest books behind an author, genre or mood to list it.
        limit: Most to list above, and below, the baseline in each group.

    Returns:
        For each group, its baseline and those furthest above and below it.
    """
    if by is not None and by not in taste_core.KINDS:
        raise InvalidTasteError(f"by must be one of {', '.join(taste_core.KINDS)}, not {by!r}.")
    books = taste_core.rated_books()
    groups = []
    for kind in ([by] if by else taste_core.KINDS):
        scored = taste_core.scores(kind, books)
        rows = [
            TasteRow(name=s.name, books=s.books, average=s.average, adjusted=s.adjusted, difference=s.difference)
            for s in scored.by_key.values()
            if s.books >= min_books
        ]
        groups.append(TasteGroup(
            kind=kind,
            about=_TITLES[kind],
            baseline=scored.baseline,
            books=scored.books,
            above=sorted((r for r in rows if r.difference > 0), key=lambda r: (-r.difference, r.name))[:limit],
            below=sorted((r for r in rows if r.difference < 0), key=lambda r: (r.difference, r.name))[:limit],
        ))
    return TasteReport(rated=len(books), groups=groups)
