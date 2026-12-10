"""Book plugins: one book at a time."""

from __future__ import annotations

from datetime import date

from ook.core import db
from ook.core.errors import NoResultError, OokError
from ook.core.merge import _local_id
from ook.core.registry import plugin
from ook.core.results import Result

#: How close a misspelt title must be to count, as Jaro-Winkler similarity.
CLOSE_ENOUGH = 0.88

#: Most candidates listed when a title matches several books.
MAX_CANDIDATES = 10


class AmbiguousBookError(OokError):
    """A title matches more than one book."""


class SiteEntry(Result):
    """What one site says about the book."""

    source: str
    """goodreads, storygraph or hardcover."""
    title: str
    """The title as that site gives it."""
    status: str | None
    """Your status there. None for a StoryGraph row recording only an extra
    edition."""
    rating: float | None
    """Your rating there, out of 5."""
    date_added: date | None
    """When you added it there."""
    date_finished: date | None
    """When that site says you last finished it."""
    edition: str | None
    """The edition the site has it as, when known: format, publisher, year."""
    isbn13: str | None
    """That edition's ISBN-13, as the site gives it."""
    matched_by: str
    """How this row was matched to the book: hardcover_export,
    hardcover_library, isbn, search, open_library, open_library_only,
    not_found or pending."""


class ReadEntry(Result):
    """One read of the book."""

    read_number: int
    """1 for the first read."""
    status: str
    """read, dnf, reading or paused."""
    started: date | None
    """When you started, if any site recorded it."""
    finished: date | None
    """When you finished or stopped."""
    days: int | None
    """Days it took, counting the day started and the day finished, as
    stats' pace does: a book started and finished on one day took 1."""
    edition: str | None
    """The edition read, when known: format, publisher, year."""
    hardcover_edition_id: int | None
    """Its Hardcover edition id."""
    recorded_by: list[str]
    """The sites that recorded this read."""
    edition_named_by: list[str]
    """The sites that named this edition for it. One site among several
    means the source priority decided."""


class EditionEntry(Result):
    """An edition you read or own."""

    hardcover_edition_id: int
    """Hardcover edition id."""
    edition: str
    """Format, publisher and year."""
    isbn13: str | None
    """ISBN-13."""
    pages: int | None
    """Page count."""
    times_read: int
    """Reads of this edition."""
    owned: bool
    """Whether a site marks it as owned."""


class BookCard(Result):
    """Everything the library knows about one book."""

    book_id: int
    """The book's id in the library: its Hardcover id, or negative if
    Hardcover does not have it."""
    title: str
    """Title."""
    subtitle: str | None
    """Subtitle."""
    authors: list[str]
    """Authors."""
    status: str
    """Your merged status: read, reading, paused, want or dnf."""
    my_rating: float | None
    """Your rating, from the first site in OOK_RATING_PRIORITY that has one."""
    my_rating_source: str | None
    """The site it came from."""
    read_count: int
    """Times read or abandoned."""
    owned: bool
    """Whether any site marks it as owned."""
    date_added: date | None
    """When you first added it anywhere."""
    series: list[str]
    """Every series it belongs to, with its number."""
    contributors: list[str]
    """Everyone credited other than the authors, with their role."""
    shelves: list[str]
    """Your shelves, tags and lists, across the sites."""
    my_impressions: list[str]
    """What you recorded about it yourself: moods, pace, and StoryGraph's
    character questions."""
    genres: list[str]
    """Community genres from Hardcover."""
    moods: list[str]
    """Community moods from Hardcover."""
    content_warnings: list[str]
    """Community content warnings from Hardcover."""
    pages: int | None
    """Typical page count."""
    release_year: int | None
    """First published."""
    community_rating: float | None
    """Average rating from Hardcover readers."""
    readers: int | None
    """Hardcover readers with it in their library."""
    description: str | None
    """Description."""
    cover_url: str | None
    """Cover image URL."""
    hardcover_url: str | None
    """The book's page on hardcover.app."""
    metadata_from: str
    """Where the metadata came from: hardcover, hardcover_duplicate (a fuller
    Hardcover record of the same book), or sites if not enriched. Cover and
    description sources are noted beside them when they differ."""
    sites: list[SiteEntry]
    """What each site says, one entry per row: a site can list a book twice,
    as two editions."""
    reads: list[ReadEntry]
    """Every read, in order."""
    editions: list[EditionEntry]
    """Editions you read or own."""


@plugin(category="explore")
def book(which: str) -> BookCard:
    """Show everything about one book: your status, every read, and each site's view.

    Brings together the merged book -- status, rating, reads, editions,
    series, credits, genres, description, cover -- with what Goodreads,
    StoryGraph and Hardcover each say about it, and how each site's row was
    matched. The quickest way to check a merge, or to see why a book's
    edition, rating or status came out as it did.

    Args:
        which: The book's title, or its book_id. Case, punctuation and small
            misspellings in a title do not matter, and a leading "The" can
            be left off. A number is taken as a book_id only if a book has
            that id; otherwise it is searched for as a title, so "1984"
            still finds Orwell.

    Returns:
        The book's card.

    Raises:
        NoResultError: If nothing matches.
        AmbiguousBookError: If the title matches several books; the message
            lists them with their ids, to ask again with one.
    """
    book_id = _by_id(which)
    if book_id is None:
        book_id = _find(which)
    rows = db.query("SELECT * FROM books WHERE book_id = ?", [book_id])
    if not rows:
        raise NoResultError(f"No book with id {book_id} in your library.")
    found = rows[0]

    contributors = db.query(
        "SELECT name, role FROM book_contributors WHERE book_id = ? ORDER BY position", [book_id]
    )
    series = db.query(
        "SELECT series, position FROM book_series WHERE book_id = ? ORDER BY position IS NULL, series",
        [book_id],
    )
    return BookCard(
        book_id=book_id,
        title=found["title"],
        subtitle=found["subtitle"],
        authors=list(found["authors"]),
        status=found["status"],
        my_rating=found["my_rating"],
        my_rating_source=found["my_rating_source"],
        read_count=found["read_count"],
        owned=found["owned"],
        date_added=found["date_added"],
        series=[
            f"{entry['series']} #{entry['position']:g}" if entry["position"] is not None else entry["series"]
            for entry in series
        ],
        contributors=[f"{c['name']} ({c['role']})" for c in contributors if c["role"] != "Author"],
        shelves=[row["shelf"] for row in db.query(
            "SELECT shelf FROM book_shelves WHERE book_id = ? ORDER BY shelf", [book_id]
        )],
        my_impressions=_impressions(book_id),
        genres=list(found["genres"]),
        moods=list(found["moods"]),
        content_warnings=list(found["content_warnings"]),
        pages=found["pages"],
        release_year=found["release_year"],
        community_rating=round(found["community_rating"], 2) if found["community_rating"] else None,
        readers=found["readers"],
        description=_with_source(found["description"], found["description_source"], found["metadata_source"]),
        cover_url=_with_source(found["cover_url"], found["cover_source"], found["metadata_source"]),
        hardcover_url=found["hardcover_url"],
        metadata_from=found["metadata_source"],
        sites=_sites(book_id),
        reads=_reads(book_id),
        editions=_editions(book_id),
    )


# ------------------------------------------------------------------ finding

def _by_id(which: str) -> int | None:
    """The book with this id, if `which` is one; None to search by title."""
    text = which.strip()
    if not text.lstrip("-").isdigit():
        return None
    found = db.query("SELECT book_id FROM books WHERE book_id = ?", [int(text)])
    return found[0]["book_id"] if found else None


def _find(title: str) -> int:
    """The book a title names: exact first, then containing, then close."""
    candidates = db.query(
        """
        WITH wanted AS (SELECT ook_text_key(?) AS key,
                               ook_text_key(regexp_replace(?, '^\\s*(the|a|an)\\s+', '', 'i')) AS bare),
        keyed AS (
            SELECT b.book_id, b.title, b.authors[1] AS author, b.status,
                   ook_text_key(b.title) AS key,
                   ook_text_key(regexp_replace(b.title, '^\\s*(the|a|an)\\s+', '', 'i')) AS bare
            FROM books b
        )
        SELECT k.book_id, k.title, k.author, k.status,
               k.key = w.key OR k.bare = w.bare AS exact,
               contains(k.key, w.bare) AS partial,
               jaro_winkler_similarity(k.key, w.key) AS similarity
        FROM keyed k, wanted w
        WHERE w.key <> ''
        """,
        [title, title],
    )
    for test in (
        lambda c: c["exact"],
        lambda c: c["partial"],
        lambda c: c["similarity"] >= CLOSE_ENOUGH,
    ):
        matches = [c for c in candidates if test(c)]
        if len(matches) == 1:
            return matches[0]["book_id"]
        if matches:
            matches.sort(key=lambda c: (-c["similarity"], c["title"]))
            listed = "; ".join(
                f"{c['book_id']}: {c['title']}" + (f" by {c['author']}" if c["author"] else "") + f" ({c['status']})"
                for c in matches[:MAX_CANDIDATES]
            )
            more = f" and {len(matches) - MAX_CANDIDATES} more" if len(matches) > MAX_CANDIDATES else ""
            raise AmbiguousBookError(
                f"{len(matches)} books match {title!r}: {listed}{more}. "
                f"Ask again with the book's id, or a fuller title."
            )
    raise NoResultError(f"No book in your library matches {title!r}.")


# ------------------------------------------------------------------ parts

#: Hardcover's reading formats, for an edition with no format of its own.
_READING_FORMATS = {"Read": "Print", "Ebook": "Ebook", "Listened": "Audiobook"}


def _edition_label(edition: dict | None) -> str | None:
    if not edition or not edition.get("hardcover_edition_id"):
        return None
    parts = [
        edition.get("edition_format")
        or _READING_FORMATS.get(edition.get("reading_format"))
        or "Unknown format",
        edition.get("publisher"),
        str(edition["release_date"].year) if edition.get("release_date") else None,
    ]
    return ", ".join(part for part in parts if part)


def _sites(book_id: int) -> list[SiteEntry]:
    rows = db.query(
        """
        SELECT i.source, i.row_number, i.hardcover_book_id, i.lookup_key, i.method,
               b.title, b.status, b.my_rating, b.date_added, b.date_finished, b.isbn13,
               e.hardcover_edition_id, e.edition_format, e.reading_format, e.publisher, e.release_date
        FROM book_identity i
        JOIN staged_books b USING (source, row_number)
        LEFT JOIN hardcover_editions e
               ON e.hardcover_edition_id = i.hardcover_edition_id AND e.found
        ORDER BY list_position(['goodreads', 'storygraph', 'hardcover'], i.source), i.row_number
        """
    )
    return [
        SiteEntry(
            source=row["source"],
            title=row["title"],
            status=row["status"],
            rating=row["my_rating"],
            date_added=row["date_added"],
            date_finished=row["date_finished"],
            edition=_edition_label(row),
            isbn13=row["isbn13"],
            matched_by=row["method"],
        )
        for row in rows
        if (row["hardcover_book_id"] or _local_id(row["lookup_key"])) == book_id
    ]


def _reads(book_id: int) -> list[ReadEntry]:
    rows = db.query(
        """
        SELECT r.*, e.edition_format, e.reading_format, e.publisher, e.release_date
        FROM reads r
        LEFT JOIN editions e USING (hardcover_edition_id)
        WHERE r.book_id = ?
        ORDER BY r.read_number
        """,
        [book_id],
    )
    return [
        ReadEntry(
            read_number=row["read_number"],
            status=row["status"],
            started=row["started"],
            finished=row["finished"],
            days=(row["finished"] - row["started"]).days + 1 if row["started"] and row["finished"] else None,
            edition=_edition_label(row),
            hardcover_edition_id=row["hardcover_edition_id"],
            recorded_by=list(row["sources"]),
            edition_named_by=list(row["edition_named_by"]),
        )
        for row in rows
    ]


def _editions(book_id: int) -> list[EditionEntry]:
    rows = db.query(
        "SELECT * FROM editions WHERE book_id = ? ORDER BY times_read DESC, hardcover_edition_id", [book_id]
    )
    return [
        EditionEntry(
            hardcover_edition_id=row["hardcover_edition_id"],
            edition=_edition_label(row) or "Unknown format",
            isbn13=row["isbn13"],
            pages=row["pages"],
            times_read=row["times_read"],
            owned=row["owned"],
        )
        for row in rows
    ]


def _impressions(book_id: int) -> list[str]:
    rows = db.query("SELECT * FROM my_impressions WHERE book_id = ?", [book_id])
    if not rows:
        return []
    mine = rows[0]
    said = []
    if mine["moods"]:
        said.append("moods: " + ", ".join(mine["moods"]))
    for column, label in (
        ("pace", "pace"),
        ("plot_or_character_driven", "plot or character driven"),
        ("strong_character_development", "strong character development"),
        ("loveable_characters", "loveable characters"),
        ("diverse_characters", "diverse characters"),
        ("flawed_characters", "flawed characters"),
    ):
        if mine[column]:
            said.append(f"{label}: {mine[column]}")
    if mine["content_warnings"]:
        said.append("content warnings: " + ", ".join(mine["content_warnings"]))
    return said


def _with_source(value: str | None, source: str | None, usual: str) -> str | None:
    """A value, noting where it came from when that is not the usual place."""
    if value is None or source in (None, "hardcover", usual):
        return value
    return f"{value}  [from {source.replace('_', ' ')}]"
