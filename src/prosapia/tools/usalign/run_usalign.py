#!/usr/bin/env python3
"""
Submit an array (SLURM or Modal) comparing two predicted structures per design with USalign.

Both structures are converted to PDB (via gemmi) here at manifest-build time and
cached under <run_dir>/.cif_to_pdb/; each array task then just runs USalign and
writes per-design metrics to a TSV file. Use ``sapia collect usalign`` to merge
results back into the table.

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
from prosapia.utils import ensure_pdb
from prosapia.errors import SapiaError


class USalignArgs(CommonArgs):
    col_b: str | None
    ref: str | None
    mm: int
    ter: int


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


def build_usalign_manifest(ctx: ManifestCtx[USalignArgs]) -> list[tuple[str, ...]]:
    ctx.args.gpus_per_task = 0

    if ctx.args.col_b is None and ctx.args.ref is None:
        raise SapiaError("Either --col-b or --ref must be provided.")
    if ctx.args.col_b is not None and ctx.args.ref is not None:
        raise SapiaError("Cannot use both --col-b and --ref.")

    ref_path = str(volume_path(ctx.args.ref)) if ctx.args.ref else None
    mm, ter = str(ctx.args.mm), str(ctx.args.ter)

    manifest_rows: list[tuple[str, ...]] = []
    ready = ctx.ready
    for name in ready.index:
        name = cast(str, name)
        src_a = Path(str(ready.at[name, ctx.args.input_column]))
        if ref_path:
            src_b = Path(ref_path)
        else:
            val = ctx.lookup(name, cast(str, ctx.args.col_b))
            if pd.isna(val) or str(val) == "":
                continue  # no col_b structure on this row or its ancestors
            src_b = Path(str(val))
        # Stage CIF->PDB up front (cached under run_dir/.cif_to_pdb). A missing
        # input is passed through raw so the task script records it as an error.
        pdb_a = ensure_pdb(src_a, ctx.args.run_dir) if src_a.exists() else src_a
        pdb_b = ensure_pdb(src_b, ctx.args.run_dir) if src_b.exists() else src_b
        manifest_rows.append((name, str(pdb_a), str(pdb_b), mm, ter))

    return manifest_rows
