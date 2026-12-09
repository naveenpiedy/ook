"""Keeping the library current from Hardcover's API.

Goodreads and StoryGraph have no API, so they stay exports. Hardcover has
one, and it knows more than its export: every read, re-reads included, each
with the edition read. Sync fetches the whole Hardcover library -- a few
requests even for a large one -- and puts it where an imported Hardcover
export would go, so everything downstream works unchanged:

1. Fetch the library, its reads and its lists, and replace the Hardcover
   staging rows with them. A whole fetch rather than changes since last
   time, so a book removed on Hardcover leaves the library too.
2. Match Goodreads and StoryGraph rows to the refreshed Hardcover library,
   and look up anything that is newly unplaced.
3. Fetch metadata for books and editions not seen before.
4. Merge.

It then reports what changed on Hardcover since the last import or sync.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

from ook.core import db, enrich, merge, resolve
from ook.core.hardcover import HardcoverClient
from ook.core.openlibrary import OpenLibraryClient

#: Hardcover's status ids. 6, "Ignored", marks a book the user told
#: Hardcover to stop suggesting: not part of the library, so not synced.
STATUSES = {
    1: ("want", "Want to Read"),
    2: ("reading", "Currently Reading"),
    3: ("read", "Read"),
    4: ("paused", "Paused"),
    5: ("dnf", "Did Not Finish"),
}

#: Hardcover's reading formats, and what its export calls each.
_MEDIA = {"Read": "Book", "Ebook": "Ebook", "Listened": "Audio"}

#: Most changes listed in a sync's report.
MAX_CHANGES = 50


class Library(Protocol):
    """What sync needs from Hardcover. Tests pass a fake."""

    requests_made: int

    def me(self) -> tuple[int, str]: ...

    def user_library(self, user_id: int) -> list[dict[str, Any]]: ...

    def user_lists(self, user_id: int) -> list[dict[str, Any]]: ...


@dataclass(frozen=True, slots=True)
class Change:
    """One thing that changed on Hardcover."""

    title: str
    change: str


@dataclass(frozen=True, slots=True)
class Synced:
    """What a sync did."""

    books: int
    reads: int
    added: int
    removed: int
    changed: int
    changes: list[Change]
    hardcover_requests: int


def sync_hardcover(client: Library) -> Synced:
    """Replace the Hardcover rows with the library as Hardcover has it now.

    Only fetches and stores; :func:`sync_all` runs the rest of the pipeline.
    """
    user_id, _ = client.me()
    library = client.user_library(user_id)
    lists = client.user_lists(user_id)

    on_lists: dict[int, list[str]] = {}
    for entry in lists:
        for item in entry.get("list_books") or []:
            if item.get("book_id") is not None:
                on_lists.setdefault(int(item["book_id"]), []).append(entry["name"])

    rows, reads = [], []
    for user_book in library:
        if user_book.get("status_id") not in STATUSES:
            continue
        rows.append(_staging_row(len(rows) + 1, user_book, on_lists.get(int(user_book["book_id"]), [])))
        reads.extend(_reads(user_book))

    before = _snapshot()
    payload = json.dumps([library, lists], sort_keys=True, default=str).encode("utf-8")
    conn = db.get_connection()
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("DELETE FROM staging_hardcover")
        conn.execute("DELETE FROM staging_hardcover_reads")
        db.insert_rows("staging_hardcover", rows)
        db.insert_rows("staging_hardcover_reads", reads)
        conn.execute(
            """
            INSERT INTO imports (source, file_name, file_sha256, rows, imported_at)
            VALUES ('hardcover', 'Hardcover API', ?, ?, now())
            ON CONFLICT (source) DO UPDATE SET
                file_name = excluded.file_name, file_sha256 = excluded.file_sha256,
                rows = excluded.rows, imported_at = excluded.imported_at
            """,
            [hashlib.sha256(payload).hexdigest(), len(rows)],
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise

    changes, added, removed, changed = _compare(before, _snapshot())
    return Synced(
        books=len(rows),
        reads=len(reads),
        added=added,
        removed=removed,
        changed=changed,
        changes=changes[:MAX_CHANGES],
        hardcover_requests=client.requests_made,
    )


def sync_all(
    client: HardcoverClient | None = None, openlibrary: OpenLibraryClient | None = None
) -> Synced:
    """Sync from Hardcover, then place, enrich and merge what changed."""
    client = client or HardcoverClient()
    synced = sync_hardcover(client)
    resolve.resolve_all(client, openlibrary)  # also rebuilds the library matches
    enrich.enrich_all(client, openlibrary)
    merge.merge_all()
    return synced


# ------------------------------------------------------------------ mapping

def _staging_row(number: int, user_book: dict[str, Any], lists: list[str]) -> dict[str, Any]:
    """One staging_hardcover row, as the export would have written it."""
    book = user_book.get("book") or {}
    edition = user_book.get("edition") or {}
    contributors = [
        {"name": c["author"]["name"].strip(), "role": (c.get("contribution") or "Author").strip()}
        for c in book.get("contributions") or []
        if (c.get("author") or {}).get("name")
    ]
    series = next(
        (s for s in book.get("book_series") or [] if (s.get("series") or {}).get("name")), None
    )
    status, status_name = STATUSES[user_book["status_id"]]
    reads = sorted(
        user_book.get("user_book_reads") or [],
        key=lambda r: (r.get("finished_at") or r.get("started_at") or "", r.get("id") or 0),
    )
    latest = reads[-1] if reads else {}
    return {
        "row_number": number,
        "hardcover_book_id": int(user_book["book_id"]),
        "hardcover_edition_id": user_book.get("edition_id"),
        "title": (book.get("title") or "").strip() or f"Hardcover book {user_book['book_id']}",
        "series": series["series"]["name"].strip() if series else None,
        "series_position": float(series["position"]) if series and series.get("position") is not None else None,
        "authors": [c["name"] for c in contributors if c["role"] == "Author"],
        "contributors": contributors,
        "isbn10": edition.get("isbn_10") or None,
        "isbn13": edition.get("isbn_13") or None,
        "asin": edition.get("asin") or None,
        "status": status,
        "hardcover_status": status_name,
        "media": _MEDIA.get((edition.get("reading_format") or {}).get("format")),
        "binding": edition.get("edition_format"),
        "language_code": (edition.get("language") or {}).get("code2"),
        "pages": edition.get("pages") or None,
        "duration_seconds": edition.get("audio_seconds") or None,
        "publish_date": _day(edition.get("release_date")),
        "publisher": (edition.get("publisher") or {}).get("name"),
        "genres": [],
        "moods": [],
        "tags": [],
        "content_warnings": [],
        "lists": sorted(set(lists)),
        "my_rating": user_book.get("rating") or None,
        "date_added": _day(user_book.get("date_added")),
        "date_started": _day(latest.get("started_at")) or _day(user_book.get("first_started_reading_date")),
        "date_finished": _day(latest.get("finished_at")) or _day(user_book.get("last_read_date")),
        "owned": bool(user_book.get("owned")),
        "compilation": False,
        "review": (user_book.get("review_raw") or "").strip() or None,
        "review_has_spoilers": bool(user_book.get("review_has_spoilers")),
        "sponsored_review": False,
        "review_date": _day(user_book.get("reviewed_at")),
        "private_notes": (user_book.get("private_notes") or "").strip() or None,
    }


def _reads(user_book: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "read_id": int(read["id"]),
            "hardcover_book_id": int(user_book["book_id"]),
            "hardcover_edition_id": read.get("edition_id") or user_book.get("edition_id"),
            "started": _day(read.get("started_at")),
            "finished": _day(read.get("finished_at")),
            "paused": _day(read.get("paused_at")),
            "progress": read.get("progress"),
            "progress_pages": read.get("progress_pages"),
        }
        for read in user_book.get("user_book_reads") or []
    ]


def _day(value: Any) -> str | None:
    """The date part of a Hardcover date or timestamp, or None."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


# ------------------------------------------------------------------ what changed

def _snapshot() -> dict[int, dict[str, Any]]:
    rows = db.query(
        """
        SELECT h.hardcover_book_id, h.title, h.status, h.my_rating,
               (SELECT count(*) FROM staging_hardcover_reads r
                WHERE r.hardcover_book_id = h.hardcover_book_id AND r.finished IS NOT NULL) AS api_reads,
               h.date_finished
        FROM staging_hardcover h
        """
    )
    return {row["hardcover_book_id"]: row for row in rows}


def _compare(before, after) -> tuple[list[Change], int, int, int]:
    changes: list[Change] = []
    added = [after[i] for i in after.keys() - before.keys()]
    removed = [before[i] for i in before.keys() - after.keys()]
    for row in sorted(added, key=lambda r: r["title"]):
        changes.append(Change(row["title"], f"added, as {row['status']}"))
    for row in sorted(removed, key=lambda r: r["title"]):
        changes.append(Change(row["title"], "removed from your Hardcover library"))

    changed = 0
    for book_id in sorted(before.keys() & after.keys(), key=lambda i: after[i]["title"]):
        old, new = before[book_id], after[book_id]
        notes = []
        if old["status"] != new["status"]:
            notes.append(f"{old['status']} -> {new['status']}")
        if old["my_rating"] != new["my_rating"]:
            notes.append(f"rated {_stars(old['my_rating'])} -> {_stars(new['my_rating'])}")
        if new["date_finished"] and new["date_finished"] != old["date_finished"]:
            notes.append(f"finished {new['date_finished']}")
        if notes:
            changed += 1
            changes.append(Change(new["title"], "; ".join(notes)))
    return changes, len(added), len(removed), changed


def _stars(rating: float | None) -> str:
    return "unrated" if rating is None else f"{rating:g}"
