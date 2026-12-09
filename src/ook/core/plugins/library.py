"""Library plugins: bring your reading into the database."""

from __future__ import annotations

from pathlib import Path

from ook.core import db, progress
from ook.core import enrich as enriching
from ook.core import ingest as ingesting
from ook.core import merge as merging
from ook.core.merge import MergeResult, library_summary
from ook.core import resolve as resolving
from ook.core import sync as syncing
from ook.core.errors import EmptyDatabaseError
from ook.core.hardcover import HardcoverClient
from ook.core.ingest import ExportFormatError, Source
from ook.core.openlibrary import OpenLibraryClient
from ook.core.registry import plugin
from ook.core.results import Result


class ImportedFile(Result):
    """One export file, imported."""

    source: Source
    """The site it came from: goodreads, storygraph or hardcover."""
    file_name: str
    """The file's name."""
    rows: int
    """Rows imported from it."""
    replaced_rows: int
    """Rows from that site's previous import that it replaced. 0 the first
    time."""
    same_file_as_before: bool
    """True if this exact file was the last one imported from that site, so
    nothing changed."""


class IngestResult(Result):
    """What an import did."""

    imported: list[ImportedFile]
    """Each file imported, in the order given."""


@plugin(category="library", access="write", idempotent=True)
def ingest(paths: list[Path]) -> IngestResult:
    """Import your exports from Goodreads, StoryGraph and Hardcover.

    Give it the CSV files, or a folder holding them, in any order: each
    file's site is recognised from its columns. Importing a newer export from
    a site replaces everything imported from that site before, so run it
    again whenever you export again. Nothing is read from the internet.

    From Goodreads, use My Books > Import and export > Export Library. From
    Hardcover, choose its own CSV format, not the Goodreads-format one.

    Args:
        paths: Export files, or folders whose CSV files are all exports.

    Returns:
        Each file imported, how many rows it held, and how many rows it
        replaced.

    Raises:
        ExportFormatError: If a file is not an export ook recognises, holds a
            value it cannot read, or two files come from the same site.
    """
    files = _expand(paths)
    sources: dict[str, Path] = {}
    for path in files:
        source = ingesting.source_of(path)
        if source in sources:
            raise ExportFormatError(
                f"{sources[source].name} and {path.name} are both {source} "
                f"exports. Import one at a time: each replaces the last."
            )
        sources[source] = path

    imported = []
    for path in progress.track(files, "Importing exports"):
        done = ingesting.ingest_file(path)
        imported.append(
            ImportedFile(
                source=done.source,
                file_name=done.file_name,
                rows=done.rows,
                replaced_rows=done.replaced_rows,
                same_file_as_before=done.same_file_as_before,
            )
        )
    # Local and instant, so done now rather than left for resolve: the
    # identity view should reflect a new Hardcover export straight away.
    resolving.match_hardcover_library()
    merging.merge_all()
    return IngestResult(imported=imported)


def _expand(paths: list[Path]) -> list[Path]:
    """Files to import: each file given, and each CSV in each folder given."""
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            found = sorted(path.glob("*.csv"))
            if not found:
                raise ExportFormatError(f"No CSV files in {path}.")
            files.extend(found)
        elif path.is_file():
            files.append(path)
        else:
            raise ExportFormatError(f"No file or folder at {path}.")
    if not files:
        raise ExportFormatError("Give at least one export file, or a folder of them.")
    return files


class MethodCount(Result):
    """How many staged rows were placed one way."""

    method: str
    """How: hardcover_export, isbn, search, open_library, open_library_only,
    not_found or pending. See book_identity.method."""
    rows: int
    """Staged rows placed that way, across all sites."""


class UnplacedRow(Result):
    """A staged row no Hardcover book could be found for."""

    source: str
    """The site it came from."""
    title: str
    """Its title there."""
    author: str | None
    """Its first author there."""
    method: str
    """not_found, or open_library_only if only Open Library knows it."""


class ResolveResult(Result):
    """What resolving found."""

    isbns_looked_up: int
    """ISBNs asked of Hardcover this run. Ones asked before are not asked
    again."""
    titles_looked_up: int
    """Titles searched for this run, on Hardcover and then Open Library."""
    hardcover_requests: int
    """Requests made to Hardcover, retries included."""
    open_library_requests: int
    """Requests made to Open Library, retries included."""
    placed: list[MethodCount]
    """Every staged row, counted by how it was placed."""
    unplaced_total: int
    """Staged rows with no Hardcover book."""
    unplaced: list[UnplacedRow]
    """Those rows, up to 50 of them."""


@plugin(category="library", access="write", idempotent=True, open_world=True)
def resolve(retry_unresolved: bool = False, open_library: bool = True) -> ResolveResult:
    """Work out which Hardcover book each imported row is.

    The sites often track different editions of a book, so their rows rarely
    share an ISBN. Hardcover knows which editions belong together: each row
    is looked up by ISBN, then by title and author, then on Open Library,
    and the answers are kept, so running it again asks only about what is
    new. Needs HARDCOVER_API_TOKEN in .env.

    A row is matched only when the title and an author both agree; anything
    uncertain is left unplaced and listed, rather than guessed.

    Args:
        retry_unresolved: Ask again about rows nobody could place before.
            Both services keep adding books, so this is worth doing now and
            then.
        open_library: Fall back to Open Library for rows Hardcover's search
            cannot place.

    Returns:
        How many rows were placed each way, and the ones that were not.

    Raises:
        EmptyDatabaseError: If nothing has been imported yet.
        MissingTokenError: If no Hardcover token is configured.
        HardcoverError: If Hardcover rejects the token or reports an error.
        ServiceUnavailableError: If a service keeps failing; what was found
            so far is kept.
    """
    if db.library_state() == "empty":
        raise EmptyDatabaseError(
            "Nothing imported yet, so there is nothing to look up. Run: ook ingest <export>."
        )
    hardcover = HardcoverClient()
    done = resolving.resolve_all(
        hardcover,
        OpenLibraryClient() if open_library else None,
        retry_unresolved=retry_unresolved,
    )
    merging.merge_all()

    placed = [
        MethodCount(**row)
        for row in db.query(
            "SELECT method, count(*) AS rows FROM book_identity GROUP BY method ORDER BY rows DESC, method"
        )
    ]
    unplaced = db.query(
        """
        SELECT source, title, author, method FROM book_identity
        WHERE hardcover_book_id IS NULL
        ORDER BY title, source
        """
    )
    return ResolveResult(
        isbns_looked_up=done.isbns_looked_up,
        titles_looked_up=done.titles_looked_up,
        hardcover_requests=done.hardcover_requests,
        open_library_requests=done.open_library_requests,
        placed=placed,
        unplaced_total=len(unplaced),
        unplaced=[UnplacedRow(**row) for row in unplaced[:50]],
    )


@plugin(category="library", access="write", idempotent=True)
def merge() -> MergeResult:
    """Rebuild your library from what each site exported.

    Combines Goodreads, StoryGraph and Hardcover into books, reads and
    editions, by the merge rules: the furthest-along status wins (a dnf on
    StoryGraph or Hardcover beats a Goodreads read); your rating comes from
    the first site in OOK_RATING_PRIORITY that has one; reads finishing
    within a week of each other on different sites are one read, further
    apart they are re-reads; a read's edition is the one two sites agree on,
    otherwise the first site in OOK_SOURCE_PRIORITY that names one.

    ingest, resolve and enrich all end by doing this, so it is only needed
    after changing those settings. Nothing is read from the internet.

    Returns:
        How many books, reads and editions the library holds, and how
        complete its metadata is.

    Raises:
        ConfigError: If OOK_SOURCE_PRIORITY or OOK_RATING_PRIORITY names
            something other than goodreads, storygraph and hardcover.
    """
    merging.merge_all()
    return library_summary()


class EnrichResult(Result):
    """What enriching fetched."""

    books_fetched: int
    """Books whose metadata was fetched from Hardcover this run."""
    editions_fetched: int
    """Editions whose metadata was fetched this run."""
    series_fetched: int
    """Series whose books were fetched this run: new ones, and any fetched
    over a month ago."""
    books_checked_for_gaps: int
    """Books whose Hardcover record lacked a cover, credits or description,
    and were looked up elsewhere."""
    gaps_filled_from_hardcover: int
    """Of those, books helped by a fuller Hardcover record of the same book."""
    gaps_filled_from_open_library: int
    """Of those, books helped by Open Library."""
    hardcover_requests: int
    """Requests made to Hardcover, retries included."""
    open_library_requests: int
    """Requests made to Open Library, retries included."""
    library: MergeResult
    """The merged library afterwards."""


@plugin(category="library", access="write", idempotent=True, open_world=True)
def enrich(refresh: bool = False, open_library: bool = True) -> EnrichResult:
    """Fetch metadata for your books: description, cover, genres, series, credits.

    From Hardcover: description, release date, pages, community rating,
    genres, moods and content warnings, every series with its position and
    the series' other books, everyone credited with their role, and covers
    for books and editions.
    Where your Hardcover record of a book is a thin duplicate, a fuller
    record of the same book fills the gaps; Open Library fills any cover or
    description still missing. Answers are kept, so a second run fetches
    only what is new. Run resolve first; needs HARDCOVER_API_TOKEN in .env.

    Args:
        refresh: Fetch everything again, rather than only what is new.
        open_library: Use Open Library for covers and descriptions Hardcover
            lacks.

    Returns:
        What was fetched, and how complete the library's metadata now is.

    Raises:
        EmptyDatabaseError: If no book has been placed on Hardcover yet.
        MissingTokenError: If no Hardcover token is configured.
        HardcoverError: If Hardcover rejects the token or reports an error.
        ServiceUnavailableError: If a service keeps failing; what was fetched
            so far is kept.
    """
    placed = db.query(
        "SELECT count(*) AS n FROM book_identity WHERE hardcover_book_id IS NOT NULL"
    )[0]["n"]
    if not placed:
        raise EmptyDatabaseError(
            "No book is placed on Hardcover yet, so there is nothing to fetch. "
            "Run ook ingest <export>, then ook resolve."
        )
    done = enriching.enrich_all(
        HardcoverClient(), OpenLibraryClient() if open_library else None, refresh=refresh
    )
    merging.merge_all()
    return EnrichResult(
        books_fetched=done.books_fetched,
        editions_fetched=done.editions_fetched,
        series_fetched=done.series_fetched,
        books_checked_for_gaps=done.books_checked_for_gaps,
        gaps_filled_from_hardcover=done.gaps_filled_from_hardcover,
        gaps_filled_from_open_library=done.gaps_filled_from_open_library,
        hardcover_requests=done.hardcover_requests,
        open_library_requests=done.open_library_requests,
        library=library_summary(),
    )


class SyncChange(Result):
    """One thing that changed on Hardcover since the last import or sync."""

    title: str
    """The book."""
    change: str
    """What changed: added, removed, a new status or rating, a new finish."""


class SyncResult(Result):
    """What a sync brought in."""

    books: int
    """Books in your Hardcover library now, ignored ones left out."""
    reads: int
    """Reads Hardcover records for them, re-reads included."""
    added: int
    """Books new since the last Hardcover import or sync."""
    removed: int
    """Books no longer in your Hardcover library."""
    changed: int
    """Books whose status, rating or finish date changed."""
    changes: list[SyncChange]
    """What changed, up to 50 books."""
    hardcover_requests: int
    """Requests made to Hardcover, retries included."""
    library: MergeResult
    """The merged library afterwards."""


@plugin(category="library", access="write", mcp=True, idempotent=True, open_world=True)
def sync(open_library: bool = True) -> SyncResult:
    """Bring in what changed on Hardcover since your last import or sync.

    Fetches your whole Hardcover library -- statuses, ratings, reviews,
    lists, and every read with the edition read, re-reads included -- and
    replaces what the Hardcover export gave. Then places any new book,
    fetches its metadata, and merges. Goodreads and StoryGraph have no API:
    for those, export again and run ingest. Needs HARDCOVER_API_TOKEN.

    Args:
        open_library: Use Open Library for books Hardcover cannot place or
            describe.

    Returns:
        What changed on Hardcover, and the merged library afterwards.

    Raises:
        MissingTokenError: If no Hardcover token is configured.
        HardcoverError: If Hardcover rejects the token or reports an error.
        ServiceUnavailableError: If Hardcover keeps failing; nothing is
            replaced until the whole library has been fetched.
    """
    done = syncing.sync_all(HardcoverClient(), OpenLibraryClient() if open_library else None)
    return SyncResult(
        books=done.books,
        reads=done.reads,
        added=done.added,
        removed=done.removed,
        changed=done.changed,
        changes=[SyncChange(title=c.title, change=c.change) for c in done.changes],
        hardcover_requests=done.hardcover_requests,
        library=library_summary(),
    )
