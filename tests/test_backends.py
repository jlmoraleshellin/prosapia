"""Tests for the TSV backend."""

from pathlib import Path

import pandas as pd
import pytest

from prosapia.core.backends import build_tsv_backend


def test_a_failed_table_write_keeps_the_old_file(tmp_path, monkeypatch):
    read, write = build_tsv_backend(tmp_path)
    write("t", pd.DataFrame({"a": [1]}, index=pd.Index(["r"], name="name")))

    def crash(self, path, **kw):
        Path(path).write_text("name\ta\nr\t")  # partial write, then die
        raise OSError("disk full")

    monkeypatch.setattr(pd.DataFrame, "to_csv", crash)
    with pytest.raises(OSError):
        write("t", pd.DataFrame({"a": [2]}, index=pd.Index(["r"], name="name")))
    monkeypatch.undo()
    assert read("t").at["r", "a"] == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["t.tsv"]
