"""ook doctor: each check finds what it should, and changes nothing."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from ook import config
from ook.cli import build_app
from ook.core import db, doctor
from ook.core.hardcover import HardcoverClient, HardcoverError

runner = CliRunner(env={"COLUMNS": "200"})
TOKEN = "secret-token-do-not-print"


def checks(diagnosis, area: str) -> list[doctor.Check]:
    return [check for check in diagnosis.checks if check.area == area]


def statuses(diagnosis, area: str) -> list[str]:
    return [check.status for check in checks(diagnosis, area)]


@pytest.fixture
def nowhere(tmp_path, monkeypatch):
    """No library open, and the configured one not there."""
    db.close_connection()
    path = tmp_path / "lib" / "ook.duckdb"
    monkeypatch.setenv(config.DB_PATH_ENV, str(path))
    yield path
    db.close_connection()


# --------------------------------------------------------------- the library

def test_a_missing_library_is_a_warning_and_is_not_created(nowhere):
    diagnosis = doctor.diagnose()
    assert statuses(diagnosis, "library") == ["warn"]
    assert "ook ingest" in checks(diagnosis, "library")[0].fix
    assert not nowhere.exists() and not nowhere.parent.exists()
    assert not (nowhere.parent / "output").exists()


def test_a_file_that_is_not_a_library_fails(nowhere):
    nowhere.parent.mkdir()
    nowhere.write_text("not a database", encoding="utf-8")
    diagnosis = doctor.diagnose()
    [library] = checks(diagnosis, "library")
    assert library.status == "fail"
    assert "not a DuckDB database" in library.detail
    assert diagnosis.exit_code == 1


def test_an_empty_library_says_to_import(empty_conn):
    diagnosis = doctor.diagnose()
    assert statuses(diagnosis, "library") == ["ok"]
    assert "nothing imported yet" in checks(diagnosis, "library")[0].detail
    assert [c.fix for c in checks(diagnosis, "pipeline")] == [
        "Export from Goodreads, StoryGraph or Hardcover, then: ook ingest <folder-of-exports>"
    ]


def test_an_imported_library_lists_each_file_and_what_is_left(conn):
    diagnosis = doctor.diagnose()
    details = [c.detail for c in checks(diagnosis, "pipeline")]
    assert any(d.startswith("goodreads: goodreads_library_export.csv, 5 rows") for d in details)
    assert any(d.startswith("storygraph:") for d in details) and any(d.startswith("hardcover:") for d in details)
    # Nothing looked up yet, and nothing merged.
    fixes = [c.fix for c in checks(diagnosis, "pipeline") if c.status == "warn"]
    assert "ook resolve" in fixes and "ook merge" in fixes


def test_the_schema_version_is_reported(empty_conn):
    from ook.core import migrations

    [library] = checks(doctor.diagnose(), "library")
    assert f"of {migrations.latest()}" in library.detail


# ------------------------------------------------------------------ settings

def test_a_bad_priority_fails_and_says_what_to_correct(nowhere, monkeypatch):
    monkeypatch.setenv(config.RATING_PRIORITY_ENV, "goodreads,amazon")
    diagnosis = doctor.diagnose()
    failed = [c for c in checks(diagnosis, "settings") if c.status == "fail"]
    assert len(failed) == 1 and "amazon" in failed[0].detail
    assert config.RATING_PRIORITY_ENV in failed[0].fix
    assert diagnosis.exit_code == 1


def test_the_env_file_read_is_named(nowhere, tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert str(env) in checks(doctor.diagnose(), "settings")[0].detail


# ----------------------------------------------------------------- hardcover

def test_no_token_is_a_warning(nowhere):
    [hardcover] = checks(doctor.diagnose(), "hardcover")
    assert hardcover.status == "warn"
    assert config.HARDCOVER_TOKEN_ENV in hardcover.fix


def test_offline_a_token_is_not_tried(nowhere, monkeypatch):
    monkeypatch.setenv(config.HARDCOVER_TOKEN_ENV, TOKEN)
    monkeypatch.setattr(HardcoverClient, "me", lambda self: pytest.fail("asked Hardcover while offline"))
    [hardcover] = checks(doctor.diagnose(), "hardcover")
    assert hardcover.status == "ok" and "not tried" in hardcover.detail


def test_online_hardcover_says_whose_token_it_is(nowhere, monkeypatch):
    monkeypatch.setenv(config.HARDCOVER_TOKEN_ENV, TOKEN)
    monkeypatch.setattr(HardcoverClient, "me", lambda self: (42, "a_reader"))
    [hardcover] = checks(doctor.diagnose(online=True), "hardcover")
    assert hardcover.status == "ok" and "a_reader" in hardcover.detail


def test_online_a_rejected_token_fails(nowhere, monkeypatch):
    monkeypatch.setenv(config.HARDCOVER_TOKEN_ENV, TOKEN)

    def rejected(self):
        raise HardcoverError("Hardcover rejected the API token.")

    monkeypatch.setattr(HardcoverClient, "me", rejected)
    diagnosis = doctor.diagnose(online=True)
    assert statuses(diagnosis, "hardcover") == ["fail"]
    assert diagnosis.exit_code == 1


def test_the_token_never_appears(nowhere, monkeypatch):
    monkeypatch.setenv(config.HARDCOVER_TOKEN_ENV, TOKEN)
    monkeypatch.setattr(HardcoverClient, "me", lambda self: (42, "a_reader"))
    assert TOKEN not in doctor.diagnose(online=True).model_dump_json()


# ------------------------------------------------- output, mcp and plugins

def test_an_output_folder_that_cannot_be_written_fails(nowhere, monkeypatch):
    monkeypatch.setattr(doctor.os, "access", lambda path, mode: False)
    [output] = checks(doctor.diagnose(), "output")
    assert output.status == "fail"


def test_an_output_folder_not_made_yet_is_fine(nowhere):
    [output] = checks(doctor.diagnose(), "output")
    assert output.status == "ok" and "made on first use" in output.detail


def test_missing_mcp_dependencies_are_only_information(nowhere, monkeypatch):
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: None)
    [mcp] = checks(doctor.diagnose(), "mcp")
    assert mcp.status == "info" and "project-ook[mcp]" in mcp.fix


def test_a_plugin_folder_that_is_not_there_warns(nowhere, tmp_path, monkeypatch):
    monkeypatch.setenv("OOK_PLUGIN_PATH", str(tmp_path / "no-such-folder"))
    assert statuses(doctor.diagnose(), "plugins") == ["warn"]


def test_all_well_is_no_plugin_checks_at_all(nowhere, monkeypatch):
    monkeypatch.delenv("OOK_PLUGIN_PATH", raising=False)
    assert checks(doctor.diagnose(), "plugins") == []


# ----------------------------------------------------------------------- cli

def test_the_cli_exits_0_with_only_warnings(nowhere):
    result = runner.invoke(build_app(), ["doctor"])
    assert result.exit_code == 0, result.output
    assert "No library yet" in result.output


def test_the_cli_exits_1_when_a_check_fails(nowhere, monkeypatch):
    monkeypatch.setenv(config.SOURCE_PRIORITY_ENV, "nowhere")
    result = runner.invoke(build_app(), ["doctor", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.output)["failed"] == 1
