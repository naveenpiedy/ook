"""The docs keep up with the code.

Each page names what it is about -- every table, every tool and prompt,
every command -- so a new one that goes undocumented fails here rather than
going unnoticed. The cookbook's queries are run by test_cookbook.py.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ook import prompts
from ook.core import catalog, registry

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


def text(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def test_the_data_model_names_every_table():
    page = text("data-model.md")
    tables = set(catalog.PUBLIC_RELATIONS) | set(catalog.INTERNAL_RELATIONS)
    missing = sorted(t for t in tables if f"`{t}`" not in page)
    assert not missing, f"data-model.md does not mention {missing}"


def test_the_mcp_guide_names_every_tool_and_prompt():
    page = text("mcp.md")
    tools = {name for name, item in registry.discover().items() if item.mcp}
    tools |= {"search_tools", "call_tool"}
    named = tools | {p.__name__ for p in prompts.PROMPTS}
    missing = sorted(n for n in named if f"`{n}`" not in page)
    assert not missing, f"mcp.md does not mention {missing}"


def test_the_cli_guide_names_every_command():
    page = text("using-the-cli.md")
    commands = {name.replace("_", "-") for name in registry.discover()}
    missing = sorted(c for c in commands if not re.search(rf"\book {re.escape(c)}\b", page))
    assert not missing, f"using-the-cli.md shows no `ook <command>` for {missing}"


@pytest.mark.parametrize("page", ["../README.md", *sorted(p.name for p in DOCS.glob("*.md"))])
def test_links_between_pages_lead_somewhere(page):
    """Relative links to files, and to headings within them, exist."""
    source = (DOCS / page).resolve()
    for target in re.findall(r"\]\(([^)\s]+)\)", source.read_text(encoding="utf-8")):
        if re.match(r"[a-z]+:", target):
            continue  # a web address
        path, _, anchor = target.partition("#")
        linked = (source.parent / path).resolve() if path else source
        assert linked.exists(), f"{page} links to {target}, which does not exist"
        if anchor and linked.suffix == ".md":
            headings = re.findall(r"(?m)^#+ (.+)$", linked.read_text(encoding="utf-8"))
            slugs = {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-") for h in headings}
            assert anchor in slugs, f"{page} links to #{anchor}, which {linked.name} has no heading for"
