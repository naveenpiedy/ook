"""The CLI is generated, so these tests check the generation, not the feature.

What matters here is that a plugin's signature and docstring survive the trip
into Typer: correct option names, help text, type coercion, and errors that
surface as messages rather than tracebacks.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ook.cli import _format, build_app, err_console
from ook.core import registry
from ook.core.results import Result

# Rich wraps help text to the terminal width, which would make assertions
# depend on the size of whatever terminal the suite happens to run in.
runner = CliRunner(env={"COLUMNS": "200"})


@pytest.fixture
def app():
    return build_app()


def output_of(result) -> str:
    """Combined stdout and stderr, across click versions that split them."""
    text = result.output or ""
    try:
        text += result.stderr or ""
    except (ValueError, AttributeError):
        pass
    return text


def flat(text: str) -> str:
    """Collapse whitespace so assertions do not depend on the terminal width.

    Rich wraps to the console width, which can split a phrase like
    "not a directory" across two lines. Only the words matter here.
    """
    return " ".join(text.split())


# --------------------------------------------------------------- generation

def test_plugin_becomes_a_kebab_case_command(app):
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "describe-schema" in result.output


def test_commands_are_grouped_by_category(app):
    result = runner.invoke(app, ["--help"])
    assert "Explore" in result.output


def test_parameters_become_options_not_positionals(app):
    result = runner.invoke(app, ["describe-schema", "--help"])
    assert "--table" in result.output
    assert "--include-internal" in result.output  # underscores become dashes


def test_option_help_comes_from_the_docstring(app):
    result = runner.invoke(app, ["describe-schema", "--help"])
    assert "tolerant of small misspellings" in flat(result.output)


def test_command_help_omits_the_args_section(app):
    result = runner.invoke(app, ["describe-schema", "--help"])
    # The prose survives...
    assert "one level of detail at a time" in flat(result.output)
    # ...but the raw docstring sections do not; Typer renders options itself.
    assert "Raises:" not in result.output


def test_json_flag_is_added_to_every_command(app):
    result = runner.invoke(app, ["describe-schema", "--help"])
    assert "--json" in result.output


# ------------------------------------------------------------------ running

def test_runs_the_plugin_and_prints_a_result(app, conn):
    result = runner.invoke(app, ["describe-schema", "--table", "staged_books"])
    assert result.exit_code == 0
    assert "isbn13" in result.output


def test_json_output_is_valid_and_keeps_list_columns(app, conn):
    result = runner.invoke(
        app,
        ["query", "SELECT shelves FROM staging_goodreads WHERE goodreads_book_id = 1001", "--json"],
    )
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["rows"] == [{"shelves": ["discworld", "favorites"]}]


def test_type_hints_drive_coercion(app, conn):
    result = runner.invoke(app, ["query", "SELECT 1 AS one", "--max-rows", "5"])
    assert result.exit_code == 0

    bad = runner.invoke(app, ["query", "SELECT 1 AS one", "--max-rows", "abc"])
    assert bad.exit_code == 2
    assert "valid integer" in flat(output_of(bad))


# ------------------------------------------------------------------- errors

def test_no_match_exits_nonzero_without_a_traceback(app, conn):
    result = runner.invoke(app, ["describe-schema", "--table", "shelvez"])
    assert result.exit_code == 1
    assert "shelvez" in flat(output_of(result))
    assert "Traceback" not in output_of(result)


def test_bare_invocation_shows_help(app):
    result = runner.invoke(app, [])
    assert "Usage" in result.output


def test_version_is_the_installed_package_version(app):
    from ook import __version__

    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"ook {__version__}"


# ------------------------------------- generated commands with required args

def test_a_required_parameter_becomes_a_positional_argument(app):
    result = runner.invoke(app, ["ingest", "--help"])
    assert result.exit_code == 0
    assert "Arguments" in result.output
    assert "paths" in result.output
    assert "required" in result.output
    assert "--paths" not in result.output  # required means positional


def test_a_required_argument_takes_its_help_from_the_docstring(app):
    result = runner.invoke(app, ["ingest", "--help"])
    assert "Export files, or folders" in flat(result.output)


def test_a_path_annotation_reaches_the_help_as_a_path_type(app):
    result = runner.invoke(app, ["ingest", "--help"])
    assert "list[Path]" in result.output


def test_a_missing_required_argument_is_an_error(app, empty_conn):
    result = runner.invoke(app, ["ingest"])
    assert result.exit_code == 2
    assert "paths" in output_of(result).lower()


def test_ingest_appears_under_its_own_category(app):
    result = runner.invoke(app, ["--help"])
    assert "Library" in result.output
    assert "ingest" in result.output


def test_ingest_runs_through_the_cli_and_reports_counts(app, empty_conn, exports):
    result = runner.invoke(app, ["ingest", str(exports)])
    assert result.exit_code == 0
    assert "storygraph" in result.output
    assert "7" in result.output


def test_ingest_takes_several_files(app, empty_conn, exports):
    files = sorted(str(path) for path in exports.iterdir())
    result = runner.invoke(app, ["ingest", *files, "--json"])
    assert result.exit_code == 0
    assert len(json.loads(result.output)["imported"]) == 3


def test_ingest_json_output_is_machine_readable(app, empty_conn, exports):
    result = runner.invoke(app, ["ingest", str(exports), "--json"])
    assert result.exit_code == 0

    payload = json.loads(result.output)
    rows = {item["source"]: item["rows"] for item in payload["imported"]}
    assert rows == {"goodreads": 5, "storygraph": 7, "hardcover": 5}


def test_a_bad_export_path_is_a_message_not_a_traceback(app, empty_conn, tmp_path):
    result = runner.invoke(app, ["ingest", str(tmp_path / "nowhere")])
    assert result.exit_code == 1
    assert "Traceback" not in output_of(result)
    assert "No file or folder" in flat(output_of(result))


def test_path_arguments_are_converted_from_their_type_hint(app, empty_conn, exports):
    """The plugin is annotated `paths: list[Path]`; Typer must honour that."""
    from ook.core import registry

    parameter = registry.get("ingest").signature.parameters["paths"]
    assert parameter.annotation == list[Path]
    assert runner.invoke(app, ["ingest", str(exports)]).exit_code == 0


# ------------------------------------------------- broken plugins are visible

def test_a_skipped_plugin_is_reported_to_the_user(tmp_path, monkeypatch):
    """A file that cannot import must be announced, not silently dropped."""
    (tmp_path / "broken.py").write_text("not valid python\n", encoding="utf-8")
    monkeypatch.setenv("OOK_PLUGIN_PATH", str(tmp_path))

    with err_console.capture() as captured:
        built = build_app()

    assert "Skipped plugin" in flat(captured.get())
    assert "broken.py" in flat(captured.get())
    # ...and the app is still usable.
    assert runner.invoke(built, ["--help"]).exit_code == 0


def test_a_working_plugin_beside_a_broken_one_still_reaches_the_cli(tmp_path, monkeypatch):
    (tmp_path / "broken.py").write_text("not valid python\n", encoding="utf-8")
    (tmp_path / "good.py").write_text(
        "from ook.core.registry import plugin\n"
        "from ook.core.results import Result\n"
        "\n"
        "class Greeting(Result):\n"
        "    '''A greeting.'''\n"
        "    text: str\n"
        "\n"
        "@plugin(category='contrib')\n"
        "def greet(name: str = 'world') -> Greeting:\n"
        "    '''Say hello.'''\n"
        "    return Greeting(text=f'hello {name}')\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("OOK_PLUGIN_PATH", str(tmp_path))

    built = build_app()
    result = runner.invoke(built, ["greet", "--name", "there"])
    assert result.exit_code == 0
    assert "hello there" in flat(result.output)


# -------------------------------------------------------------- cell rendering

def test_none_and_empty_list_both_read_as_absent():
    assert _format(None) == _format([])


def test_lists_render_comma_separated():
    assert _format(["Horror", "Mystery"]) == "Horror, Mystery"


def test_a_record_in_a_cell_labels_its_numbers_when_there_are_several():
    assert _format({"format": "paperback", "reads": 12}) == "paperback (12)"
    assert _format({"name": "Terry Pratchett", "books": 2, "average": 4.88}) == (
        "Terry Pratchett (books 2, average 4.88)"
    )
    # Empty qualifiers are left out of a labelled list.
    assert _format({"name": "Small Gods", "position": 13.0, "status": None, "released": True}) == (
        "Small Gods (position 13.0, released yes)"
    )


def test_booleans_read_as_words():
    assert _format(True) == "yes"
    assert _format(False) == "no"


def test_dates_render_iso():
    assert _format(date(2024, 1, 10)) == "2024-01-10"


# --------------------------------------------------- square brackets in text

# Rich reads [...] in anything it prints as styling markup. Reviews, titles
# and list descriptions are free text, and a query names its own columns, so
# all of them can contain brackets: unescaped, "[b]" disappears from the
# output and "[/]" ends the command in a MarkupError.

def test_bracketed_text_survives_rendering():
    assert _format("the [b] scene ruined it") == r"the \[b] scene ruined it"


def test_a_stray_closing_tag_renders_rather_than_raising():
    from ook import cli

    with cli.console.capture() as captured:
        cli._render([{"review": "3/5 [/] meh"}], as_json=False)

    assert "3/5 [/] meh" in captured.get()


def test_a_column_name_can_contain_brackets():
    """A query aliases its own columns, and they become table headers."""
    from ook import cli

    with cli.console.capture() as captured:
        cli._render([{"[/]": "v"}], as_json=False)

    assert "[/]" in captured.get()


def test_an_error_message_quoting_brackets_is_still_a_message():
    """`ook describe-schema --table "[/]"` reaches _fail with that text."""
    from ook import cli
    from ook.core.errors import NoResultError

    with err_console.capture() as captured:
        cli._fail(NoResultError("No director named '[/]' in your library."))

    assert "No director named '[/]' in your library." in captured.get()


def test_json_output_is_not_escaped():
    """Escaping is for the terminal; JSON must stay exactly what the schema says."""
    from ook import cli

    with cli.console.capture() as captured:
        cli._render([{"review": "the [b] scene"}], as_json=True)

    assert json.loads(captured.get()) == [{"review": "the [b] scene"}]


# ------------------------------------------------------------ model results

class _Row(Result):
    """A row."""

    slug: str
    books: int


class _Report(Result):
    """A report with a plain field and a table."""

    state: str
    lists: list[_Row]


_REPORT = _Report(state="ready", lists=[_Row(slug="favourites", books=2)])


def test_a_model_renders_its_fields_and_its_rows_as_a_table():
    from ook import cli

    with cli.console.capture() as captured:
        cli._render(_REPORT, as_json=False)
    shown = captured.get()

    assert "ready" in shown
    assert "favourites" in shown
    assert "Slug" in shown  # a table header, not a stringified dict
    assert "{'slug'" not in shown


def test_a_model_as_json_is_exactly_its_schema_serialisation():
    from ook import cli

    with cli.console.capture() as captured:
        cli._render(_REPORT, as_json=True)

    assert json.loads(captured.get()) == json.loads(_REPORT.model_dump_json())


def test_an_unreadable_schema_is_a_message_not_a_traceback(tmp_path):
    """Raised in the --db callback, which the command wrapper never reaches."""
    import duckdb

    from ook.core import db as db_module

    stale = tmp_path / "old.duckdb"
    raw = duckdb.connect(str(stale))
    raw.execute("CREATE TABLE books (book_id BIGINT PRIMARY KEY)")
    raw.close()

    db_module.close_connection()
    try:
        result = runner.invoke(build_app(), ["--db", str(stale), "overview"])
    finally:
        db_module.close_connection()

    assert result.exit_code == 1
    assert "Traceback" not in output_of(result)
    assert "schema version" in flat(output_of(result))


# ------------------------------------------------ an explicit --db must exist

def test_a_nonexistent_db_path_is_refused_for_a_read_command(tmp_path):
    """An explicit path that is not there is far likelier a typo than intent."""
    from ook.core import db as db_module

    missing = tmp_path / "typo.duckdb"
    db_module.close_connection()
    try:
        result = runner.invoke(build_app(), ["--db", str(missing), "overview"])
    finally:
        db_module.close_connection()

    assert result.exit_code == 1
    assert "No database at" in flat(output_of(result))
    assert not missing.exists(), "a typo must not leave a database behind"


def test_a_nonexistent_db_path_is_allowed_for_ingest(tmp_path, exports):
    """Ingest is what brings a library into existence, so it may create one."""
    from ook.core import db as db_module

    fresh = tmp_path / "new.duckdb"
    db_module.close_connection()
    try:
        result = runner.invoke(build_app(), ["--db", str(fresh), "ingest", str(exports)])
    finally:
        db_module.close_connection()

    assert result.exit_code == 0
    assert fresh.exists()


def test_the_refusal_says_how_to_create_one(tmp_path):
    from ook.core import db as db_module

    db_module.close_connection()
    try:
        result = runner.invoke(
            build_app(), ["--db", str(tmp_path / "typo.duckdb"), "overview"]
        )
    finally:
        db_module.close_connection()

    assert "ingest" in flat(output_of(result))


def test_an_existing_db_path_is_used_normally(tmp_path, exports):
    from ook.core import db as db_module

    existing = tmp_path / "library.duckdb"
    db_module.close_connection()
    try:
        runner.invoke(build_app(), ["--db", str(existing), "ingest", str(exports)])
        db_module.close_connection()
        result = runner.invoke(build_app(), ["--db", str(existing), "overview"])
    finally:
        db_module.close_connection()

    assert result.exit_code == 0
    assert "storygraph_export.csv" in result.output


# --------------------------------------------------- serving commands block

def _fake_plugin(*, serves: bool):
    """A Plugin built by hand, so the branch can be tested without a server."""
    return registry.Plugin(
        name="fake",
        func=lambda: {"url": "http://localhost:4213/"},
        category="explore",
        summary="Fake.",
        description="Fake.",
        param_help={},
        help_text="Fake.",
        serves=serves,
    )


def test_a_serving_command_keeps_the_process_alive(monkeypatch, empty_conn):
    """Otherwise the server it started dies the moment the command returns."""
    from ook import cli

    waited: list[bool] = []
    monkeypatch.setattr(cli, "_serve_until_interrupted", lambda: waited.append(True))

    cli._build_command(_fake_plugin(serves=True))()
    assert waited == [True]


def test_a_normal_command_does_not_block(monkeypatch, empty_conn):
    from ook import cli

    waited: list[bool] = []
    monkeypatch.setattr(cli, "_serve_until_interrupted", lambda: waited.append(True))

    cli._build_command(_fake_plugin(serves=False))()
    assert waited == []


# ----------------------------------------------------------- the command name

def test_the_command_is_called_ook(app):
    """Typer prints this in every usage line and error, so it must not drift."""
    result = runner.invoke(app, ["--help"])
    assert "Usage: ook" in result.output


def test_the_console_script_matches_the_app_name():
    """pyproject defines the installed commands; the CLI names itself. One name."""
    import tomllib
    from pathlib import Path as _Path

    pyproject = _Path(__file__).resolve().parent.parent / "pyproject.toml"
    scripts = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["scripts"]

    assert scripts == {"ook": "ook.cli:main", "ook-mcp": "ook.mcp_server:main"}


def test_error_messages_suggest_the_right_command(tmp_path):
    from ook.core import db as db_module

    db_module.close_connection()
    try:
        result = runner.invoke(
            build_app(), ["--db", str(tmp_path / "typo.duckdb"), "overview"]
        )
    finally:
        db_module.close_connection()

    assert "ook --db" in flat(output_of(result))


# ------------------------------------------------------------ progress output

def _render_progress(*, terminal: bool, count: int = 5) -> str:
    """Drive TerminalProgress against a captured console."""
    import io

    from rich.console import Console

    from ook import cli
    from ook.core import progress as progress_api

    buffer = io.StringIO()
    original = cli.console
    cli.console = Console(file=buffer, force_terminal=terminal, width=90)
    try:
        with progress_api.reporting_to(cli.TerminalProgress()):
            for _ in progress_api.track(range(count), "Doing the thing"):
                pass
            progress_api.note("Nearly there")
    finally:
        cli.console = original
    return buffer.getvalue()


def test_progress_is_drawn_on_a_terminal():
    output = _render_progress(terminal=True)
    assert "Doing the thing" in output
    assert "5/5" in output
    assert "Nearly there" in output


def test_progress_is_silent_when_output_is_redirected():
    """A bar redrawing itself into a pipe or log file is noise."""
    assert _render_progress(terminal=False).strip() == ""


def test_json_output_has_no_progress_mixed_into_it(app, empty_conn, exports):
    """Progress on stdout would make the JSON unparseable."""
    result = runner.invoke(app, ["ingest", str(exports), "--json"])
    assert result.exit_code == 0
    json.loads(result.output)  # would raise if anything else were printed


def test_a_command_still_works_with_a_reporter_installed(app, conn):
    """The CLI installs one for every command, including instant ones."""
    result = runner.invoke(app, ["overview"])
    assert result.exit_code == 0
    assert "goodreads" in result.output


def test_the_reporter_is_removed_after_a_command_fails(app, empty_conn):
    from ook.core import progress as progress_api

    result = runner.invoke(app, ["describe-schema", "--table", "nope"])
    assert result.exit_code == 1
    assert progress_api.current_reporter() is None


# ------------------------------------------------------ narrow terminals

def rendered_at(width: int, rows: list[dict], monkeypatch) -> str:
    """What `_render_rows` prints on a terminal `width` columns wide."""
    import io

    from rich.console import Console

    from ook import cli

    out = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=out, width=width, color_system=None))
    cli._render_rows(rows)
    return out.getvalue()


WIDE = [
    {f"column_{n}": f"value{n}" for n in range(12)},
    {f"column_{n}": f"other{n}" for n in range(12)},
]


def test_a_table_too_wide_for_the_terminal_is_shown_row_by_row(monkeypatch):
    text = rendered_at(60, WIDE, monkeypatch)
    assert "-- 1 --" in text and "-- 2 --" in text
    # Every value is whole, on the line with its field's name.
    assert any("Column 11" in line and "other11" in line for line in text.splitlines())


def test_a_table_that_fits_stays_a_table(monkeypatch):
    text = rendered_at(300, WIDE, monkeypatch)
    assert "-- 1 --" not in text
    assert "value11" in text and "Column 11" in text


def test_a_squeezed_table_wraps_between_words_and_never_cuts_one(monkeypatch):
    rows = [
        {"source": "goodreads", "file_name": "goodreads_library_export.csv", "rows": 5,
         "replaced_rows": 5, "same_file_as_before": True},
    ]
    text = rendered_at(80, rows, monkeypatch)
    assert "-- 1 --" not in text
    assert "goodreads_library_export.csv" in text
    assert max(len(line) for line in text.splitlines()) <= 80
