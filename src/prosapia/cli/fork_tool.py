"""``sapia fork-tool`` -- copy a bundled tool into your tools dir to customize it.

Prosapia ships general-purpose tools (rfdiffusion, proteinmpnn, ...). When a
bundled tool is close but not quite right, the surest way to adapt it is to start
from a working copy rather than a blank file. This verb copies a built-in tool's
whole folder into your tools dir; you then edit the copy.

    sapia fork-tool rfdiffusion              # -> ./tools/rfdiffusion/
    sapia fork-tool rfdiffusion my_rfdiff    # -> ./tools/my_rfdiff/
    sapia fork-tool rfdiffusion --tools-dir path/to/tools

A tool's name is its folder name (``name`` in ``spec.py`` must match it), so:
  - keep the folder name to SHADOW the built-in (``sapia run rfdiffusion`` now
    uses your copy -- user dirs win over built-ins);
  - pass ``dest`` and set ``name`` to it to register a NEW tool alongside the
    built-in.

The destination tools dir must be in ``[core] tools_dir`` for ``sapia`` to find
the copy (the default, ``./tools``, already is). See also ``Tool.with_overrides``
for reusing a bundled tool without copying its files.
"""

import argparse
import os
import shutil
from pathlib import Path

from .. import ui
from ..core.config import DEFAULT_CONFIG, Config, load_config
from ..core.tool_registry import BUILTIN_TOOLS_DIR, tool_specs
from ..errors import SapiaError


def _default_tools_dir() -> Path:
    """First entry of ``[core] tools_dir`` in ./prosapia.toml, else ``tools``.

    Reads the config itself: fork-tool only runs in the client workspace, where
    ./prosapia.toml is the config ``sapia`` uses.
    """
    has_config = Path(DEFAULT_CONFIG).is_file()
    cfg = load_config(DEFAULT_CONFIG) if has_config else Config()
    first = next((p for p in cfg.core.tools_dir.split(os.pathsep) if p), "tools")
    return Path(first)


def build_fork_tool_parser() -> argparse.ArgumentParser:
    """Parent parser for the ``fork-tool`` verb."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "tool",
        help="Name of the built-in tool to copy (as it appears in `sapia run <tool>`).",
    )
    parser.add_argument(
        "dest",
        nargs="?",
        default=None,
        help="Destination folder name under the tools dir, which is also the "
        "tool's name. Defaults to the built-in's name (shadowing it).",
    )
    parser.add_argument(
        "--tools-dir",
        type=Path,
        default=None,
        help="Destination tools dir. Defaults to the first entry of "
        "[core] tools_dir in prosapia.toml (or './tools').",
    )
    return parser


def fork_tool_from_args(args: argparse.Namespace) -> None:
    """Dispatch for ``sapia fork-tool``: copy a built-in tool folder into the tools dir."""
    specs = tool_specs(BUILTIN_TOOLS_DIR)
    if args.tool not in specs:
        raise SapiaError(
            f"unknown built-in tool {args.tool}",
            hint=f"available: {', '.join(sorted(specs))}",
        )

    src = specs[args.tool].parent
    dest_base = args.tools_dir or _default_tools_dir()
    dest = dest_base / (args.dest or args.tool)

    if dest.exists():
        raise SapiaError(
            f"{ui.display_path(dest)} already exists",
            hint="pass a different name or remove it",
        )

    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    ui.step("Forked", f"{args.tool} into {ui.display_path(dest)}")
    if dest.name == args.tool:
        ui.detail("note", f"it shadows the built-in {args.tool}")
    else:
        ui.detail(
            "next", f'set name="{dest.name}" in spec.py (a tool\'s name is its folder)'
        )
    ui.detail(
        "next", f"edit {ui.display_path(dest)}/spec.py and its run_*/collect_* modules"
    )
    if args.tools_dir is not None:
        ui.detail(
            "hint",
            f"sapia finds it once {ui.display_path(dest_base)} is in [core] tools_dir "
            f"of {DEFAULT_CONFIG}",
        )
