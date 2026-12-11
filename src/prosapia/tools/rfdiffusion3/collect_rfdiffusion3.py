#!/usr/bin/env python3
"""
Collect RFdiffusion3 outputs into the (child) diffusion table.

``rfd3 design`` writes, per design key, files named:

    <shard_stem>_<key>_<batch>_model_<n>.cif.gz   (compressed CIF structure)
    <shard_stem>_<key>_<batch>_model_<n>.json     (per-design metadata)

into ``<out_dir>/results_<shard_stem>/``. This scans those dirs, matches files
back to their design (the JSON key == a parent-table row name, or a root-run group
name recorded in ``meta.json``), converts each ``.cif.gz`` to PDB (downstream tools
consume PDB), and registers one child row per output as ``<name>_<i>`` carrying
``parent_name`` for lineage.

The framework supplies the designs to collect (``ctx.ready``): parent-table rows for
a table-driven run, or the ``root_designs`` recorded by the run for a root run.

Besides the per-chain ``length``, each row records how much of the design the model
actually diffused, read from the per-design JSON: ``specification.contig`` is the
contig it was built from, and ``diffused_index_map`` maps each PRESERVED input
residue to where it landed in the output, so motif and diffused are exact even when
the contig sampled a length range.

Safe to re-run: rows are rebuilt from the outputs on disk.

Usage:
    sapia collect rfdiffusion3 outputs/RUN --table table2
"""

import json
import re
from pathlib import Path
from typing import Any, Iterable

from prosapia.core import (
    CollectArgs,
    CollectCtx,
    CollectEach,
    Collected,
    DesignCtx,
)
from prosapia.utils import (
    ensure_pdb,
    join_per_chain,
    motif_columns,
    polymer_chain_lengths,
    polymer_chain_names,
)

# A residue id as the sidecar spells it: chain id then number, e.g. "A137".
_RESIDUE_ID = re.compile(r"^([A-Za-z]+)(\d+)$")


def _read_sidecar(json_path: Path) -> dict[str, Any]:
    try:
        data = json.loads(json_path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _motif_positions(sidecar: dict[str, Any]) -> dict[str, set[int]] | None:
    """``{output chain: {residue number, ...}}`` from ``diffused_index_map``.

    The map is ``{input residue id: output residue id}`` over the PRESERVED residues
    only -- its values are where each motif residue landed in this design -- so the
    diffused residues are its complement. Verified against a real sidecar: a
    ``A20-155,30-34,B20-155`` run gave 272 entries (136 + 136) whose values covered
    A1-A136 and A167-A302 of a 302-residue output chain, leaving the one sampled run
    at 137-166.
    """
    mapping = sidecar.get("diffused_index_map")
    if not isinstance(mapping, dict):
        return None
    positions: dict[str, set[int]] = {}
    for value in mapping.values():
        m = _RESIDUE_ID.match(str(value))
        if m is None:
            return None
        positions.setdefault(m.group(1), set()).add(int(m.group(2)))
    return positions


def _contig(sidecar: dict[str, Any]) -> str | None:
    """The contig this design was built from, as the sidecar records it."""
    spec = sidecar.get("specification")
    contig = spec.get("contig") if isinstance(spec, dict) else None
    return contig if isinstance(contig, str) and contig.strip() else None


def _find_outputs(results_dirs: list[Path], name: str) -> list[tuple[int, int, Path]]:
    """Return [(batch, model, cif_gz_path), ...] for a parent ``name``, sorted."""
    pattern = re.compile(rf".+_{re.escape(name)}_(\d+)_model_(\d+)\.cif\.gz$")
    found: list[tuple[int, int, Path]] = []
    for results_dir in results_dirs:
        for cif in results_dir.glob(f"*_{name}_*_model_*.cif.gz"):
            m = pattern.match(cif.name)
            if m:
                found.append((int(m.group(1)), int(m.group(2)), cif))
    found.sort(key=lambda t: (t[0], t[1]))
    return found


def collect_rfd3(ctx: CollectCtx[CollectArgs]) -> CollectEach:
    """Per-parent RFdiffusion3 collector. A create tool: the framework iterates the
    ready parents and this rebuilds each parent's child rows (``<name>_<i>``) from the
    outputs on disk, converting each ``.cif.gz`` to PDB. A parent with no outputs
    yields no rows. The framework stamps status/path/parent_name from each Collected."""
    results_dirs = sorted(d for d in ctx.out_dir.glob("results_*") if d.is_dir())
    run_dir = ctx.args.run_dir

    def one(d: DesignCtx) -> Iterable[Collected]:
        outputs = _find_outputs(results_dirs, d.name)

        if not outputs:
            return

        for i, (batch, model, cif_gz) in enumerate(outputs):
            pdb_path = ensure_pdb(cif_gz, run_dir)
            chain_lengths = polymer_chain_lengths(pdb_path)
            sidecar = _read_sidecar(cif_gz.with_suffix("").with_suffix(".json"))
            data: dict[str, Any] = {
                "iteration": i,
                "rfd3_batch": batch,
                "rfd3_model": model,
                "length": join_per_chain(chain_lengths),
            }
            if contig := _contig(sidecar):
                data["contig"] = contig
            if (motif := _motif_positions(sidecar)) is not None:
                data.update(
                    motif_columns(motif, polymer_chain_names(pdb_path), chain_lengths)
                )
            yield Collected(
                name=f"{d.name}_{i}",
                parent=d.name,
                path=pdb_path,
                data=data,
            )

    return one
