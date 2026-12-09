# ook

Query, analyse and explore your reading from Goodreads, StoryGraph and
Hardcover -- from a CLI now, and from an LLM agent over MCP later. Named after
the Librarian of Unseen University.

> **Status: steps 1-6 of the build.** Importing all three sites, working out
> which book each row is, merging them into one library of books, reads and
> editions, fetching metadata and covers, syncing from Hardcover and the MCP
> server all work. Book-specific analyses and recommendations come next.

## Install

Needs Python 3.11+.

```bash
git clone <this repository>
cd ook
uv sync
```

That installs an `ook` command inside the project, for `uv run ook ...`.
To have `ook` and `ook-mcp` in every terminal, install the checkout as a uv
tool. Editable, so changes to the code apply without reinstalling:

```bash
uv tool install --editable . --with "fastmcp>=4.1.2,<5"
```

Run from anywhere, ook still uses the library in this checkout's `data/`
folder, and reads this checkout's `.env` unless a nearer one is found.

## Getting started

Export your library from each site you use:

- **Goodreads**: My Books > Import and export > Export Library (desktop site).
- **StoryGraph**: Manage account > Export StoryGraph Library.
- **Hardcover**: Settings > Export, in Hardcover's own CSV format (not the
  Goodreads-format one).

Put the files in one folder and import them all at once:

```console
$ ook ingest export
```

Each file's site is recognised from its columns. Importing a newer export from
a site replaces what was imported from it before.

Then work out which book each row is. The sites often track different
editions, so this asks Hardcover, which knows which editions belong
together. It needs a Hardcover API token, from your Hardcover account's API
settings page, in a `.env` file (see `.env.example`):

```console
$ ook resolve
```

Answers are kept, so running it again asks only about what is new.

Then fetch each book's metadata -- description, cover, genres, moods,
series, everyone credited -- from Hardcover, with Open Library filling gaps:

```console
$ ook enrich
```

Each of these ends by merging the sites into one library: `books` (one row
per book), `reads` (one per read, re-reads included) and `editions`. Where
the sites disagree, two settings in `.env` decide: `OOK_RATING_PRIORITY` for
which site's rating to use, and `OOK_SOURCE_PRIORITY` for which site's
edition to trust when no two sites agree. After changing either, run
`ook merge`.

To keep it current, `ook sync` brings in what changed on Hardcover -- new
books, statuses, ratings, and every read with the edition read, re-reads
included -- without exporting again. Goodreads and StoryGraph have no API:
for those, export again and run `ook ingest`.

`ook book <title>` shows everything about one book: your status and rating,
every read and its edition, what each site says, and how each site's row was
matched -- the quickest way to see why something merged as it did.

When the sites disagree -- a book read on one and to-read on another, a
different edition -- `ook disagreements` lists each with what the library
chose and why, to fix on the sites. Or fix it in ook, where it survives
re-imports and syncs:

```console
$ ook correct hogfather --edition hardcover --note "read the paperback"
$ ook correct "importance of being earnest" --status read
$ ook corrections
```

Then ask it things:

```console
$ ook overview
$ ook book hogfather
$ ook query "SELECT unnest(genres) AS genre, count(*) FROM books WHERE status = 'read' GROUP BY 1 ORDER BY 2 DESC"
```

## Browsing it

```console
$ ook ui
```

opens DuckDB's own web UI on your library: a SQL notebook and table browser.
It runs until you stop it with Ctrl+C, and holds the library while it runs.

## Using it from an AI assistant

`ook-mcp` serves your library to any [MCP](https://modelcontextprotocol.io/)
client, so you can ask about your reading in plain language. It offers
`describe_schema`, `query`, `overview` and `sync`, plus prompts for a year
in review, what to read next, a taste profile, an author deep dive and
catching up with Hardcover.

```bash
uv sync --extra mcp
claude mcp add ook -- uv run --directory /path/to/ook --extra mcp ook-mcp
```

For Claude Desktop, `uv run python scripts/build_mcpb.py` packs it as an
extension (`dist/ook-<version>.mcpb`) to install from Settings > Extensions.
The extension runs from its own folder, so it asks for the path to your
`data/ook.duckdb`, and for your priority settings if you changed them.

Reading tools run on a connection DuckDB keeps read-only, no tool can reach
your files through the database, and the import and lookup commands are not
offered at all. Set `OOK_MCP_READ_ONLY=true` for a server that changes nothing.

## Where your data lives

Run from a checkout, the library is `data/ook.duckdb` inside it, and `data/`
is gitignored, as are `export/` and every CSV. Set `OOK_DB` to keep it
elsewhere.

## Development

```bash
uv sync
uv run pytest
```

Tests never touch the network, and never read a real export: the fixtures are
made-up files that reproduce each site's quirks.

## Attribution and affiliation

ook is an independent tool, not affiliated with or endorsed by Goodreads,
StoryGraph or Hardcover.

## License

[MIT](LICENSE)
