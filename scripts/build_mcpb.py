"""Pack the MCP server into a Claude Desktop extension (`.mcpb`).

A `.mcpb` is a zip holding `manifest.json` and what the manifest runs. Ours
uses the uv runtime, so it carries the project's source and lockfile rather
than its dependencies, and Claude Desktop builds the environment on first
start.

The official `mcpb pack` would do, but needs Node; this needs nothing beyond
the standard library. It also packs from a list of what to include rather
than a list of what to leave out, so a user's `.env`, library or reading-site
export can never end up inside a bundle they share.

    uv run python scripts/build_mcpb.py             # -> dist/ook-<version>.mcpb
    uv run python scripts/build_mcpb.py --launcher  # -> dist/ook-<version>-launcher.mcpb

**Self-contained** (the default) carries its own copy of the code: it runs
on any machine with uv, but a change to ook needs a new bundle installed.

**Launcher** starts the `ook-mcp` installed on this machine as an editable
uv tool, so code changes reach Claude Desktop with only a restart of it --
the extension keeps its settings page and its switch, and nothing else.
It works only on the machine it was built on, since it names that machine's
`ook-mcp`, found when it is built and written into the bundle alone, never
into the repository's manifest.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: Top-level files the extension needs: the manifest, and what `uv run`
#: needs to build the project (hatchling reads README and LICENSE).
FILES = ("manifest.json", "pyproject.toml", "uv.lock", "README.md", "LICENSE")

#: Directories packed whole, apart from bytecode.
TREES = ("src/ook",)


def bundle_files(root: Path = ROOT) -> list[Path]:
    """Every file that goes into the bundle, relative to `root`."""
    files = [Path(name) for name in FILES]
    for tree in TREES:
        for path in sorted((root / tree).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                files.append(path.relative_to(root))
    missing = [str(path) for path in files if not (root / path).is_file()]
    if missing:
        raise SystemExit(f"Cannot pack: missing {', '.join(missing)}")
    return files


def check_versions(root: Path = ROOT) -> str:
    """Return the version, refusing a manifest that disagrees with pyproject.

    Claude Desktop shows the manifest's version, and pip the package's; two
    numbers for one release would leave nobody sure which they have.
    """
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    if manifest["version"] != project["version"]:
        raise SystemExit(
            f"manifest.json says {manifest['version']} but pyproject.toml says "
            f"{project['version']}; make them agree before packing."
        )
    return manifest["version"]


def launcher_manifest(command: str, root: Path = ROOT) -> dict:
    """The manifest, changed to start an installed `ook-mcp` instead.

    Only the command changes: the settings and how they reach the server as
    environment variables stay exactly as in the self-contained build.
    """
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["server"]["mcp_config"]["command"] = command
    manifest["server"]["mcp_config"]["args"] = []
    manifest["long_description"] += (
        " This build starts the ook-mcp installed on the machine it was built on,"
        " so changes to that installation apply when Claude Desktop restarts."
    )
    return manifest


def find_installed_server() -> str:
    """The installed `ook-mcp`, as a full path, or stop with what to do.

    The environment running this script is skipped: under `uv run` the
    project's own `.venv` is first on PATH, and its `ook-mcp` vanishes
    whenever that environment is rebuilt. The uv tool's is the one to keep.
    """
    running = Path(sys.prefix).resolve()
    path = os.pathsep.join(
        entry for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry and not Path(entry).resolve().is_relative_to(running)
    )
    found = shutil.which("ook-mcp", path=path)
    if not found:
        raise SystemExit(
            "No ook-mcp on PATH. Install ook as a tool first:\n"
            '  uv tool install --editable . --with "fastmcp>=4.1.2,<5"'
        )
    return str(Path(found).resolve())


def build(output: Path | None = None, root: Path = ROOT, launcher: str | None = None) -> Path:
    """Write the bundle and return its path.

    Args:
        output: Where to write it. Defaults to dist/.
        root: The project to pack.
        launcher: For a launcher build, the full path of the `ook-mcp` it
            starts. None for a self-contained build.
    """
    version = check_versions(root)
    name = f"ook-{version}-launcher.mcpb" if launcher else f"ook-{version}.mcpb"
    output = output or root / "dist" / name
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in bundle_files(root):
            if launcher and path == Path("manifest.json"):
                manifest = json.dumps(launcher_manifest(launcher, root), indent=2) + "\n"
                bundle.writestr("manifest.json", manifest)
                continue
            # Forward slashes whatever the platform: the zip format requires them.
            bundle.write(root / path, path.as_posix())
    return output


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Pack the MCP server as a Claude Desktop extension.")
    parser.add_argument("-o", "--output", type=Path, help="Where to write the .mcpb. Defaults to dist/.")
    parser.add_argument(
        "--launcher", action="store_true",
        help="Start this machine's installed ook-mcp rather than carry a copy of the code.",
    )
    arguments = parser.parse_args(argv)
    output = build(arguments.output, launcher=find_installed_server() if arguments.launcher else None)
    print(f"Wrote {output}", file=sys.stderr)


if __name__ == "__main__":
    main()
