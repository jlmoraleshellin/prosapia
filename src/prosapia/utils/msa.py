"""Reading just enough of an A3M to check it against the design it is given to.

An alignment's first record is its query, and a predictor compares that query to
the sequence it was handed: AlphaFold3 refuses an input whose first MSA row isn't
the chain's own sequence. Catching that at submit time is the whole point of this
module -- the alternative is one line in a SLURM log, hours later.
"""

from pathlib import Path

from ..errors import SapiaError


def a3m_query(path: Path) -> str:
    """The query sequence an A3M's first record holds.

    A3M writes an insertion relative to the query in lowercase and a deletion as
    ``-``; neither is part of the query itself, so both are dropped and what is
    left is the plain sequence. A leading ``#`` header line (colabfold writes one)
    is skipped. Raises ``ValueError`` when the file holds no record.
    """
    sequence: list[str] = []
    seen_header = False
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(">"):
            if seen_header:
                break  # the second record: the first one is complete
            seen_header = True
            continue
        if seen_header:
            sequence.append("".join(c for c in line if c.isupper()))
    if not seen_header:
        raise SapiaError(f"{path}: no sequence record found (an A3M starts with '>')")
    return "".join(sequence)
