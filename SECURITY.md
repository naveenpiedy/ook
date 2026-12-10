# Security

## Reporting a vulnerability

Please report security problems privately, through GitHub's
[private vulnerability reporting](https://github.com/naveenpiedy/ook/security/advisories/new),
not in a public issue. You should hear back within a week. Once a fix is
out, the advisory is published with credit to you, unless you would rather
not be named.

Only the latest release gets fixes.

## What ook protects

ook runs on your own machine against your own data, but some of it is worth
guarding, and these are the places a weakness would matter:

- **Your Hardcover API token** acts as you on Hardcover. ook reads it from
  `.env` or the environment, sends it only to Hardcover's API, and never
  writes it to the library or to logs.
- **The MCP server** lets an AI assistant run tools on your library. Read
  tools run on a read-only connection; `query` accepts a single `SELECT`
  and cannot read or write files; tools that change anything are always
  listed by name so a client can ask before running them; and any file a
  tool writes is confined to the output folder. `OOK_MCP_READ_ONLY=true`
  offers no tool that changes anything. (Run from your own shell, `ook
  query` keeps DuckDB's access to your files, as you have it anyway; the
  restriction is for the assistant.)
- **`OOK_PLUGIN_PATH`** loads Python code from the folders it names, with
  your permissions. Only point it at code you trust, exactly as you would
  with any Python package you install.

A way around any of those -- a query that writes or reads files, a path
that escapes the output folder, a token that ends up somewhere it should
not -- is a vulnerability. Please report it.
