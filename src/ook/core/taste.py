"""Taste: what the reader rates above or below their own average.

Shared by the taste command, which shows it, and pick, which ranks by it.
The rules:

* **Only rated, read books count.** A DNF carries no rating, and an unread
  book says nothing about taste.
* **Each kind has its own baseline**: the average rating of the rated books
  that carry any tag of that kind. Books without genres or moods -- mostly
  comic issues, rated lower -- would otherwise make every genre and mood
  look better than average just for being tagged.
* **Small samples are pulled towards the baseline**, as if
  :data:`PRIOR_BOOKS` more books at the baseline had been read: one
  5-star book is a hint, twenty are a taste.
* **Genres are grouped** by letters and digits, British "-our" read as
  "-or", so Humor and Humour are one; moods by case. Each group is shown
  under its most common spelling.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal

from ook.core import db
from ook.core.resolve import text_key

Kind = Literal["author", "genre", "mood", "my_mood"]
KINDS: tuple[Kind, ...] = ("author", "genre", "mood", "my_mood")

#: Imaginary books at the baseline added to every group before averaging.
PRIOR_BOOKS = 3

#: Fewest books behind a genre or mood for it to count towards a book's fit.
FIT_MIN_BOOKS = 2


def genre_key(name: str) -> str:
    """A genre to compare by: letters and digits only, and British "-our"
    spelt the American way, so humor finds Humour and color Colour."""
    return text_key(name).replace("our", "or")


def _mood_key(name: str) -> str:
    return name.strip().lower()


def _author_key(name: str) -> str:
    return " ".join(name.split())


#: How each kind groups its tags.
KEYS = {"author": _author_key, "genre": genre_key, "mood": _mood_key, "my_mood": _mood_key}


@dataclass(frozen=True, slots=True)
class Score:
    """How one author, genre or mood rates."""

    name: str
    books: int
    average: float
    adjusted: float
    difference: float


@dataclass(frozen=True, slots=True)
class Scores:
    """Every author, genre or mood of one kind, and the baseline they are
    measured from."""

    kind: str
    baseline: float | None
    books: int
    by_key: dict[str, Score]


def rated_books() -> list[dict[str, Any]]:
    """Every book read and rated, with its tags of every kind."""
    return db.query(
        """
        SELECT b.book_id, b.my_rating, b.authors AS author, b.genres AS genre,
               b.moods AS mood, coalesce(i.moods, []) AS my_mood
        FROM books b LEFT JOIN my_impressions i USING (book_id)
        WHERE b.status = 'read' AND b.my_rating IS NOT NULL
        ORDER BY b.book_id
        """
    )


def scores(kind: Kind, books: list[dict[str, Any]]) -> Scores:
    """Score every tag of one kind over these rated books."""
    key = KEYS[kind]
    tagged = [b for b in books if b[kind]]
    if not tagged:
        return Scores(kind=kind, baseline=None, books=0, by_key={})
    baseline = sum(b["my_rating"] for b in tagged) / len(tagged)

    ratings: dict[str, list[float]] = {}
    spellings: dict[str, Counter[str]] = {}
    for book in tagged:
        # Humor and Humour on one book are one genre, counted once.
        keys: set[str] = set()
        for name in book[kind]:
            k = key(name)
            if k:
                spellings.setdefault(k, Counter())[name.strip()] += 1
                keys.add(k)
        for k in keys:
            ratings.setdefault(k, []).append(book["my_rating"])

    by_key = {}
    for k, values in ratings.items():
        n = len(values)
        average = sum(values) / n
        adjusted = (sum(values) + PRIOR_BOOKS * baseline) / (n + PRIOR_BOOKS)
        by_key[k] = Score(
            name=spellings[k].most_common(1)[0][0],
            books=n,
            average=round(average, 2),
            adjusted=round(adjusted, 2),
            difference=round(adjusted - baseline, 2),
        )
    return Scores(kind=kind, baseline=round(baseline, 2), books=len(tagged), by_key=by_key)


def fit(
    genres: list[str], moods: list[str], genre_scores: Scores, mood_scores: Scores
) -> tuple[float | None, list[Score]]:
    """How well a book's genres and moods fit the reader's taste: the
    average difference of those with :data:`FIT_MIN_BOOKS` books behind
    them, and those scores, the weightiest first. None if none count."""
    found: dict[str, Score] = {}
    for names, scored, key in ((genres, genre_scores, genre_key), (moods, mood_scores, _mood_key)):
        for name in names:
            score = scored.by_key.get(key(name))
            if score is not None and score.books >= FIT_MIN_BOOKS:
                found[f"{scored.kind}:{key(name)}"] = score
    if not found:
        return None, []
    parts = sorted(found.values(), key=lambda s: -abs(s.difference))
    return round(sum(s.difference for s in parts) / len(parts), 2), parts
