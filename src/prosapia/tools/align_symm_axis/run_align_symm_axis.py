#!/usr/bin/env python3
"""
Submit an array to align symmetric assemblies onto RFdiffusion's +Z axis.

Each array task runs align_symm_axis_worker.py on --designs-per-task designs: per
design it reads the Cn symmetry axis from the Rosetta .symm file and rigidly
reorients the symmetric assembly so that axis lands on +Z at the origin -- the
canonical frame RFdiffusion expects for symmetric motif scaffolding. Use collect_align_symm_axis.py
to merge the results (aligned-PDB path + axis-quality metric) back into the table.

The .symm file is derived by name from the symmetric-PDB column, the same way
run_relax_sbatch.py does it (<stem without _symm>.symm next to it).

Usage:
    sapia run align_symm_axis outputs/RUN --table table \
        --input-column make_symmdef_path
"""

from argparse import ArgumentParser
from pathlib import Path
from typing import cast

from prosapia.core import CommonArgs, ManifestCtx
from prosapia.core.executors import volume_path
from prosapia.utils import add_designs_per_task_arg, write_task_files


class AlignSymmAxisArgs(CommonArgs):
    designs_per_task: int


def add_run_align_symm_axis_args(parser: ArgumentParser) -> None:
    add_designs_per_task_arg(
        parser, 100, "One alignment takes a fraction of a second."
    )


def build_align_symm_axis_manifest(
    ctx: ManifestCtx[AlignSymmAxisArgs],
) -> list[tuple[str, ...]]:
    ctx.args.gpus_per_task = 0  # CPU-only tool

    ready = ctx.ready

    members: list[tuple[str, ...]] = []
    for name in ready.index:
        name = cast(str, name)
        symm_pdb = Path(str(ready.at[name, ctx.args.input_column]))
        # Sibling .symm file (mirrors run_relax_sbatch.py's derivation).
        symm_def = symm_pdb.parent / f"{symm_pdb.stem.replace('_symm', '')}.symm"

        if not symm_pdb.exists():
            ctx.skip(name, f"{ctx.args.input_column} file missing")
            continue
        if not symm_def.exists():
            ctx.skip(name, ".symm file missing")
            continue

        members.append((name, str(volume_path(symm_pdb)), str(volume_path(symm_def))))

    task_files = write_task_files(
        ctx.submission_dir / "align_symm_axis_tasks", members, ctx.args.designs_per_task
    )
    return [(str(task_file),) for task_file in task_files]
