# PYTHON_ARGCOMPLETE_OK
"""The ``sapia`` console-script dispatcher.

Builds ONE argparse tree spanning every verb and discovered tool
(``sapia {run,collect} <tool> [tool args...]``) so a single ``argcomplete`` call
completes verbs, tool names, and each tool's own flags.

Startup stays light: every verb and tool is registered by name, but only the one
on the command line (or under completion) gets its arguments, which imports its
module. ``sapia --help`` and ``sapia run <TAB>`` therefore never import pandas or
any tool.

Scaffold the config and enable shell completion once with:  ``sapia init``
"""

import os
import sys
from argparse import ArgumentParser
from importlib import import_module
from pathlib import Path

import argcomplete
from argcomplete.lexers import split_line

from ..core.config import DEFAULT_CONFIG, Config, load_config
from ..core.tool_registry import BUILTIN_TOOLS_DIR, load_tool, tool_specs

# verb -> (module in prosapia.cli, parser builder, dispatch fn, help)
_VERBS = {
    "new_run": (
        "new_run_dir",
        "build_new_run_parser",
        "new_run_from_args",
        "Create a fresh run_dir for a workflow.",
    ),
    "init": (
        "completion",
        "build_init_parser",
        "init_from_args",
        "Set up shell tab-completion, or scaffold starter config (--config).",
    ),
    "fork-tool": (
        "fork_tool",
        "build_fork_parser",
        "fork_from_args",
        "Copy a built-in tool into your tools dir to customize it.",
    ),
    "merge": (
        "merge",
        "build_merge_parser",
        "merge_from_args",
        "Pool sibling tables (same parent) into one new child table.",
    ),
    "import": (
        "import_table",
        "build_import_parser",
        "import_from_args",
        "Start a lineage from existing structures or sequences (a new root table).",
    ),
    "serve": (
        "serve",
        "build_serve_parser",
        "serve_from_args",
        "Browse a run_dir's lineage, tables and structures in a local web UI.",
    ),
    "delete": (
        "delete",
        "build_delete_parser",
        "delete_from_args",
        "Remove a tool run: its leaf dir and the columns (or table) it produced.",
    ),
    "clean": (
        "clean",
        "build_clean_parser",
        "clean_from_args",
        "Free the rows a filter doesn't keep: drop them (or blank one leaf's "
        "results) and remove their files.",
    ),
    "modal-shell": (
        "modal_shell",
        "build_modal_shell_parser",
        "modal_shell_from_args",
        "Open a shell on Modal with the runs Volume mounted.",
    ),
}


def tools_dirs(tools_dir: str) -> list[Path]:
    """Built-in tools first, then user dirs from config tools_dir
    (os.pathsep-separated). Later dirs win, so user tools shadow built-ins."""
    dirs = [BUILTIN_TOOLS_DIR]
    if tools_dir:
        dirs += [Path(p) for p in tools_dir.split(os.pathsep) if p]
    return dirs


def _command_words() -> list[str]:
    """The complete words after ``sapia``, read from the shell while argcomplete is
    completing (the word under the cursor is left out, as argcomplete does)."""
    if "_ARGCOMPLETE" not in os.environ:
        return sys.argv[1:]
    line, point = os.environ["COMP_LINE"], int(os.environ["COMP_POINT"])
    words = split_line(line, point)[3]
    return words[int(os.environ["_ARGCOMPLETE"]) :]


def _add_verb(verbs, name: str, selected: bool) -> None:
    """Register verb ``name``; import its module only when it is the selected one."""
    module, build, dispatch, help_ = _VERBS[name]
    if not selected:
        verbs.add_parser(name, help=help_)
        return
    mod = import_module(f".{module}", __package__)
    p = verbs.add_parser(name, parents=[getattr(mod, build)()], help=help_)
    p.set_defaults(_dispatch=getattr(mod, dispatch))


def _add_tool(tools, cfg: Config, spec_py: Path, verb: str) -> None:
    """Load one tool and add its ``run`` or ``collect`` subparser with its arguments."""
    from ..core.base_collect import build_collect_parser
    from ..core.base_run import build_run_parser
    from ..core.tool import collect_tool, run_tool

    tool = load_tool(spec_py)
    if verb == "run":
        parent = build_run_parser(
            cfg,
            tool.metadata,
            tool.default_script,
            tool.default_input_column,
            tool.add_run_args_fn,
        )
        dispatch = lambda args: run_tool(cfg, tool, args)  # noqa: E731
    else:
        parent = build_collect_parser(tool.metadata, tool.add_collect_args_fn)
        dispatch = lambda args: collect_tool(tool, args)  # noqa: E731
    p = tools.add_parser(
        tool.name, help=tool.description, description=tool.description, parents=[parent]
    )
    p.set_defaults(_dispatch=dispatch)


def _build_parser(cfg: Config, words: list[str]) -> ArgumentParser:
    top = ArgumentParser(prog="sapia", description="Protein-design pipeline CLI.")
    verbs = top.add_subparsers(dest="verb", required=True)
    verb = words[0] if words else None

    for name in _VERBS:
        _add_verb(verbs, name, selected=name == verb)

    tool_verbs = {
        "run": verbs.add_parser(
            "run", help="Submit a tool's tasks (SLURM array, Modal, or local)."
        ).add_subparsers(dest="tool", required=True),
        "collect": verbs.add_parser(
            "collect", help="Collect a tool's outputs into its table."
        ).add_subparsers(dest="tool", required=True),
    }
    selected_tool = words[1] if verb in tool_verbs and len(words) > 1 else None
    for name, spec_py in sorted(tool_specs(*tools_dirs(cfg.core.tools_dir)).items()):
        for v, tools in tool_verbs.items():
            if v == verb and name == selected_tool:
                _add_tool(tools, cfg, spec_py, v)
            else:
                tools.add_parser(name)

    return top


def main(config: str | Path = DEFAULT_CONFIG) -> None:
    """``config`` is ./prosapia.toml unless a launcher names another file (the Modal
    workstation's ``sapia`` names the one it shipped, since its cwd is the mount)."""
    # No config file: defaults, so init/serve/merge work anywhere.
    has_config = Path(config).is_file()
    cfg = load_config(config) if has_config else Config()
    parser = _build_parser(cfg, _command_words())
    argcomplete.autocomplete(parser)
    args = parser.parse_args()
    # After parsing, so tab completion stays quiet; init is how the file gets made.
    if not has_config and args.verb != "init":
        print(
            f"sapia: warning: no {Path(config).name} in {Path(config).resolve().parent}; "
            "using defaults. Run sapia from your workspace root, or create one with "
            "`sapia init --config`.",
            file=sys.stderr,
        )
    args._dispatch(args)
