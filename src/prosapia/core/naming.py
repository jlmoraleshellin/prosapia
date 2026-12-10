"""Naming conventions for tool output dirs, columns, and lineage.

A tool writes to a nested dir ``run_dir/<source_table>/<leaf>/`` and to the matching
``<leaf>_path`` / ``<leaf>_status`` columns; the table already scopes the columns, so
the leaf stays short. Cross-table provenance comes from the lineage columns below.
"""

from argparse import (
    Namespace,  # TODO fix circular import with base_collect, this should be CollectArgs
)
from pathlib import Path
from typing import TYPE_CHECKING

from ..errors import SapiaError

if TYPE_CHECKING:
    from .data_manager import Table
    from .tool import ToolMetadata

# Row-level lineage columns.
PARENT_NAME = "parent_name"  # the parent row's name
PARENT_TABLE = "parent_table"  # the table the parent row lives in
GEN = "gen"  # generation depth (root = 0); per-row for concat

# parent_table sentinel for a root table (no parent)
ROOT_PARENT = "root"

# Stamped by ``sapia merge``: the source table a merged row came from (filter on it
# with ``sapia run ... --where merge_source=<table>`` for per-fork runs).
MERGE_SOURCE = "merge_source"

# Sidecar in a leaf (what every submission shares: tool, input_column, dir_label)
# and in each submission (what may differ: --filter, --where, tool flags, timestamp).
RUN_META_FILENAME = "meta.json"

# A submission's manifest: one line per task, read by the tool's .sh.
MANIFEST_FILENAME = "manifest.txt"

# Sidecar key: top-level design group names a root-create run produced
ROOT_DESIGNS_KEY = "root_designs"

EXECUTORS = ("slurm", "modal", "local")


def build_tool_leaf(tool: str, dir_label: str = "") -> str:
    """Leaf name for a tool's output dir and table column prefix (``tool[_dir_label]``)."""
    return f"{tool}_{dir_label}" if dir_label else tool


def status_column(leaf: str) -> str:
    """The ``<leaf>_status`` column a tool writes/reads for a design's run state."""
    return f"{leaf}_status"


# The status ``sapia clean`` gives a design whose files it removed. Final: a row with
# any ``*_status`` cleaned is out of every ready set (run, collect, ``--force``, any
# downstream tool) and no collect writes over it.
CLEANED = "cleaned"


def path_column(leaf: str) -> str:
    """The ``<leaf>_path`` column a tool writes/reads for a design's output path."""
    return f"{leaf}_path"


# Per-submission dirs under a leaf: ``run_dir/<table>/<leaf>/submissions/<NN>``.
# Every ``submit`` gets a fresh one, so resubmits never share scratch or outputs.
SUBMISSIONS_DIRNAME = "submissions"

# A submission's executor logs: ``submissions/<NN>/logs/<script>_<id>.out|.err|.exit``.
LOGS_DIRNAME = "logs"


def submission_dirs(leaf_dir: Path) -> list[Path]:
    """A leaf's submission dirs, newest first.

    A leaf with none (a run_dir from before submission dirs existed) is returned as
    its own single "submission", so collect still reads it.
    """
    subs = leaf_dir / SUBMISSIONS_DIRNAME
    dirs = (
        [p for p in subs.iterdir() if p.is_dir() and p.name.isdigit()]
        if subs.is_dir()
        else []
    )
    return sorted(dirs, key=lambda p: int(p.name), reverse=True) or [leaf_dir]


def resolve_dir_name(
    args: Namespace,
    table: "Table",
    tool_metadata: "ToolMetadata",
    must_exist: bool = True,
) -> Path:
    """Resolve a tool's nested output dir ``run_dir/<table>/<leaf>`` (leaf keyed by the running tool).

    ``must_exist`` raises ``FileNotFoundError`` when the dir is absent.
    """
    src_dir = (
        args.run_dir
        / table.table_name
        / build_tool_leaf(tool_metadata.name, args.dir_label)
    )
    if must_exist and not src_dir.is_dir():
        raise SapiaError(
            f"no outputs at {src_dir}",
            hint="submit this tool on this table first (sapia run)",
        )
    return src_dir
