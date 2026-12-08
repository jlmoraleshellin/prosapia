"""Tests for the run driver: row selection (``--where``) and the resume skip
(``ManifestCtx.ready``)."""

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from prosapia.core.base_run import (
    ManifestCtx,
    apply_where,
    build_run_parser,
    check_input_column,
    read_run_meta,
    run_from_args,
    write_run_meta,
)
from prosapia.core import DataManager, Table
from prosapia.core.config import Config
from prosapia.core.naming import PARENT_NAME, PARENT_TABLE
from prosapia.core.tool import ToolMetadata

CFG = Config()


def _df():
    return pd.DataFrame(
        {"merge_source": ["a", "a", "b"], "n": [1, 2, 2]},
        index=pd.Index(["r1", "r2", "r3"], name="name"),
    )


def test_single_clause():
    assert list(apply_where(_df(), ["merge_source=a"]).index) == ["r1", "r2"]


def test_clauses_combine_with_and():
    assert list(apply_where(_df(), ["merge_source=a", "n=2"]).index) == ["r2"]


def test_values_compared_as_strings():
    assert list(apply_where(_df(), ["n=2"]).index) == ["r2", "r3"]


def test_missing_column_raises():
    with pytest.raises(KeyError, match="nope"):
        apply_where(_df(), ["nope=1"])


def test_bad_clause_raises():
    with pytest.raises(ValueError, match="COL=VALUE"):
        apply_where(_df(), ["merge_source"])


# --- ManifestCtx.ready: resume skip for update and create tools ---------------


def _ctx(df, target_df, out_dir, force=False, creates_table=None):
    args = SimpleNamespace(input_column="pdb", force=force)
    if creates_table is None:
        creates_table = target_df is not df
    return ManifestCtx(
        source_df=df,
        target_df=target_df,
        args=args,
        submission_dir=out_dir,
        leaf=out_dir.name,
        tool_creates_table=creates_table,
        lookup=lambda *a, **k: None,
        write_meta=lambda **k: None,
    )


def _parents():
    return pd.DataFrame(
        {"pdb": ["/p1.pdb", "/p2.pdb", "/p3.pdb", None]},
        index=pd.Index(["p1", "p2", "p3", "p4"], name="name"),
    )


def test_ready_update_skips_ok_rows(tmp_path):
    df = _parents()
    df["boltz_status"] = ["OK", "failed", None, None]
    ctx = _ctx(df, df, tmp_path / "table1" / "boltz")
    assert list(ctx.ready.index) == ["p2", "p3"]


def test_ready_create_skips_parents_with_an_ok_child(tmp_path):
    children = pd.DataFrame(
        {
            PARENT_NAME: ["p1", "p1", "p2"],
            "rfdiffusion_status": ["OK", "failed", "failed"],
        },
        index=pd.Index(["p1_d0", "p1_d1", "p2_d0"], name="name"),
    )
    ctx = _ctx(_parents(), children, tmp_path / "table1" / "rfdiffusion")
    # p1 has an OK child -> done; p2 only failed children -> resubmit;
    # p3 never produced a child -> resubmit; p4 has no input -> never ready.
    assert list(ctx.ready.index) == ["p2", "p3"]


def test_ready_create_submits_everything_before_first_collect(tmp_path):
    empty = pd.DataFrame()
    empty.index.name = "name"
    ctx = _ctx(_parents(), empty, tmp_path / "table1" / "rfdiffusion")
    assert list(ctx.ready.index) == ["p1", "p2", "p3"]


def test_ready_create_ignores_other_leafs_status(tmp_path):
    children = pd.DataFrame(
        {PARENT_NAME: ["p1"], "rfdiffusion_other_status": ["OK"]},
        index=pd.Index(["p1_d0"], name="name"),
    )
    ctx = _ctx(_parents(), children, tmp_path / "table1" / "rfdiffusion")
    assert list(ctx.ready.index) == ["p1", "p2", "p3"]


def test_ready_create_ignores_source_rows_it_produced(tmp_path):
    # A proteinmpnn child table carries proteinmpnn_status == OK on every row it
    # minted. Running proteinmpnn again on that table must not read that as done.
    df = _parents()
    df["proteinmpnn_status"] = ["OK", "OK", "OK", "OK"]
    empty = pd.DataFrame()
    empty.index.name = "name"
    ctx = _ctx(df, empty, tmp_path / "table2" / "proteinmpnn", creates_table=True)
    assert list(ctx.ready.index) == ["p1", "p2", "p3"]


def test_ready_force_reincludes_done_parents(tmp_path):
    children = pd.DataFrame(
        {PARENT_NAME: ["p1"], "rfdiffusion_status": ["OK"]},
        index=pd.Index(["p1_d0"], name="name"),
    )
    ctx = _ctx(_parents(), children, tmp_path / "table1" / "rfdiffusion", force=True)
    assert list(ctx.ready.index) == ["p1", "p2", "p3"]


# --- check_input_column: one leaf, one input column ---------------------------


def test_check_input_column_passes_without_sidecar(tmp_path):
    check_input_column(tmp_path, "pdb")


def test_check_input_column_passes_on_same_column(tmp_path):
    write_run_meta(tmp_path, input_column="pdb")
    check_input_column(tmp_path, "pdb")


def test_check_input_column_refuses_a_different_column(tmp_path):
    leaf = tmp_path / "boltz"
    leaf.mkdir()
    write_run_meta(leaf, input_column="pdb")
    with pytest.raises(SystemExit, match="'boltz'.*'pdb'.*'relaxed_pdb'.*--dir-label"):
        check_input_column(leaf, "relaxed_pdb")


# --- the run sidecar records the tool's own flags ----------------------------


def _add_tool_flags(parser):
    parser.add_argument("--alpha", type=int, default=1)
    parser.add_argument("--pdb-in", type=Path, default=None)


def test_run_parser_records_the_tool_flags():
    parser = build_run_parser(
        CFG, ToolMetadata("t", "update"), "t.sh", "pdb", _add_tool_flags
    )
    assert parser.parse_args(["run", "-t", "t0"]).tool_args == ["alpha", "pdb_in"]
    bare = build_run_parser(CFG, ToolMetadata("t", "update"), "t.sh", "pdb")
    assert bare.parse_args(["run", "-t", "t0"]).tool_args == []


def test_run_meta_serializes_paths(tmp_path):
    write_run_meta(tmp_path, args={"pdb_in": Path("in/x.pdb")})
    assert read_run_meta(tmp_path)["args"] == {"pdb_in": "in/x.pdb"}


def _register_t0(run_dir):
    """An update tool's target must already be in the registry."""
    DataManager(run_dir).rm.register_table(Table("t0", 0, "", None, "import"))


def test_run_writes_tool_flags_to_the_sidecar(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "prosapia.core.base_run.get_executor", lambda name: lambda ctx: None
    )
    _register_t0(tmp_path)
    metadata = ToolMetadata("t", "update")
    parser = build_run_parser(CFG, metadata, "t.sh", "pdb", _add_tool_flags)
    args = parser.parse_args(
        [str(tmp_path), "-t", "t0", "--alpha", "3", "--pdb-in", "x.pdb"]
    )
    run_from_args(CFG, metadata, lambda ctx: [("row",)], args)
    meta = read_run_meta(tmp_path / "t0" / "t")
    assert meta["args"] == {"alpha": 3, "pdb_in": "x.pdb"}
    assert meta["input_column"] == "pdb"


# --- --filter / --where see the ancestors' columns ----------------------------


def _lineage(tmp_path):
    """Root t0 (one backbone per row, scored) -> child t1 (one design per backbone).
    ``seq`` is on both tables, so t0's copy is joined in as ``t0.seq``."""
    dm = DataManager(tmp_path)
    tables = [
        (
            Table("t0", 0, "", None, "rfd"),
            {
                "b0": {"score": "good", "seq": "A"},
                "b1": {"score": "bad", "seq": "B"},
                "b2": {"score": "good", "seq": "C"},
            },
        ),
        (
            Table("t1", 1, "", "t0", "mpnn"),
            {
                f"d{i}": {
                    PARENT_NAME: f"b{i}",
                    PARENT_TABLE: "t0",
                    "pdb": f"d{i}.pdb",
                    "seq": s,
                }
                for i, s in enumerate("XYZ")
            },
        ),
    ]
    for table, rows in tables:
        dm.rm.register_table(table)
        df = dm.read_frame(table.table_name)
        for name, data in rows.items():
            df = dm.update(df, name, data)
        dm.write_frame(table.table_name, df)


def _submitted(tmp_path, monkeypatch, *flags):
    """The source frame a run on t1 hands to build_manifest_fn."""
    monkeypatch.setattr(
        "prosapia.core.base_run.get_executor", lambda name: lambda ctx: None
    )
    metadata = ToolMetadata("t", "update")
    args = build_run_parser(CFG, metadata, "t.sh", "pdb").parse_args(
        [str(tmp_path), "-t", "t1", *flags]
    )
    seen = []
    run_from_args(CFG, metadata, lambda ctx: seen.append(ctx.source_df) or [("row",)], args)
    return seen[0]


def test_where_on_an_ancestor_column(tmp_path, monkeypatch):
    _lineage(tmp_path)
    df = _submitted(tmp_path, monkeypatch, "-w", "score=good")
    assert list(df.index) == ["d0", "d2"]
    # the tool still gets the plain source table
    assert "score" not in df.columns
    assert list(df["seq"]) == ["X", "Z"]


def test_filter_sees_qualified_ancestor_columns_and_keeps_its_order(
    tmp_path, monkeypatch
):
    _lineage(tmp_path)
    module = tmp_path / "keep.py"
    module.write_text(
        "def apply_filter(df):\n    return df[df['t0.seq'] != 'B'].iloc[::-1]\n"
    )
    df = _submitted(tmp_path, monkeypatch, "-f", str(module))
    assert list(df.index) == ["d2", "d0"]


# --- rows sapia clean retired are final ----------------------------------------


def test_ready_never_includes_cleaned_rows_even_with_force(tmp_path):
    df = _parents()
    df["af3_status"] = [None, "cleaned", None, None]
    for force in (False, True):
        ctx = _ctx(df, df, tmp_path / "table1" / "boltz", force=force)
        assert list(ctx.ready.index) == ["p1", "p3"]


def test_ready_create_counts_a_cleaned_child_as_done(tmp_path):
    children = pd.DataFrame(
        {PARENT_NAME: ["p1", "p2"], "rfdiffusion_status": ["cleaned", "failed"]},
        index=pd.Index(["p1_d0", "p2_d0"], name="name"),
    )
    ctx = _ctx(_parents(), children, tmp_path / "table1" / "rfdiffusion")
    assert list(ctx.ready.index) == ["p2", "p3"]


# --- run_dir is absolute from parse time on -----------------------------------


def test_a_relative_run_dir_is_made_absolute(tmp_path, monkeypatch):
    """A task script binds its out_dir at its own path and a manifest is read from
    another cwd entirely, so a relative run_dir must not survive the parser."""
    submitted = []
    monkeypatch.setattr(
        "prosapia.core.base_run.get_executor",
        lambda name: lambda ctx: submitted.append(ctx),
    )
    (tmp_path / "run").mkdir()
    _register_t0(tmp_path / "run")
    monkeypatch.chdir(tmp_path)

    metadata = ToolMetadata("t", "update")
    args = build_run_parser(CFG, metadata, "t.sh", "pdb").parse_args(["run", "-t", "t0"])
    assert args.run_dir.is_absolute()

    seen = []
    run_from_args(CFG, metadata, lambda ctx: seen.append(ctx) or [("row",)], args)

    # what the tool builds its manifest rows from
    assert seen[0].submission_dir.is_absolute()
    # what the executor passes the task script as its out_dir, and where the
    # manifest itself is written
    ctx = submitted[0]
    assert ctx.out_dir.is_absolute() and ctx.manifest_base.is_absolute()
    assert ctx.out_dir.parts[-4:] == ("t0", "t", "submissions", "00")
    assert ctx.out_dir.parents[3].resolve() == (tmp_path / "run").resolve()
