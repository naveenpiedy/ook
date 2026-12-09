"""Where the sites disagree, and fixing what they got wrong.

Three sites tracking one reading life drift apart: a book read on one and
still to-read on another, a rating changed in one place, an edition picked
carelessly when a book was shelved. `disagreements` finds those, to be
fixed on the sites; `correct` fixes one in ook itself, when fixing the
sites is not worth it or cannot be done, and the merge applies it on top of
its rules from then on.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from ook.core import db, merge
from ook.core.errors import NoResultError, OokError
from ook.core.hardcover import HardcoverClient, MissingTokenError
from ook.core.merge import STATUS_RANK, _local_id
from ook.core.plugins.books import _by_id, _edition_label, _find
from ook.core.registry import plugin
from ook.core.results import Result

Kind = Literal["status", "rating", "edition", "date", "missing"]
KINDS: tuple[str, ...] = ("status", "rating", "edition", "date", "missing")

SITES = ("goodreads", "storygraph", "hardcover")

#: Goodreads' export runs a day early, so a one-day difference is not news.
DATE_SLACK_DAYS = 1


class InvalidCorrectionError(OokError):
    """A correction that cannot be made as asked."""


# ------------------------------------------------------------------ disagreements

class Disagreement(Result):
    """One way the sites disagree about one book."""

    book_id: int
    """The book. Pass it to book for the full card."""
    title: str
    """The book's title."""
    kind: str
    """status, rating, edition, date or missing."""
    sites: str
    """What each site says."""
    merged: str
    """What the library uses, and why."""
    corrected: bool
    """True if you have corrected this in ook already."""


class KindCount(Result):
    """How many books disagree one way."""

    kind: str
    """status, rating, edition, date or missing."""
    books: int
    """Books disagreeing that way."""


class Disagreements(Result):
    """Where the sites disagree."""

    counts: list[KindCount]
    """Books per kind of disagreement, for the kinds asked about."""
    items: list[Disagreement]
    """The disagreements, a book at a time, kind by kind."""
    truncated: bool
    """True if there were more than the limit."""


@plugin(category="explore")
def disagreements(
    kind: Kind | None = None,
    rating_tolerance: float = 0.5,
    limit: int = 200,
) -> Disagreements:
    """Find where Goodreads, StoryGraph and Hardcover disagree about your books.

    Lists books whose sites give different statuses, ratings, editions read
    or finish dates, each with what every site says and what the library
    uses instead -- so each one can be fixed on the sites, or in ook with
    correct. Books on some sites but not others are listed only when asked
    for with kind "missing", since to-read lists differ so much.

    Args:
        kind: Only this kind: status, rating, edition, date or missing.
            Leave out for all but missing.
        rating_tolerance: How far apart StoryGraph's and Hardcover's ratings
            must be, in stars, to count. Goodreads has only whole stars, so
            its rating counts as different only when a whole star or more
            from another site's: a 3 beside a 3.5 is rounding.
        limit: Most disagreements to list.

    Returns:
        Counts per kind, and the disagreements themselves.
    """
    if kind is not None and kind not in KINDS:
        raise InvalidCorrectionError(f"kind must be one of {', '.join(KINDS)}, not {kind!r}.")
    wanted = [kind] if kind else [k for k in KINDS if k != "missing"]

    books = {row["book_id"]: row for row in db.query("SELECT * FROM books")}
    latest_edition = {
        row["book_id"]: row
        for row in db.query(
            """
            SELECT r.book_id, r.hardcover_edition_id, r.edition_named_by,
                   e.edition_format, e.reading_format, e.publisher, e.release_date
            FROM reads r LEFT JOIN editions e USING (hardcover_edition_id)
            QUALIFY row_number() OVER (PARTITION BY r.book_id ORDER BY r.read_number DESC) = 1
            """
        )
    }
    corrected = {(row["book_id"], row["field"]) for row in db.query("SELECT book_id, field FROM corrections")}
    imported = {row["source"] for row in db.query("SELECT source FROM imports")}

    found: list[Disagreement] = []
    for book_id, rows in _site_rows().items():
        book = books.get(book_id)
        if book is None:
            continue

        def item(kind: str, sites: str, merged: str, field: str | None = None) -> Disagreement:
            return Disagreement(
                book_id=book_id, title=book["title"], kind=kind, sites=sites, merged=merged,
                corrected=(book_id, field or kind) in corrected,
            )

        shelved = [r for r in rows if r["status"]]
        if "status" in wanted:
            statuses = _per_site(shelved, "status", pick=lambda vs: max(vs, key=lambda v: STATUS_RANK[v]))
            if len(set(statuses.values())) > 1:
                found.append(item("status", _describe(statuses), f"{book['status']} ({_why_status(book, statuses, corrected)})"))
        if "rating" in wanted:
            ratings = _per_site(shelved, "my_rating", pick=max)
            if _ratings_disagree(ratings, rating_tolerance):
                source = book["my_rating_source"]
                found.append(item(
                    "rating", _describe({s: f"{v:g}" for s, v in ratings.items()}),
                    f"{book['my_rating']:g} from {source}" if book["my_rating"] is not None else "unrated",
                ))
        if "edition" in wanted:
            editions = _per_site(
                [r for r in shelved if r["status"] in ("read", "dnf", "reading", "paused") and r["edition_label"]],
                "edition_label", pick=lambda vs: " / ".join(sorted(set(vs))),
            )
            if len(set(editions.values())) > 1:
                read = latest_edition.get(book_id)
                chosen = _edition_label(read) if read else None
                why = "your correction" if read and read["edition_named_by"] == ["correction"] else (
                    "two or more sites agree" if read and len(read["edition_named_by"]) > 1
                    else "OOK_SOURCE_PRIORITY decided"
                )
                found.append(item("edition", _describe(editions), f"{chosen or 'none'} ({why})"))
        if "date" in wanted:
            finished = _per_site([r for r in shelved if r["date_finished"]], "date_finished", pick=max)
            if len(finished) > 1:
                spread = (max(finished.values()) - min(finished.values())).days
                if spread > DATE_SLACK_DAYS:
                    verdict = (
                        "counted as one read" if spread <= merge.SAME_READ_DAYS
                        else "counted as separate reads -- a re-read, or a wrong date"
                    )
                    found.append(item("date", _describe({s: d.isoformat() for s, d in finished.items()}),
                                      f"{spread} days apart: {verdict}"))
        if "missing" in wanted:
            present = {r["source"] for r in rows}
            absent = [s for s in SITES if s in imported and s not in present]
            if absent:
                statuses = _per_site(shelved, "status", pick=lambda vs: max(vs, key=lambda v: STATUS_RANK[v]))
                found.append(item("missing", _describe(statuses) or "only an extra edition",
                                  f"not on {', '.join(absent)}"))

    order = {k: n for n, k in enumerate(KINDS)}
    found.sort(key=lambda d: (order[d.kind], d.title.lower()))
    counts = [KindCount(kind=k, books=sum(1 for d in found if d.kind == k)) for k in wanted]
    return Disagreements(counts=counts, items=found[:limit], truncated=len(found) > limit)


#: Goodreads rounds to whole stars, so only this far off is a real difference.
GOODREADS_TOLERANCE = 1.0


def _ratings_disagree(ratings: dict[str, float], tolerance: float) -> bool:
    sites = list(ratings)
    for n, first in enumerate(sites):
        for second in sites[n + 1:]:
            allowed = GOODREADS_TOLERANCE if "goodreads" in (first, second) else tolerance
            if abs(ratings[first] - ratings[second]) >= allowed:
                return True
    return False


def _why_status(book: dict, statuses: dict[str, str], corrected: set) -> str:
    if (book["book_id"], "status") in corrected:
        return "your correction"
    others = {s: v for s, v in statuses.items() if s != "goodreads"}
    if book["status"] == "dnf" and statuses.get("goodreads") == "read" and "read" not in others.values():
        return "a dnf on StoryGraph or Hardcover beats a Goodreads read"
    return "the furthest along of the sites"


def _site_rows() -> dict[int, list[dict]]:
    rows = db.query(
        """
        SELECT i.source, i.hardcover_book_id, i.lookup_key, b.status, b.my_rating, b.date_finished,
               e.hardcover_edition_id, e.edition_format, e.reading_format, e.publisher, e.release_date
        FROM book_identity i
        JOIN staged_books b USING (source, row_number)
        LEFT JOIN hardcover_editions e ON e.hardcover_edition_id = i.hardcover_edition_id AND e.found
        """
    )
    grouped: dict[int, list[dict]] = {}
    for row in rows:
        row["edition_label"] = _edition_label(row)
        grouped.setdefault(row["hardcover_book_id"] or _local_id(row["lookup_key"]), []).append(row)
    return grouped


def _per_site(rows, field, *, pick) -> dict:
    values: dict[str, list] = {}
    for row in rows:
        if row[field] is not None:
            values.setdefault(row["source"], []).append(row[field])
    return {site: pick(vs) for site, vs in values.items()}


def _describe(values: dict) -> str:
    return "; ".join(f"{site}: {values[site]}" for site in SITES if site in values)


# ------------------------------------------------------------------ corrections

class Correction(Result):
    """A correction in force."""

    book_id: int
    """The book."""
    title: str
    """The book's title."""
    field: str
    """status, rating or edition."""
    value: str
    """The corrected value: a status, a rating, or the edition."""
    read_finished: date | None
    """For an edition: the read it applies to, by finish date; none for every read."""
    note: str | None
    """Why, if you said."""


class Corrections(Result):
    """Every correction in force."""

    corrections: list[Correction]
    """The corrections, by book."""


class CorrectResult(Result):
    """A book's corrections after a change."""

    book_id: int
    """The book."""
    title: str
    """Its title."""
    status: str
    """Its status now."""
    my_rating: float | None
    """Its rating now."""
    editions_read: list[str]
    """The edition of each read now, in order."""
    corrections: list[Correction]
    """The corrections in force for it."""


@plugin(category="library", access="write", mcp=True, idempotent=True)
def correct(
    which: str,
    edition: str | None = None,
    status: str | None = None,
    rating: float | None = None,
    unrated: bool = False,
    read_finished: date | None = None,
    clear: Literal["all", "edition", "status", "rating"] | None = None,
    note: str | None = None,
) -> CorrectResult:
    """Correct what the sites say about a book: its status, rating, or the edition read.

    For when the sites have it wrong and fixing it there is not worth it.
    The correction is kept in ook, applied by the merge on top of its rules,
    and survives re-imports and syncs; clear removes it again. Nothing is
    changed on the sites themselves.

    Args:
        which: The book's title or book_id, as for the book command.
        edition: The edition read: an ISBN, a Hardcover edition id, or a site
            name (goodreads, storygraph, hardcover) to use the edition that
            site has the book as.
        status: The status: read, reading, paused, want or dnf.
        rating: The rating, from 0.5 to 5.
        unrated: Make the book unrated, whatever the sites say.
        read_finished: With edition, correct only the read finished on this
            date. Leave out to correct every read of the book.
        clear: Remove corrections instead: all of the book's, or only its
            edition, status or rating correction.
        note: Why, kept with the correction.

    Returns:
        The book's status, rating and editions read now, and its corrections.

    Raises:
        NoResultError: If no book matches, or the edition is not one ook can
            find for this book.
        AmbiguousBookError: If the title matches several books.
        InvalidCorrectionError: If nothing is asked for, or a value is not one
            ook can use.
    """
    book_id = _by_id(which)
    if book_id is None:
        book_id = _find(which)
    title = db.query("SELECT title FROM books WHERE book_id = ?", [book_id])[0]["title"]
    conn = db.get_connection()

    if clear is not None:
        if clear not in ("all", "edition", "status", "rating"):
            raise InvalidCorrectionError(f"clear takes all, edition, status or rating, not {clear!r}.")
        if clear == "all":
            conn.execute("DELETE FROM corrections WHERE book_id = ?", [book_id])
        else:
            conn.execute("DELETE FROM corrections WHERE book_id = ? AND field = ?", [book_id, clear])
    else:
        changes = []
        if status is not None:
            if status not in STATUS_RANK:
                raise InvalidCorrectionError(f"status must be one of {', '.join(STATUS_RANK)}, not {status!r}.")
            changes.append(("status", None, status))
        if rating is not None and unrated:
            raise InvalidCorrectionError("Give a rating, or unrated -- not both.")
        if rating is not None:
            if not 0.5 <= rating <= 5:
                raise InvalidCorrectionError(f"A rating runs from 0.5 to 5 stars; {rating:g} is outside that.")
            changes.append(("rating", None, f"{rating:g}"))
        if unrated:
            changes.append(("rating", None, None))
        if edition is not None:
            changes.append(("edition", read_finished, str(_edition_for(book_id, edition))))
        elif read_finished is not None:
            raise InvalidCorrectionError("read_finished goes with edition: which read's edition to correct.")
        if not changes:
            raise InvalidCorrectionError(
                "Nothing to correct: give an edition, status, rating or unrated -- or clear."
            )
        for field, finished, value in changes:
            key = f"{book_id}|{field}|{finished.isoformat() if finished else 'all'}"
            conn.execute("DELETE FROM corrections WHERE correction_key = ?", [key])
            conn.execute(
                "INSERT INTO corrections (correction_key, book_id, field, read_finished, value, note) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [key, book_id, field, finished, value, note],
            )

    merge.merge_all()
    now = db.query("SELECT status, my_rating FROM books WHERE book_id = ?", [book_id])[0]
    reads = db.query(
        """
        SELECT r.read_number, r.finished, e.hardcover_edition_id, e.edition_format, e.reading_format,
               e.publisher, e.release_date
        FROM reads r LEFT JOIN editions e USING (hardcover_edition_id)
        WHERE r.book_id = ? ORDER BY r.read_number
        """,
        [book_id],
    )
    return CorrectResult(
        book_id=book_id,
        title=title,
        status=now["status"],
        my_rating=now["my_rating"],
        editions_read=[
            f"{r['finished'] or 'undated'}: {_edition_label(r) or 'unknown edition'}" for r in reads
        ],
        corrections=_corrections(book_id),
    )


@plugin(category="explore")
def corrections() -> Corrections:
    """List the corrections you have made in ook to what the sites say.

    Returns:
        Every correction in force, by book.
    """
    return Corrections(corrections=_corrections(None))


def _corrections(book_id: int | None) -> list[Correction]:
    rows = db.query(
        f"""
        SELECT c.*, b.title, e.edition_format, e.reading_format, e.publisher, e.release_date,
               e.hardcover_edition_id
        FROM corrections c
        LEFT JOIN books b USING (book_id)
        LEFT JOIN hardcover_editions e
               ON c.field = 'edition' AND e.hardcover_edition_id = TRY_CAST(c.value AS BIGINT) AND e.found
        {"WHERE c.book_id = ?" if book_id is not None else ""}
        ORDER BY b.title, c.field, c.read_finished
        """,
        [book_id] if book_id is not None else [],
    )
    return [
        Correction(
            book_id=row["book_id"],
            title=row["title"] or f"book {row['book_id']} (no longer in the library)",
            field=row["field"],
            value=(
                f"{_edition_label(row) or 'edition'} ({row['value']})" if row["field"] == "edition"
                else row["value"] if row["value"] is not None else "unrated"
            ),
            read_finished=row["read_finished"],
            note=row["note"],
        )
        for row in rows
    ]


def _edition_for(book_id: int, given: str) -> int:
    """The Hardcover edition id `given` names, checked to belong to this book."""
    text = given.strip().lower()
    if text in SITES:
        rows = [
            row for row in db.query(
                """
                SELECT i.hardcover_book_id, i.lookup_key, i.hardcover_edition_id
                FROM book_identity i JOIN staged_books b USING (source, row_number)
                WHERE i.source = ? AND b.status IS NOT NULL AND i.hardcover_edition_id IS NOT NULL
                """,
                [text],
            )
            if (row["hardcover_book_id"] or _local_id(row["lookup_key"])) == book_id
        ]
        if not rows:
            raise NoResultError(f"{given} names no edition of this book.")
        return rows[0]["hardcover_edition_id"]

    digits = text.replace("-", "").upper()
    known = db.query(
        """
        SELECT hardcover_edition_id, hardcover_book_id FROM hardcover_editions
        WHERE found AND (isbn13 = ? OR isbn10 = ? OR CAST(hardcover_edition_id AS VARCHAR) = ?)
        UNION
        SELECT hardcover_edition_id, hardcover_book_id FROM isbn_lookups
        WHERE isbn = ? AND hardcover_edition_id IS NOT NULL
        """,
        [digits, digits, digits, digits],
    )
    if not known:
        known = _ask_hardcover(digits)
    for row in known:
        if row["hardcover_book_id"] == book_id:
            _ensure_metadata(row["hardcover_edition_id"])
            return row["hardcover_edition_id"]
    if known:
        raise InvalidCorrectionError(
            f"{given} is an edition of a different book (Hardcover book {known[0]['hardcover_book_id']}), "
            f"not this one."
        )
    raise NoResultError(
        f"No edition {given} is known to ook or Hardcover. Give an ISBN, a Hardcover edition id, "
        f"or a site name: goodreads, storygraph, hardcover."
    )


def _client() -> HardcoverClient | None:
    try:
        return HardcoverClient()
    except MissingTokenError:
        return None


def _ask_hardcover(digits: str) -> list[dict]:
    """Look an ISBN or edition id up on Hardcover, if a token is set."""
    client = _client()
    if client is None or not digits.isdigit() and not digits.endswith("X"):
        return []
    if len(digits) in (10, 13):
        found = client.editions_by_isbn([digits] if len(digits) == 13 else [], [digits] if len(digits) == 10 else [])
        return [{"hardcover_edition_id": e.edition_id, "hardcover_book_id": e.book_id} for e in found]
    found = client.editions_by_id([int(digits)])
    return [{"hardcover_edition_id": e.edition_id, "hardcover_book_id": e.book_id} for e in found]


def _ensure_metadata(edition_id: int) -> None:
    """Fetch a corrected edition's metadata, if ook does not have it yet."""
    if db.query("SELECT 1 FROM hardcover_editions WHERE hardcover_edition_id = ?", [edition_id]):
        return
    client = _client()
    if client is None:
        return  # enrich fetches it later
    from ook.core.enrich import _fetch_editions

    _fetch_editions(client, [edition_id])
