"""The TSV backend: one ``<table>.tsv`` per table in the run_dir, parsed and written
by pyarrow in the cell format ``pd.read_csv``/``to_csv`` used, so tables stay
readable by hand and read back with the same types."""

import os
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.csv as pacsv

from .base import Backend

# pandas' default NA markers, so pyarrow reads a table as ``pd.read_csv`` would.
NA_VALUES = [
    "", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan", "1.#IND",
    "1.#QNAN", "<NA>", "N/A", "NA", "NULL", "NaN", "None", "n/a", "nan", "null",
]  # fmt: skip
TSV_PARSE = pacsv.ParseOptions(delimiter="\t")
# Unquoted, like pandas' minimal quoting for plain cells; pyarrow refuses a cell
# holding a tab, newline or quote, and ``write_tsv`` hands that table to pandas.
# pyarrow quotes the header regardless, so ``write_tsv`` writes it.
TSV_WRITE = pacsv.WriteOptions(
    delimiter="\t", quoting_style="none", include_header=False
)


def read_tsv(path: Path) -> pd.DataFrame:
    """Parse a table with pyarrow, typed as ``pd.read_csv`` would type it.

    Names stay text, date-like cells stay text (pyarrow would parse ISO
    timestamps such as the registry's ``created_at``), and an all-empty column is
    float NaN rather than pyarrow's null type.
    """

    def parse(types: dict[str, pa.DataType]) -> pa.Table:
        convert = pacsv.ConvertOptions(
            column_types=types, null_values=NA_VALUES, strings_can_be_null=True
        )
        return pacsv.read_csv(path, parse_options=TSV_PARSE, convert_options=convert)

    types = {"name": pa.string()}
    table = parse(types)
    temporal = {
        f.name: pa.string() for f in table.schema if pa.types.is_temporal(f.type)
    }
    if temporal:
        table = parse(types | temporal)
    schema = pa.schema(
        f.with_type(pa.float64()) if pa.types.is_null(f.type) else f
        for f in table.schema
    )
    return table.cast(schema).to_pandas().set_index("name")


def as_text(s: pd.Series) -> bool:
    """Whether pandas must render column ``s`` as text before pyarrow writes it.

    ``object`` columns may mix types after a widening update, which pyarrow
    refuses. pyarrow writes ``2.0`` as ``2``, which would read back as an int, so a
    float column holding a whole number takes pandas' text, which keeps the ``.0``.
    """
    if s.dtype == object:
        return True
    return pd.api.types.is_float_dtype(s) and bool((s % 1 == 0).any())


def write_tsv(path: Path, df: pd.DataFrame) -> None:
    """Write ``df`` (indexed by ``name``) with pyarrow, keeping pandas' cell format.

    Bools stay ``True``/``False``; see ``as_text`` for the columns pandas renders.
    A table with a tab, newline or quote in a cell falls back to pandas, which
    quotes just those cells.
    """
    frame = df.reset_index()
    for col in frame.columns:
        s = frame[col]
        if pd.api.types.is_bool_dtype(s):
            frame[col] = s.map({True: "True", False: "False"})
        elif as_text(s):
            frame[col] = s.astype(str)  # NA stays NA
    try:
        # One chunk per column: pyarrow's CSV writer garbles a column whose chunks
        # differ from its neighbours' (an index grown by ``.loc`` has an empty one).
        table = pa.Table.from_pandas(frame, preserve_index=False).combine_chunks()
        with pa.OSFile(str(path), "wb") as f:
            f.write(("\t".join(map(str, frame.columns)) + "\n").encode())
            pacsv.write_csv(table, f, write_options=TSV_WRITE)
    except pa.ArrowException:
        df.to_csv(path, sep="\t")


def build_tsv_backend(run_dir: Path) -> Backend:
    def read_frame_from_tsv(table_name: str) -> pd.DataFrame:
        for table_path in run_dir.glob("*.tsv"):
            if table_path.stem == table_name:
                return read_tsv(table_path)
        else:
            frame = pd.DataFrame()
            frame.index.name = "name"
            return frame

    def write_frame_to_tsv(table_name: str, df: pd.DataFrame) -> None:
        # Write a temp file and rename it over the table, so a crash mid-write never
        # leaves a truncated TSV. The temp name doesn't end in .tsv, so reads skip it.
        path = run_dir / f"{table_name}.tsv"
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            write_tsv(tmp, df)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    return read_frame_from_tsv, write_frame_to_tsv
