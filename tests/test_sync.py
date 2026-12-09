"""Syncing the Hardcover library from its API, with a fake client."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import HARDCOVER
from test_merge import DescribingOpenLibrary, EnrichingHardcover

from ook.core import db
from ook.core.ingest import ingest_file
from ook.core.resolve import match_hardcover_library
from ook.core.sync import sync_all, sync_hardcover

D = date.fromisoformat


def user_book(book_id, title, status, *, edition=None, reads=(), rating=None, owned=False,
              authors=("Terry Pratchett",), added="2024-01-01", isbn13=None):
    return {
        "id": book_id * 10, "book_id": book_id, "edition_id": edition, "status_id": status,
        "rating": rating, "review_raw": None, "review_has_spoilers": False, "private_notes": None,
        "owned": owned, "date_added": added, "first_started_reading_date": None,
        "last_read_date": None, "reviewed_at": None,
        "book": {"title": title, "contributions": [{"contribution": None, "author": {"name": a}} for a in authors],
                 "book_series": []},
        "edition": {"isbn_13": isbn13, "isbn_10": None, "asin": None, "pages": 288, "audio_seconds": None,
                    "edition_format": "Paperback", "release_date": None,
                    "reading_format": {"format": "Read"}, "language": {"code2": "en"},
                    "publisher": {"name": "Corgi"}},
        "user_book_reads": [
            {"id": book_id * 100 + n, "started_at": started, "finished_at": finished, "paused_at": None,
             "edition_id": read_edition, "progress": None, "progress_pages": None}
            for n, (started, finished, read_edition) in enumerate(reads, start=1)
        ],
    }


LIBRARY = [
    # Re-read, each read with its own edition.
    user_book(501, "Mort", 3, edition=9001, rating=4.5, owned=True, isbn13="9780552131063",
              reads=[("2019-05-01", "2019-05-20", 7777), ("2024-03-02", "2024-03-10", 9001)]),
    # Was want on Hardcover; now read, once, undated.
    user_book(502, "Batman #77", 3, authors=(), reads=[(None, None, None)]),
    user_book(503, "Tomorrow, and Tomorrow, and Tomorrow", 1, authors=("Gabrielle Zevin",)),
    user_book(505, "The Importance of Being Earnest", 5, authors=("Oscar Wilde",),
              reads=[("2025-04-28", "2025-05-02", None)]),
    # New, and being read now.
    user_book(600, "Piranesi", 2, authors=("Susanna Clarke",), reads=[("2026-11-02", None, 6001)]),
    # New, to read.
    user_book(950, "Equal Rites", 1),
    # Ignored: not part of the library.
    user_book(960, "A Book I Ignored", 6),
    # Stormbreaker (504) is gone.
]
LISTS = [{"id": 1, "name": "Discworld", "ranked": False, "list_books": [{"book_id": 501, "position": 1}]}]


class SyncingHardcover(EnrichingHardcover):
    def __init__(self, library=LIBRARY, lists=LISTS, **kwargs):
        super().__init__(**kwargs)
        self.library, self.lists = library, lists

    def me(self):
        self.requests_made += 1
        return 42, "someone"

    def user_library(self, user_id):
        assert user_id == 42
        self.requests_made += 1
        return self.library

    def user_lists(self, user_id):
        self.requests_made += 1
        return self.lists


@pytest.fixture
def synced(conn):
    match_hardcover_library()
    return sync_all(SyncingHardcover(), DescribingOpenLibrary())


def test_sync_replaces_the_hardcover_rows(synced):
    rows = {r["hardcover_book_id"]: r for r in db.query("SELECT * FROM staging_hardcover")}
    assert set(rows) == {501, 502, 503, 505, 600, 950}  # 504 removed, 960 ignored
    assert rows[501]["lists"] == ["Discworld"]
    assert rows[501]["date_finished"] == D("2024-03-10")  # the latest read
    assert db.query("SELECT file_name, rows FROM imports WHERE source = 'hardcover'") == [
        {"file_name": "Hardcover API", "rows": 6}
    ]


def test_sync_reports_what_changed(synced):
    changes = {c.title: c.change for c in synced.changes}
    assert changes["Equal Rites"] == "added, as want"
    assert changes["Piranesi"] == "added, as reading"
    assert changes["Stormbreaker"] == "removed from your Hardcover library"
    assert changes["Batman #77"] == "want -> read"
    assert (synced.added, synced.removed) == (2, 1)
    assert "A Book I Ignored" not in changes


def test_every_read_comes_through_with_its_own_edition(synced):
    reads = db.query(
        "SELECT read_number, finished, hardcover_edition_id, sources FROM reads WHERE book_id = 501 ORDER BY 1"
    )
    assert [(r["finished"], r["hardcover_edition_id"]) for r in reads] == [
        (D("2019-05-20"), 7777),  # only Hardcover logged the first read
        (D("2024-03-10"), 9001),
    ]
    assert reads[0]["sources"] == ["hardcover"]
    assert db.query("SELECT read_count FROM books WHERE book_id = 501") == [{"read_count": 2}]


def test_a_read_in_progress_keeps_its_start(synced):
    reads = db.query("SELECT status, started, finished FROM reads WHERE book_id = 600")
    assert reads == [{"status": "reading", "started": D("2026-11-02"), "finished": None}]


def test_a_dnf_read_stays_a_dnf(synced):
    reads = db.query("SELECT status, finished FROM reads WHERE book_id = 505")
    assert reads == [{"status": "dnf", "finished": D("2025-05-02")}]


def test_a_book_new_on_hardcover_reaches_the_library(synced):
    assert db.query("SELECT status, sources FROM books WHERE book_id = 950") == [
        {"status": "want", "sources": ["hardcover"]}
    ]


def test_a_second_sync_with_nothing_new_changes_nothing(synced):
    again = sync_hardcover(SyncingHardcover())
    assert (again.added, again.removed, again.changed, again.changes) == (0, 0, 0, [])


def test_importing_a_hardcover_export_replaces_what_sync_fetched(synced):
    ingest_file(HARDCOVER)
    assert db.query("SELECT count(*) AS n FROM staging_hardcover_reads") == [{"n": 0}]
    assert db.query("SELECT file_name FROM imports WHERE source = 'hardcover'") == [
        {"file_name": HARDCOVER.name}
    ]


def test_an_ignored_book_in_the_export_is_left_out(tmp_path, empty_conn):
    text = HARDCOVER.read_text(encoding="utf-8").replace(",Want to Read,", ",Ignored,", 1)
    export = tmp_path / "hardcover.csv"
    export.write_text(text, encoding="utf-8")
    ingest_file(export)
    titles = {r["title"] for r in db.query("SELECT title FROM staging_hardcover")}
    assert "Batman #77" not in titles and "Mort" in titles


def test_sync_needs_no_imports_to_start_from(empty_conn):
    sync_all(SyncingHardcover(), DescribingOpenLibrary())
    assert db.query("SELECT count(*) AS n FROM books") == [{"n": 6}]
