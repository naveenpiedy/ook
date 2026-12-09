"""The Hardcover and Open Library clients, against a scripted session.

No request leaves the machine: a fake requests session plays back canned
responses, and sleeping is recorded rather than done.
"""

from __future__ import annotations

import json

import pytest
import requests

from ook import config
from ook.core.hardcover import HardcoverClient, HardcoverError, MissingTokenError
from ook.core.http import PoliteSession, ServiceUnavailableError
from ook.core.openlibrary import OpenLibraryClient, OpenLibraryError


class FakeResponse:
    def __init__(self, status: int = 200, body: object = None, headers: dict | None = None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}

    def json(self):
        if isinstance(self._body, str):
            return json.loads(self._body)
        return self._body


class ScriptedSession:
    """Answers each request with the next scripted response, or raises it."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls: list[dict] = []

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


class Clock:
    """A clock that only moves when the code under test sleeps."""

    def __init__(self):
        self.now = 0.0
        self.slept: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds

    def __call__(self) -> float:
        return self.now


def polite(*script, min_interval: float = 1.0):
    clock = Clock()
    session = PoliteSession(
        "Test", min_interval=min_interval, max_retries=2,
        session=ScriptedSession(*script), sleep=clock.sleep, clock=clock,
    )
    return session, clock


def ok(data: dict) -> FakeResponse:
    return FakeResponse(200, {"data": data})


# ------------------------------------------------------------------ pacing and retries

def test_requests_are_spaced_by_the_minimum_interval():
    session, clock = polite(FakeResponse(200, {}), FakeResponse(200, {}))
    session.request("GET", "https://example.test")
    session.request("GET", "https://example.test")
    assert clock.slept == [1.0]


def test_rate_limiting_is_waited_out_using_retry_after():
    session, clock = polite(FakeResponse(429, {}, {"retry-after": "7"}), FakeResponse(200, {}))
    assert session.request("GET", "https://example.test").status_code == 200
    assert 7.0 in clock.slept
    assert session.requests_made == 2


def test_server_errors_and_dropped_connections_are_retried():
    session, _ = polite(
        FakeResponse(502), requests.ConnectionError("reset"), FakeResponse(200, {})
    )
    assert session.request("GET", "https://example.test").status_code == 200


def test_giving_up_says_what_kept_failing_and_that_progress_is_kept():
    session, _ = polite(FakeResponse(503), FakeResponse(503), FakeResponse(503))
    with pytest.raises(ServiceUnavailableError, match="HTTP 503.*saved"):
        session.request("GET", "https://example.test")


def test_a_client_error_is_returned_not_retried():
    session, _ = polite(FakeResponse(404))
    assert session.request("GET", "https://example.test").status_code == 404
    assert session.requests_made == 1


def test_every_request_says_what_is_calling():
    session, _ = polite(FakeResponse(200, {}))
    session.request("GET", "https://example.test")
    assert session.session.calls[0]["headers"]["user-agent"].startswith("ook/")


# ------------------------------------------------------------------ Hardcover

def hardcover(*script) -> HardcoverClient:
    session, _ = polite(*script)
    return HardcoverClient("tok", session=session)


def test_a_missing_token_says_where_to_put_it(monkeypatch):
    monkeypatch.setattr(config, "hardcover_token", lambda: None)
    with pytest.raises(MissingTokenError, match="HARDCOVER_API_TOKEN"):
        HardcoverClient()


@pytest.mark.parametrize("token", ["tok", "Bearer tok", "  bearer tok "])
def test_the_token_is_sent_as_a_bearer_token_however_it_was_pasted(token):
    session, _ = polite(ok({"editions": []}))
    HardcoverClient(token, session=session).editions_by_isbn(["9780552131063"], [])
    assert session.session.calls[0]["headers"]["authorization"].lower() == "bearer tok"


def test_editions_are_found_by_either_isbn():
    client = hardcover(ok({"editions": [
        {"id": 9, "book_id": 100157, "isbn_13": "9780061807701", "isbn_10": "0061807702", "title": "Hogfather"},
    ]}))
    editions = client.editions_by_isbn(["9780061807701"], ["0061807702"])
    assert [(e.edition_id, e.book_id, e.isbn13) for e in editions] == [(9, 100157, "9780061807701")]
    sent = client.session.session.calls[0]["json"]["variables"]
    assert sent == {"isbn13": ["9780061807701"], "isbn10": ["0061807702"]}


def test_isbns_are_asked_in_batches(monkeypatch):
    from ook.core import hardcover as module

    monkeypatch.setattr(module, "ISBN_BATCH", 2)
    client = hardcover(ok({"editions": []}), ok({"editions": []}))
    client.editions_by_isbn(["1111111111111", "2222222222222", "3333333333333"], [])
    assert client.requests_made == 2


def test_search_hits_are_read_from_the_documents():
    client = hardcover(ok({"search": {"results": {"hits": [
        {"document": {"id": 825221, "title": "Funny Story", "author_names": ["Emily Henry"],
                      "alternative_titles": ["Une histoire drôle"], "release_year": 2024,
                      "users_count": 2520}},
        {"document": {"title": "No id, so skipped"}},
    ]}}}))
    hits = client.search_books("Funny Story Emily Henry")
    assert [(h.book_id, h.title, h.author_names, h.users_count) for h in hits] == [
        (825221, "Funny Story", ["Emily Henry"], 2520)
    ]


def test_a_rejected_token_says_to_fetch_a_fresh_one():
    with pytest.raises(HardcoverError, match="fresh"):
        hardcover(FakeResponse(401, {})).editions_by_isbn(["9780552131063"], [])


def test_graphql_errors_are_raised_never_read_as_found_nothing():
    """A failed lookup recorded as "not on Hardcover" would be permanent."""
    client = hardcover(FakeResponse(200, {"errors": [{"message": "field 'editons' not found"}]}))
    with pytest.raises(HardcoverError, match="editons"):
        client.editions_by_isbn(["9780552131063"], [])


def test_an_expired_token_reported_inside_graphql_is_explained():
    client = hardcover(FakeResponse(200, {"errors": [{"message": "Could not verify JWT"}]}))
    with pytest.raises(HardcoverError, match="rejected the API token"):
        client.search_books("Mort")


def test_a_non_json_answer_is_an_error():
    with pytest.raises(HardcoverError, match="not JSON"):
        hardcover(FakeResponse(200, "<html>")).search_books("Mort")


# ------------------------------------------------------------------ Open Library

def test_open_library_works_carry_their_id_and_isbns():
    session, _ = polite(FakeResponse(200, {"docs": [
        {"key": "/works/OL453662W", "title": "Hogfather", "author_name": ["Terry Pratchett"],
         "isbn": ["006227628X", "9780575085923"], "first_publish_year": 1996},
        {"key": "/books/OL1M", "title": "An edition, not a work"},
    ]}))
    works = OpenLibraryClient(session=session).search("Hogfather", "Terry Pratchett")
    assert [(w.work_id, w.isbns, w.first_publish_year) for w in works] == [
        ("OL453662W", ["006227628X", "9780575085923"], 1996)
    ]
    params = session.session.calls[0]["params"]
    assert (params["title"], params["author"]) == ("Hogfather", "Terry Pratchett")


def test_open_library_search_without_an_author_leaves_it_out():
    session, _ = polite(FakeResponse(200, {"docs": []}))
    OpenLibraryClient(session=session).search("Hogfather", None)
    assert "author" not in session.session.calls[0]["params"]


def test_open_library_errors_are_raised():
    session, _ = polite(FakeResponse(400, {}))
    with pytest.raises(OpenLibraryError, match="400"):
        OpenLibraryClient(session=session).search("x", None)
