# ook

Query, analyse and explore your reading from Goodreads, StoryGraph and
Hardcover -- from a CLI now, and from an LLM agent over MCP later. Named after
the Librarian of Unseen University.

> **Status: step 1 of the build.** Importing exports from all three sites
> works. Merging them into one library, looking books up on Hardcover and
> Open Library, syncing, and the analyses come next.

## Install

Needs Python 3.11+.

```bash
git clone <this repository>
cd ook
uv sync
```

That installs an `ook` command. Without [uv](https://docs.astral.sh/uv/),
`pip install -e .` does the same.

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

Then look at what landed, and ask it things:

```console
$ ook overview
$ ook query "SELECT source, status, count(*) FROM staged_books GROUP BY ALL ORDER BY ALL"
```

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
