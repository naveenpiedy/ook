# Data model

One DuckDB file holds one person's reading. Everything in it describes
itself: `ook describe-schema` lists the tables, a table's columns with what
each means, and the values a column actually holds. This page is the map.

## How the data flows

```mermaid
flowchart LR
    exports[Exports from Goodreads,<br>StoryGraph, Hardcover] -->|ingest| staging[Staging tables<br>one row per export row]
    api[Hardcover API] -->|sync| staging
    staging -->|resolve| identity[book_identity<br>which book each row is]
    identity -->|enrich| caches[Caches<br>books, editions, series]
    identity -->|merge| library[The library<br>books, reads, editions, ...]
    caches -->|merge| library
    corrections[corrections<br>your fixes] -->|merge| library
```

- **Staging is faithful.** Each site's export is kept as the site said it,
  one typed row per export row, nothing merged and nothing corrected. A
  newer export from a site replaces that site's rows whole.
- **The library is derived.** `merge` rebuilds the library tables whole from
  staging, the caches and your corrections, every time, by the rules in the
  README. Never edit them: change a rule, an input, or add a correction, and
  merge again.
- **Corrections are the one thing nothing derives.** They are yours, kept
  apart, and survive every import, sync and merge.

## The library

Join on `book_id`: the Hardcover book id, or for the rare book Hardcover
does not have, a stable negative id made from its title and author.

| Table | One row per | Holds |
|---|---|---|
| `books` | Book: the work, across editions and sites | Your merged status and rating, each site's status and rating beside it, dates, read count, and Hardcover's description, genres, moods, content warnings, series, pages, readers' rating and cover |
| `reads` | Time you read a book; re-reads are separate | Start and finish dates, status (read, reading, paused or dnf), the edition read, and which sites recorded it |
| `editions` | Edition you read or own | Format, ISBNs, pages, publisher, language, cover, and how many times you read it |
| `book_contributors` | Person credited on a book | Their name and role: Author, Translator, Illustrator, Narrator, Penciller... |
| `book_series` | Series a book belongs to | Its position; a book can be in several, such as Discworld and Discworld - Death |
| `book_shelves` | Book on a shelf | Goodreads shelves, StoryGraph tags and Hardcover lists as one, and which sites have it there |
| `my_impressions` | Book you recorded impressions of | Your own moods, pace and character answers from StoryGraph reviews, and moods and warnings you tagged |
| `book_identity` | Row of an export | The book it was matched to, and how: Hardcover's own row, your Hardcover library, ISBN, search, Open Library, or not yet |
| `corrections` | Fix you made in ook | A book's status or rating, or a read's edition, with your note |

Some things worth knowing:

- **Statuses** are one vocabulary everywhere: `read`, `reading`, `paused`,
  `want` and `dnf`. `books.status` is the merged one; `goodreads_status`,
  `storygraph_status` and `hardcover_status` say what each site has, and
  are NULL where a site does not have the book.
- **Genres and moods in `books`** are Hardcover readers' tags, not yours;
  yours are in `my_impressions`. Both are lists: `unnest` them to count.
- **A to-read book has no edition.** Which one you will read is not
  decided, so `editions` holds only what you read or own.
- **`book_series` holds only your own books.** For a series' full list,
  `ook series` reads `hardcover_series_books` (below).
- **`sources`** in `books`, `reads`, `editions` and `book_shelves` lists the
  sites that contributed the row.

## Staging

Each site's export, as it came. `staged_books` lines the three up on the
columns they share -- `title`, `authors`, `series`, `series_position`,
`isbn13`, `isbn10`, `status`, `my_rating`, `date_added`, `date_started`,
`date_finished`, `pages`, `owned`, `review` -- one row per export row, so a
book on three sites appears three times.

| Table | Holds |
|---|---|
| `staging_goodreads` | Goodreads' export: one row per book on your shelves, with only the latest finish date and a read count |
| `staging_storygraph` | StoryGraph's export: every dated read, moods, pace and character answers, tags |
| `staging_hardcover` | Hardcover's export: one read per book, lists, genres and moods |
| `staging_hardcover_reads` | Every read Hardcover's API records, from `sync`, each with its edition |
| `staged_books` | The three side by side (a view) |
| `imports` | The file last imported from each site |

## Caches

Answers from Hardcover and Open Library, kept so a second run asks only
about what is new. They are internal: queryable, but not where answers live.
`ook describe-schema --include-internal` lists them.

| Table | Holds |
|---|---|
| `isbn_lookups` | Every ISBN asked of Hardcover, and the edition it named |
| `title_lookups` | Every title and author searched for, and what was decided |
| `hardcover_library_matches` | Rows matched by title and author to a book in your own Hardcover library |
| `hardcover_books` | Hardcover's metadata for each book |
| `hardcover_editions` | Hardcover's metadata for each edition |
| `hardcover_series` | Each series a book of yours belongs to |
| `hardcover_series_books` | Every book Hardcover lists in those series, duplicates and translations included |
| `metadata_fallbacks` | The fuller record and Open Library work used to fill a thin record's gaps |
| `sync_state` | The schema version and fingerprint |

## Changing the schema

`src/ook/core/schema.sql` describes the schema as it is now, and a new
library is made straight from it. A new table reaches an existing library on
its own. A change to an existing table also needs a numbered migration in
`src/ook/core/migrations.py` -- the module's docstring says how -- applied
when any command or the MCP server next opens the library. Every table and
column needs a description, and every table belongs in
`catalog.PUBLIC_RELATIONS` or `INTERNAL_RELATIONS`; tests check both.
