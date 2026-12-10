"""The TSV backend: one ``<table>.tsv`` per table in the run_dir."""

import os
from pathlib import Path

import pandas as pd

from .base import Backend


def build_tsv_backend(run_dir: Path) -> Backend:
    def read_frame_from_tsv(table_name: str) -> pd.DataFrame:
        for table_path in run_dir.glob("*.tsv"):
            if table_path.stem == table_name:
                return pd.read_csv(table_path, sep="\t", index_col="name")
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
            df.to_csv(tmp, sep="\t")
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    return read_frame_from_tsv, write_frame_to_tsv
