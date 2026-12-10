# Changelog

What changed in each release, newest first. ook follows
[semantic versioning](https://semver.org/): until 1.0, a minor version may
change how the library is built, and says so here.

## Unreleased

### Added
- `ook doctor`: checks settings, the library, the output folder, the
  Hardcover token (with `--online`, against Hardcover), the MCP server's
  dependencies and plugins, and says what to do next. It changes nothing,
  and exits with 1 when a check fails. Over MCP it is found by search.
- `ook --version`.
- Install straight from GitHub as a uv tool:
  `uv tool install "ook[mcp] @ git+https://github.com/naveenpiedy/ook"`.
- Contributing guide, security policy, code of conduct, issue and pull
  request templates, and this changelog.
- CI on macOS, and a `ruff` lint.

### Changed
- Files ook writes -- year-in-review pages, to-read exports, files made over
  MCP -- go in an `output/` folder beside the library, so a library kept
  elsewhere with `OOK_DB` or `--db` keeps them with it. The default library
  is unchanged, so its files stay in `data/output/`.
- Installed as a package, ook also finds `.env` in its per-user data folder,
  beside the library.
- The User-Agent sent to Hardcover and Open Library names the version and
  links to the project.
- Requires DuckDB 2.0 or later, which the code already relied on.
- A new banner illustration, made with MOSS-Image.
- Tables too wide for the terminal are shown row by row, each as a list of
  fields, instead of squeezed into columns a few characters wide; a table
  that fits only when squeezed wraps between words rather than cutting one.

### Fixed
- A file that is not a DuckDB database, named as the library, is reported
  as such instead of as "in use by another process".
- An author written with a generational suffix on one site and without it
  on another -- "Kurt Vonnegut Jr." and "Kurt Vonnegut" -- is the same
  author: the surname skips Jr., Sr. and II-IV. Rows left unplaced by such
  a mismatch are looked up again on the next `ook resolve`.

## 0.1.0 -- 2026-12-09

The first version.

- Import exports from Goodreads, StoryGraph and Hardcover (`ingest`), place
  every row on a Hardcover book (`resolve`), fetch metadata and covers from
  Hardcover and Open Library (`enrich`), keep current from Hardcover's API
  (`sync`), and merge the sites by documented rules (`merge`).
- Look at it: `overview`, `book`, `stats`, `series`, `pick`, `taste`,
  `year-in-review`, `describe-schema`, `query` and `ui`.
- Fix what the sites got wrong: `disagreements`, `correct`, `corrections`.
- Match the sites' to-read lists: `to-read-export`.
- An MCP server, `ook-mcp`, and a Claude Desktop extension.
- Migrations, so an existing library upgrades itself when opened.
