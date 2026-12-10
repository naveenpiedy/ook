"""Polite HTTP: pacing, and retrying what deserves a retry.

Hardcover and Open Library are both free services run by small teams, and
both say so in their limits. Every request either makes goes through
:class:`PoliteSession`, which keeps a minimum gap between requests and
retries only what is worth retrying -- rate limiting, server errors and
dropped connections. Anything else is the caller's to interpret.

Sleeping and the clock are injectable so tests can drive the retries
without waiting for them.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import requests

from ook import __version__
from ook.core.errors import OokError

#: Identifies ook to the services it calls, as both ask clients to, with
#: where to find out more. Generic on purpose: it names the tool, not the
#: person running it.
USER_AGENT = f"ook/{__version__} (+https://github.com/naveenpiedy/ook)"

#: Statuses worth another try: rate limited, or the server having a bad
#: moment. Everything else is an answer, even when it is an unwelcome one.
RETRYABLE = frozenset({429, 500, 502, 503, 504})


class ServiceUnavailableError(OokError):
    """A service kept failing, or kept rate limiting, after every retry."""


class PoliteSession:
    """A requests session that paces itself and retries transient failures."""

    def __init__(
        self,
        service: str,
        *,
        min_interval: float = 1.0,
        max_retries: int = 4,
        timeout: float = 30.0,
        session: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.service = service
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.timeout = timeout
        self.session = session if session is not None else requests.Session()
        self.sleep = sleep
        self.clock = clock
        self.requests_made = 0
        self._last: float | None = None

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        """Send a request, waiting and retrying as the service needs.

        Returns:
            The first response that is not worth retrying -- which may still
            be an error status, such as 401 or 404, for the caller to judge.

        Raises:
            ServiceUnavailableError: If every attempt was rate limited, failed
                on the server, or could not connect.
        """
        headers = {"user-agent": USER_AGENT, **kwargs.pop("headers", {})}
        problem = "no attempt was made"
        for attempt in range(self.max_retries + 1):
            self._pace()
            try:
                response = self.session.request(
                    method, url, headers=headers, timeout=self.timeout, **kwargs
                )
            except (requests.ConnectionError, requests.Timeout) as error:
                problem = f"could not connect ({type(error).__name__})"
                self.sleep(self._backoff(attempt))
                continue
            finally:
                self.requests_made += 1
                self._last = self.clock()

            if response.status_code not in RETRYABLE:
                return response
            problem = f"HTTP {response.status_code}"
            self.sleep(self._retry_after(response) or self._backoff(attempt))

        raise ServiceUnavailableError(
            f"{self.service} did not answer after {self.max_retries + 1} attempts "
            f"(last: {problem}). Everything done so far is saved; run the "
            f"command again later to carry on."
        )

    def _pace(self) -> None:
        if self._last is None:
            return
        waited = self.clock() - self._last
        if waited < self.min_interval:
            self.sleep(self.min_interval - waited)

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(60.0, 2.0 * 2**attempt)

    @staticmethod
    def _retry_after(response: requests.Response) -> float | None:
        value = response.headers.get("retry-after")
        try:
            return min(120.0, float(value)) if value else None
        except ValueError:
            return None  # an HTTP date; the backoff is close enough
