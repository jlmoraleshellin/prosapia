#!/usr/bin/env python3
"""
Collect USalign comparison results into the table.

Reads the per-design ``<name>.tsv`` written by usalign.sh in each submission dir
and merges the metrics back as ``<leaf>_TM1`` ... ``<leaf>_Lali``, with the
superposed structure as ``<leaf>_path``.

Usage:
    sapia collect usalign outputs/RUN --table table1 [-l boltz_vs_openfold3]
"""

from typing import Any, Iterable

import pandas as pd

from prosapia.core import Collected, CollectCtx, CollectEach, DesignCtx

USALIGN_COLUMNS = ["TM1", "TM2", "RMSD", "ID1", "ID2", "IDali", "L1", "L2", "Lali"]


def collect_usalign(ctx: CollectCtx) -> CollectEach:
    """Per-design USalign collector: one ``<name>.tsv`` per design."""

    def one(d: DesignCtx) -> Iterable[Collected]:
        tsv_path = ctx.out_dir / f"{d.name}.tsv"
        if not tsv_path.is_file():
            return

        result_df = pd.read_csv(tsv_path, sep="\t")
        if result_df.empty:
            yield Collected(status="error: empty tsv", path="")
            return

        row_data = result_df.iloc[0]
        status = str(row_data["status"])
        if status != "OK":
            yield Collected(status=status, path="")
            return

        data: dict[str, Any] = {}
        for col in USALIGN_COLUMNS:
            try:
                data[col] = float(row_data[col])
            except (KeyError, ValueError, TypeError):
                data[col] = pd.NA
        yield Collected(status=status, path=str(row_data["sup_path"]), data=data)

    return one
