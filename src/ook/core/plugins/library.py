"""Library plugins: bring your reading into the database."""

from __future__ import annotations

from pathlib import Path

from ook.core import ingest as ingesting
from ook.core import progress
from ook.core.ingest import ExportFormatError, Source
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
