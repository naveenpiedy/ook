![ook: your books, your library.](docs/images/banner.jpg)

# ook

[![tests](https://github.com/naveenpiedy/ook/actions/workflows/tests.yml/badge.svg)](https://github.com/naveenpiedy/ook/actions/workflows/tests.yml)

Query, analyse and explore your reading -- from Goodreads, StoryGraph and
Hardcover at once -- from a CLI, or from an AI assistant over MCP. Both call
the same functions, so neither can drift from the other. Named after the
Librarian of Unseen University ([why](#the-name)).

Three sites tracking one reading life drift apart: a book read on one is
still to-read on another, each picked a different edition, the ratings use
different scales. ook brings them together into one library -- one row per
book, one per read -- says where they disagree, and lets you correct what
they got wrong.

> **Status: in use.** Import, matching, merging, metadata and covers, sync
> from Hardcover, the book card, disagreements and corrections, statistics,
> series, picks, taste, a year-in-review page, the to-read export and the MCP
> server all work, covered by tests that never touch the network.

## Install

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/). To use ook without
working on it, install it as a tool straight from GitHub, which gives you
`ook` and `ook-mcp` in every terminal:

```bash
uv tool install "project-ook[mcp]"
```

The package is `project-ook`, as `ook` was taken on PyPI; the commands are
still `ook` and `ook-mcp`. For the latest from GitHub instead:
`uv tool install "project-ook[mcp] @ git+https://github.com/naveenpiedy/ook"`.

Installed this way, your library, its `.env` and the `output/` folder for
pages and exports live in a per-user folder -- `%LOCALAPPDATA%\ook` on
Windows, `~/Library/Application Support/ook` on macOS, `~/.local/share/ook`
on Linux -- and `uv tool upgrade project-ook` updates it. To work on ook itself,
clone it:

```bash
git clone https://github.com/naveenpiedy/ook
cd ook
uv sync
```

That gives `uv run ook ...` inside the project. To have `ook` and `ook-mcp` in
every terminal, install the checkout as a uv tool -- editable, so changes to
the code apply without reinstalling:

```bash
uv tool install --editable . --with "fastmcp>=4.1.2,<5"
```

Run from anywhere, ook still uses the library in this checkout's `data/`
folder, and reads this checkout's `.env` unless a nearer one is found.

## What you need

- **An export from at least one of the sites** -- Goodreads, StoryGraph or
  Hardcover. One is enough; more are merged.
- **A free [Hardcover](https://hardcover.app) account and its API token**,
  even if you track your reading elsewhere. Hardcover is what ook asks which
  book each row is, and where descriptions, covers, genres, moods and series
  come from. Copy the token from your Hardcover account's API settings page,
  copy `.env.example` to `.env`, and put it there. Tokens expire: when
  Hardcover rejects one, copy a fresh one.
- **Ideally, your library on Hardcover too.** Rows are matched against your
  own Hardcover library first, which places nearly everything; without it,
  ook falls back to ISBNs, then Hardcover's search, then Open Library, and
  leaves anything uncertain unplaced rather than guessing. If you use only
  Goodreads or StoryGraph, importing that export into Hardcover once (in
  Hardcover's settings), then bringing your Hardcover library into ook with
  its export or `ook sync`, gives the best matches.

Without a token you can still `ook ingest` and `ook merge`: the sites' rows
are matched to each other by title and author, and statuses, ratings, reads,
`stats` and `query` all work. What needs Hardcover -- covers, descriptions,
genres, moods, series, and the `series`, `pick` and `taste` that build on
them -- stays empty until you run `ook resolve` and `ook enrich`.

## Getting started

Export your library from each site you use:

- **Goodreads**: My Books > Import and export > Export Library (desktop site).
- **StoryGraph**: Manage account > Export StoryGraph Library.
- **Hardcover**: Settings > Export, in Hardcover's own CSV format (not the
  Goodreads-format one).

`ook doctor` checks that everything is in place -- settings, token, library,
output folder -- and says what to do next, at any point. Put the files in
one folder, and run the three stages:

```console
$ ook ingest export     # import every export in the folder
$ ook resolve           # work out which book each row is
$ ook enrich            # fetch descriptions, covers, genres, series, credits
```

Each file's site is recognised from its columns, and importing a newer
export replaces the older one. The sites often track different editions of
a book, so `resolve` asks Hardcover, which knows which editions belong
together. Answers are kept: running either again asks only about what is
new. For a library of a hundred-odd books, all three take about two minutes.

Hardcover allows 60 requests a minute and 5,000 a day, and ook keeps to about
one a second. Lookups go in batches -- a hundred ISBNs, fifty books, five
series a request -- and only a row that needs a search costs a request of its
own, so a library of a few thousand books stays well inside a day's
allowance, though its first `resolve` and `enrich` take a while. Everything
fetched is saved as it arrives: an interrupted run carries on where it
stopped.

To keep it current, `ook sync` brings in what changed on Hardcover -- new
books, statuses, ratings, and every read with the edition read, re-reads
included -- in a few seconds. Goodreads and StoryGraph have no API: for those,
export again and run `ook ingest`.

Then ask it things:

```console
$ ook overview
$ ook book hogfather
$ ook query "SELECT unnest(genres) AS genre, count(*) FROM books WHERE status = 'read' GROUP BY 1 ORDER BY 2 DESC"
```

## What it looks like

The maintainer's own library, as ook shows it. What to read next, with the
reasons for each pick (`ook pick --mood funny`, first of two):

```console
$ ook pick --mood funny --limit 2
To read        59
Matched        28
Unreleased     2
Held back      16
...
Picks
-- 1 --
Title             Carpe Jugulum
Author            Terry Pratchett
Pages             416
Series            Discworld #23
Reasons           next in Discworld - Witches (you have read 5 of 6), you rate Terry
                  Pratchett 4.66 over 20 books (your average is 4.18), fits your
                  taste: Discworld +0.23, Science Fiction +0.22, Humor +0.22,
                  Hardcover readers rate it 4.04, on your list 2 years
Moods             funny
Genres            Fantasy, Science Fiction, General
Next in series    yes
Community rating  4.04
...
```

And the top of a year-in-review page (`ook year-in-review --year 2026`),
which goes on to every cover, highlights, ratings, authors, genres and
series:

![The top of a year-in-review page: 14 books, 5,454 pages, an average rating of 3.98, and books finished month by month.](docs/images/year-in-review.png)

## What it does

| | |
|---|---|
| `overview` | What the library holds, and how complete its metadata is |
| `book <title>` | Everything about one book: status, every read and its edition, each site's view, shelves, your impressions, cover |
| `stats` | Books, re-reads, DNFs, pages, formats, ratings and pace, by year or month |
| `series` | Series you are partway through and the next book of each; `--name` for one in full |
| `pick` | What to read next from your to-read list, by mood, genre and length, each with its reasons |
| `taste` | The authors, genres and moods you rate above or below your usual |
| `year-in-review` | A page for a year of reading, with covers and charts, to open in a browser |
| `disagreements` | Where the sites disagree on status, rating, edition or dates, and what the library chose |
| `correct`, `corrections` | Fix a status, rating or edition in ook; it survives re-imports and syncs |
| `to-read-export` | Files each site can import, so all three to-read lists match the library's |
| `describe-schema`, `query`, `ui` | See what is there, and ask it anything in SQL |
| `doctor` | Whether ook is set up, and what to do next; changes nothing |
| `ingest`, `resolve`, `enrich`, `sync`, `merge` | The pipeline |

A title is forgiving: case, punctuation, a leading "The" and small
misspellings do not matter, and a title matching several books lists them
rather than guessing.

## Documentation

- [Using the CLI](docs/using-the-cli.md): every command, by what you want to
  do -- getting your reading in, choosing what to read, looking back, fixing
  what the sites got wrong, matching your to-read lists.
- [Using it from an AI assistant](docs/mcp.md): Claude Desktop and other
  MCP clients, the tools and prompts, and what keeps it safe.
- [Query cookbook](docs/cookbook.md): SQL recipes for `ook query`, each one
  run by the tests.
- [Data model](docs/data-model.md): the tables, how they join, and where
  each comes from.
- [Troubleshooting](docs/troubleshooting.md): errors that need more than a
  line, and results that look wrong.

## How the sites are merged

Each book is the work, across editions and sites, matched through
Hardcover. Where the sites disagree:

- **Status**: the furthest along wins -- but a did-not-finish on StoryGraph
  or Hardcover beats a Goodreads "read", since Goodreads has no DNF.
- **Rating**: the first site in `OOK_RATING_PRIORITY` that has one. Every
  site's rating is kept beside it.
- **Reads**: reads on different sites finishing within a week of each other
  are one read (Goodreads' export runs a day early); further apart they are
  re-reads. A read a site counts but cannot date, like Goodreads' "read
  twice", is kept with no dates.
- **Edition read**: one two sites agree on, otherwise the first site in
  `OOK_SOURCE_PRIORITY` that names one. A book you have not read has no
  edition -- which one you will read is not decided yet.
- **Shelves**: Goodreads shelves, StoryGraph tags and Hardcover lists become
  one list, the same shelf on several sites one shelf. Goodreads' read,
  to-read and currently-reading shelves are statuses, so they are left out.

What you recorded yourself -- the moods, pace and character questions from
your StoryGraph reviews -- is kept apart from the community's genres and
moods, in `my_impressions`.

When a site has it wrong and fixing it there is not worth it, `ook correct`
fixes a status, rating or edition in ook, and the fix survives every
re-import and sync; `ook disagreements` finds what to fix. The
[CLI guide](docs/using-the-cli.md#when-the-sites-disagree) has the details.

## The library

`books`, `reads`, `editions`, `book_contributors`, `book_series`,
`book_shelves`, `my_impressions`, `book_identity` and `corrections`, joined on
`book_id`. Every table and column describes itself: `ook describe-schema`
shows the tables, a table's columns, or the values a column actually holds.
[The data model](docs/data-model.md) is the map, and
[the cookbook](docs/cookbook.md) has queries to start from.

## Using it from an AI assistant

`ook-mcp` serves your library to any [MCP](https://modelcontextprotocol.io/)
client, so you can ask about your reading in plain language. For Claude
Desktop, pack it as an extension:

```bash
uv run python scripts/build_mcpb.py --launcher  # for this machine: dist/ook-<version>-launcher.mcpb
```

and install it from Settings > Extensions. For Claude Code, with ook
installed as a tool: `claude mcp add ook -- ook-mcp`. Reading tools cannot
write, tools that change something are always shown by name, and files go
only into the output folder. [The MCP guide](docs/mcp.md) has both builds,
the tools and prompts, and the rest.

## Configuration

In `.env`, or the environment:

| Variable | Purpose |
|---|---|
| `HARDCOVER_API_TOKEN` | Hardcover API token: for resolve, enrich and sync. Keep it private: it acts as you. |
| `OOK_RATING_PRIORITY` | Which site's rating to use, e.g. `storygraph,hardcover,goodreads`. |
| `OOK_SOURCE_PRIORITY` | Which site's edition to trust when no two agree. |
| `OOK_DB` | Library location. Defaults to `data/ook.duckdb` in the checkout, or the per-user folder when installed. Pages and exports go in `output/` beside it. |
| `OOK_PLUGIN_PATH` | Extra folders to load plugins from. |
| `OOK_MCP_READ_ONLY` | `true` for an MCP server with no tool that changes anything. |

After changing a priority, run `ook merge`. Your library, `.env`, `data/`,
`export/` and every CSV are gitignored.

## Development

```bash
uv sync
uv run pytest
uv run ruff check
```

[CONTRIBUTING.md](CONTRIBUTING.md) says how to propose a change, and
[SECURITY.md](SECURITY.md) how to report a vulnerability privately.

Tests never touch the network, and never read a real export: the fixtures are
made-up files that reproduce each site's quirks, written by
`tests/make_fixtures.py`. The docs are tested too: every query in
[the cookbook](docs/cookbook.md) is run, and each page must name every
command, tool, prompt and table it covers.

## The name

ook is named after the Librarian of Unseen University, in Terry Pratchett's
Discworld novels: a wizard turned into an orangutan by a magical accident,
who refused to be turned back, since the new shape was better for reaching
high shelves. He keeps the most dangerous library on the Disc in order, and
says only "ook" -- which, depending on how it is said, means almost
anything. A tool for keeping your own books in order seemed his business.

## Attribution and affiliation

ook is an independent tool, not affiliated with or endorsed by Goodreads,
StoryGraph or Hardcover. Book metadata comes from
[Hardcover](https://hardcover.app) and [Open Library](https://openlibrary.org).
The name is the Librarian's word; ook is not affiliated with the Discworld
or its publishers.

The banner's illustration (`docs/images/banner-art.jpg`) is AI-generated,
made with MOSS-Image; the title and query card over it are drawn by
`docs/images/banner.html`, and the query's results are made up.

## License

[MIT](LICENSE)
