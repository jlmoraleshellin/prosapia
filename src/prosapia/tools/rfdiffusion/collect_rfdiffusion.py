#!/usr/bin/env python3
"""
Rebuild the diffusion table from a run directory's diffused/ outputs.

For each parent design folder under <run_dir>/<diffused-dir-name>/, this looks
for a command.txt marker file (written by rfdiffusion.sh once a task has
run) and, if present, registers every <name>_<i>.pdb it finds as an OK row in the
diffusion table. Parents missing the marker file (or with no PDBs) contribute no rows.

Besides the per-chain ``length``, each row records how much of the design the model
actually diffused, read from the ``<name>_<i>.trb`` RFdiffusion writes beside every
PDB: the sampled contig and the motif's output residue numbers, so motif and diffused
are exact even when the contig sampled a length. A design without a readable ``.trb``
keeps its other columns.

Run this after the rfdiffusion SLURM array; it (re)builds the diffusion table by
scanning the outputs, so it is safe to re-run to rebuild a corrupted table.

Usage:
    sapia collect rfdiffusion outputs/RUN --table table1
"""

import re
from pathlib import Path
from typing import Any, Iterable

from prosapia.core import (
    Collected,
    CollectArgs,
    CollectCtx,
    CollectEach,
    DesignCtx,
)
from prosapia.utils import (
    join_per_chain,
    motif_columns,
    polymer_chain_lengths,
    polymer_chain_names,
)

from .trb import motif_positions, read_trb, sampled_contig

MARKER_FILENAME = "command.txt"


def _find_diffused_pdbs(parent_dir: Path, name: str) -> list[tuple[int, Path]]:
    """Return [(iteration, pdb_path), ...] sorted by iteration."""
    pattern = re.compile(rf"^{re.escape(name)}_(\d+)\.pdb$")
    found: list[tuple[int, Path]] = []
    for pdb in parent_dir.glob(f"{name}_*.pdb"):
        m = pattern.match(pdb.name)
        if m:
            found.append((int(m.group(1)), pdb))
    found.sort(key=lambda t: t[0])
    return found


def _provenance(
    pdb: Path, chain_names: list[str], chain_lengths: list[int]
) -> dict[str, Any]:
    """What this design's ``.trb`` says it diffused, or nothing when it says nothing."""
    trb = read_trb(pdb.with_suffix(".trb"))
    if trb is None:
        return {}
    columns: dict[str, Any] = {}
    if contig := sampled_contig(trb):
        columns["contig"] = contig
    motif = motif_positions(trb, chain_names, chain_lengths)
    if motif is not None:
        columns.update(motif_columns(motif, chain_names, chain_lengths))
    return columns


def collect_diffusion(ctx: CollectCtx[CollectArgs]) -> CollectEach:
    """Per-parent rfdiffusion collector. rfdiffusion is a create tool: the framework
    iterates the ready parents and this rebuilds each parent's child rows from the
    diffused PDBs found in its on-disk output dir (out_dir/<name>/). A parent with no
    dir/marker yields no rows. The framework stamps status/path/parent_name from each
    Collected."""

    def one(d: DesignCtx) -> Iterable[Collected]:
        parent_dir = ctx.out_dir / d.name

        if not (parent_dir / MARKER_FILENAME).exists():
            return

        pdbs = _find_diffused_pdbs(parent_dir, d.name)
        if not pdbs:
            return

        for i, pdb_path in pdbs:
            chain_names = polymer_chain_names(pdb_path)
            chain_lengths = polymer_chain_lengths(pdb_path)
            data: dict[str, Any] = {
                "iteration": i,
                "length": join_per_chain(chain_lengths),
            }
            data.update(_provenance(pdb_path, chain_names, chain_lengths))
            yield Collected(
                name=f"{d.name}_{i}",
                parent=d.name,
                path=pdb_path,
                data=data,
            )

    return one
