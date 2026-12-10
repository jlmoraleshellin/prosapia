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
from argparse import SUPPRESS, ArgumentParser
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import cast

import argcomplete
from argcomplete.lexers import split_line
from rich_argparse import RichHelpFormatter

from ..core.config import DEFAULT_CONFIG, Config, load_config
from ..core.tool_registry import BUILTIN_TOOLS_DIR, load_tool, tool_specs

# Each verb lives in ``cli/<module>.py`` (the verb with ``-`` as ``_``), which
# exports ``build_<module>_parser()`` and ``<module>_from_args(args)``.
_VERBS = {
    "new-run": "Create a fresh run_dir for a workflow.",
    "init": "Set up shell tab-completion, or scaffold starter config (--config).",
    "fork-tool": "Copy a built-in tool into your tools dir to customize it.",
    "merge": "Pool sibling tables (same parent) into one new child table.",
    "import-table": "Start a lineage from existing structures or sequences "
    "(a new root table).",
    "serve": "Browse a run_dir's lineage, tables and structures in a local web UI.",
    "delete": "Remove a tool run: its leaf dir and the columns (or table) it produced.",
    "clean": "Free the rows a filter doesn't keep: drop them (or blank one leaf's "
    "results) and remove their files.",
    "modal-shell": "Open a shell on Modal with the runs Volume mounted.",
}


# Every parser in the tree formats its --help with rich. Subparsers don't inherit
# formatter_class, so each add_subparsers names this as its parser_class.
_Parser = cast(
    type[ArgumentParser], partial(ArgumentParser, formatter_class=RichHelpFormatter)
)


def _verbose_parser() -> ArgumentParser:
    """``-v``, accepted both before the verb and after the subcommand. SUPPRESS keeps
    a subcommand that doesn't see the flag from resetting one given before it."""
    p = ArgumentParser(add_help=False)
    p.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=SUPPRESS,
        help="Show internal steps and full tracebacks.",
    )
    return p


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
    if not selected:
        verbs.add_parser(name, help=_VERBS[name])
        return
    module = name.replace("-", "_")
    mod = import_module(f".{module}", __package__)
    build = getattr(mod, f"build_{module}_parser")
    p = verbs.add_parser(name, parents=[build(), _verbose_parser()], help=_VERBS[name])
    p.set_defaults(_dispatch=getattr(mod, f"{module}_from_args"))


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
        tool.name,
        help=tool.description,
        description=tool.description,
        parents=[parent, _verbose_parser()],
    )
    p.set_defaults(_dispatch=dispatch)


def _build_parser(cfg: Config, words: list[str]) -> ArgumentParser:
    top = _Parser(
        prog="sapia",
        description="Protein-design pipeline CLI.",
        parents=[_verbose_parser()],
    )
    verbs = top.add_subparsers(
        dest="verb",
        required=True,
        parser_class=_Parser,
        title="commands",
        metavar="<command>",
    )
    verb = words[0] if words else None

    for name in _VERBS:
        _add_verb(verbs, name, selected=name == verb)

    tool_verbs = {
        "run": verbs.add_parser(
            "run", help="Submit a tool's tasks (SLURM array, Modal, or local)."
        ).add_subparsers(
            dest="tool", required=True, parser_class=_Parser, metavar="<tool>"
        ),
        "collect": verbs.add_parser(
            "collect", help="Collect a tool's outputs into its table."
        ).add_subparsers(
            dest="tool", required=True, parser_class=_Parser, metavar="<tool>"
        ),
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
    workstation's ``sapia`` names the one it shipped, since its cwd is the mount).

    Every failure, from loading the config on, is reported by ``_report``."""
    try:
        _main(config)
    except BaseException as exc:  # noqa: BLE001  (reported, then exits)
        raise SystemExit(_report(exc)) from None


def _main(config: str | Path) -> None:
    # No config file: defaults, so init/serve/merge work anywhere.
    has_config = Path(config).is_file()
    cfg = load_config(config) if has_config else Config()
    parser = _build_parser(cfg, _command_words())
    argcomplete.autocomplete(parser)
    args = parser.parse_args()

    # Imported after completion, which must stay fast and silent.
    from .. import ui

    ui.set_verbose(getattr(args, "verbose", False))
    # init is how the config file gets made.
    if not has_config and args.verb != "init":
        ui.warn(
            f"no {Path(config).name} in {Path(config).resolve().parent}; using defaults",
            hint="run sapia from your workspace root, or create one with "
            "`sapia init --config`",
        )
    args._dispatch(args)


def _report(exc: BaseException) -> int | str | None:
    """Print ``exc`` for the user and return the exit code.

    A ``SapiaError`` is a problem sapia anticipated: one ``error:`` line with its hint
    and notes, no traceback. Any other exception is a bug: its traceback, then the
    ``error:`` line, so the last thing on screen is what went wrong. ``-v`` adds the
    traceback to ``SapiaError`` too.
    """
    from .. import ui
    from ..errors import SapiaError

    notes = getattr(exc, "__notes__", ())
    if isinstance(exc, SystemExit):
        if isinstance(exc.code, str):  # raise SystemExit("message")
            ui.error(exc.code, notes=notes)
            return 1
        return exc.code
    if isinstance(exc, KeyboardInterrupt):
        ui.error("interrupted", notes=notes)
        return 130
    if isinstance(exc, SapiaError):
        if ui.is_verbose():
            _print_traceback(exc)
        ui.error(str(exc), hint=exc.hint, notes=notes)
        return 1
    _print_traceback(exc)
    ui.error(
        f"{type(exc).__name__}: {exc}",
        hint="this looks like a bug; please report it with the traceback above",
    )
    return 1


def _print_traceback(exc: BaseException) -> None:
    import traceback

    from rich.traceback import Traceback

    from .. import ui

    # Off a terminal (logs, agents) the plain traceback: rich boxes it to 80 columns
    # and cuts paths.
    if not ui.console().is_terminal:
        traceback.print_exception(exc, file=sys.stderr)
        return
    # Library frames are listed without their source, keeping the trace short.
    suppress = [m for m in (sys.modules.get("pandas"),) if m is not None]
    ui.console().print(
        Traceback.from_exception(
            type(exc), exc, exc.__traceback__, suppress=suppress, max_frames=20
        )
    )
