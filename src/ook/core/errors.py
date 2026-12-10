"""Exceptions shared by plugins and translated by each frontend.

Plugins raise these instead of returning sentinel values, so that a single
function body reads naturally from Python, prints a clean message in the CLI,
and becomes a proper tool error over MCP.
"""

from __future__ import annotations


class OokError(Exception):
    """Base class for every error this package raises deliberately."""


class NoResultError(OokError):
    """A query ran fine but nothing matched the given filters."""


class EmptyDatabaseError(OokError):
    """The database has nothing imported yet -- ingestion has not been run."""


class NoDatabaseError(OokError):
    """An explicitly named database file does not exist."""


class DatabaseBusyError(OokError):
    """Another process holds the database file's lock."""


class NotALibraryError(OokError):
    """The file named as the library is not a DuckDB database at all."""


class DatabaseRecoveryError(OokError):
    """The database's write-ahead log cannot be replayed, so it will not open."""


class MissingArgumentError(OokError):
    """An optional argument turns out to be needed, given the others.

    `trends(by="month")` needs a year, but `year` cannot simply be required:
    by year it means something else. The message is written for an agent,
    which passes the argument and calls again. The CLI asks the person at the
    terminal instead, using `question`, and runs the command again with the
    answer.
    """

    def __init__(self, message: str, *, argument: str, question: str):
        super().__init__(message)
        self.argument = argument
        self.question = question
