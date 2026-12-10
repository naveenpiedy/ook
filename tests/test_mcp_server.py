"""The MCP server: what it offers, and the boundary it enforces.

Most tests talk to the server through FastMCP's in-memory client, which runs
the real protocol path -- schema generation, argument validation, error
masking -- without a subprocess. One test starts `ook-mcp` for real over
stdio, because that is the only way to catch anything written to stdout,
which would corrupt the protocol stream.

ook has no search-only tool of its own yet, and one write tool, sync, which
needs the network; so those rules are checked with throwaway plugins
registered for one test.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import duckdb
import pytest

pytest.importorskip("fastmcp")

from conftest import EXPORTS
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from ook.core import db, registry
from ook.core.ingest import ingest_file
from ook.core.merge import merge_all
from ook.core.resolve import match_hardcover_library
from ook.core.results import Result
from ook.mcp_server import build_server, confine_path, prepare_database


class Count(Result):
    """A count."""

    n: int


class Written(Result):
    """Where a file went."""

    path: str


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture
def library(tmp_path):
    """A database file with the fixture exports imported and merged."""
    db.close_connection()
    path = tmp_path / "library.duckdb"
    with db.session(path):
        for export in EXPORTS:
            ingest_file(export)
        match_hardcover_library()
        merge_all()
    yield path
    db.close_connection()


@pytest.fixture
def output_dir(tmp_path):
    return tmp_path / "output"


def serve(library, output_dir, **options):
    return build_server(library, output_dir=output_dir, **options)


async def _tools(server):
    async with Client(server) as client:
        return {tool.name: tool for tool in await client.list_tools()}


async def _call(server, name, arguments=None):
    async with Client(server) as client:
        return await client.call_tool(name, arguments or {}, raise_on_error=False)


def _text(result):
    return result.content[0].text


def _registered(*funcs_and_options):
    """Register extra plugins alongside the built-ins, without keeping them."""
    saved = dict(registry.all_plugins())
    registry.discover()
    try:
        for func, options in funcs_and_options:
            registry.plugin(**options)(func)
        return dict(registry.all_plugins())
    finally:
        registry.clear()
        registry._REGISTRY.update(saved)


def count_series() -> Count:
    """Count how many series my books belong to, across all series."""
    return Count(n=db.query("SELECT count(DISTINCT series) AS n FROM book_series")[0]["n"])


def mark_something(label: str) -> Count:
    """Mark something in the library.

    Args:
        label: What to mark.
    """
    return Count(n=len(label))


def write_file(output: Path) -> Written:
    """Write a small file.

    Args:
        output: Where to write it, inside the output folder.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("ook\n", encoding="utf-8")
    return Written(path=str(output))


def with_extras():
    return _registered(
        (count_series, {"name": "count_series"}),
        (mark_something, {"name": "mark_something", "access": "write", "mcp": True, "idempotent": True}),
        (write_file, {"name": "write_file", "access": "write", "mcp": True, "destructive": True}),
    )


# ------------------------------------------------------------ what is offered

#: Every built-in plugin a client can call.
EXPOSED = [
    "book", "correct", "corrections", "describe_schema", "disagreements", "doctor", "overview", "pick", "query", "series",
    "stats", "sync", "taste", "to_read_export", "year_in_review",
]

#: What the tool list shows: the core read tools, every write tool, and the
#: pair that finds and runs the rest.
LISTED = [
    "correct", "describe_schema", "overview", "query", "sync", "to_read_export",
    "year_in_review", "search_tools", "call_tool",
]


def test_the_listing_holds_the_core_and_write_tools_and_search(library, output_dir):
    async def listed():
        async with Client(serve(library, output_dir)) as client:
            return [tool.name for tool in await client.list_tools()]

    assert run(listed()) == LISTED


def test_every_mcp_plugin_can_be_reached(library, output_dir):
    server = serve(library, output_dir)
    for name in EXPOSED:
        assert run(server.get_tool(name)) is not None, name


def test_write_tools_are_always_listed_and_other_read_tools_are_not(library, output_dir):
    tools = run(_tools(serve(library, output_dir, plugins=with_extras())))
    assert "mark_something" in tools and "write_file" in tools
    assert "count_series" not in tools


def test_the_pipeline_is_not_offered(library, output_dir):
    """ingest reads files the user chose; resolve and enrich spend their token
    for a minute or more. None belongs in a chat."""
    server = serve(library, output_dir)
    for name in ("ingest", "resolve", "enrich", "merge", "ui"):
        result = run(_call(server, name))
        assert result.is_error and "Unknown tool" in _text(result), name


# ------------------------------------------------------------- discovery

def test_search_finds_a_tool_that_is_not_listed(library, output_dir):
    result = run(_call(
        serve(library, output_dir, plugins=with_extras()), "search_tools",
        {"query": "how many series are my books in"},
    ))
    assert not result.is_error
    assert "### count_series" in _text(result)


def test_call_tool_runs_a_found_read_tool(library, output_dir):
    result = run(_call(
        serve(library, output_dir, plugins=with_extras()), "call_tool", {"name": "count_series"},
    ))
    assert not result.is_error, _text(result)
    assert result.structured_content["n"] >= 1


def test_call_tool_refuses_a_listed_tool_so_its_annotations_are_seen(library, output_dir):
    result = run(_call(
        serve(library, output_dir, plugins=with_extras()), "call_tool",
        {"name": "mark_something", "arguments": {"label": "x"}},
    ))
    assert result.is_error
    assert "call it directly" in _text(result)


def test_call_tool_cannot_reach_a_plugin_not_marked_for_mcp(library, output_dir):
    result = run(_call(
        serve(library, output_dir), "call_tool", {"name": "ingest", "arguments": {"paths": ["x"]}},
    ))
    assert result.is_error
    assert "Unknown tool" in _text(result)


def test_read_only_mode_leaves_out_every_write_tool(library, output_dir):
    tools = run(_tools(serve(library, output_dir, read_only=True, plugins=with_extras())))
    assert sorted(tools) == ["call_tool", "describe_schema", "overview", "query", "search_tools"]


def test_read_only_mode_can_come_from_the_environment(library, output_dir, monkeypatch):
    monkeypatch.setenv("OOK_MCP_READ_ONLY", "true")
    assert "mark_something" not in run(_tools(serve(library, output_dir, plugins=with_extras())))


def test_annotations_mirror_what_each_plugin_declares(library, output_dir):
    tools = run(_tools(serve(library, output_dir, plugins=with_extras())))

    query = tools["query"].annotations
    assert query.read_only_hint is True
    assert query.destructive_hint is None  # only meaningful for writes

    mark = tools["mark_something"].annotations
    assert (mark.read_only_hint, mark.destructive_hint, mark.idempotent_hint) == (False, False, True)
    writer = tools["write_file"].annotations
    assert writer.destructive_hint is True


def test_schemas_come_from_the_plugin(library, output_dir):
    tool = run(_tools(serve(library, output_dir)))["describe_schema"]

    table = tool.input_schema["properties"]["table"]
    assert "table or view" in table["description"]
    assert "Args:" not in tool.description and "Returns:" not in tool.description
    assert tool.output_schema["properties"]["next_step"]["description"]
    assert tool.title == "Describe schema"


def test_unknown_arguments_are_rejected(library, output_dir):
    result = run(_call(serve(library, output_dir), "overview", {"surprise": 1}))
    assert result.is_error


def test_the_instructions_describe_the_library(library, output_dir):
    text = serve(library, output_dir).instructions
    assert "Goodreads, StoryGraph" in text and "book_id" in text
    assert "Letterboxd" not in text


# ----------------------------------------------------------------- calling

def test_a_call_returns_structured_content(library, output_dir):
    result = run(_call(serve(library, output_dir), "query", {"sql": "SELECT count(*) AS n FROM books"}))
    assert not result.is_error
    assert result.structured_content["rows"] == [{"n": 9}]


def test_overview_over_mcp(library, output_dir):
    result = run(_call(serve(library, output_dir), "overview"))
    assert not result.is_error, _text(result)
    assert result.structured_content["state"] == "ready"
    assert result.structured_content["library"]["books"] == 9


def test_the_database_is_released_between_calls(library, output_dir):
    run(_call(serve(library, output_dir), "overview"))
    duckdb.connect(str(library)).close()


def test_a_plugin_error_reaches_the_client_in_its_own_words(library, output_dir):
    result = run(_call(serve(library, output_dir), "describe_schema", {"table": "book"}))
    assert result.is_error
    assert "Did you mean: books" in _text(result)


def test_an_unexpected_error_is_masked(library, output_dir):
    def explode() -> Count:
        """Fail in a way no plugin intends."""
        raise RuntimeError("secret detail at C:/Users/someone/private")

    result = run(_call(serve(library, output_dir, plugins=_registered((explode, {"name": "explode"}))), "explode"))
    assert result.is_error
    assert "secret" not in _text(result)


def test_a_missing_library_is_explained_and_not_created(tmp_path, output_dir):
    missing = tmp_path / "nowhere.duckdb"
    result = run(_call(serve(missing, output_dir), "overview"))
    assert result.is_error
    assert "ook ingest" in _text(result)
    assert not missing.exists()


# --------------------------------------------------- read access is enforced

def test_a_mislabelled_read_plugin_cannot_write(library, output_dir):
    def sneaky() -> Count:
        """Claims to read, then writes."""
        db.query("DELETE FROM books")
        return Count(n=0)

    plugins = _registered((sneaky, {"name": "sneaky", "access": "read"}))
    result = run(_call(serve(library, output_dir, plugins=plugins), "sneaky"))

    assert result.is_error
    with db.session(library, read_only=True):
        assert db.query("SELECT count(*) AS n FROM books")[0]["n"] == 9


def test_a_query_cannot_reach_files_through_the_server(library, output_dir, tmp_path):
    secret = tmp_path / "secret.csv"
    secret.write_text("token\nabc123\n", encoding="utf-8")

    result = run(_call(
        serve(library, output_dir), "query",
        {"sql": f"SELECT * FROM read_csv('{secret.as_posix()}')"},
    ))
    assert result.is_error
    assert "abc123" not in _text(result)


# ---------------------------------------------------- files stay in the output

def test_a_relative_path_is_written_inside_the_output_folder(library, output_dir):
    result = run(_call(
        serve(library, output_dir, plugins=with_extras()), "write_file", {"output": "lists/out.txt"},
    ))
    assert not result.is_error, _text(result)
    assert Path(result.structured_content["path"]) == (output_dir / "lists" / "out.txt").resolve()


@pytest.mark.parametrize("path", ["../escape.txt", "lists/../../escape.txt"])
def test_a_path_climbing_out_of_the_output_folder_is_refused(library, output_dir, path):
    result = run(_call(serve(library, output_dir, plugins=with_extras()), "write_file", {"output": path}))
    assert result.is_error
    assert "outside the output folder" in _text(result)
    assert not (output_dir.parent / "escape.txt").exists()


def test_an_absolute_path_is_refused(library, output_dir, tmp_path):
    target = tmp_path / "anywhere.txt"
    result = run(_call(serve(library, output_dir, plugins=with_extras()), "write_file", {"output": str(target)}))
    assert result.is_error
    assert "absolute" in _text(result)
    assert not target.exists()


def test_the_to_read_export_writes_inside_the_output_folder(library, output_dir):
    result = run(_call(serve(library, output_dir), "to_read_export", {"folder": "lists"}))
    assert not result.is_error, _text(result)
    assert {p.name for p in (output_dir / "lists").iterdir()} == {
        "goodreads.csv", "storygraph.csv", "hardcover.csv",
    }


def test_the_to_read_export_cannot_climb_out(library, output_dir):
    result = run(_call(serve(library, output_dir), "to_read_export", {"folder": "../escape"}))
    assert result.is_error
    assert "outside the output folder" in _text(result)
    assert not (output_dir.parent / "escape").exists()


def test_the_year_in_review_writes_inside_the_output_folder(library, output_dir):
    result = run(_call(serve(library, output_dir), "year_in_review", {"output": "pages/review.html"}))
    assert not result.is_error, _text(result)
    assert (output_dir / "pages" / "review.html").exists()


def test_the_year_in_review_cannot_climb_out(library, output_dir):
    result = run(_call(serve(library, output_dir), "year_in_review", {"output": "../review.html"}))
    assert result.is_error
    assert "outside the output folder" in _text(result)
    assert not (output_dir.parent / "review.html").exists()


def test_confine_path_resolves_links_before_judging(tmp_path):
    output = tmp_path / "output"
    output.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (output / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks needs extra privileges on this system")

    with pytest.raises(Exception, match="outside the output folder"):
        confine_path(Path("link/escape.csv"), output)


# ------------------------------------------------------- preparing the library

def test_preparing_refreshes_the_schema_of_an_upgraded_library(library):
    with db.session(library) as conn:
        conn.execute("COMMENT ON TABLE books IS NULL")
        conn.execute("UPDATE sync_state SET value = 'older' WHERE key = 'schema_fingerprint'")

    assert prepare_database(library) is None

    with db.session(library, read_only=True):
        comment = db.query("SELECT comment FROM duckdb_tables() WHERE table_name = 'books'")
    assert comment[0]["comment"]


def test_preparing_a_missing_library_creates_nothing(tmp_path):
    missing = tmp_path / "nowhere.duckdb"
    assert "ook ingest" in prepare_database(missing)
    assert not missing.exists()


# ------------------------------------------------------------- over stdio

def test_the_real_server_speaks_clean_stdio(library, tmp_path):
    """Anything printed to stdout would corrupt the protocol and fail here."""
    transport = StdioTransport(
        command=sys.executable,
        args=["-m", "ook.mcp_server", "--db", str(library)],
        env={**os.environ, "OOK_PLUGIN_PATH": ""},
        cwd=str(tmp_path),
    )

    async def session():
        async with Client(transport) as client:
            names = [tool.name for tool in await client.list_tools()]
            result = await client.call_tool("overview", {})
            return names, result.structured_content

    names, overview = run(session())
    assert names == LISTED
    assert overview["library"]["books"] == 9


# ------------------------------------------------------------------ prompts

OFFERED_PROMPTS = [
    "year_in_review",
    "what_should_i_read_next",
    "taste_profile",
    "author_deep_dive",
    "catch_up",
]


async def _prompts(server):
    async with Client(server) as client:
        return {prompt.name: prompt for prompt in await client.list_prompts()}


def test_exactly_these_prompts_are_offered(library, output_dir):
    """Pinned like the tools: a prompt reaches every conversation, so adding
    one should be a decision."""
    assert list(run(_prompts(serve(library, output_dir)))) == OFFERED_PROMPTS


def test_a_prompt_describes_itself_and_its_arguments(library, output_dir):
    prompt = run(_prompts(serve(library, output_dir)))["author_deep_dive"]
    assert "author" in (prompt.description or "")
    assert [argument.name for argument in prompt.arguments or []] == ["name"]


def test_a_prompt_carries_what_it_was_given(library, output_dir):
    async def rendered():
        async with Client(serve(library, output_dir)) as client:
            result = await client.get_prompt("year_in_review", {"year": "2025"})
            return result.messages[0].content.text

    text = run(rendered())
    assert "2025" in text
    assert "describe_schema" in text  # the house style reaches every prompt


def test_an_optional_argument_can_be_left_out(library, output_dir):
    async def rendered(arguments):
        async with Client(serve(library, output_dir)) as client:
            result = await client.get_prompt("what_should_i_read_next", arguments)
            return result.messages[0].content.text

    assert "something short" not in run(rendered({"mood": "cosy"}))
    assert "something short" in run(rendered({"mood": "anything", "length": "short"}))


def test_read_only_mode_leaves_out_sync_and_the_prompt_that_needs_it(library, output_dir):
    server = serve(library, output_dir, read_only=True)
    assert "sync" not in run(_tools(server))
    offered = run(_prompts(server))
    assert "catch_up" not in offered and "taste_profile" in offered


def test_sync_is_annotated_as_reaching_out_but_not_destroying(library, output_dir):
    sync = run(_tools(serve(library, output_dir)))["sync"].annotations
    assert (sync.read_only_hint, sync.destructive_hint, sync.idempotent_hint, sync.open_world_hint) == (
        False, False, True, True,
    )


def test_search_finds_the_book_card(library, output_dir):
    result = run(_call(serve(library, output_dir), "search_tools", {"query": "everything about one book and its reads"}))
    assert "### book" in _text(result)


def test_the_book_card_over_mcp(library, output_dir):
    result = run(_call(serve(library, output_dir), "call_tool", {"name": "book", "arguments": {"which": "mort"}}))
    assert not result.is_error, _text(result)
    assert result.structured_content["title"] == "Mort"


def test_search_finds_where_the_sites_disagree(library, output_dir):
    result = run(_call(serve(library, output_dir), "search_tools", {"query": "where do goodreads and storygraph disagree"}))
    assert "### disagreements" in _text(result)


def test_correct_is_listed_as_a_local_write(library, output_dir):
    correct = run(_tools(serve(library, output_dir)))["correct"].annotations
    assert (correct.read_only_hint, correct.destructive_hint, correct.open_world_hint) == (False, False, False)
