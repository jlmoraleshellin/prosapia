# PYTHON_ARGCOMPLETE_OK
"""Shared entry-point for every ``collect_*`` script.

A collect function stays pure (reads a ``CollectCtx``, returns row updates keyed by
name); all table mutation happens here. Given ``--table <table>``, it scans
``run_dir/<table>/<tool_leaf>/`` and writes rows into ``<table>.tsv``. ``Tool.action``
decides the contract: a create validates + stamps row lineage, an update only
writes rows back.
"""

from __future__ import annotations

import json
import time
from argparse import ArgumentParser, Namespace
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Generic, Iterable, Mapping, TypeVar

import pandas as pd

from .. import ui
from .base_parser import base_parser
from .data_manager import Table, DataManager, LookupFn, clean_ready, cleaned_rows
from .naming import (
    GEN,
    PARENT_TABLE,
    PARENT_NAME,
    ROOT_DESIGNS_KEY,
    RUN_META_FILENAME,
    path_column,
    resolve_dir_name,
    status_column,
    submission_dirs,
)

if TYPE_CHECKING:
    from .tool import ToolMetadata


# ARGS FUNCTION
class CollectArgs(Namespace):
    run_dir: Path
    table: str
    dir_label: str
    force: bool


AddArgsFn = Callable[[ArgumentParser], None]


# COLLECT FUNCTION
CollectResult = dict[str, dict[str, Any]]
ArgsT = TypeVar("ArgsT", bound=CollectArgs)


@dataclass
class CollectCtx(Generic[ArgsT]):
    """Inputs a collect function may read (frame, args, dirs, cols, parent, lookup).

    ``leaf_dir`` is ``run_dir/<table>/<leaf>``: it holds the run sidecar and the
    per-submission dirs. ``out_dir`` is the submission dir being collected; the
    driver rebinds it for every submission, so a collector only ever locates
    outputs relative to the dir it is given.
    """

    df: pd.DataFrame
    args: ArgsT
    table_name: str
    leaf: str
    leaf_dir: Path
    out_dir: Path
    status_col: str
    path_col: str
    parent_table: str | None
    parent_df: pd.DataFrame
    lookup: LookupFn
    creates_table: bool
    default_input_column: str

    def _meta(self) -> dict | None:
        """The run's sidecar (``meta.json``) at the leaf, or None when absent
        (older run_dirs)."""
        p = self.leaf_dir / RUN_META_FILENAME
        if not p.is_file():
            return None
        try:
            return json.loads(p.read_text())
        except (OSError, json.JSONDecodeError):
            return None

    @property
    def ready(self) -> pd.DataFrame:
        """The designs a collect should iterate over. Create-collect uses the parent table's ready designs,
        update-collect uses this table's ready designs. A design is ready when it has a present input column.
        """
        meta = self._meta()
        # Root-create: no parent table to iterate. Instead, its recorded in the run meta.
        if self.creates_table and self.parent_table is None:
            return pd.DataFrame(index=pd.Index(recorded_root_designs(self.leaf_dir)))
        col = (
            meta["input_column"]
            if meta and "input_column" in meta
            else self.default_input_column
        )
        frame = self.parent_df if self.creates_table else self.df
        ready = clean_ready(frame, col)
        # Standard create: can't filter out already-collected rows (status_col) because the parent table has no status_col for this tool yet.
        if self.creates_table:
            return ready
        # Update: filter out rows already collected (status_col == "OK"), unless --force
        return drop_collected(ready, self.df, self.status_col, self.args.force)


def recorded_root_designs(leaf_dir: Path) -> list[str]:
    """The root design names a root-create run recorded: every submission's, newest
    first, then a leaf-level list from run_dirs older than per-submission metas."""
    names: list[str] = []
    for d in [*submission_dirs(leaf_dir), leaf_dir]:
        try:
            meta = json.loads((d / RUN_META_FILENAME).read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(meta, dict):
            names += meta.get(ROOT_DESIGNS_KEY, [])
    return list(dict.fromkeys(names))


CollectFn = Callable[[CollectCtx[ArgsT]], CollectResult]


# PER-DESIGN COLLECTION (the tool-facing contract)
@dataclass(frozen=True)
class Collected:
    """One collected row's payload -- what a tool returns, sans framework bookkeeping.

    ``data`` are the tool-specific columns, given as **bare names** -- the driver
    leaf-prefixes every key (``<leaf>_<key>``), so same-tool variants never collide.
    The framework stamps the rest: ``path`` -> the tool's ``<leaf>_path`` column,
    ``status`` -> ``<leaf>_status``. ``name`` overrides the row key -- omit it for an
    update (the row is keyed by the design), set it for a create tool that mints child
    rows. ``parent`` -> the row's ``parent_name`` (create tools linking a child to its
    parent).
    """

    data: Mapping[str, Any] = field(default_factory=dict)
    path: str | Path | None = None
    status: str = "OK"
    name: str | None = None
    parent: str | None = None


@dataclass(frozen=True)
class DesignCtx:
    """One ready design, handed to a per-design collector. Carries no column names --
    ``status``/``path`` are values on the returned ``Collected``, stamped by the driver."""

    name: str
    out_dir: Path
    lookup: LookupFn


# A per-design collector yields the rows one ready design produced (0..N).
CollectEach = Callable[[DesignCtx], Iterable[Collected]]
# A tool's ``collect_fn``: called once per run to do setup, returns the per-design
# collector. The driver (``by_design``) wraps it into a full ``CollectFn``.
CollectorFactory = Callable[["CollectCtx[ArgsT]"], CollectEach]


def by_design(make: CollectorFactory) -> CollectFn:
    """Adapt a tool's per-design collector factory into a full ``CollectFn``.

    Iterates the run's ready designs, calls the tool's ``one(design)`` for each, and
    folds every emitted ``Collected`` into the ``CollectResult`` -- leaf-prefixing
    every ``data`` column and stamping ``<leaf>_status`` / ``<leaf>_path`` /
    ``parent_name`` here so no tool has to. This is the *only* place that knows those
    column names.

    The leaf's submission dirs are scanned newest first, each with the collector's
    per-run setup redone against that dir. The first submission in which a design
    emits anything answers for it; older ones are not consulted. Empty emission
    means "not in this dir". A design that emits in no submission is marked
    ``missing`` for an update tool; a create tool has no row to mark, so it is
    skipped.
    """

    def _fn(ctx: "CollectCtx[ArgsT]") -> CollectResult:
        names = [str(n) for n in ctx.ready.index]
        updates: CollectResult = {}
        done: set[str] = set()
        for sub in submission_dirs(ctx.leaf_dir):
            one = make(replace(ctx, out_dir=sub))
            for name in names:
                if name in done:
                    continue
                emitted = list(one(DesignCtx(name, sub, ctx.lookup)))
                if not emitted:
                    continue
                done.add(name)
                for c in emitted:
                    row = {f"{ctx.leaf}_{k}": v for k, v in c.data.items()}
                    row[ctx.status_col] = c.status
                    if c.path is not None:
                        row[ctx.path_col] = str(c.path)
                    if c.parent is not None:
                        row[PARENT_NAME] = c.parent
                    updates[c.name or name] = row
            if len(done) == len(names):
                break
        if not ctx.creates_table:
            for name in names:
                if name not in done:
                    updates[name] = {ctx.status_col: "missing"}
        return updates

    return _fn


def drop_collected(
    ready_df: pd.DataFrame,
    source_df: pd.DataFrame,
    status_col: str,
    force: bool,
) -> pd.DataFrame:
    """Rows of ``ready_df`` not yet successfully collected.

    A row is done when ``source_df[status_col] == "OK"``. ``force`` bypasses the
    filter (re-collect everything); a missing ``status_col`` (first collect) also
    yields ``ready_df`` unchanged.
    """
    if force or status_col not in source_df.columns:
        return ready_df
    done = source_df.index[source_df[status_col] == "OK"]
    return ready_df.drop(ready_df.index.intersection(done))


def _add_collect_args(parser: ArgumentParser) -> None:
    """Add the flags shared by every collector (``--force``).

    Collect takes no ``--input-column``: it reads the column the run recorded in the
    out_dir sidecar (see ``CollectCtx.ready``), so run and collect can't disagree.
    """
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-collect rows that are already filled in.",
    )


def build_collect_parser(
    metadata: ToolMetadata,
    add_extra_args_fn: AddArgsFn | None = None,
) -> ArgumentParser:
    """Build a reusable (``add_help=False``) parent parser holding every collect flag
    for a tool. Used by ``collect`` (standalone) and by the ``sapia`` CLI as
    ``parents=[...]`` of each ``collect <tool>`` subparser.
    """
    parser = ArgumentParser(add_help=False, parents=[base_parser()])
    _add_collect_args(parser)
    if metadata.creates_table:
        # The driver builds the leaf from dir_label; a create tool's is always empty.
        parser.set_defaults(dir_label="")
    else:
        parser.add_argument(
            "-l",
            "--dir-label",
            type=str,
            default="",
            help="Suffix of the tool output dir / column, for same-tool variants. "
            "Default is empty.",
        )
    if add_extra_args_fn is not None:
        add_extra_args_fn(parser)
    return parser


def _finalize_create(
    updates: CollectResult,
    table: Table,
    parent_df: pd.DataFrame,
) -> None:
    """Stamp ``parent_table``/``gen`` on a create tool's rows and validate the parent edge."""
    if table.parent_table_name is not None:
        index = parent_df.index
        bad = [
            name
            for name, row in updates.items()
            if (p := row.get(PARENT_NAME)) is None or pd.isna(p) or p not in index
        ]
        if bad:
            preview = ", ".join(map(str, bad[:5])) + (" ..." if len(bad) > 5 else "")
            raise ValueError(
                f"{len(bad)} row(s) in create-collect for {table.table_name!r} are missing a "
                f"PARENT_NAME present in parent table {table.parent_table_name!r}: {preview}. Each "
                f"child-create row must set PARENT_NAME to a row in the parent table."
            )
        for row in updates.values():
            row[PARENT_TABLE] = table.parent_table_name
    else:
        # Root table (no parent): overwrite any PARENT_NAME with pd.NA
        for row in updates.values():
            row[PARENT_NAME] = pd.NA
    for row in updates.values():
        row.setdefault(GEN, table.gen)


def _finalize_update(updates: CollectResult, table: Table, df: pd.DataFrame) -> None:
    """Warn (don't fail) when an update collect produces rows not already in the table."""
    new = [name for name in updates if name not in df.index]
    if new:
        ui.warn(
            f"collect produced {ui.plural(len(new), 'design')} not in {table.table_name}",
            names=new,
            hint="an update tool annotates existing designs; a tool that makes new "
            "ones declares action='create'",
        )


def collect_from_args(
    metadata: ToolMetadata,
    collect_fn: CollectorFactory[ArgsT],
    args: ArgsT,
) -> None:
    """Execute a collect from already-parsed args (shared by standalone and ``sapia``)."""
    table_name = args.table
    started = time.monotonic()

    with (
        ui.status(f"Collecting {metadata.name}"),
        DataManager(args.run_dir) as (dm, (read_frame, save_frame), registry),
    ):
        # Get table and output directory name
        output_table = registry.get_table(table_name)
        out_dir = resolve_dir_name(args, output_table, metadata)

        # Read parent DataFrame or create one
        parent_df = (
            read_frame(output_table.parent_table_name)
            if output_table.parent_table_name
            else pd.DataFrame()
        )

        # Read source DataFrame
        df = read_frame(table_name)

        leaf = out_dir.name
        ctx = CollectCtx(
            df=df,
            args=args,
            table_name=table_name,
            leaf=leaf,
            leaf_dir=out_dir,
            out_dir=out_dir,
            status_col=status_column(leaf),
            path_col=path_column(leaf),
            parent_table=output_table.parent_table_name,
            parent_df=parent_df,
            lookup=partial(dm.lookup, df, table=table_name),
            creates_table=metadata.creates_table,
            default_input_column=metadata.default_input_column,
        )
        updates = by_design(collect_fn)(ctx)
        # A row ``sapia clean`` retired is final: no collect writes over it (a create
        # would re-mint a cleaned child from a file its kept siblings share).
        retired = set(cleaned_rows(df).astype(str))
        updates = {n: row for n, row in updates.items() if str(n) not in retired}

        if metadata.creates_table:
            _finalize_create(updates, output_table, parent_df)
        else:
            _finalize_update(updates, output_table, df)

        # Write updates
        df = dm.apply_updates(df, updates)
        save_frame(table_name, df)

    counts = count_statuses(updates, status_column(out_dir.name))
    summary = " · ".join(f"{n} {status}" for status, n in counts.items())
    ui.step(
        "Collected",
        f"{metadata.name} into {table_name}: {summary or 'nothing new'}",
        elapsed=time.monotonic() - started,
    )
    for status, names in failures(updates, status_column(out_dir.name)).items():
        ui.warn(
            f"{ui.plural(len(names), 'design')} {status}",
            names=names,
            hint=f"task logs in {ui.display_path(out_dir)}/submissions/<NN>/logs",
        )


def _status_kind(status: object) -> str:
    """``error: empty tsv`` -> ``error``: statuses grouped by their first word."""
    return str(status).split(":", 1)[0].strip() or "?"


def count_statuses(updates: CollectResult, status_col: str) -> dict[str, int]:
    """Collected designs per status kind: ``OK`` first, ``missing`` last."""
    counts = Counter(_status_kind(row.get(status_col)) for row in updates.values())
    order = sorted(counts, key=lambda k: (k != "OK", k == "missing", k))
    return {k: counts[k] for k in order}


def failures(updates: CollectResult, status_col: str) -> dict[str, list[str]]:
    """Designs per failing status kind (not ``OK``, not ``missing``)."""
    out: dict[str, list[str]] = {}
    for name, row in updates.items():
        kind = _status_kind(row.get(status_col))
        if kind not in ("OK", "missing"):
            out.setdefault(kind, []).append(name)
    return out
