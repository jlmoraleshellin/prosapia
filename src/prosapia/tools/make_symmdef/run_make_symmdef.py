#!/usr/bin/env python3
"""
Submit an array (SLURM or Modal) to make symmetry definitions for assembled designs.

Each array task runs Rosetta's make_symmdef_file.pl, in series, on --designs-per-task
input PDBs (read from --input-column) and writes a per-design TSV. Use collect_make_symmdef.py to
merge the results (symm status + path) back into the table.

Usage:
    sapia run make_symmdef outputs/20260416_155345_grow_hairpin \
        --table table1_..._assembled \
        --input-column assembled_path
"""

from argparse import ArgumentParser
from pathlib import Path
from typing import cast

from prosapia.core import CommonArgs, ManifestCtx
from prosapia.core.executors import volume_path
from prosapia.utils import add_designs_per_task_arg, ensure_pdb, write_task_files


class MakeSymmdefArgs(CommonArgs):
    anchor: str
    interface: str
    designs_per_task: int


def add_make_symmdef_args(parser: ArgumentParser) -> None:
    parser.add_argument(
        "--anchor",
        default="A",
        help="Anchor chain",
    )
    parser.add_argument(
        "--interface",
        default="B",
        help="Interface chain"
    )
    add_designs_per_task_arg(parser, 50, "One design takes a few seconds of perl.")


def build_make_symmdef_manifest(
    ctx: ManifestCtx[MakeSymmdefArgs],
) -> list[tuple[str, ...]]:
    ctx.args.gpus_per_task = 0  # CPU-only tool

    ready = ctx.ready

    members: list[tuple[str, ...]] = []
    for name in ready.index:
        name = cast(str, name)
        src = Path(str(ready.at[name, ctx.args.input_column]))
        # Convert CIF->PDB up front (cached under run_dir/.cif_to_pdb). A missing
        # input is passed through raw so the task script records it as an error.
        input_pdb = ensure_pdb(src, ctx.args.run_dir) if src.exists() else src
        members.append((name, str(volume_path(input_pdb))))

    # One sub-manifest per task (name, src); the chains are run-wide.
    task_files = write_task_files(
        ctx.submission_dir / "make_symmdef_tasks", members, ctx.args.designs_per_task
    )
    return [
        (str(task_file), ctx.args.anchor, ctx.args.interface) for task_file in task_files
    ]
