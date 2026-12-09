"""Export plugins: files to import into the sites."""

from __future__ import annotations

from pathlib import Path

from ook.core import db, exporting
from ook.core.errors import EmptyDatabaseError
from ook.core.exporting import ToReadExport
from ook.core.registry import plugin


@plugin(category="library", access="write", mcp=True, destructive=True, idempotent=True)
def to_read_export(folder: Path | None = None) -> ToReadExport:
    """Write files that bring each site's to-read list into line with yours.

    The library's to-read list -- after the merge and your corrections --
    is what the sites are brought to: a book read on one site is not put
    back on another's to-read list. Each site gets a CSV in Goodreads'
    export format holding only the to-read books it does not have, since
    importing a book a site already has can add it twice. Import each file
    on its site: Goodreads under My Books > Import and export, StoryGraph
    under Manage Account > Goodreads Import, and Hardcover through its
    import, choosing Goodreads as the format. Nothing is sent to the sites
    from here.

    Run it after merge, and again after the next export and import, which
    should leave every file empty. Each run replaces the files.

    Args:
        folder: Where to write goodreads.csv, storygraph.csv and
            hardcover.csv. Defaults to "to-read" in the output folder; over
            MCP, a path inside the output folder.

    Returns:
        Each site's file and the books in it, those without an ISBN to check
        after importing, and to-read books a site has under another status,
        to change there by hand.

    Raises:
        EmptyDatabaseError: If nothing has been merged yet.
    """
    if not db.query("SELECT 1 FROM books LIMIT 1"):
        raise EmptyDatabaseError(
            "The library is empty. Import your exports and merge first: "
            "ook ingest <folder of exports>, then ook merge."
        )
    return exporting.export_to_read(folder)
