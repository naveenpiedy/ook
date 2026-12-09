"""Every query in docs/cookbook.md, run against the fixture library.

A cookbook nobody runs goes stale the first time a column is renamed. Each
recipe is taken from the Markdown, checked to be a single SELECT -- the same
check `query` applies -- and run on the library the other tests build:
imported, matched, enriched and merged, so the recipes meet real merge
output. All but those in `MAY_BE_EMPTY` must return rows, so a recipe that
quietly matches nothing fails rather than passes.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from test_merge import library  # noqa: F401 -- library is a fixture

from ook.core.querying import require_single_select, run_select

COOKBOOK = Path(__file__).resolve().parent.parent / "docs" / "cookbook.md"

#: Recipes that are right to return nothing on a healthy library.
MAY_BE_EMPTY = {"Your corrections"}


def recipes() -> list[tuple[str, str]]:
    """Every ```sql block in the cookbook, under the heading it sits below."""
    found, heading = [], "(no heading)"
    for part in re.split(r"(?m)^(#{2,3} .+)$", COOKBOOK.read_text(encoding="utf-8")):
        if part.startswith("#"):
            heading = part.lstrip("# ").strip()
            continue
        found += [(heading, sql.strip()) for sql in re.findall(r"```sql\n(.*?)```", part, re.S)]
    return found


def test_the_cookbook_holds_recipes():
    """Guards the extraction itself: a change that broke it would otherwise
    turn every test below into a silent pass."""
    assert len(recipes()) >= 20


@pytest.mark.parametrize(("heading", "sql"), recipes(), ids=[h for h, _ in recipes()])
def test_a_recipe_runs_and_returns_something(heading, sql, library):
    require_single_select(sql)
    result = run_select(sql)
    if heading in MAY_BE_EMPTY:
        assert result.rows == []
    else:
        assert result.rows, f"{heading!r} matched nothing"
