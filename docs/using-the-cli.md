# Using the CLI

Every command is a plugin, and the CLI is generated from them, so `ook
--help` lists them all and `ook <command> --help` gives each one's options.
Two options work everywhere: `--json` prints the result as JSON instead of
tables, and `ook --db PATH <command>` uses another library than the default
(`data/ook.duckdb` in the checkout, or `OOK_DB`).

A title is forgiving wherever a command takes one: case, punctuation, a
leading "The" and small misspellings do not matter, and a title matching
several books lists them, with ids to ask again with, rather than guessing.

## Getting your reading in

Export from each site you use -- Goodreads: My Books > Import and export >
Export Library; StoryGraph: Manage account > Export StoryGraph Library;
Hardcover: Settings > Export, in Hardcover's own CSV format, not the
Goodreads-format one -- put the files in one folder, and:

```console
$ ook ingest export     # import every export in the folder
$ ook resolve           # work out which Hardcover book each row is
$ ook enrich            # descriptions, covers, genres, series, credits
```

**`ingest`** takes files or folders, in any order, and recognises each site
from its columns. A newer export from a site replaces everything imported
from that site before; importing the same file again changes nothing. It
reads only what the site wrote -- each site's rows are kept as they came, in
staging tables, and only merged later -- so it needs no network and no
token.

**`resolve`** places every imported row on a Hardcover book, most certain
evidence first: Hardcover's own rows, then your Hardcover library by title
and author, then ISBN, then Hardcover's search, then Open Library. A match by
title needs the title and an author both to agree; anything uncertain is
left unplaced rather than guessed. Answers are kept, so a second run asks
only about new rows. `--retry-unresolved` asks again about rows nobody
could place; `--no-open-library` skips Open Library.

**`enrich`** fetches each book's and edition's metadata from Hardcover:
description, release date, pages, readers' rating, genres, moods, content
warnings, series and every book in them, credits and covers. Where your
Hardcover record is a thin duplicate -- comic issues often are -- a fuller
record of the same book fills the gaps, and Open Library fills what is
still missing. Answers are kept; series are fetched again once a month, as
they grow. `--refresh` fetches everything again.

**`merge`** rebuilds the library tables from what was imported, by the rules
in the README. `ingest`, `resolve`, `enrich` and `sync` all merge when they
finish, so run `ook merge` yourself only after changing `OOK_RATING_PRIORITY`
or `OOK_SOURCE_PRIORITY`. It needs no network.

`resolve`, `enrich` and `sync` need `HARDCOVER_API_TOKEN` in `.env`, from a
free Hardcover account, whichever sites you track your reading on. They keep
to about one request a second, and everything fetched is saved as it
arrives, so an interrupted run carries on where it stopped. Lookups are
batched, so even a library of a few thousand books stays inside Hardcover's
5,000 requests a day.

Without a token, `ingest` and `merge` still give you a library: rows from
different sites are matched to each other by title and author, and statuses,
ratings, reads, `stats` and `query` work. Covers, descriptions, genres, moods
and series -- and `series`, `pick` and `taste`, which build on them -- wait
for `resolve` and `enrich`. Rows match best when your library is on
Hardcover too, since `resolve` looks there first: if you use only Goodreads
or StoryGraph, consider importing that export into Hardcover once.

## Checking the setup

```console
$ ook doctor
$ ook doctor --online
```

checks that ook is ready and says what to do next: the versions in use, the
`.env` read and whether its settings are valid, the library -- whether it is
there, opens and is current, and what is left to import, look up or enrich
-- the output folder, the Hardcover token, the MCP server's dependencies and
any plugins. It changes nothing, creates nothing and never shows the token.
`--online` also asks Hardcover whether it accepts the token, and whose it
is. It exits with 1 when a check fails, and 0 when there are only warnings.
Include its output in a bug report.

## Keeping it current

```console
$ ook sync
```

brings in what changed on Hardcover since your last import or sync: new and
removed books, statuses, ratings, reviews, and every read with the edition
read, re-reads included. It lists what changed, then enriches and merges.
Goodreads and StoryGraph have no API: for those, export again and run `ook
ingest`, then `ook resolve` for any new rows.

```console
$ ook overview
```

says what the library holds and what is left to do: books, reads and
editions, how many lack a cover or description, and for each site its file
and how many rows are still unplaced.

## One book

```console
$ ook book hogfather
$ ook book 100157
```

shows everything about one book: your status and rating and which site each
came from, every read with its dates and edition, each site's own view,
editions, shelves, the moods and answers you gave on StoryGraph, series,
cover and description.

## What to read next

```console
$ ook pick
$ ook pick --mood funny --length medium
$ ook pick --genre "fantasy,humour" --limit 10
```

`pick` ranks your to-read list and says why for each book: the next book of
a series you are partway through first, then books by authors you rate
highly (an author you have not read counts as your average), then how well
its genres and moods fit your taste, then what Hardcover's readers think,
then whatever has waited longest.

- **Moods** are Hardcover readers' tags -- funny, dark, adventurous, tense --
  and a book needs every one asked for. An unknown mood lists the ones your
  to-read books have.
- **Genres** match as part of a name, so fantasy finds High Fantasy, and
  humor finds Humour.
- **Length**: short is under 250 pages, medium 250 to 450, long over 450.
- A book not yet published is never picked -- one Hardcover lists with no
  release date, like an unannounced "Untitled", counts as not yet published,
  but a book with no Hardcover data at all counts as out -- nor a later book
  of a series
  while an earlier one is on your list too -- whatever the filters, so asking
  for something dark never hands you the third book of a trilogy -- unless
  it is the next book of a series you are already reading.

```console
$ ook series
$ ook series --name discworld
$ ook series --include-finished
```

`series` lists the series you are partway through: how many of its books you
have read, how many are out, the next one, and the next still to come.
`--name` shows one series in full, with your status for each book.

Hardcover lists everything it holds in a series -- translations, duplicate
records, omnibuses, short stories between the novels -- so ook reads the
list: a series' books are the ones numbered 1, 2, 3, one per number, your
own record if you have one there, otherwise the one most Hardcover readers
have. Each of your books sits at one number. The next book is the first one
out that you have not read, started or given up on, so a gap earlier in a
series comes before the latest. A book with no release date or year, like an
unannounced "Untitled", is still to come.

## Your taste

```console
$ ook taste
$ ook taste --by genre --limit 15
$ ook taste --by author --min-books 3
```

lists the authors, genres and moods you rate furthest above and below your
usual -- Hardcover readers' moods, and separately your own from StoryGraph
reviews. Each is measured against your average over the books that carry
any of that kind: comics with no genres, rated lower, would otherwise make
every genre look good. A small sample is pulled towards that average, as if
three more books at it had been read, so one 5-star book is a hint and
twenty are a taste. Only rated, read books count; Humor and Humour are one
genre.

## Looking back

```console
$ ook stats
$ ook stats --by month --year 2026
```

counts your reading by year or month: books finished and re-reads, DNFs,
pages and average length, average rating, formats, and pace -- median days a
book and pages a day -- from the reads with both a start and a finish date.
A read belongs to the period it finished in; a read a site counts but never
dated, like Goodreads' "read twice", counts in the total only. A DNF counts
as a DNF and nothing else, since how far it got is unknown.

```console
$ ook year-in-review --year 2026
```

writes `year-in-review-2026.html` to the output folder (`output/` beside
your library, so `data/output/` in the checkout), or
wherever `--output` says: the year in numbers against the year before, books
month by month, every cover in the order you finished them, highlights --
highest and lowest rated, longest, fastest, where you and Hardcover's
readers differ most -- your ratings against your all-time spread, authors
and the ones new to you, genres and moods marked with your taste, and the
series you read from. Its numbers are `stats`'. It is one file with no
script; covers are linked from Hardcover, so they show when you are online,
and offline each book is a tile in its cover colour with its title.

## When the sites disagree

```console
$ ook disagreements
$ ook disagreements --kind edition
$ ook disagreements --kind missing
```

lists the books whose sites give different statuses, ratings, editions read
or finish dates, each with what every site says and what the library uses
instead, and why. `--kind missing` lists books on some sites but not others,
which is left out by default since to-read lists differ so much.

When a site has it wrong and fixing it there is not worth it, correct it in
ook. A correction is kept apart from everything imported, applied on top of
the merge, and survives every re-import and sync:

```console
$ ook correct hogfather --edition hardcover --note "read the paperback"
$ ook correct "importance of being earnest" --status read
$ ook correct mort --rating 4.5
$ ook corrections
$ ook correct hogfather --clear edition
```

An edition can be an ISBN, a Hardcover edition id, or a site's name for the
edition that site has. With `--read-finished DATE`, an edition correction
applies to one read only.

## Matching your to-read lists across sites

```console
$ ook to-read-export
```

writes `goodreads.csv`, `storygraph.csv` and `hardcover.csv` to `to-read/` in
the output folder (or `--folder`). They are in Goodreads' export format,
which all three sites import: Goodreads under My Books > Import and export,
StoryGraph under Manage Account > Goodreads Import, and Hardcover through its
import, choosing Goodreads.

The list is the library's, after the merge and your corrections, not every
site's added together: a book you read on one site is not put back on
another's to-read list. Each file holds only the books that site does not
have at all, since importing a book a site already has can add it twice. It
lists the books with no ISBN, worth checking after the import; any book left
out for having neither an author nor an ISBN, usually a duplicate record;
and any to-read book a site has under another status, to change there by
hand. A site whose export was never imported gets no file. Import
Hardcover's first and check it; afterwards, export and import again, and a
second run should find nothing left to add.

## Looking at the data yourself

```console
$ ook describe-schema
$ ook describe-schema --table books
$ ook describe-schema --table books --column genres --search fant
$ ook query "SELECT status, count(*) FROM books GROUP BY 1"
$ ook ui
```

`describe-schema` goes one level at a time: the tables, then a table's
columns with what each means, then the values a column actually holds --
check a spelling there before filtering on it. `--include-internal` adds the
staging tables and caches. `query` runs one read-only `SELECT` and shows up
to 100 rows (`--max-rows` for more); [the cookbook](cookbook.md) has recipes,
and [the data model](data-model.md) says what each table holds. `ui` opens
DuckDB's own web UI on your library, a SQL notebook and table browser, until
you stop it with Ctrl+C.
