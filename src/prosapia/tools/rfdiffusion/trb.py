"""Read the ``.trb`` RFdiffusion writes beside every design.

``<name>_<i>.trb`` is a pickled dict holding the run's config and its motif
bookkeeping. Two keys are what a row needs:

``sampled_mask``      the contig AFTER sampling, one string per output chain, so a
                      ``44`` written at submit time appears here as ``44-44``.
``mask_1d``           one bool per residue over the whole design in file order,
                      ``True`` where the residue came from the input. The diffused
                      residues are the ``False`` runs, so they come out exactly even
                      when a length range was sampled.

``con_hal_pdb_idx`` carries the same information as ``(chain, number)`` pairs, but
its numbers are **global across the design** -- in a 12-chain oligomer chain B's
motif runs 122-242 and chain L's 1332-1452 -- while the output PDB restarts every
chain at 1. Reading those numbers as PDB residue numbers silently reports every
chain but the first as fully diffused, so this module uses ``mask_1d`` and splits it
by the measured chain lengths instead.

Verified against a real ``.trb`` from a 12-chain c12 oligomer run: 1452 residues over
12 chains, ``sampled_mask`` ``['A1-3/44-44/A40-113', ...]``, 924 ``True`` in
``mask_1d``, and 1452 - 924 = 528 = 12 x 44 diffused.

A ``.trb`` that is absent or unreadable yields ``None`` rather than raising: a leaf
whose files ``sapia clean`` retired, or a design from a build that wrote no sidecar,
still collects its other columns.
"""

from __future__ import annotations

import pickle
from pathlib import Path
from typing import Any


def read_trb(path: Path) -> dict[str, Any] | None:
    """The ``.trb`` as a dict, or ``None`` when it is absent or not readable as one.

    Unpickling runs arbitrary code, so this is only ever pointed at a file inside the
    run's own output dir, written by the task this collect is reading.
    """
    if not path.is_file():
        return None
    try:
        with open(path, "rb") as f:
            data = pickle.load(f)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def sampled_contig(trb: dict[str, Any]) -> str | None:
    """``sampled_mask`` as one contig string: the chains space-joined, as submitted.

    RFdiffusion stores one contig per output chain and takes them back the same way
    (``contigmap.contigs=[A1-3/44/A40-113 B1-3/44/B40-113]``), so joining on a space
    reproduces the spelling the run was given, with the sampled lengths filled in.
    """
    mask = trb.get("sampled_mask")
    if not isinstance(mask, (list, tuple)):
        return None
    chains = [str(c).strip() for c in mask if str(c).strip()]
    return " ".join(chains) or None


def motif_positions(
    trb: dict[str, Any], chain_names: list[str], chain_lengths: list[int]
) -> dict[str, set[int]] | None:
    """``{output chain: {position, ...}}`` for the motif, split out of ``mask_1d``.

    ``mask_1d`` runs over the whole design in file order, one entry per residue, so
    it is cut by the measured chain lengths to give positions along each chain -- the
    PDB's own numbering, which restarts at 1 per chain. See the module docstring for
    why ``con_hal_pdb_idx`` is not used for this.

    ``None`` when the key is absent or its length does not match the design, which
    means the sidecar is not this design's.
    """
    mask = trb.get("mask_1d")
    if not isinstance(mask, (list, tuple)) or len(mask) != sum(chain_lengths):
        return None
    positions: dict[str, set[int]] = {}
    offset = 0
    for name, length in zip(chain_names, chain_lengths):
        positions[name] = {
            p for p in range(1, length + 1) if bool(mask[offset + p - 1])
        }
        offset += length
    return positions
