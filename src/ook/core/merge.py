"""Merging the three sites into one library: books, reads and editions.

Staged rows are grouped into books by `book_identity`, and each book's rows
are reconciled by rules agreed with the library's owner:

* **Status**: the furthest along wins -- read, then dnf, then reading,
  paused, want -- except that a dnf on StoryGraph or Hardcover beats a
  Goodreads read, because Goodreads has no dnf and marks abandoned books
  read. A book with a dated read is never left as merely wanted.
* **Rating**: the first site in ``OOK_RATING_PRIORITY`` that has one. Every
  site's rating is kept beside it.
* **Reads**: every read any site dated. Reads on different sites finishing
  within :data:`SAME_READ_DAYS` of each other are one read -- sites
  normally agree, and Goodreads' export runs a day early -- and further
  apart they are re-reads. A read a site counts but cannot date, such as
  Goodreads' "read twice" with one date, becomes a read with no dates.
* **A read's edition**: one that two of its sites agree on; otherwise the
  first site in ``OOK_SOURCE_PRIORITY`` that names one. To-read books have
  no edition: the edition a site attaches when a book is shelved says
  nothing about what will be read.

Nothing here touches the network, and the tables are rebuilt whole every
time, so the rules can change and a re-run applies them everywhere.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from ook import config
from ook.core import db
from ook.core.results import Result

#: Reads on different sites whose finish dates are at most this many days
#: apart are the same read.
SAME_READ_DAYS = 7

#: How far along each status is. A dnf is further along than reading --
#: the book is done with -- but not as far as finishing it.
STATUS_RANK = {"want": 0, "paused": 1, "reading": 2, "dnf": 3, "read": 4}

#: Sites in the order they are listed in `books.sources`.
SITE_ORDER = ("goodreads", "storygraph", "hardcover")


# ------------------------------------------------------------------ rules

def merged_status(statuses: dict[str, str], has_dated_read: bool = False) -> str:
    """One status from each site's.

    Args:
        statuses: Each site's status for the book; sites without it absent.
        has_dated_read: Whether any site dated a finished read. A finish date
            means the book was finished, whatever a site's shelf says.
    """
    if not statuses:
        return "read" if has_dated_read else "want"
    others = {site: status for site, status in statuses.items() if site != "goodreads"}
    if "dnf" in others.values() and "read" not in others.values():
        return "dnf"
    best = max(statuses.values(), key=lambda status: STATUS_RANK.get(status, 0))
    if has_dated_read and STATUS_RANK[best] < STATUS_RANK["reading"]:
        return "read"
    return best


def chosen_rating(
    ratings: dict[str, float | None], priority: tuple[str, ...]
) -> tuple[float | None, str | None]:
    """The rating from the first site in `priority` that has one."""
    for site in priority:
        if ratings.get(site) is not None:
            return ratings[site], site
    return None, None


def chosen_edition(
    named: list[tuple[str, int | None]], priority: tuple[str, ...]
) -> tuple[int | None, list[str]]:
    """The edition of a read, from the editions its sites name.

    Args:
        named: (site, edition id) for each site row behind the read. A site
            with two rows naming two editions counts once for each.
        priority: Sites in order of trust, for when no two agree.

    Returns:
        The edition, or None if no site names one; and the sites naming it.
    """
    by_edition: dict[int, set[str]] = {}
    for site, edition in named:
        if edition is not None:
            by_edition.setdefault(edition, set()).add(site)
    if not by_edition:
        return None, []

    agreed = [edition for edition, sites in by_edition.items() if len(sites) >= 2]
    if len(agreed) == 1:
        edition = agreed[0]
        return edition, _ordered(by_edition[edition])

    # No agreement (or, with duplicate rows, more than one): trust the sites
    # in order, among the editions still in contention.
    candidates = agreed or list(by_edition)
    for site in priority:
        for edition in sorted(candidates):
            if site in by_edition[edition]:
                return edition, _ordered(by_edition[edition])
    edition = min(candidates)
    return edition, _ordered(by_edition[edition])


def _ordered(sites) -> list[str]:
    return [site for site in SITE_ORDER if site in set(sites)]


def _sources(current: list[str], more: list[str]) -> list[str]:
    """Sites in their usual order, with "correction" last when it is one."""
    combined = set(current) | set(more)
    return _ordered(combined) + (["correction"] if "correction" in combined else [])


@dataclass
class ReadEvent:
    """One read as one site recorded it."""

    site: str
    finished: date | None
    started: date | None = None
    status: str = "read"
    edition: int | None = None


@dataclass
class MergedRead:
    """One read, reconciled across the sites that recorded it."""

    status: str
    started: date | None
    finished: date | None
    sources: list[str]
    edition: int | None
    edition_named_by: list[str] = field(default_factory=list)


def group_reads(
    dated: list[ReadEvent],
    undated: dict[str, list[ReadEvent]],
    in_progress: list[ReadEvent],
    book_status: str,
    priority: tuple[str, ...],
) -> list[MergedRead]:
    """Reconcile every site's reads of one book into one list of reads.

    Args:
        dated: Reads a site gave a finish date.
        undated: Per site, reads it counts but gave no date.
        in_progress: Current reads (reading or paused) the sites record.
        book_status: The merged status; a read in progress is kept only when
            the book is still being read.
        priority: Sites in order of trust, for editions.

    Returns:
        Dated reads in order, then undated ones, then the one in progress.
    """
    clusters: list[list[ReadEvent]] = []
    for event in sorted(dated, key=lambda e: (e.finished, SITE_ORDER.index(e.site))):
        for cluster in clusters:
            anchor = cluster[0].finished
            if abs((event.finished - anchor).days) <= SAME_READ_DAYS and event.site not in {
                e.site for e in cluster
            }:
                cluster.append(event)
                break
        else:
            clusters.append([event])

    reads = [_merge_cluster(cluster, priority) for cluster in clusters]

    # A read some site counts but cannot date. The book has been read as many
    # times as the site counting most says; dated reads cover some of them.
    totals = {site: len(events) + sum(1 for e in dated if e.site == site) for site, events in undated.items()}
    missing = max(totals.values(), default=0) - len(reads)
    if missing > 0:
        counting = [site for site, events in undated.items() if events]
        named = [(e.site, e.edition) for events in undated.values() for e in events]
        edition, named_by = chosen_edition(named, priority)
        for _ in range(missing):
            reads.append(MergedRead("read", None, None, _ordered(counting), edition, named_by))

    if book_status in ("reading", "paused") and in_progress:
        starts = [e.started for e in in_progress if e.started]
        edition, named_by = chosen_edition([(e.site, e.edition) for e in in_progress], priority)
        reads.append(
            MergedRead(
                book_status,
                _agreed_date(starts, prefer="earliest"),
                None,
                _ordered({e.site for e in in_progress}),
                edition,
                named_by,
            )
        )
    return reads


def _merge_cluster(cluster: list[ReadEvent], priority: tuple[str, ...]) -> MergedRead:
    edition, named_by = chosen_edition([(e.site, e.edition) for e in cluster], priority)
    return MergedRead(
        status="dnf" if any(e.status == "dnf" for e in cluster) else "read",
        started=_agreed_date([e.started for e in cluster if e.started], prefer="earliest"),
        # Goodreads' export runs a day early, so on a tie the later date is
        # the true one.
        finished=_agreed_date([e.finished for e in cluster], prefer="latest"),
        sources=_ordered({e.site for e in cluster}),
        edition=edition,
        edition_named_by=named_by,
    )


def _agreed_date(dates: list[date], *, prefer: str) -> date | None:
    """The date most sites give; on a tie, the earliest or latest of those."""
    if not dates:
        return None
    counts = Counter(dates)
    top = max(counts.values())
    tied = [d for d, n in counts.items() if n == top]
    return max(tied) if prefer == "latest" else min(tied)


# ------------------------------------------------------------------ reading the sites

@dataclass
class _SiteRow:
    source: str
    status: str | None
    rating: float | None
    review: str | None
    date_added: date | None
    owned: bool
    title: str
    authors: list[str]
    series: str | None
    series_position: float | None
    edition: int | None
    dated: list[ReadEvent]
    undated: int
    in_progress: ReadEvent | None


def _site_rows() -> dict[int, list[_SiteRow]]:
    """Every staged row, grouped by book, with its reads worked out."""
    rows = db.query(
        """
        SELECT i.source, i.hardcover_book_id, i.hardcover_edition_id, i.lookup_key,
               b.title, b.authors, b.series, b.series_position, b.status, b.my_rating,
               b.review, b.date_added, b.date_started, b.date_finished, b.owned,
               g.read_count AS goodreads_read_count,
               s.reads AS storygraph_reads, s.read_count AS storygraph_read_count,
               (SELECT list({'started': r.started, 'finished': r.finished,
                             'edition': r.hardcover_edition_id}
                            ORDER BY coalesce(r.finished, r.started), r.read_id)
                FROM staging_hardcover_reads r
                WHERE i.source = 'hardcover' AND r.hardcover_book_id = i.hardcover_book_id
               ) AS hardcover_reads
        FROM book_identity i
        JOIN staged_books b USING (source, row_number)
        LEFT JOIN staging_goodreads g ON i.source = 'goodreads' AND g.row_number = i.row_number
        LEFT JOIN staging_storygraph s ON i.source = 'storygraph' AND s.row_number = i.row_number
        ORDER BY i.source, i.row_number
        """
    )
    books: dict[int, list[_SiteRow]] = {}
    for row in rows:
        book_id = row["hardcover_book_id"] or _local_id(row["lookup_key"])
        books.setdefault(book_id, []).append(_site_row(row))
    return books


def _local_id(lookup_key: str) -> int:
    """A stable negative id for a book Hardcover does not have."""
    total = 0
    for char in lookup_key:
        total = (total * 131 + ord(char)) % 1_000_000_000_007
    return -(total or 1)


def _site_row(row: dict[str, Any]) -> _SiteRow:
    source, status = row["source"], row["status"]
    finished_like = status in ("read", "dnf")
    dated: list[ReadEvent] = []
    undated = 0
    in_progress = None

    if source == "storygraph":
        for read in row["storygraph_reads"] or []:
            if read["finished"]:
                dated.append(ReadEvent(source, read["finished"], read["started"]))
            elif read["started"] and status in ("reading", "paused"):
                in_progress = ReadEvent(source, None, read["started"], status)
        claimed = max(row["storygraph_read_count"] or 0, len(dated), 1 if finished_like else 0)
        undated = claimed - len(dated)
    elif source == "goodreads":
        if row["date_finished"]:
            dated.append(ReadEvent(source, row["date_finished"]))
        claimed = max(row["goodreads_read_count"] or 0, len(dated), 1 if finished_like else 0)
        # Goodreads counts a book being read now as read once already.
        if status == "reading" and not dated:
            claimed = 0
        undated = claimed - len(dated)
    elif row["hardcover_reads"]:
        # Synced from Hardcover's API: every read, each with its own edition.
        api_reads = row["hardcover_reads"]
        for number, read in enumerate(api_reads, start=1):
            if read["finished"]:
                dated.append(ReadEvent(source, read["finished"], read["started"], edition=read["edition"]))
            elif number == len(api_reads) and status in ("reading", "paused"):
                in_progress = ReadEvent(source, None, read["started"], status, edition=read["edition"])
            elif finished_like:
                undated += 1
        if finished_like and not dated and not undated:
            undated = 1
    else:
        if row["date_finished"]:
            dated.append(ReadEvent(source, row["date_finished"], row["date_started"]))
        elif finished_like:
            undated = 1

    if status in ("reading", "paused") and in_progress is None:
        in_progress = ReadEvent(source, None, row["date_started"], status)

    # The row's status describes its latest read: a dnf ends the last one.
    if dated and status == "dnf":
        dated[-1].status = "dnf"
    # A read names its own edition when the site says which; otherwise it is
    # the edition the row is shelved as.
    for event in dated:
        if event.edition is None:
            event.edition = row["hardcover_edition_id"]
    if in_progress is not None and in_progress.edition is None:
        in_progress.edition = row["hardcover_edition_id"]

    return _SiteRow(
        source=source,
        status=status,
        rating=row["my_rating"],
        review=row["review"],
        date_added=row["date_added"],
        owned=bool(row["owned"]),
        title=row["title"],
        authors=list(row["authors"] or []),
        series=row["series"],
        series_position=row["series_position"],
        edition=row["hardcover_edition_id"],
        dated=dated,
        undated=undated,
        in_progress=in_progress,
    )


# ------------------------------------------------------------------ building

@dataclass(frozen=True, slots=True)
class Merged:
    """What a merge produced."""

    books: int
    reads: int
    editions: int


def merge_all() -> Merged:
    """Rebuild books, reads, editions, contributors and series from staging."""
    source_priority = config.source_priority()
    rating_priority = config.rating_priority()
    metadata = {row["hardcover_book_id"]: row for row in db.query("SELECT * FROM hardcover_books WHERE found")}
    editions_meta = {
        row["hardcover_edition_id"]: row
        for row in db.query("SELECT * FROM hardcover_editions WHERE found")
    }
    fallbacks = {row["hardcover_book_id"]: row for row in db.query("SELECT * FROM metadata_fallbacks")}
    corrections: dict[int, list[dict[str, Any]]] = {}
    for row in db.query("SELECT * FROM corrections ORDER BY created_at"):
        corrections.setdefault(row["book_id"], []).append(row)
    openlibrary_works = {
        row["hardcover_book_id"] or _local_id(row["lookup_key"]): row["openlibrary_work_id"]
        for row in db.query(
            "SELECT hardcover_book_id, lookup_key, openlibrary_work_id FROM book_identity "
            "WHERE openlibrary_work_id IS NOT NULL"
        )
    }

    books, reads, editions, contributors, series = [], [], {}, [], []
    for book_id, rows in _site_rows().items():
        statuses: dict[str, str] = {}
        for row in rows:
            if row.status and STATUS_RANK.get(row.status, -1) > STATUS_RANK.get(statuses.get(row.source), -1):
                statuses[row.source] = row.status
        dated = [event for row in rows for event in row.dated]
        status = merged_status(statuses, has_dated_read=bool(dated))
        fixes = corrections.get(book_id, [])
        # Status first: whether a read is still in progress depends on it.
        for fix in fixes:
            if fix["field"] == "status":
                status = fix["value"]

        undated: dict[str, list[ReadEvent]] = {}
        for row in rows:
            if row.undated:
                undated.setdefault(row.source, []).extend(
                    ReadEvent(row.source, None, edition=row.edition) for _ in range(row.undated)
                )
        in_progress = [row.in_progress for row in rows if row.in_progress is not None]
        merged_reads = group_reads(dated, undated, in_progress, status, source_priority)

        _correct_editions(merged_reads, fixes)
        for fix in fixes:
            # A corrected read or dnf says how the last read ended, too.
            if fix["field"] == "status" and fix["value"] in ("read", "dnf"):
                last = next((r for r in reversed(merged_reads) if r.status in ("read", "dnf")), None)
                if last is not None:
                    last.status = fix["value"]

        ratings = {site: _first(r.rating for r in rows if r.source == site) for site in SITE_ORDER}
        rating, rating_source = chosen_rating(ratings, rating_priority)
        for fix in fixes:
            if fix["field"] == "rating":
                rating = float(fix["value"]) if fix["value"] is not None else None
                rating_source = "correction"
        review_site = next(
            (site for site in rating_priority if any(r.review for r in rows if r.source == site)), None
        )

        hardcover_id = book_id if book_id > 0 else None
        own = metadata.get(hardcover_id) if hardcover_id else None
        fallback = fallbacks.get(hardcover_id) if hardcover_id else None
        donor = metadata.get(fallback["donor_book_id"]) if fallback and fallback["donor_book_id"] else None

        finished = [read.finished for read in merged_reads if read.finished and read.status in ("read", "dnf")]
        latest_edition = next(
            (read.edition for read in reversed(merged_reads) if read.edition is not None), None
        )
        book = {
            "book_id": book_id,
            "hardcover_book_id": hardcover_id,
            "openlibrary_work_id": openlibrary_works.get(book_id)
            or (fallback["openlibrary_work_id"] if fallback else None),
            "status": status,
            "my_rating": rating,
            "my_rating_source": rating_source,
            "goodreads_rating": ratings["goodreads"],
            "storygraph_rating": ratings["storygraph"],
            "hardcover_rating": ratings["hardcover"],
            "goodreads_status": statuses.get("goodreads"),
            "storygraph_status": statuses.get("storygraph"),
            "hardcover_status": statuses.get("hardcover"),
            "read_count": sum(1 for read in merged_reads if read.status in ("read", "dnf")),
            "first_finished": min(finished, default=None),
            "last_finished": max(finished, default=None),
            "date_added": min((r.date_added for r in rows if r.date_added), default=None),
            "owned": any(r.owned for r in rows),
            "sources": _ordered({r.source for r in rows}),
            "my_review": _first(r.review for r in rows if r.source == review_site) if review_site else None,
            **_book_metadata(own, donor, fallback, editions_meta.get(latest_edition), rows, source_priority),
        }
        books.append(book)

        for number, read in enumerate(merged_reads, start=1):
            reads.append(
                {
                    "book_id": book_id,
                    "read_number": number,
                    "status": read.status,
                    "started": read.started,
                    "finished": read.finished,
                    "hardcover_edition_id": read.edition,
                    "sources": read.sources,
                    "edition_named_by": read.edition_named_by,
                }
            )
            if read.edition is not None and read.status != "want":
                entry = editions.setdefault(read.edition, _edition(read.edition, book_id, editions_meta))
                entry["times_read"] += 1 if read.status in ("read", "dnf") else 0
                entry["sources"] = _sources(entry["sources"], read.edition_named_by)
        for row in rows:
            if row.owned and row.edition is not None:
                entry = editions.setdefault(row.edition, _edition(row.edition, book_id, editions_meta))
                entry["owned"] = True
                entry["sources"] = _sources(entry["sources"], [row.source])

        contributors.extend(_contributors(book_id, own, donor, rows, source_priority))
        series.extend(_series(book_id, own, donor, rows, source_priority))

    shelves, impressions = _shelves_and_impressions()

    conn = db.get_connection()
    conn.execute("BEGIN TRANSACTION")
    try:
        for table in ("books", "reads", "editions", "book_contributors", "book_series",
                      "book_shelves", "my_impressions"):
            conn.execute(f"DELETE FROM {table}")
        db.insert_rows("books", books)
        db.insert_rows("reads", reads)
        db.insert_rows("editions", list(editions.values()))
        db.insert_rows("book_contributors", contributors)
        db.insert_rows("book_series", series)
        db.insert_rows("book_shelves", shelves)
        db.insert_rows("my_impressions", impressions)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return Merged(books=len(books), reads=len(reads), editions=len(editions))


# ------------------------------------------------------------------ shelves and impressions

#: Goodreads' built-in shelves. They are statuses, already in books.status.
STATUS_SHELVES = frozenset({"read", "toread", "currentlyreading"})

#: The StoryGraph review questions kept in my_impressions, by column.
_QUESTIONS = (
    "pace", "plot_or_character_driven", "strong_character_development",
    "loveable_characters", "diverse_characters", "flawed_characters",
)


def _shelf_key(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _shelf_name(forms: list[tuple[str, str]]) -> str:
    """The name to show for a shelf the sites spell differently.

    Hardcover's list name if any book has one -- it is the one written as a
    title, "Murder Mysteries" -- otherwise the first site's tag with its
    hyphens as spaces.
    """
    for source, name in forms:
        if source == "hardcover":
            return name
    return forms[0][1].replace("-", " ").replace("_", " ")


def _shelves_and_impressions() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Every site's shelves, and the reader's own impressions, per book."""
    rows = db.query(
        """
        SELECT i.source, i.hardcover_book_id, i.lookup_key,
               g.shelves AS goodreads_shelves,
               s.tags AS storygraph_tags, s.moods AS storygraph_moods,
               s.content_warnings AS storygraph_warnings,
               s.pace, s.plot_or_character_driven, s.strong_character_development,
               s.loveable_characters, s.diverse_characters, s.flawed_characters,
               h.lists AS hardcover_lists, h.moods AS hardcover_moods,
               h.content_warnings AS hardcover_warnings
        FROM book_identity i
        LEFT JOIN staging_goodreads g ON i.source = 'goodreads' AND g.row_number = i.row_number
        LEFT JOIN staging_storygraph s ON i.source = 'storygraph' AND s.row_number = i.row_number
        LEFT JOIN staging_hardcover h ON i.source = 'hardcover' AND h.row_number = i.row_number
        ORDER BY list_position(['goodreads', 'storygraph', 'hardcover'], i.source), i.row_number
        """
    )
    shelves: dict[tuple[int, str], dict[str, Any]] = {}
    impressions: dict[int, dict[str, Any]] = {}
    for row in rows:
        book_id = row["hardcover_book_id"] or _local_id(row["lookup_key"])
        source = row["source"]
        names = (row["goodreads_shelves"] or []) + (row["storygraph_tags"] or []) + (row["hardcover_lists"] or [])
        for name in names:
            key = _shelf_key(name)
            if not key or (source == "goodreads" and key in STATUS_SHELVES):
                continue
            entry = shelves.setdefault((book_id, key), {"book_id": book_id, "shelf_key": key, "forms": [], "sources": set()})
            entry["forms"].append((source, name.strip()))
            entry["sources"].add(source)

        moods = [m.lower() for m in (row["storygraph_moods"] or []) + (row["hardcover_moods"] or [])]
        warnings = (row["storygraph_warnings"] or []) + (row["hardcover_warnings"] or [])
        answers = {q: row[q] for q in _QUESTIONS if row[q]}
        if not (moods or warnings or answers):
            continue
        mine = impressions.setdefault(
            book_id,
            {"book_id": book_id, "moods": [], "content_warnings": [], "sources": set(), **{q: None for q in _QUESTIONS}},
        )
        mine["moods"] += [m for m in moods if m not in mine["moods"]]
        mine["content_warnings"] += [w for w in warnings if w not in mine["content_warnings"]]
        for question, answer in answers.items():
            mine[question] = mine[question] or answer
        mine["sources"].add(source)

    # One name per shelf across the whole library, not per book: a shelf
    # Hardcover names on any book is named that way on every book.
    forms_by_key: dict[str, list[tuple[str, str]]] = {}
    for entry in shelves.values():
        forms_by_key.setdefault(entry["shelf_key"], []).extend(entry["forms"])
    names = {key: _shelf_name(forms) for key, forms in forms_by_key.items()}
    shelf_rows = [
        {"book_id": e["book_id"], "shelf": names[e["shelf_key"]], "shelf_key": e["shelf_key"],
         "sources": _ordered(e["sources"])}
        for e in shelves.values()
    ]
    for mine in impressions.values():
        mine["sources"] = _ordered(mine["sources"])
    return shelf_rows, list(impressions.values())


def _correct_editions(reads: list[MergedRead], fixes: list[dict[str, Any]]) -> None:
    """Apply edition corrections: one for a single read beats one for all."""
    everywhere = [fix for fix in fixes if fix["field"] == "edition" and fix["read_finished"] is None]
    specific = {fix["read_finished"]: fix for fix in fixes if fix["field"] == "edition" and fix["read_finished"]}
    for read in reads:
        fix = specific.get(read.finished) or (everywhere[-1] if everywhere else None)
        if fix is not None:
            read.edition = int(fix["value"])
            read.edition_named_by = ["correction"]


def _first(values):
    return next((value for value in values if value is not None), None)


def _preferred_rows(rows: list[_SiteRow], priority: tuple[str, ...]) -> list[_SiteRow]:
    """Site rows, Hardcover's first (its titles are the cleanest), then by priority."""
    order = ("hardcover", *[site for site in priority if site != "hardcover"])
    return sorted(rows, key=lambda row: order.index(row.source))


def _book_metadata(own, donor, fallback, edition, rows, priority) -> dict[str, Any]:
    """Title, description, cover and the rest: own record first, then the
    fuller duplicate, then Open Library, then what the sites say."""
    preferred = _preferred_rows(rows, priority)

    def pick(name, *, require=lambda value: value is not None):
        for record in (own, donor):
            if record is not None and require(record.get(name)):
                return record[name]
        return None

    def nonempty(value):
        return bool(value)

    description, description_source = None, None
    for value, source in (
        (own and own.get("description"), "hardcover"),
        (donor and donor.get("description"), "hardcover_duplicate"),
        (fallback and fallback.get("openlibrary_description"), "open_library"),
    ):
        if value:
            description, description_source = value, source
            break

    cover, cover_source, color = None, None, None
    for value, source, value_color in (
        (own and own.get("cover_url"), "hardcover", own and own.get("cover_color")),
        (edition and edition.get("cover_url"), "edition", None),
        (donor and donor.get("cover_url"), "hardcover_duplicate", donor and donor.get("cover_color")),
        (fallback and fallback.get("openlibrary_cover_url"), "open_library", None),
    ):
        if value:
            cover, cover_source, color = value, source, value_color
            break

    authors = [c["name"] for c in (pick("contributors", require=nonempty) or []) if c["role"] == "Author"]
    if not authors:
        authors = next((row.authors for row in preferred if row.authors), [])
    hardcover_series = pick("series", require=nonempty) or []
    if hardcover_series:
        main_series, position = hardcover_series[0]["name"], hardcover_series[0]["position"]
    else:
        site = next((row for row in preferred if row.series), None)
        main_series, position = (site.series, site.series_position) if site else (None, None)

    if own is not None and (own.get("cover_url") or own.get("contributors") or own.get("description")):
        source = "hardcover"
    elif donor is not None:
        source = "hardcover_duplicate"
    elif own is not None:
        source = "hardcover"
    else:
        source = "sites"
    slug = (own or {}).get("slug")
    rated = own if own is not None and own.get("ratings_count") else donor

    return {
        "title": pick("title", require=nonempty) or preferred[0].title,
        "subtitle": pick("subtitle"),
        "authors": authors,
        "description": description,
        "description_source": description_source,
        "release_date": pick("release_date"),
        "release_year": pick("release_year"),
        "pages": pick("pages"),
        "community_rating": rated.get("rating") if rated else None,
        "community_ratings": rated.get("ratings_count") if rated else None,
        "readers": max((r.get("users_count") or 0 for r in (own, donor) if r), default=None),
        "genres": pick("genres", require=nonempty) or [],
        "moods": pick("moods", require=nonempty) or [],
        "content_warnings": pick("content_warnings", require=nonempty) or [],
        "tags": pick("tags", require=nonempty) or [],
        "series": main_series,
        "series_position": position,
        "cover_url": cover,
        "cover_color": color,
        "cover_source": cover_source,
        "hardcover_url": f"https://hardcover.app/books/{slug}" if slug else None,
        "metadata_source": source,
    }


def _edition(edition_id: int, book_id: int, meta: dict[int, dict]) -> dict[str, Any]:
    known = meta.get(edition_id) or {}
    return {
        "hardcover_edition_id": edition_id,
        "book_id": book_id,
        **{
            name: known.get(name)
            for name in (
                "title", "isbn13", "isbn10", "asin", "edition_format", "reading_format", "pages",
                "audio_seconds", "release_date", "publisher", "language", "country", "cover_url",
            )
        },
        "times_read": 0,
        "owned": False,
        "sources": [],
    }


def _contributors(book_id, own, donor, rows, priority) -> list[dict[str, Any]]:
    credited = next(
        (record["contributors"] for record in (own, donor) if record and record.get("contributors")), None
    )
    if credited:
        return [
            {"book_id": book_id, "position": number, "name": c["name"], "role": c["role"],
             "hardcover_author_id": c["author_id"]}
            for number, c in enumerate(credited, start=1)
        ]
    authors = next((row.authors for row in _preferred_rows(rows, priority) if row.authors), [])
    return [
        {"book_id": book_id, "position": number, "name": name, "role": "Author", "hardcover_author_id": None}
        for number, name in enumerate(authors, start=1)
    ]


def _series(book_id, own, donor, rows, priority) -> list[dict[str, Any]]:
    entries = next((record["series"] for record in (own, donor) if record and record.get("series")), None)
    if entries:
        return [
            {"book_id": book_id, "series": entry["name"], "position": entry["position"],
             "hardcover_series_id": entry["series_id"]}
            for entry in entries
        ]
    site = next((row for row in _preferred_rows(rows, priority) if row.series), None)
    if site is None:
        return []
    return [{"book_id": book_id, "series": site.series, "position": site.series_position,
             "hardcover_series_id": None}]


# ------------------------------------------------------------------ summary
#
# Here rather than in a plugin module: merge, enrich and overview all return
# it, and plugin modules are reloaded by discovery, which would leave each
# holding a different class of the same name.

class StatusCount(Result):
    """How many books have one status."""

    status: str
    """read, reading, paused, want or dnf."""
    books: int
    """Books with that status."""


class MergeResult(Result):
    """What the merged library holds."""

    books: int
    """Books: one per work, across sites and editions."""
    reads: int
    """Reads, re-reads counted separately."""
    editions: int
    """Editions you read or own."""
    by_status: list[StatusCount]
    """Books by merged status."""
    books_without_metadata: int
    """Books not yet enriched from Hardcover. Run enrich."""
    books_without_cover: int
    """Books with no cover image from any source."""
    books_without_description: int
    """Books with no description from any source."""


def library_summary() -> MergeResult:
    """Counts describing the merged library, for merge, enrich and overview."""
    counts = db.query(
        """
        SELECT (SELECT count(*) FROM books) AS books,
               (SELECT count(*) FROM reads) AS reads,
               (SELECT count(*) FROM editions) AS editions,
               (SELECT count(*) FROM books WHERE metadata_source = 'sites') AS books_without_metadata,
               (SELECT count(*) FROM books WHERE cover_url IS NULL) AS books_without_cover,
               (SELECT count(*) FROM books WHERE description IS NULL) AS books_without_description
        """
    )[0]
    by_status = [
        StatusCount(**row)
        for row in db.query(
            "SELECT status, count(*) AS books FROM books GROUP BY status ORDER BY books DESC, status"
        )
    ]
    return MergeResult(by_status=by_status, **counts)
