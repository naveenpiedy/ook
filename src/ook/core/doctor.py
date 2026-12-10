"""Checking that ook is set up, and saying what to do next.

`ook doctor` is the first thing to run when something is not working, and
the thing to paste into a bug report, so every check here keeps two
promises:

* **It changes nothing.** No library is created where there is none, no
  folder is made, and no request leaves the machine unless asked for with
  ``online``. (Opening a library does upgrade an old one, as every command
  does; a library is never opened that is not already there.)
* **It never reveals the token.** A check says whether one is set and, when
  online, whose account it belongs to -- never the token itself.

Each check is a :class:`Check` with a status and, unless all is well, the
one thing to do about it. A failed check is something that stops ook
working; a warning is something it works without, but less well.
"""

from __future__ import annotations

import importlib.util
import os
import platform
from pathlib import Path
from typing import Literal

import duckdb

from ook import __version__, config
from ook.core import db, migrations, registry
from ook.core.errors import OokError
from ook.core.results import Result

Status = Literal["ok", "warn", "fail", "info"]


class Check(Result):
    """One thing checked, and what it found."""

    area: str
    """What was checked: versions, settings, library, output, hardcover, pipeline, mcp or plugins."""

    status: Status
    """ok, warn (works, but less well), fail (stops ook working) or info."""

    detail: str
    """What was found."""

    fix: str | None = None
    """What to do about it, when there is something to do."""


class Diagnosis(Result):
    """Whether ook is set up and ready, check by check."""

    checks: list[Check]
    """Every check, in the order a problem is best fixed in."""

    failed: int
    """How many checks failed: something that stops ook working."""

    warnings: int
    """How many checks warned: something ook works without, but less well."""

    @property
    def exit_code(self) -> int:
        """1 when any check failed, so a script can tell; warnings alone are 0."""
        return 1 if self.failed else 0


def diagnose(online: bool = False) -> Diagnosis:
    """Run every check, in the order a problem is best fixed in.

    Args:
        online: Also ask Hardcover whose token it is, one request.
    """
    checks = [
        _versions(),
        *_settings(),
        *_library_and_pipeline(),
        _output_folder(),
        _hardcover(online),
        _mcp(),
        *_plugins(),
    ]
    return Diagnosis(
        checks=checks,
        failed=sum(check.status == "fail" for check in checks),
        warnings=sum(check.status == "warn" for check in checks),
    )


# ------------------------------------------------------------------ checks

def _versions() -> Check:
    return Check(
        area="versions",
        status="info",
        detail=(
            f"ook {__version__}, Python {platform.python_version()}, DuckDB {duckdb.__version__}, "
            f"{platform.system()} {platform.release()}"
        ),
    )


def _settings() -> list[Check]:
    found = config.find_env_file()
    checks = [
        Check(area="settings", status="ok", detail=f"Settings read from {found}.")
        if found
        else Check(
            area="settings",
            status="info",
            detail="No .env file found; settings come from the environment alone.",
            fix=f"To keep settings in a file, copy .env.example to {_env_home() / config.ENV_FILE}.",
        )
    ]
    for name, read in ((config.RATING_PRIORITY_ENV, config.rating_priority),
                       (config.SOURCE_PRIORITY_ENV, config.source_priority)):
        try:
            order = read()
        except config.ConfigError as exc:
            checks.append(Check(area="settings", status="fail", detail=str(exc),
                                fix=f"Correct {name}, then run ook merge."))
        else:
            checks.append(Check(area="settings", status="ok", detail=f"{name}: {', '.join(order)}."))
    return checks


def _library_and_pipeline() -> list[Check]:
    """The library's file and schema, then what is left to do in it.

    An open connection -- the MCP server's, or one named with ``--db`` --
    is the library to check. Otherwise it is the configured path, opened
    only if the file is there: a check must not create the library it is
    checking for.
    """
    path = db.database_path()
    if path is None:
        path = config.db_path()
        if not path.exists():
            return [Check(
                area="library", status="warn", detail=f"No library yet at {path}.",
                fix="Export from Goodreads, StoryGraph or Hardcover, then: ook ingest <folder-of-exports>",
            )]
    try:
        conn = db.get_connection()
    except OokError as exc:
        return [Check(area="library", status="fail", detail=f"{path} will not open: {exc}",
                      fix="See 'The library will not open' in docs/troubleshooting.md.")]

    version = db.schema_version(conn)
    state = db.library_state()
    checks = [Check(
        area="library", status="ok",
        detail=f"{path}: schema version {version} of {migrations.latest()}, {_STATES[state]}.",
    )]
    if state == "empty":
        checks.append(Check(
            area="pipeline", status="warn", detail="Nothing imported yet.",
            fix="Export from Goodreads, StoryGraph or Hardcover, then: ook ingest <folder-of-exports>",
        ))
        return checks
    return checks + _pipeline()


_STATES = {
    "empty": "nothing imported yet",
    "staged": "imported but not merged",
    "ready": "merged",
}


def _pipeline() -> list[Check]:
    checks = [
        Check(area="pipeline", status="info",
              detail=f"{row['source']}: {row['file_name']}, {row['rows']} rows, imported {row['imported']}.")
        for row in db.query(
            """
            SELECT source, file_name, rows, strftime(imported_at, '%Y-%m-%d') AS imported
            FROM imports
            ORDER BY list_position(['goodreads', 'storygraph', 'hardcover'], source)
            """
        )
    ]
    rows = db.query(
        """
        SELECT count(*) FILTER (method = 'pending')   AS pending,
               count(*) FILTER (method = 'not_found') AS not_found
        FROM book_identity
        """
    )[0]
    if rows["pending"]:
        checks.append(Check(
            area="pipeline", status="warn",
            detail=f"{rows['pending']} imported rows have not been looked up on Hardcover.",
            fix="ook resolve",
        ))
    if rows["not_found"]:
        checks.append(Check(
            area="pipeline", status="info",
            detail=f"{rows['not_found']} rows could not be placed on a Hardcover book; they are matched by title.",
            fix="See 'Rows left unplaced' in docs/troubleshooting.md.",
        ))
    bare = db.query("SELECT count(*) AS n FROM books WHERE metadata_source = 'sites'")[0]["n"]
    if bare:
        checks.append(Check(
            area="pipeline", status="warn",
            detail=f"{bare} books have no Hardcover metadata: no cover, genres, moods or series.",
            fix="ook enrich" if not rows["pending"] else "ook resolve, then ook enrich",
        ))
    if not rows["pending"] and not bare and db.library_state() == "ready":
        checks.append(Check(area="pipeline", status="ok", detail="Every row looked up and every book enriched."))
    elif db.library_state() == "staged":
        checks.append(Check(area="pipeline", status="warn", detail="Imported, but not merged into books yet.",
                            fix="ook merge"))
    return checks


def _output_folder() -> Check:
    """Whether pages and exports can be written, without making the folder."""
    folder = config.output_dir()
    existing = next((p for p in (folder, *folder.parents) if p.exists()), None)
    if existing is not None and os.access(existing, os.W_OK):
        made = "" if existing == folder else " (made on first use)"
        return Check(area="output", status="ok", detail=f"Pages and exports go to {folder}{made}.")
    return Check(
        area="output", status="fail", detail=f"Cannot write to {folder}.",
        fix=f"Make {existing or folder} writable, or keep the library somewhere you can write with OOK_DB.",
    )


def _hardcover(online: bool) -> Check:
    if not config.hardcover_token():
        return Check(
            area="hardcover", status="warn",
            detail="No Hardcover API token: resolve, enrich and sync cannot run.",
            fix=(f"Copy the token from your Hardcover account's API settings page into "
                 f"{_env_home() / config.ENV_FILE} as {config.HARDCOVER_TOKEN_ENV}=..."),
        )
    if not online:
        return Check(area="hardcover", status="ok",
                     detail="A token is set (not tried; ook doctor --online asks Hardcover).")

    from ook.core.hardcover import HardcoverClient  # only when asked: it is the network

    try:
        _, username = HardcoverClient().me()
    except OokError as exc:
        return Check(area="hardcover", status="fail", detail=str(exc),
                     fix="Copy a fresh token from your Hardcover account's API settings page.")
    return Check(area="hardcover", status="ok",
                 detail=f"Hardcover accepts the token, as {username or 'an account with no username'}.")


def _mcp() -> Check:
    if importlib.util.find_spec("fastmcp") is not None:
        return Check(area="mcp", status="ok", detail="The MCP server's dependencies are installed: ook-mcp can run.")
    return Check(
        area="mcp", status="info",
        detail="The MCP server's optional dependencies are not installed: ook-mcp cannot run.",
        fix='Only needed for an AI assistant: uv tool install "ook[mcp] @ git+https://github.com/naveenpiedy/ook", '
            "or uv sync --extra mcp in a checkout.",
    )


def _plugins() -> list[Check]:
    checks = [
        Check(area="plugins", status="warn", detail=f"{registry.PLUGIN_PATH_ENV} names {folder}, which is not a folder.",
              fix=f"Correct or remove it in {registry.PLUGIN_PATH_ENV}.")
        for folder in _plugin_folders()
        if not folder.is_dir()
    ]
    checks += [
        Check(area="plugins", status="fail", detail=f"A plugin did not load: {failure}",
              fix="Fix or remove that plugin file.")
        for failure in registry.load_failures()
    ]
    return checks


def _plugin_folders() -> list[Path]:
    raw = os.environ.get(registry.PLUGIN_PATH_ENV, "")
    return [Path(entry.strip()).expanduser() for entry in raw.split(os.pathsep) if entry.strip()]


def _env_home() -> Path:
    """Where a .env is found when none is nearer: the checkout, or beside the library."""
    return config.checkout_dir() or config.data_dir()
