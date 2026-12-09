"""Hardcover's GraphQL API.

Every request goes through :meth:`HardcoverClient.query`, so pacing, retries
and the reading of errors live in one place. Hardcover allows 60 requests a
minute (in bursts of 10) and 5,000 a day; the client keeps to one a second,
and looks ISBNs up a hundred at a time, so even a large library resolves in
minutes and well inside the daily allowance.

GraphQL reports most failures inside a 200 response, as an ``errors`` list.
Those are raised, never read as "found nothing": recording a failed lookup
as a book Hardcover does not have would make it permanent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ook import config
from ook.core.errors import OokError
from ook.core.http import PoliteSession

URL = "https://api.hardcover.app/v1/graphql"

#: ISBNs per editions query. Hardcover accepts far more; a hundred keeps each
#: request small enough to retry cheaply.
ISBN_BATCH = 100


class HardcoverError(OokError):
    """Hardcover refused a request or answered with an error."""


class MissingTokenError(OokError):
    """No Hardcover API token is configured."""


@dataclass(frozen=True, slots=True)
class Edition:
    """One Hardcover edition, as found by ISBN."""

    edition_id: int
    book_id: int
    isbn13: str | None
    isbn10: str | None
    title: str | None


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One book from Hardcover's search."""

    book_id: int
    title: str
    author_names: list[str]
    alternative_titles: list[str] = field(default_factory=list)
    release_year: int | None = None
    users_count: int = 0


_EDITIONS = """
query ($isbn13: [String!], $isbn10: [String!]) {
  editions(where: {_or: [{isbn_13: {_in: $isbn13}}, {isbn_10: {_in: $isbn10}}]}) {
    id book_id isbn_13 isbn_10 title
  }
}
"""

_SEARCH = """
query ($q: String!, $per_page: Int!) {
  search(query: $q, query_type: "Book", per_page: $per_page, page: 1) { results }
}
"""


class HardcoverClient:
    """Reads books and editions from Hardcover, as the token's owner."""

    def __init__(self, token: str | None = None, *, session: PoliteSession | None = None):
        token = (token or config.hardcover_token() or "").strip()
        if not token:
            raise MissingTokenError(
                f"No Hardcover API token. Copy it from your Hardcover account's API "
                f"settings page into a .env file as {config.HARDCOVER_TOKEN_ENV}=..., "
                f"then run this again."
            )
        # Hardcover shows the token with "Bearer " in front; accept it either way.
        self._authorization = token if token.lower().startswith("bearer ") else f"Bearer {token}"
        self.session = session or PoliteSession("Hardcover", min_interval=1.0)

    @property
    def requests_made(self) -> int:
        return self.session.requests_made

    def query(self, document: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run one GraphQL query and return its ``data``.

        Raises:
            HardcoverError: If the token is rejected, the response is not
                JSON, or GraphQL reports errors.
            ServiceUnavailableError: If Hardcover keeps failing or rate
                limiting after every retry.
        """
        response = self.session.request(
            "POST",
            URL,
            json={"query": document, "variables": variables or {}},
            headers={"authorization": self._authorization},
        )
        if response.status_code in (401, 403):
            raise HardcoverError(
                "Hardcover rejected the API token. Tokens expire: copy a fresh "
                "one from your Hardcover account's API settings page into .env."
            )
        if response.status_code != 200:
            raise HardcoverError(f"Hardcover answered HTTP {response.status_code}.")
        try:
            body = response.json()
        except ValueError:
            raise HardcoverError("Hardcover answered with something that is not JSON.") from None
        if body.get("errors"):
            messages = "; ".join(str(error.get("message", error)) for error in body["errors"])
            if "jwt" in messages.lower() or "authoriz" in messages.lower():
                raise HardcoverError(
                    "Hardcover rejected the API token. Tokens expire: copy a fresh "
                    "one from your Hardcover account's API settings page into .env."
                )
            raise HardcoverError(f"Hardcover reported an error: {messages}")
        data = body.get("data")
        if not isinstance(data, dict):
            raise HardcoverError("Hardcover's answer had no data in it.")
        return data

    def editions_by_isbn(self, isbn13: list[str], isbn10: list[str]) -> list[Edition]:
        """Every Hardcover edition with one of these ISBNs.

        An ISBN Hardcover does not know is simply absent from the result.
        """
        found: list[Edition] = []
        thirteens, tens = sorted(set(isbn13)), sorted(set(isbn10))
        for start in range(0, max(len(thirteens), len(tens)), ISBN_BATCH):
            data = self.query(
                _EDITIONS,
                {
                    "isbn13": thirteens[start:start + ISBN_BATCH],
                    "isbn10": tens[start:start + ISBN_BATCH],
                },
            )
            for row in data.get("editions") or []:
                found.append(
                    Edition(
                        edition_id=int(row["id"]),
                        book_id=int(row["book_id"]),
                        isbn13=row.get("isbn_13"),
                        isbn10=row.get("isbn_10"),
                        title=row.get("title"),
                    )
                )
        return found

    def search_books(self, text: str, per_page: int = 5) -> list[SearchHit]:
        """Hardcover's book search, best matches first."""
        data = self.query(_SEARCH, {"q": text, "per_page": per_page})
        results = (data.get("search") or {}).get("results") or {}
        hits = []
        for hit in results.get("hits") or []:
            document = hit.get("document") or {}
            if document.get("id") is None or not document.get("title"):
                continue
            hits.append(
                SearchHit(
                    book_id=int(document["id"]),
                    title=document["title"],
                    author_names=[name for name in document.get("author_names") or [] if name],
                    alternative_titles=[t for t in document.get("alternative_titles") or [] if t],
                    release_year=document.get("release_year"),
                    users_count=int(document.get("users_count") or 0),
                )
            )
        return hits

    def me(self) -> tuple[int, str]:
        rows = self.query(_ME).get("me") or []
        if not rows:
            raise HardcoverError("Hardcover did not say whose token this is.")
        return int(rows[0]["id"]), rows[0].get("username") or ""

    def user_library(self, user_id: int) -> list[dict[str, Any]]:
        """Every book in a user's Hardcover library, with every read, as Hardcover gives them."""
        books: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = self.query(_LIBRARY, {"user": user_id, "limit": LIBRARY_PAGE, "offset": offset}).get("user_books") or []
            books.extend(page)
            if len(page) < LIBRARY_PAGE:
                return books
            offset += LIBRARY_PAGE

    def user_lists(self, user_id: int) -> list[dict[str, Any]]:
        """A user's lists, with the books on each."""
        return self.query(_LISTS, {"user": user_id}).get("lists") or []

    def books_by_id(self, ids: list[int]) -> list[BookDetails]:
        """Metadata for these books. An id Hardcover does not have is absent."""
        found: list[BookDetails] = []
        wanted = sorted(set(ids))
        for start in range(0, len(wanted), DETAILS_BATCH):
            data = self.query(_BOOKS, {"ids": wanted[start:start + DETAILS_BATCH]})
            found.extend(_book_details(row) for row in data.get("books") or [])
        return found

    def series_by_id(self, ids: list[int]) -> list[SeriesDetails]:
        """Every book Hardcover lists in these series. An id it does not
        have is absent."""
        found: list[SeriesDetails] = []
        wanted = sorted(set(ids))
        for start in range(0, len(wanted), SERIES_BATCH):
            data = self.query(_SERIES, {"ids": wanted[start:start + SERIES_BATCH]})
            found.extend(_series_details(row) for row in data.get("series") or [])
        return found

    def editions_by_id(self, ids: list[int]) -> list[EditionDetails]:
        """Metadata for these editions. An id Hardcover does not have is absent."""
        found: list[EditionDetails] = []
        wanted = sorted(set(ids))
        for start in range(0, len(wanted), DETAILS_BATCH):
            data = self.query(_EDITION_DETAILS, {"ids": wanted[start:start + DETAILS_BATCH]})
            found.extend(_edition_details(row) for row in data.get("editions") or [])
        return found


#: Books or editions per metadata query. Their descriptions and tag lists
#: make each one far larger than an ISBN lookup.
DETAILS_BATCH = 50

#: Series per query. A long-running series lists every duplicate and
#: translation Hardcover holds -- Hercule Poirot has over 400 entries -- so
#: a few series make a request as large as fifty books.
SERIES_BATCH = 5

#: Most tags kept per kind (genre, mood, ...). Hardcover lists them most
#: used first, and the long tail is mostly noise.
MAX_TAGS = 15


@dataclass(frozen=True, slots=True)
class Contributor:
    """Someone credited on a book, and how."""

    author_id: int | None
    name: str
    role: str


@dataclass(frozen=True, slots=True)
class SeriesEntry:
    """A series a book belongs to, and where."""

    series_id: int | None
    name: str
    position: float | None


@dataclass(frozen=True, slots=True)
class SeriesBook:
    """One book Hardcover lists in a series, as it lists it.

    Hardcover lists every record it holds: translations, duplicates,
    omnibuses and short stories between the novels, often several at one
    position. Deciding which is the series' book is left to the reader.
    """

    book_id: int
    position: float | None
    title: str
    release_date: str | None
    release_year: int | None
    users_count: int
    featured: bool
    compilation: bool
    canonical_id: int | None


@dataclass(frozen=True, slots=True)
class SeriesDetails:
    """A series, and every book Hardcover lists in it."""

    series_id: int
    name: str
    books_count: int | None
    primary_books_count: int | None
    is_completed: bool | None
    books: list[SeriesBook]


@dataclass(frozen=True, slots=True)
class BookDetails:
    """Hardcover's metadata for one book: the work, not an edition."""

    book_id: int
    slug: str | None
    title: str
    subtitle: str | None
    description: str | None
    release_date: str | None
    release_year: int | None
    pages: int | None
    rating: float | None
    ratings_count: int
    users_count: int
    users_read_count: int
    cover_url: str | None
    cover_color: str | None
    genres: list[str]
    moods: list[str]
    tags: list[str]
    content_warnings: list[str]
    series: list[SeriesEntry]
    contributors: list[Contributor]


@dataclass(frozen=True, slots=True)
class EditionDetails:
    """Hardcover's metadata for one edition."""

    edition_id: int
    book_id: int
    title: str | None
    subtitle: str | None
    isbn13: str | None
    isbn10: str | None
    asin: str | None
    edition_format: str | None
    reading_format: str | None
    pages: int | None
    audio_seconds: int | None
    release_date: str | None
    publisher: str | None
    language: str | None
    language_code: str | None
    country: str | None
    cover_url: str | None


_BOOKS = """
query ($ids: [Int!]) {
  books(where: {id: {_in: $ids}}) {
    id slug title subtitle description release_date release_year pages
    rating ratings_count users_count users_read_count
    image { url color }
    cached_tags
    book_series { position series { id name } }
    contributions { contribution author { id name } }
  }
}
"""

_SERIES = """
query ($ids: [Int!]) {
  series(where: {id: {_in: $ids}}) {
    id name books_count primary_books_count is_completed
    book_series(order_by: {position: asc}) {
      position featured compilation
      book { id title release_date release_year users_count compilation canonical_id }
    }
  }
}
"""

_EDITION_DETAILS = """
query ($ids: [Int!]) {
  editions(where: {id: {_in: $ids}}) {
    id book_id title subtitle isbn_13 isbn_10 asin pages audio_seconds release_date
    edition_format reading_format { format } language { language code2 }
    publisher { name } country { name } image { url }
  }
}
"""

#: Hardcover's tag groups, and the BookDetails field each one fills.
_TAG_GROUPS = {"Genre": "genres", "Mood": "moods", "Tag": "tags", "Content Warning": "content_warnings"}


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _tags(cached: object) -> dict[str, list[str]]:
    """Read Hardcover's cached_tags: {"Genre": [{"tag": "Fantasy", ...}, ...], ...}."""
    found: dict[str, list[str]] = {field_name: [] for field_name in _TAG_GROUPS.values()}
    if not isinstance(cached, dict):
        return found
    for group, field_name in _TAG_GROUPS.items():
        names = []
        for entry in cached.get(group) or []:
            name = _text(entry.get("tag")) if isinstance(entry, dict) else None
            if name and name.lower() not in {n.lower() for n in names}:
                names.append(name)
        found[field_name] = names[:MAX_TAGS]
    return found


def _book_details(row: dict[str, Any]) -> BookDetails:
    image = row.get("image") or {}
    series = []
    for entry in row.get("book_series") or []:
        info = entry.get("series") or {}
        if _text(info.get("name")):
            position = entry.get("position")
            series.append(
                SeriesEntry(
                    series_id=info.get("id"),
                    name=info["name"].strip(),
                    position=float(position) if position is not None else None,
                )
            )
    contributors = []
    for entry in row.get("contributions") or []:
        person = entry.get("author") or {}
        if _text(person.get("name")):
            contributors.append(
                Contributor(
                    author_id=person.get("id"),
                    name=person["name"].strip(),
                    # Hardcover leaves the role empty for a plain author.
                    role=_text(entry.get("contribution")) or "Author",
                )
            )
    return BookDetails(
        book_id=int(row["id"]),
        slug=_text(row.get("slug")),
        title=_text(row.get("title")) or "",
        subtitle=_text(row.get("subtitle")),
        description=_text(row.get("description")),
        release_date=_text(row.get("release_date")),
        release_year=row.get("release_year"),
        pages=row.get("pages") or None,
        rating=row.get("rating"),
        ratings_count=int(row.get("ratings_count") or 0),
        users_count=int(row.get("users_count") or 0),
        users_read_count=int(row.get("users_read_count") or 0),
        cover_url=_text(image.get("url")),
        cover_color=_text(image.get("color")),
        series=series,
        contributors=contributors,
        **_tags(row.get("cached_tags")),
    )


def _series_details(row: dict[str, Any]) -> SeriesDetails:
    books = []
    for entry in row.get("book_series") or []:
        book = entry.get("book") or {}
        if book.get("id") is None:
            continue
        position = entry.get("position")
        books.append(SeriesBook(
            book_id=int(book["id"]),
            position=float(position) if position is not None else None,
            title=_text(book.get("title")) or "",
            release_date=_text(book.get("release_date")),
            release_year=book.get("release_year"),
            users_count=int(book.get("users_count") or 0),
            featured=bool(entry.get("featured")),
            # Either the entry or the book can say so.
            compilation=bool(entry.get("compilation") or book.get("compilation")),
            canonical_id=book.get("canonical_id"),
        ))
    return SeriesDetails(
        series_id=int(row["id"]),
        name=_text(row.get("name")) or "",
        books_count=row.get("books_count"),
        primary_books_count=row.get("primary_books_count"),
        is_completed=row.get("is_completed"),
        books=books,
    )


def _edition_details(row: dict[str, Any]) -> EditionDetails:
    language = row.get("language") or {}
    return EditionDetails(
        edition_id=int(row["id"]),
        book_id=int(row["book_id"]),
        title=_text(row.get("title")),
        subtitle=_text(row.get("subtitle")),
        isbn13=_text(row.get("isbn_13")),
        isbn10=_text(row.get("isbn_10")),
        asin=_text(row.get("asin")),
        edition_format=_text(row.get("edition_format")),
        reading_format=_text((row.get("reading_format") or {}).get("format")),
        pages=row.get("pages") or None,
        audio_seconds=row.get("audio_seconds") or None,
        release_date=_text(row.get("release_date")),
        publisher=_text((row.get("publisher") or {}).get("name")),
        language=_text(language.get("language")),
        language_code=_text(language.get("code2")),
        country=_text((row.get("country") or {}).get("name")),
        cover_url=_text((row.get("image") or {}).get("url")),
    )


#: Books per page when reading a user's library. Hardcover caps a page;
#: a hundred keeps each request small.
LIBRARY_PAGE = 100

_ME = "query { me { id username } }"

_LIBRARY = """
query ($user: Int!, $limit: Int!, $offset: Int!) {
  user_books(where: {user_id: {_eq: $user}}, order_by: {id: asc}, limit: $limit, offset: $offset) {
    id book_id edition_id status_id rating review_raw review_has_spoilers private_notes
    owned date_added first_started_reading_date last_read_date reviewed_at
    book { title contributions { contribution author { name } } book_series { position series { name } } }
    edition {
      isbn_13 isbn_10 asin pages audio_seconds edition_format release_date
      reading_format { format } language { code2 } publisher { name }
    }
    user_book_reads(order_by: {id: asc}) {
      id started_at finished_at paused_at edition_id progress progress_pages
    }
  }
}
"""

_LISTS = """
query ($user: Int!) {
  lists(where: {user_id: {_eq: $user}}, order_by: {id: asc}) {
    id name ranked list_books { book_id position }
  }
}
"""
