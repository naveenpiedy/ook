# ook

Query and explore one person's reading -- exported from Goodreads, StoryGraph
and Hardcover, kept current from Hardcover's API -- from a CLI (`ook`) and an
MCP server (`ook-mcp`). The books
counterpart of Project Summer (github.com/naveenpiedy/projectsummer), whose
generic core (registry, CLI generation, DuckDB sessions, query, catalog) was
copied here rather than shared. One user per DuckDB file, nothing personal or
machine-specific in the repo.

## Commands

```bash
uv sync                          # includes dev deps (pytest)
uv run pytest                    # ~690 tests, ~120s, no network
uv run ook --help                # CLI, generated from the registry
uv run ook ingest export         # import every export in a folder
uv run ook resolve               # place rows on Hardcover books (network)
uv run ook enrich                # metadata and covers (network)
uv run ook sync                  # refresh from Hardcover's API (network)
uv run ook merge                 # rebuild the library tables, no network
uv run ook stats / series / pick / taste    # look at it
uv run ook year-in-review --year 2026       # HTML page under data/output/
uv run ook to-read-export        # a Goodreads-format CSV per site
uv run ook-mcp                   # MCP server over stdio
```

The real library is `data/ook.duckdb` in this checkout (gitignored); real
exports live in `export/` (gitignored). Don't run write commands against the
real library without asking.

## Where things are

| Path | Role |
|---|---|
| `src/ook/core/registry.py` | `@plugin` decorator, validation, discovery |
| `src/ook/core/plugins/` | Built-in features, one decorated function each |
| `src/ook/cli.py` | Typer app generated from the registry |
| `src/ook/mcp_server.py` | FastMCP server generated from the registry (`ook-mcp`) |
| `src/ook/prompts.py` | MCP prompts: text templates, pinned by `test_mcp_server.py::OFFERED_PROMPTS` |
| `manifest.json`, `scripts/build_mcpb.py` | Claude Desktop extension; keep the manifest's version equal to pyproject's |
| `src/ook/core/db.py` | Connections, sessions, schema bootstrap and applying migrations |
| `src/ook/core/migrations.py` | Numbered changes to existing tables; how to add one |
| `src/ook/core/schema.sql` | Every table, view and column description |
| `src/ook/core/ingest.py` | Recognising and parsing each site's export into staging |
| `src/ook/core/resolve.py` | Placing staged rows on Hardcover books; title/author matching |
| `src/ook/core/enrich.py` | Book and edition metadata, with fallbacks for thin records |
| `src/ook/core/merge.py` | The merge rules, and rebuilding the library tables |
| `src/ook/core/sync.py` | Fetching the Hardcover library through the API |
| `src/ook/core/plugins/books.py` | The book card |
| `src/ook/core/plugins/corrections.py` | disagreements, correct, corrections |
| `src/ook/core/stats.py`, `plugins/stats.py` | Counts by year or month, and the rules for what is unknown; shared with the review page |
| `src/ook/core/series.py`, `plugins/series.py` | Which entries are a series' books, and what is next; shared with pick |
| `src/ook/core/plugins/pick.py` | pick: filters and the ranking, each pick with its reasons |
| `src/ook/core/taste.py`, `plugins/taste.py` | Scoring authors, genres and moods against baselines; shared with pick |
| `src/ook/core/review.py`, `plugins/review.py` | The year-in-review page: gathering, inline SVG, escaping |
| `src/ook/core/exporting.py`, `plugins/exports.py` | to-read-export: Goodreads-format files for each site |
| `src/ook/core/hardcover.py`, `openlibrary.py`, `http.py` | API clients; every request goes through `PoliteSession` |
| `src/ook/core/querying.py`, `catalog.py` | `query` and `describe_schema` |
| `tests/make_fixtures.py` | Writes `tests/fixtures/*.csv`; a test checks they match |
| `docs/*.md` | CLI guide, MCP guide, cookbook, data model, troubleshooting; `test_docs.py` checks each names what it covers |
| `docs/cookbook.md` | Query recipes; `test_cookbook.py` runs every one on the fixture library |
| `docs/images/banner.html` | The README banner: Naveen's illustration (`banner-art.jpg`, made with MiniMax H3) with the title and query card laid over it; how to redraw is in the file |

## Rules the code depends on

Inherited from Project Summer, and still true here:

- **Plugins** are functions with `@plugin(...)`, full type hints and a
  Google-style docstring, returning a `core.results.Result` subclass with a
  docstring under every field. `access="read"` is enforced by running on a
  read-only connection; anything that writes is `access="write"`. Changing
  what MCP would expose changes the pinned list in
  `tests/test_registry.py::test_exactly_these_builtins_are_offered_over_mcp`.
- **stdout is reserved.** Plugins never print; use `progress.track` / `note`.
- **Connections.** Plugins call `db.get_connection()` / `db.query()`, never
  open their own.
- **Schema.** `schema.sql` describes the schema as it is now; a new library
  is made straight from it. Everything there is `IF NOT EXISTS`, re-applied
  only when its fingerprint changes, so a new table reaches an existing
  library on its own. A change to an existing table -- adding, renaming,
  dropping or retyping a column -- goes in `schema.sql` *and* as a numbered
  migration appended to `core/migrations.py` (how-to in that module's
  docstring). Migrations run in order when any `ook` command or the MCP
  server opens a library, each in its own transaction, then `schema.sql` is
  re-applied for descriptions and views. Never edit a committed migration.
  For the merged tables a new column is enough (the next merge fills it);
  for staging, caches and `corrections` the migration must carry the data
  across -- try it on a copy of the real library first. No foreign keys.
  Every table and column needs a `COMMENT ON` (a test enforces it), and
  every table goes in `catalog.PUBLIC_RELATIONS` or `INTERNAL_RELATIONS` (a
  test enforces that too). Migrations are our own small runner, not
  Alembic: Naveen's choice (2026-12-09), as ook has no SQLAlchemy models and
  must upgrade itself on open.
- **Bulk writes** go through one JSON document and `json_transform`, not
  `executemany` (see `ingest._store`).
- **Distributable.** No hardcoded paths or usernames; config comes from env
  vars or `.env` via `config.py`. Never commit `.env`, `*.duckdb`, `data/`,
  `export/` or any real export.

Specific to ook:

- **Staging is faithful.** A staging table holds one typed row per export row,
  as the site said it -- nothing merged, nothing corrected. Disagreements
  between sites are resolved later, in merged tables, so every decision can
  be revisited without re-exporting.
- **One status vocabulary**: `read`, `reading`, `paused`, `want`, `dnf`. An
  unknown status in an export is an error, not a guess.
- **Shared column names.** Each staging table carries `title`, `authors`,
  `series`, `series_position`, `isbn13`, `isbn10`, `status`, `my_rating`,
  `date_added`, `date_started`, `date_finished`, `pages`, `owned`, `review`,
  so `staged_books` can put them side by side. A site that lacks one keeps the
  column as NULL.
- **Network.** All HTTP goes through `http.PoliteSession` (pacing, retries
  on 429/5xx/connection errors only). Hardcover: ~1 request a second,
  5,000 a day; GraphQL errors arrive inside 200 responses and must raise,
  never read as "not found", because a not-found answer is cached.
- **Matching is strict.** A title/author match needs both to agree;
  subtitles count only when one side has none. Uncertain rows are left
  unplaced, never guessed. `resolve.text_key` mirrors the `ook_text_key`
  SQL macro (a test checks).
- **The library tables are derived.** `books`, `reads`, `editions`,
  `book_contributors`, `book_series`, `book_shelves` and `my_impressions`
  are rebuilt whole by `merge_all`; never edit them in place, change the
  rules or the inputs instead. The user's own fixes live in `corrections`,
  the one table nothing derives.
- **New write plugins over MCP** must be listed directly (write tools always
  are) and pinned in both `test_registry.py` and `test_mcp_server.py`. Any
  file a plugin writes goes under `config.output_dir()`, and a `Path`
  parameter is confined there by the server.
- **Settings.** `OOK_SOURCE_PRIORITY` (edition tie-break) and
  `OOK_RATING_PRIORITY`, both read via `config`. `tests/conftest.py` keeps the
  developer's `.env` out of every test.
- **Plugin modules are reloaded by discovery,** so a result model shared by
  several plugins must live in a core module (see `merge.MergeResult`), or
  pydantic sees two classes of one name.
- **Tests never read a real export, or the network.** Fixtures are invented rows that
  reproduce real quirks; change them via `make_fixtures.py`.
- **DuckDB 2.0**: lambdas use `lambda x: ...`, not `x -> ...`; `PRAGMA` is no
  longer parsed as a SELECT, so `query` refuses it.

## Repository

Private on GitHub at naveenpiedy/ook (set up 2026-12-09); only Naveen has
access. CI (`.github/workflows/tests.yml`) runs the tests on Ubuntu for
Python 3.11-3.14 and on Windows for 3.14, on every push to `main` and every
pull request. A ruleset, "Protect main", blocks force-pushes and deleting
`main`; ordinary pushes go straight in. Dependabot raises security alerts
and fixes, and weekly update pull requests for uv packages and Actions
(`.github/dependabot.yml`). Actions may only use GitHub-owned and verified
actions plus `astral-sh/setup-uv`: a workflow needing another action needs
it allowed in the repository's Actions settings first. The default workflow
token is read-only.

## On Naveen's machine

- The CLI is a uv tool, editable from this checkout (like `summer`):
  `uv tool install --editable . --with "fastmcp>=4.1.2,<5"`, so `ook` works
  in any folder and code changes apply at once. Run from elsewhere it uses
  this checkout's `data/` and `.env`.
- Claude Desktop (and its Code tab) gets ook as a **desktop extension**, as
  Summer is, by Naveen's choice (2026-12-09) -- not as a local server entry
  in `claude_desktop_config.json`. It is the **launcher** build
  (`scripts/build_mcpb.py --launcher`): the extension starts the uv tool's
  editable `ook-mcp`, so code changes need only a Claude Desktop restart,
  never a reinstall. Rebuild and reinstall only if the tool's path or the
  manifest's settings change. Its settings carry the library path, token
  and priorities, and must match `.env`.

## Style

As Project Summer: docstrings and comments explain *why*, in full sentences,
British spelling. Error messages say what to do next. Commit subjects are
imperative and short.

## Merge rules (decided with Naveen)

The merge's rules are decisions, not implementation details: change them
only with Naveen.

- A book is the work, across editions and sites, keyed by Hardcover book id
  (a stable negative id for one Hardcover lacks). A book on one site only
  is kept.
- **Status**: furthest along wins (read > dnf > reading > paused > want),
  but a dnf on StoryGraph or Hardcover beats a Goodreads read (Goodreads has
  no dnf). A finish date means read.
- **Rating**: the first site in `OOK_RATING_PRIORITY` that has one; every
  site's rating kept beside it. Naveen: storygraph,hardcover,goodreads.
- **Reads**: dates are not a preference. Reads on different sites within 7
  days are one read (the agreed date; on a tie the later, as Goodreads runs
  a day early); further apart they are re-reads. Counted but undated reads
  (Goodreads "read twice") are kept with no dates. Synced Hardcover reads
  each carry their own edition and beat the export's single dates.
- **A read's edition**: one two sites agree on, otherwise the first site in
  `OOK_SOURCE_PRIORITY` that names one. Naveen: goodreads,storygraph,hardcover.
  To-read books have no edition: which one will be read is not decided.
- **Shelves**: one shelf per letters-and-digits key across sites, named as
  Hardcover names it if any book has it there; Goodreads' read, to-read and
  currently-reading shelves are statuses and left out.
- **Corrections** (status, rating, a read's edition) are applied on top of
  all of the above.

## Current state (2026-12-09)

**Built**, all tested and on `main`:

| Command | What it does |
|---|---|
| `ingest` | Import Goodreads, StoryGraph and Hardcover exports into staging |
| `resolve` | Place every row on a Hardcover book (library, ISBN, search, Open Library) |
| `enrich` | Hardcover metadata for books and editions; thin records borrow, Open Library fills gaps |
| `sync` | Whole Hardcover library via the API, every read with its edition |
| `merge` | Rebuild the library tables from staging by the rules above |
| `overview`, `describe-schema`, `query`, `ui` | Look at the library |
| `book` | The book card: merged book, each site's view, reads, editions, shelves, impressions |
| `disagreements` | Status, rating, edition and date differences between sites |
| `correct`, `corrections` | Fixes in ook that survive re-imports and syncs |
| `to-read-export` | A Goodreads-format CSV per site of the to-read books it lacks |
| `stats` | Reads, re-reads, DNFs, pages, formats, ratings and pace by year or month |
| `series` | Series in progress and the next book of each, or one series in full |
| `pick` | What to read next from the to-read list, by mood, genre and length, with reasons |
| `taste` | Authors, genres and moods rated above or below the reader's usual, shrunk for small samples |
| `year-in-review` | One HTML page for a year: numbers, months, covers, highlights, ratings, authors, tags, series |

Over MCP: `describe_schema`, `overview`, `query`, `sync`, `correct`,
`to_read_export` and `year_in_review` are listed; `book`, `stats`, `series`,
`pick`, `taste`, `disagreements` and `corrections` are found by search.
Prompts: year_in_review, what_should_i_read_next, taste_profile,
author_deep_dive, catch_up. The README is the front page: banner, install,
getting started, what it does, merge rules, configuration, and links to
`docs/` (using-the-cli, mcp, cookbook, data-model, troubleshooting), which
hold the detail.

**The real library**: 118 books (57 read, 59 to-read, 1 reading, 1 dnf), 62
reads, 57 editions, 14 shelves, 43 series fetched (11 in progress), impressions for 13 books, 1 correction
(Hogfather's read edition: the 1996 Harper mass-market paperback; all three
sites wrongly say Kindle). 7 books lack a cover and 14 a description: Batman
single issues, the unannounced Percy Jackson #8, an authorless Norse
Mythology duplicate in the Hardcover library, a Subtle Art gift-edition
record. In `data/output/`: `year-in-review-2026.html` (14 books, written after
the Art of Batting fix) and `to-read/`, the to-read export's three files,
not yet imported on the sites (import Hardcover's first and check it).

**Known data issues, Naveen's to fix on the sites if he wants**:
`disagreements` finds 15 status differences (books Hardcover still has as
to-read: 11 Batman issues, three Christies, Men at Arms) and 17 edition
differences. The Art of Batting was split in two: Goodreads has it twice,
and its read row's ISBN (9781399416542) is on Hardcover book 2257513, a
0-reader duplicate, while every other row is on 2354581. Fixed in the local
Goodreads export on 2026-12-09, at Naveen's request: the read row now
carries ISBN 9781399416566 and the to-read duplicate is gone (originals of
the export and the library in `data/backups/2026-12-09-art-of-batting/`).
Goodreads itself is unchanged, so a fresh Goodreads export brings the split
back until the same change is made there. ook has no `--same-as`
correction, by Naveen's choice. Goodreads has 20 to-read books
the other sites lack.

## Next steps

Everything Naveen set out on 2026-12-09 is built. Each step is planned and
agreed with him before building, and paused after.

1. **Recommendation engine** (waiting, by Naveen's choice). Open decision for Naveen: rank only the
   to-read list, or also discover books not in the library. Sketch: a small,
   explainable model learned from ~58 rated books (feature averages with
   shrinkage) scores candidates; candidates for discovery come from series
   in progress, favourite authors, Hardcover lists holding favourites, then
   Open Library subjects, cached; a "not interested" table keeps rejected
   suggestions away; check it by hiding the last 10 rated books.

Possible later: `writing-a-plugin.md` (as Summer has) if someone besides
Naveen writes ook plugins; `correct` setting a read's format (29 of 61 reads
have none, which thins stats' formats before 2026); read status in the
to-read export.

Small things to keep in mind: new read tools want a line in the MCP prompts
that should use them; the MCP prompts mention tables by name, so renaming a
table means updating `prompts.py`. A new command must appear as `ook
<command>` in `docs/using-the-cli.md`, a new MCP tool or prompt by name in
`docs/mcp.md`, and a new table in `docs/data-model.md`: `test_docs.py`
fails otherwise. A renamed column breaks the cookbook's tests, on purpose.

## History

All on 2026-12-09, in this order: skeleton and ingest; resolve (swapped
ahead of the merge, because ISBNs alone link only about half the rows);
merge and enrich together; sync; MCP server and packaging; the book card;
disagreements and corrections; shelves and impressions; the README banner;
migrations; the to-read export. The export was decided with Naveen: the
list is the merged library's want books (so a book read anywhere is never
re-added), each site gets only the books it lacks entirely (re-importing
duplicates on StoryGraph and may reshelve on Goodreads), read status is
left out, and a site never imported gets no file. How Hardcover's import
treats it was unknown when built: import its file first and check. Then
stats, whose rules are in its module docstring: a read belongs to the
period it finished, undated reads only to the total, a DNF adds no pages
or rating, ratings are per book, pace only from reads with both dates.
Then series: enrich caches every series of a library book whole in
`hardcover_series` and `hardcover_series_books` (Hardcover's full list,
noise included, refetched after 30 days) and the series command picks one
book per whole-number position -- the library's, else the canonical record
with the most users, omnibus flags only breaking ties (Hardcover marks The
Lost Hero one) -- so the rule can change without refetching. A position
with only duplicate records is skipped (a misnumbered translation); an
undated book borrows its duplicates' dates, else is upcoming, never
inferred from later books (Camp Half-Blood is a reading order).
Then pick: the series logic moved to `core/series.py` so pick shares it.
Ranking, as agreed: next in a series in progress first, then the reader's
average for the author (an unread author counts as the overall average),
then Hardcover readers' rating, then longest waiting. Moods must all match;
a genre matches as part of a name, "-our" folded to "-or"; short is under
250 pages, long over 450; unpublished books are never picked. A later
book of its main series waits while an earlier published one is on the
to-read list, whatever the filters, Discworld included (Naveen's call),
unless it is next in a series in progress; the earlier book's reasons name
what follows it. Then taste, as agreed: only rated reads; each kind
(author, genre, Hardcover mood, the reader's own StoryGraph mood) measured
against the average of rated books carrying any tag of that kind, since
untagged comics rated lower would flatter every tag; shrunk as if three
more books at the baseline were read; genres folded as pick folds them.
Pick gained a taste-fit step after the author rating: the mean difference
of a book's genres and moods with two or more books behind them.
Then the year-in-review page, as agreed: covers linked from Hardcover, not
downloaded (no network to build it; a tile in the cover colour when one
cannot load), one file with inline SVG and no script, plain facts (the MCP
prompt writes the prose), numbers from core/stats.py so it agrees with
stats. Writing it found a series bug, fixed: Hardcover files duplicates at
wrong positions, and their links claimed a library book at several; each
book now sits at one position (its own record's, then the record itself,
then a duplicate's link). Poirot went from 10 of 45 to 7, Discworld 22 to 20.
Then the docs, as agreed: five pages under `docs/` modelled on Summer's
(no plugin guide yet), the README slimmed to a front page linking to them,
a cookbook of 24 recipes run as tests on the merged fixture library, and
tests that each page names every command, tool, prompt and table, and that
links between pages resolve. The
series fields come from introspecting Hardcover's API: its docs site
refuses automated fetches.
Hardcover's API: `me`, `user_books` with `user_book_reads`, `lists`,
`editions` (by ISBN or id), `books` (by id), `series` (by id, with
`book_series`: position, featured, compilation, and each book's
`canonical_id` and `users_count`), `search`; status ids 1 want,
2 reading, 3 read, 4 paused, 5 dnf, 6 ignored (left out). Open Library:
`search.json` and `works/<id>.json`, no key.
