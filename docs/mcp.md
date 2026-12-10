# Using it from an AI assistant

`ook-mcp` serves your library to any [MCP](https://modelcontextprotocol.io/)
client -- Claude Desktop, Claude Code, and others -- so you can ask about
your reading in plain language. It calls the same functions as the CLI, so
the two cannot drift apart. Build the library with the CLI first (`ook
ingest`, `resolve`, `enrich`): the server serves it, and does not import.

## Installing

The server needs the optional `mcp` dependencies. Installed as the README
suggests, with the `mcp` extra, ook has them already and `ook-mcp` is on
your path:

```bash
uv tool install "project-ook[mcp]"
```

Working on ook from a checkout, `uv sync` installs them along with the
development tools, and the command is `uv run ook-mcp`. To have the
checkout's `ook-mcp` everywhere, install it as an editable tool:

```bash
uv tool install --editable . --with "fastmcp>=4.1.2,<5"
```

`ook doctor` says whether the dependencies are there.

### Claude Desktop

Pack ook as an extension, and install it from Settings > Extensions >
Advanced settings > Install Extension, or by opening the file. There are two
builds:

```bash
uv run python scripts/build_mcpb.py --launcher  # -> dist/ook-<version>-launcher.mcpb
uv run python scripts/build_mcpb.py             # -> dist/ook-<version>.mcpb
```

- **Launcher**, for your own machine: it starts the `ook-mcp` installed as a
  uv tool, so a change to ook reaches Claude Desktop when you restart it,
  with nothing to reinstall. It names this machine's `ook-mcp`, so it works
  only here.
- **Self-contained**, to install anywhere with [uv](https://docs.astral.sh/uv/):
  it carries its own copy of the code, so after changing ook, build and
  install it again. The first start takes a few seconds longer while uv
  builds its environment.

The extension's settings take the place of `.env`: the library file
(`data/ook.duckdb` in your checkout), your Hardcover token (only `sync`
needs it), the edition and rating priorities, and a read-only switch. Keep
them the same as `.env`, or the assistant's merges will follow different
rules from yours.

### Claude Code, and other clients

```bash
claude mcp add ook -- ook-mcp
```

Any other client runs `ook-mcp` (or `uv run --directory /path/to/ook
ook-mcp`) as a stdio server. `--db PATH` serves another library; `--read-only`
offers no tool that changes anything.

## Tools

The assistant sees a short list up front, and finds the rest by describing
what it wants. Every listed tool's description travels with every message,
and the analyses would outnumber what one question needs; so the list holds
the core read tools, every tool that changes something, and a pair to find
and run the rest.

**Listed:**

| Tool | Does |
|---|---|
| `describe_schema` | The tables, then a table's columns, then the values a column holds |
| `query` | One read-only `SELECT` |
| `overview` | What the library holds, and what is left to do |
| `sync` | Brings in what changed on Hardcover (changes the library) |
| `correct` | Corrects a book's status, rating or edition in ook (changes the library) |
| `to_read_export` | Writes a file per site of the to-read books it lacks (writes files) |
| `year_in_review` | Writes a year-in-review page (writes a file) |
| `search_tools` | Finds the tools below by describing what is wanted |
| `call_tool` | Runs one of them |

**Found by search:**

| Tool | Does |
|---|---|
| `book` | Everything about one book |
| `stats` | Reading counted by year or month |
| `series` | Series in progress and the next book of each, or one series in full |
| `pick` | What to read next from the to-read list, with reasons |
| `taste` | Authors, genres and moods rated above or below your usual |
| `disagreements` | Where the sites disagree, and what the library uses |
| `corrections` | The corrections you have made |
| `doctor` | Whether ook is set up, and what is left to do |

Each does what the command of the same name does ([the CLI guide](using-the-cli.md)
says more). Importing, resolving, enriching and merging stay with the CLI:
they run for minutes, need your exports, and are yours to start.

## What keeps it safe

- **Reading tools run on a connection DuckDB holds read-only**, so a tool
  marked as reading cannot write, whatever it tries.
- **No tool can reach your files through the database**: DuckDB's access to
  the file system is turned off for every call.
- **Tools that change something are always listed by name**, and `call_tool`
  refuses them: your client decides whether to ask you first from the tool's
  own description, which a call through the proxy would hide.
- **Files go only into the output folder**, `output/` beside the library
  (`data/output/` in the checkout).
  A path a tool is given is taken inside it; an absolute path, or one
  climbing out with `..` or a link, is refused.
- **Errors explain themselves; anything unexpected is reported plainly**,
  without tracebacks or local paths.
- **`OOK_MCP_READ_ONLY=true`**, the extension's read-only switch, or
  `--read-only` serves no tool that changes anything.

A library made by an older ook is upgraded when the server starts, as any
command upgrades it.

## Prompts

Prompts are ready-made requests a client offers, usually from a menu. Each
starts from the tool that does the counting, then lets the assistant write.

| Prompt | Asks for | Starts from |
|---|---|---|
| `year_in_review` (a year) | A year of reading in a few paragraphs, then offers the page | `stats`, `query` |
| `what_should_i_read_next` (a mood, a length) | Three candidates from your to-read list, and which to pick up | `pick`, `series` |
| `taste_profile` | What your ratings say about your taste, and what would surprise you | `taste`, `query` |
| `author_deep_dive` (a name) | Everything your library holds about one author, translator or illustrator | `query` |
| `catch_up` | Syncs from Hardcover, then says what changed and what it means | `sync` |

Prompts and tools mention tables by name, so the assistant needs no tour of
the schema; for anything else it starts at `describe_schema`, as you would.
