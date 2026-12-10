"""Tests for the TSV backend: pandas' cell format and types survive pyarrow."""

import pandas as pd
import pytest

from prosapia.core.backends import build_tsv_backend, tsv
from prosapia.core.backends.tsv import read_tsv, write_tsv


def test_a_failed_table_write_keeps_the_old_file(tmp_path, monkeypatch):
    read, write = build_tsv_backend(tmp_path)
    write("t", pd.DataFrame({"a": [1]}, index=pd.Index(["r"], name="name")))

    def crash(table, f, **kw):
        f.write(b"r\t")  # partial write, then die
        raise OSError("disk full")

    monkeypatch.setattr(tsv.pacsv, "write_csv", crash)
    with pytest.raises(OSError):
        write("t", pd.DataFrame({"a": [2]}, index=pd.Index(["r"], name="name")))
    monkeypatch.undo()
    assert read("t").at["r", "a"] == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["t.tsv"]


def test_a_table_round_trips_in_pandas_cell_format(tmp_path):
    names = pd.Index(["001", "002"], name="name")
    df = pd.DataFrame(
        {
            "ok": [True, False],
            "score": [2.0, 0.5],
            "mixed": pd.Series(["x", 1.5], index=names, dtype=object),
            "created_at": ["2026-11-11T10:00:00+00:00"] * 2,
            "empty": [None, None],
            "status": ["ok", None],
        },
        index=names,
    )
    path = tmp_path / "t.tsv"
    write_tsv(path, df)
    assert path.read_text().splitlines() == [
        "name\tok\tscore\tmixed\tcreated_at\tempty\tstatus",
        "001\tTrue\t2.0\tx\t2026-11-11T10:00:00+00:00\t\tok",
        "002\tFalse\t0.5\t1.5\t2026-11-11T10:00:00+00:00\t\t",
    ]
    back = read_tsv(path)
    assert list(back.index) == ["001", "002"]
    assert back["ok"].dtype == bool
    assert back["score"].dtype == "float64"
    assert back.at["001", "created_at"] == "2026-11-11T10:00:00+00:00"
    assert back["empty"].dtype == "float64"
    assert pd.isna(back.at["002", "status"])


def test_a_cell_with_a_tab_is_quoted(tmp_path):
    df = pd.DataFrame({"note": ["a\tb", 'say "hi"']}, index=pd.Index(["r", "s"], name="name"))
    path = tmp_path / "t.tsv"
    write_tsv(path, df)
    assert read_tsv(path)["note"].tolist() == ["a\tb", 'say "hi"']


def test_a_frame_grown_row_by_row_writes_cleanly(tmp_path):
    # pyarrow's CSV writer garbles a column whose chunks differ from its neighbours'.
    df = pd.DataFrame(index=pd.Index([], name="name"))
    df.loc["t0", "gen"] = 0
    df.loc["t0", "tool"] = "rfd"
    df.loc["t1", "gen"] = 1
    df.loc["t1", "tool"] = "x"
    path = tmp_path / "t.tsv"
    write_tsv(path, df)
    assert path.read_text() == "name\tgen\ttool\nt0\t0.0\trfd\nt1\t1.0\tx\n"
