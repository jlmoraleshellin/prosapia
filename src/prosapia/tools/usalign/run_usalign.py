#!/usr/bin/env python3
"""
Submit an array (SLURM or Modal) comparing two predicted structures per design with USalign.

Both structures are converted to PDB (via gemmi) here at manifest-build time and
cached under <run_dir>/.cif_to_pdb/; each array task then just runs USalign, in
series, on its --designs-per-task pairs and writes per-design metrics to a TSV
file. Use ``sapia collect usalign`` to merge results back into the table.

--col-b is resolved per design by lineage (the row's own value if set, else the
nearest ancestor table's value), so a child table's structure can be compared against
its parent's (e.g. boltz_path vs the parent's diffused_path). A ``<table>.<column>``
--col-b reads that one ancestor table instead, for a column repeated across
generations (e.g. this table's boltz_path vs the previous generation's).

Usage:
    # Compare each design's boltz_path (the --input-column) against its openfold3_path:
    sapia run usalign outputs/20260420_123035_grow_hairpin \
        --table table1 -i boltz_path --col-b openfold3_path -l boltz_vs_openfold3

    # Compare each child's boltz_path against its parent's diffused_path:
    sapia run usalign outputs/20260420_123035_grow_hairpin \
        --table table2_child -i boltz_path --col-b diffused_path

    # Compare each design's boltz_path against the previous generation's boltz_path:
    sapia run usalign outputs/20260420_123035_grow_hairpin \
        --table table3_child -i boltz_path --col-b table2_child.boltz_path \
        -l boltz_vs_prev

Structure A is the --input-column. Run each distinct comparison under its own
-l/--dir-label: the leaf names the comparison's columns (usalign_<label>_TM1, ...).
"""

from argparse import ArgumentParser
from pathlib import Path
from typing import cast

import pandas as pd

from prosapia.core import CommonArgs, ManifestCtx
from prosapia.core.executors import volume_path
from prosapia.utils import add_designs_per_task_arg, ensure_pdb, write_task_files
from prosapia.errors import SapiaError


class USalignArgs(CommonArgs):
    col_b: str | None
    ref: str | None
    mm: int
    ter: int
    designs_per_task: int


def add_run_usalign_args(parser: ArgumentParser) -> None:
    parser.add_argument(
        "--col-b",
        type=str,
        default=None,
        help="Column containing the path to structure B. Resolved per design by "
        "lineage: the row's own value if set, otherwise the nearest ancestor table's "
        "value (matched by parent), so e.g. a child's boltz_path can be compared "
        "against its parent's diffused_path. '<table>.<column>' reads that one "
        "ancestor table instead (e.g. table2_child.boltz_path for the previous "
        "generation's boltz_path).",
    )
    parser.add_argument(
        "--ref",
        type=str,
        default=None,
        help="Fixed reference structure path to use for all comparisons "
        "(alternative to --col-b).",
    )
    parser.add_argument(
        "--mm",
        type=int,
        choices=range(7),
        default=1,
        help="USalign -mm alignment mode: 0 monomer, 1 multimer (default), "
        "2 chain-to-complex, 3 circular permutation, 4 alignment of >2 "
        "structures, 5 fully non-sequential, 6 semi-non-sequential.",
    )
    parser.add_argument(
        "--ter",
        type=int,
        choices=range(4),
        default=0,
        help="USalign -ter: which chains to align. 0 all chains in all models "
        "(default), 1 all chains of the first model, 2 only the first chain, "
        "3 only the first chain split at TER records.",
    )
    add_designs_per_task_arg(
        parser,
        20,
        "One pair takes about a second (minutes for large multimers with -mm 1).",
    )


def build_usalign_manifest(ctx: ManifestCtx[USalignArgs]) -> list[tuple[str, ...]]:
    ctx.args.gpus_per_task = 0

    if ctx.args.col_b is None and ctx.args.ref is None:
        raise SapiaError("Either --col-b or --ref must be provided.")
    if ctx.args.col_b is not None and ctx.args.ref is not None:
        raise SapiaError("Cannot use both --col-b and --ref.")

    ref = Path(ctx.args.ref) if ctx.args.ref else None
    if ref is not None and not ref.exists():
        raise SapiaError(f"--ref {ref} does not exist")
    col_b = cast(str, ctx.args.col_b)
    mm, ter = str(ctx.args.mm), str(ctx.args.ter)

    members: list[tuple[str, ...]] = []
    ready = ctx.ready
    for name in ready.index:
        name = cast(str, name)
        src_a = Path(str(ready.at[name, ctx.args.input_column]))
        if ref is not None:
            src_b = ref
        else:
            val = ctx.lookup(name, col_b)
            if pd.isna(val) or str(val) == "":
                ctx.skip(name, f"no {col_b} on the row or its ancestors")
                continue
            src_b = Path(str(val))
        if not src_a.exists():
            ctx.skip(name, f"{ctx.args.input_column} file missing")
            continue
        if not src_b.exists():
            ctx.skip(name, f"{col_b} file missing")
            continue
        # Stage CIF->PDB up front (cached under run_dir/.cif_to_pdb).
        pdb_a = ensure_pdb(src_a, ctx.args.run_dir)
        pdb_b = ensure_pdb(src_b, ctx.args.run_dir)
        members.append((name, str(volume_path(pdb_a)), str(volume_path(pdb_b))))

    # One sub-manifest per task (name, pdb_a, pdb_b); -mm and -ter are run-wide.
    task_files = write_task_files(
        ctx.submission_dir / "usalign_tasks", members, ctx.args.designs_per_task
    )
    return [(str(task_file), mm, ter) for task_file in task_files]
