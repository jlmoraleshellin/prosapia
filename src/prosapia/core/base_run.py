# PYTHON_ARGCOMPLETE_OK
"""Generic task submission (scheduler chosen by ``--executor``, see ``core.executors``).

Every batch-submission script delegates here, supplying a ``build_manifest_fn``
(filters the table, returns one manifest row per array task) and optionally an
``add_extra_args_fn`` for extra CLI flags. An optional ``--filter`` module's
``apply_filter(df) -> df`` runs before the manifest is built.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
from argparse import ArgumentParser, Namespace
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Generic, Sequence, TypeVar

import pandas as pd
from pandas import DataFrame

from .base_parser import base_parser
from .config import Config
from .data_manager import (
    DataManager,
    LookupFn,
    RegistryManager,
    Table,
    clean_ready,
)
from .executors import SubmitCtx, get_executor
from .naming import (
    CLEANED,
    EXECUTORS,
    LOGS_DIRNAME,
    MANIFEST_FILENAME,
    PARENT_NAME,
    RUN_META_FILENAME,
    SUBMISSIONS_DIRNAME,
    build_tool_leaf,
    resolve_dir_name,
    status_column,
)

if TYPE_CHECKING:
    from .tool import ToolMetadata


## ARGPARSER
class CommonArgs(Namespace):
    run_dir: Path
    table: str | None
    script: Path
    executor: str
    modal_gpu: str | None
    input_column: str
    dir_label: str
    table_label: str
    filter: Path | None
    where: list[str] | None
    max_concurrent: int
    partitions: str | None
    account: str | None
    max_gpu_fraction: float
    gpus_per_task: int
    cpus_per_task: int | None
    time: str | None
    mem: str | None
    force: bool
    tool_args: list[str]


def _add_submit_args(
    parser: ArgumentParser,
    cfg: Config,
    default_script: str,
    default_input_column: str,
) -> None:
    """Add the submission flags shared by every run parser (standalone or ``sapia``)."""
    parser.add_argument(
        "-s",
        "--script",
        type=Path,
        default=default_script,
        help=f"Path to the per-task script. Defaults to '{default_script}'.",
    )
    parser.add_argument(
        "-e",
        "--executor",
        choices=EXECUTORS,
        default=cfg.core.executor,
        help="Who runs the tasks: a scheduler (slurm, modal) or this machine "
        "(local). Defaults to config global executor",
    )
    parser.add_argument(
        "--modal-gpu",
        type=str,
        default=None,
        help="Modal GPU type (e.g. 'A100', 'H100'). Only used with --executor modal; "
        "overrides RESOURCES['gpu'] in the tool's modal_image.py.",
    )
    parser.add_argument(
        "-i",
        "--input-column",
        type=str,
        default=default_input_column,
        help=f"Input column from table. \
        Defaults to '{default_input_column}'",
    )
    parser.add_argument(
        "-f",
        "--filter",
        type=Path,
        default=None,
        help="Path to a Python module defining an apply_filter(df) -> df function, "
        "applied before the manifest is built. It sees the source table with its "
        "ancestors' columns joined in (an ancestor column whose name is already "
        "taken appears as <table>.<column>); the rows it returns are the rows run.",
    )
    parser.add_argument(
        "-w",
        "--where",
        action="append",
        default=None,
        metavar="COL=VALUE",
        help="Keep only rows whose COL equals VALUE (string compare). Repeatable; "
        "applied after --filter. COL may be an ancestor table's column, like "
        "--filter. E.g. -w merge_source=table1_a for a per-fork run on a merged "
        "table.",
    )
    parser.add_argument(
        "-C",
        "--max-concurrent",
        type=int,
        default=40,
        help="Max concurrent tasks (SLURM array throttle / Modal max containers / "
        "local slots). Defaults to 40.",
    )
    parser.add_argument(
        "-a",
        "--account",
        type=str,
        default=None,
        help="SLURM account. Defaults to [slurm] account in prosapia.toml, else unset.",
    )
    parser.add_argument(
        "-p",
        "--partition",
        type=str,
        default=None,
        help="Comma-separated partitions just like slurm's --partition (e.g. 'part1,part2'). Only used with --executor slurm. ",
    )
    parser.add_argument(
        "-g",
        "--gpus-per-task",
        type=int,
        default=1,
        help="GPUs requested per task (--gres=gpu:N on SLURM). Can be 0 for CPU-only tasks. "
        "Scripts like run_boltz_batch.py set this automatically from --devices. "
        "Defaults to 1.",
    )
    parser.add_argument(
        "-c",
        "--cpus-per-task",
        type=int,
        default=None,
        help="CPUs per task. Overrides the #SBATCH directive in the tool's .sh "
        "(or RESOURCES in its modal_image.py). Default is unset (use the tool's value).",
    )
    parser.add_argument(
        "-T",
        "--time",
        type=str,
        default=None,
        help="Wall-time limit per task (e.g. '04:00:00'). Overrides the #SBATCH "
        "directive in the tool's .sh (or its modal_image.py). Default is unset.",
    )
    parser.add_argument(
        "--mem",
        type=str,
        default=None,
        help="Memory per task (e.g. '32G'). Overrides the #SBATCH directive in "
        "the tool's .sh (or its modal_image.py). Default is unset.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-submit designs this tool already completed (skips the resume "
        "filter that drops rows whose <leaf>_status is already 'OK').",
    )


def build_run_parser(
    cfg: Config,
    metadata: "ToolMetadata",
    default_script: str,
    default_input_column: str,
    add_extra_args_fn: AddArgsFn | None = None,
) -> ArgumentParser:
    """Build a reusable (``add_help=False``) parent parser holding every run flag for
    a tool: base args + batch flags + ``--table-label`` (create tools) + tool extras.

    Used both by ``submit_sbatch_array`` (as the sole parent of a standalone parser)
    and by the ``sapia`` CLI (as ``parents=[...]`` of each ``run <tool>`` subparser), so
    a single ``argcomplete`` call at the top sees the full argument tree.
    """
    parser = ArgumentParser(
        add_help=False,
        parents=[base_parser(require_table=not metadata.creates_table)],
    )
    _add_submit_args(parser, cfg, default_script, default_input_column)
    if metadata.creates_table:
        parser.add_argument(
            "--table-label",
            type=str,
            default="",
            help="Optional label for the child table this run creates "
            "(append rule: table<gen>_<parent_label>_<table_label>). Omit for an "
            "unlabelled child (table<gen>); pass one to disambiguate a fork.",
        )
        # The driver builds the leaf from dir_label; a create tool's is always empty.
        parser.set_defaults(dir_label="")
    else:
        parser.add_argument(
            "-l",
            "--dir-label",
            type=str,
            default="",
            help="Suffix for the tool output dir, for update-tool variants "
            "(e.g. different contig lengths in RFDiffusion). Default is empty.",
        )
    # Record which flags the tool added, so the driver can write their values
    # into the run sidecar without knowing the tool.
    base = {a.dest for a in parser._actions}
    if add_extra_args_fn is not None:
        add_extra_args_fn(parser)
    parser.set_defaults(tool_args=sorted({a.dest for a in parser._actions} - base))
    return parser


## FILTERING
FilterFn = Callable[[DataFrame], DataFrame]


def load_filter_fn(module_path: Path) -> FilterFn:
    spec = importlib.util.spec_from_file_location("filter_module", module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load module from {module_path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    if not hasattr(module, "apply_filter"):
        raise AttributeError(
            f"{module_path} does not define an 'apply_filter' function"
        )
    return module.apply_filter


def apply_where(df: DataFrame, clauses: Sequence[str]) -> DataFrame:
    """Keep rows matching every ``COL=VALUE`` clause (values compared as strings)."""
    for clause in clauses:
        col, sep, value = clause.partition("=")
        if not sep or not col:
            raise ValueError(f"--where expects COL=VALUE, got {clause!r}")
        if col not in df.columns:
            raise KeyError(f"--where column {col!r} not in table columns")
        df = df[df[col].astype(str) == value]
    return df


def filter_rows(
    dm: DataManager,
    table: str | None,
    frame: DataFrame,
    filter_module: Path | None,
    where: Sequence[str] | None,
) -> DataFrame:
    """The rows of ``frame`` that ``--filter`` / ``--where`` keep, in the filter's order.

    Both run on ``table`` joined with its ancestors' columns (``join_lineage``), so
    they can select by a parent's values; ``frame`` keeps its own columns. Without
    either, ``frame`` is returned as-is. Shared by ``sapia run`` and ``sapia clean``.
    """
    if not filter_module and not where:
        return frame
    joined = dm.join_lineage(table) if table else frame
    if filter_module:
        joined = load_filter_fn(filter_module)(joined)
    if where:
        joined = apply_where(joined, where)
    return frame.loc[joined.index.intersection(frame.index, sort=False)]


## MANIFEST BUILDING AND SUBMISSION
ManifestRow = Sequence[str]
AddArgsFn = Callable[[ArgumentParser], None]

ArgsT = TypeVar("ArgsT", bound=CommonArgs)


@dataclass
class ManifestCtx(Generic[ArgsT]):
    """Inputs a manifest builder may read (frames, args, submission_dir, lookup).

    ``source_df`` is the table the run iterates, after ``--filter`` / ``--where``.
    ``target_df`` is the table the run writes to, unfiltered: the same table for an
    ``update`` tool, the (possibly still empty) child table for a ``create`` tool.
    The target is kept whole on purpose, so the resume skip in ``ready`` sees every
    row's status regardless of which rows this submission selects.
    """

    source_df: pd.DataFrame
    target_df: pd.DataFrame
    args: ArgsT
    submission_dir: Path
    leaf: str
    tool_creates_table: bool
    lookup: LookupFn
    write_meta: Callable[..., None]

    @property
    def ready(self) -> pd.DataFrame:
        """The designs this run should submit: rows with a present ``--input-column``,
        minus those this tool already finished unless ``--force``.

        The already-OK skip is the framework's resume-on-rerun. An ``update`` tool
        annotates the source table, so a row is done when its own ``<leaf>_status``
        is ``"OK"``. A ``create`` tool writes children into ``target_df``, so a source
        row is done once any child row naming it as ``parent_name`` is ``"OK"`` or
        ``cleaned`` (a parent whose children ``sapia clean`` retired isn't re-run). A
        create tool never reads ``<leaf>_status`` from the source table: there it marks
        rows the tool *produced* (a proteinmpnn child table re-run through proteinmpnn),
        not rows it already ran on. Rows ``sapia clean`` retired are never ready, even
        with ``--force`` (see ``clean_ready``).
        """
        ready = clean_ready(self.source_df, self.args.input_column)
        if self.args.force:
            return ready
        out_status = status_column(self.leaf)
        if not self.tool_creates_table:
            if out_status in ready.columns:
                return ready[ready[out_status] != "OK"]
            return ready
        target = self.target_df
        if out_status in target.columns and PARENT_NAME in target.columns:
            finished = target[out_status].isin(["OK", CLEANED])
            done = target.loc[finished, PARENT_NAME].dropna()
            return ready[~ready.index.astype(str).isin(done.astype(str))]
        return ready


BuildManifestFn = Callable[[ManifestCtx[ArgsT]], Sequence[ManifestRow]]


def write_manifest(path: Path, rows: Sequence[ManifestRow]) -> None:
    """Manifest is tab-separated"""
    with open(path, "w") as f:
        for row in rows:
            f.write("\t".join(str(v) for v in row) + "\n")


def write_meta(dir_: Path, **fields) -> None:
    """Merge ``fields`` into ``dir_/meta.json``, creating it if absent.

    A leaf's meta holds what every submission to it shares (tool, input_column,
    dir_label); a submission's holds what may differ (--filter, --where, the tool's
    flags, timestamp). Read-modify-write so additions compose: a ``build_manifest_fn``
    adds its own fields (e.g. root_designs) via ``ctx.write_meta`` without wiping the
    driver's.
    """
    path = dir_ / RUN_META_FILENAME
    meta: dict = {}
    if path.is_file():
        try:
            meta = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            meta = {}
    meta.update(fields)
    path.write_text(json.dumps(meta, indent=2, default=str))


def read_run_meta(out_dir: Path) -> dict:
    path = out_dir / RUN_META_FILENAME
    try:
        meta = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return meta if isinstance(meta, dict) else {}


def check_leaf_meta(out_dir: Path, meta: dict) -> None:
    """Refuse a submit whose identity differs from the one ``out_dir`` recorded.

    A leaf is one tool on one input column. Keys either side lacks are skipped, so
    leaves written by older versions still resubmit.
    """
    recorded = read_run_meta(out_dir)
    diffs = [
        f"{k} {recorded[k]!r} -> {v!r}"
        for k, v in meta.items()
        if k in recorded and recorded[k] != v
    ]
    if diffs:
        raise SystemExit(
            f"{out_dir.name!r} was submitted with a different setup ({'; '.join(diffs)}). "
            f"One leaf is one tool on one input column: pass --dir-label to run a variant."
        )


@dataclass
class LeafPlan:
    leaf_dir: Path
    meta: dict
    # The topmost dir this submit creates (the table dir of a new table, else the
    # leaf), removed whole on failure; None when the leaf already exists.
    new_dir: Path | None


def plan_leaf(out_dir: Path, tool: ToolMetadata, args: CommonArgs) -> LeafPlan:
    """The leaf's identity sidecar, checked against an existing leaf (writes nothing)."""
    meta = {
        "tool": tool.name,
        "input_column": args.input_column,
        "dir_label": args.dir_label,
    }
    check_leaf_meta(out_dir, meta)
    if out_dir.is_dir():
        new_dir = None
    elif out_dir.parent.is_dir():
        new_dir = out_dir
    else:
        new_dir = out_dir.parent
    return LeafPlan(leaf_dir=out_dir, meta=meta, new_dir=new_dir)


def commit_leaf(plan: LeafPlan) -> None:
    """Make the leaf inside its claimed ``new_dir`` and write its meta."""
    plan.leaf_dir.mkdir(exist_ok=True)
    write_meta(plan.leaf_dir, **plan.meta)


def next_submission_dir(submissions_dir: Path) -> Path:
    """The next ``submissions_dir/NN`` (``00``, ``01``, ...); creates nothing."""
    taken = (
        [int(p.name) for p in submissions_dir.iterdir() if p.name.isdigit()]
        if submissions_dir.is_dir()
        else []
    )
    return submissions_dir / f"{max(taken, default=-1) + 1:02d}"


@dataclass
class SubmissionPlan:
    submission_dir: Path
    submission_meta: dict
    manifest_path: Path
    manifest_ctx: ManifestCtx
    log_dir: Path
    register_table: Callable[[], bool]
    unregister_table: Callable[[], None]


def plan_submission(
    out_dir: Path,
    output_table: Table,
    args: CommonArgs,
    tool: ToolMetadata,
    dm: DataManager,
    registry: RegistryManager,
) -> SubmissionPlan:
    """Allocate the submission dir, plan its meta and build the manifest ctx.
    Anything that can raise an error should raise it before the writing"""
    src_table = args.table
    submission_dir = next_submission_dir(out_dir / SUBMISSIONS_DIRNAME)

    # Submission meta: what may differ between submissions to one leaf.
    # The tool adds its own (root_designs) through ctx.write_meta.
    # Root_designs may differ because args may differ...
    # TODO avoid that maybe? I will need to create two kinds of arguments...
    submission_meta = {
        "filter": str(args.filter) if args.filter else None,
        "where": args.where,
        "args": {k: getattr(args, k) for k in args.tool_args},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    # The source df is the table this run reads from. A root tool has no source table: give an empty frame (for type security).
    # The target frame is the table this run writes to. Needed for create's resume-on-rerun.
    source_df = dm.read_frame(src_table) if src_table else pd.DataFrame()
    target_df = (
        dm.read_frame(output_table.table_name) if tool.creates_table else source_df
    )

    # Filter source_df
    source_df = filter_rows(dm, src_table, source_df, args.filter, args.where)

    # Build ManifestCtx
    manifest_path = submission_dir / MANIFEST_FILENAME
    manifest_ctx = ManifestCtx(
        source_df=source_df,
        target_df=target_df,
        args=args,
        submission_dir=submission_dir,
        leaf=build_tool_leaf(tool.name, args.dir_label),
        tool_creates_table=tool.creates_table,
        lookup=partial(dm.lookup, source_df, table=src_table),
        write_meta=partial(write_meta, submission_dir),
    )

    # Logs
    log_dir = submission_dir / LOGS_DIRNAME

    return SubmissionPlan(
        submission_dir=submission_dir,
        submission_meta=submission_meta,
        manifest_path=manifest_path,
        manifest_ctx=manifest_ctx,
        log_dir=log_dir,
        register_table=partial(registry.register_table, output_table),
        unregister_table=partial(registry.unregister_table, output_table),
    )


def commit_submission(
    plan: SubmissionPlan, build_manifest_fn: BuildManifestFn[ArgsT]
) -> int:
    """Fill submission dir: logs dir, meta, manifest."""
    plan.log_dir.mkdir()
    write_meta(plan.submission_dir, **plan.submission_meta)
    manifest_rows = build_manifest_fn(plan.manifest_ctx)
    if not manifest_rows:
        raise ValueError("No designs to submit")
    write_manifest(plan.manifest_path, manifest_rows)

    # TODO improve logging
    n_tasks = len(manifest_rows)
    print(f"Submitting {n_tasks} tasks")
    print(f"Output:  {plan.submission_dir}")
    print(f"Logs:    {plan.log_dir}")

    return n_tasks


def claim_dir(compensations: ExitStack, dir_: Path) -> None:
    # No exist_ok: a dir another submit already made fails here, before a
    # compensation exists that could remove it.
    dir_.mkdir(parents=True)
    compensations.callback(shutil.rmtree, dir_, ignore_errors=True)


def run_from_args(
    cfg: Config,
    tool: ToolMetadata,
    build_manifest_fn: BuildManifestFn[ArgsT],
    args: ArgsT,
) -> None:
    """Execute a run from already-parsed args (shared by standalone and ``sapia``)."""
    # Only new_run_dir mints run dirs.
    if not args.run_dir.is_dir():
        raise FileNotFoundError(
            f"run_dir {args.run_dir} does not exist. Create one first: "
            f"sapia new-run --label <label>"
        )

    # --- Plan (pure read): everything that can fail on bad input fails here.
    with DataManager(args.run_dir) as (dm, _, registry):
        output_table = registry.resolve_output_table(
            args.table,
            tool.creates_table,
            tool.name,
            getattr(args, "table_label", ""),
        )
        out_dir = resolve_dir_name(args, output_table, tool, must_exist=False)
        leaf_plan = plan_leaf(out_dir, tool, args)
        submission_plan = plan_submission(
            out_dir, output_table, args, tool, dm, registry
        )

    # --- Saga (write). Each step registers its compensation as it creates
    # something. The executor accepting the work is the pivot: from then on the
    # compensations are dropped and everything written stays.
    with ExitStack() as compensations:
        if leaf_plan.new_dir is not None:
            claim_dir(compensations, leaf_plan.new_dir)
            commit_leaf(leaf_plan)

        claim_dir(compensations, submission_plan.submission_dir)
        n_tasks = commit_submission(submission_plan, build_manifest_fn)

        if submission_plan.register_table():
            compensations.callback(submission_plan.unregister_table)

        # Pivot
        get_executor(args.executor)(
            SubmitCtx(
                args=args,
                cfg=cfg,
                tool_name=tool.name,
                n_tasks=n_tasks,
                manifest_base=submission_plan.manifest_path,
                out_dir=submission_plan.submission_dir,
                log_dir=submission_plan.log_dir,
                accepted=compensations.pop_all,
            )
        )
        compensations.pop_all()  # executors that never call accepted()
