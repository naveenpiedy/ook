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
| `src/ook/core/db.py` | Connections, sessions, schema bootstrap |
| `src/ook/core/schema.sql` | Every table, view and column description |
| `src/ook/core/ingest.py` | Recognising and parsing each site's export into staging |
| `src/ook/core/querying.py`, `catalog.py` | `query` and `describe_schema` |
| `tests/make_fixtures.py` | Writes `tests/fixtures/*.csv`; a test checks they match |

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
- **Tests never read a real export.** Fixtures are invented rows that
  reproduce real quirks; change them via `make_fixtures.py`.
- **DuckDB 2.0**: lambdas use `lambda x: ...`, not `x -> ...`; `PRAGMA` is no
  longer parsed as a SELECT, so `query` refuses it.

## Style

As Project Summer: docstrings and comments explain *why*, in full sentences,
British spelling. Error messages say what to do next. Commit subjects are
imperative and short.

## Build plan

Work goes step by step: plan agreed first, pause after each step.

1. **Done (2026-12-09):** skeleton, staging schema, `ook ingest` for all
   three sites, `overview` / `describe-schema` / `query`.
2. **Merge** staging into `books` (works), `editions` and `reads`. Proposed
   rules, from the real exports, to agree before building:
   - status: the furthest-along wins, but a `dnf` from StoryGraph or
     Hardcover beats a Goodreads `read` (Goodreads has no DNF);
   - ratings and dates: Hardcover, then StoryGraph, then Goodreads, keeping
     every site's value so differences stay queryable;
   - the same read: finish dates within about a week (Goodreads dates run a
     day early, a timezone shift);
   - a book on one site only is kept, tagged with its source.
3. **Resolve** each book to a Hardcover id (ISBN first, then title and
   author), Open Library as the fallback.
4. **Enrich**: metadata, community genres and moods, series, authors.
5. **Sync** through the Hardcover API (re-reads need it; the export holds one
   read per book).
6. Plugins ported from Project Summer, then book-only ones; MCP server.
