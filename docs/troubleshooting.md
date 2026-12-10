# Troubleshooting

ook's errors say what to do next, so the message is usually the answer. This
page covers the ones that need more than a line, and the things that look
wrong without an error.

When something is not working and the message does not say why, start with

```console
$ ook doctor
```

which checks your settings, the library, the output folder, the Hardcover
token and the MCP server's dependencies, and says what to do about anything
amiss. It changes nothing. `ook doctor --online` also asks Hardcover whether
it accepts your token, with one request. It exits with 1 when a check fails,
so a script can tell.

## The library will not open

### "is not an ook library"

The file `OOK_DB` or `--db` names exists but is not a DuckDB database --
usually a path pointing at an export or some other file by mistake. Point it
at your `ook.duckdb`; `ook doctor` shows which path is in use.

### "is in use by another process"

DuckDB lets one process write to a file at a time. Something else has the
library open: another `ook` command still running, `ook ui` (which holds the
library until you stop it with Ctrl+C), or the MCP server in the middle of a
call. Let it finish, or stop it, and run the command again.

### "DuckDB failed to replay ook.duckdb.wal"

A process was stopped part-way through writing, and its record of unsaved
changes cannot be applied. Everything saved before then is in the main file.
Close every program using the library -- `ook ui`, Claude Desktop -- rename
`ook.duckdb.wal` to `ook.duckdb.wal.unreplayable`, as the message says, and
open it again. Keep the renamed file until you have checked nothing recent
is missing; usually the cure is to run the last command again.

### "made by a newer ook than this one"

The library was upgraded by a newer ook -- the uv tool, say, while this
checkout is behind. Update this one: `git pull` in its checkout.

### "needs upgrading ..., which a read-only connection cannot do"

A command that only reads cannot upgrade a library made by an older ook. Run
any command that writes, such as `ook merge`, or restart the MCP server, and
it is upgraded on the way.

### "No database at ..."

There is no library at that path yet: `ook ingest <folder>` makes one. If
there should be, check `OOK_DB`, `--db`, or the extension's library setting:
each names a file, and a typo names a new one.

## Importing

### "is not an export ook recognises"

The columns match no site's export. Hardcover offers two formats: export in
Hardcover's own, not the Goodreads-format one. And export from the site
rather than using a file someone has edited.

### "is not UTF-8 text"

The file was opened and saved in a spreadsheet program, which changed its
encoding. Export it again from the site and import that file untouched.

### "... are both goodreads exports"

Each import from a site replaces the last, so give one file per site.

## Hardcover

### "No Hardcover API token" or "Hardcover rejected the API token"

`resolve`, `enrich` and `sync` need a token, from your Hardcover account's
API settings page, in `.env` as `HARDCOVER_API_TOKEN=...`. Tokens expire:
when one is rejected, copy a fresh one -- into `.env`, and into the Claude
Desktop extension's settings too, which keep their own copy.

### "did not answer after N attempts"

Hardcover (or Open Library) kept failing or rate limiting. ook keeps to about
one request a second and backs off when asked to, so this is usually an
outage. Everything fetched so far is saved: run the command again later and
it carries on. Hardcover also allows 5,000 requests a day; a first `resolve`
or `enrich` of a very large library that runs into it finishes the next day.

### Rows left unplaced

`ook overview` says how many rows each site still has unplaced. They are rows
`resolve` could not match with certainty -- a title that disagrees, an
author spelt differently, a book Hardcover lacks -- and they are left alone
rather than guessed. The merge still keeps them, matched to each other by
title and author. To place one: add the book to your Hardcover library, then
`ook resolve`, which matches your own library first; or run `ook resolve
--retry-unresolved` after Hardcover has added it.

### A book appears twice

ook keys a book by its Hardcover record, and Hardcover holds duplicate
records of some books. When one site's row is matched to a duplicate --
usually by an ISBN of an edition Hardcover files under the duplicate -- that
row becomes a second book. See which row went where:

```console
$ ook query "SELECT source, title, hardcover_book_id, method FROM book_identity WHERE title ILIKE '%art of batting%'"
```

The row whose `hardcover_book_id` differs from the others is the odd one out,
and its `method` says how it got there. Fix it on that site: switch the entry
to the edition your other sites have, or delete it if the site has the book
twice; then export from that site again and `ook ingest`. ook does not merge
the two itself, as a title match with differing subtitles is not certain
enough to guess on.

## Series and picks

### A series looks wrong

Series come from Hardcover's lists, which hold translations, duplicate
records and misnumbered entries; `ook series` reads them by rules its
[guide](using-the-cli.md#what-to-read-next) describes. Series are fetched
again once a month; `ook enrich --refresh` fetches them now. If Hardcover's
list itself is wrong, it can be edited on Hardcover.

### A book is missing from `pick`

`pick` reports what it left out: books Hardcover has as not yet published
(including any it lists with no release date), later books of a
series held back behind an earlier one on your list, and books with no moods
or pages when you filter on those. A book you expected may be one of them;
`ook series --name ...` says where a series stands.

## Queries

### "Only the first 100 rows are shown"

Ask for the answer, not the rows: aggregate in SQL. `--max-rows` raises the
limit when the rows are the answer. Results are also capped in size, so a
query selecting long text -- `description`, `review` -- stops sooner: select
only the columns you need.

### "The query was stopped after 30 seconds"

Usually a join missing its `ON`, multiplying two tables together. Join on
`book_id`, filter early, and aggregate.

### A filter matches nothing

A wrong spelling matches nothing rather than failing. Check what a column
holds first: `ook describe-schema --table books --column genres --search
fant`. Statuses are lower-case (`read`, `want`); genres and moods are as
Hardcover's readers spelt them.

## The MCP server

### The assistant cannot see a new tool

Claude Desktop reads the tool list when it starts. With the launcher build,
restart Claude Desktop; with the self-contained build, build and install the
extension again. ook's own code must be current too: with the uv tool,
that means its checkout.

### "The MCP server needs the optional mcp dependencies"

Install them: `uv sync --extra mcp` in the checkout, or install the uv tool
`--with "fastmcp>=4.1.2,<5"` as the README shows.

### A tool will not write a file where it was asked

Files from the assistant go only into the output folder, `output/` beside
the library (`data/output/` in the checkout). Give
a path inside it, such as `pages/2026.html`; an absolute path, or one
climbing out of it, is refused.

### The assistant's library differs from yours

The extension's settings take the place of `.env`. If its priorities differ
from yours, a `sync` from the assistant merges by its rules; keep the two
the same.
