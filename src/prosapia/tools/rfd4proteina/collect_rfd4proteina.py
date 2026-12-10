#!/usr/bin/env python3
"""Collect RFD4-Proteina generations into a child table, one row per generated design.

RFD4-Proteina writes per-residue provenance into the CIF it generates: the
``annotation_src-component_1_atom`` (``SA_SRC``) column labels each residue either
with the input residue it was copied from or with the length range it was invented
under. That is what makes the columns below possible -- the collector reads straight
off the structure which residues are motif and which the model actually diffused,
rather than inferring it from the contig.

Columns (bare names; the driver prefixes each with ``rfd4proteina_``):

``chains`` / ``n_chains`` / ``length`` / ``sequence`` / ``chain_types`` / ``n_atoms``
    the whole output, per chain, joined with ``;``.
``designed_chain`` / ``n_designed_chains``
    the chains holding at least one invented residue.
``designed_length`` / ``designed_sequence`` / ``designed_generated``
    the designed chain whole, its sequence, and how much of it was invented. Only
    when exactly one chain was designed: with zero or several there is no single
    binder to hand downstream, and picking one would be worse than saying nothing.
``n_generated`` / ``n_generated_segments`` / ``seg<k>_start`` / ``seg<k>_end``
    how many residues were invented and where, as 1-based runs along the designed
    chain in FILE ORDER -- the frame ProteinMPNN's ``--fixed-positions`` uses.
``n_preserved_found`` / ``src_map`` / ``renumber_offset``
    what the ``SA_SRC`` labels say was preserved, and the offset to this file's own
    numbering.

The driver walks ``<leaf>/submissions/<NN>`` newest first and rebinds ``ctx.out_dir``
to each, so this collector only ever looks inside the ONE submission it is handed; a
design that submission did not run emits nothing and falls through to an older one.
Its bookkeeping (``mode`` / ``tasks_root`` / ``tasks`` / ``rows``) is what
``run_rfd4proteina`` wrote into that submission's ``meta.json``.

An error row carries every column as NA (``cif_path`` where a file exists), never 0:
a 0 would be a measurement a filter could keep.
"""

import json
from pathlib import Path
from typing import Any, Iterable, NamedTuple

import pandas as pd

from prosapia.core import (
    CollectArgs,
    Collected,
    CollectCtx,
    CollectEach,
    DesignCtx,
    RUN_META_FILENAME,
)
from prosapia.utils import ensure_pdb

TASKS_DIRNAME = "tasks"
SAMPLES_SUBPATH = ("out", "inference_samples")
GENERATED_SUFFIX = "_generated.cif"

# The error-row builder fills this exact list with NA, so a column added to the happy
# path and forgotten here would be silently dropped from every error row.
# Every numeric column is a count or an identifier with no "better" direction.
SOURCE_COLUMNS = [
    "n_preserved_found",
    "src_map",
    "renumber_offset",
]
STRUCTURE_COLUMNS = [
    "designed_chain",
    "n_designed_chains",
    "designed_length",
    "designed_sequence",
    "designed_generated",
    "n_generated",
    "chains",
    "n_chains",
    "length",
    "sequence",
    "chain_types",
    "n_atoms",
]
# ``seg<k>_start`` / ``seg<k>_end`` are deliberately NOT in ALL_COLUMNS: how many
# there are differs per design, so a design with fewer segments simply has no cell
# for the higher k (an error row has none at all).
SEGMENT_COUNT_COLUMN = "n_generated_segments"
ALL_COLUMNS = SOURCE_COLUMNS + STRUCTURE_COLUMNS + [SEGMENT_COUNT_COLUMN, "cif_path"]

# The table round-trips through pd.read_csv with DEFAULT na_values
# (data_manager.py::read_frame_from_tsv), so any of these written as a literal string
# comes back as NaN and quietly fails an isin([...]) filter meant to keep those rows.
PANDAS_NA_STRINGS = frozenset(
    ["", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan", "1.#IND",
     "1.#QNAN", "<NA>", "N/A", "NA", "NULL", "NaN", "None", "n/a", "nan", "null"]
)

# A separator that occurs in no NA token makes every joined value of two or more parts
# safe BY CONSTRUCTION. "/" fails that test (N/A, n/a, #N/A) and chain ids N and A are
# ordinary, so a two-chain design joined with "/" can read back as NaN.
CHAIN_SEP = ";"
LIST_SEP = ","
assert all(
    sep not in token for sep in (CHAIN_SEP, LIST_SEP) for token in PANDAS_NA_STRINGS
), "a join separator occurs inside a pandas NA token; joined values could read as NaN"
assert not ({"protein", "dna", "rna", "other"} & PANDAS_NA_STRINGS)

_AA3 = {
    "ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C", "GLN": "Q",
    "GLU": "E", "GLY": "G", "HIS": "H", "ILE": "I", "LEU": "L", "LYS": "K",
    "MET": "M", "PHE": "F", "PRO": "P", "SER": "S", "THR": "T", "TRP": "W",
    "TYR": "Y", "VAL": "V", "MSE": "M", "SEC": "U", "PYL": "O",
}
_DNA = {"DA": "A", "DC": "C", "DG": "G", "DT": "T", "DU": "U"}
_RNA = {"A": "A", "C": "C", "G": "G", "U": "U", "I": "I"}
_UNKNOWN_RESIDUE = "X"
_BLANK_LABELS = ("", ".", "?")

_ATOM_SITE_FIELDS = [
    "label_asym_id",
    "label_comp_id",
    "label_seq_id",
    "?auth_asym_id",
    "?auth_seq_id",
    "?annotation_src-component_1_atom",
    "?label_atom_id",
]
_LABEL_CHAIN, _COMP, _LABEL_SEQ, _AUTH_CHAIN, _AUTH_SEQ, _SRC, _ATOM = range(7)
_NO_SEQ_ID = -1


class Residue(NamedTuple):
    seq: int
    comp: str
    src: str


# Upstream's SA_SRC labels (transforms/inference_annotations.py), read from the code
# rather than the docs: "<chain><res_id>" (A17) for a residue taken from the input,
# "<min>-<max>" (50-120) for one the model invented, "." for unassigned. So a GENERATED
# residue is any whose label is not of the preserved form -- a designed residue does not
# simply carry a blank label.
def _is_expandable_label(label: str) -> bool:
    parts = label.split("-")
    return len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit()


def _split_preserved_label(label: str) -> tuple[str, int] | None:
    if label in _BLANK_LABELS or _is_expandable_label(label):
        return None
    alpha = 0
    while alpha < len(label) and label[alpha].isalpha():
        alpha += 1
    if alpha == 0:
        return None
    chain, number = label[:alpha], label[alpha:]
    try:
        return chain, int(number)
    except ValueError:
        return None


def _compact_ranges(numbers: list[int]) -> str:
    if not numbers:
        return ""
    runs: list[tuple[int, int]] = []
    start = prev = numbers[0]
    for number in numbers[1:]:
        if number == prev + 1:
            prev = number
            continue
        runs.append((start, prev))
        start = prev = number
    runs.append((start, prev))
    return ",".join(f"{a}" if a == b else f"{a}-{b}" for a, b in runs)


def _one_letter(comp: str) -> str:
    for table in (_AA3, _DNA, _RNA):
        if comp in table:
            return table[comp]
    return _UNKNOWN_RESIDUE


def _chain_type(comps: list[str]) -> str:
    if any(c in _AA3 for c in comps):
        return "protein"
    if any(c in _DNA for c in comps):
        return "dna"
    if any(c in _RNA for c in comps):
        return "rna"
    return "other"


def _parse_residues(cif: Path) -> tuple[list[str], dict[str, list[Residue]], int]:
    import gemmi

    block = gemmi.cif.read(str(cif)).sole_block()
    table = block.find("_atom_site.", _ATOM_SITE_FIELDS)
    if not len(table):
        raise ValueError("no _atom_site rows (or a missing label_* column)")

    def field(row, index: int) -> str:
        return "." if not row.has(index) else str(row[index]).strip().strip("'\"")

    chains: list[str] = []
    residues: dict[str, list[Residue]] = {}
    n_atoms = 0
    previous_key = None
    seen_atoms: set[str] = set()
    for row in table:
        n_atoms += 1
        comp, src, atom = field(row, _COMP), field(row, _SRC), field(row, _ATOM)
        # auth ids when present: that is what gemmi writes into the PDB behind
        # <leaf>_path, so designed_chain names the letter downstream tools will see.
        chain = field(row, _AUTH_CHAIN)
        if chain in _BLANK_LABELS:
            chain = field(row, _LABEL_CHAIN)
        raw_seq = field(row, _AUTH_SEQ)
        if raw_seq in _BLANK_LABELS:
            raw_seq = field(row, _LABEL_SEQ)
        try:
            seq = int(raw_seq)
        except ValueError:
            seq = _NO_SEQ_ID

        key = (chain, seq, comp)
        # A repeated atom name is what separates two ADJACENT non-polymer residues that
        # share chain, seq and comp -- two waters, or two copies of a ligand, which
        # carry label_seq_id "." and collapse onto the same sentinel seq.
        if key != previous_key or (atom and atom in seen_atoms):
            if chain not in residues:
                residues[chain] = []
                chains.append(chain)
            residues[chain].append(Residue(seq, comp, src))
            previous_key = key
            seen_atoms = {atom} if atom else set()
        else:
            seen_atoms.add(atom)
            if src not in _BLANK_LABELS and residues[chain][-1].src in _BLANK_LABELS:
                residues[chain][-1] = residues[chain][-1]._replace(src=src)
    return chains, residues, n_atoms


def _preserved_in(chain_residues: list[Residue]) -> list[tuple[int, tuple[str, int]]]:
    """``[(output residue number, (source chain, source residue number)), ...]``."""
    labels = [_split_preserved_label(r.src) for r in chain_residues]
    return [
        (residue.seq, label) for residue, label in zip(chain_residues, labels) if label
    ]


def _generated_segments(chain_residues: list[Residue]) -> list[tuple[int, int]]:
    """``[(start, end), ...]``: 1-based runs of consecutive generated residues, file order.

    A residue is generated when its source label is not of the preserved form, the same
    rule ``_designed_chains`` counts with. Positions are the residue's place along the
    chain in the file, not its residue number.
    """
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for position, residue in enumerate(chain_residues, start=1):
        if _split_preserved_label(residue.src):
            if start is not None:
                runs.append((start, position - 1))
                start = None
        elif start is None:
            start = position
    if start is not None:
        runs.append((start, len(chain_residues)))
    return runs


def _designed_chains(
    chains: list[str], residues: dict[str, list[Residue]]
) -> tuple[dict[str, Any], list[str], dict[str, int]]:
    """Which chains the model invented residues in, and how many in each.

    A chain counts as designed when it holds at least one GENERATED residue, not when
    it holds no preserved one: a motif scaffold carries both.
    """
    designed: list[str] = []
    generated_per_chain: dict[str, int] = {}
    for chain in chains:
        n_generated = len(residues[chain]) - len(_preserved_in(residues[chain]))
        generated_per_chain[chain] = n_generated
        if n_generated:
            designed.append(chain)
    columns = {
        "n_generated": sum(generated_per_chain.values()),
        "designed_chain": LIST_SEP.join(designed) or pd.NA,
        "n_designed_chains": len(designed),
    }
    return columns, designed, generated_per_chain


def _source_mapping(
    chains: list[str], residues: dict[str, list[Residue]]
) -> dict[str, Any]:
    """The source LABELS the output carries, and the offset from them to its own numbers.

    These columns report what is written in the file's ``SA_SRC`` annotation. They do
    not promise input residue numbers. Reading `rfd4-proteina==0.0.3`,
    ``contig_spec.py::_build_run_preserved_atoms`` renumbers each preserved segment from
    1 per chain-run and ``AddSrcComponentAnnotation`` builds the label from that
    renumbered id, which would make a label a SLOT in the assembled design rather than a
    residue of the input. That reading has never been confirmed on a real output.
    """
    preserved_found = 0
    src_map_parts: list[str] = []
    offset_parts: list[str] = []
    for chain in chains:
        preserved = _preserved_in(residues[chain])
        if not preserved:
            continue
        preserved_found += len(preserved)
        by_source_chain: dict[str, list[int]] = {}
        offsets: set[int] = set()
        for out_seq, (src_chain, src_seq) in preserved:
            by_source_chain.setdefault(src_chain, []).append(src_seq)
            offsets.add(src_seq - out_seq)
        ranges = CHAIN_SEP.join(
            f"{c}{_compact_ranges(sorted(v))}"
            for c, v in sorted(by_source_chain.items())
        )
        src_map_parts.append(f"{chain}={ranges}")
        offset_parts.append(
            f"{chain}:{next(iter(offsets)):+d}"
            if len(offsets) == 1
            else f"{chain}:nonlinear"
        )
    return {
        "n_preserved_found": preserved_found,
        "src_map": LIST_SEP.join(src_map_parts) or pd.NA,
        "renumber_offset": LIST_SEP.join(offset_parts) or pd.NA,
    }


def _read_generated(cif: Path) -> dict[str, Any]:
    # Plain gemmi on the raw _atom_site loop. Reading these annotations through
    # atomworks instead would need `import rfproteina.conditions` BEFORE
    # `atomworks.io.parse`, or every annotation column is silently dropped.
    chains, residues, n_atoms = _parse_residues(cif)
    data, designed, generated_per_chain = _designed_chains(chains, residues)
    data.update(_source_mapping(chains, residues))

    lengths = [len(residues[c]) for c in chains]
    sequences = ["".join(_one_letter(r.comp) for r in residues[c]) for c in chains]
    types = [_chain_type([r.comp for r in residues[c]]) for c in chains]
    data.update(
        {
            "chains": CHAIN_SEP.join(chains),
            "n_chains": len(chains),
            "length": CHAIN_SEP.join(map(str, lengths)),
            "sequence": CHAIN_SEP.join(sequences),
            "chain_types": CHAIN_SEP.join(types),
            "n_atoms": n_atoms,
        }
    )

    if len(designed) == 1:
        # The WHOLE chain, which is what a predictor folds; designed_generated is the
        # invented part, smaller by the motif length for a scaffold.
        index = chains.index(designed[0])
        data["designed_length"] = lengths[index]
        data["designed_sequence"] = sequences[index]
        data["designed_generated"] = generated_per_chain[designed[0]]
        segments = _generated_segments(residues[designed[0]])
        data[SEGMENT_COUNT_COLUMN] = len(segments)
        for k, (start, end) in enumerate(segments, start=1):
            data[f"seg{k}_start"] = start
            data[f"seg{k}_end"] = end
    else:
        # Zero or several designed chains: there is no single binder sequence to hand
        # downstream, and picking one would be worse than saying nothing.
        data["designed_length"] = pd.NA
        data["designed_sequence"] = pd.NA
        data["designed_generated"] = pd.NA
        data[SEGMENT_COUNT_COLUMN] = pd.NA
    return data


def _count_pdb_atoms(pdb: Path) -> int:
    # gemmi writes an EMPTY pdb (CRYST1 + END), with no error, when the source loop
    # lacks a column it needs. Count rather than trust. An unreadable file counts as
    # zero atoms and the row degrades to an error row.
    try:
        return sum(
            1
            for line in pdb.read_text().splitlines()
            if line.startswith(("ATOM  ", "HETATM"))
        )
    except (OSError, UnicodeDecodeError):
        return 0


def _submission_meta(ctx: CollectCtx) -> dict:
    """What ``run_rfd4proteina`` recorded for THIS submission.

    The leaf's own ``meta.json`` holds only the leaf identity (tool, input column,
    dir label), so a leaf that was never submitted reads as empty here and collects
    nothing -- which is correct.
    """
    path = ctx.out_dir / RUN_META_FILENAME
    try:
        meta = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _tasks_root(ctx: CollectCtx, meta: dict) -> Path:
    recorded = meta.get("tasks_root")
    if recorded and Path(str(recorded)).is_dir():
        return Path(str(recorded))
    return ctx.out_dir / TASKS_DIRNAME  # a run_dir moved between filesystems


def _error_row(**known: Any) -> dict[str, Any]:
    row: dict[str, Any] = {column: pd.NA for column in ALL_COLUMNS}
    row.update(known)
    return row


def _generated_files(samples: Path, key: str) -> list[Path]:
    """One key's generated files, never a sibling key's.

    ``<key>_*`` would let ``d_0`` collect ``d_0_1``'s designs as its own replicates --
    and those are exactly the row names this tool and rfd3 mint.
    """
    if not key or not samples.is_dir():
        return []
    found = []
    for path in sorted(samples.glob(f"{key}_[0-9]*/{key}_[0-9]*{GENERATED_SUFFIX}")):
        example_id = path.name[: -len(GENERATED_SUFFIX)]
        stem, _, replicate = example_id.rpartition("_")
        if stem == key and replicate.isdigit():
            found.append(path)
    return found


def collect_rfd4proteina(ctx: CollectCtx[CollectArgs]) -> CollectEach:
    # ONE submission. The driver rebinds ctx.out_dir per submission dir, newest first,
    # and calls this factory again for each; a design this submission did not run emits
    # nothing, which is how the driver is told to try an older one.
    meta = _submission_meta(ctx)
    tasks_root = _tasks_root(ctx, meta)
    tasks: dict[str, dict] = meta.get("tasks") or {}
    rows_meta: dict[str, dict] = meta.get("rows") or {}
    mode = str(meta.get("mode") or ("root" if ctx.parent_table is None else "child"))
    run_dir = ctx.args.run_dir

    def locate(name: str) -> tuple[dict, list[Path]]:
        if mode == "child":
            unit = dict(rows_meta.get(name, {}))
            samples = (tasks_root / str(unit.get("group", ""))).joinpath(
                *SAMPLES_SUBPATH
            )
            return unit, _generated_files(samples, str(unit.get("design_key", "")))
        unit = dict(tasks.get(name, {}))
        samples = (tasks_root / name).joinpath(*SAMPLES_SUBPATH)
        keys = unit.get("keys") or []
        return unit, sorted(p for k in keys for p in _generated_files(samples, str(k)))

    def was_submitted(name: str) -> bool:
        # ctx.ready for a CREATE is every parent row with a present input column, NOT
        # the rows THIS submission sent: rows dropped by -f/-w and rows another
        # submission ran are all in it. Emitting for those would invent phantom
        # failures AND would claim the design, so the driver never consults the
        # submission that really ran it.
        return name in (rows_meta if mode == "child" else tasks)

    def design_row(cif: Path, design: str) -> Collected:
        # _generated_files proved the id is `<this key>_<digits>`.
        replicate = cif.name[: -len(GENERATED_SUFFIX)].rpartition("_")[2]
        name = f"{design}_{replicate}"
        error_data = _error_row(cif_path=str(cif))

        try:
            parsed = _read_generated(cif)
        except Exception as exc:
            return Collected(
                name=name,
                parent=design,
                status=f"error: unreadable generated cif ({type(exc).__name__}: {exc})",
                data=error_data,
            )

        # collect_from_args saves the table once, at the end, so an exception escaping
        # here would abort the leaf with not one row written -- including rows already
        # computed. gemmi raises on structures it will not write (a multi-character
        # chain id has no PDB column).
        try:
            pdb = ensure_pdb(cif, run_dir)
        except Exception as exc:
            return Collected(
                name=name,
                parent=design,
                status=f"error: cif to pdb conversion failed ({type(exc).__name__}: {exc})",
                data=error_data,
            )

        if _count_pdb_atoms(pdb) == 0:
            return Collected(
                name=name,
                parent=design,
                status="error: cif to pdb conversion produced no atoms",
                data=error_data,
            )

        return Collected(
            name=name,
            parent=design,
            path=str(pdb),
            data={**parsed, "cif_path": str(cif)},
        )

    def one(d: DesignCtx) -> Iterable[Collected]:
        if not was_submitted(str(d.name)):
            return

        unit, cifs = locate(d.name)
        if not cifs:
            expected = unit.get("n_replicates_task")
            yield Collected(
                name=f"{d.name}_failed",
                parent=d.name,
                status=f"error: no generated structures (expected {expected})",
                data=_error_row(),
            )
            return

        for cif in cifs:
            yield design_row(cif, str(d.name))

    return one
