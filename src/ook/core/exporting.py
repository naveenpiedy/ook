"""Files the sites can import, to bring their to-read lists into line.

Goodreads, StoryGraph and Hardcover all import Goodreads' library export, so
each site gets one file in that format. What goes in it is decided by the
merged library, not by adding the sites' lists together: a book is to-read
when the merge (and the reader's corrections) say so, which keeps a book
one site still has as to-read but another has as read off every list.

Each site's file holds only the books that site does not have at all.
Importing a book a site already has is not safe: StoryGraph adds it a
second time, and Goodreads may move it to another shelf. A book a site
has under another status -- possible only when a correction overrules the
sites -- is listed for the reader to fix there by hand instead.

A book with neither an author nor an ISBN -- one of Hardcover's thin
duplicate records -- is left out and listed: no import could match it, and
it would land as a second, empty copy of a book the site may already have.

Nothing here touches the network, and the library is only read.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from ook import config
from ook.core import db
from ook.core.merge import SITE_ORDER, _local_id
from ook.core.results import Result

#: The columns of Goodreads' library export, in its order. Every importer
#: was written against real exports, so the files keep them all, even those
#: left empty, rather than trusting each site to cope with fewer.
GOODREADS_COLUMNS: tuple[str, ...] = (
    "Book Id", "Title", "Author", "Author l-f", "Additional Authors", "ISBN",
    "ISBN13", "My Rating", "Publisher", "Binding", "Number of Pages",
    "Year Published", "Original Publication Year", "Date Read", "Date Added",
    "Bookshelves", "Bookshelves with positions", "Exclusive Shelf",
    "My Review", "Spoiler", "Private Notes", "Read Count", "Owned Copies",
)

#: Where the files go unless another folder is given.
DEFAULT_FOLDER = "to-read"


class ExportedBook(Result):
    """One book in a site's file."""

    book_id: int
    """The book. Pass it to book for the full card."""
    title: str
    """The book's title."""
    author: str | None
    """Its first author."""
    isbn13: str | None
    """The ISBN-13 the file gives, taken from another site's copy. None if no
    site has one, when the importing site must match on title and author."""
    isbn10: str | None
    """The ISBN-10 the file gives, from the same copy as isbn13."""


class SiteFile(Result):
    """What one site's file holds."""

    site: str
    """goodreads, storygraph or hardcover."""
    path: str | None
    """The file written. None if this site was never imported, when ook
    cannot tell what it lacks and writes nothing for it."""
    books: list[ExportedBook]
    """The to-read books this site lacks, which the file adds."""
    without_isbn: list[str]
    """Titles in the file with no ISBN: check these landed on the right book
    after importing."""
    left_out: list[str]
    """To-read titles this site lacks that are not in the file: with neither
    an author nor an ISBN, no import could match them. Usually a duplicate
    record, best removed on the site that has it."""


class ElsewhereOnSite(Result):
    """A to-read book a site has under another status."""

    book_id: int
    """The book."""
    title: str
    """The book's title."""
    site: str
    """The site."""
    status: str
    """What the site has it as. Change it there by hand: importing would
    not."""


class ToReadExport(Result):
    """Files that bring each site's to-read list into line with the library."""

    folder: str
    """Where the files were written."""
    to_read: int
    """Books to-read in the library."""
    sites: list[SiteFile]
    """Each site's file, in the order goodreads, storygraph, hardcover."""
    elsewhere: list[ElsewhereOnSite]
    """To-read books a site has under another status, to fix there."""


def export_to_read(folder: Path | None = None) -> ToReadExport:
    """Write a Goodreads-format file per site of the to-read books it lacks.

    Every site's file is written, even when it holds no books, so a file
    left from an earlier run never stays behind to be imported again.
    """
    folder = Path(folder) if folder is not None else config.output_dir() / DEFAULT_FOLDER
    imported = {row["source"] for row in db.query("SELECT source FROM imports")}
    wanted = db.query(
        "SELECT book_id, title, authors, sources, goodreads_status, storygraph_status, "
        "hardcover_status, date_added, release_year, owned FROM books "
        "WHERE status = 'want' ORDER BY date_added NULLS LAST, title, book_id"
    )
    copies = _staged_copies()

    sites: list[SiteFile] = []
    elsewhere: list[ElsewhereOnSite] = []
    for site in SITE_ORDER:
        if site not in imported:
            sites.append(SiteFile(site=site, path=None, books=[], without_isbn=[], left_out=[]))
            continue
        lacking = []
        for book in wanted:
            status = book[f"{site}_status"]
            if site not in book["sources"]:
                lacking.append(book)
            elif status not in (None, "want"):
                elsewhere.append(ElsewhereOnSite(
                    book_id=book["book_id"], title=book["title"], site=site, status=status,
                ))
        rows, exported, left_out = [], [], []
        for book in lacking:
            copy = _best_copy(copies.get(book["book_id"], []))
            authors = _names(book["authors"])
            if not (authors or copy["isbn13"] or copy["isbn10"]):
                left_out.append(book["title"])
                continue
            rows.append(_goodreads_row(book, authors, copy))
            exported.append(ExportedBook(
                book_id=book["book_id"], title=book["title"],
                author=authors[0] if authors else None,
                isbn13=copy["isbn13"], isbn10=copy["isbn10"],
            ))
        path = folder / f"{site}.csv"
        _write(path, rows)
        sites.append(SiteFile(
            site=site, path=str(path), books=exported,
            without_isbn=[b.title for b in exported if not (b.isbn13 or b.isbn10)],
            left_out=left_out,
        ))

    return ToReadExport(folder=str(folder), to_read=len(wanted), sites=sites, elsewhere=elsewhere)


def _staged_copies() -> dict[int, list[dict[str, Any]]]:
    """Every site's copy of every book: its ISBNs and Goodreads id."""
    rows = db.query(
        """
        SELECT i.source, i.hardcover_book_id, i.lookup_key, b.isbn13, b.isbn10,
               g.goodreads_book_id
        FROM book_identity i
        JOIN staged_books b USING (source, row_number)
        LEFT JOIN staging_goodreads g ON i.source = 'goodreads' AND g.row_number = i.row_number
        ORDER BY i.source, i.row_number
        """
    )
    copies: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        book_id = row["hardcover_book_id"] or _local_id(row["lookup_key"])
        copies.setdefault(book_id, []).append(row)
    return copies


def _best_copy(copies: list[dict[str, Any]]) -> dict[str, Any]:
    """The ISBNs and Goodreads id to give a site for a book.

    Both ISBNs come from one site's copy, so they name one edition: the
    first site in ``OOK_SOURCE_PRIORITY`` that has either. Even one copy
    can pair ISBNs of two editions, so an ISBN-10 that is not the ISBN-13's
    own is dropped and the ISBN-13 kept. The Goodreads id is Goodreads' own,
    whichever copy the ISBNs came from.
    """
    priority = {site: n for n, site in enumerate(config.source_priority())}
    ordered = sorted(copies, key=lambda c: priority.get(c["source"], len(priority)))
    chosen = next((c for c in ordered if c["isbn13"] or c["isbn10"]), {})
    goodreads_id = next((c["goodreads_book_id"] for c in copies if c["goodreads_book_id"]), None)
    isbn13, isbn10 = chosen.get("isbn13"), chosen.get("isbn10")
    if isbn13 and isbn10 and isbn10_to_13(isbn10) != isbn13:
        isbn10 = None
    return {"isbn13": isbn13, "isbn10": isbn10, "goodreads_book_id": goodreads_id}


def isbn10_to_13(isbn10: str) -> str:
    """The ISBN-13 an ISBN-10 is the same number as: 978, its first nine
    digits, and a new check digit."""
    body = "978" + isbn10[:9]
    total = sum(int(digit) * (1 if n % 2 == 0 else 3) for n, digit in enumerate(body))
    return body + str((10 - total % 10) % 10)


def _names(authors: list[str] | None) -> list[str]:
    """Authors with runs of spaces collapsed, as Goodreads' export has them
    in some names ("Lee  Vaughan"), and blanks dropped."""
    return [" ".join(name.split()) for name in authors or [] if name and name.strip()]


def _goodreads_row(book: dict[str, Any], authors: list[str], copy: dict[str, Any]) -> dict[str, str]:
    """One to-read row, written as Goodreads writes its own export."""
    first = authors[0] if authors else ""
    row = dict.fromkeys(GOODREADS_COLUMNS, "")
    row.update({
        "Book Id": str(copy["goodreads_book_id"] or ""),
        "Title": book["title"],
        "Author": first,
        "Author l-f": _last_first(first),
        "Additional Authors": ", ".join(authors[1:]),
        # Goodreads quotes ISBNs as formulas, so a spreadsheet keeps them as
        # text; importers expect, and unwrap, the same.
        "ISBN": f'="{copy["isbn10"] or ""}"',
        "ISBN13": f'="{copy["isbn13"] or ""}"',
        "My Rating": "0",
        "Original Publication Year": str(book["release_year"] or ""),
        "Date Added": book["date_added"].strftime("%Y/%m/%d") if book["date_added"] else "",
        "Bookshelves": "to-read",
        "Exclusive Shelf": "to-read",
        "Read Count": "0",
        "Owned Copies": "1" if book["owned"] else "0",
    })
    return row


def _last_first(name: str) -> str:
    """"Terry Pratchett" as Goodreads' "Pratchett, Terry"."""
    parts = name.split()
    if len(parts) < 2:
        return name
    return f"{parts[-1]}, {' '.join(parts[:-1])}"


def _write(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=GOODREADS_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
