"""Shared building blocks for the diffusion tools.

The diffusion tools (rfdiffusion, rfdiffusion3, rfd4proteina) all write one row per
design with per-chain values, and the RFdiffusion pair also report how much of each
design the model diffused. This module holds the parts they would otherwise
copy-paste: the NA-safe per-chain join, and the motif columns built from each tool's
own record of which output residues came from the input (RFdiffusion's ``mask_1d``
in the ``.trb``, rfd3's ``diffused_index_map`` in the per-design JSON).

Positions are 1-based along each output chain in file order -- the frame
ProteinMPNN's ``--fixed-positions`` uses. Both tools renumber every output chain
from 1, so a residue's number and its position along the chain are the same thing.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from ..core.backends.tsv import NA_VALUES

# A table reads back with NA_VALUES as nulls, so a joined value that spells one of
# them comes back as NaN. A separator found in no NA token makes every join safe:
# "/" fails that test (N/A, n/a, #N/A), and N and A are ordinary chain ids.
CHAIN_SEP = ";"
assert all(CHAIN_SEP not in token for token in NA_VALUES)


def join_per_chain(values: Iterable[object]) -> str:
    """Join one value per chain, in file order, with the NA-safe separator."""
    return CHAIN_SEP.join(str(v) for v in values)


# A sequence is the one per-chain value that already HAS a separator in this codebase:
# ProteinMPNN writes "/" between chains and seqjoin parses it back, so a sequence
# column joined any other way would not be interchangeable with proteinmpnn_sequence.
# "/" is not NA-safe by construction, unlike CHAIN_SEP -- it survives here only because
# a whole cell would have to BE an NA token, i.e. two chains of one residue each, which
# a designed sequence is not. Do not reuse it for chain ids, where N and A are ordinary.
SEQUENCE_SEP = "/"


def join_sequences(sequences: Iterable[str]) -> str:
    """Join one sequence per chain, in file order, the way ProteinMPNN writes them."""
    return SEQUENCE_SEP.join(sequences)


def _diffused_runs(
    motif: Mapping[str, set[int]], chain_names: list[str], chain_lengths: list[int]
) -> list[tuple[str, int, int]]:
    """Runs of non-motif residues, as ``(chain name, start, end)``, in file order.

    A chain the motif does not mention is diffused end to end, which is what a
    de-novo binder chain beside a preserved target looks like.
    """
    runs: list[tuple[str, int, int]] = []
    for name, length in zip(chain_names, chain_lengths):
        kept = motif.get(name, set())
        start: int | None = None
        for position in range(1, length + 1):
            if position in kept:
                if start is not None:
                    runs.append((name, start, position - 1))
                    start = None
            elif start is None:
                start = position
        if start is not None:
            runs.append((name, start, length))
    return runs


def motif_columns(
    motif: Mapping[str, set[int]], chain_names: list[str], chain_lengths: list[int]
) -> dict[str, Any]:
    """How much of a design was diffused, and where.

    ``motif_length``        residues the model kept from the input.
    ``diffused_length``     the rest of the measured design: what it invented.
    ``n_diffused_segments`` how many separate runs those are.
    ``seg<k>_chain`` / ``seg<k>_start`` / ``seg<k>_end``
                            where run *k* sits, k = 1..n and no padding. Integers, so
                            a downstream ``{expr}`` can read a start or an end
                            straight out of the table.

    Empty when the motif does not fit the design (more kept residues than the
    structure has), which means the bookkeeping is not this design's.
    """
    total = sum(chain_lengths)
    kept = sum(len(motif.get(name, set())) for name in chain_names)
    if not 0 <= kept <= total:
        return {}

    runs = _diffused_runs(motif, chain_names, chain_lengths)
    columns: dict[str, Any] = {
        "motif_length": kept,
        "diffused_length": total - kept,
        "n_diffused_segments": len(runs),
    }
    for k, (chain, start, end) in enumerate(runs, start=1):
        columns[f"seg{k}_chain"] = chain
        columns[f"seg{k}_start"] = start
        columns[f"seg{k}_end"] = end
    return columns
