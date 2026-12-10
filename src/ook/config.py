"""Runtime configuration.

Everything user-specific lives here so that no other module needs to know
where files are on disk. A user's library is a single DuckDB file; one user
per database, but any user can run this on their own machine.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

from ook.core.errors import OokError

APP_NAME = "ook"

#: Environment variable that overrides the database location.
DB_PATH_ENV = "OOK_DB"

#: Environment variable holding the Hardcover API token.
HARDCOVER_TOKEN_ENV = "HARDCOVER_API_TOKEN"

#: Environment variable that, when set to a true value, stops the MCP server
#: offering any tool that writes -- whatever each plugin declares.
MCP_READ_ONLY_ENV = "OOK_MCP_READ_ONLY"

#: The sites, in the order used when nothing says otherwise.
SITES: tuple[str, ...] = ("storygraph", "hardcover", "goodreads")

#: Which site to believe about a read's edition when the sites disagree and
#: no two of them agree. Comma-separated, most trusted first.
SOURCE_PRIORITY_ENV = "OOK_SOURCE_PRIORITY"

#: Which site's rating to use, most trusted first. A site with no rating
#: for a book is skipped. Separate from the source priority because the
#: site you rate on most carefully need not be the one whose editions are
#: most accurate.
RATING_PRIORITY_ENV = "OOK_RATING_PRIORITY"


#: Local settings file. `python-dotenv` finds it by walking up from the
#: working directory, so it works from anywhere inside a project.
ENV_FILE = ".env"

#: The checkout this module was loaded from, if it was loaded from one:
#: `src/ook/config.py` sits two levels below the project root. An installed
#: wheel has no pyproject.toml there, which is how `checkout_dir` tells.
_CHECKOUT = Path(__file__).resolve().parents[2]

_env_loaded = False


def find_env_file() -> Path | None:
    """Locate the `.env` to read.

    The nearest one searching upwards from the current directory, so a
    project's own settings win wherever ook is run from inside it. Failing
    that, the one in the checkout ook runs from, or -- installed as a
    package, with no checkout -- the one in the per-user data folder beside
    the library: run from anywhere else, ook still finds its token and
    priorities rather than quietly merging with the defaults.

    `usecwd=True` matters: without it the search starts from this module's
    own directory, which for an installed package is inside site-packages.
    """
    found = find_dotenv(ENV_FILE, usecwd=True)
    if found:
        return Path(found)
    home = checkout_dir() or data_dir()
    if (home / ENV_FILE).is_file():
        return home / ENV_FILE
    return None


def load_env_file(path: Path | None = None, override: bool = False) -> bool:
    """Load a `.env` into the environment.

    The real environment wins unless `override` is set, so an explicitly
    exported variable is never silently replaced by a stale file.
    """
    path = path or find_env_file()
    if path is None:
        return False
    return load_dotenv(path, override=override)


def _ensure_env_loaded() -> None:
    """Load the `.env` once, on first use rather than at import."""
    global _env_loaded
    if not _env_loaded:
        _env_loaded = True
        load_env_file()


def checkout_dir() -> Path | None:
    """The source checkout ook is running from, or None if it was installed."""
    return _CHECKOUT if (_CHECKOUT / "pyproject.toml").is_file() else None


def data_dir() -> Path:
    """Return the directory where this app keeps its files.

    Run from a checkout, that is the checkout's own `data/` folder, which is
    gitignored: the library sits beside the code that reads it. Installed as
    a package, there is no such folder, so each platform's per-user data
    directory is used instead, never the current working directory, so the
    tool behaves the same wherever it is started from.
    """
    checkout = checkout_dir()
    if checkout is not None:
        return checkout / "data"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / APP_NAME


def db_path() -> Path:
    """Resolve the DuckDB file path, honouring ``OOK_DB``."""
    _ensure_env_loaded()
    override = os.environ.get(DB_PATH_ENV)
    if override:
        return Path(override).expanduser()
    return data_dir() / "ook.duckdb"


def hardcover_token() -> str | None:
    """Return the Hardcover API token, or ``None`` if it is not configured."""
    _ensure_env_loaded()
    return os.environ.get(HARDCOVER_TOKEN_ENV) or None


class ConfigError(OokError):
    """A setting holds a value that cannot be used."""


def source_priority() -> tuple[str, ...]:
    """Sites in the order to trust them about a read's edition."""
    return _priority(SOURCE_PRIORITY_ENV)


def rating_priority() -> tuple[str, ...]:
    """Sites in the order to take your rating from."""
    return _priority(RATING_PRIORITY_ENV)


def _priority(name: str) -> tuple[str, ...]:
    """Read a site order from the environment.

    Sites left out go after the ones named, in the default order, so
    ``storygraph`` alone means StoryGraph first and the rest as usual.

    Raises:
        ConfigError: If a name is not one of the three sites, or repeats.
    """
    _ensure_env_loaded()
    raw = os.environ.get(name, "")
    named = [part.strip().lower() for part in raw.split(",") if part.strip()]
    unknown = [site for site in named if site not in SITES]
    if unknown:
        raise ConfigError(
            f"{name} names {', '.join(repr(site) for site in unknown)}, which "
            f"{'is not a site' if len(unknown) == 1 else 'are not sites'} ook "
            f"knows. Use some of: {', '.join(SITES)}, separated by commas."
        )
    if len(set(named)) != len(named):
        raise ConfigError(f"{name} names a site more than once: {raw!r}.")
    return tuple(named) + tuple(site for site in SITES if site not in named)


def output_dir(database: Path | None = None) -> Path:
    """Where files ook makes are written: the `output` folder beside the library.

    Beside the library rather than in a fixed place, so a library kept
    elsewhere -- through ``OOK_DB`` or ``--db`` -- keeps its pages and
    exports with it. Over MCP, an agent's relative path is resolved here,
    never against the working directory: a chat client starts the server
    wherever it likes.

    Args:
        database: The library the files belong to. Defaults to the one the
            open connection points at, else :func:`db_path`.
    """
    if database is None:
        from ook.core import db  # db imports this module, so not at the top

        database = db.database_path()
    if database is None or str(database) == ":memory:":
        database = db_path()
    return Path(database).parent / "output"


def mcp_read_only() -> bool:
    """Whether ``OOK_MCP_READ_ONLY`` asks for a read-only MCP server."""
    _ensure_env_loaded()
    return os.environ.get(MCP_READ_ONLY_ENV, "").strip().lower() in {"1", "true", "yes", "on"}
