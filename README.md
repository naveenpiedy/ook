![ook: your books, your library.](docs/images/banner.jpg)

# ook

[![tests](https://github.com/naveenpiedy/ook/actions/workflows/tests.yml/badge.svg)](https://github.com/naveenpiedy/ook/actions/workflows/tests.yml)

Query, analyse and explore your reading -- from Goodreads, StoryGraph and
Hardcover at once -- from a CLI, or from an AI assistant over MCP. Both call
the same functions, so neither can drift from the other. Named after the
Librarian of Unseen University.

Three sites tracking one reading life drift apart: a book read on one is
still to-read on another, each picked a different edition, the ratings use
different scales. ook brings them together into one library -- one row per
book, one per read -- says where they disagree, and lets you correct what
they got wrong.

> **Status: in use, and growing.** Import, matching, merging, metadata and
> covers, sync from Hardcover, the book card, disagreements and corrections,
> shelves, the to-read export, reading statistics, series and the MCP
> server all work, as do picks, taste and a year-in-review page, covered by
> ~650 tests that never touch the network. Docs come next.

## Install

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/).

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

You also need a free [Hardcover](https://hardcover.app) API token, from your
Hardcover account's API settings page. Copy `.env.example` to `.env` and put
it there.

## Getting started

Export your library from each site you use:

- **Goodreads**: My Books > Import and export > Export Library (desktop site).
- **StoryGraph**: Manage account > Export StoryGraph Library.
- **Hardcover**: Settings > Export, in Hardcover's own CSV format (not the
  Goodreads-format one).

Put the files in one folder, and run the three stages:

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
| `ingest`, `resolve`, `enrich`, `sync`, `merge` | The pipeline |

A title is forgiving: case, punctuation, a leading "The" and small
misspellings do not matter, and a title matching several books lists them
rather than guessing.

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

When a site has it wrong and fixing it there is not worth it, correct it in
ook:

```console
$ ook disagreements --kind edition
$ ook correct hogfather --edition hardcover --note "read the paperback"
$ ook correct "importance of being earnest" --status read
$ ook correct hogfather --clear edition
```

An edition can be an ISBN, a Hardcover edition id, or a site's name for the
edition that site has.

## Bringing the to-read lists into line

`ook to-read-export` writes `goodreads.csv`, `storygraph.csv` and
`hardcover.csv` to `to-read/` in the output folder (or `--folder`). They are
in Goodreads' export format, which all three sites import: Goodreads under
My Books > Import and export, StoryGraph under Manage Account > Goodreads
Import, and Hardcover through its import, choosing Goodreads.

The list is the library's, after the merge and your corrections, not every
site's added together: a book you read on one site is not put back on
another's to-read list. Each file holds only the books that site does not
have at all, since importing a book a site already has can add it twice.
It lists the books with no ISBN, worth checking after the import, and any
to-read book a site has under another status, to change there by hand. A
book with neither an author nor an ISBN -- usually a duplicate record -- is
left out and listed, since no site could match it. A site whose export was
never imported gets no file. Export and import again afterwards, and a
second run should find nothing left to add.

## Series

`ook series` lists the series you are partway through: how many of its
books you have read, how many are out, the next one, and the next one still
to come. `ook series --name discworld` shows one series in full, with your
status for each book. `enrich` fetches each series' books from Hardcover,
and fetches them again once a month, as series grow.

Hardcover lists everything it holds in a series -- translations, duplicate
records, omnibuses, short stories between the novels -- so ook reads the
list: a series' books are the ones numbered 1, 2, 3, one per number, the
record most Hardcover readers have (or your own, if you have one there).
The next book is the first one out that you have not read, started or
given up on, so a gap earlier in a series comes before the latest. A book
with no release date or year, like an unannounced "Untitled", is upcoming.

## Picking what to read next

```console
$ ook pick
$ ook pick --mood funny --length medium
$ ook pick --genre "fantasy,humour" --limit 10
```

`pick` ranks your to-read list and says why for each book: the next book of
a series you are partway through first, then books by authors you rate
highly (an author you have not read counts as your average), then how well
its genres and moods fit your taste (see below), then what Hardcover's
readers think, then whatever has waited longest. Moods are
Hardcover readers' tags -- funny, dark, adventurous, tense -- and a book
needs every one asked for. A genre matches as part of a name, so fantasy
finds High Fantasy, and humor finds Humour. Short is under 250 pages, long
over 450. A book not yet published is never picked, and nor is a later book
of a series while an earlier one is on your list too -- whatever the
filters, so asking for something dark never hands you the third book of a
trilogy -- unless it is the next book of a series you are already reading.

## Your taste

```console
$ ook taste
$ ook taste --by genre --limit 15
```

`taste` lists the authors, genres and moods you rate furthest above and
below your usual, and your own moods from StoryGraph reviews beside
Hardcover readers'. Each is measured against your average over the books
that carry any of that kind: comics with no genres, rated lower, would
otherwise make every genre look good. A small sample is pulled towards that
average, as if three more books at it had been read, so one 5-star book is a
hint and twenty are a taste. Only rated, read books count; Humor and Humour
are one genre.

## The year in review

```console
$ ook year-in-review --year 2026
```

writes `year-in-review-2026.html` to the output folder: the year in numbers
against the year before, books month by month, every cover in the order you
finished them, highlights (highest and lowest rated, longest, fastest, where
you and Hardcover's readers differ most), your ratings against your
all-time spread, authors and the ones new to you, genres and moods marked
with your taste, and the series you read from. The numbers are `stats`'.

It is one file with no script. Covers are linked from Hardcover, so they
show when you are online; offline, each book is a tile in its cover colour
with its title. Nothing is fetched to write it.

## The library

| Table | One row per |
|---|---|
| `books` | Book: your merged status and rating, each site's status and rating, Hardcover's description, genres, moods, content warnings, series and cover |
| `reads` | Read, re-reads separate: dates, the edition, which sites recorded it |
| `editions` | Edition you read or own |
| `book_contributors` | Person credited on a book, with their role: author, translator, penciller... |
| `book_series` | Series a book belongs to, with its number |
| `book_shelves` | Shelf a book is on, and which sites have it there |
| `my_impressions` | Book you recorded moods, pace or character answers for |
| `corrections` | Fix you made in ook |
| `book_identity` | Row from a site, and how it was matched to a book |

Join them on `book_id`. Every table and column describes itself:
`ook describe-schema` shows the tables, a table's columns, or the values a
column actually holds.

## Browsing it

```console
$ ook ui
```

opens DuckDB's own web UI on your library: a SQL notebook and table browser.
It runs until you stop it with Ctrl+C, and holds the library while it runs.

## Using it from an AI assistant

`ook-mcp` serves your library to any [MCP](https://modelcontextprotocol.io/)
client, so you can ask about your reading in plain language. It lists
`describe_schema`, `query`, `overview`, `sync`, `correct`, `to_read_export`
and `year_in_review`; `book`, `stats`, `series`, `pick`, `taste`,
`disagreements` and `corrections` are found through its tool search. It also
offers prompts for a year in review, what to read next, a taste profile, an
author deep dive and catching up with Hardcover.

For Claude Desktop, pack it as an extension and install it from Settings >
Extensions. There are two builds:

```bash
uv run python scripts/build_mcpb.py --launcher  # -> dist/ook-<version>-launcher.mcpb
uv run python scripts/build_mcpb.py             # -> dist/ook-<version>.mcpb
```

- **Launcher**, for your own machine: it starts the `ook-mcp` you installed
  as a uv tool, so changes to ook reach Claude Desktop when you restart it,
  with nothing to reinstall. It names this machine's `ook-mcp`, so it works
  only here.
- **Self-contained**, to install anywhere with uv: it carries its own copy of
  the code, so after changing ook, build and install it again.

Either way, the extension asks for the path to your `data/ook.duckdb`, your
Hardcover token, and your priority settings -- keep those the same as your
`.env`.

For Claude Code, with ook installed as a tool:

```bash
claude mcp add ook -- ook-mcp
```

Reading tools run on a connection DuckDB keeps read-only, no tool can reach
your files through the database, and the import and lookup commands are not
offered at all. Set `OOK_MCP_READ_ONLY=true` for a server that changes nothing.

## Configuration

In `.env`, or the environment:

| Variable | Purpose |
|---|---|
| `HARDCOVER_API_TOKEN` | Hardcover API token: for resolve, enrich and sync. |
| `OOK_RATING_PRIORITY` | Which site's rating to use, e.g. `storygraph,hardcover,goodreads`. |
| `OOK_SOURCE_PRIORITY` | Which site's edition to trust when no two agree. |
| `OOK_DB` | Library location. Defaults to `data/ook.duckdb` in the checkout. |
| `OOK_PLUGIN_PATH` | Extra folders to load plugins from. |
| `OOK_MCP_READ_ONLY` | `true` for an MCP server with no tool that changes anything. |

After changing a priority, run `ook merge`. Your library, `.env`, `data/`,
`export/` and every CSV are gitignored.

## Development

```bash
uv sync
uv run pytest
```

Tests never touch the network, and never read a real export: the fixtures are
made-up files that reproduce each site's quirks, written by
`tests/make_fixtures.py`.

## Attribution and affiliation

ook is an independent tool, not affiliated with or endorsed by Goodreads,
StoryGraph or Hardcover. Book metadata comes from
[Hardcover](https://hardcover.app) and [Open Library](https://openlibrary.org).
The name is the Librarian's word; ook is not affiliated with the Discworld
or its publishers.

## License

[MIT](LICENSE)
