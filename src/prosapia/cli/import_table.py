"""``sapia import-table`` -- start a lineage from existing structures or sequences.

Turns a user-supplied source into a registered root table (``table0[_<label>]``):

- a ``.tsv``/``.csv`` with a ``name`` column (every other column passes through);
- a directory of ``.pdb``/``.cif`` files (``name`` = stem, ``pdb_path`` = file);
- a ``.fa``/``.fasta`` file (``name`` = header up to the first space, ``sequence``).

Files named in ``*_path`` columns are copied into ``run_dir/<table>/import/<name>/``
so the table only points inside the run_dir. Full guide: ``docs/importing-structures.md``.

    sapia import-table RUN_DIR designs.tsv --table-label scaffolds
    sapia import-table RUN_DIR pdbs/ --table-label scaffolds
"""

import re
import shutil
from argparse import ArgumentParser, Namespace
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .. import ui
from ..core.base_run import write_meta
from ..errors import SapiaError
from ..core.data_manager import DataManager
from ..core.executors import volume_path
from ..core.naming import GEN, MERGE_SOURCE, PARENT_NAME, PARENT_TABLE

IMPORT_TOOL = "import"
STRUCTURE_SUFFIXES = (".pdb", ".cif")
FASTA_SUFFIXES = (".fa", ".fasta")
TABLE_SEPARATORS = {".tsv": "\t", ".csv": ","}
RESERVED_COLUMNS = (PARENT_NAME, PARENT_TABLE, GEN, MERGE_SOURCE)
SAFE_NAME = re.compile(r"[A-Za-z0-9._-]+")


class ImportArgs(Namespace):
    run_dir: Path
    source: Path
    table_label: str


def build_import_table_parser() -> ArgumentParser:
    """Parent parser for the ``import-table`` verb."""
    parser = ArgumentParser(add_help=False)
    parser.add_argument("run_dir", type=volume_path)
    parser.add_argument(
        "source",
        type=Path,
        help="A .tsv/.csv with a 'name' column, a directory of .pdb/.cif files, "
        "or a .fa/.fasta file.",
    )
    parser.add_argument(
        "--table-label",
        type=str,
        default="",
        help="Label for the new root table (table0_<label>). Defaults to none (table0).",
    )
    return parser


def read_table(path: Path) -> pd.DataFrame:
    """A .tsv/.csv indexed by its ``name`` column; relative ``*_path`` cells resolve
    against the table file's directory."""
    df = pd.read_csv(path, sep=TABLE_SEPARATORS[path.suffix.lower()], dtype={"name": str})
    if "name" not in df.columns:
        raise SapiaError(f"{path} has no 'name' column")
    df = df.set_index("name")
    for col in path_columns(df):
        df[col] = [
            pd.NA if pd.isna(v) else str((path.parent / str(v)).absolute())
            for v in df[col]
        ]
    return df


def read_structure_dir(path: Path) -> pd.DataFrame:
    """One row per .pdb/.cif file in ``path`` (not recursive)."""
    files = sorted(
        p for p in path.iterdir() if p.is_file() and p.suffix.lower() in STRUCTURE_SUFFIXES
    )
    if not files:
        raise SapiaError(f"no .pdb/.cif files in {path}")
    return pd.DataFrame(
        {"pdb_path": [str(p.absolute()) for p in files]},
        index=pd.Index([p.stem for p in files], name="name"),
    )


def read_fasta(path: Path) -> pd.DataFrame:
    """One row per record: ``name`` = header up to the first space, ``sequence``."""
    names: list[str] = []
    seqs: list[str] = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line.startswith(">"):
            header = line[1:].split()
            names.append(header[0] if header else "")
            seqs.append("")
        elif line and names:
            seqs[-1] += line
    if not names:
        raise SapiaError(f"no FASTA records in {path}")
    return pd.DataFrame({"sequence": seqs}, index=pd.Index(names, name="name"))


def read_source(path: Path) -> pd.DataFrame:
    """Dispatch on the source's form."""
    if path.is_dir():
        return read_structure_dir(path)
    if not path.is_file():
        raise SapiaError(f"{path} does not exist")
    suffix = path.suffix.lower()
    if suffix in TABLE_SEPARATORS:
        return read_table(path)
    if suffix in FASTA_SUFFIXES:
        return read_fasta(path)
    raise SapiaError(
        f"cannot import {path}",
        hint="give a .tsv, .csv, .fa, .fasta or a directory of structures",
    )


def path_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if str(c).endswith("_path")]


def validate(df: pd.DataFrame) -> None:
    """Refuse a frame that would not make a sound root table."""
    if df.empty:
        raise SapiaError("nothing to import: the source has no designs")
    names = df.index.astype(str)
    if dup := names[names.duplicated()].unique().tolist():
        raise SapiaError(f"{ui.plural(len(dup), 'duplicated name')}: {ui.preview(dup)}")
    if bad := [n for n in names if not SAFE_NAME.fullmatch(n)]:
        raise SapiaError(
            f"{ui.plural(len(bad), 'name')} not [A-Za-z0-9._-]+: {ui.preview(bad)}",
            hint="names become directories; rename them",
        )
    reserved = [
        c for c in df.columns if c in RESERVED_COLUMNS or str(c).endswith("_status")
    ]
    if reserved:
        raise SapiaError(
            f"reserved column(s) in the source: {', '.join(reserved)}",
            hint="prosapia manages lineage and status columns itself; rename or drop them",
        )
    missing = [
        f"{name}:{col}={df.at[name, col]}"
        for col in path_columns(df)
        for name in df.index
        if pd.notna(df.at[name, col]) and not Path(str(df.at[name, col])).is_file()
    ]
    if missing:
        raise SapiaError(
            f"{ui.plural(len(missing), 'file')} not found: {ui.preview(missing)}"
        )
    for name in df.index:
        files = [Path(str(v)).name for v in df.loc[name, path_columns(df)] if pd.notna(v)] # type: ignore
        if len(files) != len(set(files)):
            raise SapiaError(
                f"design {name} has several *_path files with the same file name",
                hint="they would overwrite each other on copy; rename one",
            )


def copy_files(df: pd.DataFrame, import_dir: Path) -> pd.DataFrame:
    """Copy every ``*_path`` file to ``import_dir/<name>/`` and point the cell at the copy."""
    df = df.copy()
    for col in path_columns(df):
        copied = []
        for name, src in df[col].items():
            if pd.isna(src):
                copied.append(pd.NA)
                continue
            dest = import_dir / str(name) / Path(str(src)).name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(src), dest)
            copied.append(str(dest))
        df[col] = copied
    return df


def import_table_from_args(args: ImportArgs) -> None:
    """Dispatch for ``sapia import-table``: register ``source`` as a new root table."""
    df = read_source(args.source)
    df.index = df.index.astype(str)
    validate(df)

    with DataManager(args.run_dir) as (_, (_, write_frame), registry):
        table = registry.derive_new_table(None, args.table_label)
        if table.table_name in registry.get_registry().index:
            raise SapiaError(
                f"table {table.table_name} already exists",
                hint="pass a different --table-label, or `sapia delete` it first "
                "to re-import",
            )
        table.tool_name = IMPORT_TOOL
        import_dir = args.run_dir / table.table_name / IMPORT_TOOL
        with ui.status(f"Importing {ui.display_path(args.source)}"):
            ui.update(f"copying files of {ui.plural(len(df), 'design')}")
            df = copy_files(df, import_dir)
        df[PARENT_NAME] = pd.NA
        df[GEN] = 0

        registry.register_table(table)
        write_frame(table.table_name, df)
        import_dir.mkdir(parents=True, exist_ok=True)
        write_meta(
            import_dir,
            tool=IMPORT_TOOL,
            source=str(args.source.absolute()),
            n_rows=len(df),
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

    ui.step(
        "Imported",
        f"{ui.plural(len(df), 'design')} from {ui.display_path(args.source)} "
        f"into {table.table_name}",
    )
    # Sole stdout line: the new table name, so it can be captured.
    print(table.table_name)
