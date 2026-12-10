# Contributing to ook

Thank you for wanting to help. ook is a small project with one maintainer,
so a little coordination up front saves everyone's time.

## Before you start

- **Bugs**: open an issue with the command you ran, what you expected,
  what happened, and the output of `ook doctor`. Never paste your export,
  your library or your Hardcover token -- a few made-up rows that show the
  problem are far more useful.
- **Features and changes to behaviour**: open an issue to talk it over
  first. ook's merge rules, matching rules and rankings are deliberate
  decisions, written down in [CLAUDE.md](CLAUDE.md#merge-rules) and the
  module docstrings; a change to one is a conversation, not just a patch.
- **Small fixes** -- typos, docs, an error message that could say more --
  are welcome as a pull request straight away.

## Setting up

```bash
git clone https://github.com/naveenpiedy/ook
cd ook
uv sync          # includes the dev dependencies
uv run pytest    # about two to three minutes; no network, no token needed
uv run ruff check
```

To try a change on a library without touching your own, point `OOK_DB`
somewhere else and build one from the test fixtures:

```bash
OOK_DB=/tmp/ook-try/ook.duckdb uv run ook ingest tests/fixtures
OOK_DB=/tmp/ook-try/ook.duckdb uv run ook overview
```

## How the code is put together

[CLAUDE.md](CLAUDE.md) is the map: where each part lives, and the rules the
code depends on. Written for AI coding assistants, it serves people just as
well. The ones that catch people out:

- **Every command is a plugin**: a function with `@plugin(...)`, full type
  hints and a Google-style docstring, returning a `Result`. The CLI and the
  MCP server are generated from it; there is nothing to register by hand.
- **Plugins never print.** stdout is reserved for results; use
  `progress.track` and `progress.note`.
- **The library tables are rebuilt whole by `merge`.** Change the rules or
  the inputs, never the tables in place.
- **A change to an existing table** goes in `schema.sql` *and* as a new
  numbered migration in `core/migrations.py`. Never edit a committed one.
- **Every HTTP request goes through `http.PoliteSession`**, which paces and
  retries. Hardcover allows 5,000 requests a day per user.

## Tests

- Tests never touch the network and never read a real export. The fixtures
  in `tests/fixtures/` are invented rows that reproduce each site's quirks;
  change them through `tests/make_fixtures.py`, then run it.
- The docs are tested: a new command must appear as `ook <command>` in
  `docs/using-the-cli.md`, a new MCP tool or prompt in `docs/mcp.md`, and a
  new table in `docs/data-model.md`. Every query in `docs/cookbook.md` is
  run against the fixture library.
- CI runs the suite on Linux, macOS and Windows, and `ruff check`.

## Style

- Docstrings and comments explain *why*, in full sentences, in British
  spelling.
- Error messages say what to do next.
- Commit subjects are imperative and short: "Add a --version option", not
  "Added version".

## Licence

By contributing, you agree that your contribution is licensed under the
project's [MIT licence](LICENSE).
