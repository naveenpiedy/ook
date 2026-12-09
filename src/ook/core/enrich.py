"""Fetching metadata for every book and edition in the library.

Three sources, in order of trust:

1. **The book's own Hardcover record**: description, release date, pages,
   community rating, genres, moods, content warnings, series, every
   contributor with their role, and a cover. Fetched fifty at a time.
2. **A fuller Hardcover record of the same book.** Hardcover holds
   duplicates, and the one in your library is sometimes a thin one -- a
   comic issue with no cover, no credits and no genres. When a record lacks
   a cover or credits, or has neither a description nor genres, Hardcover's
   search is asked for another record with the same title and author, and
   its fields fill the gaps.
3. **Open Library**, last, for a cover or description still missing.

Everything is cached: books and editions by id, fallbacks by book. A
second run fetches only what is new, unless asked to refresh.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Protocol

from ook.core import db, progress
from ook.core.hardcover import BookDetails, EditionDetails, SearchHit
from ook.core.openlibrary import Work
from ook.core.resolve import authors_agree, best_work, main_title, titles_agree


class Hardcover(Protocol):
    """What enriching needs from Hardcover. Tests pass a fake."""

    requests_made: int

    def books_by_id(self, ids: list[int]) -> list[BookDetails]: ...

    def editions_by_id(self, ids: list[int]) -> list[EditionDetails]: ...

    def search_books(self, text: str, per_page: int = 5) -> list[SearchHit]: ...


class OpenLibrary(Protocol):
    """What enriching needs from Open Library. Tests pass a fake."""

    requests_made: int

    def search(self, title: str, author: str | None, limit: int = 5) -> list[Work]: ...

    def description(self, work_id: str) -> str | None: ...


#: Books or editions per request: well inside what Hardcover accepts, and
#: small enough that a failure costs little.
BATCH = 50


@dataclass(frozen=True, slots=True)
class Enriched:
    """What an enrich run did."""

    books_fetched: int
    editions_fetched: int
    books_checked_for_gaps: int
    gaps_filled_from_hardcover: int
    gaps_filled_from_open_library: int
    hardcover_requests: int
    open_library_requests: int


def enrich_all(
    hardcover: Hardcover, openlibrary: OpenLibrary | None, *, refresh: bool = False
) -> Enriched:
    """Fetch metadata for books and editions not yet fetched, then fill gaps.

    Each batch is written as it arrives, so an interrupted run keeps what it
    fetched and the next one carries on.

    Args:
        hardcover: The Hardcover client.
        openlibrary: The Open Library client, or None to skip it.
        refresh: Fetch everything again, and look for gaps again, rather than
            only what is new.
    """
    books = _fetch_books(hardcover, _wanted("hardcover_book_id", "hardcover_books", refresh))
    editions = _fetch_editions(
        hardcover, _wanted("hardcover_edition_id", "hardcover_editions", refresh)
    )
    checked, from_hardcover, from_open_library = _fill_gaps(hardcover, openlibrary, refresh)
    return Enriched(
        books_fetched=books,
        editions_fetched=editions,
        books_checked_for_gaps=checked,
        gaps_filled_from_hardcover=from_hardcover,
        gaps_filled_from_open_library=from_open_library,
        hardcover_requests=hardcover.requests_made,
        open_library_requests=openlibrary.requests_made if openlibrary is not None else 0,
    )


def _wanted(column: str, cache: str, refresh: bool) -> list[int]:
    return [
        row["id"]
        for row in db.query(
            f"""
            SELECT DISTINCT i.{column} AS id FROM book_identity i
            WHERE i.{column} IS NOT NULL
              {"" if refresh else f"AND i.{column} NOT IN (SELECT {column} FROM {cache})"}
            ORDER BY 1
            """
        )
    ]


# ------------------------------------------------------------------ books and editions

def _fetch_books(hardcover: Hardcover, ids: list[int]) -> int:
    batches = [ids[start:start + BATCH] for start in range(0, len(ids), BATCH)]
    for batch in progress.track(batches, "Fetching books from Hardcover"):
        found = {book.book_id: book for book in hardcover.books_by_id(batch)}
        _store_books(found.values(), missing=[i for i in batch if i not in found])
    return len(ids)


def _store_books(books, missing: list[int]) -> None:
    rows = [_book_row(book) for book in books]
    rows += [{"hardcover_book_id": book_id, "found": False} for book_id in missing]
    ids = [row["hardcover_book_id"] for row in rows]
    conn = db.get_connection()
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("DELETE FROM hardcover_books WHERE hardcover_book_id IN (SELECT unnest(?::BIGINT[]))", [ids])
        db.insert_rows("hardcover_books", rows)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _book_row(book: BookDetails) -> dict:
    row = asdict(book)
    return {
        "hardcover_book_id": book.book_id,
        "found": True,
        "slug": book.slug,
        "title": book.title,
        "subtitle": book.subtitle,
        "description": book.description,
        "release_date": _iso_date(book.release_date),
        "release_year": book.release_year,
        "pages": book.pages,
        "rating": book.rating,
        "ratings_count": book.ratings_count,
        "users_count": book.users_count,
        "users_read_count": book.users_read_count,
        "cover_url": book.cover_url,
        "cover_color": book.cover_color,
        "genres": book.genres,
        "moods": book.moods,
        "tags": book.tags,
        "content_warnings": book.content_warnings,
        "series": row["series"],
        "contributors": row["contributors"],
    }


def _fetch_editions(hardcover: Hardcover, ids: list[int]) -> int:
    batches = [ids[start:start + BATCH] for start in range(0, len(ids), BATCH)]
    for batch in progress.track(batches, "Fetching editions from Hardcover"):
        found = {edition.edition_id: edition for edition in hardcover.editions_by_id(batch)}
        rows = [
            {
                **{k: v for k, v in asdict(edition).items() if k not in ("edition_id", "book_id")},
                "hardcover_edition_id": edition.edition_id,
                "hardcover_book_id": edition.book_id,
                "found": True,
                "release_date": _iso_date(edition.release_date),
            }
            for edition in found.values()
        ]
        rows += [{"hardcover_edition_id": i, "found": False} for i in batch if i not in found]
        conn = db.get_connection()
        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute(
                "DELETE FROM hardcover_editions WHERE hardcover_edition_id IN (SELECT unnest(?::BIGINT[]))",
                [batch],
            )
            db.insert_rows("hardcover_editions", rows)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    return len(ids)


def _iso_date(value: str | None) -> str | None:
    """Hardcover dates are ISO already; anything else is dropped, not guessed."""
    if value and len(value) >= 10 and value[4] == "-" and value[7] == "-":
        return value[:10]
    return None


# ------------------------------------------------------------------ gaps

def _fill_gaps(
    hardcover: Hardcover, openlibrary: OpenLibrary | None, refresh: bool
) -> tuple[int, int, int]:
    """Look for fuller records and Open Library data for thin books.

    Returns:
        Books checked, books helped by another Hardcover record, and books
        helped by Open Library.
    """
    thin = db.query(
        f"""
        SELECT h.hardcover_book_id, h.title AS hardcover_title,
               h.contributors, h.cover_url, h.description, h.genres,
               (SELECT min(i.title) FROM book_identity i
                WHERE i.hardcover_book_id = h.hardcover_book_id) AS site_title,
               (SELECT min(i.author) FROM book_identity i
                WHERE i.hardcover_book_id = h.hardcover_book_id) AS site_author
        FROM hardcover_books h
        WHERE h.found
          AND h.hardcover_book_id IN (SELECT hardcover_book_id FROM book_identity)
          AND (h.cover_url IS NULL OR len(h.contributors) = 0
               OR (h.description IS NULL AND len(h.genres) = 0))
          {"" if refresh else "AND h.hardcover_book_id NOT IN (SELECT hardcover_book_id FROM metadata_fallbacks)"}
        ORDER BY 1
        """
    )
    from_hardcover = from_open_library = 0
    for book in progress.track(thin, "Filling gaps in thin records"):
        title = book["hardcover_title"] or book["site_title"]
        authors = [c["name"] for c in book["contributors"] or [] if c["role"] == "Author"]
        author = authors[0] if authors else book["site_author"]

        donor = _find_donor(hardcover, book["hardcover_book_id"], title, author)
        if donor is not None:
            from_hardcover += 1

        cover = book["cover_url"] or (donor.cover_url if donor else None)
        description = book["description"] or (donor.description if donor else None)
        work = None
        ol_description = None
        if openlibrary is not None and author and (cover is None or description is None):
            work = best_work(title, author, openlibrary.search(main_title(title), author))
            if work is not None and description is None:
                ol_description = openlibrary.description(work.work_id)
            if work is not None and ((cover is None and work.cover_url) or ol_description):
                from_open_library += 1

        conn = db.get_connection()
        conn.execute(
            "DELETE FROM metadata_fallbacks WHERE hardcover_book_id = ?", [book["hardcover_book_id"]]
        )
        conn.execute(
            """
            INSERT INTO metadata_fallbacks (hardcover_book_id, donor_book_id, openlibrary_work_id,
                                            openlibrary_cover_url, openlibrary_description, checked_at)
            VALUES (?, ?, ?, ?, ?, now())
            """,
            [
                book["hardcover_book_id"],
                donor.book_id if donor else None,
                work.work_id if work else None,
                work.cover_url if work else None,
                ol_description,
            ],
        )
    return len(thin), from_hardcover, from_open_library


def _find_donor(
    hardcover: Hardcover, book_id: int, title: str, author: str | None
) -> BookDetails | None:
    """Another Hardcover record of the same book with more filled in.

    Only a record whose title and author both agree, and that actually has a
    cover or credits the thin one lacks, is used; the most-read wins. With
    no author known there is no match at all: many different books are
    called "Norse Mythology", and a title alone cannot say which.
    """
    if not author:
        return None
    hits = [
        hit for hit in hardcover.search_books(" ".join(p for p in (main_title(title), author) if p))
        if hit.book_id != book_id
        and titles_agree(title, hit.title)
        and authors_agree(author, hit.author_names)
    ]
    if not hits:
        return None
    details = hardcover.books_by_id([hit.book_id for hit in hits])
    useful = [d for d in details if d.cover_url or d.contributors or d.description]
    if not useful:
        return None
    readers = {hit.book_id: hit.users_count for hit in hits}
    donor = max(useful, key=lambda d: readers.get(d.book_id, 0))
    _store_books([donor], missing=[])
    return donor
