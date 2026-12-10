"""Configuration, and reading a local .env.

Parsing is python-dotenv's job; what is tested here is the wiring around it,
because without that wiring a token in .env looks like it should work and
silently does nothing -- the accessors read os.environ, and nothing had
populated it.
"""

from __future__ import annotations

import pytest

from ook import config


@pytest.fixture(autouse=True)
def fresh_env(monkeypatch):
    """Forget any .env already loaded, and keep tests off the real one."""
    monkeypatch.setattr(config, "_env_loaded", False)
    for name in (config.HARDCOVER_TOKEN_ENV, config.DB_PATH_ENV):
        monkeypatch.delenv(name, raising=False)
    yield
    monkeypatch.setattr(config, "_env_loaded", False)


# ------------------------------------------------------------------ loading

def test_loads_into_the_environment(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text('HARDCOVER_API_TOKEN="tok"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert config.hardcover_token() == "tok"


def test_the_real_environment_wins(tmp_path, monkeypatch):
    """An exported variable must not be replaced by a stale file."""
    env = tmp_path / ".env"
    env.write_text("HARDCOVER_API_TOKEN=from-file\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HARDCOVER_API_TOKEN", "from-environment")

    assert config.hardcover_token() == "from-environment"


def test_override_is_available_when_wanted(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("HARDCOVER_API_TOKEN=from-file\n", encoding="utf-8")
    monkeypatch.setenv("HARDCOVER_API_TOKEN", "from-environment")

    config.load_env_file(env, override=True)
    assert config.hardcover_token() == "from-file"


def test_found_from_a_subdirectory(tmp_path, monkeypatch):
    """Running from anywhere inside the project should still find it."""
    (tmp_path / ".env").write_text("HARDCOVER_API_TOKEN=tok\n", encoding="utf-8")
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)

    assert config.find_env_file() == tmp_path / ".env"
    assert config.hardcover_token() == "tok"


def test_no_env_file_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "_CHECKOUT", tmp_path)  # and no checkout .env either
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path / "data")  # nor a per-user one
    assert config.load_env_file() is False
    assert config.hardcover_token() is None


def test_the_file_is_read_only_once(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("HARDCOVER_API_TOKEN=first\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert config.hardcover_token() == "first"
    env.write_text("HARDCOVER_API_TOKEN=second\n", encoding="utf-8")
    assert config.hardcover_token() == "first", "should not re-read on every access"


# -------------------------------------------------------------------- paths

def test_database_path_honours_an_override(tmp_path, monkeypatch):
    monkeypatch.setenv(config.DB_PATH_ENV, str(tmp_path / "custom.duckdb"))
    assert config.db_path() == tmp_path / "custom.duckdb"


def test_database_path_defaults_to_the_checkouts_data_folder(monkeypatch):
    """Run from a checkout, the library sits beside the code, in data/."""
    monkeypatch.delenv(config.DB_PATH_ENV, raising=False)
    checkout = config.checkout_dir()
    assert checkout is not None and (checkout / "pyproject.toml").is_file()
    assert config.db_path() == checkout / "data" / "ook.duckdb"


def test_database_path_falls_back_to_a_per_user_directory_when_installed(tmp_path, monkeypatch):
    """An installed package has no checkout, so a per-user directory is used."""
    monkeypatch.delenv(config.DB_PATH_ENV, raising=False)
    monkeypatch.setattr(config, "_CHECKOUT", tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "local"))
    assert config.checkout_dir() is None
    assert config.db_path().parent.name == config.APP_NAME
    assert config.db_path().name == "ook.duckdb"


def test_installed_the_env_beside_the_library_is_used(tmp_path, monkeypatch):
    """Installed as a tool there is no checkout, so the per-user data folder
    holds the .env, as it holds the library."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setattr(config, "_CHECKOUT", tmp_path / "site-packages")
    data = tmp_path / "data"
    data.mkdir()
    (data / ".env").write_text("HARDCOVER_API_TOKEN=installed\n", encoding="utf-8")
    monkeypatch.setattr(config, "data_dir", lambda: data)

    assert config.find_env_file() == data / ".env"


def test_the_output_folder_sits_beside_the_library(tmp_path, monkeypatch):
    """A library kept elsewhere keeps its pages and exports with it."""
    monkeypatch.setenv(config.DB_PATH_ENV, str(tmp_path / "books" / "mine.duckdb"))
    assert config.output_dir() == tmp_path / "books" / "output"
    assert config.output_dir(tmp_path / "other" / "x.duckdb") == tmp_path / "other" / "output"


# ------------------------------------------------------------------ site priorities

def test_priorities_default_to_storygraph_hardcover_goodreads(monkeypatch):
    monkeypatch.setattr(config, "_env_loaded", True)
    assert config.source_priority() == ("storygraph", "hardcover", "goodreads")
    assert config.rating_priority() == ("storygraph", "hardcover", "goodreads")


def test_the_two_priorities_are_separate(monkeypatch):
    monkeypatch.setattr(config, "_env_loaded", True)
    monkeypatch.setenv(config.SOURCE_PRIORITY_ENV, "goodreads,storygraph,hardcover")
    monkeypatch.setenv(config.RATING_PRIORITY_ENV, "storygraph,hardcover,goodreads")
    assert config.source_priority() == ("goodreads", "storygraph", "hardcover")
    assert config.rating_priority() == ("storygraph", "hardcover", "goodreads")


def test_sites_left_out_follow_in_the_default_order(monkeypatch):
    monkeypatch.setattr(config, "_env_loaded", True)
    monkeypatch.setenv(config.RATING_PRIORITY_ENV, " Goodreads ")
    assert config.rating_priority() == ("goodreads", "storygraph", "hardcover")


def test_an_unknown_site_is_refused_with_the_known_ones(monkeypatch):
    monkeypatch.setattr(config, "_env_loaded", True)
    monkeypatch.setenv(config.SOURCE_PRIORITY_ENV, "storygraf,hardcover")
    with pytest.raises(config.ConfigError, match="'storygraf'.*goodreads"):
        config.source_priority()


def test_a_repeated_site_is_refused(monkeypatch):
    monkeypatch.setattr(config, "_env_loaded", True)
    monkeypatch.setenv(config.RATING_PRIORITY_ENV, "hardcover,hardcover")
    with pytest.raises(config.ConfigError, match="more than once"):
        config.rating_priority()


def test_run_from_elsewhere_the_checkouts_env_is_used(tmp_path, monkeypatch):
    """Installed as a tool and run from the home folder, ook must still find
    its token and priorities, not merge quietly with the defaults."""
    checkout = tmp_path / "ook"
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text("[project]\nname = 'ook'\n", encoding="utf-8")
    (checkout / ".env").write_text("OOK_SOURCE_PRIORITY=goodreads\n", encoding="utf-8")
    elsewhere = tmp_path / "home"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setattr(config, "_CHECKOUT", checkout)

    assert config.find_env_file() == checkout / ".env"
    assert config.source_priority()[0] == "goodreads"


def test_a_nearer_env_wins_over_the_checkouts(tmp_path, monkeypatch):
    checkout = tmp_path / "ook"
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text("[project]\nname = 'ook'\n", encoding="utf-8")
    (checkout / ".env").write_text("OOK_SOURCE_PRIORITY=goodreads\n", encoding="utf-8")
    project = tmp_path / "elsewhere"
    project.mkdir()
    (project / ".env").write_text("OOK_SOURCE_PRIORITY=hardcover\n", encoding="utf-8")
    monkeypatch.chdir(project)
    monkeypatch.setattr(config, "_CHECKOUT", checkout)

    assert config.find_env_file() == project / ".env"
