"""Backends: where a run's tables (and the registry) live on disk.

A backend is a pair of plain functions over whole pandas frames, built per run_dir:
``read(table_name) -> DataFrame`` (an empty frame indexed by ``name`` when the
table doesn't exist) and ``write(table_name, df)``. ``DataManager`` takes the
builder, ``build_backend(run_dir) -> Backend``; TSV is the default.
"""

from .base import Backend, BackendRead, BackendWrite  # noqa: F401
from .tsv import build_tsv_backend  # noqa: F401
