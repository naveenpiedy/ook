"""Placing every staged row on Hardcover: which book is it?

The sites rarely agree on an edition, so an ISBN only links two of them when
both happen to have the same printing. Hardcover, though, knows which
editions belong to which book, so each row is placed by asking it, most
certain evidence first:

1. **Hardcover's own rows** carry their book id already.
2. **Your Hardcover library.** A row whose title and author agree with
   exactly one book you have on Hardcover is that book. This comes before
   ISBN because Hardcover holds duplicate records -- comics especially --
   and the record you chose is the one that should win, not whichever
   duplicate another site's edition happens to belong to. It needs no
   network, so it is redone after every import.
3. **ISBN.** Hardcover looks up a hundred at a time, and an ISBN names one
   edition of one book, so a match here is as good as certain.
4. **Hardcover search** by title and first author, for rows with no ISBN or
   one Hardcover lacks. A hit is accepted only when its title and an author
   both agree with the row; "Untitled" by Rick Riordan does not become
   "Untitled Percy Jackson #8" on a hunch.
5. **Open Library**, by title and author. Its work lists the ISBNs of many
   editions, and when Hardcover knows any of them the book is placed after
   all. When it does not, the Open Library work id is kept on its own.

Anything still unplaced is recorded as ``not_found`` rather than guessed at;
the merge falls back to matching such rows by title. Answers are cached by
what was asked, so running this again asks only about what is new.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Protocol

from ook.core import db, progress
from ook.core.hardcover import ISBN_BATCH, Edition, SearchHit
from ook.core.openlibrary import Work

#: Methods that a later run may try again with `retry_unresolved`.
RETRYABLE_METHODS = ("not_found", "open_library_only")


class Hardcover(Protocol):
    """What resolving needs from Hardcover. Tests pass a fake."""

    requests_made: int

    def editions_by_isbn(self, isbn13: list[str], isbn10: list[str]) -> list[Edition]: ...

    def search_books(self, text: str, per_page: int = 5) -> list[SearchHit]: ...


class OpenLibrary(Protocol):
    """What resolving needs from Open Library. Tests pass a fake."""

    requests_made: int

    def search(self, title: str, author: str | None, limit: int = 5) -> list[Work]: ...


@dataclass(frozen=True, slots=True)
class Resolved:
    """What a resolve run did."""

    isbns_looked_up: int
    titles_looked_up: int
    hardcover_requests: int
    open_library_requests: int


def resolve_all(
    hardcover: Hardcover,
    openlibrary: OpenLibrary | None,
    *,
    retry_unresolved: bool = False,
) -> Resolved:
    """Look up every staged row not yet placed, and cache the answers.

    Each answer is written as soon as it arrives, so an interrupted run loses
    nothing and the next one carries on.

    Args:
        hardcover: The Hardcover client.
        openlibrary: The Open Library client, or None to skip that fallback.
        retry_unresolved: Ask again about ISBNs Hardcover did not know and
            titles nobody could place -- worth it once in a while, since
            both services keep adding books.
    """
    match_hardcover_library()
    isbns = _look_up_isbns(hardcover, retry_unresolved)
    titles = _look_up_titles(hardcover, openlibrary, retry_unresolved)
    return Resolved(
        isbns_looked_up=isbns,
        titles_looked_up=titles,
        hardcover_requests=hardcover.requests_made,
        open_library_requests=openlibrary.requests_made if openlibrary is not None else 0,
    )


# ------------------------------------------------------------------ your library

def match_hardcover_library() -> int:
    """Match Goodreads and StoryGraph rows to books in your Hardcover library.

    Local and cheap, so it is rebuilt whole every time rather than cached:
    after each import as well as each resolve, so it always reflects the
    latest Hardcover export.

    A Hardcover row whose author agrees outranks one with no author at all
    (some comics have none); if more than one book is left at the top, the
    row is ambiguous and left to ISBN and search.

    Returns:
        Rows matched.
    """
    library = db.query(
        "SELECT hardcover_book_id, title, authors[1] AS author FROM staging_hardcover"
    )
    wanted = db.query(
        """
        SELECT ook_lookup_key(title, authors) AS lookup_key,
               min(title) AS title, min(authors[1]) AS author
        FROM staged_books WHERE source <> 'hardcover'
        GROUP BY 1
        """
    )
    matches = []
    for row in wanted:
        named, authorless = set(), set()
        titles: dict[int, str] = {}
        for book in library:
            if not titles_agree(row["title"], book["title"]):
                continue
            if book["author"] and row["author"]:
                if not authors_agree(row["author"], [book["author"]]):
                    continue
                named.add(book["hardcover_book_id"])
            else:
                authorless.add(book["hardcover_book_id"])
            titles[book["hardcover_book_id"]] = book["title"]
        best = named or authorless
        if len(best) == 1:
            book_id = next(iter(best))
            matches.append((row["lookup_key"], book_id, titles[book_id]))

    conn = db.get_connection()
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("DELETE FROM hardcover_library_matches")
        if matches:
            conn.execute(
                """
                INSERT INTO hardcover_library_matches (lookup_key, hardcover_book_id, hardcover_title)
                SELECT unnest(?::VARCHAR[]), unnest(?::BIGINT[]), unnest(?::VARCHAR[])
                """,
                [[m[0] for m in matches], [m[1] for m in matches], [m[2] for m in matches]],
            )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return len(matches)


# ------------------------------------------------------------------ ISBNs

def _look_up_isbns(hardcover: Hardcover, retry: bool) -> int:
    pending = [
        row["isbn"]
        for row in db.query(
            f"""
            WITH wanted AS (
                SELECT isbn13 AS isbn FROM staged_books WHERE source <> 'hardcover'
                UNION
                SELECT isbn10 FROM staged_books WHERE source <> 'hardcover'
            )
            SELECT w.isbn FROM wanted w
            LEFT JOIN isbn_lookups l USING (isbn)
            WHERE w.isbn IS NOT NULL
              AND (l.isbn IS NULL {"OR l.hardcover_book_id IS NULL" if retry else ""})
            ORDER BY w.isbn
            """
        )
    ]
    if not pending:
        return 0

    batches = [pending[start:start + ISBN_BATCH] for start in range(0, len(pending), ISBN_BATCH)]
    for batch in progress.track(batches, "Looking up ISBNs on Hardcover"):
        thirteens = [isbn for isbn in batch if len(isbn) == 13]
        tens = [isbn for isbn in batch if len(isbn) == 10]
        editions = hardcover.editions_by_isbn(thirteens, tens)
        _store_isbns(batch, editions)
    return len(pending)


def _store_isbns(asked: list[str], editions: list[Edition]) -> None:
    """Record every ISBN asked about, found or not.

    An ISBN shared by several Hardcover editions -- it happens, through
    duplicate records -- takes the lowest edition id, so the answer is stable
    from one run to the next.
    """
    found: dict[str, Edition] = {}
    for edition in sorted(editions, key=lambda e: e.edition_id):
        for isbn in (edition.isbn13, edition.isbn10):
            if isbn:
                found.setdefault(isbn, edition)

    # Three parallel lists unnested together: one statement for the batch,
    # rather than executemany's statement per row.
    db.get_connection().execute(
        """
        INSERT INTO isbn_lookups (isbn, hardcover_book_id, hardcover_edition_id, looked_up_at)
        SELECT unnest(?::VARCHAR[]), unnest(?::BIGINT[]), unnest(?::BIGINT[]), now()
        ON CONFLICT (isbn) DO UPDATE SET
            hardcover_book_id = excluded.hardcover_book_id,
            hardcover_edition_id = excluded.hardcover_edition_id,
            looked_up_at = excluded.looked_up_at
        """,
        [
            asked,
            [found[isbn].book_id if isbn in found else None for isbn in asked],
            [found[isbn].edition_id if isbn in found else None for isbn in asked],
        ],
    )


# ------------------------------------------------------------------ titles

def _look_up_titles(hardcover: Hardcover, openlibrary: OpenLibrary | None, retry: bool) -> int:
    methods = ["'pending'"] + ([f"'{m}'" for m in RETRYABLE_METHODS] if retry else [])
    pending = db.query(
        f"""
        SELECT lookup_key, min(title) AS title, min(author) AS author
        FROM book_identity
        WHERE source <> 'hardcover' AND method IN ({", ".join(methods)})
        GROUP BY lookup_key
        ORDER BY lookup_key
        """
    )
    for row in progress.track(pending, "Searching for books by title"):
        _store_title(row, _place_by_title(hardcover, openlibrary, row["title"], row["author"]))
    return len(pending)


@dataclass(frozen=True, slots=True)
class _Placement:
    method: str
    hardcover_book_id: int | None = None
    hardcover_title: str | None = None
    openlibrary_work_id: str | None = None
    openlibrary_title: str | None = None


def _place_by_title(
    hardcover: Hardcover, openlibrary: OpenLibrary | None, title: str, author: str | None
) -> _Placement:
    hits = hardcover.search_books(" ".join(part for part in (main_title(title), author) if part))
    hit = best_hit(title, author, hits)
    if hit is not None:
        return _Placement("search", hardcover_book_id=hit.book_id, hardcover_title=hit.title)

    if openlibrary is None:
        return _Placement("not_found")
    works = openlibrary.search(main_title(title), author)
    work = best_work(title, author, works)
    if work is None:
        return _Placement("not_found")

    book = _book_for_isbns(hardcover, work.isbns)
    if book is not None:
        return _Placement(
            "open_library",
            hardcover_book_id=book.book_id,
            hardcover_title=book.title,
            openlibrary_work_id=work.work_id,
            openlibrary_title=work.title,
        )
    return _Placement(
        "open_library_only", openlibrary_work_id=work.work_id, openlibrary_title=work.title
    )


def _book_for_isbns(hardcover: Hardcover, isbns: list[str]) -> Edition | None:
    """The Hardcover book most of these ISBNs belong to, if any."""
    cleaned = [isbn.upper() for isbn in isbns if len(isbn) in (10, 13)]
    if not cleaned:
        return None
    editions = hardcover.editions_by_isbn(
        [isbn for isbn in cleaned if len(isbn) == 13], [isbn for isbn in cleaned if len(isbn) == 10]
    )
    if not editions:
        return None
    # Open Library sometimes files a sequel's edition under a work; a vote
    # keeps one stray ISBN from deciding.
    votes = Counter(edition.book_id for edition in editions)
    winner = votes.most_common(1)[0][0]
    return min((e for e in editions if e.book_id == winner), key=lambda e: e.edition_id)


def _store_title(row: dict, placement: _Placement) -> None:
    db.get_connection().execute(
        """
        INSERT INTO title_lookups (lookup_key, title, author, method, hardcover_book_id,
                                   hardcover_title, openlibrary_work_id, openlibrary_title,
                                   looked_up_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, now())
        ON CONFLICT (lookup_key) DO UPDATE SET
            title = excluded.title,
            author = excluded.author,
            method = excluded.method,
            hardcover_book_id = excluded.hardcover_book_id,
            hardcover_title = excluded.hardcover_title,
            openlibrary_work_id = excluded.openlibrary_work_id,
            openlibrary_title = excluded.openlibrary_title,
            looked_up_at = excluded.looked_up_at
        """,
        [
            row["lookup_key"], row["title"], row["author"], placement.method,
            placement.hardcover_book_id, placement.hardcover_title,
            placement.openlibrary_work_id, placement.openlibrary_title,
        ],
    )


# ------------------------------------------------------------------ matching

def text_key(text: str | None) -> str:
    """Letters and digits only, lower-cased, accents removed.

    Mirrors the schema's ``ook_text_key`` macro, so a title compared here is
    compared the way the cache key was built.
    """
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if ch.isalnum() and not unicodedata.combining(ch)).lower()


def main_title(title: str) -> str:
    """The title before any subtitle: "Mistborn" for "Mistborn: The Final Empire"."""
    return title.split(":", 1)[0].strip() or title


_ARTICLES = ("the", "a", "an")


def _forms(text: str) -> set[str]:
    """A title's key, with and without a leading article."""
    forms = {text_key(text)}
    words = text.strip().split(" ", 1)
    if len(words) == 2 and words[0].lower() in _ARTICLES:
        forms.add(text_key(words[1]))
    return {form for form in forms if form}


def _one_title_agrees(mine: str, theirs: str) -> bool:
    if _forms(mine) & _forms(theirs):
        return True
    # A subtitle one site gives and the other leaves off: "I Have the Streets"
    # is "I Have the Streets: A Kutti Cricket Story". Only when one side has
    # no subtitle at all -- two different subtitles are two different books,
    # as "Mistborn: Secret History" is not "Mistborn: The Final Empire".
    if ":" not in mine and _forms(mine) & _forms(main_title(theirs)):
        return True
    return ":" not in theirs and bool(_forms(main_title(mine)) & _forms(theirs))


def titles_agree(title: str, candidate: str, alternatives: list[str] | None = None) -> bool:
    """Whether a search result's title is plausibly the row's.

    Equal once punctuation, case and a leading article are set aside, or
    equal but for a subtitle only one of them has, or equal to one of the
    result's alternative titles. Not a substring test: "Untitled" must not
    match "Untitled Percy Jackson and the Olympians #8".
    """
    return any(
        _one_title_agrees(title, theirs) for theirs in [candidate, *(alternatives or [])]
    )


#: Generational suffixes, which one site writes and another leaves off --
#: "Kurt Vonnegut Jr." and "Kurt Vonnegut" -- so they are never the surname.
#: Mirrored in the schema's ``ook_surname`` macro.
_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv"})


def surname(name: str) -> str:
    """The last word of a name that is not a suffix, as a text key.

    Mirrors the schema's ``ook_surname`` macro, which builds the cache key.
    """
    keys = [text_key(part) for part in name.replace(",", " ").split()]
    keys = [key for key in keys if key and key not in _SUFFIXES]
    return keys[-1] if keys else ""


def authors_agree(author: str | None, candidates: list[str]) -> bool:
    """Whether the row's first author is among the result's, by surname.

    A row with no author agrees with anything: only Hardcover's own rows
    lack one, and those are never searched for.
    """
    if not author:
        return True
    wanted = surname(author)
    return any(surname(name) == wanted for name in candidates) if wanted else True


def best_hit(title: str, author: str | None, hits: list[SearchHit]) -> SearchHit | None:
    """The most-read search hit whose title and author both agree, if any.

    A hit whose own title agrees beats one that agrees only through an
    alternative title, however popular: Hardcover lists "The Two Towers"
    among the alternative titles of "The Fellowship of the Ring", which has
    more readers.
    """
    by_author = [hit for hit in hits if authors_agree(author, hit.author_names)]
    direct = [hit for hit in by_author if titles_agree(title, hit.title)]
    if direct:
        return max(direct, key=lambda hit: hit.users_count)
    alternative = [hit for hit in by_author if titles_agree(title, hit.title, hit.alternative_titles)]
    if alternative:
        return max(alternative, key=lambda hit: hit.users_count)
    return None


def best_work(title: str, author: str | None, works: list[Work]) -> Work | None:
    """The first Open Library work whose title and author both agree, if any."""
    for work in works:
        if titles_agree(title, work.title) and authors_agree(author, work.author_names):
            return work
    return None
