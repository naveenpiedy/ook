# Changelog

What changed in each release, newest first. ook follows
[semantic versioning](https://semver.org/): until 1.0, a minor version may
change how the library is built, and says so here.

## 0.1.0 -- 2026-12-10

The first public release, on PyPI as `project-ook` (plain `ook` was taken);
the commands are `ook` and `ook-mcp`.

- Import exports from Goodreads, StoryGraph and Hardcover (`ingest`), place
  every row on a Hardcover book (`resolve`), fetch metadata and covers from
  Hardcover and Open Library (`enrich`), keep current from Hardcover's API
  (`sync`), and merge the sites by documented rules (`merge`).
- Look at it: `overview`, `book`, `stats`, `series`, `pick`, `taste`,
  `year-in-review`, `describe-schema`, `query` and `ui`.
- Fix what the sites got wrong: `disagreements`, `correct`, `corrections`.
- Match the sites' to-read lists: `to-read-export`.
- Check the setup with `ook doctor`: settings, the library, the output
  folder, the Hardcover token (with `--online`, against Hardcover), the MCP
  server's dependencies and plugins, each with what to do next. It changes
  nothing, and exits with 1 when a check fails.
- An MCP server, `ook-mcp`, and a Claude Desktop extension.
- Migrations, so an existing library upgrades itself when opened.

### Changed while preparing the release

For anyone who used ook before it was public:

- The package is `project-ook`. Reinstall the tool under that name
  (`uv tool uninstall ook`, then `uv tool install "project-ook[mcp]"`, or
  `--editable .` from a checkout).
- Files ook writes -- year-in-review pages, to-read exports, files made over
  MCP -- go in an `output/` folder beside the library, so a library kept
  elsewhere with `OOK_DB` or `--db` keeps them with it. The default library
  is unchanged, so its files stay in `data/output/`.
- Installed as a package, ook also finds `.env` in its per-user data folder,
  beside the library.
- `pick` offers a to-read book with no Hardcover data at all (never looked
  up, or not found) rather than counting it as unpublished; a book Hardcover
  lists with no release date still counts as not yet published.
- The book card counts a read's days as `stats` does, both the first and the
  last day: a book finished the day it was started took 1 day.
- A record inside a table cell names each of its numbers when it has
  several -- `Terry Pratchett (books 20, average 4.66, ...)` -- and leaves
  out empty ones.
- Tables too wide for the terminal are shown row by row, each as a list of
  fields; a table that fits only when squeezed wraps between words.
- Requires DuckDB 2.0 or later, which the code already relied on.
- `ook --version`; the User-Agent sent to Hardcover and Open Library names
  the version and links to the project.

### Fixed while preparing the release

- An author written with a generational suffix on one site and without it
  on another -- "Kurt Vonnegut Jr." and "Kurt Vonnegut" -- is the same
  author: the surname skips Jr., Sr. and II-IV. Rows left unplaced by such
  a mismatch are looked up again on the next `ook resolve`.
- A file that is not a DuckDB database, named as the library, is reported
  as such instead of as "in use by another process".
