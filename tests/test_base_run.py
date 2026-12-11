"""Tests for the run driver: row selection (``--where``) and the resume skip
(``ManifestCtx.ready``)."""

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from prosapia.core.base_run import (
    DesignCounts,
    ManifestCtx,
    apply_where,
    build_run_parser,
    check_leaf_meta,
    describe_filter,
    describe_nothing,
    describe_submission,
    read_run_meta,
    run_from_args,
    write_meta,
)
from prosapia.core import DataManager, Table
from prosapia.core.config import Config
from prosapia.core.naming import PARENT_NAME, PARENT_TABLE, SUBMISSIONS_DIRNAME
from prosapia.core.tool import ToolMetadata
from prosapia.errors import SapiaError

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
    with pytest.raises(SapiaError, match="nope"):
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


# --- the leaf: one identity, created once ------------------------------------


def test_check_leaf_meta_skips_keys_either_side_lacks(tmp_path):
    # An older leaf recorded per-run fields there and no dir_label.
    write_meta(tmp_path, input_column="pdb", args={"alpha": 1}, root_designs=["d"])
    check_leaf_meta(tmp_path, {"input_column": "pdb", "dir_label": ""})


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


def _register_t0(run_dir):
    """An update tool's target must already be in the registry."""
    DataManager(run_dir).rm.register_table(Table("t0", 0, "", None, "import"))


def _runner(tmp_path, monkeypatch, executor=lambda ctx: None, manifest=lambda ctx: [("row",)]):
    """``run(*flags)`` submits update tool ``t`` on table t0 with a fake executor."""
    monkeypatch.setattr("prosapia.core.base_run.get_executor", lambda name: executor)
    _register_t0(tmp_path)
    metadata = ToolMetadata("t", "update")
    parser = build_run_parser(CFG, metadata, "t.sh", "pdb", _add_tool_flags)

    def run(*flags):
        args = parser.parse_args([str(tmp_path), "-t", "t0", *flags])
        run_from_args(CFG, metadata, manifest, args)

    return run, tmp_path / "t0" / "t"


def _subs(leaf):
    d = leaf / SUBMISSIONS_DIRNAME
    return sorted(d.iterdir()) if d.is_dir() else []


def _create_runner(tmp_path, monkeypatch, executor, *flags):
    """``run()`` submits create tool ``c`` on t0, which reserves child table1."""
    monkeypatch.setattr("prosapia.core.base_run.get_executor", lambda name: executor)
    _register_t0(tmp_path)
    metadata = ToolMetadata("c", "create")
    parser = build_run_parser(CFG, metadata, "c.sh", "pdb")
    args = parser.parse_args([str(tmp_path), "-t", "t0", *flags])
    return lambda: run_from_args(CFG, metadata, lambda ctx: [("row",)], args)


def _registered(run_dir):
    return list(DataManager(run_dir).rm.get_registry().index)


def test_run_writes_the_leaf_and_submission_sidecars(tmp_path, monkeypatch):
    run, leaf = _runner(tmp_path, monkeypatch)
    keep_all = tmp_path / "keep_all.py"
    keep_all.write_text("def apply_filter(df):\n    return df\n")
    run("--alpha", "3", "--pdb-in", "x.pdb", "--filter", str(keep_all))
    assert read_run_meta(leaf) == {"tool": "t", "input_column": "pdb", "dir_label": ""}
    [sub] = _subs(leaf)
    meta = read_run_meta(sub)
    assert meta["args"] == {"alpha": 3, "pdb_in": "x.pdb"}
    assert meta["filter"] == str(keep_all) and meta["where"] is None
    assert "timestamp" in meta


def test_resubmit_may_change_tool_flags_but_not_the_input_column(tmp_path, monkeypatch):
    run, leaf = _runner(tmp_path, monkeypatch)
    run("--alpha", "3")
    run("--alpha", "4")
    assert [s.name for s in _subs(leaf)] == ["00", "01"]
    assert [read_run_meta(s)["args"]["alpha"] for s in _subs(leaf)] == [3, 4]
    with pytest.raises(SapiaError, match="input_column 'pdb' -> 'seq'"):
        run("-i", "seq")
    assert len(_subs(leaf)) == 2


def test_the_tools_write_meta_merges_into_its_submission(tmp_path, monkeypatch):
    def manifest(ctx):
        ctx.write_meta(root_designs=["g0"])
        return [("row",)]

    run, leaf = _runner(tmp_path, monkeypatch, manifest=manifest)
    run("--alpha", "3")
    [sub] = _subs(leaf)
    meta = read_run_meta(sub)
    assert meta["root_designs"] == ["g0"]
    assert meta["args"]["alpha"] == 3  # the driver's fields survive the tool's write
    assert "root_designs" not in read_run_meta(leaf)


# --- a failed submit leaves nothing behind -----------------------------------


def test_a_plan_failure_writes_nothing(tmp_path, monkeypatch):
    run = _create_runner(tmp_path, monkeypatch, lambda ctx: None, "-w", "nope=1")
    with pytest.raises(SapiaError, match="nope"):
        run()
    assert _registered(tmp_path) == ["t0"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["_registry.tsv"]


def test_a_submission_name_clash_fails_without_touching_the_other(tmp_path, monkeypatch):
    # Two submits that picked the same NN: the loser must not remove the winner's dir.
    run, leaf = _runner(tmp_path, monkeypatch)
    run()
    [winner] = _subs(leaf)
    monkeypatch.setattr("prosapia.core.base_run.next_submission_dir", lambda d: d / "00")
    with pytest.raises(FileExistsError):
        run()
    assert _subs(leaf) == [winner]
    assert (winner / "manifest.txt").is_file()


def test_nothing_to_submit_removes_a_new_leaf(tmp_path, monkeypatch, capsys):
    def manifest(ctx):
        (ctx.submission_dir / "staged.pdb").write_text("x")
        return []

    run, leaf = _runner(tmp_path, monkeypatch, manifest=manifest)
    run()  # not an error: reported, and every write undone
    assert "Nothing to submit" in capsys.readouterr().err
    assert not leaf.parent.exists()  # t0/ was new too


def test_nothing_to_submit_keeps_the_table_dir_of_other_leaves(tmp_path, monkeypatch):
    run, leaf = _runner(tmp_path, monkeypatch, manifest=lambda ctx: [])
    (leaf.parent / "other").mkdir(parents=True)
    run()
    assert [p.name for p in leaf.parent.iterdir()] == ["other"]


def test_a_failed_resubmit_removes_only_its_submission(tmp_path, monkeypatch):
    calls = []

    def executor(ctx):
        calls.append(ctx)
        if len(calls) == 2:
            raise RuntimeError("sbatch exited 1")

    run, leaf = _runner(tmp_path, monkeypatch, executor=executor)
    run()
    [first] = _subs(leaf)
    with pytest.raises(RuntimeError, match="sbatch"):
        run()
    assert _subs(leaf) == [first]
    assert read_run_meta(leaf)["tool"] == "t"


def test_a_failure_after_the_executor_accepted_keeps_the_submission(tmp_path, monkeypatch):
    # e.g. a local run whose tasks ran and failed, or a later SLURM chunk refused
    def executor(ctx):
        ctx.accepted()
        raise RuntimeError("1/1 task(s) failed")

    run, leaf = _runner(tmp_path, monkeypatch, executor=executor)
    with pytest.raises(RuntimeError, match="failed"):
        run()
    [sub] = _subs(leaf)
    assert (sub / "manifest.txt").is_file()
    assert read_run_meta(leaf)["tool"] == "t"


def test_a_submit_the_executor_refused_registers_no_table(tmp_path, monkeypatch):
    def executor(ctx):
        raise RuntimeError("sbatch exited 1")

    run = _create_runner(tmp_path, monkeypatch, executor)
    with pytest.raises(RuntimeError, match="sbatch"):
        run()
    assert _registered(tmp_path) == ["t0"]
    assert not (tmp_path / "table1").exists()


def test_the_table_is_registered_before_the_executor_and_kept_once_it_accepts(
    tmp_path, monkeypatch
):
    def executor(ctx):
        assert _registered(tmp_path) == ["t0", "table1"]  # collect needs its lineage
        ctx.accepted()
        raise RuntimeError("1/1 task(s) failed")

    run = _create_runner(tmp_path, monkeypatch, executor)
    with pytest.raises(RuntimeError, match="failed"):
        run()
    assert _registered(tmp_path) == ["t0", "table1"]
    assert len(_subs(tmp_path / "table1" / "c")) == 1


def test_a_failed_resubmit_keeps_the_table_an_earlier_submit_registered(
    tmp_path, monkeypatch
):
    # The second register finds the row already there, so its failure must not
    # unregister a table that may already hold collected rows.
    calls = []

    def executor(ctx):
        calls.append(ctx)
        if len(calls) == 2:
            raise RuntimeError("sbatch exited 1")

    run = _create_runner(tmp_path, monkeypatch, executor)
    run()
    with pytest.raises(RuntimeError, match="sbatch"):
        run()
    assert _registered(tmp_path) == ["t0", "table1"]
    assert len(_subs(tmp_path / "table1" / "c")) == 1


def test_a_clean_submit_registers_its_table(tmp_path, monkeypatch):
    # An executor that never calls accepted(): the final pivot still keeps everything.
    run = _create_runner(tmp_path, monkeypatch, lambda ctx: None)
    run()
    assert _registered(tmp_path) == ["t0", "table1"]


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
    assert ctx.out_dir.parts[-4:-1] == ("t0", "t", "submissions")
    assert ctx.out_dir.name == "00"
    assert ctx.out_dir.parents[3].resolve() == (tmp_path / "run").resolve()


# --- what the run reports ---------------------------------------------------------


def test_describe_filter_counts_each_step():
    steps = [("--filter top.py", 40), ("--where gen=2", 12)]
    assert (
        describe_filter("rfd_t1", 120, steps)
        == "rfd_t1: 120 → 40 designs (--filter top.py) → 12 (--where gen=2)"
    )


def test_describe_submission():
    c = DesignCounts(selected=40, cleaned=0, no_input=2, done=36, skipped=1)
    assert (
        describe_submission(c, 1, "to slurm (job 7)", "pdb")
        == "1 of 40 designs to slurm (job 7) · 36 already OK · 1 skipped · 2 without pdb"
    )
    every = DesignCounts(selected=40, cleaned=0, no_input=0, done=0, skipped=0)
    assert describe_submission(every, 10, "locally", "pdb") == (
        "40 designs as 10 tasks locally"
    )
    root = DesignCounts(selected=0, cleaned=0, no_input=0, done=0, skipped=0)
    assert describe_submission(root, 8, "to slurm", "pdb") == "8 tasks to slurm"


def test_describe_nothing():
    done = DesignCounts(selected=40, cleaned=0, no_input=0, done=40, skipped=0)
    assert describe_nothing(done, 40, "pdb") == "to submit: 40 designs · 40 already OK"
    none = DesignCounts(selected=0, cleaned=0, no_input=0, done=0, skipped=0)
    assert describe_nothing(none, 40, "pdb") == "to submit: --filter / --where kept no designs"


def test_run_reports_filter_skips_and_what_it_submitted(tmp_path, monkeypatch, capsys):
    _lineage(tmp_path)
    monkeypatch.setattr(
        "prosapia.core.base_run.get_executor", lambda name: lambda ctx: "to slurm (job 7)"
    )
    metadata = ToolMetadata("t", "update")
    args = build_run_parser(CFG, metadata, "t.sh", "pdb").parse_args(
        [str(tmp_path), "-t", "t1", "-w", "score=good"]
    )

    def manifest(ctx):
        ctx.skip("d2", "pdb file missing")
        return [("d0",)]

    run_from_args(CFG, metadata, manifest, args)
    err = capsys.readouterr().err
    assert "Filtered t1: 3 → 2 designs (--where score=good)" in err
    assert "warning: 1 design skipped: pdb file missing (d2)" in err
    assert "Submitted 1 of 2 designs to slurm (job 7) · 1 skipped" in err
    assert f"sapia collect t {tmp_path} -t t1" in err


def test_a_refused_submit_says_nothing_was_kept(tmp_path, monkeypatch):
    def executor(ctx):
        raise SapiaError("sbatch exited 1: QOS limit")

    run, _ = _runner(tmp_path, monkeypatch, executor=executor)
    with pytest.raises(SapiaError) as exc:
        run()
    assert exc.value.__notes__ == [
        "nothing was kept: submission 00 was rolled back"
    ]
