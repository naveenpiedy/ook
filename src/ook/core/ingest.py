"""Importing exports from Goodreads, StoryGraph and Hardcover.

Each site exports a CSV of its own shape. This module recognises which site a
file came from by its header row, turns each row into typed values, and
replaces that site's staging table with the result. Nothing is merged across
sites here, and nothing touches the network: an import is a faithful, typed
copy of what the site said, so every later decision can be revisited without
asking the user to export again.

The parsing is where each site's quirks live:

* **Goodreads** wraps ISBNs as ``="9780593956014"``, exports an unrated book
  as rating 0, sometimes puts runs of spaces inside author names, folds the
  series into the title as ``"Mort (Discworld, #4)"``, and has no start
  dates or did-not-finish status at all.
* **StoryGraph** gives every read as ``2026/01/08-2026/01/16`` -- or just the
  finish date when no start was recorded -- and lists extra editions of a
  book as rows with no status.
* **Hardcover** names every contributor in one column, with roles in
  brackets (``"Neil Gaiman (Narrator)"``), and gives your genres and moods as
  JSON arrays.

Every site's status is translated into one vocabulary: ``read``, ``reading``,
``paused``, ``want`` and ``dnf``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

import duckdb

from ook.core import db
from ook.core.errors import OokError

Source = Literal["goodreads", "storygraph", "hardcover"]
SOURCES: tuple[Source, ...] = ("goodreads", "storygraph", "hardcover")

Row = dict[str, Any]


class ExportFormatError(OokError):
    """A file is not an export ook recognises, or holds a value it cannot read."""


@dataclass(frozen=True, slots=True)
class Ingested:
    """What one file's import did."""

    source: Source
    file_name: str
    rows: int
    replaced_rows: int
    same_file_as_before: bool


# ------------------------------------------------------------------ entry

def ingest_file(path: str | Path) -> Ingested:
    """Import one export file, replacing whatever that site had before.

    Raises:
        ExportFormatError: If the file is not a Goodreads, StoryGraph or
            Hardcover export, lacks a column ook needs, or holds a value that
            cannot be read. Nothing is changed in that case.
    """
    path = Path(path)
    raw = _read_bytes(path)
    header, records = _read_csv(path, raw)
    source = detect_source(header, path)
    spec = _SPECS[source]
    _require_columns(path, source, header, spec.required)

    rows = []
    for number, record in enumerate(records, start=1):
        try:
            row = spec.parse(record)
        except ValueError as error:
            raise ExportFormatError(
                f"{path.name}, row {number}: {error}. The file may have been "
                f"edited by hand, or the {_SITE_NAMES[source]} export format "
                f"may have changed."
            ) from None
        rows.append({"row_number": number, **row})

    digest = hashlib.sha256(raw).hexdigest()
    return _store(source, spec.table, path.name, digest, rows)


def source_of(path: str | Path) -> Source:
    """Which site an export file came from, without importing it.

    Raises:
        ExportFormatError: If there is no such file, or it is not an export
            ook recognises.
    """
    path = Path(path)
    header, _ = _read_csv(path, _read_bytes(path))
    return detect_source(header, path)


def detect_source(header: list[str], path: Path | None = None) -> Source:
    """Work out which site an export came from, by its columns.

    Raises:
        ExportFormatError: If the columns match no site's export.
    """
    columns = set(header)
    for source, spec in _SPECS.items():
        if spec.signature <= columns:
            return source
    shown = path.name if path is not None else "This file"
    raise ExportFormatError(
        f"{shown} is not an export ook recognises. It reads Goodreads' library "
        f"export (My Books > Import and export > Export Library), StoryGraph's "
        f"library export, and Hardcover's export in Hardcover's own CSV format "
        f"(not its Goodreads-format one)."
    )


# ------------------------------------------------------------------ reading

def _read_bytes(path: Path) -> bytes:
    if not path.is_file():
        raise ExportFormatError(f"No file at {path}.")
    return path.read_bytes()


def _read_csv(path: Path, raw: bytes) -> tuple[list[str], list[dict[str, str]]]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ExportFormatError(
            f"{path.name} is not UTF-8 text, which every supported site "
            f"exports. If it was opened and saved in a spreadsheet program, "
            f"export it again from the site and import that file untouched."
        ) from None

    # StringIO rather than splitlines: splitlines also breaks on characters
    # such as U+2028 that can sit inside a review, and would split the row.
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = list(reader.fieldnames or [])
    if not header:
        raise ExportFormatError(f"{path.name} is empty.")
    return header, list(reader)


def _require_columns(path: Path, source: Source, header: list[str], required: Iterable[str]) -> None:
    missing = [column for column in required if column not in header]
    if missing:
        raise ExportFormatError(
            f"{path.name} looks like a {_SITE_NAMES[source]} export but has no "
            f"{', '.join(repr(c) for c in missing)} column"
            f"{'s' if len(missing) > 1 else ''}. Export it again from "
            f"{_SITE_NAMES[source]}; if this is a fresh export, the format has "
            f"changed and ook needs updating."
        )


# ------------------------------------------------------------------ storing

def _store(source: Source, table: str, file_name: str, digest: str, rows: list[Row]) -> Ingested:
    """Replace a site's staging rows and record the import, in one transaction."""
    conn = db.get_connection()
    previous = conn.execute(
        "SELECT file_sha256 FROM imports WHERE source = ?", [source]
    ).fetchone()
    replaced = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    columns = _columns(conn, table)

    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute(f"DELETE FROM {table}")
        if rows:
            names = ", ".join(columns)
            # json_transform needs its structure as a constant, so it is
            # written into the statement; it comes from the catalog, never
            # from the file, so nothing in an export can reach the SQL.
            structure = json.dumps([_structure(conn, table, columns)]).replace("'", "''")
            # One JSON document rather than executemany: DuckDB converts and
            # inserts it in one pass instead of a statement per row.
            conn.execute(
                f"""
                INSERT INTO {table} ({names})
                SELECT {", ".join(f"r.{name}" for name in columns)}
                FROM (SELECT unnest(json_transform(?, '{structure}')) AS r)
                """,
                [json.dumps([{name: row.get(name) for name in columns} for row in rows], default=_json_value)],
            )
        conn.execute(
            """
            INSERT INTO imports (source, file_name, file_sha256, rows, imported_at)
            VALUES (?, ?, ?, ?, now())
            ON CONFLICT (source) DO UPDATE SET
                file_name = excluded.file_name,
                file_sha256 = excluded.file_sha256,
                rows = excluded.rows,
                imported_at = excluded.imported_at
            """,
            [source, file_name, digest, len(rows)],
        )
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except duckdb.Error:
            pass  # already aborted by DuckDB; the original error matters more
        raise

    return Ingested(
        source=source,
        file_name=file_name,
        rows=len(rows),
        replaced_rows=replaced,
        same_file_as_before=previous is not None and previous[0] == digest,
    )


def _columns(conn: duckdb.DuckDBPyConnection, table: str) -> list[str]:
    return [
        row[0]
        for row in conn.execute(
            """
            SELECT column_name FROM duckdb_columns()
            WHERE database_name = current_database() AND schema_name = 'main'
              AND table_name = ?
            ORDER BY column_index
            """,
            [table],
        ).fetchall()
    ]


def _structure(conn: duckdb.DuckDBPyConnection, table: str, columns: list[str]) -> dict[str, Any]:
    """The json_transform structure matching a table's column types.

    Read from the table itself, so the schema stays the only place a column's
    type is written down.
    """
    types = dict(
        conn.execute(
            """
            SELECT column_name, data_type FROM duckdb_columns()
            WHERE database_name = current_database() AND schema_name = 'main'
              AND table_name = ?
            """,
            [table],
        ).fetchall()
    )
    return {name: _type_structure(types[name]) for name in columns}


_STRUCT = re.compile(r"^STRUCT\((?P<fields>.*)\)$")


def _type_structure(data_type: str) -> Any:
    """Translate a DuckDB type name into json_transform's structure notation."""
    if data_type.endswith("[]"):
        return [_type_structure(data_type[:-2])]
    match = _STRUCT.match(data_type)
    if match:
        fields = {}
        for field in match["fields"].split(", "):
            name, _, field_type = field.partition(" ")
            fields[name.strip('"')] = _type_structure(field_type)
        return fields
    return data_type


def _json_value(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Cannot store {type(value).__name__} in a staging table.")


# ------------------------------------------------------------------ values

def text(value: str | None) -> str | None:
    """Trim, collapse runs of whitespace, and treat an empty string as missing."""
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def long_text(value: str | None) -> str | None:
    """Like :func:`text`, but keep line breaks: for reviews and notes."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def integer(value: str | None) -> int | None:
    cleaned = text(value)
    if cleaned is None:
        return None
    try:
        return int(float(cleaned))
    except ValueError:
        raise ValueError(f"expected a whole number, found {cleaned!r}") from None


def rating(value: str | None) -> float | None:
    """A star rating out of 5. Goodreads writes an unrated book as 0."""
    cleaned = text(value)
    if cleaned is None:
        return None
    try:
        stars = float(cleaned)
    except ValueError:
        raise ValueError(f"expected a rating, found {cleaned!r}") from None
    if not 0 <= stars <= 5:
        raise ValueError(f"expected a rating from 0 to 5, found {cleaned!r}")
    return stars or None


_DATE = re.compile(r"^(\d{4})[/-](\d{1,2})[/-](\d{1,2})(?:[T ].*)?$")


def parse_date(value: str | None) -> date | None:
    """A date as any of the three sites write it.

    Goodreads and StoryGraph write ``2026/08/29``, Hardcover ``2026-08-29``,
    and Hardcover's review dates carry a time, which is dropped.
    """
    cleaned = text(value)
    if cleaned is None:
        return None
    match = _DATE.match(cleaned)
    if not match:
        raise ValueError(f"expected a date, found {cleaned!r}")
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        raise ValueError(f"expected a date, found {cleaned!r}") from None


def boolean(value: str | None) -> bool:
    cleaned = (text(value) or "").lower()
    if cleaned in {"true", "yes", "1"}:
        return True
    if cleaned in {"false", "no", "0", ""}:
        return False
    raise ValueError(f"expected yes or no, found {value!r}")


def isbn(value: str | None, length: int | None = None) -> str | None:
    """An ISBN as bare digits, unwrapping Goodreads' ``="..."`` quoting.

    With `length`, a value of any other length is treated as missing, so a
    StoryGraph id in its ISBN/UID column never passes for an ISBN.
    """
    cleaned = text(value)
    if cleaned is None:
        return None
    digits = re.sub(r"[^0-9Xx]", "", cleaned).upper()
    if not digits or (length is not None and len(digits) != length):
        return None
    return digits


def comma_list(value: str | None) -> list[str]:
    """Split a comma-separated list, dropping empty items."""
    return [item for item in (text(part) for part in (value or "").split(",")) if item]


def json_list(value: str | None) -> list[str]:
    """Read a JSON array of strings, as Hardcover writes genres and moods."""
    cleaned = text(value)
    if cleaned is None:
        return []
    try:
        items = json.loads(cleaned)
    except json.JSONDecodeError:
        raise ValueError(f"expected a JSON list, found {cleaned!r}") from None
    if not isinstance(items, list):
        raise ValueError(f"expected a JSON list, found {cleaned!r}")
    return [item for item in (text(str(entry)) for entry in items) if item]


_ROLE = re.compile(r"^(?P<name>.*?)\s*\((?P<role>[^()]*)\)$")


def people(value: str | None, *, default_role: str | None) -> list[Row]:
    """Split ``"Ann Leckie, Adjoa Andoh (Narrator)"`` into names and roles.

    A person with no role in brackets gets `default_role`: ``"Author"`` where
    the column is the site's author column, ``None`` where an unbracketed
    name could be anything.
    """
    credited = []
    for part in comma_list(value):
        match = _ROLE.match(part)
        if match and match["name"]:
            credited.append({"name": text(match["name"]), "role": text(match["role"])})
        else:
            credited.append({"name": part, "role": default_role})
    return credited


_TITLE_SERIES = re.compile(r"^(?P<title>.*\S)\s*\((?P<series>[^()]*?),?\s*#(?P<position>\d+(?:\.\d+)?)\)$")


def split_title_series(title: str) -> tuple[str, str | None, float | None]:
    """Take Goodreads' series suffix off a title: ``"Mort (Discworld, #4)"``."""
    match = _TITLE_SERIES.match(title)
    if not match or not match["series"].strip():
        return title, None, None
    return match["title"], text(match["series"]), float(match["position"])


_SERIES_POSITION = re.compile(r"^(?P<series>.*\S)\s*\(#(?P<position>\d+(?:\.\d+)?)\)$")


def split_series(value: str | None) -> tuple[str | None, float | None]:
    """Read Hardcover's series column: ``"Discworld (#20.0)"``, or just a name."""
    cleaned = text(value)
    if cleaned is None:
        return None, None
    match = _SERIES_POSITION.match(cleaned)
    if not match:
        return cleaned, None
    return match["series"], float(match["position"])


_READ = re.compile(r"^(?P<started>\d{4}/\d{1,2}/\d{1,2})?\s*-\s*(?P<finished>\d{4}/\d{1,2}/\d{1,2})?$")


def storygraph_reads(value: str | None) -> list[Row]:
    """Read StoryGraph's Dates Read: ``2026/01/08-2026/01/16``, or a lone date.

    A lone date is a finish date with no start recorded. Several reads are
    separated by commas. Returned oldest first.
    """
    reads = []
    for part in comma_list(value):
        match = _READ.match(part)
        if match:
            reads.append(
                {"started": parse_date(match["started"]), "finished": parse_date(match["finished"])}
            )
        else:
            reads.append({"started": None, "finished": parse_date(part)})
    reads.sort(key=lambda read: read["finished"] or read["started"] or date.max)
    return reads


def _status(raw: str | None, mapping: dict[str, str], column: str) -> str | None:
    cleaned = text(raw)
    if cleaned is None:
        return None
    try:
        return mapping[cleaned.lower()]
    except KeyError:
        known = ", ".join(sorted(mapping))
        raise ValueError(f"{column} {cleaned!r} is not one ook knows ({known})") from None


# ------------------------------------------------------------------ Goodreads

_GOODREADS_STATUS = {"read": "read", "to-read": "want", "currently-reading": "reading"}


def parse_goodreads(record: dict[str, str]) -> Row:
    title, series, position = split_title_series(text(record["Title"]) or "")
    main_author = text(record["Author"])
    additional = comma_list(record.get("Additional Authors"))
    read_count = integer(record["Read Count"]) or 0
    shelf = text(record["Exclusive Shelf"]) or ""
    owned_copies = integer(record.get("Owned Copies")) or 0

    # A shelf of your own that is exclusive, like "comics", stands in for
    # read or to-read. The read count is the only thing saying which.
    status = _GOODREADS_STATUS.get(shelf.lower()) or ("read" if read_count > 0 else "want")

    return {
        "goodreads_book_id": integer(record["Book Id"]),
        "title": title,
        "series": series,
        "series_position": position,
        "authors": ([main_author] if main_author else []) + additional,
        "contributors": (
            ([{"name": main_author, "role": "Author"}] if main_author else [])
            + [{"name": name, "role": None} for name in additional]
        ),
        "isbn10": isbn(record.get("ISBN"), 10),
        "isbn13": isbn(record.get("ISBN13"), 13),
        "status": status,
        "exclusive_shelf": shelf,
        "shelves": comma_list(record.get("Bookshelves")),
        "my_rating": rating(record.get("My Rating")),
        "publisher": text(record.get("Publisher")),
        "binding": text(record.get("Binding")),
        "pages": integer(record.get("Number of Pages")),
        "year_published": integer(record.get("Year Published")),
        "original_publication_year": integer(record.get("Original Publication Year")),
        "date_added": parse_date(record.get("Date Added")),
        "date_started": None,
        "date_finished": parse_date(record.get("Date Read")),
        "read_count": read_count,
        "owned": owned_copies > 0,
        "owned_copies": owned_copies,
        "review": long_text(record.get("My Review")),
        "review_has_spoilers": boolean(record.get("Spoiler")),
        "private_notes": long_text(record.get("Private Notes")),
    }


# ------------------------------------------------------------------ StoryGraph

_STORYGRAPH_STATUS = {
    "read": "read",
    "to-read": "want",
    "currently-reading": "reading",
    "paused": "paused",
    "did-not-finish": "dnf",
}


def parse_storygraph(record: dict[str, str]) -> Row:
    identifier = text(record.get("ISBN/UID"))
    authors = people(record["Authors"], default_role="Author")
    reads = storygraph_reads(record.get("Dates Read"))
    latest = reads[-1] if reads else {"started": None, "finished": None}

    return {
        "title": text(record["Title"]),
        "series": None,
        "series_position": None,
        "authors": [person["name"] for person in authors],
        "contributors": authors + people(record.get("Contributors"), default_role=None),
        "isbn_or_uid": identifier,
        "isbn10": isbn(identifier, 10),
        "isbn13": isbn(identifier, 13),
        "format": text(record.get("Format")),
        "status": _status(record.get("Read Status"), _STORYGRAPH_STATUS, "Read Status"),
        "read_status": text(record.get("Read Status")),
        "my_rating": rating(record.get("Star Rating")),
        "date_added": parse_date(record.get("Date Added")),
        "date_started": latest["started"],
        "date_finished": latest["finished"] or parse_date(record.get("Last Date Read")),
        "reads": reads,
        "read_count": integer(record.get("Read Count")),
        "moods": comma_list(record.get("Moods")),
        "pace": text(record.get("Pace")),
        "plot_or_character_driven": text(record.get("Character- or Plot-Driven?")),
        "strong_character_development": text(record.get("Strong Character Development?")),
        "loveable_characters": text(record.get("Loveable Characters?")),
        "diverse_characters": text(record.get("Diverse Characters?")),
        "flawed_characters": text(record.get("Flawed Characters?")),
        "content_warnings": comma_list(record.get("Content Warnings")),
        "content_warning_description": long_text(record.get("Content Warning Description")),
        "tags": comma_list(record.get("Tags")),
        "owned": boolean(record.get("Owned?")),
        "pages": None,
        "review": long_text(record.get("Review")),
    }


# ------------------------------------------------------------------ Hardcover

_HARDCOVER_STATUS = {
    "read": "read",
    "want to read": "want",
    "currently reading": "reading",
    "paused": "paused",
    "did not finish": "dnf",
}


def parse_hardcover(record: dict[str, str]) -> Row:
    credited = people(record.get("Author"), default_role="Author")
    series, position = split_series(record.get("Series"))
    review_date = parse_date(record.get("Review Date"))

    return {
        "hardcover_book_id": integer(record["Hardcover Book ID"]),
        "hardcover_edition_id": integer(record.get("Hardcover Edition ID")),
        "title": text(record["Title"]),
        "series": series,
        "series_position": position,
        "authors": [person["name"] for person in credited if person["role"] == "Author"],
        "contributors": credited,
        "isbn10": isbn(record.get("ISBN 10"), 10),
        "isbn13": isbn(record.get("ISBN 13"), 13),
        "asin": text(record.get("ASIN")),
        "status": _status(record["Status"], _HARDCOVER_STATUS, "Status"),
        "hardcover_status": text(record["Status"]),
        "privacy": text(record.get("Privacy")),
        "media": text(record.get("Media")),
        "binding": text(record.get("Binding")),
        "country_code": text(record.get("Country Code")),
        "language_code": text(record.get("Language Code")),
        "pages": integer(record.get("Pages")),
        "duration_seconds": integer(record.get("Duration in Seconds")),
        "publish_date": parse_date(record.get("Publish Date")),
        "publisher": text(record.get("Publisher")),
        "genres": json_list(record.get("Genres")),
        "moods": json_list(record.get("Moods")),
        "tags": json_list(record.get("Tags")),
        "content_warnings": json_list(record.get("Content Warnings")),
        "lists": comma_list(record.get("Lists")),
        "my_rating": rating(record.get("Rating")),
        "date_added": parse_date(record.get("Date Added")),
        "date_started": parse_date(record.get("Date Started")),
        "date_finished": parse_date(record.get("Date Finished")),
        "owned": boolean(record.get("Owned")),
        "compilation": boolean(record.get("Compilation")),
        "review": long_text(record.get("Review")),
        "review_has_spoilers": boolean(record.get("Review Contains Spoilers")),
        "sponsored_review": boolean(record.get("Sponsored Review")),
        "review_date": review_date,
        "review_url": text(record.get("Review URL")),
        "private_notes": long_text(record.get("Private Notes")),
    }


# ------------------------------------------------------------------ specs

@dataclass(frozen=True, slots=True)
class _Spec:
    table: str
    #: Columns that identify this site's export. Distinctive enough that no
    #: other site's export has them all.
    signature: frozenset[str]
    #: Columns the parser cannot do without. Others are read if present.
    required: tuple[str, ...]
    parse: Callable[[dict[str, str]], Row]


_SPECS: dict[Source, _Spec] = {
    "goodreads": _Spec(
        table="staging_goodreads",
        signature=frozenset({"Book Id", "Exclusive Shelf"}),
        required=("Book Id", "Title", "Author", "Exclusive Shelf", "Read Count"),
        parse=parse_goodreads,
    ),
    "storygraph": _Spec(
        table="staging_storygraph",
        signature=frozenset({"ISBN/UID", "Read Status"}),
        required=("Title", "Authors", "Read Status"),
        parse=parse_storygraph,
    ),
    "hardcover": _Spec(
        table="staging_hardcover",
        signature=frozenset({"Hardcover Book ID"}),
        required=("Title", "Hardcover Book ID", "Status"),
        parse=parse_hardcover,
    ),
}

_SITE_NAMES: dict[Source, str] = {
    "goodreads": "Goodreads",
    "storygraph": "StoryGraph",
    "hardcover": "Hardcover",
}
