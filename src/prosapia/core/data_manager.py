import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from .naming import CLEANED, GEN, PARENT_TABLE, PARENT_NAME, ROOT_PARENT
from ..errors import SapiaError

# The table catalog ("registry") is just another frame -- a TSV read/written
# through the same DataManager backend as every data table. Its index ("name") holds
# table names; columns describe the table graph.
REGISTRY_TABLE = "_registry"


def _norm(value) -> str:
    """Normalize a registry cell for identity comparison.

    Treats NA/None/blank as ``""`` and collapses integral floats to their int
    form, so a ``gen`` read back as ``1.0`` matches a freshly computed ``1``
    (pandas upcasts int columns to float when a row is appended via ``.loc``).
    """
    if value is None or pd.isna(value):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _parent_sentinel(table: "Table") -> str:
    return table.parent_table_name if table.parent_table_name else ROOT_PARENT


def _is_registered(reg: pd.DataFrame, table: "Table") -> bool:
    """Whether ``reg`` already holds ``table``; raises if it holds that name with a
    different lineage."""
    if table.table_name not in reg.index:
        return False
    existing = reg.loc[table.table_name]
    want_identity = {
        PARENT_TABLE: _parent_sentinel(table),
        GEN: table.gen,
        "table_label": table.table_label,
    }
    mismatches = {
        k: (existing.get(k), v)
        for k, v in want_identity.items()
        if _norm(existing.get(k)) != _norm(v)
    }
    if mismatches:
        raise SapiaError(
            f"table {table.table_name} is already registered with a different "
            f"lineage: {mismatches}",
            hint="pass a distinct --table-label to fork",
        )
    return True


def _registry_row(table: "Table") -> dict[str, Any]:
    return {
        GEN: int(table.gen),  # type: ignore
        "table_label": table.table_label or pd.NA,
        PARENT_TABLE: _parent_sentinel(table),
        "tool": table.tool_name,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


@dataclass
class Table:
    """Handle to a table: its name plus the lineage metadata from the registry."""

    table_name: str
    gen: int | None = None
    table_label: str | None = None
    parent_table_name: str | None = None
    tool_name: str | None = None


# Data backend can be a single function with two methods:
# - read
# - write

# Both are constant and only knows about pandas as it will always be the main df manager.
Frames = dict[str, pd.DataFrame]
BackendRead = Callable[[str], pd.DataFrame]
BackendWrite = Callable[[str, pd.DataFrame], None]
Backend = tuple[BackendRead, BackendWrite]


def build_tsv_backend(run_dir: Path) -> tuple[BackendRead, BackendWrite]:

    def read_frame_from_tsv(table_name: str) -> pd.DataFrame:
        for table_path in run_dir.glob("*.tsv"):
            if table_path.stem == table_name:
                frame = pd.read_csv(table_path, sep="\t", index_col="name")
                return frame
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


class RegistryManager:
    """The table catalog (the ``_registry`` table): table-level lineage, read fresh per op."""

    def __init__(self, data_manager: "DataManager"):
        self.dm = data_manager

    def _read(self) -> pd.DataFrame:
        """Read the registry frame fresh (empty frame if it doesn't exist yet)."""
        return self.dm.read_frame(REGISTRY_TABLE)

    def derive_new_table(
        self, parent_table: str | None, table_label: str = ""
    ) -> Table:
        """Derive a new table handle (root if ``parent_table`` is None, else a child). Pure; does not register."""
        reg = self._read()
        if parent_table:
            if parent_table not in reg.index:
                raise KeyError(
                    f"Parent table {parent_table!r} not in registry. Create it first."
                )
            gen = int(reg.at[parent_table, GEN]) + 1  # type: ignore
            raw = reg.at[parent_table, "table_label"]
            parent_label = "" if pd.isna(raw) else str(raw)
            if table_label and parent_label:
                label = f"{parent_label}_{table_label}"
            else:
                label = table_label or parent_label
        else:
            gen = 0
            label = table_label

        name = f"table{gen}_{label}" if label else f"table{gen}"
        return Table(
            table_name=name,
            gen=gen,
            table_label=label,
            parent_table_name=parent_table,
        )

    def register_table(self, table: Table) -> bool:
        """Record a new table in the registry; True if this call added it.

        Idempotent on identical lineage (False, ``created_at`` kept), raises on a
        conflicting one. Only a True call may be compensated by ``unregister_table``:
        a False one found the row already there, owned by someone else.
        """
        reg = self._read()
        if _is_registered(reg, table):
            return False
        reg = self.dm.update(reg, table.table_name, _registry_row(table))
        self.dm.write_frame(REGISTRY_TABLE, reg)
        return True

    def unregister_table(self, table: Table) -> None:
        """Remove ``table``'s row (no-op if absent): the compensation for a
        ``register_table`` that returned True."""
        reg = self._read()
        if table.table_name in reg.index:
            self.dm.write_frame(REGISTRY_TABLE, reg.drop(index=table.table_name))

    def get_table(self, table_name: str) -> Table:
        """Return the ``Table`` handle for ``table_name`` (bare handle with ``None`` metadata if unregistered)."""
        reg = self._read()
        if table_name not in reg.index:
            return Table(table_name=table_name)
        row = reg.loc[table_name]
        parent = row[PARENT_TABLE]
        raw_tool = row["tool"] if "tool" in reg.columns else None
        return Table(
            table_name=table_name,
            gen=int(row[GEN]),  # type: ignore
            table_label=_norm(row["table_label"]),
            parent_table_name=None if parent == ROOT_PARENT else str(parent),  # type: ignore
            tool_name=str(raw_tool) if pd.notna(raw_tool) else None,  # type: ignore
        )

    def resolve_output_table(
        self,
        src_table: str | None,
        tool_creates_table: bool,
        tool_name: str,
        table_label: str = "",
    ) -> Table:
        """Resolve the table a run writes to: a new child/root handle for create, else
        ``src_table``. Pure: registering a create's table is the caller's step."""
        if not tool_creates_table:
            if src_table is None:
                raise SapiaError(
                    f"{tool_name} annotates an existing table in place",
                    hint="pass the table with -t/--table",
                )
            if src_table not in self._read().index:
                raise SapiaError(
                    f"no table {src_table} in the registry",
                    hint="check the name, or import it first (sapia import-table)",
                )
            return self.get_table(src_table)
        output_table = self.derive_new_table(src_table, table_label)
        # Provenance: the tool that creates this table.
        output_table.tool_name = tool_name
        return output_table

    def get_registry(self) -> pd.DataFrame:
        """The table registry as a DataFrame (index = table name)."""
        return self._read()


class DataManager:
    """Facade over a run_dir's data, usable as a context manager.

    Unpacks as ``(dm, (read_frame, write_frame), rm)``; ``__exit__`` is scope-only.
    """

    def __init__(
        self,
        run_dir: Path,
        build_backend: Callable[..., Backend] = build_tsv_backend,
    ):
        self.read_frame, backend_write = build_backend(run_dir)
        # Frames ``lookup`` reads while walking the lineage (see ``_lineage_frame``).
        self._lineage_cache: dict[str, pd.DataFrame] = {}

        def write_frame(table_name: str, df: pd.DataFrame) -> None:
            self._lineage_cache.pop(table_name, None)
            backend_write(table_name, df)

        self.write_frame = write_frame
        self.rm = RegistryManager(self)

    def _lineage_frame(self, table_name: str) -> pd.DataFrame:
        """``read_frame`` memoised for ``lookup``, dropped when the table is written.

        A manifest builder or collector calls ``lookup`` once per row and per
        placeholder, and every call walks up the lineage; without this each hop
        re-parses a whole ancestor TSV (minutes for thousands of rows on a deep, wide
        lineage). Only ``lookup`` reads through here and it never mutates what it
        gets, so the shared frame is safe; the public ``read_frame`` stays uncached
        because its callers mutate the frames they receive. The cache lives as long
        as the ``DataManager`` (one command) and ``write_frame`` invalidates it.
        """
        frame = self._lineage_cache.get(table_name)
        if frame is None:
            frame = self._lineage_cache[table_name] = self.read_frame(table_name)
        return frame

    def __enter__(
        self,
    ) -> tuple["DataManager", Backend, RegistryManager]:
        return self, (self.read_frame, self.write_frame), self.rm

    def __exit__(self, exc_type, exc, tb) -> None:
        return None  # never swallows an exception

    def update(self, df: pd.DataFrame, iname: str, data: dict) -> pd.DataFrame:
        """Set ``data`` on row ``iname``, adding columns as needed."""
        for k, v in data.items():
            if k not in df.columns:
                df[k] = pd.NA
            try:
                df.loc[iname, k] = v
            except (TypeError, ValueError):
                # Existing column dtype can't hold v (e.g. a str into an
                # all-NaN float64 column read back from TSV); widen to object.
                df[k] = df[k].astype(object)
                df.loc[iname, k] = v
        return df

    def apply_updates(
        self, df: pd.DataFrame, updates: dict[str, dict[str, Any]]
    ) -> pd.DataFrame:
        """Write every row of ``updates`` into ``df`` in one pass.

        Existing rows are overwritten column-wise, NA included (disk wins); new
        rows are appended in dict order; new columns are added. One pass instead
        of a per-row ``update`` loop, which enlarges the frame row by row and is
        quadratic.
        """
        if not updates:
            return df
        new = pd.DataFrame.from_dict(updates, orient="index")
        new.index.name = df.index.name
        existing = new.index.intersection(df.index)

        df = df.reindex(columns=df.columns.union(new.columns, sort=False))
        if len(existing):
            # Object dtype can hold anything; the TSV backend re-infers on read.
            cols = [c for c in new.columns if df[c].dtype != new[c].dtype]
            df[cols] = df[cols].astype(object)
            df.loc[existing, new.columns] = new.loc[existing].to_numpy()
        added = new.index.difference(df.index, sort=False)
        if len(added):
            df = pd.concat([df, new.loc[added]])
        return df

    def trace_lineage(
        self, table_name: str, name: str, include_self: bool = False
    ) -> list[tuple[str, str]]:
        """Walk ``parent_table``/``parent_name`` from a row to the root, returning ``(table, name)`` pairs."""
        chain: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        cur_table, cur_name = table_name, name
        if include_self:
            chain.append((cur_table, cur_name))
        while True:
            df = self.read_frame(cur_table)
            if cur_name not in df.index:
                break
            row = df.loc[cur_name]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[0]
            parent_table = row.get(PARENT_TABLE) if PARENT_TABLE in row.index else None
            parent_name = row.get(PARENT_NAME) if PARENT_NAME in row.index else None
            if (
                parent_table is None
                or parent_name is None
                or pd.isna(parent_table)
                or pd.isna(parent_name)
            ):
                break
            key = (str(parent_table), str(parent_name))
            if key in seen:  # cycle guard
                break
            seen.add(key)
            chain.append(key)
            cur_table, cur_name = key
        return chain

    def join_lineage(self, table_name: str) -> pd.DataFrame:
        """Return ``table_name``'s frame left-joined with every ancestor table's columns.

        Walks the table-level parent chain from the registry (nearest ancestor
        first). At each hop it joins on the working frame's current
        ``parent_name`` -> the ancestor's index, then carries the ancestor's own
        ``parent_name`` forward as the next join key. Ancestor columns are merged
        under their plain names; a name already present in a closer frame is
        qualified with the ancestor table name (e.g. ``table0_grow_hairpin.parent_name``),
        the same ``<table>.<column>`` form ``lookup`` accepts.
        Ancestor ``*_status`` columns are dropped; ``*_path`` columns are kept so
        ancestor structures stay viewable. A root table (no parent) is returned as-is.
        """
        frame = self.read_frame(table_name)
        if frame.empty or PARENT_NAME not in frame.columns:
            return frame

        joined = frame.copy()
        current_key = frame[PARENT_NAME]
        table = self.rm.get_table(table_name)
        seen: set[str] = {table_name}

        while table.parent_table_name and table.parent_table_name not in seen:
            seen.add(table.parent_table_name)
            anc = self.read_frame(table.parent_table_name)
            if anc.empty:
                break
            aligned = anc.reindex(current_key.values)
            for col in anc.columns:
                if col.endswith("_status"):
                    continue
                out_col = (
                    f"{table.parent_table_name}.{col}"
                    if col in joined.columns
                    else col
                )
                joined[out_col] = aligned[col].to_numpy()
            # Carry the ancestor's parent_name forward as the next join key.
            if PARENT_NAME in anc.columns:
                current_key = pd.Series(
                    aligned[PARENT_NAME].to_numpy(), index=joined.index
                )
            else:
                break
            table = self.rm.get_table(table.parent_table_name)

        return joined

    def _split_table_ref(self, column: str) -> tuple[str | None, str]:
        """Split a ``<table>.<column>`` reference; ``(None, column)`` if unqualified.

        The prefix must be a registered table name (longest match wins), so a plain
        column that happens to contain a dot is left as-is.
        """
        if "." not in column:
            return None, column
        tables = [
            str(t)
            for t in self._lineage_frame(REGISTRY_TABLE).index
            if column.startswith(f"{t}.")
        ]
        if not tables:
            return None, column
        table = max(tables, key=len)
        return table, column[len(table) + 1 :]

    def lookup(
        self,
        df: pd.DataFrame,
        name: str,
        column: str,
        default=pd.NA,
        table: str | None = None,
    ):
        """Read ``column`` for ``name``, resolving inherited values up the lineage (df-first).

        The nearest table holding a value wins. A ``<table>.<column>`` reference reads
        only that table of the design's lineage.
        """
        pinned, column = self._split_table_ref(column)
        cur_df, cur_name, cur_table = df, name, table
        seen: set[tuple[str, str]] = set()
        while True:
            if pinned is None or cur_table == pinned:
                if cur_name in cur_df.index and column in cur_df.columns:
                    val = cur_df.at[cur_name, column]
                    if isinstance(val, pd.Series):
                        val = val.iloc[0]
                    if pd.notna(val):
                        return val
                if pinned is not None:
                    return default
            if cur_name not in cur_df.index:
                return default
            row = cur_df.loc[cur_name]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[0]
            parent_table = row.get(PARENT_TABLE) if PARENT_TABLE in row.index else None
            parent_name = row.get(PARENT_NAME) if PARENT_NAME in row.index else None
            if (
                parent_table is None
                or parent_name is None
                or pd.isna(parent_table)
                or pd.isna(parent_name)
            ):
                return default
            key = (str(parent_table), str(parent_name))
            if key in seen:  # cycle guard
                return default
            seen.add(key)
            cur_df, cur_name, cur_table = self._lineage_frame(key[0]), key[1], key[0]


# Type alias for a lineage lookup function (row name + column -> value)
# walking parent_table/parent_name. No write access to the DataManager is exposed.
LookupFn = Callable[[str, str], Any]


# FILTERING FUNCTIONS
def cleaned_rows(df: pd.DataFrame) -> pd.Index:
    """Names of the rows ``sapia clean`` retired: any ``*_status`` is ``cleaned``."""
    cols = [c for c in df.columns if str(c).endswith("_status")]
    if not cols:
        return df.index[:0]
    return df.index[(df[cols] == CLEANED).any(axis=1)]


def clean_ready(df: pd.DataFrame, input_column: str) -> pd.DataFrame:
    """Rows whose ``input_column`` is present (non-null, non-empty) and that ``sapia
    clean`` hasn't retired -- the inputs a run/collect should act on.

    Defensive: an empty frame or a missing ``input_column`` keeps every row that isn't
    retired, so root tools (empty source table) and tools that key off a different
    column never crash on this shared filter.
    """
    if df.empty:
        return df
    df = df[~df.index.isin(cleaned_rows(df))]
    if input_column not in df.columns:
        return df
    col = df[input_column]
    return df[col.notna() & (col != "")]
