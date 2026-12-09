# ook

Query, analyse and explore your reading from Goodreads, StoryGraph and
Hardcover -- from a CLI now, and from an LLM agent over MCP later. Named after
the Librarian of Unseen University.

> **Status: step 3 of the build.** Importing all three sites, working out
> which book each row is, merging them into one library of books, reads and
> editions, and fetching metadata and covers all work. Syncing and the
> analyses come next.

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

Then ask it things:

```console
$ ook overview
$ ook query "SELECT unnest(genres) AS genre, count(*) FROM books WHERE status = 'read' GROUP BY 1 ORDER BY 2 DESC"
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
