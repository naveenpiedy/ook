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

APP_NAME = "ook"

#: Environment variable that overrides the database location.
DB_PATH_ENV = "OOK_DB"

#: Environment variable holding the Hardcover API token.
HARDCOVER_TOKEN_ENV = "HARDCOVER_API_TOKEN"

#: Environment variable that, when set to a true value, stops the MCP server
#: offering any tool that writes -- whatever each plugin declares.
MCP_READ_ONLY_ENV = "OOK_MCP_READ_ONLY"


#: Local settings file. `python-dotenv` finds it by walking up from the
#: working directory, so it works from anywhere inside a project.
ENV_FILE = ".env"

#: The checkout this module was loaded from, if it was loaded from one:
#: `src/ook/config.py` sits two levels below the project root. An installed
#: wheel has no pyproject.toml there, which is how `checkout_dir` tells.
_CHECKOUT = Path(__file__).resolve().parents[2]

_env_loaded = False


def find_env_file() -> Path | None:
    """Locate the nearest `.env`, searching upwards from the current directory.

    `usecwd=True` matters: without it the search starts from this module's
    own directory, which for an installed package is inside site-packages.
    """
    found = find_dotenv(ENV_FILE, usecwd=True)
    return Path(found) if found else None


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


def output_dir() -> Path:
    """Where files made over MCP are written, such as built lists.

    An agent's relative path is resolved here, never against the working
    directory: a chat client starts the server wherever it likes.
    """
    return data_dir() / "output"


def mcp_read_only() -> bool:
    """Whether ``OOK_MCP_READ_ONLY`` asks for a read-only MCP server."""
    _ensure_env_loaded()
    return os.environ.get(MCP_READ_ONLY_ENV, "").strip().lower() in {"1", "true", "yes", "on"}
