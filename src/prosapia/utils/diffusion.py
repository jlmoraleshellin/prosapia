"""Shared building blocks for the diffusion tools.

The diffusion tools (rfdiffusion, rfdiffusion3, rfd4proteina) all write one row per
design with per-chain values. This module holds the parts they would otherwise
copy-paste: the NA-safe per-chain join.
"""

from __future__ import annotations

from typing import Iterable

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
