"""Open Library's search API: the fallback when Hardcover cannot place a book.

No key is needed. Open Library asks automated clients to identify themselves
and keep to about a request a second, which :class:`PoliteSession` does.

What it contributes is a work id and the ISBNs of the work's editions. The
ISBNs matter most: an edition Hardcover does know often turns up among them,
which places the book on Hardcover after all.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ook.core.errors import OokError
from ook.core.http import PoliteSession

URL = "https://openlibrary.org/search.json"
WORKS = "https://openlibrary.org/works"
COVERS = "https://covers.openlibrary.org/b/id"

#: ISBNs kept per work. A popular work lists hundreds of editions; the first
#: few dozen are plenty to find one Hardcover knows.
MAX_ISBNS = 40


class OpenLibraryError(OokError):
    """Open Library answered with an error."""


@dataclass(frozen=True, slots=True)
class Work:
    """One work from Open Library's search."""

    work_id: str
    title: str
    author_names: list[str]
    isbns: list[str] = field(default_factory=list)
    first_publish_year: int | None = None
    cover_id: int | None = None

    @property
    def cover_url(self) -> str | None:
        """The large cover image, when Open Library has one."""
        return f"{COVERS}/{self.cover_id}-L.jpg" if self.cover_id else None


class OpenLibraryClient:
    """Searches Open Library for works by title and author."""

    def __init__(self, *, session: PoliteSession | None = None):
        self.session = session or PoliteSession("Open Library", min_interval=1.0)

    @property
    def requests_made(self) -> int:
        return self.session.requests_made

    def search(self, title: str, author: str | None, limit: int = 5) -> list[Work]:
        """Works matching a title, and an author when one is known.

        Raises:
            OpenLibraryError: If Open Library answers with an error status.
            ServiceUnavailableError: If it keeps failing after every retry.
        """
        params = {
            "title": title,
            "fields": "key,title,author_name,isbn,first_publish_year,cover_i",
            "limit": limit,
        }
        if author:
            params["author"] = author
        response = self.session.request("GET", URL, params=params)
        if response.status_code != 200:
            raise OpenLibraryError(f"Open Library answered HTTP {response.status_code}.")
        try:
            docs = response.json().get("docs") or []
        except ValueError:
            raise OpenLibraryError("Open Library answered with something that is not JSON.") from None

        works = []
        for doc in docs:
            key = doc.get("key") or ""
            if not key.startswith("/works/") or not doc.get("title"):
                continue
            works.append(
                Work(
                    work_id=key.removeprefix("/works/"),
                    title=doc["title"],
                    author_names=[name for name in doc.get("author_name") or [] if name],
                    isbns=[isbn for isbn in doc.get("isbn") or [] if isbn][:MAX_ISBNS],
                    first_publish_year=doc.get("first_publish_year"),
                    cover_id=doc.get("cover_i") or None,
                )
            )
        return works

    def description(self, work_id: str) -> str | None:
        """A work's description, if Open Library has one.

        Raises:
            OpenLibraryError: If Open Library answers with an error other than
                not found.
        """
        response = self.session.request("GET", f"{WORKS}/{work_id}.json")
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise OpenLibraryError(f"Open Library answered HTTP {response.status_code}.")
        try:
            value = response.json().get("description")
        except ValueError:
            raise OpenLibraryError("Open Library answered with something that is not JSON.") from None
        # Sometimes a plain string, sometimes {"type": "/type/text", "value": ...}.
        if isinstance(value, dict):
            value = value.get("value")
        return value.strip() if isinstance(value, str) and value.strip() else None
