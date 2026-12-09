# ook

Query and explore one person's reading -- exported from Goodreads, StoryGraph
and Hardcover -- from a CLI (`ook`), and later an MCP server. The books
counterpart of Project Summer (github.com/naveenpiedy/projectsummer), whose
generic core (registry, CLI generation, DuckDB sessions, query, catalog) was
copied here rather than shared. One user per DuckDB file, nothing personal or
machine-specific in the repo.

## Commands

```bash
uv sync                          # includes dev deps (pytest)
uv run pytest                    # ~270 tests, ~15s, no network
uv run ook --help                # CLI, generated from the registry
uv run ook ingest export         # import every export in a folder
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
| `src/ook/core/db.py` | Connections, sessions, schema bootstrap |
| `src/ook/core/schema.sql` | Every table, view and column description |
| `src/ook/core/ingest.py` | Recognising and parsing each site's export into staging |
| `src/ook/core/resolve.py` | Placing staged rows on Hardcover books; title/author matching |
| `src/ook/core/enrich.py` | Book and edition metadata, with fallbacks for thin records |
| `src/ook/core/merge.py` | The merge rules, and rebuilding the library tables |
| `src/ook/core/sync.py` | Fetching the Hardcover library through the API |
| `src/ook/core/plugins/books.py` | The book card |
| `src/ook/core/plugins/corrections.py` | disagreements, correct, corrections |
| `src/ook/core/hardcover.py`, `openlibrary.py`, `http.py` | API clients; every request goes through `PoliteSession` |
| `src/ook/core/querying.py`, `catalog.py` | `query` and `describe_schema` |
| `tests/make_fixtures.py` | Writes `tests/fixtures/*.csv`; a test checks they match |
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
- **Schema.** Everything in `schema.sql` is `IF NOT EXISTS`, re-applied only
  when its fingerprint changes. New tables reach existing databases; new or
  changed columns need a `SCHEMA_VERSION` bump in `db.py` and a rebuild --
  cheap today (re-run `ook ingest export`), dearer once enrichment exists.
  No foreign keys. Every table and column needs a `COMMENT ON` (a test
  enforces it), and every table goes in `catalog.PUBLIC_RELATIONS` or
  `INTERNAL_RELATIONS` (a test enforces that too).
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
  `book_contributors` and `book_series` are rebuilt whole by `merge_all`;
  never edit them in place, change the rules or the inputs instead. The
  user's own fixes live in `corrections`, the one table nothing derives.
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

## Build plan

Work goes step by step: plan agreed first, pause after each step.

1. **Done (2026-12-09):** skeleton, staging schema, `ook ingest` for all
   three sites, `overview` / `describe-schema` / `query`.
2. **Done (2026-12-09): resolve.** Swapped ahead of the merge, because the
   sites mostly track different editions, so ISBNs alone link only about
   half the rows and titles alone make false matches. `book_identity` places
   every staged row on a Hardcover book: your Hardcover export, then your
   Hardcover library by title and author (beats ISBN, because Hardcover has
   duplicate records and the one you chose should win), then ISBN, then
   Hardcover search, then Open Library. Lookups are cached by what was asked
   (ISBN, or title + author key), never by row number, since re-imports
   renumber rows. On the real library: 324 rows, all placed, 119 books.
3. **Done (2026-12-09): merge and metadata** (the old steps 3 and 4,
   together so `books` came out complete). `ook enrich` caches Hardcover
   metadata by id (`hardcover_books`, `hardcover_editions`); a thin record
   (one of Hardcover's duplicates) borrows from a fuller record of the same
   title and author, and Open Library fills a cover or description still
   missing (`metadata_fallbacks`). No author known means no borrowing.
   `ook merge` rebuilds `books`, `reads`, `editions`, `book_contributors` and
   `book_series` from staging, with no network; ingest, resolve and enrich
   all end with it. Rules, decided with Naveen:
   - a book is the work; to-read needs no edition (editions sites attach to
     to-read rows are dropped, kept in staging). A read has an edition when
     one is known;
   - a read's edition: one two sites agree on, otherwise the first site in
     `OOK_SOURCE_PRIORITY` that names one;
   - rating: the first site in `OOK_RATING_PRIORITY` with one; every site's
     rating kept beside it;
   - status: furthest along wins, but a dnf on StoryGraph or Hardcover beats
     a Goodreads read; a finish date means read;
   - dates are not a preference: reads on different sites within 7 days are
     one read (the agreed date; on a tie the later, as Goodreads runs a day
     early), further apart they are re-reads. Counted but undated reads
     (Goodreads "read twice") are kept as reads with no dates;
   - a book on one site only is kept.
   On the real library: 119 books, 63 reads, 56 editions; 7 books without
   a cover and 14 without a description: Batman single issues, plus the
   unannounced Percy Jackson #8, an authorless Norse Mythology duplicate in
   the Hardcover library, and a Subtle Art gift-edition record.
4. Merged into step 3.
5. **Done (2026-12-09): sync.** `ook sync` fetches the whole Hardcover
   library through the API (3 requests for ~100 books) and replaces the
   Hardcover staging rows, then resolves anything new, enriches new books
   and merges. Every read goes to `staging_hardcover_reads` with its own
   edition; the merge prefers those to the export's single dates. Importing
   a Hardcover export empties that table. Status 6, Ignored, is left out of
   both sync and import. Goodreads and StoryGraph have no API: re-export.
   Offered over MCP (the only write tool), with the `catch_up` prompt.
6. **Done (2026-12-09): MCP server** (`ook-mcp`), prompts and the `.mcpb`
   packaging, copied from Project Summer. Lists describe_schema, overview,
   query and the write tools (sync, correct); other read tools (book,
   disagreements, corrections) are found through search. The pipeline
   (ingest, resolve, enrich, merge) is deliberately not offered. The
   extension cannot see `.env`, so the manifest passes the library path
   (required), the token and both priorities.
7. Plugins: not ported by default; Naveen does not want Summer's set copied
   for its own sake. Brainstormed 2026-12-09, in order of usefulness: book
   card, disagreements + corrections (Hogfather's edition is wrong on all
   three sites), to-read export across sites, stats, series progress,
   pick, taste (with shrinkage), year-in-review HTML report.
   - **Done (2026-12-09): `book`**, the book card: a title (forgiving) or
     book_id; merged book, each site's row and how it was matched, every
     read with its edition and which sites named it, editions, metadata
     with where it came from. Ambiguous titles list candidates, never guess.
   - **Done (2026-12-09): `disagreements`, `correct`, `corrections`.**
     disagreements lists status, rating, edition and date differences
     between sites (missing only on request), each with what the merge
     chose and which rule decided. Goodreads ratings count as different only
     a whole star off (it rounds); StoryGraph/Hardcover at 0.5. correct
     stores a status, rating or read edition in `corrections` (never derived,
     never touched by import/sync), applied by the merge on top of its
     rules; an edition can be an ISBN, a Hardcover edition id or a site
     name. On the real library: 16 status, 17 edition, 0 rating, 0 date.
   - **Done (2026-12-09): the data gaps.** `book_shelves` combines
     Goodreads shelves, StoryGraph tags and Hardcover lists, one shelf per
     letters-and-digits key, named the way Hardcover names it if any book
     has it there (one name per shelf across the library); Goodreads'
     read/to-read/currently-reading are statuses and left out.
     `my_impressions` holds what the reader recorded (StoryGraph moods,
     pace, character questions; Hardcover moods and warnings from the
     export -- sync's API gives none). Both built by the merge, both on the
     book card. Real library: 14 shelves, impressions for 13 books.
8. A recommendation engine, after that.
