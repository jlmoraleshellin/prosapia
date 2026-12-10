"""Tests for ``sapia import-table``: registering existing structures/sequences as a root table."""

import json

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from prosapia.cli.delete import DeleteArgs, delete_from_args
from prosapia.cli.import_table import IMPORT_TOOL, ImportArgs, import_table_from_args
from prosapia.core import GEN, PARENT_NAME, PARENT_TABLE, ROOT_PARENT, DataManager, Table
from prosapia.core.data_manager import REGISTRY_TABLE
from prosapia.core.naming import RUN_META_FILENAME
from prosapia.server.app import build_app
from prosapia.errors import SapiaError


def _import(run_dir, source, label="scaffolds"):
    import_table_from_args(ImportArgs(run_dir=run_dir, source=source, table_label=label))


@pytest.fixture
def run_dir(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    return d


@pytest.fixture
def src(tmp_path):
    d = tmp_path / "src"
    d.mkdir()
    return d


def _pdbs(src, *names):
    pdbs = src / "pdbs"
    pdbs.mkdir()
    for n in names:
        (pdbs / f"{n}.pdb").write_text(f"ATOM {n}\n")
    return pdbs


def test_import_structure_dir(run_dir, src, capsys):
    pdbs = _pdbs(src, "a", "b")
    (pdbs / "notes.txt").write_text("ignored")
    _import(run_dir, pdbs)
    assert capsys.readouterr().out.strip() == "table0_scaffolds"

    dm = DataManager(run_dir)
    df = dm.read_frame("table0_scaffolds")
    assert list(df.index) == ["a", "b"]
    copy = run_dir / "table0_scaffolds" / IMPORT_TOOL / "a" / "a.pdb"
    assert df.at["a", "pdb_path"] == str(copy)
    assert copy.read_text() == "ATOM a\n"
    assert df[PARENT_NAME].isna().all() and (df[GEN] == 0).all()

    table = dm.rm.get_table("table0_scaffolds")
    assert table.gen == 0 and table.parent_table_name is None
    assert table.tool_name == IMPORT_TOOL
    reg = dm.read_frame(REGISTRY_TABLE)
    assert reg.at["table0_scaffolds", PARENT_TABLE] == ROOT_PARENT

    meta = json.loads(
        (run_dir / "table0_scaffolds" / IMPORT_TOOL / RUN_META_FILENAME).read_text()
    )
    assert meta["tool"] == IMPORT_TOOL and meta["n_rows"] == 2


def test_import_table_resolves_relative_paths(run_dir, src):
    _pdbs(src, "a")
    (src / "designs.csv").write_text("name,pdb_path,score\nd1,pdbs/a.pdb,0.5\nd2,,0.7\n")
    _import(run_dir, src / "designs.csv", label="")

    df = DataManager(run_dir).read_frame("table0")
    assert df.at["d1", "pdb_path"] == str(run_dir / "table0" / IMPORT_TOOL / "d1" / "a.pdb")
    assert pd.isna(df.at["d2", "pdb_path"])
    assert df.at["d2", "score"] == 0.7


def test_import_fasta(run_dir, src):
    (src / "seqs.fasta").write_text(">s1 some description\nMKV\nLLA\n>s2\nGGG\n")
    _import(run_dir, src / "seqs.fasta")
    df = DataManager(run_dir).read_frame("table0_scaffolds")
    assert df["sequence"].to_dict() == {"s1": "MKVLLA", "s2": "GGG"}


@pytest.mark.parametrize(
    "content, match",
    [
        ("name,x\na,1\na,2\n", "duplicated"),
        ("name,x\na/b,1\n", "not \\[A-Za-z0-9"),
        ("name,gen\na,1\n", "reserved"),
        ("name,rfd_status\na,OK\n", "reserved"),
        ("name,pdb_path\na,missing.pdb\n", "not found"),
        ("id,x\na,1\n", "no 'name' column"),
        ("name,x\n", "no designs"),
    ],
)
def test_import_refuses_bad_tables(run_dir, src, content, match):
    (src / "t.csv").write_text(content)
    with pytest.raises(SapiaError, match=match):
        _import(run_dir, src / "t.csv")
    assert not (run_dir / "table0_scaffolds").exists()


def test_import_refuses_same_file_name_in_one_row(run_dir, src):
    (src / "x").mkdir()
    (src / "y").mkdir()
    (src / "x" / "m.pdb").write_text("x")
    (src / "y" / "m.pdb").write_text("y")
    (src / "t.csv").write_text("name,a_path,b_path\nr,x/m.pdb,y/m.pdb\n")
    with pytest.raises(SapiaError, match="same file name"):
        _import(run_dir, src / "t.csv")


def test_import_refuses_unknown_source(run_dir, src):
    (src / "t.xlsx").write_text("")
    with pytest.raises(SapiaError, match="cannot import"):
        _import(run_dir, src / "t.xlsx")


def test_import_refuses_existing_table(run_dir, src):
    pdbs = _pdbs(src, "a")
    _import(run_dir, pdbs)
    with pytest.raises(SapiaError, match="already exists"):
        _import(run_dir, pdbs)


def test_imported_root_matches_collected_root_and_feeds_lookup(run_dir, src):
    """Children of an imported root resolve ancestor values through ``lookup``."""
    _import(run_dir, _pdbs(src, "a"))
    dm = DataManager(run_dir)
    child = Table("table1_scaffolds_x", 1, "scaffolds_x", "table0_scaffolds", "tool")
    dm.rm.register_table(child)
    df = dm.update(
        dm.read_frame(child.table_name),
        "a_0",
        {PARENT_NAME: "a", PARENT_TABLE: "table0_scaffolds", GEN: 1},
    )
    dm.write_frame(child.table_name, df)

    with DataManager(run_dir) as (dm2, (read_frame, _), _):
        frame = read_frame(child.table_name)
        assert dm2.lookup(frame, "a_0", "pdb_path", table=child.table_name) == str(
            run_dir / "table0_scaffolds" / IMPORT_TOOL / "a" / "a.pdb"
        )


def test_tree_shows_import_as_collected_root(run_dir, src):
    _import(run_dir, _pdbs(src, "a", "b"))
    tree = TestClient(build_app(run_dir)).get("/api/tree").json()
    (node,) = tree["tables"]
    assert node["name"] == "table0_scaffolds" and node["parent"] is None
    assert node["collected"] and node["n_rows"] == 2
    (leaf,) = node["leaves"]
    assert leaf["name"] == IMPORT_TOOL and leaf["kind"] == "create"
    assert leaf["status"] == "collected"


def test_delete_removes_import(run_dir, src):
    _import(run_dir, _pdbs(src, "a"))
    delete_from_args(
        DeleteArgs(
            run_dir=run_dir,
            table="table0_scaffolds",
            leaf=IMPORT_TOOL,
            recursive=False,
            dry_run=False,
        )
    )
    assert not (run_dir / "table0_scaffolds").exists()
    assert not (run_dir / "table0_scaffolds.tsv").exists()
    assert "table0_scaffolds" not in DataManager(run_dir).read_frame(REGISTRY_TABLE).index
